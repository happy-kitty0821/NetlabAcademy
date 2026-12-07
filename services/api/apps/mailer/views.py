"""
apps.mailer.views
~~~~~~~~~~~~~~~~~
Administrator email page: how email is set up, the mail server saved in
the database (used instead of .env while it is on), a test email,
emailing users, and the delivery log.  Mounted at /api/v1/mail/.
"""

from email.utils import parseaddr

from django.core.validators import validate_email
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import AccountStatus, Role, User
from apps.accounts.permissions import IsPlatformAdmin
from apps.courses.models import Course

from . import crypto
from .models import EmailKind, EmailStatus, MailServer, OutgoingEmail, SmtpSecurity
from .service import email_status, saved_status, send_email

LOG_SIZE = 50
# The most people one message can go to.
MAX_RECIPIENTS = 2000
MAX_MESSAGE = 10_000


def _row(e: OutgoingEmail) -> dict:
    return {"id": str(e.id), "kind": e.kind, "to": e.to, "subject": e.subject,
            "status": e.status, "error": e.error,
            "created_at": e.created_at.isoformat(),
            "sent_at": e.sent_at.isoformat() if e.sent_at else None}


class MailStatusView(APIView):
    """GET /api/v1/mail/  — set-up (no secrets) and the latest emails sent."""

    permission_classes = [IsPlatformAdmin]

    def get(self, request):
        recent = OutgoingEmail.objects.all()[:LOG_SIZE]
        return Response({"settings": email_status(), "recent": [_row(e) for e in recent]})


class _TestSerializer(serializers.Serializer):
    to = serializers.EmailField(required=False)


class MailTestView(APIView):
    """POST /api/v1/mail/test/  {to?}  — send a test email (to yourself by default)."""

    permission_classes = [IsPlatformAdmin]

    def post(self, request):
        serializer = _TestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        to = serializer.validated_data.get("to") or request.user.email
        row = send_email(EmailKind.TEST, to, "NetLab Academy test email", "test",
                         {"sent_by": request.user.full_name or request.user.email},
                         user=request.user)
        return Response(_row(row), status=201)


# ── The mail server saved in the database ─────────────────────────────────────

class _ServerSerializer(serializers.Serializer):
    enabled = serializers.BooleanField(default=True)
    host = serializers.CharField(max_length=255)
    port = serializers.IntegerField(min_value=1, max_value=65535)
    username = serializers.CharField(max_length=255, allow_blank=True, default="")
    # Left out (or null): keep the saved password.  "" means no password.
    password = serializers.CharField(max_length=500, allow_blank=True, allow_null=True,
                                     required=False, trim_whitespace=False, write_only=True)
    security = serializers.ChoiceField(choices=SmtpSecurity.choices, default=SmtpSecurity.STARTTLS)
    from_email = serializers.CharField(max_length=254, allow_blank=True, default="")

    def validate_host(self, value: str) -> str:
        value = value.strip()
        if not value or any(c.isspace() for c in value) or "/" in value:
            raise serializers.ValidationError("Enter the server's name or address, e.g. smtp.example.com.")
        return value

    def validate_from_email(self, value: str) -> str:
        value = value.strip()
        if value:
            _, address = parseaddr(value)
            try:
                validate_email(address)
            except DjangoValidationError:
                raise serializers.ValidationError(
                    "Enter an address such as noreply@example.com or NetLab <noreply@example.com>.")
        return value


class MailServerView(APIView):
    """
    GET    /api/v1/mail/server/  — the saved server (no password), or null
    PUT    /api/v1/mail/server/  {enabled, host, port, username, password?, security, from_email}
    DELETE /api/v1/mail/server/  — forget it: email goes through .env again
    """

    permission_classes = [IsPlatformAdmin]

    def get(self, request):
        return Response(saved_status(MailServer.saved()))

    def put(self, request):
        serializer = _ServerSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        password = data.pop("password", None)
        server = MailServer.saved() or MailServer(pk=1)
        for field, value in data.items():
            setattr(server, field, value)
        if password is not None:
            server.password_encrypted = crypto.encrypt(password)
        server.updated_by = request.user
        server.save()
        return Response(email_status())

    def delete(self, request):
        MailServer.objects.filter(pk=1).delete()
        return Response(email_status())


# ── Emailing users ────────────────────────────────────────────────────────────

class _SendSerializer(serializers.Serializer):
    AUDIENCES = ["users", "everyone", "role", "course"]

    subject = serializers.CharField(max_length=200)
    message = serializers.CharField(max_length=MAX_MESSAGE, trim_whitespace=False)
    audience = serializers.ChoiceField(choices=AUDIENCES)
    user_ids = serializers.ListField(child=serializers.UUIDField(), required=False,
                                     max_length=MAX_RECIPIENTS, default=list)
    role = serializers.ChoiceField(choices=Role.choices, required=False)
    course_id = serializers.UUIDField(required=False)
    # Only count the recipients (for the confirmation), send nothing.
    dry_run = serializers.BooleanField(default=False)

    def validate_subject(self, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise serializers.ValidationError("Give the email a subject.")
        return value

    def validate_message(self, value: str) -> str:
        if not value.strip():
            raise serializers.ValidationError("Write a message.")
        return value.strip("\n").rstrip()

    def validate(self, attrs):
        audience = attrs["audience"]
        if audience == "users" and not attrs["user_ids"]:
            raise serializers.ValidationError({"user_ids": ["Choose who to email."]})
        if audience == "role" and not attrs.get("role"):
            raise serializers.ValidationError({"role": ["Choose a role."]})
        if audience == "course":
            course = Course.objects.filter(pk=attrs.get("course_id")).first() if attrs.get("course_id") else None
            if course is None:
                raise serializers.ValidationError({"course_id": ["Choose a course."]})
            attrs["course"] = course
        return attrs


def _recipients(data: dict) -> tuple[list[User], int]:
    """Active accounts the message goes to, and how many chosen ones are left out (not active)."""
    audience = data["audience"]
    if audience == "users":
        chosen = User.objects.filter(pk__in=data["user_ids"])
    elif audience == "role":
        chosen = User.objects.filter(role=data["role"])
    elif audience == "course":
        chosen = User.objects.filter(enrollments__course=data["course"]).distinct()
    else:
        chosen = User.objects.all()
    active = list(chosen.filter(status=AccountStatus.ACTIVE).exclude(email="").order_by("email"))
    return active, chosen.count() - len(active)


class MailSendView(APIView):
    """
    POST /api/v1/mail/send/  {subject, message, audience, user_ids? | role? | course_id?, dry_run?}

    Email a message to active accounts: chosen people, everyone, everyone
    with a role, or a course's students.  Replies go to the sender.
    ``dry_run`` only counts the recipients.
    """

    permission_classes = [IsPlatformAdmin]

    def post(self, request):
        serializer = _SendSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        people, left_out = _recipients(data)
        if len(people) > MAX_RECIPIENTS:
            raise ValidationError({"audience": [
                f"That is {len(people)} people; one message can go to at most {MAX_RECIPIENTS}."]})
        result = {"recipients": len(people), "left_out": left_out,
                  "sample": [u.email for u in people[:5]]}
        if data["dry_run"]:
            return Response(result)
        if not people:
            raise ValidationError({"audience": ["None of them has an active account to email."]})
        sender = request.user.full_name or request.user.email
        counts = {EmailStatus.QUEUED: 0, EmailStatus.SENT: 0, EmailStatus.FAILED: 0}
        for person in people:
            row = send_email(
                EmailKind.MESSAGE, person.email, data["subject"], "message",
                {"first_name": person.first_name, "body": data["message"], "sender": sender,
                 "sender_email": request.user.email},
                user=person, reply_to=[request.user.email],
            )
            counts[row.status] += 1
        return Response({**result, "queued": counts[EmailStatus.QUEUED],
                         "sent": counts[EmailStatus.SENT], "failed": counts[EmailStatus.FAILED]},
                        status=201)
