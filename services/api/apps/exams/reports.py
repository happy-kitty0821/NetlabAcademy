"""
apps.exams.reports
~~~~~~~~~~~~~~~~~~
Exams in the pages other apps own: the course gradebook and the dashboard.
"""

from __future__ import annotations

from django.db.models import F
from django.utils import timezone

from . import engine
from .exam_views import attempts_by_student, exam_context
from .exam_serializers import ExamSerializer
from .models import Exam, ExamAllowance, ExamStatus


def gradebook_exams(course, students) -> tuple[list[Exam], dict]:
    """
    The course's published, graded exams, and {(exam pk, student pk): cell} in
    the shape of the gradebook's assignment cells.
    """
    exams = list(Exam.objects.filter(course=course, status=ExamStatus.PUBLISHED, graded=True)
                 .order_by(F("closes_at").asc(nulls_last=True), "created_at"))
    if not exams:
        return [], {}
    now = timezone.now()
    attempts = attempts_by_student(exams, students)
    allowances = {(a.exam_id, a.student_id): a for a in ExamAllowance.objects.filter(exam__in=exams)}
    cells = {}
    for exam in exams:
        for student in students:
            key = (exam.pk, student.pk)
            mine, allowance = attempts.get(key, []), allowances.get(key)
            counting = engine.counting_attempt(exam, mine)
            state = engine.student_state(exam, mine, allowance, now)
            cells[key] = {
                # An exam grades itself, so a submitted one is already "returned",
                # unless its only result still waits for a lab's checks.
                "state": ("returned" if state == "submitted" and not (
                    counting is None and any(engine.being_graded(a) for a in mine)) else state),
                "grade": engine.grade(exam, counting),
                "late": False,
                "submitted_at": counting.submitted_at if counting else None,
                "check_score": None,
                "check_total": None,
                "extended": allowance is not None,
            }
    return exams, cells


def student_exams(user, courses, limit: int) -> list[dict]:
    """Exams the student can take now or soon, running ones first."""
    exams = list(Exam.objects.filter(course__in=courses, status=ExamStatus.PUBLISHED)
                 .select_related("course"))
    if not exams:
        return []
    # A student's context is only about the user, so any one course will do.
    context = exam_context(user, exams[0].course, exams)
    rows = []
    for data in ExamSerializer(exams, many=True, context=context).data:
        mine = data["mine"]
        # Practice they have already done stays off the list.
        waiting = mine["state"] == "upcoming" or (mine["can_start"] and not mine["attempts"])
        if mine["open_attempt_id"] or waiting:
            rows.append({
                "id": data["id"], "title": data["title"],
                "course": {"id": str(data["course_id"]), "name": data["course_name"]},
                "state": "in_progress" if mine["open_attempt_id"] else mine["state"],
                "opens_at": data["opens_at"], "closes_at": mine["closes_at"],
                "time_limit": mine["time_limit"], "question_count": data["question_count"],
                "graded": data["graded"], "points": data["points"],
            })
    order = {"in_progress": 0, "open": 1, "upcoming": 2}
    rows.sort(key=lambda r: (
        order[r["state"]], r["closes_at"] is None and r["state"] != "upcoming",
        str((r["opens_at"] if r["state"] == "upcoming" else r["closes_at"]) or ""), r["title"]))
    return rows[:limit]
