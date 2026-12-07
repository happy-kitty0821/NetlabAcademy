"""
apps.mailer.models
~~~~~~~~~~~~~~~~~~
A delivery log of the email the platform sends: who it went to, what kind
it was and whether the mail server took it.  Bodies are never stored (an
invite or reset email carries a one-time link).

``MailServer`` holds the SMTP settings an administrator saves on the Email
page; while it exists and is turned on it is used instead of the
``EMAIL_*`` values in .env.  Its password is stored encrypted.
"""

import uuid

from django.conf import settings
from django.db import models


class EmailKind(models.TextChoices):
    INVITE = "invite", "Invitation"
    PASSWORD_RESET = "password_reset", "Password reset"
    TEST = "test", "Test email"
    MESSAGE = "message", "Message"
    CREDENTIALS = "credentials", "Sign-in details changed"


class EmailStatus(models.TextChoices):
    QUEUED = "queued", "Queued"
    SENT = "sent", "Sent"
    FAILED = "failed", "Failed"


class OutgoingEmail(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=32, choices=EmailKind.choices)
    to = models.EmailField()
    subject = models.CharField(max_length=200)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                             on_delete=models.SET_NULL, related_name="emails")
    status = models.CharField(max_length=16, choices=EmailStatus.choices,
                              default=EmailStatus.QUEUED)
    error = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.kind} to {self.to} ({self.status})"


class SmtpSecurity(models.TextChoices):
    STARTTLS = "starttls", "STARTTLS"
    SSL = "ssl", "SSL/TLS"
    NONE = "none", "None"


class MailServer(models.Model):
    """The SMTP server saved on the admin Email page (a single row, pk 1)."""

    enabled = models.BooleanField(default=True)
    host = models.CharField(max_length=255)
    port = models.PositiveIntegerField(default=587)
    username = models.CharField(max_length=255, blank=True)
    # Fernet token (see apps.mailer.crypto); empty for no password.
    password_encrypted = models.TextField(blank=True)
    security = models.CharField(max_length=16, choices=SmtpSecurity.choices,
                                default=SmtpSecurity.STARTTLS)
    # Address (or "Name <address>") the email comes from; empty: DEFAULT_FROM_EMAIL.
    from_email = models.CharField(max_length=254, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="+")

    def __str__(self) -> str:
        return f"{self.host}:{self.port} ({'on' if self.enabled else 'off'})"

    @classmethod
    def saved(cls) -> "MailServer | None":
        return cls.objects.filter(pk=1).first()
