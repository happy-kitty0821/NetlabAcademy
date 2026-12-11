"""
apps.courses.assignment_serializers
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
"""

from __future__ import annotations

import copy

from django.utils import timezone
from rest_framework import serializers

from apps.labs.models import Lab

from . import checks as lab_checks
from .models import Assignment, AssignmentStatus, Submission, SubmissionStatus
from .serializers import PersonSerializer, can_manage


_WHEN = serializers.DateTimeField()


def empty_canvas() -> dict:
    return {"nodes": [], "edges": []}


def submission_state(sub: Submission | None, assignment: Assignment, now=None, due_at=None) -> str:
    """
    not_started / in_progress / submitted / returned, plus "missing" when
    overdue.  Overdue means past the student's own due date: an extension's
    if they have one.  Without a submission, pass ``due_at`` for a student
    with an extension.
    """
    if sub is None or sub.status == SubmissionStatus.IN_PROGRESS:
        now = now or timezone.now()
        due = sub.due_at if sub is not None else (due_at or assignment.due_at)
        if due and due < now:
            return "missing"
        return "not_started" if sub is None or sub.never_started else SubmissionStatus.IN_PROGRESS
    return sub.status


class SubmissionSerializer(serializers.ModelSerializer):
    """
    A student's work on an assignment.  ``grade`` and ``feedback`` are only
    shown to the student once the work has been returned at least once;
    the course's managers always see them.
    """

    student = PersonSerializer(read_only=True)
    lab_id = serializers.UUIDField(source="lab.id", read_only=True, default=None)
    lab_name = serializers.CharField(source="lab.name", read_only=True, default=None)
    locked = serializers.BooleanField(read_only=True)
    late = serializers.BooleanField(read_only=True)
    state = serializers.SerializerMethodField()
    suggested_grade = serializers.SerializerMethodField()
    due_at = serializers.DateTimeField(read_only=True)
    extension_due_at = serializers.SerializerMethodField()
    turn_ins_left = serializers.IntegerField(read_only=True, allow_null=True)

    class Meta:
        model = Submission
        fields = [
            "id", "student", "status", "state", "lab_id", "lab_name", "locked", "late",
            "started_at", "submitted_at", "grade", "feedback", "returned_at",
            "check_results", "check_score", "check_total", "check_error", "checked_at",
            "suggested_grade", "due_at", "extension_due_at", "turn_ins", "turn_ins_left",
        ]
        read_only_fields = fields

    def get_state(self, obj: Submission) -> str:
        return submission_state(obj, obj.assignment)

    def get_extension_due_at(self, obj: Submission):
        """The student's own due date when an extension moved it, else None."""
        due = obj.due_at
        return _WHEN.to_representation(due) if due and due != obj.assignment.due_at else None

    def get_suggested_grade(self, obj: Submission):
        """The grade the checks suggest: their score scaled to the assignment's points."""
        if not obj.check_total:
            return None
        return round(obj.assignment.points * (obj.check_score or 0) / obj.check_total)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if not can_manage(user, instance.assignment.course):
            if instance.returned_at is None:
                data["grade"] = None
                data["feedback"] = ""
            # Students see check results once returned, or before if allowed.
            data["suggested_grade"] = None
            if not (instance.assignment.checks_visible or instance.returned_at):
                data.update(check_results=[], check_score=None, check_total=None,
                            check_error="", checked_at=None)
        return data


class AssignmentSerializer(serializers.ModelSerializer):
    """
    An assignment.  Managers also get ``counts``; students get
    ``my_submission`` (their own work, or ``None`` before they start).

    ``starter_lab_id`` picks the lab students start from: one of the
    caller's own labs or a shared lab, or ``null`` for an empty canvas.
    Its canvas is copied when chosen.
    """

    course_id = serializers.UUIDField(source="course.id", read_only=True)
    course_name = serializers.CharField(source="course.name", read_only=True)
    starter_lab = serializers.SerializerMethodField()
    starter_lab_id = serializers.UUIDField(write_only=True, required=False, allow_null=True)
    starter_device_count = serializers.SerializerMethodField()
    starter_devices = serializers.SerializerMethodField()
    checks = serializers.JSONField(required=False)
    counts = serializers.SerializerMethodField()
    my_submission = serializers.SerializerMethodField()
    my_due_at = serializers.SerializerMethodField()

    class Meta:
        model = Assignment
        fields = [
            "id", "course_id", "course_name", "title", "instructions",
            "starter_lab", "starter_lab_id", "starter_device_count", "starter_devices",
            "due_at", "accept_late", "max_resubmits", "points", "checks", "checks_visible", "status", "published_at",
            "counts", "my_submission", "my_due_at", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "published_at", "created_at", "updated_at"]

    def _user(self):
        request = self.context.get("request")
        return getattr(request, "user", None)

    def get_starter_lab(self, obj: Assignment):
        lab = obj.starter_lab
        return {"id": str(lab.id), "name": lab.name} if lab else None

    def get_starter_device_count(self, obj: Assignment) -> int:
        return len((obj.starter_topology or {}).get("nodes", []))

    def get_starter_devices(self, obj: Assignment):
        """The starting lab's devices, which checks can name (managers only)."""
        if not can_manage(self._user(), obj.course):
            return []
        return lab_checks.canvas_devices(obj.starter_topology)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not can_manage(self._user(), instance.course):
            # Students see what each check is about, not what it looks for.
            data["checks"] = lab_checks.public_checks(instance.checks or [], instance.starter_topology)
        return data

    def validate(self, attrs):
        """Checks must name devices of the starting lab (the new one, if it changes)."""
        sending = "checks" in attrs
        starter_changes = "starter_lab_id" in attrs
        if not sending and not (starter_changes and self.instance and self.instance.checks):
            return attrs
        if starter_changes:
            lab = attrs["starter_lab_id"]
            canvas = lab.topology if lab else empty_canvas()
        else:
            canvas = self.instance.starter_topology if self.instance else empty_canvas()
        raw = attrs["checks"] if sending else self.instance.checks
        try:
            attrs["checks"] = lab_checks.clean_checks(raw, canvas)
        except serializers.ValidationError as exc:
            if sending:
                raise serializers.ValidationError({"checks": exc.detail}) from None
            raise serializers.ValidationError({"starter_lab_id": [
                "The new starting lab is missing a device the checks use. "
                "Change or remove those checks first."]}) from None
        return attrs

    def get_counts(self, obj: Assignment):
        """Filled in by the view for managers (needs the course roster)."""
        return self.context.get("counts", {}).get(obj.pk)

    def get_my_due_at(self, obj: Assignment):
        """A student's own due date (an extension's, if they have one); None for managers."""
        my_due = self.context.get("my_due")
        if my_due is None:
            return None
        due = my_due.get(obj.pk, obj.due_at)
        return _WHEN.to_representation(due) if due else None

    def get_my_submission(self, obj: Assignment):
        mine = self.context.get("mine")
        if mine is None:
            return None
        sub = mine.get(obj.pk)
        if sub is None:
            return None
        return SubmissionSerializer(sub, context=self.context).data

    def validate_title(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Give the assignment a title.")
        return value

    def validate_instructions(self, value: str) -> str:
        return value.strip()

    def validate_points(self, value: int) -> int:
        if not 1 <= value <= 1000:
            raise serializers.ValidationError("Points must be between 1 and 1000.")
        return value

    def validate_max_resubmits(self, value):
        if value is not None and value > 100:
            raise serializers.ValidationError("Allow up to 100 resubmissions, or don't set a limit.")
        return value

    def validate_starter_lab_id(self, value):
        if value is None:
            return None
        lab = Lab.objects.visible_to(self._user()).filter(pk=value).first()
        if lab is None or (lab.owner_id != self._user().pk and not lab.is_shared):
            raise serializers.ValidationError("Choose one of your labs or a shared lab.")
        return lab

    def _apply_starter(self, validated_data):
        if "starter_lab_id" in validated_data:
            lab = validated_data.pop("starter_lab_id")
            validated_data["starter_lab"] = lab
            validated_data["starter_topology"] = (
                copy.deepcopy(lab.topology) if lab else empty_canvas())

    def _apply_status(self, validated_data, instance=None):
        published = validated_data.get("status") == AssignmentStatus.PUBLISHED
        if published and (instance is None or instance.published_at is None):
            validated_data["published_at"] = timezone.now()

    def create(self, validated_data):
        self._apply_starter(validated_data)
        self._apply_status(validated_data)
        validated_data.setdefault("starter_topology", empty_canvas())
        return super().create(validated_data)

    def update(self, instance, validated_data):
        self._apply_starter(validated_data)
        self._apply_status(validated_data, instance)
        return super().update(instance, validated_data)


class GradeSerializer(serializers.Serializer):
    """
    Return a student's work: an optional grade (0–points) and feedback.
    ``allow_resubmit`` gives a student who has no turn-ins left one more.
    """

    grade = serializers.IntegerField(min_value=0, allow_null=True, required=False)
    feedback = serializers.CharField(allow_blank=True, required=False, max_length=5000)
    allow_resubmit = serializers.BooleanField(required=False, default=False)

    def validate_grade(self, value):
        points = self.context["assignment"].points
        if value is not None and value > points:
            raise serializers.ValidationError(f"The grade can't be more than {points}.")
        return value
