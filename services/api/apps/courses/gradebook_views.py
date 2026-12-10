"""
apps.courses.gradebook_views
~~~~~~~~~~~~~~~~~~~~~~~~~~~~
    GET <course>/gradebook/     managers: every student against every published assignment

One row per enrolled student, one cell per published assignment: where the
work stands (the same states the assignment page uses, extensions
included), the grade, and the automatic checks' score.  Each row totals the
graded work; each column averages it.  The web app builds the CSV export
from this.

Graded exams are columns too, after the assignments, with ``type`` "exam".
They grade themselves, so they never wait for the instructor.
"""

from __future__ import annotations

from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.exams.models import Exam
from apps.exams.reports import gradebook_exams

from .assignment_serializers import submission_state
from .assignment_views import _ordered
from .models import (
    Assignment,
    AssignmentStatus,
    Submission,
    effective_due_at,
    extension_dates,
)
from .serializers import PersonSerializer
from .views import managed_course


def _percent(earned: int, possible: int):
    return round(100 * earned / possible, 1) if possible else None


class GradebookView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, course_id):
        course = managed_course(request.user, course_id, "see the gradebook of")
        assignments = list(_ordered(
            Assignment.objects.filter(course=course, status=AssignmentStatus.PUBLISHED)))
        students = [
            e.student for e in course.enrollments.select_related("student").order_by(
                "student__first_name", "student__last_name", "student__email")
        ]
        subs = {
            (s.assignment_id, s.student_id): s
            for s in Submission.objects.filter(
                assignment__in=assignments, student__in=students).select_related("assignment")
        }
        extended = extension_dates([a.pk for a in assignments])
        now = timezone.now()
        exams, exam_cells = gradebook_exams(course, students)

        columns = {a.pk: {"graded": 0, "grade_sum": 0, "to_grade": 0, "missing": 0} for a in [*assignments, *exams]}
        rows = []
        for student in students:
            cells = {}
            earned = possible = missing = 0
            for a in assignments:
                sub = subs.get((a.pk, student.pk))
                due = effective_due_at(a, extended.get((a.pk, student.pk)))
                if sub is not None:
                    sub._due_at = due
                state = submission_state(sub, a, now, due)
                grade = sub.grade if sub is not None else None
                cells[str(a.pk)] = {
                    "state": state,
                    "grade": grade,
                    "late": bool(sub and sub.late),
                    "submitted_at": sub.submitted_at if sub else None,
                    "check_score": sub.check_score if sub else None,
                    "check_total": sub.check_total if sub else None,
                    "extended": due != a.due_at,
                }
                col = columns[a.pk]
                if grade is not None:
                    earned += grade
                    possible += a.points
                    col["graded"] += 1
                    col["grade_sum"] += grade
                if state == "submitted":
                    col["to_grade"] += 1
                if state == "missing":
                    missing += 1
                    col["missing"] += 1
            for exam in exams:
                cell = cells[str(exam.pk)] = exam_cells[(exam.pk, student.pk)]
                col = columns[exam.pk]
                if cell["grade"] is not None:
                    earned = round(earned + cell["grade"], 1)
                    possible += exam.points
                    col["graded"] += 1
                    col["grade_sum"] += cell["grade"]
                if cell["state"] == "missing":
                    missing += 1
                    col["missing"] += 1
            rows.append({
                "student": PersonSerializer(student).data,
                "cells": cells,
                "earned": earned,
                "possible": possible,
                "percent": _percent(earned, possible),
                "missing": missing,
            })

        return Response({
            "course": {"id": str(course.pk), "name": course.name, "code": course.code},
            "assignments": [
                {
                    "id": str(a.pk),
                    "type": "exam" if isinstance(a, Exam) else "assignment",
                    "title": a.title,
                    "points": a.points,
                    "due_at": a.closes_at if isinstance(a, Exam) else a.due_at,
                    "has_checks": not isinstance(a, Exam) and bool(a.checks),
                    "graded": columns[a.pk]["graded"],
                    "to_grade": columns[a.pk]["to_grade"],
                    "missing": columns[a.pk]["missing"],
                    "average": (round(columns[a.pk]["grade_sum"] / columns[a.pk]["graded"], 1)
                                if columns[a.pk]["graded"] else None),
                }
                for a in [*assignments, *exams]
            ],
            "students": rows,
        })
