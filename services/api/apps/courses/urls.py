"""
apps.courses.urls
~~~~~~~~~~~~~~~~~
Courses and enrolment, mounted at /api/v1/courses/.
"""

from django.urls import path

from .announcement_views import AnnouncementDetailView, AnnouncementListCreateView
from .assignment_views import (
    AssignmentCheckSuggestView,
    AssignmentCheckView,
    AssignmentResetView,
    AssignmentDetailView,
    AssignmentDuplicateView,
    AssignmentListCreateView,
    AssignmentStartView,
    AssignmentSubmitView,
    AssignmentUnsubmitView,
    ExtensionView,
    GradeMissingView,
    SubmissionCheckView,
    SubmissionResetView,
    SubmissionListView,
    SubmissionReturnView,
)
from .dashboard_views import DashboardView
from .gradebook_views import GradebookView
from .views import (
    AdminBulkEnrolView,
    AdminCourseListView,
    AdminCourseStatsView,
    CoInstructorDetailView,
    CoInstructorsView,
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
    path("admin/enrol/", AdminBulkEnrolView.as_view(), name="course-admin-enrol"),
    path("dashboard/", DashboardView.as_view(), name="course-dashboard"),
    path("<uuid:course_id>/", CourseDetailView.as_view(), name="course-detail"),
    path("<uuid:course_id>/join-code/", CourseJoinCodeView.as_view(), name="course-join-code"),
    path("<uuid:course_id>/members/", CourseMembersView.as_view(), name="course-members"),
    path(
        "<uuid:course_id>/members/<uuid:user_id>/",
        CourseMemberDetailView.as_view(),
        name="course-member-detail",
    ),
    path("<uuid:course_id>/co-instructors/", CoInstructorsView.as_view(), name="course-co-instructors"),
    path(
        "<uuid:course_id>/co-instructors/<uuid:user_id>/",
        CoInstructorDetailView.as_view(),
        name="course-co-instructor-detail",
    ),
    # ── Assignments
    path("<uuid:course_id>/assignments/", AssignmentListCreateView.as_view(), name="assignment-list"),
    path("assignments/<uuid:assignment_id>/", AssignmentDetailView.as_view(), name="assignment-detail"),
    path("assignments/<uuid:assignment_id>/start/", AssignmentStartView.as_view(), name="assignment-start"),
    path("assignments/<uuid:assignment_id>/submit/", AssignmentSubmitView.as_view(), name="assignment-submit"),
    path("assignments/<uuid:assignment_id>/unsubmit/", AssignmentUnsubmitView.as_view(), name="assignment-unsubmit"),
    path("assignments/<uuid:assignment_id>/check/", AssignmentCheckView.as_view(), name="assignment-check"),
    path("assignments/<uuid:assignment_id>/reset/", AssignmentResetView.as_view(), name="assignment-reset"),
    path(
        "assignments/<uuid:assignment_id>/submissions/<uuid:student_id>/reset/",
        SubmissionResetView.as_view(), name="submission-reset",
    ),
    path("assignments/<uuid:assignment_id>/checks/suggest/", AssignmentCheckSuggestView.as_view(),
         name="assignment-check-suggest"),
    path("assignments/<uuid:assignment_id>/submissions/", SubmissionListView.as_view(), name="submission-list"),
    path(
        "assignments/<uuid:assignment_id>/submissions/<uuid:student_id>/return/",
        SubmissionReturnView.as_view(),
        name="submission-return",
    ),
    path(
        "assignments/<uuid:assignment_id>/submissions/<uuid:student_id>/check/",
        SubmissionCheckView.as_view(),
        name="submission-check",
    ),
    path("assignments/<uuid:assignment_id>/grade-missing/", GradeMissingView.as_view(),
         name="assignment-grade-missing"),
    path(
        "assignments/<uuid:assignment_id>/duplicate/",
        AssignmentDuplicateView.as_view(),
        name="assignment-duplicate",
    ),
    path(
        "assignments/<uuid:assignment_id>/submissions/<uuid:student_id>/extension/",
        ExtensionView.as_view(),
        name="submission-extension",
    ),
    # ── Gradebook and announcements
    path("<uuid:course_id>/gradebook/", GradebookView.as_view(), name="course-gradebook"),
    path("<uuid:course_id>/announcements/", AnnouncementListCreateView.as_view(), name="announcement-list"),
    path("announcements/<uuid:announcement_id>/", AnnouncementDetailView.as_view(), name="announcement-detail"),
]
