"""
apps.courses.urls
~~~~~~~~~~~~~~~~~
Courses and enrolment, mounted at /api/v1/courses/.
"""

from django.urls import path

from .views import (
    AdminCourseListView,
    AdminCourseStatsView,
    CourseDetailView,
    CourseJoinCodeView,
    CourseJoinView,
    CourseListCreateView,
    CourseMemberDetailView,
    CourseMembersView,
)

urlpatterns = [
    path("", CourseListCreateView.as_view(), name="course-list-create"),
    path("join/", CourseJoinView.as_view(), name="course-join"),
    path("admin/", AdminCourseListView.as_view(), name="course-admin-list"),
    path("admin/stats/", AdminCourseStatsView.as_view(), name="course-admin-stats"),
    path("<uuid:course_id>/", CourseDetailView.as_view(), name="course-detail"),
    path("<uuid:course_id>/join-code/", CourseJoinCodeView.as_view(), name="course-join-code"),
    path("<uuid:course_id>/members/", CourseMembersView.as_view(), name="course-members"),
    path(
        "<uuid:course_id>/members/<uuid:user_id>/",
        CourseMemberDetailView.as_view(),
        name="course-member-detail",
    ),
]
