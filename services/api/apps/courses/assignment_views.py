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
                                                    (or grade work that's missing)
    POST   assignments/<id>/grade-missing/          managers: 0 for all missing work without a grade
    POST   assignments/<id>/duplicate/              managers: copy it (as a draft) to this or another course
    PUT    assignments/<id>/submissions/<user>/extension/  managers: a later due date for one student
    DELETE assignments/<id>/submissions/<user>/extension/  managers: take the extension back

Students see published assignments of courses they're enrolled in; drafts
and other courses' assignments are 404 for them.

An assignment that takes no late work closes at the student's due date, and
``max_resubmits`` limits how often they turn it in again (``turn_in_block``).
"""

from __future__ import annotations

import copy
import math
import uuid

from django.core import exceptions as django_exceptions
from django.db import transaction
from django.db.models import F
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.labs.models import Lab
from apps.labs.services import simulation_adapter as adapter

from . import check_suggest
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
    Extension,
    Submission,
    SubmissionStatus,
    effective_due_at,
    extension_dates,
    prime_due_dates,
    student_due_at,
    turn_in_block,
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
        "assignment_id", "student_id", "status", "lab_id", "returned_at")
    for assignment_id, student_id, sub_status, lab_id, returned_at in rows:
        if student_id not in enrolled:
            continue  # left the course
        if sub_status == SubmissionStatus.IN_PROGRESS and lab_id is None and returned_at:
            continue  # never started, only graded as missing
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
        mine = list(Submission.objects.filter(student=request.user, assignment__in=assignments)
                    .select_related("lab", "assignment__course"))
        prime_due_dates(mine)
        context["mine"] = {s.assignment_id: s for s in mine}
        extended = extension_dates([a.pk for a in assignments], [request.user.pk])
        context["my_due"] = {
            a.pk: effective_due_at(a, extended.get((a.pk, request.user.pk))) for a in assignments}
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


def _refuse_if_blocked(assignment: Assignment, sub: Submission, closed: str, limit: str) -> None:
    block = turn_in_block(assignment, sub)
    if block:
        raise ValidationError({"detail": [closed if block == "closed" else limit]})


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
                sub.assignment = assignment
                _refuse_if_blocked(
                    assignment, sub,
                    "This assignment closed at the due date, so it can't be started any more.",
                    "You've turned this in as often as you can, so it can't be started again.")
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
        with transaction.atomic():
            # Locked so a double click can't use up two turn-ins.
            sub = Submission.objects.select_for_update().filter(
                assignment=assignment, student=request.user).first()
            if sub is None or sub.lab_id is None:
                raise ValidationError({"detail": ["Start the assignment and work on your lab first."]})
            sub.assignment, sub.student = assignment, request.user
            turned_in = sub.status != SubmissionStatus.SUBMITTED
            if turned_in:
                _refuse_if_blocked(
                    assignment, sub,
                    "This assignment closed at the due date and doesn't take late work.",
                    "You've turned this in as often as you can. Ask your instructor if you need another try.")
                sub.status = SubmissionStatus.SUBMITTED
                sub.submitted_at = timezone.now()
                sub.turn_ins += 1
                sub.save(update_fields=["status", "submitted_at", "turn_ins"])
        if turned_in:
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


class LiveCheckView(APIView):
    """
    GET /api/v1/labs/simulations/<session>/assignment-checks/?assignment=<id>

    "Live" checks: the assignment's checks on the student's *running* lab,
    once it has run for a minute of lab time.  They run on a private copy,
    so they change nothing in the lab, and nothing is kept: the grade still
    comes from the saved lab when it's turned in.  ``unsaved`` lists the
    routers and switches whose configuration ``write memory`` hasn't saved,
    which the checks on the saved lab won't see.

    Under the lab simulations path so a lab worker's labs reach the worker
    that holds them.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, session_id):
        from apps.labs.views import _session_or_404
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        try:
            assignment_id = uuid.UUID(str(request.query_params.get("assignment") or ""))
        except ValueError:
            raise ValidationError({"assignment": ["Say which assignment to check."]})
        assignment = student_assignment(request.user, assignment_id)
        if not assignment.checks:
            raise ValidationError({"detail": ["This assignment has no automatic checks."]})
        if not assignment.checks_visible:
            raise PermissionDenied("Your instructor runs the checks when you turn it in.")
        sub = Submission.objects.filter(assignment=assignment, student=request.user).only("lab_id").first()
        if sub is None or sub.lab_id is None or str(sub.lab_id) != str(session.lab_id or ""):
            raise ValidationError({"detail": ["This running lab isn't your work for this assignment."]})
        lab_time = float(session.simulation.lab_time)
        wait = lab_checks.LIVE_AFTER_SECONDS - lab_time
        if wait > 0:
            return Response({"ready": False, "starts_in": math.ceil(wait), "lab_time": lab_time})
        try:
            copy_ = lab_checks.copy_session(session)
        except Exception:
            raise ValidationError({"detail": ["The lab is busy. The checks will try again shortly."]})
        unsaved = lab_checks.unsaved_devices(copy_)
        run = lab_checks.check_session(assignment.checks, copy_, assignment.starter_topology)
        return Response({"ready": True, **run, "unsaved": unsaved, "lab_time": lab_time,
                         "checked_at": timezone.now()})


def end_lab_sessions(lab_id) -> int:
    """Stop every running copy of a saved lab (on any lab worker); how many."""
    from apps.labs.services import lab_workers
    lab_id, ended = str(lab_id), 0
    if lab_workers.routes():
        labs, _down = lab_workers.all_labs()
        for lab in labs:
            if lab.get("lab_id") == lab_id and lab_workers.end(lab["id"], adapter.ENDED_RESET):
                ended += 1
    for session in adapter.running_sessions():
        if session.lab_id == lab_id and adapter.end_session(session.id, adapter.ENDED_RESET):
            ended += 1
    return ended


BEFORE_RESET = " (before reset)"


def reset_submission_lab(sub: Submission, assignment: Assignment) -> Submission:
    """
    Give the student a fresh copy of the starting lab.  Their old lab stays
    theirs, renamed "… (before reset)", and any running copy of it stops.
    The check results go (they were for the old lab); turn-ins, grade and
    feedback stay.  Refused while the work is turned in.
    """
    with transaction.atomic():
        sub = Submission.objects.select_for_update().select_related("lab").get(pk=sub.pk)
        if sub.status == SubmissionStatus.SUBMITTED:
            raise ValidationError({"detail": [
                "This work is turned in. It has to be unsubmitted or returned before the lab can be reset."]})
        old = sub.lab
        if old is not None and not old.name.endswith(BEFORE_RESET):
            old.name = old.name[:200 - len(BEFORE_RESET)] + BEFORE_RESET
            old.save(update_fields=["name", "updated_at"])
        course = assignment.course
        sub.lab = Lab.objects.create(
            owner_id=sub.student_id,
            name=f"{assignment.title} — {course.code or course.name}"[:200],
            description=f"My work for the {course.name} assignment “{assignment.title}”."[:2000],
            topology=copy.deepcopy(assignment.starter_topology) or empty_canvas(),
            parent=assignment.starter_lab,
        )
        sub.check_results, sub.check_score, sub.check_total = [], None, None
        sub.check_error, sub.checked_at = "", None
        sub.save(update_fields=["lab", "check_results", "check_score", "check_total",
                                "check_error", "checked_at"])
    if old is not None:
        end_lab_sessions(old.pk)
    return sub


class AssignmentResetView(APIView):
    """POST /courses/assignments/<id>/reset/ — a student resets their own lab."""

    permission_classes = [IsAuthenticated]

    def post(self, request, assignment_id):
        assignment = student_assignment(request.user, assignment_id)
        sub = Submission.objects.filter(assignment=assignment, student=request.user).first()
        if sub is None or sub.lab_id is None:
            raise ValidationError({"detail": ["Start the assignment first: there's no lab to reset."]})
        sub = reset_submission_lab(sub, assignment)
        return Response(_submission_data(request, sub))


class SubmissionResetView(APIView):
    """POST /courses/assignments/<id>/submissions/<student>/reset/ — a teacher
    (or an administrator) resets a student's lab."""

    permission_classes = [IsAuthenticated]

    def post(self, request, assignment_id, student_id):
        assignment = managed_assignment(request.user, assignment_id)
        if assignment.course.status == CourseStatus.ARCHIVED:
            raise ValidationError({"detail": ["This course is archived, so its work can't change."]})
        sub = assignment.submissions.filter(student_id=student_id).first()
        if sub is None or sub.lab_id is None:
            raise ValidationError({"detail": ["This student hasn't started the assignment, so there's no lab to reset."]})
        sub = reset_submission_lab(sub, assignment)
        notices.lab_reset(sub, request.user)
        return Response(_submission_data(request, sub))


class AssignmentUnsubmitView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, assignment_id):
        assignment = student_assignment(request.user, assignment_id)
        sub = Submission.objects.filter(assignment=assignment, student=request.user).first()
        if sub is None:
            raise ValidationError({"detail": ["You haven't started this assignment."]})
        if sub.status == SubmissionStatus.SUBMITTED:
            # Only take it back if it could be turned in again.
            sub.assignment = assignment
            _refuse_if_blocked(
                assignment, sub,
                "This assignment closed at the due date, so your work stays turned in.",
                "You couldn't turn this in again, so your work stays turned in.")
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
        prime_due_dates(subs.values())
        extended = extension_dates([assignment.pk])
        now = timezone.now()
        rows = []
        enrollments = assignment.course.enrollments.select_related("student").order_by(
            "student__first_name", "student__last_name", "student__email")
        for enrollment in enrollments:
            sub = subs.get(enrollment.student_id)
            if sub is not None:
                rows.append(SubmissionSerializer(sub, context={"request": request}).data)
                continue
            due = effective_due_at(assignment, extended.get((assignment.pk, enrollment.student_id)))
            rows.append({
                "id": None,
                "student": PersonSerializer(enrollment.student).data,
                "status": "not_started",
                "state": submission_state(None, assignment, now, due),
                "lab_id": None, "lab_name": None, "locked": False, "late": False,
                "started_at": None, "submitted_at": None,
                "grade": None, "feedback": "", "returned_at": None,
                "check_results": [], "check_score": None, "check_total": None,
                "check_error": "", "checked_at": None, "suggested_grade": None,
                "due_at": due, "extension_due_at": due if due != assignment.due_at else None,
                "turn_ins": 0,
                "turn_ins_left": None if assignment.max_resubmits is None else assignment.max_resubmits + 1,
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


class AssignmentCheckSuggestView(APIView):
    """
    POST /courses/assignments/<id>/checks/suggest/  {lab_id}

    The instructor's finished solution lab, compared with the starting lab:
    checks it passes and the starting lab doesn't, to pick from (nothing is
    saved here).  The lab is one of theirs or a shared one.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, assignment_id):
        assignment = managed_assignment(request.user, assignment_id)
        lab_id = request.data.get("lab_id")
        lab = None
        if lab_id:
            try:
                lab = Lab.objects.visible_to(request.user).filter(pk=lab_id).first()
            except (ValueError, TypeError, django_exceptions.ValidationError):
                lab = None
        if lab is None or (lab.owner_id != request.user.pk and not lab.is_shared):
            raise ValidationError({"lab_id": ["Choose one of your labs or a shared lab."]})
        try:
            result = check_suggest.suggest(assignment.starter_topology, lab.topology, assignment.checks)
        except lab_checks.LabError as exc:
            raise ValidationError({"lab_id": [str(exc)]})
        return Response(result)


class SubmissionReturnView(APIView):
    """
    Grade turned-in work and hand it back; the student can then see the grade.

    Missing work (past the student's due date, not turned in) can be graded
    too.  It stays missing, and if late work is accepted the student can still
    turn it in.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, assignment_id, student_id):
        assignment = managed_assignment(request.user, assignment_id)
        if not assignment.submissions.filter(student_id=student_id).exists() \
                and not assignment.course.enrollments.filter(student_id=student_id).exists():
            raise NotFound("That student isn't in this course.")
        body = GradeSerializer(data=request.data, context={"assignment": assignment})
        body.is_valid(raise_exception=True)
        with transaction.atomic():
            sub = self._grade(request, assignment, student_id, body)
        notices.work_returned(sub, request.user)
        return Response(_submission_data(request, sub))

    @staticmethod
    def _grade(request, assignment, student_id, body) -> Submission:
        sub = assignment.submissions.select_for_update().filter(student_id=student_id).first()
        missing = sub is None or sub.status == SubmissionStatus.IN_PROGRESS
        if missing:
            if (assignment.status != AssignmentStatus.PUBLISHED
                    or submission_state(sub, assignment, None, student_due_at(assignment, student_id)) != "missing"):
                raise ValidationError({"detail": [
                    "Only work that's turned in, or missing after the due date, can be graded."]})
            if body.validated_data.get("grade") is None:
                raise ValidationError({"grade": ["Enter a grade for the missing work."]})
            if sub is None:
                sub = Submission(assignment=assignment, student_id=student_id)
        if "grade" in body.validated_data:
            sub.grade = body.validated_data["grade"]
        if "feedback" in body.validated_data:
            sub.feedback = body.validated_data["feedback"].strip()
        sub.assignment = assignment
        if body.validated_data["allow_resubmit"] and sub.turn_ins_left == 0:
            # Counted from what they've used, so it's one more even if the limit was lowered.
            sub.extra_resubmits = sub.turn_ins - assignment.max_resubmits
        if not missing:
            sub.status = SubmissionStatus.RETURNED
        sub.returned_at = timezone.now()
        sub.graded_by = request.user
        sub.save()
        return sub


class GradeMissingView(APIView):
    """Give every student whose work is missing, and has no grade yet, a 0."""

    permission_classes = [IsAuthenticated]

    def post(self, request, assignment_id):
        assignment = managed_assignment(request.user, assignment_id)
        if assignment.status != AssignmentStatus.PUBLISHED:
            raise ValidationError({"detail": ["Publish the assignment first."]})
        now = timezone.now()
        extended = extension_dates([assignment.pk])
        graded = []
        with transaction.atomic():
            subs = {s.student_id: s for s in assignment.submissions.select_for_update()}
            for student_id in assignment.course.enrollments.values_list("student_id", flat=True):
                due = effective_due_at(assignment, extended.get((assignment.pk, student_id)))
                sub = subs.get(student_id) or Submission(assignment=assignment, student_id=student_id)
                sub.assignment, sub._due_at = assignment, due
                if sub.grade is not None or submission_state(sub, assignment, now, due) != "missing":
                    continue
                sub.grade, sub.returned_at, sub.graded_by = 0, now, request.user
                sub.save()
                graded.append(sub)
        for sub in graded:
            notices.work_returned(sub, request.user)
        return Response({"graded": len(graded)})


# ── Reuse and extensions ──────────────────────────────────────────────────────

class AssignmentDuplicateView(APIView):
    """
    Copy an assignment, as a draft, to the same course or another course the
    caller manages: instructions, starting lab, points, due date, late work
    and resubmission settings, and checks.
    Students' work is not copied.

    Body (all optional): ``course_id`` (default: the same course), ``title``
    (default: the same title, with " (copy)" in the same course).
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, assignment_id):
        source = managed_assignment(request.user, assignment_id)
        course_id = request.data.get("course_id") or source.course_id
        course = managed_course(request.user, course_id, "set assignments for")
        if course.status == CourseStatus.ARCHIVED:
            raise ValidationError({"course_id": ["That course is archived. Restore it first."]})
        same = course.pk == source.course_id
        title = str(request.data.get("title") or "").strip()
        if not title:
            title = f"{source.title} (copy)" if same else source.title
        if len(title) > 200:
            raise ValidationError({"title": ["Keep the title under 200 characters."]})
        copy_ = Assignment.objects.create(
            course=course,
            title=title,
            instructions=source.instructions,
            starter_lab=source.starter_lab,
            starter_topology=copy.deepcopy(source.starter_topology),
            due_at=source.due_at,
            accept_late=source.accept_late,
            max_resubmits=source.max_resubmits,
            points=source.points,
            checks=copy.deepcopy(source.checks),
            checks_visible=source.checks_visible,
            status=AssignmentStatus.DRAFT,
            created_by=request.user,
        )
        return Response(_serialize(request, _assignment_queryset().get(pk=copy_.pk)),
                        status=status.HTTP_201_CREATED)


class ExtensionView(APIView):
    """A later due date for one student (PUT ``{"due_at": ...}``), or none (DELETE)."""

    permission_classes = [IsAuthenticated]

    def _target(self, request, assignment_id, student_id):
        assignment = managed_assignment(request.user, assignment_id)
        enrollment = assignment.course.enrollments.filter(student_id=student_id).first()
        if enrollment is None:
            raise NotFound("That student isn't in this course.")
        return assignment, enrollment.student_id

    def _row(self, request, assignment, student_id):
        sub = (assignment.submissions.select_related("lab", "student", "assignment__course")
               .filter(student_id=student_id).first())
        due = effective_due_at(
            assignment, extension_dates([assignment.pk], [student_id]).get((assignment.pk, student_id)))
        if sub is not None:
            return SubmissionSerializer(sub, context={"request": request}).data
        return {"student_id": str(student_id), "state": submission_state(None, assignment, None, due),
                "due_at": due, "extension_due_at": due if due != assignment.due_at else None}

    def put(self, request, assignment_id, student_id):
        assignment, student_id = self._target(request, assignment_id, student_id)
        if assignment.due_at is None:
            raise ValidationError({"due_at": ["This assignment has no due date, so there's nothing to extend."]})
        field = serializers.DateTimeField()
        try:
            due_at = field.to_internal_value(request.data.get("due_at"))
        except serializers.ValidationError:
            raise ValidationError({"due_at": ["Choose the new due date and time."]}) from None
        if due_at <= assignment.due_at:
            raise ValidationError({"due_at": ["Pick a time after the assignment's due date."]})
        Extension.objects.update_or_create(
            assignment=assignment, student_id=student_id,
            defaults={"due_at": due_at, "granted_by": request.user})
        notices.extension_granted(assignment, student_id, request.user)
        return Response(self._row(request, assignment, student_id))

    def delete(self, request, assignment_id, student_id):
        assignment, student_id = self._target(request, assignment_id, student_id)
        Extension.objects.filter(assignment=assignment, student_id=student_id).delete()
        return Response(self._row(request, assignment, student_id))
