"""
apps.mailer.models
~~~~~~~~~~~~~~~~~~
A delivery log of the email the platform sends: who it went to, what kind
it was and whether the mail server took it.  Bodies are never stored (an
invite or reset email carries a one-time link).
"""

import uuid

from django.conf import settings
from django.db import models


class EmailKind(models.TextChoices):
    INVITE = "invite", "Invitation"
    PASSWORD_RESET = "password_reset", "Password reset"
    TEST = "test", "Test email"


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
