"""
apps.courses.models
~~~~~~~~~~~~~~~~~~~
Courses and enrolment.

A course has one lead instructor (or an administrator) and any number of
co-instructors (``CoInstructor``), who teach it alongside them.  Students join
it with the course's join code, or a teacher adds them by email; each student
in a course has one ``Enrollment`` row.

Archiving a course keeps it and its students but closes it to new students.
Assignments (a later feature) hang off ``Course``.
"""

from __future__ import annotations

import secrets
import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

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

    def co_instructor_ids(self) -> set:
        """Its co-instructors' ids, read once per instance (prefetched links count)."""
        ids = self.__dict__.get("_co_instructor_ids")
        if ids is None:
            ids = {link.user_id for link in self.co_instructor_links.all()}
            self.__dict__["_co_instructor_ids"] = ids
        return ids

    def is_taught_by(self, user) -> bool:
        """``user`` is its lead instructor, or a co-instructor who is still an instructor."""
        if not (user and user.pk):
            return False
        if self.instructor_id == user.pk:
            return True
        return getattr(user, "role", None) == "instructor" and user.pk in self.co_instructor_ids()

    def teacher_ids(self) -> list:
        """The lead instructor and the co-instructors, for notifications."""
        return [self.instructor_id, *sorted(self.co_instructor_ids() - {self.instructor_id}, key=str)]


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


class CoInstructor(models.Model):
    """
    An instructor who teaches a course alongside its lead instructor.

    Co-instructors manage the course as the lead instructor does (students,
    assignments, grading, exams, announcements), except that only the lead
    instructor and administrators delete the course or choose its
    co-instructors.  A co-instructor may leave a course.
    """

    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="co_instructor_links")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="co_teaching")
    added_at = models.DateTimeField(auto_now_add=True)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        ordering = ["added_at"]
        constraints = [
            models.UniqueConstraint(fields=["course", "user"], name="unique_course_co_instructor"),
        ]

    def __str__(self) -> str:
        return f"{self.user} co-teaches {self.course}"


def taught_by(user, path: str = "") -> Q:
    """
    Courses ``user`` teaches, as lead or co-instructor.  ``path`` leads from
    the model being filtered to its course: "" for ``Course``, "course__" for
    an assignment.  The co-instructor half is a subquery, so it adds no join
    and no duplicate rows.
    """
    co = CoInstructor.objects.filter(user=user).values("course_id")
    return Q(**{f"{path}instructor": user}) | Q(**{f"{path}pk__in": co})


# ── Assignments ───────────────────────────────────────────────────────────────

class AssignmentStatus(models.TextChoices):
    DRAFT = "draft", "Draft"          # only the course's managers see it
    PUBLISHED = "published", "Published"


class Assignment(models.Model):
    """
    A lab set for a course's students.

    Each student who starts it gets their own copy of the starter lab (see
    ``Submission``).  The starter lab's canvas is copied into
    ``starter_topology`` when it is chosen, so later edits to that lab, or
    deleting it, don't change what students start from.  With no starter lab
    students start from an empty canvas.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="assignments")
    title = models.CharField(max_length=200)
    instructions = models.TextField(blank=True, default="")
    starter_lab = models.ForeignKey(
        "labs.Lab", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    starter_topology = models.JSONField(default=dict, blank=True)
    due_at = models.DateTimeField(null=True, blank=True)
    # Off: the assignment closes at the due date (each student's own, with an
    # extension), so nothing can be started, turned in or unsubmitted after it.
    accept_late = models.BooleanField(default=True)
    # How many times a student may turn the work in again after the first
    # time.  Empty: as often as they like; 0: they turn it in once.
    max_resubmits = models.PositiveSmallIntegerField(null=True, blank=True)
    points = models.PositiveIntegerField(default=100)
    # Automatic checks (apps.courses.checks): run on a student's saved lab
    # when they turn it in, and before that if ``checks_visible``.
    checks = models.JSONField(default=list, blank=True)
    checks_visible = models.BooleanField(default=True)
    status = models.CharField(
        max_length=10, choices=AssignmentStatus.choices, default=AssignmentStatus.DRAFT)
    published_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.title


class SubmissionStatus(models.TextChoices):
    IN_PROGRESS = "in_progress", "In progress"
    # Turned in: the lab is locked until the student unsubmits or it's returned.
    SUBMITTED = "submitted", "Turned in"
    # Graded and handed back; the student may keep working and turn it in again.
    RETURNED = "returned", "Returned"


class Submission(models.Model):
    """
    One student's work on an assignment: their own lab, copied from the
    starter when they start, and where it stands.

    The lab belongs to the student.  If they delete it while working, ``lab``
    becomes empty and starting again gives them a fresh copy.  Removing the
    submission (e.g. the assignment is deleted) keeps the lab.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    assignment = models.ForeignKey(Assignment, on_delete=models.CASCADE, related_name="submissions")
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="submissions")
    lab = models.OneToOneField(
        "labs.Lab", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="assignment_submission")
    status = models.CharField(
        max_length=12, choices=SubmissionStatus.choices, default=SubmissionStatus.IN_PROGRESS)
    started_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    # How often it was turned in, counted against the assignment's
    # ``max_resubmits`` plus what the instructor allowed this student on top.
    turn_ins = models.PositiveIntegerField(default=0)
    extra_resubmits = models.PositiveSmallIntegerField(default=0)
    # Set when the work is returned (or graded as missing, when it is past
    # due and was never turned in); shown to the student from then on.
    grade = models.PositiveIntegerField(null=True, blank=True)
    feedback = models.TextField(blank=True, default="")
    returned_at = models.DateTimeField(null=True, blank=True)
    graded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    # The last run of the assignment's automatic checks on this lab:
    # [{id, passed, earned, detail}], points earned of the checks' total.
    check_results = models.JSONField(default=list, blank=True)
    check_score = models.PositiveIntegerField(null=True, blank=True)
    check_total = models.PositiveIntegerField(null=True, blank=True)
    check_error = models.CharField(max_length=300, blank=True, default="")
    checked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["started_at"]
        constraints = [
            models.UniqueConstraint(fields=["assignment", "student"], name="unique_assignment_student"),
        ]

    def __str__(self) -> str:
        return f"{self.student} — {self.assignment}"

    @property
    def locked(self) -> bool:
        """A turned-in lab can't be changed until it is unsubmitted or returned."""
        return self.status == SubmissionStatus.SUBMITTED

    @property
    def due_at(self):
        """This student's due date: their extension's if they have one.

        Views that list many submissions set ``_due_at`` up front (see
        ``extension_dates``) so this doesn't query once per row.
        """
        if not hasattr(self, "_due_at"):
            self._due_at = student_due_at(self.assignment, self.student_id)
        return self._due_at

    @property
    def late(self) -> bool:
        due = self.due_at
        return bool(due and self.submitted_at and self.submitted_at > due)

    @property
    def turn_ins_left(self):
        """How many more times the student may turn it in (None: no limit)."""
        limit = self.assignment.max_resubmits
        if limit is None:
            return None
        return max(0, 1 + limit + self.extra_resubmits - self.turn_ins)

    @property
    def never_started(self) -> bool:
        """The row only holds a grade for missing work: the student has no lab."""
        return (self.status == SubmissionStatus.IN_PROGRESS and self.lab_id is None
                and self.returned_at is not None)


class Extension(models.Model):
    """A later due date for one student on one assignment."""

    assignment = models.ForeignKey(Assignment, on_delete=models.CASCADE, related_name="extensions")
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="extensions")
    due_at = models.DateTimeField()
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["assignment", "student"], name="unique_extension"),
        ]

    def __str__(self) -> str:
        return f"{self.student} — {self.assignment} until {self.due_at:%Y-%m-%d %H:%M}"


def extension_dates(assignment_ids, student_ids=None) -> dict:
    """{(assignment_id, student_id): extended due date} for these assignments."""
    qs = Extension.objects.filter(assignment_id__in=list(assignment_ids))
    if student_ids is not None:
        qs = qs.filter(student_id__in=list(student_ids))
    return {(a, s): due for a, s, due in qs.values_list("assignment_id", "student_id", "due_at")}


def prime_due_dates(subs) -> None:
    """Set each submission's ``due_at`` (extensions included) with one query."""
    subs = [s for s in subs if s is not None]
    dates = extension_dates({s.assignment_id for s in subs}, {s.student_id for s in subs})
    for s in subs:
        s._due_at = effective_due_at(s.assignment, dates.get((s.assignment_id, s.student_id)))


def effective_due_at(assignment: Assignment, extended):
    """The later of the assignment's due date and an extension's.

    An extension only ever gives more time: if the assignment's own date is
    moved past it, the assignment's date wins.  With no due date on the
    assignment there's nothing to extend.
    """
    if assignment.due_at is None:
        return None
    return max(extended, assignment.due_at) if extended else assignment.due_at


def student_due_at(assignment: Assignment, student_id):
    """When ``student_id``'s work on ``assignment`` is due (None: no due date)."""
    if assignment.due_at is None:
        return None
    extended = Extension.objects.filter(
        assignment=assignment, student_id=student_id).values_list("due_at", flat=True).first()
    return effective_due_at(assignment, extended)


def turn_in_block(assignment: Assignment, sub: Submission) -> str | None:
    """
    Why the student can't turn their work in (or take it back) now:
    "closed" past the due date of an assignment that takes no late work,
    "limit" when every turn-in is used, or None when they can.
    """
    if not assignment.accept_late and sub.due_at and sub.due_at < timezone.now():
        return "closed"
    return "limit" if sub.turn_ins_left == 0 else None


# ── Announcements ─────────────────────────────────────────────────────────────

class Announcement(models.Model):
    """A message from the instructor to everyone in a course."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="announcements")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["course", "-created_at"], name="announce_course_created")]

    def __str__(self) -> str:
        return self.title
