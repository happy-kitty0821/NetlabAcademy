"""
apps.exams.attempt_views
~~~~~~~~~~~~~~~~~~~~~~~~
Taking an exam, and looking at an attempt afterwards.

    POST  <exam>/start/                          start, or carry on with the open attempt
    GET   attempts/<id>/                         the attempt: its questions while it runs,
                                                 its result once it is submitted
    PATCH attempts/<id>/items/<position>/        save an answer or a flag
    POST  attempts/<id>/items/<position>/check/  see if it's right (feedback after each question)
    POST  attempts/<id>/items/<position>/lab/    open a lab question's lab, or start it over
    GET   attempts/<id>/items/<position>/lab/    the student's lab, for the workspace
    PUT   attempts/<id>/items/<position>/lab/    save it, while the question is open
    GET   attempts/<id>/items/<position>/capture/  the question's packets (``captures``)
    POST  attempts/<id>/next/                    one-way exams: leave the question for good
    POST  attempts/<id>/submit/                  hand it in
    POST  attempts/<id>/left/                    the student left the page, or tried to copy or paste

Correct answers and explanations are only put in a response once the exam's
feedback setting allows it.  A student only ever reaches their own attempts;
the course's managers can read anyone's finished ones.

In a one-way exam the student only ever gets the question they are at, and
the lab of that one.  A lab's checks are answers: they are never sent before
the exam shows its answers.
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

from . import diagrams, engine, kinds, labs, notices
from .blueprints import domain_name
from .exam_serializers import attempt_summary
from .exam_views import visible_exam
from .models import AttemptItem, AttemptStatus, ExamAttempt, ExamStatus, Feedback, QuestionKind

# How long handing in may take to grade the attempt's labs; the page asks again for the rest.
GRADING_SECONDS = 20


def _change_data(change) -> dict:
    """Points an instructor changed, and why."""
    return {
        "position": change.item.position,
        "old_points": change.old_points, "new_points": change.new_points, "possible": change.possible,
        "old_percent": change.old_percent, "new_percent": change.new_percent,
        "automatic": change.automatic,
        "reason": change.reason,
        "by": PersonSerializer(change.changed_by).data if change.changed_by else None,
        "created_at": change.created_at,
    }


def _item_data(item, *, reveal: bool, change=None) -> dict:
    """
    One question as the student sees it; ``reveal`` adds what was right, and
    ``change`` is the last time an instructor changed its points.
    """
    eq, version = item.exam_question, item.exam_question.version
    texts = {o["id"]: o["text"] for o in version.options}
    data = {
        "position": item.position,
        "kind": version.kind,
        "prompt": kinds.fill_in(version.prompt, item.params),
        "exhibit": version.exhibit,
        "diagram": diagrams.for_student(version.diagram),
        # Whether it shows packets; the page asks for them separately.
        "capture": version.capture_id is not None,
        "options": [{"id": oid, "text": texts[oid]} for oid in item.option_order],
        "choose": (kinds.parts(version) if version.kind in kinds.PAIR_KINDS
                   else len(version.answer) if version.kind == QuestionKind.MULTIPLE else 1),
        "targets": [], "many": False, "fields": {}, "lab": None, "ai_request": "",
        **kinds.shape(version),
        "points": eq.points,
        "answer": item.answer,
        "flagged": item.flagged,
        "checked": item.checked_at is not None,
        "result": None,
    }
    lab = getattr(item, "lab", None)
    if version.kind == QuestionKind.LAB:
        data["lab"] = {"opened": lab is not None, "saved_at": lab.saved_at if lab else None}
    if reveal:
        data["result"] = {
            "correct": version.answer,
            # Drag and drop, and typed answers: which parts of the answer are right.
            "right": [],
            "credit": item.credit,
            "explanation": kinds.fill_in(version.explanation, item.params),
            "topic": engine.topic_label(eq.question),
            "domain": domain_name(eq.question.track, eq.question.domain),
            "excluded": eq.excluded,
            # Lab questions: each check and how it went, and why the lab didn't start.
            "checks": [], "lab_error": "",
            # AI answers: why each part is correct, risky or wrong, by its id.
            "notes": version.config["notes"] if version.kind == QuestionKind.AI_ANSWER else {},
            # Points given by hand: what they were before, and why.
            "auto_credit": item.auto_credit,
            "change": _change_data(change) if change and item.auto_credit is not None else None,
        }
        if version.kind == QuestionKind.LAB:
            data["result"].update(
                checks=labs.check_rows(version, lab.results if lab else []),
                lab_error=lab.error if lab else "")
        if version.kind in kinds.PAIR_KINDS:
            data["result"].update(
                correct=kinds.right_answer(version, item.params),
                right=sorted(kinds.right_parts(version, item.answer, item.params)))
    return data


def _locks(exam) -> dict:
    """What the pages the exam is taken on have to enforce."""
    return {"lock_copy": exam.lock_copy, "lock_tabs": exam.lock_tabs, "lock_limit": exam.lock_limit}


def attempt_data(request, attempt: ExamAttempt) -> dict:
    exam, now = attempt.exam, timezone.now()
    manager = can_manage(request.user, exam.course)
    done = attempt.status == AttemptStatus.SUBMITTED
    released = done and (manager or engine.answers_released(exam, now))
    items = list(_items(attempt))
    data = {
        **attempt_summary(exam, attempt),
        "exam": {
            "id": str(exam.pk), "title": exam.title, "course_id": str(exam.course_id),
            "course_name": exam.course.name, "feedback": exam.feedback, "closes_at": exam.closes_at,
            "pass_percent": exam.pass_percent, "partial_credit": exam.partial_credit,
            "one_way": exam.one_way, "blueprint": exam.blueprint, **_locks(exam),
        },
        "student": PersonSerializer(attempt.student).data,
        "is_mine": attempt.student_id == request.user.pk,
        # The browser counts down from this, so a wrong clock doesn't matter.
        # Rounded up, so a page that submits at zero does so at the deadline, not before.
        "seconds_left": (max(0, ceil((attempt.deadline - now).total_seconds()))
                         if attempt.deadline and not done else None),
        "released": released,
        "question_count": len(items),
        "position": attempt.position,
        "items": [],
        "topics": [],
        "domains": [],
        # The grading history, for instructors, who may also change points.
        "changes": [],
        "can_grade": done and manager,
        # What the exam's locks counted, for instructors.
        "warning_log": ([{"what": w["what"], "at": w["at"]} for w in attempt.warning_log]
                        if done and manager else []),
    }
    if not done:
        if exam.one_way:
            items = [i for i in items if i.position == attempt.position]
        data["items"] = [_item_data(i, reveal=i.checked_at is not None) for i in items]
    elif released:
        changes = list(attempt.grade_changes.select_related("changed_by", "item"))
        last = {c.item_id: c for c in changes}
        data["items"] = [_item_data(i, reveal=True, change=last.get(i.pk)) for i in items]
        if manager:
            data["changes"] = [_change_data(c) for c in changes]
    if released or (done and exam.feedback == Feedback.SCORE):
        data["topics"] = engine.by_topic(items)
        data["domains"] = engine.by_domain(exam.blueprint, items)
    return data


def _items(attempt):
    return attempt.items.select_related(
        "exam_question__version", "exam_question__question", "lab").defer("lab__topology")


def _grade_labs(attempt: ExamAttempt, budget: float | None = GRADING_SECONDS) -> None:
    """Grade the labs of an attempt just handed in; outside any transaction."""
    labs.grade_pending(ExamAttempt.objects.filter(pk=attempt.pk), budget)
    attempt.refresh_from_db(fields=["earned", "possible", "percent"])


def attempts_with_details():
    return ExamAttempt.objects.select_related("exam__course__instructor", "student")


def _require_enrolled(user, attempt: ExamAttempt) -> None:
    """Checked on every request: a student can be taken off the course mid-exam."""
    if not attempt.exam.course.enrollments.filter(student=user).exists():
        raise NotFound("Attempt not found.")


def readable_attempt(user, attempt_id) -> ExamAttempt:
    attempt = get_object_or_404(attempts_with_details(), pk=attempt_id)
    if can_manage(user, attempt.exam.course):
        return attempt
    if attempt.student_id == user.pk and attempt.exam.status == ExamStatus.PUBLISHED:
        _require_enrolled(user, attempt)
        return attempt
    raise NotFound("Attempt not found.")


def open_attempt(user, attempt_id) -> ExamAttempt:
    """The student's own running attempt, locked; call inside a transaction."""
    attempt = get_object_or_404(
        attempts_with_details().select_for_update(of=("self",)), pk=attempt_id, student=user)
    _require_enrolled(user, attempt)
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
        _grade_labs(attempt)
        if attempt.status == AttemptStatus.IN_PROGRESS:
            if attempt.student_id != request.user.pk:
                raise ValidationError({"detail": ["The student is still taking this exam."]})
            # Coming back from a question's lab isn't opening the exam again.
            if request.query_params.get("from") != "lab":
                ExamAttempt.objects.filter(pk=attempt.pk).update(times_opened=F("times_opened") + 1)
        return Response(attempt_data(request, attempt))


def answer_field():
    return serializers.ListField(
        child=serializers.CharField(max_length=250), required=False, max_length=10)


class ItemInput(serializers.Serializer):
    answer = answer_field()
    flagged = serializers.BooleanField(required=False)


def open_item(attempt: ExamAttempt, position: int):
    """A question the student may still answer."""
    if attempt.exam.one_way and position != attempt.position:
        raise ValidationError({"detail": ["You have left this question, and this exam doesn't go back."]
                               if position < attempt.position else ["You haven't reached this question yet."]})
    return get_object_or_404(_items(attempt), position=position)


def save_answer(item, answer) -> None:
    if item.exam_question.version.kind == QuestionKind.LAB:
        return      # its answer is the lab, which the workspace saves
    if item.checked_at is not None:
        raise ValidationError({"answer": ["You have checked this answer, so it can't change."]})
    item.answer = engine.clean_answer(item.exam_question.version, answer)
    item.answered_at = timezone.now()


class AttemptItemView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, attempt_id, position):
        data = ItemInput(data=request.data)
        data.is_valid(raise_exception=True)
        with transaction.atomic():
            attempt = open_attempt(request.user, attempt_id)
            item = open_item(attempt, position)
            if "answer" in data.validated_data:
                save_answer(item, data.validated_data["answer"])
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
            item = open_item(attempt, position)
            lab_question = item.exam_question.version.kind == QuestionKind.LAB
            if not item.answer:
                raise ValidationError({"detail": [
                    "Open the lab first." if lab_question else "Choose an answer first."]})
            if item.checked_at is None and lab_question:
                # From here on the lab can't change, so the checks can run below.
                item.checked_at = timezone.now()
                item.save(update_fields=["checked_at"])
            elif item.checked_at is None:
                item.checked_at = timezone.now()
                item.credit = engine.credit_for(
                    item.exam_question.version, item.answer, attempt.exam.partial_credit, item.params)
                item.save(update_fields=["checked_at", "credit"])
        if lab_question and item.credit is None:
            if not labs.grade_item(item):
                raise ValidationError({"detail": ["The checks are still running. Try again in a moment."]})
            item = _items(attempt).get(pk=item.pk)
        return Response(_item_data(item, reveal=True))


class LabInput(serializers.Serializer):
    start_over = serializers.BooleanField(default=False)


class AttemptLabView(APIView):
    """
    A lab question's lab.  While the question is open only its student reaches
    it; afterwards whoever may see the attempt's answers can look at it, and
    nobody can change it.
    """

    permission_classes = [IsAuthenticated]

    def _data(self, request, attempt, item, *, editable: bool) -> Response:
        version = item.exam_question.version
        now = timezone.now()
        return Response({
            "attempt_id": str(attempt.pk),
            "position": item.position,
            "exam_id": str(attempt.exam_id),
            "exam_title": attempt.exam.title,
            "course_id": str(attempt.exam.course_id),
            "question_count": attempt.items.count(),
            "one_way": attempt.exam.one_way,
            # Its locks, while it is being taken.
            "running": attempt.status == AttemptStatus.IN_PROGRESS,
            **_locks(attempt.exam),
            "warnings": attempt.warnings,
            "student": PersonSerializer(attempt.student).data,
            "is_mine": attempt.student_id == request.user.pk,
            "editable": editable,
            "seconds_left": (max(0, ceil((attempt.deadline - now).total_seconds()))
                             if attempt.deadline and editable else None),
            "prompt": version.prompt,
            "exhibit": version.exhibit,
            "diagram": diagrams.for_student(version.diagram),
            "capture": version.capture_id is not None,
            "saved_at": item.lab.saved_at,
            "topology": item.lab.topology,
            # The devices it started with, so the workspace can warn before one
            # is deleted: the checks find devices by these ids.
            "starter_devices": version.config["devices"] if editable else [],
        })

    def _lab_item(self, attempt, position):
        item = open_item(attempt, position)
        if item.exam_question.version.kind != QuestionKind.LAB:
            raise NotFound("This question has no lab.")
        return item

    def post(self, request, attempt_id, position):
        data = LabInput(data=request.data)
        data.is_valid(raise_exception=True)
        with transaction.atomic():
            attempt = open_attempt(request.user, attempt_id)
            item = self._lab_item(attempt, position)
            if item.checked_at is not None:
                raise ValidationError({"detail": ["You have checked this lab, so it can't change."]})
            item.lab = labs.open_lab(item, data.validated_data["start_over"])
        return self._data(request, attempt, item, editable=True)

    def get(self, request, attempt_id, position):
        attempt = readable_attempt(request.user, attempt_id)
        if attempt.status == AttemptStatus.IN_PROGRESS and attempt.student_id == request.user.pk:
            engine.close_overdue(ExamAttempt.objects.filter(pk=attempt.pk))
            attempt = readable_attempt(request.user, attempt_id)
        item = get_object_or_404(
            AttemptItem.objects.select_related("exam_question__version", "lab"),
            attempt=attempt, position=position, lab__isnull=False)
        if attempt.status == AttemptStatus.IN_PROGRESS:
            if attempt.student_id != request.user.pk:
                raise ValidationError({"detail": ["The student is still taking this exam."]})
            open_item(attempt, position)
            return self._data(request, attempt, item, editable=item.checked_at is None)
        if not (can_manage(request.user, attempt.exam.course)
                or engine.answers_released(attempt.exam, timezone.now())):
            raise PermissionDenied("This exam doesn't show its labs afterwards.")
        return self._data(request, attempt, item, editable=False)

    def put(self, request, attempt_id, position):
        topology = labs.clean_canvas(request.data.get("topology"))
        now = timezone.now()
        with transaction.atomic():
            attempt = open_attempt(request.user, attempt_id)
            item = self._lab_item(attempt, position)
            if item.checked_at is not None:
                raise ValidationError({"detail": ["You have checked this lab, so it can't change."]})
            if not hasattr(item, "lab"):
                raise ValidationError({"detail": ["Open the lab first."]})
            item.lab.topology, item.lab.saved_at = topology, now
            item.lab.save(update_fields=["topology", "saved_at"])
        return Response({"saved_at": now})


class NextInput(serializers.Serializer):
    position = serializers.IntegerField(min_value=1)
    answer = answer_field()


class AttemptNextView(APIView):
    """
    Leave a question of a one-way exam: its answer is final, and the next one
    is given.  After the last one the attempt is handed in.  Sending it twice
    (a retry after a lost reply) moves on once.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, attempt_id):
        data = NextInput(data=request.data)
        data.is_valid(raise_exception=True)
        position = data.validated_data["position"]
        submitted = False
        with transaction.atomic():
            attempt = open_attempt(request.user, attempt_id)
            if not attempt.exam.one_way:
                raise ValidationError({"detail": ["This exam lets you move between its questions."]})
            if position >= attempt.position:
                item = open_item(attempt, position)
                if "answer" in data.validated_data and item.checked_at is None:
                    save_answer(item, data.validated_data["answer"])
                    item.save(update_fields=["answer", "answered_at"])
                if attempt.items.filter(position__gt=position).exists():
                    attempt.position = position + 1
                    attempt.save(update_fields=["position"])
                else:
                    engine.finish(attempt, timezone.now())
                    submitted = True
        if submitted:
            notices.exam_submitted(attempt)
            _grade_labs(attempt)
        return Response(attempt_data(request, attempt))


class AttemptSubmitView(APIView):
    """Submitting twice (a double click, a retry) is fine: the first one counts."""

    permission_classes = [IsAuthenticated]

    def post(self, request, attempt_id):
        own = get_object_or_404(attempts_with_details(), pk=attempt_id, student=request.user)
        _require_enrolled(request.user, own)
        engine.close_overdue(ExamAttempt.objects.filter(pk=own.pk))
        submitted = False
        with transaction.atomic():
            attempt = attempts_with_details().select_for_update(of=("self",)).get(pk=own.pk)
            if attempt.status == AttemptStatus.IN_PROGRESS:
                now = timezone.now()
                late = attempt.deadline is not None and now >= attempt.deadline
                engine.finish(attempt, attempt.deadline if late else now, timed_out=late)
                submitted = True
        if submitted:
            notices.exam_submitted(attempt)
        _grade_labs(attempt)
        return Response(attempt_data(request, attempt))


class LeftInput(serializers.Serializer):
    what = serializers.ChoiceField(choices=list(engine.LOCKS), default="left")
    # Made up by the page for each time, so a report sent again counts once.
    key = serializers.CharField(max_length=40, required=False, default="")


class AttemptLeftView(APIView):
    """
    The page says the student left it, or tried to copy or paste.  With the
    exam's locks on, the answer is how many warnings they have, and whether
    that was the last one and the attempt is handed in.

    Browsers can't be trusted to say so, and can't stop anyone from using
    another device: the count is a deterrent and a fact for the instructor.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, attempt_id):
        data = LeftInput(data=request.data)
        data.is_valid(raise_exception=True)
        submitted = False
        with transaction.atomic():
            attempt = attempts_with_details().select_for_update(of=("self",)).filter(
                pk=attempt_id, student=request.user).first()
            if attempt is None:
                return Response(status=status.HTTP_204_NO_CONTENT)
            now = timezone.now()
            # After the deadline there is nothing left to hand in early.
            if attempt.status == AttemptStatus.IN_PROGRESS and not (attempt.deadline and now >= attempt.deadline):
                submitted = engine.warn(attempt, now=now, **data.validated_data)
        if submitted:
            notices.exam_submitted(attempt)
        if not engine.has_locks(attempt.exam):
            return Response(status=status.HTTP_204_NO_CONTENT)
        # Its labs are graded when the result is opened, which comes right after.
        return Response({"warnings": attempt.warnings, "limit": attempt.exam.lock_limit,
                         "submitted": attempt.status == AttemptStatus.SUBMITTED})


class RunningConfigsView(APIView):
    """
    GET /api/v1/labs/simulations/<session>/running-configs/

    Like ``configs/``, but as if every router and switch had been told ``write
    memory`` first (which nothing in the lab notices).  The workspace saves an
    exam's lab with it.  Under the lab simulations path so the request reaches
    the lab worker that runs the lab.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, session_id):
        from apps.labs.views import _session_or_404
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        try:
            return Response(labs.running_configs(session))
        except RuntimeError:    # the lab kept changing while it was copied
            raise ValidationError({"detail": ["The lab is busy. Try again in a moment."]}) from None
