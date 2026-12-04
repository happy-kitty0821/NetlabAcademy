"""
apps.courses.models
~~~~~~~~~~~~~~~~~~~
Courses and enrolment.

A course is taught by one instructor (or an administrator).  Students join it
with the course's join code, or the instructor adds them by email; each
student in a course has one ``Enrollment`` row.

Archiving a course keeps it and its students but closes it to new students.
Assignments (a later feature) hang off ``Course``.
"""

from __future__ import annotations

import secrets
import uuid

from django.conf import settings
from django.db import models

# No 0/O or 1/I/L, so a code read aloud or copied off a slide is unambiguous.
JOIN_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
JOIN_CODE_LENGTH = 8


def generate_join_code() -> str:
    """A fresh join code that no course is using."""
    while True:
        code = "".join(secrets.choice(JOIN_CODE_ALPHABET) for _ in range(JOIN_CODE_LENGTH))
        if not Course.objects.filter(join_code=code).exists():
            return code


def normalise_join_code(raw: str) -> str:
    """What a student typed → stored form ("abcd-efgh " → "ABCDEFGH")."""
    return "".join(ch for ch in raw.upper() if ch.isalnum())


class CourseStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    ARCHIVED = "archived", "Archived"


class Course(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    # Optional short label such as "CCNA-1" or "NET201".
    code = models.CharField(max_length=20, blank=True, default="")
    description = models.TextField(blank=True, default="")
    instructor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="courses_taught",
    )
    status = models.CharField(
        max_length=10, choices=CourseStatus.choices, default=CourseStatus.ACTIVE)
    join_code = models.CharField(max_length=JOIN_CODE_LENGTH, unique=True)
    # Lets the instructor stop new students joining without archiving.
    join_enabled = models.BooleanField(default=True)
    students = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        through="Enrollment",
        through_fields=("course", "student"),
        related_name="courses_enrolled",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["instructor", "status"])]

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs):
        if not self.join_code:
            self.join_code = generate_join_code()
        super().save(*args, **kwargs)

    @property
    def accepts_students(self) -> bool:
        return self.status == CourseStatus.ACTIVE and self.join_enabled


class Enrollment(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="enrollments")
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="enrollments")
    joined_at = models.DateTimeField(auto_now_add=True)
    # Who added the student; empty when they joined with the code.
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        ordering = ["joined_at"]
        constraints = [
            models.UniqueConstraint(fields=["course", "student"], name="unique_course_student"),
        ]

    def __str__(self) -> str:
        return f"{self.student} in {self.course}"
