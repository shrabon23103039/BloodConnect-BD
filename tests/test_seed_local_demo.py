"""Tests for the local-only synthetic demo seeding command."""

from io import StringIO
from unittest.mock import MagicMock, patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError


@pytest.mark.django_db
def test_seed_local_demo_dry_run_rolls_back():
    from apps.accounts.models import User
    from apps.connections.models import Connection, ContactRequest, Conversation, Message
    from apps.donors.models import DonorProfile
    from apps.notifications.models import Notification
    from apps.requests.models import BloodRequest

    out = StringIO()
    call_command("seed_local_demo", "--count=15", "--seed=42", "--dry-run", stdout=out)
    output = out.getvalue()
    assert "DRY-RUN (rolled back)" in output
    assert User.objects.count() == 0
    assert DonorProfile.objects.count() == 0
    assert BloodRequest.objects.count() == 0
    assert ContactRequest.objects.count() == 0
    assert Connection.objects.count() == 0
    assert Conversation.objects.count() == 0
    assert Message.objects.count() == 0
    assert Notification.objects.count() == 0


@pytest.mark.django_db
def test_seed_local_demo_is_idempotent_and_safe(client):
    from apps.accounts.models import User
    from apps.connections.models import Connection, ContactRequest, Conversation, Message
    from apps.donors.models import DonorProfile
    from apps.locations.models import Location
    from apps.notifications.models import DeliveryStatus, Notification, NotificationChannel
    from apps.requests.models import BloodRequest

    out1 = StringIO()
    call_command(
        "seed_local_demo",
        "--count=30",
        "--seed=20261207",
        "--demo-password=DemoLoginPass!2026",
        "--confirm-local-demo",
        stdout=out1,
    )
    assert User.objects.count() == 30
    assert DonorProfile.objects.count() == 20
    assert BloodRequest.objects.count() == 6
    assert ContactRequest.objects.count() == 10
    assert Connection.objects.count() == 7
    assert Conversation.objects.count() == 5
    assert Message.objects.count() == 30
    assert Notification.objects.count() == 40

    # Synthetic identity, location, and notification safety checks.
    assert not User.objects.filter(is_staff=True).exists()
    assert not User.objects.filter(is_superuser=True).exists()
    assert not User.objects.filter(phone_e164__isnull=False).exists()
    assert all(email.endswith("@example.com") for email in User.objects.values_list("email", flat=True))
    assert not Location.objects.filter(is_active=True).exists()
    assert not Notification.objects.exclude(
        channel=NotificationChannel.IN_APP,
        delivery_status=DeliveryStatus.SENT,
    ).exists()

    # Demo user can authenticate with the configured demo password.
    assert client.login(username="local_demo_user_0001@example.com", password="DemoLoginPass!2026")

    # Geographic search works on seeded synthetic donors.
    nearby = DonorProfile.objects.discoverable_near(
        latitude=23.8041,
        longitude=90.3667,
        radius_km=10.0,
    )
    assert len(nearby) > 0

    # Second run must be completely idempotent.
    out2 = StringIO()
    call_command(
        "seed_local_demo",
        "--count=30",
        "--seed=20261207",
        "--confirm-local-demo",
        stdout=out2,
    )
    assert User.objects.count() == 30
    assert DonorProfile.objects.count() == 20
    assert Message.objects.count() == 30
    assert Notification.objects.count() == 40
    assert "users: created=0, skipped=30" in out2.getvalue()


def test_seed_local_demo_1000_user_target_scaling():
    from apps.connections.management.commands.seed_local_demo import _scaled_targets

    targets = _scaled_targets(1000)
    assert targets == {
        "users": 1000,
        "donor_profiles": 667,
        "blood_requests": 200,
        "contact_requests": 333,
        "connections": 233,
        "conversations": 167,
        "messages": 1000,
        "notifications": 1333,
    }


@pytest.mark.django_db
def test_seed_local_demo_refuses_non_development_and_remote_targets(settings):
    with patch.dict("os.environ", {"DJANGO_SETTINGS_MODULE": "config.settings.production"}):
        with pytest.raises(CommandError, match="local development"):
            call_command("seed_local_demo", "--count=15")

    settings.REDIS_URL = "rediss://default:secret@example-upstash.upstash.io:6379/0"
    with pytest.raises(CommandError, match="non-local REDIS_URL"):
        call_command("seed_local_demo", "--count=15")


@pytest.mark.django_db
def test_seed_local_demo_requires_confirm_and_rejects_remote_db_in_dev(settings):
    settings.DEBUG = True
    settings.REDIS_URL = "redis://redis:6379/0"
    settings.CELERY_BROKER_URL = "redis://redis:6379/1"

    fake_conn = MagicMock()
    fake_conn.vendor = "postgresql"
    fake_conn.settings_dict = {"NAME": "neondb", "HOST": "ep-remote.neon.tech", "PORT": "5432"}
    with (
        patch.dict("os.environ", {"DJANGO_SETTINGS_MODULE": "config.settings.development"}),
        patch("apps.connections.management.commands.seed_local_demo.connection", fake_conn),
    ):
        with pytest.raises(CommandError, match="bcbd_dev"):
            call_command("seed_local_demo", "--count=15")

    fake_conn.settings_dict = {"NAME": "bcbd_dev", "HOST": "db", "PORT": "5432"}
    fake_cursor = MagicMock()
    fake_cursor.fetchone.return_value = ("bcbd_dev", "172.20.0.3/32")
    fake_conn.cursor.return_value.__enter__.return_value = fake_cursor
    with (
        patch.dict("os.environ", {"DJANGO_SETTINGS_MODULE": "config.settings.development"}),
        patch("apps.connections.management.commands.seed_local_demo.connection", fake_conn),
    ):
        with pytest.raises(CommandError, match="--confirm-local-demo"):
            call_command("seed_local_demo", "--count=15")
