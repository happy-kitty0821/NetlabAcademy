"""
apps.accounts.user_urls
~~~~~~~~~~~~~~~~~~~~~~~
Administrator user management, mounted at /api/v1/users/.
"""

from django.urls import path

from .views import (
    UserBulkStatusView, UserCredentialsView, UserDetailView, UserImportView, UserInviteView,
    UserListCreateView, UserResetLinkView, UserSummaryView,
)

urlpatterns = [
    path("", UserListCreateView.as_view(), name="user-list"),
    path("summary/", UserSummaryView.as_view(), name="user-summary"),
    path("bulk-status/", UserBulkStatusView.as_view(), name="user-bulk-status"),
    path("import/", UserImportView.as_view(), name="user-import"),
    path("<uuid:user_id>/", UserDetailView.as_view(), name="user-detail"),
    path("<uuid:user_id>/invite/", UserInviteView.as_view(), name="user-invite"),
    path("<uuid:user_id>/credentials/", UserCredentialsView.as_view(), name="user-credentials"),
    path("<uuid:user_id>/reset-link/", UserResetLinkView.as_view(), name="user-reset-link"),
]
