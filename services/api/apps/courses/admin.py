from django.contrib import admin

from .models import Assignment, CoInstructor, Course, Enrollment, Submission


class EnrollmentInline(admin.TabularInline):
    model = Enrollment
    fk_name = "course"
    extra = 0
    raw_id_fields = ["student", "added_by"]


class CoInstructorInline(admin.TabularInline):
    model = CoInstructor
    fk_name = "course"
    extra = 0
    raw_id_fields = ["user", "added_by"]


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    list_display = ["name", "code", "instructor", "status", "join_enabled", "created_at"]
    list_filter = ["status", "join_enabled"]
    search_fields = ["name", "code", "instructor__email"]
    raw_id_fields = ["instructor"]
    inlines = [CoInstructorInline, EnrollmentInline]


class SubmissionInline(admin.TabularInline):
    model = Submission
    extra = 0
    raw_id_fields = ["student", "lab", "graded_by"]
    readonly_fields = ["started_at", "submitted_at", "returned_at"]


@admin.register(Assignment)
class AssignmentAdmin(admin.ModelAdmin):
    list_display = ["title", "course", "status", "due_at", "points", "created_at"]
    list_filter = ["status"]
    search_fields = ["title", "course__name", "course__code"]
    raw_id_fields = ["course", "starter_lab", "created_by"]
    exclude = ["starter_topology"]
    inlines = [SubmissionInline]
