from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AccountStatus, User
from apps.donors.models import BloodGroup
from apps.locations.models import Location, LocationLevel
from apps.requests.models import BloodRequest, BloodRequestStatus, RequestUrgency
from apps.requests.services import create_blood_request


class LegacyBloodRequestWebRedirectTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="legacy-req@example.test",
            password="A-secure-password-123",
            display_name="Legacy Requester",
        )
        self.user.account_status = AccountStatus.ACTIVE
        self.user.save(update_fields=["account_status"])

        division = Location.objects.create(
            name_en="Test Division",
            level=LocationLevel.DIVISION,
            source_name="tests",
            source_version="1",
            is_active=True,
        )
        district = Location.objects.create(
            name_en="Test District",
            level=LocationLevel.DISTRICT,
            parent=division,
            source_name="tests",
            source_version="1",
            is_active=True,
        )
        now = timezone.now()
        self.historical_request = create_blood_request(
            user=self.user,
            values={
                "blood_group": BloodGroup.O_POSITIVE,
                "units_requested": 1,
                "required_at": now + timedelta(days=1),
                "division": division,
                "district": district,
                "urgency": RequestUrgency.NORMAL,
            },
            publish=True,
        )

    def test_legacy_blood_request_web_urls_redirect_and_block_post_bypass(self):
        self.client.force_login(self.user)

        list_resp = self.client.get(reverse("requests:list"))
        self.assertRedirects(list_resp, reverse("connections:outgoing"))

        create_get = self.client.get(reverse("requests:create"))
        self.assertRedirects(create_get, reverse("donors:search"))

        before_count = BloodRequest.objects.count()
        create_post = self.client.post(
            reverse("requests:create"),
            {
                "blood_group": BloodGroup.A_POSITIVE,
                "units_requested": "2",
                "required_at": (timezone.now() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"),
                "urgency": RequestUrgency.URGENT,
            },
        )
        self.assertRedirects(create_post, reverse("donors:search"))
        self.assertEqual(BloodRequest.objects.count(), before_count)

        detail_resp = self.client.get(
            reverse("requests:detail", args=[self.historical_request.pk])
        )
        self.assertRedirects(detail_resp, reverse("connections:outgoing"))

        edit_resp = self.client.get(
            reverse("requests:edit", args=[self.historical_request.pk])
        )
        self.assertRedirects(edit_resp, reverse("connections:outgoing"))

        transition_resp = self.client.post(
            reverse(
                "requests:transition",
                args=[self.historical_request.pk, BloodRequestStatus.CANCELLED],
            )
        )
        self.assertRedirects(transition_resp, reverse("connections:outgoing"))
        self.historical_request.refresh_from_db()
        self.assertEqual(self.historical_request.status, BloodRequestStatus.OPEN)

    def test_unauthenticated_and_pending_accounts_are_still_blocked(self):
        self.assertEqual(self.client.get(reverse("requests:list")).status_code, 302)
        pending = User.objects.create_user(
            email="pending-legacy@example.test",
            password="A-secure-password-123",
            display_name="Pending User",
        )
        self.client.force_login(pending)
        list_resp = self.client.get(reverse("requests:list"))
        create_resp = self.client.get(reverse("requests:create"))
        self.assertEqual(list_resp.status_code, 302)
        self.assertIn(reverse("accounts:login"), list_resp.url)
        self.assertEqual(create_resp.status_code, 302)
        self.assertIn(reverse("accounts:login"), create_resp.url)
