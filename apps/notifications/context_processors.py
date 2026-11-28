"""Expose the current user's unread in-app notification count to the app shell."""

from django.db.models import Count, Q

from apps.notifications.models import (
    Notification,
    NotificationChannel,
    NotificationType,
)


def unread_in_app_count(request):
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {
            "unread_notification_count": 0,
            "unread_chat_notification_count": 0,
        }
    counts = (
        Notification.objects.filter(
            recipient_id=user.pk,
            channel=NotificationChannel.IN_APP,
            read_at__isnull=True,
        ).aggregate(
            unread_notification_count=Count("pk"),
            unread_chat_notification_count=Count(
                "pk",
                filter=Q(
                    notification_type=NotificationType.CONNECTION_MESSAGE,
                    resource_type="connection",
                ),
            ),
        )
    )
    return {
        "unread_notification_count": counts["unread_notification_count"] or 0,
        "unread_chat_notification_count": counts["unread_chat_notification_count"] or 0,
    }
