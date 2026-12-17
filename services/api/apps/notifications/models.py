"""
apps.notifications.models
~~~~~~~~~~~~~~~~~~~~~~~~~
In-app notifications: "you were added to a course", "new assignment",
"your work was returned", "3 students turned in Lab 3"…

Created by ``apps.notifications.services.notify`` from the views where the
event happens.  The browser polls ``/notifications/summary/`` for the unread
count, so nothing here depends on a realtime transport.
"""

import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class NotificationKind(models.TextChoices):
    COURSE_ADDED = "course_added", "Added to a course"
    STUDENT_JOINED = "student_joined", "Students joined a course"
    ASSIGNMENT_PUBLISHED = "assignment_published", "New assignment"
    WORK_TURNED_IN = "work_turned_in", "Work turned in"
    WORK_RETURNED = "work_returned", "Work returned"
    EXTENSION_GRANTED = "extension_granted", "Due date extended"
    ANNOUNCEMENT = "announcement", "Course announcement"
    EXAM_PUBLISHED = "exam_published", "New exam"
    EXAM_SUBMITTED = "exam_submitted", "Exam submitted"
    EXAM_ALLOWANCE = "exam_allowance", "Extra time or attempts for an exam"
    EXAM_POINTS = "exam_points", "Exam points changed"
    QUESTION_REVIEW = "question_review", "Question to review"
    QUESTION_REVIEWED = "question_reviewed", "Question reviewed"
    LAB_RESET = "lab_reset", "Assignment lab reset"


class Notification(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=30, choices=NotificationKind.choices)
    title = models.CharField(max_length=200)
    body = models.CharField(max_length=500, blank=True)
    # A path in the web app, e.g. "/courses/<id>".
    link = models.CharField(max_length=300, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    # Unread notifications with the same key (e.g. turn-ins for one
    # assignment) are folded into one row instead of piling up; ``count`` is
    # how many different people it covers (``actor_ids``).
    group_key = models.CharField(max_length=120, blank=True)
    count = models.PositiveIntegerField(default=1)
    actor_ids = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["recipient", "read_at"], name="notif_recipient_read"),
            models.Index(fields=["recipient", "group_key"], name="notif_recipient_group"),
        ]

    def __str__(self) -> str:
        return f"{self.recipient}: {self.title}"
