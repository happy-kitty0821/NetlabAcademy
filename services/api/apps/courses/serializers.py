"""
apps.courses.serializers
~~~~~~~~~~~~~~~~~~~~~~~~
"""

from __future__ import annotations

from rest_framework import serializers

from apps.accounts.models import AccountStatus, Role, User

from .models import CoInstructor, Course, Enrollment, normalise_join_code


def can_manage(user, course: Course) -> bool:
    """The course's instructor, its co-instructors and administrators may change it."""
    return bool(user and user.is_authenticated
                and (user.role == Role.ADMIN or course.is_taught_by(user)))


def can_administer(user, course: Course) -> bool:
    """Only the lead instructor and administrators delete a course or choose its co-instructors."""
    return bool(user and user.is_authenticated
                and (user.role == Role.ADMIN or course.instructor_id == user.pk))


class PersonSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)

    class Meta:
        model = User
        fields = ["id", "full_name", "email", "role"]
        read_only_fields = fields


class CourseSerializer(serializers.ModelSerializer):
    """
    A course as its instructor, an administrator or one of its students sees
    it.  ``join_code`` is only shown to people who can manage the course.

    ``instructor_id`` picks the instructor; only administrators may set it
    (the view enforces that), everyone else teaches the courses they create.
    ``co_instructors`` teach it alongside the instructor; ``can_administer``
    says whether the caller may delete the course and choose them.
    """

    instructor = PersonSerializer(read_only=True)
    instructor_id = serializers.PrimaryKeyRelatedField(
        source="instructor",
        queryset=User.objects.filter(
            role__in=[Role.INSTRUCTOR, Role.ADMIN], status=AccountStatus.ACTIVE),
        write_only=True,
        required=False,
        error_messages={"does_not_exist": "Choose an active instructor or administrator."},
    )
    join_code = serializers.SerializerMethodField()
    student_count = serializers.IntegerField(read_only=True, default=0)
    can_manage = serializers.SerializerMethodField()
    can_administer = serializers.SerializerMethodField()
    co_instructors = serializers.SerializerMethodField()
    joined_at = serializers.DateTimeField(read_only=True, default=None)

    class Meta:
        model = Course
        fields = [
            "id",
            "name",
            "code",
            "description",
            "status",
            "join_enabled",
            "join_code",
            "instructor",
            "instructor_id",
            "co_instructors",
            "student_count",
            "can_manage",
            "can_administer",
            "joined_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def _user(self):
        request = self.context.get("request")
        return getattr(request, "user", None)

    def get_join_code(self, obj: Course) -> str | None:
        return obj.join_code if can_manage(self._user(), obj) else None

    def get_can_manage(self, obj: Course) -> bool:
        return can_manage(self._user(), obj)

    def get_can_administer(self, obj: Course) -> bool:
        return can_administer(self._user(), obj)

    def get_co_instructors(self, obj: Course) -> list:
        links = sorted(obj.co_instructor_links.all(), key=lambda link: link.added_at)
        return PersonSerializer([link.user for link in links], many=True).data

    def validate_name(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Give the course a name.")
        return value

    def validate_code(self, value: str) -> str:
        return value.strip().upper()

    def validate_description(self, value: str) -> str:
        return value.strip()


class JoinCourseSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=32)

    def validate_code(self, value: str) -> str:
        code = normalise_join_code(value)
        if not code:
            raise serializers.ValidationError("Enter the course's join code.")
        return code


class MemberSerializer(serializers.ModelSerializer):
    """A student in a course, as the course's managers see them."""

    id = serializers.UUIDField(source="student.id", read_only=True)
    full_name = serializers.CharField(source="student.full_name", read_only=True)
    email = serializers.EmailField(source="student.email", read_only=True)
    status = serializers.CharField(source="student.status", read_only=True)
    added_by = serializers.SerializerMethodField()

    class Meta:
        model = Enrollment
        fields = ["id", "full_name", "email", "status", "joined_at", "added_by"]
        read_only_fields = fields

    def get_added_by(self, obj: Enrollment) -> str | None:
        """Who added the student, or None when they joined with the code."""
        if obj.added_by is None:
            return None
        return obj.added_by.full_name or obj.added_by.email


class BulkEnrolSerializer(serializers.Serializer):
    """Enrol many students in a course, optionally moving them out of another."""

    student_ids = serializers.ListField(
        child=serializers.UUIDField(), min_length=1, max_length=500)
    course_id = serializers.UUIDField()
    from_course_id = serializers.UUIDField(required=False, allow_null=True)


class AddMemberSerializer(serializers.Serializer):
    email = serializers.EmailField()

    def validate_email(self, value: str) -> User:
        student = User.objects.filter(email__iexact=value.strip()).first()
        if student is None or student.role != Role.STUDENT:
            raise serializers.ValidationError("No student account uses this email.")
        if student.status != AccountStatus.ACTIVE:
            raise serializers.ValidationError("This student's account is not active.")
        return student


class AddCoInstructorSerializer(serializers.Serializer):
    email = serializers.EmailField()

    def validate_email(self, value: str) -> User:
        user = User.objects.filter(email__iexact=value.strip()).first()
        if user is None or user.role != Role.INSTRUCTOR:
            raise serializers.ValidationError("No instructor account uses this email.")
        if user.status != AccountStatus.ACTIVE:
            raise serializers.ValidationError("This instructor's account is not active.")
        return user


class CoInstructorSerializer(serializers.ModelSerializer):
    """A co-instructor of a course, with when and by whom they were added."""

    id = serializers.UUIDField(source="user.id", read_only=True)
    full_name = serializers.CharField(source="user.full_name", read_only=True)
    email = serializers.EmailField(source="user.email", read_only=True)
    role = serializers.CharField(source="user.role", read_only=True)

    class Meta:
        model = CoInstructor
        fields = ["id", "full_name", "email", "role", "added_at"]
        read_only_fields = fields
