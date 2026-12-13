from datetime import timedelta
from unittest.mock import patch
import uuid

from celery.exceptions import Retry, SoftTimeLimitExceeded
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import AccountStatus
from apps.donors.models import BloodGroup
from apps.governance.models import ConsentType, record_consent
from apps.locations.models import Location, LocationLevel
from apps.notifications.adapters import (
    PermanentNotificationDeliveryError,
    TransientNotificationDeliveryError,
)
from apps.notifications.models import (
    DeliveryStatus,
    Notification,
    NotificationChannel,
    NotificationType,
)
from apps.notifications.tasks import process_notification, redrive_pending_notifications
from apps.requests.models import BloodRequest, BloodRequestStatus, RequestUrgency
from apps.requests.services import create_blood_request
from apps.requests.tasks import expire_due_blood_requests_task


User = get_user_model()


class BackgroundTaskReliabilityTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="notify-user@example.test",
            password="StrongPass!234",
            display_name="Notify User",
        )
        self.user.account_status = AccountStatus.ACTIVE
        self.user.email_verified_at = timezone.now()
        self.user.save(update_fields=["account_status", "email_verified_at"])
        record_consent(
            user=self.user,
            consent_type=ConsentType.OPTIONAL_NOTIFICATIONS,
            policy_version="draft-1",
            granted=True,
        )
        self.division = Location.objects.create(
            name_en="Dhaka",
            level=LocationLevel.DIVISION,
            is_active=True,
            source_name="test-source",
            source_version="1.0",
        )
        self.district = Location.objects.create(
            name_en="Dhaka",
            level=LocationLevel.DISTRICT,
            parent=self.division,
            is_active=True,
            source_name="test-source",
            source_version="1.0",
        )

    def _make_email_notification(self):
        return Notification.objects.create(
            recipient=self.user,
            notification_type=NotificationType.CONNECTION_MESSAGE,
            channel=NotificationChannel.EMAIL,
            idempotency_key=uuid.uuid4(),
            title="New message",
            body="You have a new message.",
        )

    def test_transient_failure_retries_and_logs_without_pii(self):
        notif = self._make_email_notification()
        with patch("apps.notifications.tasks.get_notification_adapter") as mock_get_adapter:
            mock_get_adapter.return_value.send.side_effect = TransientNotificationDeliveryError(
                "temporary 503"
            )
            with self.assertLogs("apps.notifications.tasks", level="WARNING") as logs:
                with patch.object(
                    process_notification, "retry", side_effect=Retry("retrying")
                ) as mock_retry:
                    with self.assertRaises(Retry):
                        process_notification(str(notif.pk))
            mock_retry.assert_called_once()
        notif.refresh_from_db()
        self.assertEqual(notif.delivery_status, DeliveryStatus.PENDING)
        self.assertEqual(logs.records[0].notification_id, str(notif.pk))
        self.assertNotIn("notify-user@example.test", "\n".join(logs.output))

    def test_permanent_failure_marks_failed_and_logs_error(self):
        notif = self._make_email_notification()
        with patch("apps.notifications.tasks.get_notification_adapter") as mock_get_adapter:
            mock_get_adapter.return_value.send.side_effect = PermanentNotificationDeliveryError(
                "invalid recipient"
            )
            with self.assertLogs("apps.notifications.tasks", level="ERROR") as logs:
                result = process_notification(str(notif.pk))
        self.assertEqual(result, "failed")
        notif.refresh_from_db()
        self.assertEqual(notif.delivery_status, DeliveryStatus.FAILED)
        self.assertNotIn("notify-user@example.test", "\n".join(logs.output))

    def test_soft_time_limit_triggers_retry_and_marks_failed_when_exhausted(self):
        notif = self._make_email_notification()
        with patch("apps.notifications.tasks.get_notification_adapter") as mock_get_adapter:
            mock_get_adapter.return_value.send.side_effect = SoftTimeLimitExceeded()
            with patch.object(
                process_notification, "retry", side_effect=Retry("timeout-retry")
            ):
                with self.assertRaises(Retry):
                    process_notification(str(notif.pk))

        # Simulate exhausted retries directly via request stack.
        process_notification.push_request(retries=process_notification.max_retries)
        try:
            with patch("apps.notifications.tasks.get_notification_adapter") as mock_get_adapter:
                mock_get_adapter.return_value.send.side_effect = SoftTimeLimitExceeded()
                with self.assertLogs("apps.notifications.tasks", level="ERROR"):
                    result = process_notification(str(notif.pk))
        finally:
            process_notification.pop_request()
        self.assertEqual(result, "failed")
        notif.refresh_from_db()
        self.assertEqual(notif.delivery_status, DeliveryStatus.FAILED)

    def test_redrive_validates_bounds_and_uses_stable_task_id(self):
        with self.assertRaises(ValueError):
            redrive_pending_notifications(batch_size=0)
        with self.assertRaises(ValueError):
            redrive_pending_notifications(batch_size=501)

        notif = self._make_email_notification()
        with patch.object(process_notification, "apply_async") as mock_apply:
            count = redrive_pending_notifications(batch_size=10)
        self.assertEqual(count, 1)
        mock_apply.assert_called_once_with(args=[str(notif.pk)], task_id=str(notif.pk))

    def test_expire_due_blood_requests_task_and_beat_schedule(self):
        self.assertIn("expire-due-blood-requests-every-5-minutes", settings.CELERY_BEAT_SCHEDULE)
        self.assertIn("redrive-pending-notifications-every-minute", settings.CELERY_BEAT_SCHEDULE)

        due_br = create_blood_request(
            user=self.user,
            values={
                "blood_group": BloodGroup.B_POSITIVE,
                "units_requested": 1,
                "required_at": timezone.now() + timedelta(hours=12),
                "division": self.division,
                "district": self.district,
                "urgency": RequestUrgency.URGENT,
                "public_listing_enabled": True,
            },
            publish=True,
        )
        BloodRequest.objects.filter(pk=due_br.pk).update(
            created_at=timezone.now() - timedelta(days=2),
            expires_at=timezone.now() - timedelta(minutes=5),
        )
        future_br = create_blood_request(
            user=self.user,
            values={
                "blood_group": BloodGroup.O_POSITIVE,
                "units_requested": 1,
                "required_at": timezone.now() + timedelta(days=2),
                "division": self.division,
                "district": self.district,
                "urgency": RequestUrgency.URGENT,
                "public_listing_enabled": True,
            },
            publish=True,
        )

        with self.assertRaises(ValueError):
            expire_due_blood_requests_task(batch_size=0)

        expired_count = expire_due_blood_requests_task(batch_size=100)
        self.assertEqual(expired_count, 1)
        due_br.refresh_from_db()
        future_br.refresh_from_db()
        self.assertEqual(due_br.status, BloodRequestStatus.EXPIRED)
        self.assertEqual(future_br.status, BloodRequestStatus.OPEN)
