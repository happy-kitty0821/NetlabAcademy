"""
apps.accounts.user_urls
~~~~~~~~~~~~~~~~~~~~~~~
Administrator user management, mounted at /api/v1/users/.
"""

from django.urls import path

from .views import (
    UserBulkStatusView, UserDetailView, UserImportView, UserInviteView, UserListCreateView,
)

urlpatterns = [
    path("", UserListCreateView.as_view(), name="user-list"),
    path("bulk-status/", UserBulkStatusView.as_view(), name="user-bulk-status"),
    path("import/", UserImportView.as_view(), name="user-import"),
    path("<uuid:user_id>/", UserDetailView.as_view(), name="user-detail"),
    path("<uuid:user_id>/invite/", UserInviteView.as_view(), name="user-invite"),
]
