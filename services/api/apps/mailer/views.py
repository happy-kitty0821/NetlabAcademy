"""
apps.mailer.views
~~~~~~~~~~~~~~~~~
Administrator email page: how email is set up, a test email, and the
delivery log.  Mounted at /api/v1/mail/.
"""

from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsPlatformAdmin

from .models import EmailKind, OutgoingEmail
from .service import email_status, send_email

LOG_SIZE = 50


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
