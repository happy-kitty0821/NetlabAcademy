"""
apps.courses.dashboard_views
~~~~~~~~~~~~~~~~~~~~~~~~~~~~
GET /api/v1/courses/dashboard/ — what needs your attention, in one request.

    courses        your active courses (taught or enrolled in)
    todo           students: published work not yet turned in, soonest due first
                   (overdue work is "missing" and comes first; work that's
                   closed for them is left out)
    exams          students: exams under way, open or opening later
    recent_grades  students: work returned to you, newest first
    to_review      instructors: assignments with turned-in work waiting, oldest first
    upcoming       instructors: your assignments due next, with how many turned in
    stats          admins: platform totals

Every list is short (it's a dashboard); the course and assignment pages
have the rest.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone as dt_timezone

from django.db.models import Count, Q
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import AccountStatus, Role, User
from apps.exams.reports import student_exams

from .assignment_serializers import submission_state
from .models import (
    Assignment,
    AssignmentStatus,
    Course,
    CourseStatus,
    Enrollment,
    Submission,
    SubmissionStatus,
    effective_due_at,
    extension_dates,
    prime_due_dates,
    taught_by,
)
from .views import course_queryset

TODO_LIMIT = 8
LIST_LIMIT = 5
FAR_FUTURE = datetime.max.replace(tzinfo=dt_timezone.utc)


def _course_ref(course: Course) -> dict:
    return {"id": str(course.pk), "name": course.name, "code": course.code}


def _assignment_ref(a: Assignment) -> dict:
    return {
        "id": str(a.pk), "title": a.title, "course": _course_ref(a.course),
        "due_at": a.due_at, "points": a.points,
    }


def _courses(user) -> list[dict]:
    enrolled = Enrollment.objects.filter(student=user).values("course_id")
    qs = course_queryset(user).filter(
        taught_by(user) | Q(pk__in=enrolled), status=CourseStatus.ACTIVE)
    return [
        {
            **_course_ref(c),
            "student_count": c.student_count,
            "teaching": c.is_taught_by(user),
            "instructor": c.instructor.full_name or c.instructor.email,
        }
        for c in qs.order_by("name")
    ]


def _student_blocks(user, now) -> dict:
    enrolled = Enrollment.objects.filter(
        student=user, course__status=CourseStatus.ACTIVE).values("course_id")
    assignments = list(
        Assignment.objects.filter(course_id__in=enrolled, status=AssignmentStatus.PUBLISHED)
        .select_related("course"))
    subs = {
        s.assignment_id: s
        for s in Submission.objects.filter(
            student=user, assignment__in=assignments).select_related("assignment")
    }
    prime_due_dates(subs.values())
    extended = extension_dates([a.pk for a in assignments], [user.pk])
    todo = []
    for a in assignments:
        sub = subs.get(a.pk)
        due = effective_due_at(a, extended.get((a.pk, user.pk)))  # theirs, extensions included
        state = submission_state(sub, a, now, due)
        if state in (SubmissionStatus.SUBMITTED, SubmissionStatus.RETURNED):
            continue
        if state == "missing" and not a.accept_late:
            continue  # closed: nothing left to do
        todo.append({**_assignment_ref(a), "due_at": due, "state": state})
    todo.sort(key=lambda t: (t["state"] != "missing", t["due_at"] or FAR_FUTURE, t["title"]))

    returned = (
        Submission.objects.filter(student=user, returned_at__isnull=False)
        .select_related("assignment__course").order_by("-returned_at")[:LIST_LIMIT])
    return {
        "todo": todo[:TODO_LIMIT],
        "todo_count": len(todo),
        "exams": student_exams(user, enrolled, LIST_LIMIT),
        "recent_grades": [
            {
                **_assignment_ref(s.assignment), "grade": s.grade,
                "returned_at": s.returned_at, "status": s.status,
            }
            for s in returned
        ],
    }


def _teacher_blocks(user, now) -> dict:
    assignments = list(
        Assignment.objects.filter(
            taught_by(user, "course__"), course__status=CourseStatus.ACTIVE,
            status=AssignmentStatus.PUBLISHED)
        .select_related("course"))
    if not assignments:
        return {"to_review": [], "to_review_count": 0, "upcoming": []}

    enrolled = defaultdict(set)
    for course_id, student_id in Enrollment.objects.filter(
            course_id__in={a.course_id for a in assignments}).values_list("course_id", "student_id"):
        enrolled[course_id].add(student_id)
    stats = {a.pk: {"turned_in": 0, "returned": 0, "oldest": None} for a in assignments}
    course_of = {a.pk: a.course_id for a in assignments}
    rows = Submission.objects.filter(assignment__in=assignments).values_list(
        "assignment_id", "student_id", "status", "submitted_at")
    for assignment_id, student_id, status, submitted_at in rows:
        if student_id not in enrolled[course_of[assignment_id]]:
            continue  # left the course
        s = stats[assignment_id]
        if status == SubmissionStatus.SUBMITTED:
            s["turned_in"] += 1
            if submitted_at and (s["oldest"] is None or submitted_at < s["oldest"]):
                s["oldest"] = submitted_at
        elif status == SubmissionStatus.RETURNED:
            s["returned"] += 1

    def row(a):
        s = stats[a.pk]
        return {
            **_assignment_ref(a), "students": len(enrolled[a.course_id]),
            "turned_in": s["turned_in"], "returned": s["returned"], "oldest_turned_in_at": s["oldest"],
        }

    waiting = sorted((a for a in assignments if stats[a.pk]["turned_in"]),
                     key=lambda a: stats[a.pk]["oldest"] or now)
    upcoming = sorted((a for a in assignments if a.due_at and a.due_at >= now), key=lambda a: a.due_at)
    return {
        "to_review": [row(a) for a in waiting[:TODO_LIMIT]],
        "to_review_count": sum(stats[a.pk]["turned_in"] for a in assignments),
        "upcoming": [row(a) for a in upcoming[:LIST_LIMIT]],
    }


def _admin_stats() -> dict:
    users = User.objects.aggregate(
        users=Count("id"),
        students=Count("id", filter=Q(role=Role.STUDENT, status=AccountStatus.ACTIVE)),
        instructors=Count("id", filter=Q(role=Role.INSTRUCTOR, status=AccountStatus.ACTIVE)),
        admins=Count("id", filter=Q(role=Role.ADMIN, status=AccountStatus.ACTIVE)),
        inactive=Count("id", filter=~Q(status=AccountStatus.ACTIVE)),
        suspended=Count("id", filter=Q(status=AccountStatus.SUSPENDED)),
    )
    return {
        **users,
        "courses": Course.objects.filter(status=CourseStatus.ACTIVE).count(),
        "unenrolled_students": User.objects.filter(
            role=Role.STUDENT, status=AccountStatus.ACTIVE, enrollments__isnull=True).count(),
        "assignments": Assignment.objects.filter(status=AssignmentStatus.PUBLISHED).count(),
        "awaiting_review": Submission.objects.filter(status=SubmissionStatus.SUBMITTED).count(),
    }


class DashboardView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user, now = request.user, timezone.now()
        data = {
            "role": user.role,
            "courses": _courses(user),
            "todo": [], "todo_count": 0, "exams": [], "recent_grades": [],
            "to_review": [], "to_review_count": 0, "upcoming": [],
            "stats": None,
        }
        if user.role == Role.STUDENT:
            data.update(_student_blocks(user, now))
        else:
            data.update(_teacher_blocks(user, now))
        if user.role == Role.ADMIN:
            data["stats"] = _admin_stats()
        return Response(data)
