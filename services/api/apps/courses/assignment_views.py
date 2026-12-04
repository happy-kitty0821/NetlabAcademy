"""
apps.courses.assignment_views
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Assignments, mounted under /api/v1/courses/.

    GET    <course>/assignments/                    a course's assignments
    POST   <course>/assignments/                    set one (the course's managers)
    GET    assignments/<id>/                        one assignment
    PATCH  assignments/<id>/                        change it (managers)
    DELETE assignments/<id>/                        delete it (managers; students keep their labs)
    POST   assignments/<id>/start/                  student: get your own copy of the starter lab
    POST   assignments/<id>/submit/                 student: turn your lab in (locks it)
    POST   assignments/<id>/unsubmit/               student: take it back to keep working
    GET    assignments/<id>/submissions/            managers: every enrolled student's work
    POST   assignments/<id>/submissions/<user>/return/  managers: grade, feedback, hand back

Students see published assignments of courses they're enrolled in; drafts
and other courses' assignments are 404 for them.
"""

from __future__ import annotations

import copy

from django.db import transaction
from django.db.models import F
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.labs.models import Lab

from . import checks as lab_checks
from . import notices
from .assignment_serializers import (
    AssignmentSerializer,
    GradeSerializer,
    SubmissionSerializer,
    empty_canvas,
    submission_state,
)
from .models import (
    Assignment,
    AssignmentStatus,
    Course,
    CourseStatus,
    Submission,
    SubmissionStatus,
)
from .serializers import PersonSerializer, can_manage
from .views import managed_course, visible_course


def _ordered(qs):
    """Soonest due first; no due date last; newest first among equals."""
    return qs.order_by(F("due_at").asc(nulls_last=True), "-created_at")


def _counts(course: Course, assignments) -> dict:
    """Per assignment: students in the course, and how many started / turned in / were returned."""
    enrolled = set(course.enrollments.values_list("student_id", flat=True))
    counts = {
        a.pk: {"students": len(enrolled), "started": 0, "turned_in": 0, "returned": 0}
        for a in assignments
    }
    rows = Submission.objects.filter(assignment__in=list(counts)).values_list(
        "assignment_id", "student_id", "status")
    for assignment_id, student_id, sub_status in rows:
        if student_id not in enrolled:
            continue  # left the course
        c = counts[assignment_id]
        c["started"] += 1
        if sub_status == SubmissionStatus.SUBMITTED:
            c["turned_in"] += 1
        elif sub_status == SubmissionStatus.RETURNED:
            c["returned"] += 1
    return counts


def _context(request, course: Course, assignments) -> dict:
    context = {"request": request}
    if can_manage(request.user, course):
        context["counts"] = _counts(course, assignments)
    else:
        context["mine"] = {
            s.assignment_id: s
            for s in Submission.objects.filter(student=request.user, assignment__in=assignments)
            .select_related("lab", "assignment__course")
        }
    return context


def _assignment_queryset():
    return Assignment.objects.select_related("course__instructor", "starter_lab")


def visible_assignment(user, assignment_id) -> Assignment:
    assignment = get_object_or_404(_assignment_queryset(), pk=assignment_id)
    course = assignment.course
    if can_manage(user, course):
        return assignment
    if (assignment.status == AssignmentStatus.PUBLISHED
            and course.enrollments.filter(student=user).exists()):
        return assignment
    raise NotFound("Assignment not found.")


def managed_assignment(user, assignment_id) -> Assignment:
    assignment = visible_assignment(user, assignment_id)
    if not can_manage(user, assignment.course):
        raise PermissionDenied("Only the course's instructor can do that.")
    return assignment


def student_assignment(user, assignment_id) -> Assignment:
    """An assignment the caller works on as a student of its course."""
    assignment = visible_assignment(user, assignment_id)
    if not assignment.course.enrollments.filter(student=user).exists():
        raise PermissionDenied("Only the course's students work on its assignments.")
    if assignment.course.status == CourseStatus.ARCHIVED:
        raise ValidationError({"detail": ["This course is archived, so its work can't change."]})
    return assignment


def _serialize(request, assignment: Assignment) -> dict:
    return AssignmentSerializer(
        assignment, context=_context(request, assignment.course, [assignment])).data


def _submission_data(request, sub: Submission) -> dict:
    sub = Submission.objects.select_related("lab", "student", "assignment__course").get(pk=sub.pk)
    return SubmissionSerializer(sub, context={"request": request}).data


def run_submission_checks(sub: Submission, assignment: Assignment) -> None:
    """Run the assignment's checks on the student's saved lab and keep the result."""
    lab = Lab.objects.filter(pk=sub.lab_id).only("topology").first()
    run = lab_checks.run_checks(assignment.checks or [], lab.topology if lab else None,
                                assignment.starter_topology)
    sub.check_results = run["results"]
    sub.check_score = run["score"]
    sub.check_total = run["total"]
    sub.check_error = run["error"][:300]
    sub.checked_at = timezone.now()
    sub.save(update_fields=["check_results", "check_score", "check_total",
                            "check_error", "checked_at"])


class AssignmentListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, course_id):
        course = visible_course(request.user, course_id)
        qs = _assignment_queryset().filter(course=course)
        if not can_manage(request.user, course):
            qs = qs.filter(status=AssignmentStatus.PUBLISHED)
        assignments = list(_ordered(qs))
        return Response(AssignmentSerializer(
            assignments, many=True, context=_context(request, course, assignments)).data)

    def post(self, request, course_id):
        course = managed_course(request.user, course_id, "set assignments for")
        if course.status == CourseStatus.ARCHIVED:
            raise ValidationError({"detail": ["Restore the course before setting assignments."]})
        serializer = AssignmentSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        assignment = serializer.save(course=course, created_by=request.user)
        assignment = _assignment_queryset().get(pk=assignment.pk)
        if assignment.status == AssignmentStatus.PUBLISHED:
            notices.assignment_published(assignment, request.user)
        return Response(_serialize(request, assignment), status=status.HTTP_201_CREATED)


class AssignmentDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, assignment_id):
        return Response(_serialize(request, visible_assignment(request.user, assignment_id)))

    def patch(self, request, assignment_id):
        assignment = managed_assignment(request.user, assignment_id)
        serializer = AssignmentSerializer(
            assignment, data=request.data, partial=True, context={"request": request})
        serializer.is_valid(raise_exception=True)
        if (serializer.validated_data.get("status") == AssignmentStatus.DRAFT
                and assignment.status == AssignmentStatus.PUBLISHED
                and assignment.submissions.exists()):
            raise ValidationError({"status": [
                "Students have already started this assignment, so it can't go back to draft."]})
        first_publish = assignment.published_at is None
        serializer.save()
        assignment = _assignment_queryset().get(pk=assignment.pk)
        if first_publish and assignment.status == AssignmentStatus.PUBLISHED:
            notices.assignment_published(assignment, request.user)
        return Response(_serialize(request, assignment))

    def delete(self, request, assignment_id):
        managed_assignment(request.user, assignment_id).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class AssignmentStartView(APIView):
    """201 with a new lab copy, or 200 when the student already has one."""

    permission_classes = [IsAuthenticated]

    def post(self, request, assignment_id):
        assignment = student_assignment(request.user, assignment_id)
        course = assignment.course
        with transaction.atomic():
            sub, _ = Submission.objects.select_for_update().get_or_create(
                assignment=assignment, student=request.user)
            created = sub.lab_id is None
            if created:
                sub.lab = Lab.objects.create(
                    owner=request.user,
                    name=f"{assignment.title} — {course.code or course.name}"[:200],
                    description=f"My work for the {course.name} assignment “{assignment.title}”."[:2000],
                    topology=copy.deepcopy(assignment.starter_topology) or empty_canvas(),
                    parent=assignment.starter_lab,
                )
                sub.save(update_fields=["lab"])
        return Response(_submission_data(request, sub),
                        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class AssignmentSubmitView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, assignment_id):
        assignment = student_assignment(request.user, assignment_id)
        sub = Submission.objects.filter(assignment=assignment, student=request.user).first()
        if sub is None or sub.lab_id is None:
            raise ValidationError({"detail": ["Start the assignment and work on your lab first."]})
        if sub.status != SubmissionStatus.SUBMITTED:
            sub.status = SubmissionStatus.SUBMITTED
            sub.submitted_at = timezone.now()
            sub.save(update_fields=["status", "submitted_at"])
            sub.assignment, sub.student = assignment, request.user
            if assignment.checks:
                run_submission_checks(sub, assignment)
            notices.work_turned_in(sub)
        return Response(_submission_data(request, sub))


class AssignmentCheckView(APIView):
    """A student runs the checks on their saved lab ("Check my work")."""

    permission_classes = [IsAuthenticated]

    def post(self, request, assignment_id):
        assignment = student_assignment(request.user, assignment_id)
        if not assignment.checks:
            raise ValidationError({"detail": ["This assignment has no automatic checks."]})
        if not assignment.checks_visible:
            raise ValidationError({"detail": ["Your instructor runs the checks when you turn it in."]})
        sub = Submission.objects.filter(assignment=assignment, student=request.user).first()
        if sub is None or sub.lab_id is None:
            raise ValidationError({"detail": ["Start the assignment and work on your lab first."]})
        run_submission_checks(sub, assignment)
        return Response(_submission_data(request, sub))


class AssignmentUnsubmitView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, assignment_id):
        assignment = student_assignment(request.user, assignment_id)
        sub = Submission.objects.filter(assignment=assignment, student=request.user).first()
        if sub is None:
            raise ValidationError({"detail": ["You haven't started this assignment."]})
        if sub.status == SubmissionStatus.SUBMITTED:
            sub.status = SubmissionStatus.IN_PROGRESS
            sub.submitted_at = None
            sub.save(update_fields=["status", "submitted_at"])
        return Response(_submission_data(request, sub))


class SubmissionListView(APIView):
    """Every student in the course, with their work (or a not-started row)."""

    permission_classes = [IsAuthenticated]

    def get(self, request, assignment_id):
        assignment = managed_assignment(request.user, assignment_id)
        subs = {
            s.student_id: s
            for s in assignment.submissions.select_related("lab", "student", "assignment__course")
        }
        now = timezone.now()
        rows = []
        enrollments = assignment.course.enrollments.select_related("student").order_by(
            "student__first_name", "student__last_name", "student__email")
        for enrollment in enrollments:
            sub = subs.get(enrollment.student_id)
            if sub is not None:
                rows.append(SubmissionSerializer(sub, context={"request": request}).data)
                continue
            rows.append({
                "id": None,
                "student": PersonSerializer(enrollment.student).data,
                "status": "not_started",
                "state": submission_state(None, assignment, now),
                "lab_id": None, "lab_name": None, "locked": False, "late": False,
                "started_at": None, "submitted_at": None,
                "grade": None, "feedback": "", "returned_at": None,
                "check_results": [], "check_score": None, "check_total": None,
                "check_error": "", "checked_at": None, "suggested_grade": None,
            })
        return Response(rows)


class SubmissionCheckView(APIView):
    """The instructor runs the checks again on a student's saved lab."""

    permission_classes = [IsAuthenticated]

    def post(self, request, assignment_id, student_id):
        assignment = managed_assignment(request.user, assignment_id)
        if not assignment.checks:
            raise ValidationError({"detail": ["This assignment has no automatic checks."]})
        sub = assignment.submissions.filter(student_id=student_id).first()
        if sub is None or sub.lab_id is None:
            raise ValidationError({"detail": ["This student hasn't started the assignment."]})
        run_submission_checks(sub, assignment)
        return Response(_submission_data(request, sub))


class SubmissionReturnView(APIView):
    """Grade turned-in work and hand it back; the student can then see the grade."""

    permission_classes = [IsAuthenticated]

    def post(self, request, assignment_id, student_id):
        assignment = managed_assignment(request.user, assignment_id)
        sub = assignment.submissions.filter(student_id=student_id).first()
        if sub is None or sub.status == SubmissionStatus.IN_PROGRESS:
            raise ValidationError({"detail": ["Only work the student has turned in can be returned."]})
        body = GradeSerializer(data=request.data, context={"assignment": assignment})
        body.is_valid(raise_exception=True)
        if "grade" in body.validated_data:
            sub.grade = body.validated_data["grade"]
        if "feedback" in body.validated_data:
            sub.feedback = body.validated_data["feedback"].strip()
        sub.status = SubmissionStatus.RETURNED
        sub.returned_at = timezone.now()
        sub.graded_by = request.user
        sub.save()
        sub.assignment = assignment
        notices.work_returned(sub, request.user)
        return Response(_submission_data(request, sub))
