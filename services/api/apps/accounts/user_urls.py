"""
apps.accounts.user_urls
~~~~~~~~~~~~~~~~~~~~~~~
Administrator user management, mounted at /api/v1/users/.
"""

from django.urls import path

from .views import UserBulkStatusView, UserDetailView, UserInviteView, UserListCreateView

urlpatterns = [
    path("", UserListCreateView.as_view(), name="user-list"),
    path("bulk-status/", UserBulkStatusView.as_view(), name="user-bulk-status"),
    path("<uuid:user_id>/", UserDetailView.as_view(), name="user-detail"),
    path("<uuid:user_id>/invite/", UserInviteView.as_view(), name="user-invite"),
]
