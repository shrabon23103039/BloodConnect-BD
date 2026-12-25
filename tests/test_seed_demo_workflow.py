from collections import Counter
from io import StringIO
import os
from unittest.mock import patch

from django.contrib.auth import authenticate, get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command, CommandError
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import AccountStatus
from apps.connections.models import (
    Connection,
    ConnectionStatus,
    ContactRequest,
    ContactRequestStatus,
    Conversation,
    Message,
)
from apps.connections.services import (
    get_conversation_for_participant,
    get_disclosed_contact_channels,
    send_conversation_message,
)
from apps.donors.models import DonorProfile
from apps.donors.services import has_current_contact_consent
from apps.locations.models import Location, LocationLevel
from apps.notifications.models import (
    Notification,
    NotificationChannel,
    NotificationType,
)
from apps.requests.models import BloodRequest, BloodRequestStatus

from apps.connections.management.commands.seed_demo_workflow import (
    _is_local_server_address,
)

TEST_DEMO_PASSWORD = "Synthetic-Test-Demo-Pass!947"


User = get_user_model()


class SeedDemoWorkflowCommandTests(TestCase):
    def setUp(self):
        self.division = Location.objects.create(
            name_en="Synthetic Demo Division",
            level=LocationLevel.DIVISION,
            source_name="Synthetic test fixture",
            source_version="test-v1",
            is_active=True,
        )
        self.district = Location.objects.create(
            name_en="Synthetic Demo District",
            level=LocationLevel.DISTRICT,
            parent=self.division,
            source_name="Synthetic test fixture",
            source_version="test-v1",
            is_active=True,
        )

    def run_seed(self, *, create_demo_locations=False, demo_password=TEST_DEMO_PASSWORD):
        output = StringIO()
        args = ["--confirm-local-demo"]
        if create_demo_locations:
            args.append("--create-demo-locations")
        if demo_password:
            args.extend(["--demo-password", demo_password])
        call_command(
            "seed_demo_workflow",
            *args,
            stdout=output,
        )
        return output.getvalue()

    def test_seed_generates_random_password_when_not_supplied(self):
        self.run_seed(demo_password="")
        self.assertEqual(User.objects.count(), 8)
        self.assertTrue(all(u.has_usable_password() for u in User.objects.all()))
        # Idempotent rerun without --demo-password succeeds without overwriting.
        self.run_seed(demo_password="")
        self.assertEqual(User.objects.count(), 8)

    def test_explicit_confirmation_is_required(self):
        with self.assertRaisesMessage(CommandError, "--confirm-local-demo"):
            call_command("seed_demo_workflow")
        self.assertEqual(User.objects.count(), 0)

    def test_database_server_guard_accepts_private_cidr_and_rejects_public_ip(self):
        self.assertTrue(_is_local_server_address("172.20.0.2/32"))
        self.assertTrue(_is_local_server_address("127.0.0.1"))
        self.assertFalse(_is_local_server_address("8.8.8.8/32"))
        with self.assertRaisesMessage(CommandError, "Unable to verify"):
            _is_local_server_address("not-an-ip")

    def test_missing_active_locations_aborts_before_any_write(self):
        Location.objects.filter(pk__in=[self.division.pk, self.district.pk]).update(
            is_active=False
        )

        with self.assertRaisesMessage(CommandError, "No active division/district"):
            self.run_seed()

        self.assertEqual(User.objects.count(), 0)
        self.assertEqual(DonorProfile.objects.count(), 0)
        self.assertEqual(BloodRequest.objects.count(), 0)
        self.assertEqual(ContactRequest.objects.count(), 0)

    def test_production_settings_are_refused(self):
        with patch.dict(os.environ, {"DJANGO_SETTINGS_MODULE": "config.settings.production"}):
            with self.assertRaisesMessage(CommandError, "DEBUG local development"):
                self.run_seed(create_demo_locations=True)
        self.assertEqual(User.objects.count(), 0)

    def test_demo_locations_are_inactive_isolated_and_idempotent(self):
        Location.objects.filter(
            pk__in=[self.division.pk, self.district.pk]
        ).update(is_active=False)
        imported_division = Location.objects.create(
            name_en="Candidate Imported Division",
            level=LocationLevel.DIVISION,
            source_name="Unapproved candidate",
            source_version="2026.09",
            source_id="candidate-division",
            is_active=False,
        )
        imported_district = Location.objects.create(
            name_en="Candidate Imported District",
            level=LocationLevel.DISTRICT,
            parent=imported_division,
            source_name="Unapproved candidate",
            source_version="2026.09",
            source_id="candidate-district",
            is_active=False,
        )
        imported_before = list(
            Location.objects.filter(pk__in=[imported_division.pk, imported_district.pk])
            .order_by("level")
            .values(
                "name_en",
                "level",
                "parent_id",
                "source_name",
                "source_version",
                "source_id",
                "is_active",
            )
        )

        self.assertEqual(Location.objects.filter(is_active=True).count(), 0)
        first_output = self.run_seed(create_demo_locations=True)

        demo_locations = Location.objects.filter(
            source_name="BloodConnect local demo",
            source_version="local-demo-v1",
        )
        self.assertEqual(demo_locations.count(), 2)
        demo_division = demo_locations.get(source_id="demo-division")
        demo_district = demo_locations.get(source_id="demo-district")
        self.assertEqual(demo_division.level, LocationLevel.DIVISION)
        self.assertIsNone(demo_division.parent_id)
        self.assertEqual(demo_district.level, LocationLevel.DISTRICT)
        self.assertEqual(demo_district.parent_id, demo_division.pk)
        self.assertFalse(demo_division.is_active)
        self.assertFalse(demo_district.is_active)
        self.assertIn("DEMO ONLY", demo_division.name_en)
        self.assertIn("DEMO ONLY", demo_district.name_en)
        self.assertIn("  locations: 2", first_output)
        self.assertEqual(
            list(
                DonorProfile.objects.values_list("division_id", "district_id")
                .distinct()
            ),
            [(demo_division.pk, demo_district.pk)],
        )
        self.assertEqual(
            list(
                BloodRequest.objects.values_list("division_id", "district_id")
                .distinct()
            ),
            [(demo_division.pk, demo_district.pk)],
        )
        self.assertEqual(
            list(
                Location.objects.filter(
                    pk__in=[imported_division.pk, imported_district.pk]
                )
                .order_by("level")
                .values(
                    "name_en",
                    "level",
                    "parent_id",
                    "source_name",
                    "source_version",
                    "source_id",
                    "is_active",
                )
            ),
            imported_before,
        )

        self.run_seed(create_demo_locations=True)
        self.assertEqual(demo_locations.count(), 2)
        self.assertEqual(Location.objects.filter(source_name="Unapproved candidate").count(), 2)

    def test_seed_is_atomic_idempotent_and_builds_the_participant_workflow(self):
        first_output = self.run_seed()

        self.assertEqual(User.objects.count(), 8)
        self.assertEqual(DonorProfile.objects.count(), 5)
        self.assertEqual(BloodRequest.objects.count(), 4)
        self.assertEqual(ContactRequest.objects.count(), 9)
        self.assertEqual(Connection.objects.count(), 5)
        self.assertEqual(Conversation.objects.count(), 5)
        self.assertEqual(Message.objects.count(), 10)
        self.assertEqual(
            Notification.objects.filter(channel=NotificationChannel.IN_APP).count(),
            27,
        )
        self.assertIn("Current demo-owned record counts:", first_output)
        self.assertIn("  conversations: 5", first_output)
        self.assertNotIn(TEST_DEMO_PASSWORD, first_output)

        expected_status_counts = Counter(
            ContactRequest.objects.values_list("status", flat=True)
        )
        self.assertEqual(
            expected_status_counts,
            Counter(
                {
                    ContactRequestStatus.ACCEPTED: 5,
                    ContactRequestStatus.PENDING: 1,
                    ContactRequestStatus.DECLINED: 1,
                    ContactRequestStatus.CANCELLED: 1,
                    ContactRequestStatus.EXPIRED: 1,
                }
            ),
        )
        self.assertEqual(
            list(
                DonorProfile.objects.values_list(
                    "division_id", "district_id"
                ).distinct()
            ),
            [(self.division.pk, self.district.pk)],
        )
        self.assertTrue(
            all(
                user.account_status == AccountStatus.ACTIVE
                and user.check_password(TEST_DEMO_PASSWORD)
                for user in User.objects.all()
            )
        )

        identifiers = [
            "demo_requester_alpha@example.com",
            "demo_requester_beta@example.com",
            "demo_requester_gamma@example.com",
            "demo_donor_02@example.com",
            "demo_donor_03@example.com",
            "demo_donor_05@example.com",
            "+12025550101",
            "+12025550104",
        ]
        for identifier in identifiers:
            self.assertIsNotNone(
                authenticate(username=identifier, password=TEST_DEMO_PASSWORD),
                identifier,
            )

        alpha = User.objects.get(email="demo_requester_alpha@example.com")
        alpha_contacts = ContactRequest.objects.filter(
            recipient=alpha,
            status=ContactRequestStatus.ACCEPTED,
        )
        self.assertEqual(alpha_contacts.count(), 3)
        self.assertEqual(
            Conversation.objects.filter(
                connection__contact_request__in=alpha_contacts
            ).count(),
            3,
        )

        requester_connection = Connection.objects.get(
            contact_request__recipient=alpha,
            contact_request__donor_profile__user__phone_e164="+12025550101",
        )
        unrelated = User.objects.create_user(
            email="unrelated@example.test",
            password="Synthetic-Only-Password-984!",
            display_name="Unrelated synthetic user",
        )
        unrelated.account_status = AccountStatus.ACTIVE
        unrelated.save(update_fields=["account_status", "updated_at"])
        with self.assertRaises(PermissionDenied):
            get_conversation_for_participant(
                user=unrelated,
                connection_id=requester_connection.pk,
            )
        before_notifications = Notification.objects.count()
        with self.assertRaises(PermissionDenied):
            send_conversation_message(
                user=unrelated,
                connection_id=requester_connection.pk,
                body="This should not be sent.",
            )
        self.assertEqual(Notification.objects.count(), before_notifications)
        donor_conversation = get_conversation_for_participant(
            user=requester_connection.contact_request.donor_profile.user,
            connection_id=requester_connection.pk,
        )
        self.assertEqual(donor_conversation.connection_id, requester_connection.pk)

        self.client.force_login(alpha)
        inbox = self.client.get(reverse("connection_inbox"))
        self.assertEqual(inbox.status_code, 200)
        self.assertEqual(len(inbox.context["conversations"]), 3)
        self.assertContains(inbox, "Demo donor 01")
        self.assertNotContains(inbox, "+12025550101")
        self.assertNotContains(inbox, "Demo donor 04")
        self.client.force_login(unrelated)
        unrelated_inbox = self.client.get(reverse("connection_inbox"))
        self.assertEqual(unrelated_inbox.status_code, 200)
        self.assertEqual(len(unrelated_inbox.context["conversations"]), 0)
        self.assertNotContains(unrelated_inbox, "Demo donor 01")

        donor_one = DonorProfile.objects.get(user__phone_e164="+12025550101")
        donor_two = DonorProfile.objects.get(user__email="demo_donor_02@example.com")
        donor_three = DonorProfile.objects.get(user__email="demo_donor_03@example.com")
        donor_four = DonorProfile.objects.get(user__phone_e164="+12025550104")
        donor_five = DonorProfile.objects.get(user__email="demo_donor_05@example.com")
        self.assertTrue(has_current_contact_consent(profile=donor_one, channel="phone"))
        self.assertFalse(has_current_contact_consent(profile=donor_four, channel="phone"))
        self.assertFalse(has_current_contact_consent(profile=donor_two, channel="email"))
        self.assertTrue(has_current_contact_consent(profile=donor_three, channel="email"))
        self.assertFalse(has_current_contact_consent(profile=donor_five, channel="email"))
        self.assertIsNotNone(donor_one.user.phone_verified_at)
        self.assertIsNotNone(donor_four.user.phone_verified_at)
        self.assertEqual(
            get_disclosed_contact_channels(
                recipient=alpha,
                connection_id=requester_connection.pk,
            ),
            {"phone": "+12025550101"},
        )
        donor_two_connection = Connection.objects.get(
            contact_request__recipient=alpha,
            contact_request__donor_profile=donor_two,
        )
        self.assertEqual(
            get_disclosed_contact_channels(
                recipient=alpha,
                connection_id=donor_two_connection.pk,
            ),
            {},
        )
        donor_three_connection = Connection.objects.get(
            contact_request__recipient=alpha,
            contact_request__donor_profile=donor_three,
        )
        self.assertEqual(
            get_disclosed_contact_channels(
                recipient=alpha,
                connection_id=donor_three_connection.pk,
            ),
            {"email": "demo_donor_03@example.com"},
        )
        fulfilled_connection = Connection.objects.get(
            contact_request__donor_profile=donor_five
        )
        self.assertEqual(
            get_disclosed_contact_channels(
                recipient=fulfilled_connection.contact_request.recipient,
                connection_id=fulfilled_connection.pk,
            ),
            {},
        )
        self.assertEqual(
            Notification.objects.filter(
                notification_type=NotificationType.CONNECTION_MESSAGE,
                channel=NotificationChannel.IN_APP,
                read_at__isnull=True,
            ).count(),
            9,
        )
        self.assertEqual(
            Notification.objects.filter(
                notification_type=NotificationType.CONNECTION_MESSAGE,
                channel=NotificationChannel.IN_APP,
                read_at__isnull=False,
            ).count(),
            1,
        )
        self.assertEqual(
            Notification.objects.filter(
                channel__in=[NotificationChannel.EMAIL, NotificationChannel.SMS]
            ).count(),
            0,
        )

        closed_connection = Connection.objects.get(
            contact_request__recipient__email="demo_requester_beta@example.com"
        )
        self.assertEqual(closed_connection.status, ConnectionStatus.CLOSED)
        closed_history = get_conversation_for_participant(
            user=closed_connection.contact_request.recipient,
            connection_id=closed_connection.pk,
        )
        self.assertEqual(closed_history.messages.count(), 2)
        with self.assertRaises(ValidationError):
            send_conversation_message(
                user=closed_connection.contact_request.recipient,
                connection_id=closed_connection.pk,
                body="Closed connections cannot accept new messages.",
            )
        fulfilled_request = BloodRequest.objects.get(
            description="[BloodConnect local demo request: gamma_request_fulfilled] "
            "Synthetic coordination scenario."
        )
        self.assertEqual(fulfilled_request.status, BloodRequestStatus.FULFILLED)
        self.assertTrue(
            Conversation.objects.filter(
                connection__contact_request__blood_request=fulfilled_request
            ).exists()
        )
        fulfilled_connection = Connection.objects.get(
            contact_request__blood_request=fulfilled_request
        )
        fulfilled_history = get_conversation_for_participant(
            user=fulfilled_connection.contact_request.recipient,
            connection_id=fulfilled_connection.pk,
        )
        self.assertEqual(fulfilled_history.messages.count(), 2)
        before_notifications = Notification.objects.count()
        with self.assertRaises(ValidationError):
            send_conversation_message(
                user=fulfilled_connection.contact_request.recipient,
                connection_id=fulfilled_connection.pk,
                body="Fulfilled requests are read-only.",
            )
        self.assertEqual(Notification.objects.count(), before_notifications)

        counts_before = (
            User.objects.count(),
            DonorProfile.objects.count(),
            BloodRequest.objects.count(),
            ContactRequest.objects.count(),
            Connection.objects.count(),
            Conversation.objects.count(),
            Message.objects.count(),
            Notification.objects.count(),
        )
        second_output = self.run_seed()
        counts_after = (
            User.objects.count(),
            DonorProfile.objects.count(),
            BloodRequest.objects.count(),
            ContactRequest.objects.count(),
            Connection.objects.count(),
            Conversation.objects.count(),
            Message.objects.count(),
            Notification.objects.count(),
        )
        self.assertEqual(counts_after, counts_before)
        self.assertIn("  users: 0", second_output)
        self.assertIn("  messages: 0", second_output)


    def test_accepted_donor_synthetic_phone_avoids_existing_phone_collision(self):
        # Pre-seed an existing user with a synthetic phone in the same range
        # and verify repeated seeding never triggers a phone_e164 UNIQUE failure.
        for index in range(100, 105):
            User.objects.create_user(
                phone_e164=f"+8801700100{index}",
                display_name=f"Collision Guard {index}",
                password=TEST_DEMO_PASSWORD,
            )
        self.run_seed()
        phones = [
            p
            for p in User.objects.values_list("phone_e164", flat=True)
            if p
        ]
        self.assertEqual(len(phones), len(set(phones)))
