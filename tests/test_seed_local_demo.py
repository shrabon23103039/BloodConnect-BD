"""Tests for the local-only synthetic demo seeding command."""

from io import StringIO
from unittest.mock import MagicMock, patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse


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

    # Nearby matching stays disabled until the documented boundary approval is satisfied.
    nearby = client.get(
        reverse("donors:search"),
        {"latitude": "23.8041", "longitude": "90.3667", "radius_km": "10"},
    )
    assert nearby.context["invalid_filters"]
    assert nearby.context["page_obj"].paginator.count == 0
    assert "23.8041" not in nearby.content.decode()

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


@pytest.mark.django_db
def test_dhaka_chat_demo_dry_run_and_full_approval_to_chat_workflow(client):
    from django.urls import reverse

    from apps.accounts.models import User
    from apps.connections.models import (
        Connection,
        ContactRequest,
        ContactRequestStatus,
        Conversation,
        Message,
    )
    from apps.donors.models import BloodGroup, DonorProfile
    from apps.requests.models import BloodRequest, BloodRequestStatus

    # Dry-run with --include-dhaka-chat-demo must leave zero persistent rows.
    dry_out = StringIO()
    call_command(
        "seed_local_demo",
        "--count=15",
        "--seed=20261207",
        "--include-dhaka-chat-demo",
        "--dry-run",
        stdout=dry_out,
    )
    assert "DRY-RUN (rolled back)" in dry_out.getvalue()
    assert User.objects.count() == 0

    # Real seed with known local demo password.
    call_command(
        "seed_local_demo",
        "--count=15",
        "--seed=20261207",
        "--include-dhaka-chat-demo",
        "--demo-password=DhakaDemoPass!2026",
        "--confirm-local-demo",
        stdout=StringIO(),
    )

    requester = User.objects.get(email="dhaka_requester@example.com")
    donor_user = User.objects.get(email="dhaka_donor@example.com")
    unrelated = User.objects.get(email="dhaka_area_donor_01@example.com")
    assert User.objects.filter(email__startswith="dhaka_area_donor_").count() == 10

    # A coordinate query cannot discover map-only seed profiles before approval.
    nearby_b_plus = client.get(
        reverse("donors:search"),
        {
            "blood_group": BloodGroup.B_POSITIVE,
            "latitude": "23.8041",
            "longitude": "90.3667",
            "radius_km": "10",
        },
    )
    assert nearby_b_plus.context["invalid_filters"]
    assert nearby_b_plus.context["page_obj"].paginator.count == 0
    assert donor_user.display_name not in nearby_b_plus.content.decode()

    # Requester owns an eligible OPEN blood request; ContactRequest is PENDING; no Connection/Conversation yet.
    dhaka_req = BloodRequest.objects.get(requester=requester, status=BloodRequestStatus.OPEN)
    assert dhaka_req.blood_group == BloodGroup.B_POSITIVE
    cr = ContactRequest.objects.get(recipient=requester, donor_profile__user=donor_user, blood_request=dhaka_req)
    assert cr.status == ContactRequestStatus.PENDING
    assert not Connection.objects.filter(contact_request=cr).exists()
    assert not Conversation.objects.filter(connection__contact_request=cr).exists()

    # Requester cannot access chat before approval.
    assert client.login(username="dhaka_requester@example.com", password="DhakaDemoPass!2026")
    assert client.get(reverse("connection_inbox")).status_code == 200
    assert str(cr.pk) not in client.get(reverse("connection_inbox")).content.decode()
    client.logout()

    # Donor sees incoming pending request and approves it.
    assert client.login(username="dhaka_donor@example.com", password="DhakaDemoPass!2026")
    inc_resp = client.get(reverse("connections:incoming"))
    assert inc_resp.status_code == 200
    assert str(cr.pk) in inc_resp.content.decode()

    accept_resp = client.post(
        reverse("connections:action", kwargs={"contact_request_id": cr.pk, "action": "accept"})
    )
    assert accept_resp.status_code == 302
    cr.refresh_from_db()
    assert cr.status == ContactRequestStatus.ACCEPTED
    conn = Connection.objects.get(contact_request=cr)
    conv = Conversation.objects.get(connection=conn)

    # Donor can access chat and send a message.
    chat_url = reverse("connection_conversation", kwargs={"connection_id": conn.pk})
    msg_api_url = reverse("api_v1:connection_messages", args=[conn.pk])
    assert client.get(chat_url).status_code == 200
    d_post = client.post(msg_api_url, data={"body": "Hello from Dhaka donor!"}, content_type="application/json")
    assert d_post.status_code == 201
    client.logout()

    # Requester can now access chat, read donor's message, and reply.
    assert client.login(username="dhaka_requester@example.com", password="DhakaDemoPass!2026")
    assert client.get(chat_url).status_code == 200
    r_post = client.post(msg_api_url, data={"body": "Thank you, see you at Mirpur!"}, content_type="application/json")
    assert r_post.status_code == 201
    msgs = list(Message.objects.filter(conversation=conv).order_by("created_at").values_list("body", flat=True))
    assert msgs == ["Hello from Dhaka donor!", "Thank you, see you at Mirpur!"]
    client.logout()

    # Unrelated user cannot access conversation.
    assert client.login(username="dhaka_area_donor_01@example.com", password="DhakaDemoPass!2026")
    assert client.get(chat_url).status_code == 404
    assert client.get(msg_api_url).status_code in (403, 404)
    client.logout()

    # Re-running the seed creates no duplicates.
    user_total = User.objects.count()
    cr_total = ContactRequest.objects.count()
    call_command(
        "seed_local_demo",
        "--count=15",
        "--seed=20261207",
        "--include-dhaka-chat-demo",
        "--confirm-local-demo",
        stdout=StringIO(),
    )
    assert User.objects.count() == user_total
    assert ContactRequest.objects.count() == cr_total
