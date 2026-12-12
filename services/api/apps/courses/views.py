"""
apps.courses.views
~~~~~~~~~~~~~~~~~~
Courses and enrolment, mounted at /api/v1/courses/.

    GET    /                      courses you teach or are enrolled in
    POST   /                      create a course (instructors and admins)
    POST   /join/                 join a course with its code (students)
    GET    /<id>/                 one course (its instructor, admins, its students)
    PATCH  /<id>/                 change it (its instructor and admins)
    DELETE /<id>/                 delete it (its instructor and admins)
    POST   /<id>/join-code/       issue a new join code
    GET    /<id>/members/         the course's students
    POST   /<id>/members/         add a student by email
    DELETE /<id>/members/<user>/  remove a student; a student may remove themself
    GET    /<id>/co-instructors/  the course's co-instructors (its teachers, admins)
    POST   /<id>/co-instructors/  add an instructor by email (lead instructor, admins)
    DELETE /<id>/co-instructors/<user>/  remove one; a co-instructor may leave
    GET    /admin/                every course, paginated (admins)
    GET    /admin/stats/          totals for the admin overview (admins)
    POST   /admin/enrol/          enrol many students, or move them between courses (admins)

Someone who is neither one of the course's teachers (its instructor and
co-instructors), one of its students nor an admin gets 404 for it, so course
ids reveal nothing.  Co-instructors manage the course as its instructor does,
except that only the instructor and admins delete it or choose co-instructors.
"""

from __future__ import annotations

import uuid

from django.db import IntegrityError, transaction
from django.db.models import Count, OuterRef, Q, Subquery
from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import SAFE_METHODS, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import AccountStatus, Role, User
from apps.accounts.permissions import IsInstructorOrAdmin, IsPlatformAdmin

from . import notices
from .models import CoInstructor, Course, CourseStatus, Enrollment, generate_join_code, taught_by
from .serializers import (
    AddCoInstructorSerializer,
    AddMemberSerializer,
    BulkEnrolSerializer,
    CoInstructorSerializer,
    CourseSerializer,
    JoinCourseSerializer,
    MemberSerializer,
    can_administer,
    can_manage,
)


def course_queryset(user):
    """Courses with ``student_count`` and, for ``user``, ``joined_at``."""
    joined = Enrollment.objects.filter(course=OuterRef("pk"), student=user).values("joined_at")[:1]
    return (
        Course.objects.select_related("instructor")
        .prefetch_related("co_instructor_links__user")
        .annotate(
            student_count=Count("enrollments", distinct=True),
            joined_at=Subquery(joined),
        )
        # Annotating with Count groups the query, which drops Meta.ordering.
        .order_by("-created_at", "-id")
    )


def visible_course(user, course_id) -> Course:
    """The course, if ``user`` teaches or co-teaches it, is enrolled in it or is an admin."""
    course = get_object_or_404(course_queryset(user), pk=course_id)
    if can_manage(user, course) or course.joined_at is not None:
        return course
    raise NotFound("Course not found.")


def managed_course(user, course_id, action: str = "manage") -> Course:
    course = visible_course(user, course_id)
    if not can_manage(user, course):
        raise PermissionDenied(f"Only the course's instructor can {action} it.")
    return course


class CourseListCreateView(generics.ListCreateAPIView):
    serializer_class = CourseSerializer
    pagination_class = None

    def get_permissions(self):
        if self.request.method == "POST":
            return [IsInstructorOrAdmin()]
        return [IsAuthenticated()]

    def get_queryset(self):
        user = self.request.user
        qs = course_queryset(user).filter(taught_by(user) | Q(enrollments__student=user))
        course_status = self.request.query_params.get("status")
        if course_status in CourseStatus.values:
            qs = qs.filter(status=course_status)
        return qs.distinct()

    def perform_create(self, serializer):
        user = self.request.user
        chosen = serializer.validated_data.get("instructor")
        if chosen is not None and chosen != user and user.role != Role.ADMIN:
            raise PermissionDenied("Only an administrator can create a course for someone else.")
        serializer.save(instructor=chosen or user)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        course = course_queryset(request.user).get(pk=serializer.instance.pk)
        return Response(self.get_serializer(course).data, status=status.HTTP_201_CREATED)


class CourseDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = CourseSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "patch", "delete", "head", "options"]

    def get_object(self):
        user = self.request.user
        course_id = self.kwargs["course_id"]
        if self.request.method in SAFE_METHODS:
            return visible_course(user, course_id)
        if self.request.method == "DELETE":
            course = managed_course(user, course_id, "delete")
            if not can_administer(user, course):
                raise PermissionDenied("Only the course's lead instructor can delete it.")
            return course
        return managed_course(user, course_id, "change")

    def perform_update(self, serializer):
        chosen = serializer.validated_data.get("instructor")
        if (chosen is not None and chosen != serializer.instance.instructor
                and self.request.user.role != Role.ADMIN):
            raise PermissionDenied("Only an administrator can change a course's instructor.")
        with transaction.atomic():
            course = serializer.save()
            # The new lead instructor stops being one of its co-instructors.
            course.co_instructor_links.filter(user_id=course.instructor_id).delete()

    def update(self, request, *args, **kwargs):
        kwargs["partial"] = True
        super().update(request, *args, **kwargs)
        # Re-read so the counts and instructor reflect the change.
        course = visible_course(request.user, self.kwargs["course_id"])
        return Response(self.get_serializer(course).data)


class CourseJoinView(APIView):
    """POST /courses/join/ {code} — 201 when joined, 200 if already in it."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        if request.user.role != Role.STUDENT:
            raise PermissionDenied("Only students join courses with a code.")
        serializer = JoinCourseSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        course = Course.objects.filter(join_code=serializer.validated_data["code"]).first()
        if course is None:
            raise ValidationError({"code": ["No course uses this join code. Check it with your instructor."]})

        already = Enrollment.objects.filter(course=course, student=request.user).exists()
        if not already:
            if not course.accepts_students:
                raise ValidationError({"code": ["This course isn't accepting new students right now."]})
            try:
                with transaction.atomic():
                    Enrollment.objects.create(course=course, student=request.user)
            except IntegrityError:
                already = True  # joined twice at once; the first one won
            else:
                notices.student_joined(course, request.user)

        course = course_queryset(request.user).get(pk=course.pk)
        data = CourseSerializer(course, context={"request": request}).data
        return Response(data, status=status.HTTP_200_OK if already else status.HTTP_201_CREATED)


class CourseJoinCodeView(APIView):
    """POST /courses/<id>/join-code/ — replace the join code; the old one stops working."""

    permission_classes = [IsAuthenticated]

    def post(self, request, course_id):
        course = managed_course(request.user, course_id)
        course.join_code = generate_join_code()
        course.save(update_fields=["join_code", "updated_at"])
        return Response({"join_code": course.join_code})


class CourseMembersView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, course_id):
        course = managed_course(request.user, course_id, "see the students of")
        enrollments = (
            course.enrollments.select_related("student", "added_by")
            .order_by("student__first_name", "student__last_name", "student__email")
        )
        return Response(MemberSerializer(enrollments, many=True).data)

    def post(self, request, course_id):
        course = managed_course(request.user, course_id, "add students to")
        if course.status == CourseStatus.ARCHIVED:
            raise ValidationError({"email": ["Restore the course before adding students."]})
        serializer = AddMemberSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        student = serializer.validated_data["email"]
        if course.enrollments.filter(student=student).exists():
            raise ValidationError({"email": [f"{student.email} is already in this course."]})
        try:
            with transaction.atomic():
                enrollment = Enrollment.objects.create(
                    course=course, student=student, added_by=request.user)
        except IntegrityError:
            raise ValidationError({"email": [f"{student.email} is already in this course."]})
        notices.added_to_course([student], course, request.user)
        return Response(MemberSerializer(enrollment).data, status=status.HTTP_201_CREATED)


class CourseMemberDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, course_id, user_id):
        course = visible_course(request.user, course_id)
        leaving = user_id == request.user.pk
        if not leaving and not can_manage(request.user, course):
            raise PermissionDenied("Only the course's instructor can remove students.")
        deleted, _ = course.enrollments.filter(student_id=user_id).delete()
        if not deleted:
            raise NotFound("That student is not in this course.")
        return Response(status=status.HTTP_204_NO_CONTENT)


class CoInstructorsView(APIView):
    """The course's co-instructors: its teachers see them, the lead instructor and admins add them."""

    permission_classes = [IsAuthenticated]

    def get(self, request, course_id):
        course = managed_course(request.user, course_id, "see the co-instructors of")
        links = course.co_instructor_links.select_related("user").order_by("added_at")
        return Response(CoInstructorSerializer(links, many=True).data)

    def post(self, request, course_id):
        course = managed_course(request.user, course_id, "add co-instructors to")
        if not can_administer(request.user, course):
            raise PermissionDenied("Only the course's lead instructor can add co-instructors.")
        serializer = AddCoInstructorSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        teacher = serializer.validated_data["email"]
        if teacher.pk == course.instructor_id:
            raise ValidationError({"email": [f"{teacher.email} is already this course's instructor."]})
        already = ValidationError({"email": [f"{teacher.email} is already a co-instructor."]})
        if course.co_instructor_links.filter(user=teacher).exists():
            raise already
        try:
            with transaction.atomic():
                link = CoInstructor.objects.create(course=course, user=teacher, added_by=request.user)
        except IntegrityError:
            raise already
        notices.co_instructor_added(teacher, course, request.user)
        return Response(CoInstructorSerializer(link).data, status=status.HTTP_201_CREATED)


class CoInstructorDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, course_id, user_id):
        course = visible_course(request.user, course_id)
        leaving = user_id == request.user.pk
        if not leaving and not can_administer(request.user, course):
            raise PermissionDenied("Only the course's lead instructor can remove co-instructors.")
        deleted, _ = course.co_instructor_links.filter(user_id=user_id).delete()
        if not deleted:
            raise NotFound("That instructor is not a co-instructor of this course.")
        return Response(status=status.HTTP_204_NO_CONTENT)


# ── Administration ────────────────────────────────────────────────────────────

class AdminCourseListView(generics.ListAPIView):
    """GET /courses/admin/?search=&status=&instructor=&page= — every course."""

    serializer_class = CourseSerializer
    permission_classes = [IsPlatformAdmin]

    def get_queryset(self):
        qs = course_queryset(self.request.user)
        params = self.request.query_params
        if params.get("status") in CourseStatus.values:
            qs = qs.filter(status=params["status"])
        if params.get("instructor"):
            qs = qs.filter(instructor_id=params["instructor"])
        term = (params.get("search") or "").strip()
        if term:
            qs = qs.filter(
                Q(name__icontains=term)
                | Q(code__icontains=term)
                | Q(instructor__email__icontains=term)
                | Q(instructor__first_name__icontains=term)
                | Q(instructor__last_name__icontains=term)
            )
        return qs

    def list(self, request, *args, **kwargs):
        instructor = request.query_params.get("instructor")
        if instructor:
            try:
                uuid.UUID(instructor)
            except ValueError:
                raise ValidationError({"instructor": ["Not a valid user id."]})
        return super().list(request, *args, **kwargs)


class AdminCourseStatsView(APIView):
    """GET /courses/admin/stats/ — headline numbers for the admin page."""

    permission_classes = [IsPlatformAdmin]

    def get(self, request):
        totals = Course.objects.aggregate(
            courses=Count("id"),
            active=Count("id", filter=Q(status=CourseStatus.ACTIVE)),
            archived=Count("id", filter=Q(status=CourseStatus.ARCHIVED)),
            instructors=Count("instructor", distinct=True),
        )
        enrollments = Enrollment.objects.aggregate(
            enrollments=Count("id"),
            students=Count("student", distinct=True),
        )
        return Response({**totals, **enrollments})


def _course_ref(course: Course | None) -> dict | None:
    if course is None:
        return None
    return {"id": str(course.pk), "name": course.name, "code": course.code}


class AdminBulkEnrolView(APIView):
    """
    POST /courses/admin/enrol/  {student_ids, course_id, from_course_id?}

    Enrols many students in ``course_id`` at once.  With ``from_course_id``
    it moves them: they are also removed from that course.  Their labs and
    any work in the old course stay theirs.

    Only active student accounts are enrolled; anyone else is reported in
    ``skipped`` with the reason.  Students already in the course count as
    ``already_enrolled`` (and are still moved out of ``from_course_id``).
    """

    permission_classes = [IsPlatformAdmin]

    def post(self, request):
        serializer = BulkEnrolSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        course = Course.objects.filter(pk=data["course_id"]).first()
        if course is None:
            raise ValidationError({"course_id": ["Course not found."]})
        if course.status == CourseStatus.ARCHIVED:
            raise ValidationError({"course_id": ["Restore the course before adding students."]})
        source = None
        if data.get("from_course_id"):
            if data["from_course_id"] == course.pk:
                raise ValidationError({"from_course_id": ["Pick a different course to move them to."]})
            source = Course.objects.filter(pk=data["from_course_id"]).first()
            if source is None:
                raise ValidationError({"from_course_id": ["Course not found."]})

        ids = list(dict.fromkeys(data["student_ids"]))
        found = {u.pk: u for u in User.objects.filter(pk__in=ids)}
        eligible, skipped = [], []
        for user_id in ids:
            user = found.get(user_id)
            reason = None
            if user is None:
                reason = "No such account."
            elif user.role != Role.STUDENT:
                reason = "Not a student account."
            elif user.status != AccountStatus.ACTIVE:
                reason = "Account is not active."
            if reason:
                skipped.append({
                    "id": str(user_id), "email": user.email if user else None, "reason": reason,
                })
            else:
                eligible.append(user)

        with transaction.atomic():
            already = set(
                course.enrollments.filter(student__in=eligible).values_list("student_id", flat=True))
            new = [
                Enrollment(course=course, student=u, added_by=request.user)
                for u in eligible if u.pk not in already
            ]
            Enrollment.objects.bulk_create(new, ignore_conflicts=True)
            removed = 0
            if source is not None:
                removed, _ = source.enrollments.filter(student__in=eligible).delete()
        notices.added_to_course([e.student for e in new], course, request.user, moved_from=source)

        return Response({
            "course": _course_ref(course),
            "from_course": _course_ref(source),
            "enrolled": len(new),
            "already_enrolled": len(already),
            "removed": removed,
            "skipped": skipped,
        })
