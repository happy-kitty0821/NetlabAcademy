"""
apps.accounts.views
~~~~~~~~~~~~~~~~~~~
Account management API views.

All views enforce server-side authorization — no reliance on frontend
route guards.
"""

import uuid

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Q
from rest_framework import generics, permissions, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from . import tokens
from .models import AccountStatus, Role, User, UserProfile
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
    """

    serializer_class = UserRegistrationSerializer
    permission_classes = [permissions.AllowAny]

    def create(self, request, *args, **kwargs):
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
