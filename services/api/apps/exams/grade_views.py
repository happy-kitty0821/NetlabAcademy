"""
apps.exams.grade_views
~~~~~~~~~~~~~~~~~~~~~~
Changing the points of one question in one student's attempt by hand.

    PUT   attempts/<id>/items/<position>/points/   {"points", "reason"}
              ``points`` null goes back to the automatic ones

The course's managers only, once the attempt is handed in and graded, and
always with a reason.  Every change is kept (``GradeChange``) and nothing in
the API edits or removes one.  The student is told, and sees the reason with
the question whenever the exam shows its answers.
"""

from __future__ import annotations

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.courses.serializers import can_manage

from . import engine, notices
from .attempt_views import attempt_data, attempts_with_details, readable_attempt
from .models import AttemptItem, AttemptStatus, ExamAttempt, GradeChange


class PointsInput(serializers.Serializer):
    points = serializers.FloatField(min_value=0, allow_null=True)
    reason = serializers.CharField(max_length=1000)

    def validate_points(self, points):
        if points is not None and points != points:      # "nan"
            raise serializers.ValidationError("A valid number is required.")
        return points


class AttemptPointsView(APIView):
    permission_classes = [IsAuthenticated]

    def put(self, request, attempt_id, position):
        attempt = readable_attempt(request.user, attempt_id)
        if not can_manage(request.user, attempt.exam.course):
            raise PermissionDenied("Only the course's instructor can change points.")
        data = PointsInput(data=request.data)
        data.is_valid(raise_exception=True)
        with transaction.atomic():
            locked = ExamAttempt.objects.select_for_update().get(pk=attempt.pk)
            item = get_object_or_404(
                AttemptItem.objects.select_related("exam_question"), attempt=locked, position=position)
            change_points(request.user, locked, item, **data.validated_data)
        attempt = attempts_with_details().get(pk=attempt.pk)
        notices.points_changed(attempt, request.user)
        return Response(attempt_data(request, attempt))


def change_points(user, attempt, item, points: float | None, reason: str) -> None:
    """Give the question these points (None: the automatic ones), total the attempt and keep a record."""
    if attempt.status != AttemptStatus.SUBMITTED:
        raise ValidationError({"detail": ["The student is still taking this exam."]})
    worth = item.exam_question.points
    if item.exam_question.excluded:
        raise ValidationError({"detail": ["This question doesn't count in this exam, so its points can't change."]})
    if attempt.percent is None or item.credit is None:
        raise ValidationError({"detail": ["This attempt is still being graded. Try again in a moment."]})
    if points is not None and points > worth:
        raise ValidationError({"points": [f"This question is worth {worth} at most."]})
    if points is None and item.auto_credit is None:
        raise ValidationError({"points": ["These points haven't been changed."]})
    old_points, old_percent = round(item.credit * worth, 2), attempt.percent
    if points is not None and round(points, 2) == old_points:
        raise ValidationError({"points": ["The question already has these points."]})

    automatic = item.credit if item.auto_credit is None else item.auto_credit
    item.credit = automatic if points is None else round(points, 2) / worth
    item.auto_credit = None if points is None else automatic
    item.save(update_fields=["credit", "auto_credit"])
    engine.score(attempt)
    attempt.save(update_fields=["earned", "possible", "percent"])
    GradeChange.objects.create(
        attempt=attempt, item=item, changed_by=user, reason=reason,
        old_points=old_points, new_points=round(item.credit * worth, 2), possible=worth,
        old_percent=old_percent, new_percent=attempt.percent, automatic=points is None)
