"""Tests for authenticated WebSocket connection chat and HTTP fallback."""

import asyncio
import sys
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
import uuid

from asgiref.sync import async_to_sync
from channels.db import database_sync_to_async
from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator

if sys.platform == "win32" and hasattr(asyncio, "WindowsProactorEventLoopPolicy"):
    # Daphne's import switches Windows to SelectorEventLoopPolicy, which breaks Playwright subprocesses.
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.connections.models import Connection, ContactRequestStatus, Message
from apps.connections.routing import websocket_urlpatterns
from apps.connections.services import (
    create_contact_request,
    transition_contact_request,
)
from apps.donors.models import (
    AvailabilityStatus,
    DonorAreaLocationSource,
    DonorProfile,
)
from apps.governance.models import ConsentRecord, ConsentSource, ConsentType
from apps.requests.models import BloodRequest, BloodRequestStatus
from config.asgi import create_application


User = get_user_model()


def _ws_app():
    return URLRouter(websocket_urlpatterns)


class WebSocketChatTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.requester = User.objects.create_user(
            email="ws_requester@example.com",
            password="WsTestPassword!123",
            display_name="WS Requester",
        )
        self.requester.account_status = "ACTIVE"
        self.requester.email_verified_at = timezone.now()
        self.requester.save()

        self.donor = User.objects.create_user(
            phone_e164="+8801700000551",
            password="WsTestPassword!123",
            display_name="WS Donor",
        )
        self.donor.account_status = "ACTIVE"
        self.donor.phone_verified_at = timezone.now()
        self.donor.save()

        self.outsider = User.objects.create_user(
            email="ws_outsider@example.com",
            password="WsTestPassword!123",
            display_name="WS Outsider",
        )
        self.outsider.account_status = "ACTIVE"
        self.outsider.email_verified_at = timezone.now()
        self.outsider.save()

        self.donor_profile = DonorProfile.objects.create(
            user=self.donor,
            public_alias="WS Donor Alias",
            blood_group="O+",
            availability_status=AvailabilityStatus.AVAILABLE,
            visibility_enabled=True,
            profile_status="ACTIVE",
            donation_area_label="Mirpur-1, Dhaka",
            donation_area_latitude=Decimal("23.80420000"),
            donation_area_longitude=Decimal("90.36670000"),
            location_source=DonorAreaLocationSource.MAP_PIN,
            location_confirmed_at=timezone.now(),
        )
        ConsentRecord.objects.create(
            user=self.donor,
            consent_type=ConsentType.DONOR_DISCOVERY,
            granted=True,
            policy_version="2026.1",
            source=ConsentSource.WEB,
        )
        ConsentRecord.objects.create(
            user=self.donor,
            consent_type=ConsentType.DONOR_AREA_STORAGE,
            granted=True,
            policy_version="2026.1",
            source=ConsentSource.WEB,
        )

        self.blood_request = BloodRequest.objects.create(
            requester=self.requester,
            blood_group="O+",
            units_requested=1,
            urgency="URGENT",
            required_at=timezone.now() + timedelta(days=2),
            expires_at=timezone.now() + timedelta(days=3),
            status=BloodRequestStatus.OPEN,
        )
        self.contact_request = create_contact_request(
            recipient=self.requester,
            donor_profile_id=self.donor_profile.pk,
            blood_request_id=self.blood_request.pk,
            message="Need O+ blood",
        )
        transition_contact_request(
            user=self.donor,
            contact_request_id=self.contact_request.pk,
            target_status=ContactRequestStatus.ACCEPTED,
        )
        self.connection = Connection.objects.get(contact_request=self.contact_request)
        self.ws_path = f"/ws/connections/{self.connection.pk}/chat/"

    def test_unauthenticated_and_non_participant_connections_are_rejected(self):
        async def _run():
            anon = WebsocketCommunicator(_ws_app(), self.ws_path)
            connected, code = await anon.connect()
            self.assertFalse(connected)
            self.assertEqual(code, 4401)

            outsider = WebsocketCommunicator(_ws_app(), self.ws_path)
            outsider.scope["user"] = self.outsider
            connected, code = await outsider.connect()
            self.assertFalse(connected)
            self.assertEqual(code, 4403)

            bad_id = WebsocketCommunicator(
                _ws_app(), f"/ws/connections/{uuid.uuid4()}/chat/"
            )
            bad_id.scope["user"] = self.requester
            connected, code = await bad_id.connect()
            self.assertFalse(connected)
            self.assertEqual(code, 4403)

        async_to_sync(_run)()

    def test_asgi_session_authentication_and_origin_validation_are_active(self):
        self.client.force_login(self.requester)
        session_id = self.client.cookies["sessionid"].value
        cookie_header = f"sessionid={session_id}".encode()

        async def _run():
            asgi_application = create_application()
            allowed = WebsocketCommunicator(
                asgi_application,
                self.ws_path,
                headers=[
                    (b"host", b"testserver"),
                    (b"origin", b"http://testserver"),
                    (b"cookie", cookie_header),
                ],
            )
            connected, result = await allowed.connect()
            self.assertTrue(connected, f"Allowed session/origin was rejected: {result}")
            await allowed.disconnect()

            rejected_origin = WebsocketCommunicator(
                asgi_application,
                self.ws_path,
                headers=[
                    (b"host", b"testserver"),
                    (b"origin", b"https://attacker.invalid"),
                    (b"cookie", cookie_header),
                ],
            )
            connected, _ = await rejected_origin.connect()
            self.assertFalse(connected)

        with override_settings(ALLOWED_HOSTS=["testserver", "localhost"]):
            async_to_sync(_run)()

    def test_two_participants_exchange_real_time_messages_without_private_data(self):
        async def _run():
            req_comm = WebsocketCommunicator(_ws_app(), self.ws_path)
            req_comm.scope["user"] = self.requester
            donor_comm = WebsocketCommunicator(_ws_app(), self.ws_path)
            donor_comm.scope["user"] = self.donor

            c1, _ = await req_comm.connect()
            c2, _ = await donor_comm.connect()
            self.assertTrue(c1)
            self.assertTrue(c2)

            await req_comm.send_json_to(
                {"type": "send_message", "body": "Hello from requester"}
            )
            req_event = await req_comm.receive_json_from()
            donor_event = await donor_comm.receive_json_from()

            self.assertEqual(req_event["type"], "chat_message")
            self.assertEqual(donor_event["type"], "chat_message")
            self.assertEqual(req_event["message"]["body"], "Hello from requester")
            self.assertEqual(donor_event["message"]["body"], "Hello from requester")
            self.assertTrue(req_event["message"]["is_mine"])
            self.assertFalse(donor_event["message"]["is_mine"])

            # Ensure no phone, email, or author_id is leaked in WebSocket events.
            for event in (req_event, donor_event):
                self.assertEqual(
                    set(event["message"].keys()),
                    {"id", "body", "created_at", "is_mine"},
                )
                serialized = str(event)
                self.assertNotIn("+8801700000551", serialized)
                self.assertNotIn("ws_requester@example.com", serialized)

            await donor_comm.send_json_to(
                {"type": "send_message", "body": "Reply from donor"}
            )
            donor_ack = await donor_comm.receive_json_from()
            req_incoming = await req_comm.receive_json_from()
            self.assertTrue(donor_ack["message"]["is_mine"])
            self.assertFalse(req_incoming["message"]["is_mine"])
            self.assertEqual(req_incoming["message"]["body"], "Reply from donor")

            await req_comm.disconnect()
            await donor_comm.disconnect()

        async_to_sync(_run)()
        self.assertEqual(Message.objects.count(), 2)

    def test_validation_length_limit_and_idempotency(self):
        async def _run():
            comm = WebsocketCommunicator(_ws_app(), self.ws_path)
            comm.scope["user"] = self.requester
            connected, _ = await comm.connect()
            self.assertTrue(connected)

            # Empty message rejected
            await comm.send_json_to({"type": "send_message", "body": "   "})
            err1 = await comm.receive_json_from()
            self.assertEqual(err1["type"], "error")
            self.assertEqual(err1["code"], "message_rejected")

            # > 2000 chars rejected
            await comm.send_json_to({"type": "send_message", "body": "a" * 2001})
            err2 = await comm.receive_json_from()
            self.assertEqual(err2["type"], "error")
            self.assertEqual(err2["code"], "message_rejected")

            # Duplicate idempotency_key creates only 1 message
            idem = str(uuid.uuid4())
            await comm.send_json_to(
                {"type": "send_message", "body": "Unique once", "idempotency_key": idem}
            )
            ev1 = await comm.receive_json_from()
            await comm.send_json_to(
                {"type": "send_message", "body": "Unique once", "idempotency_key": idem}
            )
            ev2 = await comm.receive_json_from()
            self.assertEqual(ev1["message"]["id"], ev2["message"]["id"])

            await comm.disconnect()

        async_to_sync(_run)()
        self.assertEqual(Message.objects.filter(body="Unique once").count(), 1)

    def test_websocket_send_uses_the_http_chat_rate_limit(self):
        async def _run():
            comm = WebsocketCommunicator(_ws_app(), self.ws_path)
            comm.scope["user"] = self.requester
            connected, _ = await comm.connect()
            self.assertTrue(connected)

            await comm.send_json_to({"type": "ping"})
            self.assertEqual(await comm.receive_json_from(), {"type": "pong"})

            with patch("apps.connections.consumers.CONNECTION_CHAT_SEND_LIMIT", 2):
                for body in ("first", "second"):
                    await comm.send_json_to(
                        {"type": "send_message", "body": body}
                    )
                    event = await comm.receive_json_from()
                    self.assertEqual(event["type"], "chat_message")

                await comm.send_json_to(
                    {"type": "send_message", "body": "rate limited"}
                )
                error = await comm.receive_json_from()
                self.assertEqual(error["type"], "error")
                self.assertEqual(error["code"], "rate_limited")

            await comm.disconnect()

        async_to_sync(_run)()
        self.assertEqual(Message.objects.count(), 2)

    def test_websocket_send_fails_closed_when_throttle_cache_is_unavailable(self):
        async def _run():
            comm = WebsocketCommunicator(_ws_app(), self.ws_path)
            comm.scope["user"] = self.requester
            connected, _ = await comm.connect()
            self.assertTrue(connected)
            with patch(
                "apps.connections.consumers._consume_message_rate_limit",
                side_effect=ConnectionError("cache unavailable"),
            ):
                await comm.send_json_to(
                    {"type": "send_message", "body": "must not be saved"}
                )
                output = await comm.receive_output()
                self.assertEqual(output["type"], "websocket.close")
                self.assertEqual(output["code"], 1013)

        async_to_sync(_run)()
        self.assertEqual(Message.objects.count(), 0)

    def test_authorization_and_lifecycle_are_rechecked_for_each_send(self):
        async def _run():
            comm = WebsocketCommunicator(_ws_app(), self.ws_path)
            comm.scope["user"] = self.requester
            connected, _ = await comm.connect()
            self.assertTrue(connected)

            await database_sync_to_async(
                lambda: BloodRequest.objects.filter(pk=self.blood_request.pk).update(
                    status=BloodRequestStatus.CANCELLED
                )
            )()
            await comm.send_json_to(
                {"type": "send_message", "body": "closed request"}
            )
            error = await comm.receive_json_from()
            self.assertEqual(error["type"], "error")
            self.assertEqual(error["code"], "message_rejected")
            await comm.disconnect()

        async_to_sync(_run)()
        self.assertEqual(Message.objects.count(), 0)

    def test_disconnect_reconnect_and_http_fallback(self):
        async def _run():
            req_comm = WebsocketCommunicator(_ws_app(), self.ws_path)
            req_comm.scope["user"] = self.requester
            donor_comm = WebsocketCommunicator(_ws_app(), self.ws_path)
            donor_comm.scope["user"] = self.donor

            await req_comm.connect()
            await donor_comm.connect()

            # Requester disconnects while donor sends a message
            await req_comm.disconnect()
            await donor_comm.send_json_to(
                {"type": "send_message", "body": "Sent while requester offline"}
            )
            await donor_comm.receive_json_from()
            self.assertTrue(await req_comm.receive_nothing(timeout=0.1))

            # Requester reconnects cleanly
            req_comm2 = WebsocketCommunicator(_ws_app(), self.ws_path)
            req_comm2.scope["user"] = self.requester
            connected, _ = await req_comm2.connect()
            self.assertTrue(connected)
            await req_comm2.disconnect()
            await donor_comm.disconnect()

        async_to_sync(_run)()

        # HTTP fallback retrieves the missed message and supports HTTP POST
        self.client.force_login(self.requester)
        api_url = reverse("api_v1:connection_messages", args=[self.connection.pk])
        get_resp = self.client.get(api_url)
        self.assertEqual(get_resp.status_code, 200)
        bodies = [item["body"] for item in get_resp.json()["results"]]
        self.assertIn("Sent while requester offline", bodies)

        post_resp = self.client.post(
            api_url,
            data={"body": "HTTP fallback message"},
            content_type="application/json",
        )
        self.assertEqual(post_resp.status_code, 201)
        self.assertEqual(Message.objects.filter(body="HTTP fallback message").count(), 1)

    def test_channel_layer_error_closes_gracefully_without_handshake_crash(self):
        from unittest.mock import AsyncMock, patch
        from channels.testing import WebsocketCommunicator
        from asgiref.sync import async_to_sync

        async def _run():
            comm = WebsocketCommunicator(_ws_app(), self.ws_path)
            comm.scope["user"] = self.requester
            with patch(
                "channels.layers.InMemoryChannelLayer.group_add",
                new=AsyncMock(side_effect=OSError("Simulated Redis DB error")),
            ):
                connected, close_code = await comm.connect()
                self.assertFalse(connected)
                self.assertEqual(close_code, 4503)

        async_to_sync(_run)()

