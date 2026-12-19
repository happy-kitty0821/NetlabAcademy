"""
apps.exams.exam_views
~~~~~~~~~~~~~~~~~~~~~
Setting exams and reading their results.

    GET    courses/<course>/                a course's exams
    POST   courses/<course>/                set one (the course's managers)
    GET    <exam>/                          one exam
    PATCH  <exam>/                          change it (managers)
    DELETE <exam>/                          delete it and its attempts (managers)
    GET    <exam>/questions/                its questions, with answers (managers)
    PUT    <exam>/questions/                choose and order them, before anyone starts
    POST   <exam>/questions/<id>/exclude/   stop counting a question, and score again
    POST   <exam>/duplicate/                a draft copy, here or in another course
    PUT    <exam>/allowances/<student>/     extra time, attempts or a later closing
    DELETE <exam>/allowances/<student>/
    GET    <exam>/results/                  students, questions and topics (managers)

Students see the published exams of courses they're in; anything else is 404.
"""

from __future__ import annotations

from collections import defaultdict
from statistics import mean, median

from django.db import transaction
from django.db.models import Count, F
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.courses.models import CourseStatus
from apps.courses.serializers import PersonSerializer, can_manage
from apps.courses.views import managed_course, visible_course

from . import engine, kinds, labs, notices
from .exam_serializers import (
    AllowanceSerializer,
    ExamQuestionsInput,
    ExamSerializer,
    attempt_summary,
    exam_question_data,
    passed,
)
from .models import (
    AttemptItem,
    AttemptStatus,
    Exam,
    ExamAllowance,
    ExamAttempt,
    ExamQuestion,
    ExamStatus,
    Feedback,
    Question,
    QuestionKind,
)

# How long one page may spend on grading labs the server closed at their
# deadline; what is left over is graded by the next ones.
GRADING_SECONDS = 4
from .question_serializers import usable_questions


# ── Who may see what ──────────────────────────────────────────────────────────

def visible_exam(user, exam_id) -> Exam:
    exam = get_object_or_404(Exam.objects.select_related("course__instructor"), pk=exam_id)
    if can_manage(user, exam.course):
        return exam
    if (exam.status == ExamStatus.PUBLISHED
            and exam.course.enrollments.filter(student=user).exists()):
        return exam
    raise NotFound("Exam not found.")


def managed_exam(user, exam_id) -> Exam:
    exam = visible_exam(user, exam_id)
    if not can_manage(user, exam.course):
        raise PermissionDenied("Only the course's instructor can do that.")
    return exam


def attempts_by_student(exams, students=None) -> dict:
    """{(exam pk, student pk): [attempts]}, overdue ones closed first."""
    qs = ExamAttempt.objects.filter(exam__in=exams)
    if students is not None:
        qs = qs.filter(student__in=students)
    engine.close_overdue(qs)
    labs.grade_pending(qs, budget=GRADING_SECONDS)
    out = defaultdict(list)
    for a in qs.order_by("number"):
        out[(a.exam_id, a.student_id)].append(a)
    return out


def exam_context(user, course, exams) -> dict:
    """What ExamSerializer needs for these exams of one course."""
    manager = can_manage(user, course)
    context = {
        "manager": manager,
        "question_counts": dict(
            ExamQuestion.objects.filter(exam__in=exams, excluded=False).order_by()
            .values_list("exam_id").annotate(Count("id"))),
    }
    if not manager:
        context["allowances"] = {
            a.exam_id: a for a in ExamAllowance.objects.filter(exam__in=exams, student=user)}
        context["attempts"] = {
            exam_id: rows for (exam_id, _), rows in attempts_by_student(exams, [user]).items()}
        return context

    students = set(course.enrollments.values_list("student_id", flat=True))
    by_exam = {e.pk: e for e in exams}
    counts = {pk: {"students": len(students), "submitted": 0, "in_progress": 0, "average": None}
              for pk in by_exam}
    percents = defaultdict(list)
    for (exam_id, _), rows in attempts_by_student(exams, students).items():
        counting = engine.counting_attempt(by_exam[exam_id], rows)
        if counting is not None:
            counts[exam_id]["submitted"] += 1
            percents[exam_id].append(counting.percent)
        if any(a.status == AttemptStatus.IN_PROGRESS for a in rows):
            counts[exam_id]["in_progress"] += 1
    for exam_id, values in percents.items():
        counts[exam_id]["average"] = round(mean(values), 1)
    context["counts"] = counts
    return context


def exam_data(user, exam: Exam) -> dict:
    return ExamSerializer(exam, context=exam_context(user, exam.course, [exam])).data


# ── Setting exams ─────────────────────────────────────────────────────────────

class ExamListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, course_id):
        course = visible_course(request.user, course_id)
        exams = Exam.objects.filter(course=course).select_related("course")
        if not can_manage(request.user, course):
            exams = exams.filter(status=ExamStatus.PUBLISHED)
        exams = list(exams.order_by(F("closes_at").asc(nulls_last=True), "-created_at"))
        return Response(ExamSerializer(
            exams, many=True, context=exam_context(request.user, course, exams)).data)

    def post(self, request, course_id):
        course = managed_course(request.user, course_id, "set exams for")
        if course.status == CourseStatus.ARCHIVED:
            raise ValidationError({"detail": ["Restore the course before setting exams."]})
        serializer = ExamSerializer(data=request.data, context={"manager": True})
        serializer.is_valid(raise_exception=True)
        exam = serializer.save(course=course, created_by=request.user)
        return Response(exam_data(request.user, exam), status=status.HTTP_201_CREATED)


class ExamDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, exam_id):
        return Response(exam_data(request.user, visible_exam(request.user, exam_id)))

    def patch(self, request, exam_id):
        exam = managed_exam(request.user, exam_id)
        first_publish = exam.published_at is None
        with transaction.atomic():
            # Not while a student is starting it (engine.start_attempt).
            Exam.objects.select_for_update().get(pk=exam.pk)
            serializer = ExamSerializer(
                exam, data=request.data, partial=True, context={"manager": True})
            serializer.is_valid(raise_exception=True)
            exam = serializer.save()
        engine.extend_open_attempts(exam)
        if first_publish and exam.status == ExamStatus.PUBLISHED:
            notices.exam_published(exam, request.user)
        return Response(exam_data(request.user, exam))

    def delete(self, request, exam_id):
        managed_exam(request.user, exam_id).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class ExamQuestionsView(APIView):
    permission_classes = [IsAuthenticated]

    def _data(self, exam):
        rows = exam.exam_questions.select_related(
            "question", "version__capture").defer("version__capture__packets")
        return Response([exam_question_data(eq) for eq in rows])

    def get(self, request, exam_id):
        return self._data(managed_exam(request.user, exam_id))

    def put(self, request, exam_id):
        exam = managed_exam(request.user, exam_id)
        data = ExamQuestionsInput(data=request.data)
        data.is_valid(raise_exception=True)
        rows = data.validated_data["questions"]
        with transaction.atomic():
            exam = Exam.objects.select_for_update().get(pk=exam.pk)
            if exam.attempts.exists():
                raise ValidationError({"questions": [
                    "Students have started this exam, so its questions can't change. "
                    "You can stop counting a question in the results."]})
            needed = exam.draw_count or 1
            if exam.status == ExamStatus.PUBLISHED and len(rows) < needed:
                raise ValidationError({"questions": [
                    f"This published exam draws {needed} questions, so it needs at least that many."
                    if needed > 1 else "A published exam needs at least one question."]})
            if exam.status == ExamStatus.PUBLISHED and exam.blueprint:
                tags = list(Question.objects.filter(pk__in=[r["question_id"] for r in rows])
                            .values_list("track", "domain"))
                problem = engine.draw_problem(exam.blueprint, exam.draw_count, tags)
                if problem:
                    raise ValidationError({"questions": [problem]})
            current = {eq.question_id: eq for eq in exam.exam_questions.select_related("question")}
            wanted = [r["question_id"] for r in rows]
            usable = {q.pk: q for q in usable_questions(request.user).filter(pk__in=wanted)}
            if any(pk not in current and pk not in usable for pk in wanted):
                raise ValidationError({"questions": [
                    "Only published questions that are yours or shared can be added."]})
            exam.exam_questions.exclude(question_id__in=wanted).delete()
            for position, row in enumerate(rows, start=1):
                eq = current.get(row["question_id"])
                if eq is None:
                    question = usable[row["question_id"]]
                    eq = ExamQuestion(exam=exam, question=question, version_id=question.current_id)
                elif row["latest"]:
                    eq.version_id = eq.question.current_id
                eq.position, eq.points = position, row["points"]
                eq.save()
        return self._data(exam)


class ExcludeSerializer(serializers.Serializer):
    excluded = serializers.BooleanField()


class ExamQuestionExcludeView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, exam_id, item_id):
        exam = managed_exam(request.user, exam_id)
        data = ExcludeSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        with transaction.atomic():
            exam = Exam.objects.select_for_update().get(pk=exam.pk)
            eq = get_object_or_404(exam.exam_questions, pk=item_id)
            eq.excluded = data.validated_data["excluded"]
            others = exam.exam_questions.filter(excluded=False).exclude(pk=eq.pk)
            if eq.excluded and not others.exists():
                raise ValidationError({"detail": ["At least one question has to count."]})
            eq.save(update_fields=["excluded"])
            rescored = engine.rescore(exam)
        return Response({"excluded": eq.excluded, "rescored": rescored})


class DuplicateSerializer(serializers.Serializer):
    course_id = serializers.UUIDField(required=False)


class ExamDuplicateView(APIView):
    """A draft copy with the same questions and rules, but no dates."""

    permission_classes = [IsAuthenticated]

    def post(self, request, exam_id):
        exam = managed_exam(request.user, exam_id)
        data = DuplicateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        course = managed_course(
            request.user, data.validated_data.get("course_id", exam.course_id), "set exams for")
        if course.status == CourseStatus.ARCHIVED:
            raise ValidationError({"detail": ["Restore the course before setting exams."]})
        rows = list(exam.exam_questions.filter(excluded=False))
        same = ("instructions", "time_limit", "max_attempts", "score_policy", "shuffle_questions",
                "shuffle_options", "partial_credit", "blueprint", "one_way", "graded", "points", "pass_percent",
                "lock_copy", "lock_tabs", "lock_limit")
        with transaction.atomic():
            copy = Exam.objects.create(
                course=course, created_by=request.user,
                title=f"{exam.title[:193]} (copy)" if course.pk == exam.course_id else exam.title,
                draw_count=min(exam.draw_count, len(rows)) or None if exam.draw_count else None,
                # "When the exam closes" needs a closing time, which the copy
                # doesn't have yet; showing only the score gives nothing away.
                feedback=Feedback.SCORE if exam.feedback == Feedback.CLOSE else exam.feedback,
                **{name: getattr(exam, name) for name in same})
            ExamQuestion.objects.bulk_create([
                ExamQuestion(exam=copy, question_id=r.question_id, version_id=r.version_id,
                             position=n, points=r.points)
                for n, r in enumerate(rows, start=1)])
        return Response(exam_data(request.user, copy), status=status.HTTP_201_CREATED)


class ExamAllowanceView(APIView):
    permission_classes = [IsAuthenticated]

    def put(self, request, exam_id, student_id):
        exam = managed_exam(request.user, exam_id)
        get_object_or_404(exam.course.enrollments, student_id=student_id)
        data = AllowanceSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        # What isn't sent is cleared, so the form always shows the whole allowance.
        values = {"extra_minutes": 0, "extra_attempts": 0, "closes_at": None, **data.validated_data}
        allowance, _ = ExamAllowance.objects.update_or_create(
            exam=exam, student_id=student_id, defaults={**values, "granted_by": request.user})
        engine.extend_open_attempts(exam, student_id)
        if exam.status == ExamStatus.PUBLISHED:
            notices.allowance_given(exam, student_id, request.user)
        return Response(AllowanceSerializer(allowance).data)

    def delete(self, request, exam_id, student_id):
        exam = managed_exam(request.user, exam_id)
        exam.allowances.filter(student_id=student_id).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


# ── Results ───────────────────────────────────────────────────────────────────

def _question_stats(exam: Exam, counting_ids: list) -> tuple[list[dict], list[dict], list[dict]]:
    """
    How each question went, each topic, and each domain of the exam's
    blueprint.  One attempt per student (the one that counts), so someone who
    tried ten times doesn't weigh ten times.
    """
    items = list(AttemptItem.objects.filter(attempt__in=counting_ids)
                 .select_related("exam_question__question", "lab").defer("lab__topology"))
    by_question = defaultdict(list)
    for item in items:
        by_question[item.exam_question_id].append(item)
    rows = []
    for eq in exam.exam_questions.select_related(
            "question", "version__capture").defer("version__capture__packets"):
        asked = by_question[eq.pk]
        picks, parts = {}, []
        if eq.version.kind == QuestionKind.LAB:
            parts = labs.stats(eq.version, asked)
        elif eq.version.kind in kinds.PAIR_KINDS:
            parts = kinds.stats(eq.version, asked)
        else:
            picks = {o["id"]: 0 for o in eq.version.options}
            for item in asked:
                for oid in item.answer:
                    picks[oid] += 1
        rows.append({
            **exam_question_data(eq),
            "asked": len(asked),
            "skipped": sum(not i.answer for i in asked),
            "right": sum(i.credit == 1 for i in asked),
            "percent": round(100 * mean(i.credit or 0 for i in asked), 1) if asked else None,
            "picks": picks,
            "parts": parts,
        })
    return rows, engine.by_topic(items), engine.by_domain(exam.blueprint, items)


class ExamResultsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, exam_id):
        exam = managed_exam(request.user, exam_id)
        students = [e.student for e in exam.course.enrollments.select_related("student").order_by(
            "student__first_name", "student__last_name", "student__email")]
        attempts = attempts_by_student([exam], students)
        allowances = {a.student_id: a for a in exam.allowances.all()}
        now = timezone.now()
        # Attempts with points an instructor gave by hand.
        changed = set(AttemptItem.objects.filter(attempt__exam=exam, auto_credit__isnull=False)
                      .values_list("attempt_id", flat=True))

        rows, counting_all = [], []
        for student in students:
            mine = attempts.get((exam.pk, student.pk), [])
            counting = engine.counting_attempt(exam, mine)
            if counting is not None:
                counting_all.append(counting)
            allowance = allowances.get(student.pk)
            rows.append({
                "student": PersonSerializer(student).data,
                "state": engine.student_state(exam, mine, allowance, now),
                "attempts": [
                    {**attempt_summary(exam, a), "times_opened": a.times_opened,
                     "times_left": a.times_left, "changed": a.pk in changed} for a in mine],
                "counting_id": str(counting.pk) if counting else None,
                "percent": counting.percent if counting else None,
                "grade": engine.grade(exam, counting),
                "passed": passed(exam, counting),
                "allowance": AllowanceSerializer(allowance).data if allowance else None,
            })

        percents = [a.percent for a in counting_all]
        buckets = [0] * 10
        for p in percents:
            buckets[min(9, int(p // 10))] += 1
        questions, topics, domains = _question_stats(exam, [a.pk for a in counting_all])
        return Response({
            "summary": {
                "students": len(students),
                "submitted": len(percents),
                "average": round(mean(percents), 1) if percents else None,
                "median": round(median(percents), 1) if percents else None,
                "highest": max(percents, default=None),
                "lowest": min(percents, default=None),
                "passed": (sum(p >= exam.pass_percent for p in percents)
                           if exam.pass_percent else None),
                "buckets": buckets,
            },
            "students": rows,
            "questions": questions,
            "topics": topics,
            "domains": domains,
        })
