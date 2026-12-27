import json
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AccountStatus
from apps.api.token_services import issue_token_pair
from apps.connections.models import ContactRequest, ContactRequestStatus, Message
from apps.donors.models import (
    AvailabilityStatus,
    BloodGroup,
    DonorProfile,
    DonorProfileStatus,
)
from apps.governance.models import ConsentType, record_consent
from apps.locations.models import Location, LocationLevel
from apps.requests.models import BloodRequest, BloodRequestStatus
from apps.requests.services import create_blood_request


User = get_user_model()


class ApiResourceTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.division = self.location("Synthetic division", LocationLevel.DIVISION)
        self.district = self.location("Synthetic district", LocationLevel.DISTRICT, self.division)
        self.upazila = self.location("Synthetic upazila", LocationLevel.UPAZILA, self.district)
        self.recipient = self.make_user("api-recipient@example.test")
        self.donor_user = self.make_user("api-donor@example.test", verified_email=True)
        self.donor_user.phone_e164 = "+8801700000010"
        self.donor_user.phone_verified_at = timezone.now()
        self.donor_user.save(update_fields=["phone_e164", "phone_verified_at", "updated_at"])
        self.other = self.make_user("api-other@example.test")
        self.donor = DonorProfile.objects.create(
            user=self.donor_user,
            blood_group=BloodGroup.O_POSITIVE,
            division=self.division,
            district=self.district,
            upazila=self.upazila,
            availability_status=AvailabilityStatus.AVAILABLE,
            visibility_enabled=True,
            profile_status=DonorProfileStatus.ACTIVE,
            public_alias="Public synthetic alias",
            share_email_after_accept=True,
        )
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.DONOR_DISCOVERY,
            policy_version="draft-1",
            granted=True,
        )
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.EMAIL_SHARE_AFTER_ACCEPT,
            policy_version="draft-1",
            granted=True,
        )
        self.blood_request = create_blood_request(
            user=self.recipient,
            values=self.request_values(),
            publish=True,
        )

    @staticmethod
    def location(name, level, parent=None, **extra):
        return Location.objects.create(
            name_en=name,
            level=level,
            parent=parent,
            source_name="Synthetic API fixture",
            source_version="synthetic-v1",
            **extra,
        )

    @staticmethod
    def make_user(email, *, verified_email=False):
        user = User.objects.create_user(
            email=email,
            password="Synthetic-Unique-Password!947",
            display_name="Synthetic API person",
        )
        user.account_status = AccountStatus.ACTIVE
        if verified_email:
            user.email_verified_at = timezone.now()
        user.save(update_fields=["account_status", "email_verified_at", "updated_at"])
        return user

    def request_values(self):
        return {
            "blood_group": BloodGroup.O_POSITIVE,
            "units_requested": 1,
            "required_at": timezone.now() + timedelta(days=2),
            "division": self.division,
            "district": self.district,
            "upazila": self.upazila,
            "facility_name": "Private synthetic facility",
            "facility_address": "Private synthetic address",
            "urgency": "NORMAL",
            "description": "Private synthetic description",
            "public_listing_enabled": True,
            "expires_at": timezone.now() + timedelta(days=3),
        }

    def authenticate(self, user):
        token_pair = issue_token_pair(user=user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token_pair['access_token']}")
        return token_pair

    def create_accepted_connection(self, blood_request=None):
        self.authenticate(self.recipient)
        created = self.client.post(
            reverse("api_v1:contact_request_list"),
            {
                "donor_id": str(self.donor.pk),
                "blood_request_id": str((blood_request or self.blood_request).pk),
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        contact_request_id = created.json()["id"]
        self.authenticate(self.donor_user)
        accepted = self.client.post(
            reverse(
                "api_v1:contact_request_action",
                args=[contact_request_id, "accept"],
            ),
            {},
            format="json",
        )
        self.assertEqual(accepted.status_code, 200, accepted.data)
        return ContactRequest.objects.get(pk=contact_request_id).connection.pk

    def test_guest_donor_search_is_paginated_and_consent_gated(self):
        response = self.client.get(reverse("api_v1:donor_list"))
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["count"], 1)
        donor = payload["results"][0]
        self.assertEqual(donor["public_alias"], "Public synthetic alias")
        self.assertNotIn("email", donor)
        self.assertNotIn("phone_e164", donor)
        self.assertNotIn("user", donor)
        self.assertNotIn(self.donor_user.email, str(payload))
        private_user = self.make_user("no-consent@example.test")
        DonorProfile.objects.create(
            user=private_user,
            blood_group=BloodGroup.A_POSITIVE,
            division=self.division,
            district=self.district,
            availability_status=AvailabilityStatus.AVAILABLE,
            visibility_enabled=True,
            profile_status=DonorProfileStatus.ACTIVE,
        )
        self.assertEqual(self.client.get(reverse("api_v1:donor_list")).json()["count"], 1)

    def test_coordinate_query_is_rejected_until_matching_is_approved(self):
        baseline = self.client.get(reverse("api_v1:donor_list"))
        coordinate_query = self.client.get(
            reverse("api_v1:donor_list"),
            {"latitude": "23.7465", "longitude": "90.3760", "radius_km": "5"},
        )

        self.assertEqual(baseline.status_code, 200)
        self.assertEqual(coordinate_query.status_code, 400)
        self.assertNotIn("23.7465", str(coordinate_query.json()))
        self.assertNotIn("90.3760", str(coordinate_query.json()))
        self.assertEqual(len(baseline.json()["results"]), 1)

    def test_guest_api_search_filters_city_locations_without_exposing_private_fields(self):
        corporation = self.location(
            "Synthetic DNCC", LocationLevel.CITY_CORPORATION, self.district
        )
        zone = self.location("Synthetic Zone", LocationLevel.ZONE, corporation)
        ward = self.location(
            "Ward 1", LocationLevel.WARD, zone, corporation_scope=corporation
        )
        city_user = self.make_user("city-donor@example.test", verified_email=True)
        city_profile = DonorProfile.objects.create(
            user=city_user,
            blood_group=BloodGroup.A_POSITIVE,
            division=self.division,
            district=self.district,
            city_corporation=corporation,
            city_zone=zone,
            ward=ward,
            availability_status=AvailabilityStatus.AVAILABLE,
            visibility_enabled=True,
            profile_status=DonorProfileStatus.ACTIVE,
            public_alias="Synthetic City Donor",
        )
        record_consent(
            user=city_user,
            consent_type=ConsentType.DONOR_DISCOVERY,
            policy_version="draft-1",
            granted=True,
        )
        response = self.client.get(
            reverse("api_v1:donor_list"),
            {
                "division": str(self.division.pk),
                "district": str(self.district.pk),
                "city_corporation": str(corporation.pk),
                "city_zone": str(zone.pk),
                "ward": str(ward.pk),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 1)
        result = response.json()["results"][0]
        self.assertEqual(result["id"], str(city_profile.pk))
        self.assertEqual(result["city_corporation"], "Synthetic DNCC")
        self.assertEqual(result["city_zone"], "Synthetic Zone")
        self.assertEqual(result["ward"], "Ward 1")
        self.assertNotIn("thana_name", result)
        self.assertNotIn(city_user.email, str(result))

    def test_blood_request_public_and_owner_serialization_and_permissions(self):
        precise_address = "Unit 7, 123 Exact Example Street, Synthetic City, Building B"
        map_request = create_blood_request(
            user=self.recipient,
            values={
                **self.request_values(),
                "division": None,
                "district": None,
                "upazila": None,
                "request_location_label": precise_address,
                "request_location_latitude": Decimal("23.74650000"),
                "request_location_longitude": Decimal("90.37600000"),
                "request_location_place_id": "synthetic-private-place-id",
                "request_location_source": "GOOGLE_PLACE",
                "request_location_confirmed": True,
            },
            publish=True,
        )
        list_response = self.client.get(reverse("api_v1:blood_request_list"))
        self.assertEqual(list_response.status_code, 200)
        public_item = next(
            item
            for item in list_response.json()["results"]
            if item["id"] == str(map_request.pk)
        )
        self.assertIsNone(public_item["request_location_label"])
        self.assertNotIn(precise_address, str(public_item))
        self.assertIsNone(public_item["division"])
        self.assertIsNone(public_item["district"])
        self.assertNotIn("request_location_latitude", public_item)
        self.assertNotIn("request_location_longitude", public_item)
        self.assertNotIn("request_location_place_id", public_item)
        self.assertNotIn("23.74650000", str(public_item))
        self.assertNotIn("synthetic-private-place-id", str(public_item))
        self.assertNotIn("facility_address", public_item)
        self.assertNotIn("description", public_item)
        self.assertNotIn(self.recipient.email, str(public_item))

        map_detail_url = reverse("api_v1:blood_request_detail", args=[map_request.pk])
        public_detail = self.client.get(map_detail_url).json()
        self.assertIsNone(public_detail["request_location_label"])
        self.assertNotIn(precise_address, str(public_detail))
        self.assertNotIn("request_location_latitude", public_detail)
        self.assertNotIn("request_location_longitude", public_detail)
        self.assertNotIn("request_location_place_id", public_detail)

        self.authenticate(self.recipient)
        owner_map_detail = self.client.get(map_detail_url)
        self.assertEqual(owner_map_detail.status_code, 200)
        self.assertEqual(owner_map_detail.json()["request_location_label"], precise_address)
        self.client.credentials()

        detail_url = reverse("api_v1:blood_request_detail", args=[self.blood_request.pk])
        self.assertNotIn("facility_address", self.client.get(detail_url).json())
        self.authenticate(self.recipient)
        owner_response = self.client.get(detail_url)
        self.assertEqual(owner_response.status_code, 200)
        self.assertEqual(owner_response.json()["facility_address"], "Private synthetic address")
        self.assertEqual(owner_response.json()["description"], "Private synthetic description")

        # Keep the model's expiry-after-creation invariant while making the
        # request expired relative to the time the API reads it.
        BloodRequest.objects.filter(pk=self.blood_request.pk).update(
            expires_at=self.blood_request.created_at + timedelta(microseconds=1)
        )
        self.client.credentials()
        self.assertEqual(self.client.get(detail_url).status_code, 404)
        self.authenticate(self.recipient)
        self.assertEqual(self.client.get(detail_url).status_code, 200)

        self.client.credentials()
        unauthenticated = self.client.post(
            reverse("api_v1:blood_request_list"),
            {"blood_group": "O+", "units_requested": 1},
            format="json",
        )
        self.assertEqual(unauthenticated.status_code, 401)

        self.authenticate(self.other)
        forbidden_update = self.client.patch(
            detail_url,
            {"description": "Attempted unauthorized change"},
            format="json",
        )
        self.assertEqual(forbidden_update.status_code, 403)

    def test_direct_api_post_cannot_publish_precise_location_label(self):
        precise_address = "Unit 7, 123 Exact Example Street, Synthetic City, Building B"
        self.authenticate(self.recipient)
        values = self.request_values()
        values["division"] = str(self.division.pk)
        values["district"] = str(self.district.pk)
        values["upazila"] = str(self.upazila.pk)
        values["required_at"] = values["required_at"].isoformat()
        values["expires_at"] = values["expires_at"].isoformat()
        values.update(
            {
                "request_location_label": precise_address,
                "request_location_latitude": "23.74650000",
                "request_location_longitude": "90.37600000",
                "request_location_source": "GOOGLE_PLACE",
                "request_location_confirmed": True,
            }
        )

        created = self.client.post(
            reverse("api_v1:blood_request_list"), values, format="json"
        )

        self.assertEqual(created.status_code, 201, created.data)
        request_id = created.data["id"]
        self.assertNotIn(precise_address, str(created.data))
        stored = BloodRequest.objects.get(pk=request_id)
        self.assertEqual(stored.request_location_label, "")
        self.client.credentials()
        public_detail = self.client.get(
            reverse("api_v1:blood_request_detail", args=[request_id])
        )
        self.assertEqual(public_detail.status_code, 200)
        self.assertIsNone(public_detail.json()["request_location_label"])
        self.assertNotIn(precise_address, str(public_detail.json()))

    def test_service_created_precise_map_label_is_private_in_public_api(self):
        from apps.requests.services import create_blood_request

        precise_address = "Unit 7, 123 Exact Example Street, Synthetic City, Building B"
        required_at = timezone.localtime(timezone.now() + timedelta(days=2))
        expires_at = timezone.localtime(timezone.now() + timedelta(days=3))

        created_item = create_blood_request(
            user=self.recipient,
            values={
                "blood_group": "O+",
                "units_requested": 1,
                "required_at": required_at,
                "expires_at": expires_at,
                "request_location_label": precise_address,
                "request_location_latitude": "23.74650000",
                "request_location_longitude": "90.37600000",
                "request_location_source": "GOOGLE_PLACE",
                "request_location_confirmed": True,
                "facility_name": "",
                "facility_address": "",
                "urgency": "NORMAL",
                "description": "",
                "public_listing_enabled": True,
            },
            publish=True,
        )
        assert created_item is not None
        created = type("Resp", (), {"status_code": 302})()

        self.assertEqual(created.status_code, 302)
        stored = BloodRequest.objects.get(
            requester=self.recipient,
            request_location_label=precise_address,
        )
        public_list = self.client.get(reverse("api_v1:blood_request_list"))
        self.assertEqual(public_list.status_code, 200)
        public_item = next(
            item
            for item in public_list.json()["results"]
            if item["id"] == str(stored.pk)
        )
        self.assertIsNone(public_item["request_location_label"])
        self.assertNotIn(precise_address, str(public_list.json()))
        public_detail = self.client.get(
            reverse("api_v1:blood_request_detail", args=[stored.pk])
        )
        self.assertEqual(public_detail.status_code, 200)
        self.assertIsNone(public_detail.json()["request_location_label"])
        self.assertNotIn(precise_address, str(public_detail.json()))

    def test_blood_request_create_update_and_close_use_domain_lifecycle(self):
        self.authenticate(self.recipient)
        values = self.request_values()
        values["division"] = str(self.division.pk)
        values["district"] = str(self.district.pk)
        values["upazila"] = str(self.upazila.pk)
        values["required_at"] = values["required_at"].isoformat()
        values["expires_at"] = values["expires_at"].isoformat()
        created = self.client.post(reverse("api_v1:blood_request_list"), values, format="json")
        self.assertEqual(created.status_code, 201, created.data)
        request_id = created.data["id"]
        self.assertEqual(created.data["status"], "OPEN")
        self.assertEqual(created.data["facility_address"], "Private synthetic address")

        updated = self.client.patch(
            reverse("api_v1:blood_request_detail", args=[request_id]),
            {"description": "Updated private synthetic description"},
            format="json",
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.data["description"], "Updated private synthetic description")

        closed = self.client.post(
            reverse("api_v1:blood_request_transition", args=[request_id, "close"]),
            {},
            format="json",
        )
        self.assertEqual(closed.status_code, 200)
        self.assertEqual(closed.data["status"], "FULFILLED")

    def test_contact_request_participants_and_post_accept_consent_disclosure(self):
        create_url = reverse("api_v1:contact_request_list")
        self.authenticate(self.recipient)
        created = self.client.post(
            create_url,
            {
                "donor_id": str(self.donor.pk),
                "blood_request_id": str(self.blood_request.pk),
                "message": "Synthetic private contact message",
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201)
        contact_request_id = created.json()["id"]
        detail_url = reverse("api_v1:contact_request_detail", args=[contact_request_id])
        pending = self.client.get(detail_url)
        self.assertEqual(pending.json()["contact"], None)
        self.assertEqual(pending.json()["message"], "Synthetic private contact message")
        self.assertNotIn(self.donor_user.email, str(pending.json()))

        self.authenticate(self.other)
        self.assertEqual(self.client.get(detail_url).status_code, 404)
        self.authenticate(self.donor_user)
        accepted = self.client.post(
            reverse("api_v1:contact_request_action", args=[contact_request_id, "accept"]),
            {},
            format="json",
        )
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.json()["status"], ContactRequestStatus.ACCEPTED)
        self.assertIsNone(accepted.json()["contact"])

        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.PHONE_SHARE_AFTER_ACCEPT,
            policy_version="draft-1",
            granted=True,
        )
        self.authenticate(self.recipient)
        disclosed = self.client.get(detail_url)
        self.assertEqual(
            disclosed.json()["contact"],
            {"phone": "+8801700000010", "email": self.donor_user.email},
        )
        self.assertEqual(ContactRequest.objects.get(pk=contact_request_id).status, ContactRequestStatus.ACCEPTED)
        connection = self.client.get(reverse("api_v1:connection_list"))
        self.assertEqual(connection.status_code, 200)
        connection_id = connection.json()["results"][0]["id"]
        connection_detail_url = reverse("api_v1:connection_detail", args=[connection_id])
        self.assertEqual(
            self.client.get(connection_detail_url).json()["contact"],
            {"phone": "+8801700000010", "email": self.donor_user.email},
        )
        self.authenticate(self.other)
        self.assertEqual(self.client.get(connection_detail_url).status_code, 404)
        self.authenticate(self.recipient)
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.EMAIL_SHARE_AFTER_ACCEPT,
            policy_version="draft-1",
            granted=False,
        )
        self.assertEqual(
            self.client.get(detail_url).json()["contact"],
            {"phone": "+8801700000010"},
        )
        close = self.client.post(
            reverse("api_v1:connection_action", args=[connection_id, "close"]),
            {},
            format="json",
        )
        self.assertEqual(close.status_code, 200)
        self.assertEqual(close.json()["status"], "CLOSED")
        self.assertIsNone(close.json()["contact"])

    def test_validation_errors_use_request_correlated_safe_envelope(self):
        self.authenticate(self.recipient)
        response = self.client.post(
            reverse("api_v1:contact_request_list"),
            {},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["error"]["code"], "VALIDATION_ERROR")
        self.assertIn("donor_id", response.data["error"]["fields"])
        self.assertEqual(response.data["error"]["request_id"], response["X-Request-ID"])

    def test_api_search_throttle_uses_safe_error_envelope(self):
        url = reverse("api_v1:donor_list")
        for _ in range(30):
            self.assertEqual(self.client.get(url).status_code, 200)
        throttled = self.client.get(url)
        self.assertEqual(throttled.status_code, 429)
        self.assertEqual(throttled.json()["error"]["code"], "RATE_LIMITED")
        self.assertEqual(throttled["Retry-After"], "60")
        self.assertEqual(throttled.json()["error"]["request_id"], throttled["X-Request-ID"])

    def test_connection_messages_allow_both_participants_with_private_response_allowlist(self):
        connection_id = self.create_accepted_connection()
        messages_url = reverse("api_v1:connection_messages", args=[connection_id])

        self.authenticate(self.recipient)
        empty_history = self.client.get(messages_url)
        self.assertEqual(empty_history.status_code, 200)
        self.assertEqual(empty_history.json()["count"], 0)

        requester_send = self.client.post(
            messages_url,
            {"body": "  Synthetic requester message  "},
            format="json",
        )
        self.assertEqual(requester_send.status_code, 201, requester_send.data)
        self.assertEqual(requester_send.json()["body"], "Synthetic requester message")
        self.assertTrue(requester_send.json()["is_mine"])
        self.assertEqual(
            set(requester_send.json()),
            {"id", "body", "created_at", "is_mine"},
        )
        self.assertNotIn(self.donor_user.email, str(requester_send.json()))
        self.assertEqual(Message.objects.get().author, self.recipient)

        self.authenticate(self.donor_user)
        donor_history = self.client.get(messages_url)
        self.assertEqual(donor_history.status_code, 200)
        self.assertEqual(donor_history.json()["results"][0]["body"], "Synthetic requester message")
        self.assertFalse(donor_history.json()["results"][0]["is_mine"])
        donor_send = self.client.post(
            messages_url,
            {"body": "Synthetic donor reply"},
            format="json",
        )
        self.assertEqual(donor_send.status_code, 201, donor_send.data)
        self.assertTrue(donor_send.json()["is_mine"])
        self.assertEqual(
            Message.objects.get(body="Synthetic donor reply").author,
            self.donor_user,
        )

        self.authenticate(self.recipient)
        shared_history = self.client.get(messages_url)
        self.assertEqual(
            [item["body"] for item in shared_history.json()["results"]],
            ["Synthetic requester message", "Synthetic donor reply"],
        )
        self.assertEqual(
            [item["is_mine"] for item in shared_history.json()["results"]],
            [True, False],
        )

    def test_connection_message_session_posts_require_csrf(self):
        connection_id = self.create_accepted_connection()
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.recipient)
        chat_page = csrf_client.get(
            reverse("connection_conversation", args=[connection_id])
        )
        self.assertEqual(chat_page.status_code, 200)
        csrf_token = csrf_client.cookies["csrftoken"].value
        messages_url = reverse("api_v1:connection_messages", args=[connection_id])
        payload = json.dumps({"body": "Synthetic CSRF-protected message"})

        rejected = csrf_client.post(
            messages_url,
            data=payload,
            content_type="application/json",
        )
        self.assertEqual(rejected.status_code, 403)
        self.assertEqual(Message.objects.count(), 0)

        accepted = csrf_client.post(
            messages_url,
            data=payload,
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(accepted.status_code, 201, accepted.content)
        self.assertEqual(Message.objects.count(), 1)

    def test_connection_messages_require_authentication_and_hide_nonparticipant_ids(self):
        connection_id = self.create_accepted_connection()
        messages_url = reverse("api_v1:connection_messages", args=[connection_id])
        self.authenticate(self.recipient)
        seeded = self.client.post(
            messages_url,
            {"body": "Private synthetic chat text"},
            format="json",
        )
        self.assertEqual(seeded.status_code, 201)

        self.client.credentials()
        self.assertEqual(self.client.get(messages_url).status_code, 401)
        self.assertEqual(
            self.client.post(messages_url, {"body": "Unauthorized"}, format="json").status_code,
            401,
        )

        self.authenticate(self.other)
        for response in (
            self.client.get(messages_url),
            self.client.post(messages_url, {"body": "Unauthorized"}, format="json"),
        ):
            self.assertEqual(response.status_code, 404)
            self.assertNotIn("Private synthetic chat text", str(response.content))
            self.assertNotIn(self.donor_user.email, str(response.content))

        missing_url = reverse("api_v1:connection_messages", args=[uuid4()])
        missing_get = self.client.get(missing_url)
        missing_post = self.client.post(
            missing_url,
            {"body": "Unknown connection"},
            format="json",
        )
        self.assertEqual(missing_get.status_code, 404)
        self.assertEqual(missing_post.status_code, 404)
        malformed_url = "/api/v1/connections/not-a-uuid/messages/"
        self.assertEqual(self.client.get(malformed_url).status_code, 404)
        self.assertEqual(Message.objects.count(), 1)

    def test_connection_message_rejects_empty_whitespace_oversized_and_non_text_payloads(self):
        connection_id = self.create_accepted_connection()
        messages_url = reverse("api_v1:connection_messages", args=[connection_id])
        self.authenticate(self.recipient)

        for body in ("", " \t\n", "x" * 2001):
            with self.subTest(body_length=len(body)):
                response = self.client.post(
                    messages_url,
                    {"body": body},
                    format="json",
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")

        for payload in (
            {"body": 123},
            {"body": "text only", "attachment": "not accepted"},
        ):
            with self.subTest(payload=payload):
                response = self.client.post(messages_url, payload, format="json")
                self.assertEqual(response.status_code, 400)

        self.assertEqual(Message.objects.count(), 0)

    def test_connection_message_history_is_readable_but_sending_stops_with_closed_lifecycle(self):
        scenarios = ("connection_closed", "request_closed", "request_expired")
        for scenario in scenarios:
            with self.subTest(scenario=scenario):
                blood_request = create_blood_request(
                    user=self.recipient,
                    values=self.request_values(),
                    publish=True,
                )
                connection_id = self.create_accepted_connection(blood_request)
                messages_url = reverse(
                    "api_v1:connection_messages",
                    args=[connection_id],
                )
                self.authenticate(self.recipient)
                seeded = self.client.post(
                    messages_url,
                    {"body": "Readable history"},
                    format="json",
                )
                self.assertEqual(seeded.status_code, 201, seeded.data)

                if scenario == "connection_closed":
                    closed = self.client.post(
                        reverse(
                            "api_v1:connection_action",
                            args=[connection_id, "close"],
                        ),
                        {},
                        format="json",
                    )
                    self.assertEqual(closed.status_code, 200, closed.data)
                elif scenario == "request_closed":
                    BloodRequest.objects.filter(pk=blood_request.pk).update(
                        status=BloodRequestStatus.FULFILLED
                    )
                else:
                    expires_at = timezone.now() - timedelta(days=1)
                    BloodRequest.objects.filter(pk=blood_request.pk).update(
                        created_at=expires_at - timedelta(days=1),
                        expires_at=expires_at,
                    )

                history = self.client.get(messages_url)
                self.assertEqual(history.status_code, 200)
                self.assertEqual(history.json()["results"][0]["body"], "Readable history")

                send = self.client.post(
                    messages_url,
                    {"body": "Must remain read-only"},
                    format="json",
                )
                self.assertEqual(send.status_code, 400)
                self.assertEqual(Message.objects.filter(conversation__connection_id=connection_id).count(), 1)

    def test_connection_message_history_is_chronological_and_bounded_to_twenty_per_page(self):
        connection_id = self.create_accepted_connection()
        conversation = ContactRequest.objects.get(
            connection__pk=connection_id
        ).connection.conversation
        first_created = timezone.now() - timedelta(days=1)
        for index in range(25):
            Message.objects.create(
                conversation=conversation,
                author=self.recipient,
                body=f"Message {index:02d}",
                created_at=first_created + timedelta(seconds=index),
            )

        self.authenticate(self.recipient)
        messages_url = reverse("api_v1:connection_messages", args=[connection_id])
        first_page = self.client.get(messages_url)
        second_page = self.client.get(f"{messages_url}?page=2")
        self.assertEqual(first_page.status_code, 200)
        self.assertEqual(first_page.json()["count"], 25)
        self.assertEqual(len(first_page.json()["results"]), 20)
        self.assertIsNotNone(first_page.json()["next"])
        self.assertEqual(len(second_page.json()["results"]), 5)
        self.assertIsNone(second_page.json()["next"])
        self.assertEqual(
            [item["body"] for item in first_page.json()["results"]],
            [f"Message {index:02d}" for index in range(20)],
        )
        self.assertEqual(
            [item["body"] for item in second_page.json()["results"]],
            [f"Message {index:02d}" for index in range(20, 25)],
        )

    def test_connection_message_send_throttle_uses_existing_safe_api_response(self):
        connection_id = self.create_accepted_connection()
        messages_url = reverse("api_v1:connection_messages", args=[connection_id])
        self.authenticate(self.recipient)
        for index in range(30):
            response = self.client.post(
                messages_url,
                {"body": f"Rate-limit message {index}"},
                format="json",
            )
            self.assertEqual(response.status_code, 201, response.data)

        throttled = self.client.post(
            messages_url,
            {"body": "Rate limit exceeded"},
            format="json",
        )
        self.assertEqual(throttled.status_code, 429)
        self.assertEqual(throttled.json()["error"]["code"], "RATE_LIMITED")
        self.assertEqual(throttled["Retry-After"], "60")
        self.assertEqual(Message.objects.count(), 30)

    def test_geo_only_donor_is_not_returned_by_admin_search_or_coordinate_search(self):
        from django.utils import timezone
        from apps.donors.models import DonorAreaLocationSource
        from apps.governance.models import ConsentType, record_consent

        geo_user = self.make_user("geo-api-donor@example.test")
        geo_profile = DonorProfile.objects.create(
            user=geo_user,
            blood_group=BloodGroup.B_POSITIVE,
            donation_area_label="Mirpur Private Label",
            donation_area_latitude="23.80410000",
            donation_area_longitude="90.36670000",
            location_source=DonorAreaLocationSource.MAP_PIN,
            location_confirmed_at=timezone.now(),
            availability_status=AvailabilityStatus.AVAILABLE,
            public_alias="Geo API Donor",
            visibility_enabled=True,
            profile_status=DonorProfileStatus.ACTIVE,
        )
        record_consent(
            user=geo_user,
            consent_type=ConsentType.DONOR_DISCOVERY,
            policy_version="draft-1",
            granted=True,
        )
        record_consent(
            user=geo_user,
            consent_type=ConsentType.DONOR_AREA_STORAGE,
            policy_version="draft-1",
            granted=True,
        )

        # Administrative search excludes map-only profiles.
        no_geo = self.client.get(reverse("api_v1:donor_list"))
        self.assertEqual(no_geo.status_code, 200)
        self.assertNotIn(str(geo_profile.pk), [row["id"] for row in no_geo.json()["results"]])

        # The coordinate query is rejected until the required boundary approval exists.
        geo_resp = self.client.get(
            reverse("api_v1:donor_list"),
            {"latitude": "23.8041", "longitude": "90.3667", "radius_km": "10"},
        )
        self.assertEqual(geo_resp.status_code, 400)
        self.assertNotIn("23.8041", str(geo_resp.json()))
        self.assertNotIn("90.3667", str(geo_resp.json()))

        # DonorDetailApiView supports contactable() geo-only donors.
        detail_resp = self.client.get(reverse("api_v1:donor_detail", args=[geo_profile.pk]))
        self.assertEqual(detail_resp.status_code, 200)
        self.assertEqual(detail_resp.json()["public_alias"], "Geo API Donor")

        # Coordinate matching remains disabled regardless of coordinate values.
        self.assertEqual(
            self.client.get(reverse("api_v1:donor_list"), {"latitude": "95", "longitude": "90"}).status_code,
            400,
        )
        self.assertEqual(
            self.client.get(reverse("api_v1:donor_list"), {"latitude": "23.8", "longitude": "90.3", "radius_km": "99"}).status_code,
            400,
        )

    def test_blood_request_api_permissions_and_write_throttling(self):
        from django.utils import timezone
        from datetime import timedelta
        from apps.requests.models import RequestUrgency
        from apps.requests.services import create_blood_request

        br = create_blood_request(
            user=self.recipient,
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
        list_url = reverse("api_v1:blood_request_list")
        detail_url = reverse("api_v1:blood_request_detail", args=[br.pk])
        cancel_url = reverse("api_v1:blood_request_transition", args=[br.pk, "cancel"])

        # Public GET remains 200; anonymous write methods return 401.
        self.assertEqual(self.client.get(list_url).status_code, 200)
        self.assertEqual(self.client.get(detail_url).status_code, 200)
        self.assertEqual(self.client.post(list_url, {}, format="json").status_code, 401)
        self.assertEqual(self.client.patch(detail_url, {"units_requested": 2}, format="json").status_code, 401)
        self.assertEqual(self.client.post(cancel_url, {}, format="json").status_code, 401)

        # Authenticated PATCH enforces 30/3600s IP throttle.
        self.authenticate(self.recipient)
        for _ in range(30):
            resp = self.client.patch(detail_url, {"units_requested": 2}, format="json")
            self.assertEqual(resp.status_code, 200)
        throttled_patch = self.client.patch(detail_url, {"units_requested": 2}, format="json")
        self.assertEqual(throttled_patch.status_code, 429)

        # Transition endpoint enforces 30/3600s IP throttle too.
        for _ in range(30):
            resp = self.client.post(cancel_url, {}, format="json")
            self.assertEqual(resp.status_code, 200)
        throttled_cancel = self.client.post(cancel_url, {}, format="json")
        self.assertEqual(throttled_cancel.status_code, 429)

    def test_trusted_vs_untrusted_proxy_ip_extraction_and_account_status_gates(self):
        from django.test import RequestFactory, override_settings
        from apps.accounts.models import AccountStatus
        from apps.accounts.throttling import client_ip_from_request

        rf = RequestFactory()
        spoofed_req = rf.get(
            "/",
            REMOTE_ADDR="198.51.100.10",
            HTTP_X_FORWARDED_FOR="203.0.113.5, 10.0.0.2",
        )
        # Untrusted REMOTE_ADDR ignores X-Forwarded-For.
        self.assertEqual(client_ip_from_request(spoofed_req), "198.51.100.10")

        trusted_req = rf.get(
            "/",
            REMOTE_ADDR="10.0.0.2",
            HTTP_X_FORWARDED_FOR="192.0.2.99, 203.0.113.7, 10.0.0.2",
        )
        with override_settings(TRUSTED_PROXY_IPS=("10.0.0.0/8",)):
            self.assertEqual(client_ip_from_request(trusted_req), "203.0.113.7")

        # Pending account is rejected uniformly on privacy_settings and donor_profile_editor.
        from django.core.exceptions import PermissionDenied
        from apps.accounts.permissions import require_active_account

        pending = self.make_user("pending-gate@example.test")
        pending.account_status = AccountStatus.PENDING
        pending.save(update_fields=["account_status"])
        web_client = self.client_class()
        web_client.force_login(pending)
        self.assertEqual(web_client.get(reverse("governance:privacy_settings")).status_code, 302)
        self.assertEqual(web_client.get(reverse("donors:profile")).status_code, 302)
        with self.assertRaises(PermissionDenied):
            require_active_account(pending)
