"""
apps.accounts.views
~~~~~~~~~~~~~~~~~~~
Account management API views.

All views enforce server-side authorization — no reliance on frontend
route guards.
"""

import uuid

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.contrib.auth.password_validation import validate_password
from rest_framework import generics, permissions, serializers, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from apps.mailer.models import EmailKind
from apps.mailer.service import frontend_link, send_email

from . import importer, tokens
from .models import AccountStatus, PlatformSettings, Role, User, UserProfile
from .permissions import IsPlatformAdmin
from .serializers import (
    AccountLinkPasswordSerializer,
    AccountLinkSerializer,
    EmailSerializer,
    AdminUserCreateSerializer,
    AdminUserSerializer,
    BulkStatusSerializer,
    NetlabTokenObtainPairSerializer,
    NetlabTokenRefreshSerializer,
    PasswordChangeSerializer,
    UserImportSerializer,
    UserRegistrationSerializer,
    UserSerializer,
    UserUpdateSerializer,
)


class LoginView(TokenObtainPairView):
    """
    POST /api/v1/auth/token/

    Email + password → access/refresh JWTs (with role/status claims).
    Only ACTIVE accounts can sign in.
    """

    serializer_class = NetlabTokenObtainPairSerializer


class RefreshView(TokenRefreshView):
    """POST /api/v1/auth/token/refresh/ — refused for inactive accounts."""

    serializer_class = NetlabTokenRefreshSerializer


class RegisterView(generics.CreateAPIView):
    """
    POST /api/v1/auth/register/

    Public endpoint.  Creates a student account and returns the user object.
    Does not auto-login — client must call the token endpoint separately.
    Refused (403) while an administrator has turned self-registration off.
    """

    serializer_class = UserRegistrationSerializer
    permission_classes = [permissions.AllowAny]

    def create(self, request, *args, **kwargs):
        if not PlatformSettings.current().allow_self_registration:
            raise PermissionDenied("Creating your own account is turned off. "
                                   "Ask an administrator to invite you.")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        # Create a default profile.
        UserProfile.objects.get_or_create(user=user)
        return Response(
            UserSerializer(user).data,
            status=status.HTTP_201_CREATED,
        )


class MeView(APIView):
    """
    GET  /api/v1/auth/me/   — return the authenticated user's own data.
    PATCH /api/v1/auth/me/  — update names, time zone and bio.
    """

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        serializer = UserSerializer(request.user)
        return Response(serializer.data)

    def patch(self, request):
        serializer = UserUpdateSerializer(
            request.user, data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        user = User.objects.select_related("profile").get(pk=request.user.pk)
        return Response(UserSerializer(user).data)


class PasswordChangeView(APIView):
    """
    POST /api/v1/auth/password/  {current_password, new_password}

    Changes the signed-in user's password.  Every token issued before stops
    working (other browsers are signed out), so the response carries a new
    access/refresh pair for this client.
    """

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        serializer = PasswordChangeSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        refresh = NetlabTokenObtainPairSerializer.get_token(user)
        return Response({"access": str(refresh.access_token), "refresh": str(refresh)})


# ---------------------------------------------------------------------------
# Administrator user management — /api/v1/users/
# ---------------------------------------------------------------------------

class UserListCreateView(generics.ListCreateAPIView):
    """
    GET  /api/v1/users/?role=&status=&search=&course=   — list users (admin only)
    POST /api/v1/users/                                  — create a user with any role

    ``course`` is a course id (its students) or ``none`` (students who are
    in no course).
    """

    permission_classes = [IsPlatformAdmin]

    def get_serializer_class(self):
        if self.request.method == "POST":
            return AdminUserCreateSerializer
        return AdminUserSerializer

    def get_queryset(self):
        qs = User.objects.prefetch_related("enrollments__course").order_by("email")
        params = self.request.query_params
        course = params.get("course")
        if course == "none":
            qs = qs.filter(role=Role.STUDENT, enrollments__isnull=True)
        elif course:
            try:
                uuid.UUID(course)
            except ValueError:
                raise ValidationError({"course": ["Not a valid course id."]})
            qs = qs.filter(enrollments__course_id=course)
        if params.get("role"):
            qs = qs.filter(role=params["role"])
        if params.get("status"):
            qs = qs.filter(status=params["status"])
        if params.get("search"):
            term = params["search"]
            qs = qs.filter(
                Q(email__icontains=term)
                | Q(first_name__icontains=term)
                | Q(last_name__icontains=term)
            )
        return qs

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        data = dict(AdminUserSerializer(user).data)
        if serializer.validated_data.get("invite"):
            data["invite_email_status"] = tokens.invite(user, invited_by=request.user).status
        return Response(data, status=status.HTTP_201_CREATED)


class UserSummaryView(APIView):
    """
    GET /api/v1/users/summary/  — account counts for the admin Users page

    ``{total, roles: {admin, instructor, student}, statuses: {invited, active,
    suspended, archived}, no_course}``.  ``no_course`` counts students in no
    course, the same people as ``?course=none``.
    """

    permission_classes = [IsPlatformAdmin]

    def get(self, request):
        users = User.objects.all()
        roles = dict(users.order_by().values_list("role").annotate(n=Count("pk")))
        statuses = dict(users.order_by().values_list("status").annotate(n=Count("pk")))
        return Response({
            "total": users.count(),
            "roles": {r.value: roles.get(r.value, 0) for r in Role},
            "statuses": {s.value: statuses.get(s.value, 0) for s in AccountStatus},
            "no_course": users.filter(role=Role.STUDENT, enrollments__isnull=True).count(),
        })


class UserBulkStatusView(APIView):
    """
    POST /api/v1/users/bulk-status/  {user_ids: [...], status: "active"|"suspended"}

    Activates or deactivates many accounts at once (admin only).  Your own
    account is always skipped, so at least one active administrator (you)
    remains.  Deactivated users are signed out on their next request.
    """

    permission_classes = [IsPlatformAdmin]

    def post(self, request):
        serializer = BulkStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ids = list(dict.fromkeys(serializer.validated_data["user_ids"]))
        new_status = serializer.validated_data["status"]
        updated, unchanged, skipped = 0, 0, []
        with transaction.atomic():
            users = {u.pk: u for u in User.objects.select_for_update().filter(pk__in=ids)}
            for user_id in ids:
                user = users.get(user_id)
                if user is None:
                    skipped.append({"id": str(user_id), "email": None, "reason": "No such account."})
                elif user.pk == request.user.pk:
                    skipped.append({"id": str(user.pk), "email": user.email,
                                    "reason": "You can't change your own account."})
                elif user.status == new_status:
                    unchanged += 1
                else:
                    user.status = new_status
                    user.save(update_fields=["status"])
                    updated += 1
        return Response({
            "status": new_status, "updated": updated, "unchanged": unchanged, "skipped": skipped,
        })


class UserImportView(APIView):
    """
    POST /api/v1/users/import/  (multipart)
        file          the CSV (email, first_name, last_name, role)
        commit        false: only say what would happen (default); true: do it
        send_invites  email the new accounts their invitation (default true)
        default_role  for rows without a role (default student)
        course_id     enrol the students in this course (optional)

    Answers with every row's result, so the page can show a preview first.
    New accounts are created as "invited"; existing ones are not changed.
    """

    permission_classes = [IsPlatformAdmin]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        from apps.courses.models import Course, CourseStatus

        serializer = UserImportSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        course = None
        if data.get("course_id"):
            course = Course.objects.filter(pk=data["course_id"]).first()
            if course is None:
                raise ValidationError({"course_id": ["Course not found."]})
            if course.status == CourseStatus.ARCHIVED:
                raise ValidationError({"course_id": ["Restore the course before adding students."]})
        try:
            rows, ignored = importer.read(data["file"].read(), default_role=data["default_role"])
        except importer.CSVImportError as exc:
            raise ValidationError({"file": [str(exc)]})
        importer.check(rows, course=course)
        invites = None
        if data["commit"]:
            try:
                invites = importer.save(rows, by=request.user, course=course,
                                        send_invites=data["send_invites"])
            except IntegrityError:
                raise ValidationError({"file": [
                    "An account in the file was created meanwhile. Check the file again."]})
        return Response({
            "committed": data["commit"],
            "course": {"id": str(course.pk), "name": course.name} if course else None,
            "ignored_columns": ignored,
            "summary": importer.summary(rows),
            "invites": invites,
            "rows": [r.as_dict() for r in rows],
        })


class UserInviteView(APIView):
    """
    POST /api/v1/users/<id>/invite/  — send (again) the invitation of an
    "invited" account (admin only).  The previous link stops working.
    """

    permission_classes = [IsPlatformAdmin]

    def post(self, request, user_id):
        user = User.objects.filter(pk=user_id).first()
        if user is None:
            return Response({"detail": "No such account."}, status=status.HTTP_404_NOT_FOUND)
        if user.status != AccountStatus.INVITED:
            raise ValidationError({"status": ["Only invited accounts can be sent an invitation."]})
        row = tokens.invite(user, invited_by=request.user)
        return Response({"email_status": row.status, "email_id": str(row.pk)})


class PasswordResetRequestView(APIView):
    """
    POST /api/v1/auth/password-reset/  {email}

    Public.  Emails a reset link if the address belongs to an active
    account; the answer is the same either way, so it cannot be used to
    find out who has an account.
    """

    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "password_reset"

    def post(self, request):
        serializer = EmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        tokens.request_reset(serializer.validated_data["email"])
        return Response({"detail": "If that email belongs to an account, a reset link is on its way."})


class AccountLinkView(APIView):
    """
    POST /api/v1/auth/account-link/  {token}

    Public.  What an emailed link (invitation or password reset) is for:
    ``{purpose, email, first_name}``, or 400 when it is used or expired.
    """

    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "account_link"

    def post(self, request):
        serializer = AccountLinkSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            row = tokens.check(serializer.validated_data["token"])
        except tokens.TokenError as exc:
            raise ValidationError({"token": [str(exc)]})
        return Response({"purpose": row.purpose, "email": row.user.email,
                         "first_name": row.user.first_name})


class AccountLinkPasswordView(APIView):
    """
    POST /api/v1/auth/account-link/password/  {token, password}

    Public.  Sets the password through an emailed link; an invitation also
    activates the account.  The user then signs in as usual.
    """

    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "account_link"

    def post(self, request):
        serializer = AccountLinkPasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            user = tokens.use(serializer.validated_data["token"],
                              serializer.validated_data["password"])
        except tokens.TokenError as exc:
            raise ValidationError({"token": [str(exc)]})
        except DjangoValidationError as exc:
            raise ValidationError({"password": list(exc.messages)})
        return Response({"email": user.email})


class UserDetailView(generics.RetrieveUpdateAPIView):
    """
    GET   /api/v1/users/<id>/  — one user (admin only)
    PATCH /api/v1/users/<id>/  — change names, role or status

    Accounts are never deleted through the API; set status to "archived".
    """

    permission_classes = [IsPlatformAdmin]
    serializer_class = AdminUserSerializer
    queryset = User.objects.prefetch_related("enrollments__course")
    lookup_url_kwarg = "user_id"
    http_method_names = ["get", "patch", "head", "options"]


class _CredentialsSerializer(serializers.Serializer):
    email = serializers.EmailField(required=False)
    password = serializers.CharField(required=False, trim_whitespace=False, max_length=128)
    # Email the person about the change (the old address too, for a new email).
    notify = serializers.BooleanField(default=True)


class UserCredentialsView(APIView):
    """
    POST /api/v1/users/<id>/credentials/  {email?, password?, notify?}

    An administrator changes another person's sign-in email or sets them a
    new password (admin only).  A new password signs them out everywhere
    and activates an invited account; either change voids the emailed
    links they have not used.  The email never contains the password.
    """

    permission_classes = [IsPlatformAdmin]

    def post(self, request, user_id):
        user = User.objects.filter(pk=user_id).first()
        if user is None:
            return Response({"detail": "No such account."}, status=status.HTTP_404_NOT_FOUND)
        body = _CredentialsSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        data = body.validated_data
        old_email = user.email
        new_email = User.objects.normalize_email(data["email"].strip()) if "email" in data else None
        if new_email == old_email:
            new_email = None
        password = data.get("password")
        if new_email is None and password is None:
            raise ValidationError({"detail": ["Enter a new email or a new password."]})
        if password is not None and user.pk == request.user.pk:
            raise ValidationError({"password": ["Change your own password on your profile page."]})

        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=user.pk)
            fields = []
            if new_email is not None:
                if User.objects.filter(email__iexact=new_email).exclude(pk=user.pk).exists():
                    raise ValidationError({"email": ["Another account already uses this email."]})
                user.email = new_email
                fields.append("email")
            if password is not None:
                try:
                    validate_password(password, user)
                except DjangoValidationError as exc:
                    raise ValidationError({"password": list(exc.messages)})
                user.set_password(password)
                fields.append("password")
                if user.status == AccountStatus.INVITED:
                    user.status = AccountStatus.ACTIVE
                    fields.append("status")
            try:
                user.save(update_fields=fields)
            except IntegrityError:
                raise ValidationError({"email": ["Another account already uses this email."]})
            tokens.void(user)

        notified = []
        if data["notify"]:
            changed_by = request.user.full_name or request.user.email
            context = {"first_name": user.first_name, "new_email": new_email or "",
                       "password_changed": password is not None, "changed_by": changed_by,
                       "forgot_link": frontend_link("/forgot-password")}
            subject = "Your NetLab Academy sign-in details changed"
            send_email(EmailKind.CREDENTIALS, user.email, subject, "credentials", context, user=user)
            notified.append(user.email)
            if new_email is not None:
                send_email(EmailKind.CREDENTIALS, old_email, subject, "credentials",
                           {**context, "to_old_address": True}, user=user)
                notified.append(old_email)
        user = User.objects.prefetch_related("enrollments__course").get(pk=user.pk)
        return Response({**AdminUserSerializer(user, context={"request": request}).data,
                         "notified": notified})


class UserResetLinkView(APIView):
    """POST /api/v1/users/<id>/reset-link/  — email an active account a password reset link (admin only)."""

    permission_classes = [IsPlatformAdmin]

    def post(self, request, user_id):
        user = User.objects.filter(pk=user_id).first()
        if user is None:
            return Response({"detail": "No such account."}, status=status.HTTP_404_NOT_FOUND)
        if user.status != AccountStatus.ACTIVE:
            raise ValidationError({"status": ["Only active accounts can be sent a reset link."]})
        row = tokens.send_reset(user)
        return Response({"email_status": row.status, "email_id": str(row.pk)})
