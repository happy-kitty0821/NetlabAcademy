"""
apps.courses.announcement_views
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
    GET    <course>/announcements/      everyone in the course, newest first
    POST   <course>/announcements/      managers: post one (students are notified)
    PATCH  announcements/<id>/          managers: edit it (no new notification)
    DELETE announcements/<id>/          managers: delete it
"""

from __future__ import annotations

from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import notices
from .models import Announcement, CourseStatus
from .serializers import PersonSerializer
from .views import managed_course, visible_course


class AnnouncementSerializer(serializers.ModelSerializer):
    author = PersonSerializer(read_only=True)
    edited = serializers.SerializerMethodField()

    class Meta:
        model = Announcement
        fields = ["id", "title", "body", "author", "edited", "created_at", "updated_at"]
        read_only_fields = ["id", "author", "edited", "created_at", "updated_at"]

    def get_edited(self, obj: Announcement) -> bool:
        # Saving stamps both times a moment apart, so allow a little slack.
        return (obj.updated_at - obj.created_at).total_seconds() > 5

    def validate_title(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Give the announcement a title.")
        return value

    def validate_body(self, value: str) -> str:
        value = value.strip()
        if len(value) > 5000:
            raise serializers.ValidationError("Keep it under 5000 characters.")
        return value


class AnnouncementListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, course_id):
        course = visible_course(request.user, course_id)
        qs = course.announcements.select_related("author")
        return Response(AnnouncementSerializer(qs, many=True).data)

    def post(self, request, course_id):
        course = managed_course(request.user, course_id, "post announcements in")
        if course.status == CourseStatus.ARCHIVED:
            raise ValidationError({"detail": ["Restore the course before posting announcements."]})
        serializer = AnnouncementSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        announcement = serializer.save(course=course, author=request.user)
        notices.announcement_posted(announcement, request.user)
        return Response(AnnouncementSerializer(announcement).data, status=status.HTTP_201_CREATED)


class AnnouncementDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def _managed(self, request, announcement_id) -> Announcement:
        announcement = get_object_or_404(
            Announcement.objects.select_related("author"), pk=announcement_id)
        managed_course(request.user, announcement.course_id, "change announcements in")
        return announcement

    def patch(self, request, announcement_id):
        announcement = self._managed(request, announcement_id)
        serializer = AnnouncementSerializer(announcement, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    def delete(self, request, announcement_id):
        self._managed(request, announcement_id).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
