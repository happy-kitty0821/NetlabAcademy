"""
apps.exams.attempt_views
~~~~~~~~~~~~~~~~~~~~~~~~
Taking an exam, and looking at an attempt afterwards.

    POST  <exam>/start/                          start, or carry on with the open attempt
    GET   attempts/<id>/                         the attempt: its questions while it runs,
                                                 its result once it is submitted
    PATCH attempts/<id>/items/<position>/        save an answer or a flag
    POST  attempts/<id>/items/<position>/check/  see if it's right (feedback after each question)
    POST  attempts/<id>/submit/                  hand it in
    POST  attempts/<id>/left/                    the student left the page

Correct answers and explanations are only put in a response once the exam's
feedback setting allows it.  A student only ever reaches their own attempts;
the course's managers can read anyone's finished ones.
"""

from __future__ import annotations

from math import ceil

from django.db import transaction
from django.db.models import F
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.courses.models import CourseStatus
from apps.courses.serializers import PersonSerializer, can_manage

from . import engine, notices
from .blueprints import domain_name
from .exam_serializers import attempt_summary
from .exam_views import visible_exam
from .models import AttemptStatus, ExamAttempt, ExamStatus, Feedback, QuestionKind


def _item_data(item, *, reveal: bool) -> dict:
    """One question as the student sees it; ``reveal`` adds what was right."""
    eq, version = item.exam_question, item.exam_question.version
    texts = {o["id"]: o["text"] for o in version.options}
    data = {
        "position": item.position,
        "kind": version.kind,
        "prompt": version.prompt,
        "exhibit": version.exhibit,
        "options": [{"id": oid, "text": texts[oid]} for oid in item.option_order],
        "choose": len(version.answer) if version.kind == QuestionKind.MULTIPLE else 1,
        "points": eq.points,
        "answer": item.answer,
        "flagged": item.flagged,
        "checked": item.checked_at is not None,
        "result": None,
    }
    if reveal:
        data["result"] = {
            "correct": version.answer,
            "credit": item.credit,
            "explanation": version.explanation,
            "topic": engine.topic_label(eq.question),
            "domain": domain_name(eq.question.track, eq.question.domain),
            "excluded": eq.excluded,
        }
    return data


def _attempt_data(request, attempt: ExamAttempt) -> dict:
    exam, now = attempt.exam, timezone.now()
    manager = can_manage(request.user, exam.course)
    done = attempt.status == AttemptStatus.SUBMITTED
    released = done and (manager or engine.answers_released(exam, now))
    items = list(attempt.items.select_related("exam_question__version", "exam_question__question"))
    data = {
        **attempt_summary(exam, attempt),
        "exam": {
            "id": str(exam.pk), "title": exam.title, "course_id": str(exam.course_id),
            "course_name": exam.course.name, "feedback": exam.feedback, "closes_at": exam.closes_at,
            "pass_percent": exam.pass_percent, "partial_credit": exam.partial_credit,
        },
        "student": PersonSerializer(attempt.student).data,
        "is_mine": attempt.student_id == request.user.pk,
        # The browser counts down from this, so a wrong clock doesn't matter.
        # Rounded up, so a page that submits at zero does so at the deadline, not before.
        "seconds_left": (max(0, ceil((attempt.deadline - now).total_seconds()))
                         if attempt.deadline and not done else None),
        "released": released,
        "question_count": len(items),
        "items": [],
        "topics": [],
    }
    if not done:
        data["items"] = [_item_data(i, reveal=i.checked_at is not None) for i in items]
    elif released:
        data["items"] = [_item_data(i, reveal=True) for i in items]
    if released or (done and exam.feedback == Feedback.SCORE):
        data["topics"] = engine.by_topic(items)
    return data


def _attempts():
    return ExamAttempt.objects.select_related("exam__course__instructor", "student")


def readable_attempt(user, attempt_id) -> ExamAttempt:
    attempt = get_object_or_404(_attempts(), pk=attempt_id)
    if can_manage(user, attempt.exam.course):
        return attempt
    if attempt.student_id == user.pk and attempt.exam.status == ExamStatus.PUBLISHED:
        return attempt
    raise NotFound("Attempt not found.")


def open_attempt(user, attempt_id) -> ExamAttempt:
    """The student's own running attempt, locked; call inside a transaction."""
    attempt = get_object_or_404(
        _attempts().select_for_update(of=("self",)), pk=attempt_id, student=user)
    late = attempt.deadline is not None and timezone.now() > attempt.deadline + engine.GRACE
    if attempt.status != AttemptStatus.IN_PROGRESS or late:
        raise ValidationError({"detail": ["This attempt is finished, so answers can't change."]})
    return attempt


class ExamStartView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, exam_id):
        exam = visible_exam(request.user, exam_id)
        if not exam.course.enrollments.filter(student=request.user).exists():
            raise PermissionDenied("Only the course's students take its exams.")
        if exam.course.status == CourseStatus.ARCHIVED:
            raise ValidationError({"detail": ["This course is archived, so its exams are closed."]})
        attempt, created = engine.start_attempt(exam, request.user)
        return Response({"id": str(attempt.pk)},
                        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class AttemptView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, attempt_id):
        attempt = readable_attempt(request.user, attempt_id)
        engine.close_overdue(ExamAttempt.objects.filter(pk=attempt.pk))
        attempt = readable_attempt(request.user, attempt_id)
        if attempt.status == AttemptStatus.IN_PROGRESS:
            if attempt.student_id != request.user.pk:
                raise ValidationError({"detail": ["The student is still taking this exam."]})
            ExamAttempt.objects.filter(pk=attempt.pk).update(times_opened=F("times_opened") + 1)
        return Response(_attempt_data(request, attempt))


class ItemInput(serializers.Serializer):
    answer = serializers.ListField(
        child=serializers.CharField(max_length=12), required=False, max_length=10)
    flagged = serializers.BooleanField(required=False)


class AttemptItemView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, attempt_id, position):
        data = ItemInput(data=request.data)
        data.is_valid(raise_exception=True)
        with transaction.atomic():
            attempt = open_attempt(request.user, attempt_id)
            item = get_object_or_404(
                attempt.items.select_related("exam_question__version"), position=position)
            if "answer" in data.validated_data:
                if item.checked_at is not None:
                    raise ValidationError(
                        {"answer": ["You have checked this answer, so it can't change."]})
                item.answer = engine.clean_answer(
                    item.exam_question.version, data.validated_data["answer"])
                item.answered_at = timezone.now()
            item.flagged = data.validated_data.get("flagged", item.flagged)
            item.save(update_fields=["answer", "answered_at", "flagged"])
        return Response({"position": item.position, "answer": item.answer, "flagged": item.flagged})


class AttemptCheckView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, attempt_id, position):
        with transaction.atomic():
            attempt = open_attempt(request.user, attempt_id)
            if attempt.exam.feedback != Feedback.EACH:
                raise ValidationError(
                    {"detail": ["This exam doesn't show answers while you take it."]})
            item = get_object_or_404(attempt.items.select_related(
                "exam_question__version", "exam_question__question"), position=position)
            if not item.answer:
                raise ValidationError({"detail": ["Choose an answer first."]})
            if item.checked_at is None:
                item.checked_at = timezone.now()
                item.credit = engine.credit_for(
                    item.exam_question.version, item.answer, attempt.exam.partial_credit)
                item.save(update_fields=["checked_at", "credit"])
        return Response(_item_data(item, reveal=True))


class AttemptSubmitView(APIView):
    """Submitting twice (a double click, a retry) is fine: the first one counts."""

    permission_classes = [IsAuthenticated]

    def post(self, request, attempt_id):
        own = get_object_or_404(ExamAttempt, pk=attempt_id, student=request.user)
        engine.close_overdue(ExamAttempt.objects.filter(pk=own.pk))
        submitted = False
        with transaction.atomic():
            attempt = _attempts().select_for_update(of=("self",)).get(pk=own.pk)
            if attempt.status == AttemptStatus.IN_PROGRESS:
                now = timezone.now()
                late = attempt.deadline is not None and now >= attempt.deadline
                engine.finish(attempt, attempt.deadline if late else now, timed_out=late)
                submitted = True
        if submitted:
            notices.exam_submitted(attempt)
        return Response(_attempt_data(request, attempt))


class AttemptLeftView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, attempt_id):
        ExamAttempt.objects.filter(
            pk=attempt_id, student=request.user, status=AttemptStatus.IN_PROGRESS,
        ).update(times_left=F("times_left") + 1)
        return Response(status=status.HTTP_204_NO_CONTENT)
