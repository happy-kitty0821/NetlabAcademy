"""apps.notifications.serializers"""

from rest_framework import serializers

from .models import Notification


class NotificationSerializer(serializers.ModelSerializer):
    actor_name = serializers.SerializerMethodField()
    read = serializers.SerializerMethodField()

    class Meta:
        model = Notification
        fields = [
            "id", "kind", "title", "body", "link", "actor_name", "count",
            "created_at", "read_at", "read",
        ]

    def get_actor_name(self, obj) -> str | None:
        return (obj.actor.full_name or obj.actor.email) if obj.actor else None

    def get_read(self, obj) -> bool:
        return obj.read_at is not None
