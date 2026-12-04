from django.contrib import admin

from .models import Course, Enrollment


class EnrollmentInline(admin.TabularInline):
    model = Enrollment
    fk_name = "course"
    extra = 0
    raw_id_fields = ["student", "added_by"]


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    list_display = ["name", "code", "instructor", "status", "join_enabled", "created_at"]
    list_filter = ["status", "join_enabled"]
    search_fields = ["name", "code", "instructor__email"]
    raw_id_fields = ["instructor"]
    inlines = [EnrollmentInline]
