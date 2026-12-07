"""Platform settings, mounted at /api/v1/settings/."""

from django.urls import path

from .settings_views import PlatformSettingsView, PublicSettingsView

urlpatterns = [
    path("", PlatformSettingsView.as_view(), name="platform-settings"),
    path("public/", PublicSettingsView.as_view(), name="platform-settings-public"),
]
