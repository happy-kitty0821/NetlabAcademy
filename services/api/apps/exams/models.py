"""
apps.exams.models
~~~~~~~~~~~~~~~~~
The question bank, and the exams courses set from it.

    Question          an entry in the bank: who wrote it, its topic, its status
    QuestionVersion   what it asks and the answer; never changed once saved
    Exam              a course's exam and its rules
    ExamQuestion      one question of an exam, pinned to a version
    ExamAllowance     one student's extra time, attempts or later closing
    ExamAttempt       one student's go at an exam
    AttemptItem       one question of an attempt, as it was shown, and the answer
    QuestionLab       the lab a lab question starts from
    PacketCapture     packets of a lab, shown with a question
    AttemptLab        one student's lab for such a question, and its check results
    QuestionReview    one step of having a question reviewed by a colleague
    GradeChange       points an instructor changed by hand, and why

Editing a question saves a new ``QuestionVersion``.  Exams and attempts point
at the version they were set with, so an edit never changes an exam that is
already running or a result that has been given.
"""

from __future__ import annotations

import uuid

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q


class QuestionKind(models.TextChoices):
    SINGLE = "single", "Single answer"
    MULTIPLE = "multiple", "Multiple select"
    TRUE_FALSE = "true_false", "True or false"
    # What these store is described in apps.exams.kinds.
    MATCH = "match", "Drag and drop"
    ORDER = "order", "Put in order"
    BLANK = "blank", "Fill in the blank"
    SUBNET = "subnet", "Subnetting problem"
    # A lab to configure or repair, graded by automatic checks (apps.exams.labs).
    LAB = "lab", "Lab"
    # What an AI assistant answered, written by the author: the student says
    # which parts are correct, risky or wrong.
    AI_ANSWER = "ai_answer", "AI answer"


class QuestionStatus(models.TextChoices):
    DRAFT = "draft", "Draft"              # being written; can't be used in an exam
    REVIEW = "review", "In review"        # a colleague was asked to look at it
    PUBLISHED = "published", "Published"
    ARCHIVED = "archived", "Archived"     # kept for old exams; can't be added to new ones


class Difficulty(models.TextChoices):
    EASY = "easy", "Easy"
    MEDIUM = "medium", "Medium"
    HARD = "hard", "Hard"


class Question(models.Model):
    """
    An entry in the question bank.

    Its author and administrators may change it.  ``shared`` lets every other
    instructor see it, use it in their exams and copy it.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="questions")
    status = models.CharField(
        max_length=10, choices=QuestionStatus.choices, default=QuestionStatus.DRAFT)
    shared = models.BooleanField(default=False)
    # A blueprint and one of its domains (apps.exams.blueprints); empty for
    # questions that aren't tied to a certification.
    track = models.CharField(max_length=20, blank=True, default="")
    domain = models.CharField(max_length=10, blank=True, default="")
    # Free text such as "OSPF" or "Subnetting"; results are broken down by it.
    topic = models.CharField(max_length=80, blank=True, default="")
    difficulty = models.CharField(
        max_length=10, choices=Difficulty.choices, default=Difficulty.MEDIUM)
    # Who was asked to review it, while its status says so.
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="questions_to_review")
    current = models.ForeignKey(
        "QuestionVersion", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["author", "status"], name="question_author_status"),
            models.Index(fields=["track", "domain"], name="question_track_domain"),
        ]

    def __str__(self) -> str:
        return self.current.prompt[:60] if self.current else str(self.pk)


class QuestionLab(models.Model):
    """
    The lab a lab question starts from: a copy of the author's lab, so later
    changes to that one don't reach the question.  Versions with the same
    starting lab share the row; it is a table of its own because a canvas is
    far bigger than the rest of a question, which is read all the time.
    """

    topology = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)


class PacketCapture(models.Model):
    """
    Packets an instructor kept from a running lab to show with a question
    (``apps.exams.captures``).  Its packets never change, so every question
    and version that shows it shares the row.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="packet_captures")
    # For instructors only: it may give the answer away.
    name = models.CharField(max_length=100)
    # Decoded packets, as simulation_adapter.capture_copy makes them.
    packets = models.JSONField()
    packet_count = models.PositiveIntegerField()
    # Off once its owner deleted it, when a question still shows it.
    listed = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.name


class QuestionVersion(models.Model):
    """
    What a question asks.  Rows are only ever added.

    ``options`` is [{"id", "text"}] in the author's order and ``answer`` the
    ids of the correct ones.  The ids are random, so neither they nor their
    order hint at the answer when the options are shuffled.

    For the kinds in ``apps.exams.kinds`` the options are items or fields to
    fill in, and ``config`` has the rest (the targets, the fields' types).

    A lab question has no options; ``config`` has its automatic checks, the lab
    it was made from (id and name) and the devices in it, ``starting_lab`` the
    lab itself.
    """

    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="versions")
    number = models.PositiveIntegerField()
    kind = models.CharField(max_length=12, choices=QuestionKind.choices)
    prompt = models.TextField()
    # Console output or a configuration shown with the question.
    exhibit = models.TextField(blank=True, default="")
    # A network diagram shown with it (apps.exams.diagrams), or {}.
    diagram = models.JSONField(default=dict, blank=True)
    # A packet capture shown with it.
    capture = models.ForeignKey(
        PacketCapture, on_delete=models.PROTECT, null=True, blank=True, related_name="versions")
    options = models.JSONField()
    answer = models.JSONField()
    config = models.JSONField(default=dict, blank=True)
    starting_lab = models.ForeignKey(
        QuestionLab, on_delete=models.PROTECT, null=True, blank=True, related_name="versions")
    explanation = models.TextField(blank=True, default="")
    # Off for options that only make sense in order ("All of the above").
    shuffle = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-number"]
        constraints = [
            models.UniqueConstraint(fields=["question", "number"], name="unique_question_version"),
        ]

    def __str__(self) -> str:
        return f"{self.prompt[:60]} (v{self.number})"


class ReviewAction(models.TextChoices):
    REQUESTED = "requested", "Asked for a review"
    WITHDRAWN = "withdrawn", "Took the request back"
    APPROVED = "approved", "Approved"
    RETURNED = "returned", "Sent back"


class QuestionReview(models.Model):
    """One step of a question's review.  Rows are only ever added."""

    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="reviews")
    version = models.ForeignKey(QuestionVersion, on_delete=models.CASCADE, related_name="+")
    action = models.CharField(max_length=10, choices=ReviewAction.choices)
    by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    # Who was asked, when ``action`` is a request.
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    comment = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]


class ExamStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    PUBLISHED = "published", "Published"


class Feedback(models.TextChoices):
    """When a student sees which answers were right, and the explanations."""

    EACH = "each", "After each question"
    SUBMIT = "submit", "When they submit"
    CLOSE = "close", "When the exam closes"
    SCORE = "score", "Never (score only)"


class ScorePolicy(models.TextChoices):
    BEST = "best", "Best attempt"
    LATEST = "latest", "Latest attempt"


class Exam(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    course = models.ForeignKey("courses.Course", on_delete=models.CASCADE, related_name="exams")
    title = models.CharField(max_length=200)
    instructions = models.TextField(blank=True, default="")
    status = models.CharField(max_length=10, choices=ExamStatus.choices, default=ExamStatus.DRAFT)
    published_at = models.DateTimeField(null=True, blank=True)

    opens_at = models.DateTimeField(null=True, blank=True)
    closes_at = models.DateTimeField(null=True, blank=True)
    time_limit = models.PositiveIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(600)],
        help_text="Minutes; empty for no limit.")
    max_attempts = models.PositiveIntegerField(
        null=True, blank=True, default=1, validators=[MinValueValidator(1), MaxValueValidator(100)],
        help_text="Empty for as many as they like.")
    score_policy = models.CharField(
        max_length=10, choices=ScorePolicy.choices, default=ScorePolicy.BEST)

    # Ask each student this many of the exam's questions, drawn at random
    # with the same mix of topics; empty asks all of them.
    draw_count = models.PositiveIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1)])
    # A certification (apps.exams.blueprints): the draw follows its domain
    # weights instead, and results show a score for each domain.
    blueprint = models.CharField(max_length=20, blank=True, default="")
    # As in a Cisco exam: one question at a time, and no way back to it.
    one_way = models.BooleanField(default=False)
    shuffle_questions = models.BooleanField(default=True)
    shuffle_options = models.BooleanField(default=True)
    # Some credit for an answer that is partly right.
    partial_credit = models.BooleanField(default=False)
    feedback = models.CharField(max_length=10, choices=Feedback.choices, default=Feedback.SUBMIT)

    # In the gradebook, worth ``points``.  Off for practice.
    graded = models.BooleanField(default=True)
    points = models.PositiveIntegerField(
        default=100, validators=[MinValueValidator(1), MaxValueValidator(1000)])
    pass_percent = models.PositiveIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(100)])

    # The exam page refuses copying and pasting (``lock_copy``), and minds the
    # student leaving it for another tab or window (``lock_tabs``).  Each time
    # is a warning; at ``lock_limit`` warnings the server hands the attempt in.
    # Empty only warns.
    lock_copy = models.BooleanField(default=False)
    lock_tabs = models.BooleanField(default=False)
    lock_limit = models.PositiveIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(20)])

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.title


class ExamQuestion(models.Model):
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name="exam_questions")
    version = models.ForeignKey(QuestionVersion, on_delete=models.PROTECT, related_name="exam_uses")
    # The same question twice in one exam would be a mistake.
    question = models.ForeignKey(Question, on_delete=models.PROTECT, related_name="exam_uses")
    position = models.PositiveIntegerField()
    points = models.PositiveIntegerField(
        default=1, validators=[MinValueValidator(1), MaxValueValidator(100)])
    # A question found to be wrong after students took the exam: it no longer
    # counts, and every attempt is scored again without it.
    excluded = models.BooleanField(default=False)

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["exam", "question"], name="unique_exam_question"),
        ]


class ExamAllowance(models.Model):
    """What one student gets beyond the exam's rules."""

    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name="allowances")
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="exam_allowances")
    extra_minutes = models.PositiveIntegerField(default=0)
    extra_attempts = models.PositiveIntegerField(default=0)
    closes_at = models.DateTimeField(null=True, blank=True)
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["exam", "student"], name="unique_exam_allowance"),
        ]


class AttemptStatus(models.TextChoices):
    IN_PROGRESS = "in_progress", "In progress"
    SUBMITTED = "submitted", "Submitted"


class ExamAttempt(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name="attempts")
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="exam_attempts")
    number = models.PositiveIntegerField()
    status = models.CharField(
        max_length=12, choices=AttemptStatus.choices, default=AttemptStatus.IN_PROGRESS)
    # What the questions and options were drawn and shuffled with.
    seed = models.CharField(max_length=32)
    # The question a one-way exam is at.
    position = models.PositiveIntegerField(default=1)
    started_at = models.DateTimeField()
    # When the server closes it: the time limit or the exam's closing,
    # whichever is first.  Empty when there is neither.
    deadline = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    # Closed by the server at the deadline rather than by the student.
    timed_out = models.BooleanField(default=False)
    earned = models.FloatField(null=True, blank=True)
    possible = models.PositiveIntegerField(null=True, blank=True)
    percent = models.FloatField(null=True, blank=True)
    # Facts for the instructor, not evidence of anything by themselves.
    times_opened = models.PositiveIntegerField(default=0)
    times_left = models.PositiveIntegerField(default=0)
    # What the exam's locks counted: how many warnings, when each was given and
    # what for ([{"what", "at"}]), and whether they ended the attempt.
    warnings = models.PositiveIntegerField(default=0)
    warning_log = models.JSONField(default=list, blank=True)
    locked_out = models.BooleanField(default=False)

    class Meta:
        ordering = ["number"]
        constraints = [
            models.UniqueConstraint(fields=["exam", "student", "number"], name="unique_attempt_number"),
            models.UniqueConstraint(
                fields=["exam", "student"], condition=Q(status="in_progress"),
                name="one_open_attempt"),
        ]
        indexes = [models.Index(fields=["status", "deadline"], name="attempt_status_deadline")]

    def __str__(self) -> str:
        return f"{self.student} — {self.exam} #{self.number}"


class AttemptItem(models.Model):
    attempt = models.ForeignKey(ExamAttempt, on_delete=models.CASCADE, related_name="items")
    position = models.PositiveIntegerField()
    exam_question = models.ForeignKey(
        ExamQuestion, on_delete=models.RESTRICT, related_name="attempt_items")
    # Option ids in the order this student sees them.
    option_order = models.JSONField()
    # The numbers this student got (subnetting problems).
    params = models.JSONField(default=dict, blank=True)
    answer = models.JSONField(default=list, blank=True)
    answered_at = models.DateTimeField(null=True, blank=True)
    flagged = models.BooleanField(default=False)
    # Feedback after each question: set when the student checked the answer,
    # which fixes it.
    checked_at = models.DateTimeField(null=True, blank=True)
    # 0 to 1, set when the attempt is submitted (or the answer is checked).
    credit = models.FloatField(null=True, blank=True)
    # What it was before an instructor changed the points by hand (GradeChange).
    auto_credit = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["attempt", "position"], name="unique_attempt_position"),
        ]


class AttemptLab(models.Model):
    """
    A student's lab for a lab question.  It isn't one of their labs
    (``labs.Lab``): it can only be reached through the attempt, so it is never
    listed, copied or shared, and stops changing when the attempt does.
    """

    item = models.OneToOneField(AttemptItem, on_delete=models.CASCADE, related_name="lab")
    topology = models.JSONField()
    opened_at = models.DateTimeField(auto_now_add=True)
    saved_at = models.DateTimeField(null=True, blank=True)
    # What the automatic checks found on the saved lab:
    # [{"id", "passed", "earned", "detail"}], and why it couldn't start, if it couldn't.
    results = models.JSONField(default=list, blank=True)
    error = models.TextField(blank=True, default="")
    # Set while the checks run, so two requests don't both run them.
    grading_since = models.DateTimeField(null=True, blank=True)


class GradeChange(models.Model):
    """
    An instructor changed the points of one question of an attempt.  Rows are
    only ever added: together they are the attempt's grading history.
    """

    attempt = models.ForeignKey(ExamAttempt, on_delete=models.CASCADE, related_name="grade_changes")
    item = models.ForeignKey(AttemptItem, on_delete=models.CASCADE, related_name="grade_changes")
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    reason = models.TextField()
    old_points = models.FloatField()
    new_points = models.FloatField()
    # What the question was worth then.
    possible = models.PositiveIntegerField()
    # The attempt's score before and after.
    old_percent = models.FloatField()
    new_percent = models.FloatField()
    # Back to the points the question was graded with automatically.
    automatic = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
