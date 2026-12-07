"""
apps.accounts.settings_views
~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Platform settings, mounted at /api/v1/settings/.

* ``GET/PATCH /settings/``       — every setting (admin only)
* ``GET /settings/public/``      — what the sign-in pages need to know, for anyone
"""

from rest_framework import permissions, serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import PlatformSettings
from .permissions import IsPlatformAdmin


class PlatformSettingsSerializer(serializers.ModelSerializer):
    updated_by = serializers.SerializerMethodField()

    class Meta:
        model = PlatformSettings
        fields = ["allow_self_registration", "updated_at", "updated_by"]
        read_only_fields = ["updated_at", "updated_by"]

    def get_updated_by(self, obj) -> str:
        user = obj.updated_by
        return (user.full_name or user.email) if user else ""


def public_settings() -> dict:
    return {"allow_self_registration": PlatformSettings.current().allow_self_registration}


class PlatformSettingsView(APIView):
    permission_classes = [IsPlatformAdmin]

    def get(self, request):
        return Response(PlatformSettingsSerializer(PlatformSettings.current()).data)

    def patch(self, request):
        settings = PlatformSettings.current()
        serializer = PlatformSettingsSerializer(settings, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save(updated_by=request.user)
        return Response(serializer.data)


class PublicSettingsView(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def get(self, request):
        return Response(public_settings())
