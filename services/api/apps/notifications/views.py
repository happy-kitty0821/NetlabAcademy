"""
apps.notifications.views
~~~~~~~~~~~~~~~~~~~~~~~~
Your own notifications, mounted at /api/v1/notifications/.

    GET  /                 newest first, paginated; ?unread=1 for unread only
    GET  /summary/         {unread, latest_at}: cheap enough to poll
    POST /<id>/read/       mark one read
    POST /read-all/        mark them all read

Nobody can see or touch anyone else's notifications (404).
"""

from __future__ import annotations

from django.db.models import Max
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Notification
from .serializers import NotificationSerializer


def _mine(user):
    return Notification.objects.filter(recipient=user)


class NotificationListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = NotificationSerializer

    def get_queryset(self):
        qs = _mine(self.request.user).select_related("actor").order_by("-created_at", "-id")
        if self.request.query_params.get("unread") in ("1", "true"):
            qs = qs.filter(read_at__isnull=True)
        return qs


class NotificationSummaryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        unread = _mine(request.user).filter(read_at__isnull=True)
        latest = unread.aggregate(latest=Max("created_at"))["latest"]
        return Response({"unread": unread.count(), "latest_at": latest})


class NotificationReadView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, notification_id):
        n = get_object_or_404(_mine(request.user).select_related("actor"), pk=notification_id)
        if n.read_at is None:
            n.read_at = timezone.now()
            n.save(update_fields=["read_at"])
        return Response(NotificationSerializer(n).data)


class NotificationReadAllView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        updated = _mine(request.user).filter(read_at__isnull=True).update(read_at=timezone.now())
        return Response({"updated": updated})
