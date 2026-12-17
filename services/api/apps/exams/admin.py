from django.contrib import admin

from .models import Exam, ExamAttempt, Question


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ["__str__", "author", "status", "shared", "track", "domain", "topic", "difficulty"]
    list_filter = ["status", "shared", "track", "difficulty"]
    list_select_related = ["current", "author"]
    search_fields = ["current__prompt", "topic", "author__email"]
    raw_id_fields = ["author", "reviewer", "current"]


@admin.register(Exam)
class ExamAdmin(admin.ModelAdmin):
    list_display = ["title", "course", "status", "opens_at", "closes_at", "graded", "points"]
    list_filter = ["status", "graded"]
    search_fields = ["title", "course__name", "course__code"]
    raw_id_fields = ["course", "created_by"]


@admin.register(ExamAttempt)
class ExamAttemptAdmin(admin.ModelAdmin):
    list_display = ["exam", "student", "number", "status", "percent", "started_at", "submitted_at"]
    list_filter = ["status"]
    search_fields = ["exam__title", "student__email"]
    raw_id_fields = ["exam", "student"]
