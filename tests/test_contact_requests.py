from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AccountStatus
from apps.connections.models import (
    Connection,
    ContactRequest,
    ContactRequestStatus,
    Conversation,
    Message,
)
from apps.connections.services import (
    create_contact_request,
    get_conversation_for_participant,
    get_conversations_for_participant,
    get_disclosed_contact_channels,
    send_conversation_message,
    transition_connection,
    transition_contact_request,
)
from apps.donors.models import (
    AvailabilityStatus,
    BloodGroup,
    DonorProfile,
    DonorProfileStatus,
)
from apps.governance.models import ConsentRecord, ConsentType, record_consent
from apps.locations.models import Location, LocationLevel
from apps.moderation.services import create_user_block
from apps.notifications.models import (
    Notification,
    NotificationChannel,
    NotificationType,
)
from apps.notifications.services import notify_new_connection_message
from apps.notifications.tasks import process_notification, redrive_pending_notifications
from apps.requests.models import BloodRequestStatus, RequestUrgency
from apps.requests.services import create_blood_request

User = get_user_model()


class ContactRequestServiceTests(TestCase):
    def setUp(self):
        cache.clear()
        self.recipient = self.make_user("recipient@example.test")
        self.donor_user = self.make_user("donor@example.test")
        self.donor_user.phone_e164 = "+8801700000001"
        self.donor_user.phone_verified_at = timezone.now()
        self.donor_user.save(update_fields=["phone_e164", "phone_verified_at", "updated_at"])
        self.other_user = self.make_user("other@example.test")
        division = self.location("Synthetic division", LocationLevel.DIVISION)
        district = self.location("Synthetic district", LocationLevel.DISTRICT, division)
        self.donor = DonorProfile.objects.create(
            user=self.donor_user,
            blood_group=BloodGroup.O_POSITIVE,
            division=division,
            district=district,
            availability_status=AvailabilityStatus.AVAILABLE,
            visibility_enabled=True,
            profile_status=DonorProfileStatus.ACTIVE,
        )
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.DONOR_DISCOVERY,
            policy_version="draft-1",
            granted=True,
        )
        self.blood_request = create_blood_request(
            user=self.recipient,
            values={
                "blood_group": BloodGroup.O_POSITIVE,
                "units_requested": 1,
                "required_at": timezone.now() + timedelta(days=4),
                "division": division,
                "district": district,
                "urgency": RequestUrgency.NORMAL,
            },
            publish=True,
        )

    @staticmethod
    def make_user(email):
        user = User.objects.create_user(
            email=email,
            password="Synthetic-Unique-Password!947",
            display_name="Synthetic user",
        )
        user.account_status = AccountStatus.ACTIVE
        user.save(update_fields=["account_status", "updated_at"])
        return user

    @staticmethod
    def location(name, level, parent=None):
        return Location.objects.create(
            name_en=name,
            level=level,
            parent=parent,
            source_name="Synthetic test fixture",
            source_version="synthetic-v1",
        )

    def create(self, **overrides):
        values = {
            "recipient": self.recipient,
            "donor_profile_id": self.donor.pk,
            "blood_request_id": self.blood_request.pk,
            "message": "Synthetic request message",
        }
        values.update(overrides)
        return create_contact_request(**values)

    def accept(self, contact_request):
        transition_contact_request(
            user=self.donor_user,
            contact_request_id=contact_request.pk,
            target_status=ContactRequestStatus.ACCEPTED,
        )
        return Connection.objects.get(contact_request=contact_request)

    def test_create_requires_discoverable_donor_and_owned_open_request(self):
        contact_request = self.create()
        self.assertEqual(contact_request.status, ContactRequestStatus.PENDING)
        self.assertEqual(contact_request.recipient, self.recipient)
        self.assertEqual(contact_request.message, "Synthetic request message")
        self.assertLessEqual(
            contact_request.expires_at,
            timezone.now() + timedelta(hours=48, seconds=2),
        )

        with self.assertRaises(ValidationError):
            self.create(recipient=self.other_user)
        with self.assertRaises(ValidationError):
            self.create(donor_profile_id="00000000-0000-0000-0000-000000000000")

    def test_duplicate_pending_request_is_rejected(self):
        first = self.create()
        with self.assertRaisesMessage(ValidationError, "already pending"):
            self.create()
        self.assertEqual(ContactRequest.objects.count(), 1)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ContactRequest.objects.bulk_create(
                    [
                        ContactRequest(
                            recipient=first.recipient,
                            donor_profile=first.donor_profile,
                            blood_request=first.blood_request,
                            status=ContactRequestStatus.PENDING,
                            expires_at=first.expires_at,
                        )
                    ]
                )

    def test_recipient_cannot_contact_own_donor_profile(self):
        own_profile = DonorProfile.objects.create(
            user=self.recipient,
            blood_group=BloodGroup.O_POSITIVE,
            division=self.donor.division,
            district=self.donor.district,
            availability_status=AvailabilityStatus.AVAILABLE,
            visibility_enabled=True,
            profile_status=DonorProfileStatus.ACTIVE,
        )
        record_consent(
            user=self.recipient,
            consent_type=ConsentType.DONOR_DISCOVERY,
            policy_version="draft-1",
            granted=True,
        )
        with self.assertRaisesMessage(ValidationError, "own donor profile"):
            self.create(donor_profile_id=own_profile.pk)

    def test_only_addressed_donor_accepts_or_declines(self):
        contact_request = self.create()
        with self.assertRaises(PermissionDenied):
            transition_contact_request(
                user=self.other_user,
                contact_request_id=contact_request.pk,
                target_status=ContactRequestStatus.ACCEPTED,
            )
        contact_request.refresh_from_db()
        self.assertEqual(contact_request.status, ContactRequestStatus.PENDING)

        accepted = transition_contact_request(
            user=self.donor_user,
            contact_request_id=contact_request.pk,
            target_status=ContactRequestStatus.ACCEPTED,
        )
        repeated = transition_contact_request(
            user=self.donor_user,
            contact_request_id=contact_request.pk,
            target_status=ContactRequestStatus.ACCEPTED,
        )
        self.assertEqual(accepted.status, ContactRequestStatus.ACCEPTED)
        self.assertEqual(repeated.pk, contact_request.pk)
        self.assertIsNotNone(repeated.decided_at)
        with self.assertRaises(PermissionDenied):
            transition_contact_request(
                user=self.other_user,
                contact_request_id=contact_request.pk,
                target_status=ContactRequestStatus.ACCEPTED,
            )
        with self.assertRaises(ValidationError):
            transition_contact_request(
                user=self.donor_user,
                contact_request_id=contact_request.pk,
                target_status=ContactRequestStatus.DECLINED,
            )

    def test_only_recipient_cancels_and_expired_decision_is_terminal(self):
        contact_request = self.create()
        with self.assertRaises(PermissionDenied):
            transition_contact_request(
                user=self.other_user,
                contact_request_id=contact_request.pk,
                target_status=ContactRequestStatus.CANCELLED,
            )
        cancelled = transition_contact_request(
            user=self.recipient,
            contact_request_id=contact_request.pk,
            target_status=ContactRequestStatus.CANCELLED,
        )
        self.assertEqual(cancelled.status, ContactRequestStatus.CANCELLED)

        expired_request = self.create()
        now = expired_request.expires_at + timedelta(seconds=1)
        expired = transition_contact_request(
            user=self.donor_user,
            contact_request_id=expired_request.pk,
            target_status=ContactRequestStatus.ACCEPTED,
            now=now,
        )
        self.assertEqual(expired.status, ContactRequestStatus.EXPIRED)
        with self.assertRaises(ValidationError):
            transition_contact_request(
                user=self.recipient,
                contact_request_id=expired_request.pk,
                target_status=ContactRequestStatus.CANCELLED,
                now=now,
            )

    def test_requester_must_own_an_open_unexpired_blood_request(self):
        self.blood_request.status = BloodRequestStatus.CANCELLED
        self.blood_request.save(update_fields=["status", "updated_at"])
        with self.assertRaisesMessage(ValidationError, "open, current"):
            self.create()

    def test_blocks_in_either_direction_prevent_new_contact_requests(self):
        create_user_block(blocker=self.recipient, blocked_user_id=self.donor_user.pk)
        with self.assertRaisesMessage(ValidationError, "not available for contact"):
            self.create()

        from apps.moderation.models import UserBlock

        UserBlock.objects.all().delete()
        create_user_block(blocker=self.donor_user, blocked_user_id=self.recipient.pk)
        with self.assertRaisesMessage(ValidationError, "not available for contact"):
            self.create()

    def test_composer_and_detail_pages_keep_private_contact_fields_hidden(self):
        self.client.force_login(self.recipient)
        response = self.client.get(
            reverse("connections:create"), {"donor": str(self.donor.pk)}
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Blood donor — Synthetic district")
        self.assertNotContains(response, self.donor_user.email)
        self.assertNotContains(response, "phone_e164")

        response = self.client.post(
            reverse("connections:create"),
            {
                "donor_profile": str(self.donor.pk),
                "blood_request": str(self.blood_request.pk),
                "message": "Synthetic request message",
            },
        )
        contact_request = ContactRequest.objects.get()
        self.assertRedirects(
            response,
            reverse(
                "connections:outgoing_detail",
                kwargs={"contact_request_id": contact_request.pk},
            ),
        )
        self.assertNotContains(
            self.client.get(response.url), self.donor_user.email
        )

    def test_request_workspace_tabs_render_real_incoming_and_outgoing_data(self):
        contact_request = self.create()

        self.client.force_login(self.donor_user)
        incoming = self.client.get(reverse("connections:incoming"))
        self.assertEqual(incoming.status_code, 200)
        self.assertContains(incoming, "Incoming requests")
        self.assertContains(incoming, 'class="app-shell app-shell--redesigned-workspace"')
        self.assertContains(incoming, 'href="/app/contact-requests/outgoing/" aria-current="page"')
        self.assertContains(incoming, 'class="request-tab-count">1</span>')
        self.assertContains(
            incoming,
            reverse(
                "connections:incoming_detail",
                kwargs={"contact_request_id": contact_request.pk},
            ),
        )
        self.assertContains(incoming, "Synthetic district")
        self.assertNotContains(incoming, self.recipient.email)
        self.assertNotContains(incoming, "phone_e164")

        self.client.force_login(self.recipient)
        outgoing = self.client.get(reverse("connections:outgoing"))
        self.assertEqual(outgoing.status_code, 200)
        self.assertContains(outgoing, "Outgoing requests")
        self.assertContains(outgoing, 'class="app-shell app-shell--redesigned-workspace"')
        self.assertContains(outgoing, 'href="/app/contact-requests/outgoing/" aria-current="page"')
        self.assertContains(outgoing, 'class="request-tab-count">1</span>')
        self.assertContains(
            outgoing,
            reverse(
                "connections:outgoing_detail",
                kwargs={"contact_request_id": contact_request.pk},
            ),
        )
        self.assertContains(outgoing, "Blood donor")
        self.assertNotContains(outgoing, self.donor_user.email)
        self.assertNotContains(outgoing, "phone_e164")

    def test_incoming_decision_actions_are_owner_scoped_and_post_only(self):
        contact_request = self.create()
        detail_url = reverse(
            "connections:incoming_detail",
            kwargs={"contact_request_id": contact_request.pk},
        )
        self.client.force_login(self.other_user)
        self.assertEqual(self.client.get(detail_url).status_code, 404)
        self.assertEqual(
            self.client.get(
                reverse(
                    "connections:action",
                    kwargs={"contact_request_id": contact_request.pk, "action": "accept"},
                )
            ).status_code,
            405,
        )

        self.client.force_login(self.donor_user)
        response = self.client.post(
            reverse(
                "connections:action",
                kwargs={"contact_request_id": contact_request.pk, "action": "accept"},
            )
        )
        self.assertEqual(response.status_code, 302)
        contact_request.refresh_from_db()
        self.assertEqual(contact_request.status, ContactRequestStatus.ACCEPTED)

    def test_expiry_service_expires_only_due_pending_requests_idempotently(self):
        from apps.connections.services import expire_due_contact_requests

        contact_request = self.create()
        now = contact_request.created_at + timedelta(seconds=2)
        ContactRequest.objects.filter(pk=contact_request.pk).update(
            expires_at=contact_request.created_at + timedelta(seconds=1)
        )
        self.assertEqual(expire_due_contact_requests(now=now), 1)
        self.assertEqual(expire_due_contact_requests(now=now), 0)
        contact_request.refresh_from_db()
        self.assertEqual(contact_request.status, ContactRequestStatus.EXPIRED)

    def test_connection_discloses_only_currently_consented_verified_channels(self):
        contact_request = self.create()
        with self.assertRaises(PermissionDenied):
            get_disclosed_contact_channels(
                recipient=self.recipient,
                connection_id=contact_request.pk,
            )

        transition_contact_request(
            user=self.donor_user,
            contact_request_id=contact_request.pk,
            target_status=ContactRequestStatus.ACCEPTED,
        )
        connection = Connection.objects.get(contact_request=contact_request)
        self.assertEqual(
            get_disclosed_contact_channels(
                recipient=self.recipient,
                connection_id=connection.pk,
            ),
            {},
        )
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.PHONE_SHARE_AFTER_ACCEPT,
            policy_version="draft-1",
            granted=True,
        )
        self.assertEqual(
            get_disclosed_contact_channels(
                recipient=self.recipient,
                connection_id=connection.pk,
            ),
            {"phone": "+8801700000001"},
        )

        self.donor_user.email_verified_at = timezone.now()
        self.donor_user.save(update_fields=["email_verified_at", "updated_at"])
        self.donor.refresh_from_db()
        self.donor.share_email_after_accept = True
        self.donor.save(update_fields=["share_email_after_accept", "updated_at"])
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.EMAIL_SHARE_AFTER_ACCEPT,
            policy_version="draft-1",
            granted=True,
        )
        channels = get_disclosed_contact_channels(
            recipient=self.recipient,
            connection_id=connection.pk,
        )
        self.assertEqual(
            channels,
            {"phone": "+8801700000001", "email": self.donor_user.email},
        )
        with self.assertRaises(PermissionDenied):
            get_disclosed_contact_channels(
                recipient=self.other_user,
                connection_id=connection.pk,
            )

        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.EMAIL_SHARE_AFTER_ACCEPT,
            policy_version="draft-1",
            granted=False,
        )
        self.assertEqual(
            get_disclosed_contact_channels(
                recipient=self.recipient,
                connection_id=connection.pk,
            ),
            {"phone": "+8801700000001"},
        )

    def test_phone_disclosure_requires_current_consent_and_verified_phone(self):
        self.donor_user.email = None
        self.donor_user.email_verified_at = None
        self.donor_user.phone_e164 = "+8801700000000"
        self.donor_user.phone_verified_at = timezone.now()
        self.donor_user.save(
            update_fields=[
                "email",
                "email_verified_at",
                "phone_e164",
                "phone_verified_at",
                "updated_at",
            ]
        )
        contact_request = self.create()
        # Pending request never discloses phone.
        self.client.force_login(self.recipient)
        pending_resp = self.client.get(
            reverse("connections:outgoing_detail", args=[contact_request.pk])
        )
        self.assertNotContains(pending_resp, "+8801700000000")

        # Acceptance opens chat but does not itself grant phone disclosure.
        self.client.force_login(self.donor_user)
        incoming_resp = self.client.get(
            reverse("connections:incoming_detail", args=[contact_request.pk])
        )
        self.assertContains(incoming_resp, "Phone sharing is optional")

        connection = self.accept(contact_request)
        self.assertEqual(
            get_disclosed_contact_channels(
                recipient=self.recipient,
                connection_id=connection.pk,
            ),
            {},
        )
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.PHONE_SHARE_AFTER_ACCEPT,
            policy_version="draft-1",
            granted=True,
        )
        self.assertEqual(
            get_disclosed_contact_channels(
                recipient=self.recipient,
                connection_id=connection.pk,
            ),
            {"phone": "+8801700000000"},
        )
        self.client.force_login(self.recipient)
        detail_resp = self.client.get(
            reverse("connection_detail", args=[connection.pk])
        )
        self.assertContains(detail_resp, 'href="tel:+8801700000000"')
        self.assertContains(detail_resp, "Open chat")

        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.PHONE_SHARE_AFTER_ACCEPT,
            policy_version="draft-1",
            granted=False,
        )
        ConsentRecord.objects.create(
            user=self.donor_user,
            consent_type=ConsentType.PHONE_SHARE_AFTER_ACCEPT,
            policy_version="draft-1",
            granted=True,
            captured_at=timezone.now() - timedelta(days=1),
            source="WEB",
        )
        self.assertEqual(
            get_disclosed_contact_channels(
                recipient=self.recipient,
                connection_id=connection.pk,
            ),
            {},
        )
        self.assertNotContains(
            self.client.get(reverse("connection_detail", args=[connection.pk])),
            "+8801700000000",
        )

        # Unrelated user cannot access disclosed phone.
        self.client.force_login(self.other_user)
        self.assertEqual(
            self.client.get(reverse("connection_detail", args=[connection.pk])).status_code,
            404,
        )

        # Unverified phone is never disclosed.
        self.donor_user.phone_verified_at = None
        self.donor_user.save(update_fields=["phone_verified_at", "updated_at"])
        self.assertEqual(
            get_disclosed_contact_channels(
                recipient=self.recipient,
                connection_id=connection.pk,
            ),
            {},
        )
        # An unverified donor may accept and use chat, but cannot disclose a phone.
        cr2 = self.create()
        connection2 = self.accept(cr2)
        self.assertEqual(
            get_disclosed_contact_channels(
                recipient=self.recipient,
                connection_id=connection2.pk,
            ),
            {},
        )

    def test_declined_connection_never_discloses_phone(self):
        cr = self.create()
        transition_contact_request(
            user=self.donor_user,
            contact_request_id=cr.pk,
            target_status=ContactRequestStatus.DECLINED,
        )
        self.client.force_login(self.recipient)
        resp = self.client.get(reverse("connections:outgoing_detail", args=[cr.pk]))
        self.assertNotContains(resp, "+8801700000001")

    def test_acceptance_creates_unique_conversation_for_both_participants(self):
        contact_request = self.create()
        connection = self.accept(contact_request)
        conversation = Conversation.objects.get(connection=connection)

        transition_contact_request(
            user=self.donor_user,
            contact_request_id=contact_request.pk,
            target_status=ContactRequestStatus.ACCEPTED,
        )
        self.assertEqual(Conversation.objects.filter(connection=connection).count(), 1)
        self.assertEqual(
            get_conversation_for_participant(
                user=self.recipient,
                connection_id=connection.pk,
            ),
            conversation,
        )
        self.assertEqual(
            get_conversation_for_participant(
                user=self.donor_user,
                connection_id=connection.pk,
            ),
            conversation,
        )
        with self.assertRaises(PermissionDenied):
            get_conversation_for_participant(
                user=self.other_user,
                connection_id=connection.pk,
            )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Conversation.objects.create(connection=connection)

    def test_pending_contact_request_does_not_authorize_conversation_access(self):
        contact_request = self.create()
        connection = Connection.objects.create(contact_request=contact_request)
        Conversation.objects.create(connection=connection)

        with self.assertRaises(PermissionDenied):
            get_conversation_for_participant(
                user=self.recipient,
                connection_id=connection.pk,
            )

    def test_message_send_requires_participant_and_open_lifecycle(self):
        connection = self.accept(self.create())
        self.donor_user.phone_e164 = "+8801700000017"
        self.donor_user.phone_verified_at = timezone.now()
        self.donor_user.save(
            update_fields=["phone_e164", "phone_verified_at", "updated_at"]
        )
        self.assertEqual(
            get_disclosed_contact_channels(
                recipient=self.recipient,
                connection_id=connection.pk,
            ),
            {},
        )
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.PHONE_SHARE_AFTER_ACCEPT,
            policy_version="draft-1",
            granted=True,
        )
        self.assertEqual(
            get_disclosed_contact_channels(
                recipient=self.recipient,
                connection_id=connection.pk,
            ),
            {"phone": "+8801700000017"},
        )
        message = send_conversation_message(
            user=self.recipient,
            connection_id=connection.pk,
            body="  Synthetic message  ",
        )
        self.assertIsInstance(message, Message)
        self.assertEqual(message.author, self.recipient)
        self.assertEqual(message.body, "Synthetic message")

        with self.assertRaises(PermissionDenied):
            send_conversation_message(
                user=self.other_user,
                connection_id=connection.pk,
                body="Unauthorized",
            )
        with self.assertRaises(ValidationError):
            send_conversation_message(
                user=self.donor_user,
                connection_id=connection.pk,
                body="  ",
            )
        with self.assertRaises(ValidationError):
            send_conversation_message(
                user=self.donor_user,
                connection_id=connection.pk,
                body="x" * 2001,
            )

        self.blood_request.status = BloodRequestStatus.FULFILLED
        self.blood_request.save(update_fields=["status", "updated_at"])
        self.assertEqual(
            get_conversation_for_participant(
                user=self.recipient,
                connection_id=connection.pk,
            ),
            message.conversation,
        )
        with self.assertRaises(ValidationError):
            send_conversation_message(
                user=self.donor_user,
                connection_id=connection.pk,
                body="Closed request",
            )

    def test_conversation_service_rejects_mismatched_request_ownership(self):
        contact_request = self.create()
        connection = self.accept(contact_request)
        ContactRequest.objects.filter(pk=contact_request.pk).update(
            recipient=self.other_user,
        )

        with self.assertRaises(PermissionDenied):
            get_conversation_for_participant(
                user=self.donor_user,
                connection_id=connection.pk,
            )

    def test_closed_connection_keeps_readable_history_but_rejects_sending(self):
        connection = self.accept(self.create())
        transition_connection(
            user=self.donor_user,
            connection_id=connection.pk,
        )

        self.assertEqual(
            get_conversation_for_participant(
                user=self.recipient,
                connection_id=connection.pk,
            ).pk,
            Conversation.objects.get(connection=connection).pk,
        )
        with self.assertRaises(ValidationError):
            send_conversation_message(
                user=self.recipient,
                connection_id=connection.pk,
                body="After close",
            )

    def test_connection_page_renders_only_after_acceptance_and_recipient_scope(self):
        contact_request = self.create()
        transition_contact_request(
            user=self.donor_user,
            contact_request_id=contact_request.pk,
            target_status=ContactRequestStatus.ACCEPTED,
        )
        connection = Connection.objects.get(contact_request=contact_request)
        self.donor_user.email_verified_at = timezone.now()
        self.donor_user.save(update_fields=["email_verified_at", "updated_at"])
        self.donor.refresh_from_db()
        self.donor.share_email_after_accept = True
        self.donor.save(update_fields=["share_email_after_accept", "updated_at"])
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.EMAIL_SHARE_AFTER_ACCEPT,
            policy_version="draft-1",
            granted=True,
        )

        url = reverse("connection_detail", kwargs={"connection_id": connection.pk})
        self.client.force_login(self.recipient)
        response = self.client.get(url)
        self.assertContains(response, self.donor_user.email)
        self.client.force_login(self.other_user)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_chat_page_is_shared_by_participants_and_hides_other_connection_ids(self):
        connection = self.accept(self.create())
        url = reverse("connection_conversation", kwargs={"connection_id": connection.pk})

        for participant in (self.recipient, self.donor_user):
            self.client.force_login(participant)
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "Private text chat for coordinating this request.")
            self.assertContains(response, 'data-api-url', html=False)
            self.assertContains(response, 'data-chat-form', html=False)
            self.assertNotContains(response, self.donor_user.email)
            self.assertNotContains(response, self.recipient.email)

        self.client.force_login(self.other_user)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(
            self.client.get(
                reverse(
                    "connection_conversation",
                    kwargs={"connection_id": "00000000-0000-0000-0000-000000000000"},
                )
            ).status_code,
            404,
        )

    def test_chat_inbox_is_shared_and_renders_only_safe_participant_data(self):
        connection = self.accept(self.create())
        self.recipient.display_name = "Synthetic requester"
        self.recipient.save(update_fields=["display_name", "updated_at"])
        private_donor_email = self.donor_user.email
        self.donor_user.display_name = "Synthetic donor"
        self.donor_user.email = None
        self.donor_user.phone_e164 = "+8801700000000"
        self.donor_user.save(
            update_fields=["display_name", "email", "phone_e164", "updated_at"]
        )
        send_conversation_message(
            user=self.recipient,
            connection_id=connection.pk,
            body="<script>synthetic marker</script>",
        )
        inbox_url = reverse("connection_inbox")

        for participant, other_name, expected_unread in (
            (self.recipient, "Synthetic donor", 0),
            (self.donor_user, "Synthetic requester", 1),
        ):
            self.client.force_login(participant)
            response = self.client.get(inbox_url)

            self.assertEqual(response.status_code, 200)
            self.assertTemplateUsed(response, "connections/inbox.html")
            self.assertEqual(len(response.context["conversations"]), 1)
            conversation = response.context["conversations"][0]
            self.assertEqual(conversation.connection_id, connection.pk)
            self.assertEqual(conversation.unread_notification_count, expected_unread)
            self.assertContains(response, other_name)
            self.assertContains(response, "Blood group: O+")
            self.assertContains(response, "&lt;script&gt;synthetic marker&lt;/script&gt;", html=False)
            self.assertNotContains(response, "<script>synthetic marker</script>", html=False)
            self.assertContains(
                response,
                reverse("connection_conversation", args=[connection.pk]),
                html=False,
            )
            self.assertNotContains(response, "+8801700000000")
            self.assertNotContains(response, self.recipient.email)
            self.assertNotContains(response, private_donor_email)

    def test_chat_inbox_sorts_by_latest_message_and_counts_unread_notifications_per_connection(self):
        older_connection = self.accept(self.create())
        newer_connection = self.accept(self.create())
        base_time = timezone.now()
        older_message = send_conversation_message(
            user=self.recipient,
            connection_id=older_connection.pk,
            body="Synthetic older conversation",
        )
        newer_message = send_conversation_message(
            user=self.recipient,
            connection_id=newer_connection.pk,
            body="Synthetic newer conversation",
        )
        Message.objects.filter(pk=older_message.pk).update(created_at=base_time)
        Message.objects.filter(pk=newer_message.pk).update(
            created_at=base_time + timedelta(seconds=1)
        )
        Notification.objects.filter(idempotency_key=older_message.pk).update(
            read_at=base_time
        )
        self.client.force_login(self.donor_user)

        response = self.client.get(reverse("connection_inbox"))

        self.assertEqual(response.status_code, 200)
        conversations = response.context["conversations"]
        self.assertEqual(
            [conversation.connection_id for conversation in conversations],
            [newer_connection.pk, older_connection.pk],
        )
        self.assertEqual(
            [conversation.unread_notification_count for conversation in conversations],
            [1, 0],
        )
        self.assertContains(response, "Synthetic newer conversation")

    def test_chat_inbox_empty_and_unrelated_views_do_not_disclose_conversations(self):
        pending = self.create()
        pending_connection = Connection.objects.create(contact_request=pending)
        Conversation.objects.create(connection=pending_connection)
        self.client.force_login(self.recipient)

        empty_response = self.client.get(reverse("connection_inbox"))

        self.assertEqual(empty_response.status_code, 200)
        self.assertContains(empty_response, "No conversations yet")
        self.assertContains(
            empty_response,
            "Chats appear here after a donor accepts your contact request.",
        )
        self.assertEqual(empty_response.context["conversations"], [])
        self.assertEqual(get_conversations_for_participant(user=self.recipient).count(), 0)

        ContactRequest.objects.filter(pk=pending.pk).update(
            status=ContactRequestStatus.DECLINED
        )
        cancelled = self.create()
        ContactRequest.objects.filter(pk=cancelled.pk).update(
            status=ContactRequestStatus.CANCELLED
        )
        cancelled_connection = Connection.objects.create(contact_request=cancelled)
        Conversation.objects.create(connection=cancelled_connection)
        excluded_response = self.client.get(reverse("connection_inbox"))
        self.assertEqual(excluded_response.context["conversations"], [])

        accepted = self.accept(self.create())
        send_conversation_message(
            user=self.recipient,
            connection_id=accepted.pk,
            body="Synthetic private inbox message",
        )
        self.client.force_login(self.other_user)
        unrelated_response = self.client.get(reverse("connection_inbox"))

        self.assertEqual(unrelated_response.status_code, 200)
        self.assertContains(unrelated_response, "No conversations yet")
        self.assertNotContains(unrelated_response, "Synthetic private inbox message")
        self.assertNotContains(unrelated_response, str(accepted.pk))
        self.assertEqual(unrelated_response.context["conversations"], [])

    def test_chat_inbox_requires_authentication_and_keeps_closed_history(self):
        connection = self.accept(self.create())
        send_conversation_message(
            user=self.recipient,
            connection_id=connection.pk,
            body="Synthetic retained history",
        )
        transition_connection(user=self.donor_user, connection_id=connection.pk)

        self.client.logout()
        self.assertRedirects(
            self.client.get(reverse("connection_inbox")),
            f"{reverse('accounts:login')}?next={reverse('connection_inbox')}",
            fetch_redirect_response=False,
        )
        self.client.force_login(self.recipient)
        response = self.client.get(reverse("connection_inbox"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Synthetic retained history")

    def test_chat_entry_points_are_only_rendered_for_accepted_requests(self):
        contact_request = self.create()
        self.client.force_login(self.recipient)
        pending_outgoing_url = reverse(
            "connections:outgoing_detail",
            kwargs={"contact_request_id": contact_request.pk},
        )
        self.assertNotContains(self.client.get(pending_outgoing_url), "Open chat")
        self.client.force_login(self.donor_user)
        pending_incoming_url = reverse(
            "connections:incoming_detail",
            kwargs={"contact_request_id": contact_request.pk},
        )
        self.assertNotContains(self.client.get(pending_incoming_url), "Open chat")

        connection = self.accept(contact_request)
        declined_request = self.create()
        transition_contact_request(
            user=self.donor_user,
            contact_request_id=declined_request.pk,
            target_status=ContactRequestStatus.DECLINED,
        )
        cancelled_request = self.create()
        transition_contact_request(
            user=self.recipient,
            contact_request_id=cancelled_request.pk,
            target_status=ContactRequestStatus.CANCELLED,
        )
        expired_request = self.create()
        expired_at = timezone.now() - timedelta(days=1)
        ContactRequest.objects.filter(pk=expired_request.pk).update(
            created_at=expired_at - timedelta(days=1),
            expires_at=expired_at,
        )
        transition_contact_request(
            user=self.donor_user,
            contact_request_id=expired_request.pk,
            target_status=ContactRequestStatus.ACCEPTED,
        )

        for unavailable_request in (
            declined_request,
            cancelled_request,
            expired_request,
        ):
            outgoing_url = reverse(
                "connections:outgoing_detail",
                kwargs={"contact_request_id": unavailable_request.pk},
            )
            incoming_url = reverse(
                "connections:incoming_detail",
                kwargs={"contact_request_id": unavailable_request.pk},
            )
            self.client.force_login(self.recipient)
            self.assertNotContains(self.client.get(outgoing_url), "Open chat")
            self.client.force_login(self.donor_user)
            self.assertNotContains(self.client.get(incoming_url), "Open chat")

        self.client.force_login(self.recipient)
        self.assertContains(self.client.get(pending_outgoing_url), "Open chat")
        accepted_url = reverse("connection_detail", kwargs={"connection_id": connection.pk})
        self.assertContains(self.client.get(accepted_url), "Open chat")
        self.client.force_login(self.donor_user)
        self.assertContains(self.client.get(pending_incoming_url), "Open chat")

    def test_closed_connection_chat_keeps_history_and_disables_sending(self):
        connection = self.accept(self.create())
        transition_connection(user=self.donor_user, connection_id=connection.pk)
        url = reverse("connection_conversation", kwargs={"connection_id": connection.pk})

        self.client.force_login(self.recipient)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This conversation is read-only.")
        self.assertNotContains(response, "data-chat-form")
        self.assertContains(response, 'data-chat-messages', html=False)

    def test_closed_or_expired_blood_request_chat_is_read_only(self):
        connection = self.accept(self.create())
        url = reverse("connection_conversation", kwargs={"connection_id": connection.pk})
        self.client.force_login(self.recipient)

        self.blood_request.status = BloodRequestStatus.CANCELLED
        self.blood_request.save(update_fields=["status", "updated_at"])
        closed_response = self.client.get(url)
        self.assertEqual(closed_response.status_code, 200)
        self.assertContains(closed_response, "This conversation is read-only.")
        self.assertNotContains(closed_response, "data-chat-form")

        self.blood_request.status = BloodRequestStatus.OPEN
        self.blood_request.save(update_fields=["status", "updated_at"])
        now = timezone.now()
        self.blood_request.__class__.objects.filter(pk=self.blood_request.pk).update(
            created_at=now - timedelta(days=2),
            expires_at=now - timedelta(days=1),
        )
        self.blood_request.refresh_from_db()
        expired_response = self.client.get(url)
        self.assertEqual(expired_response.status_code, 200)
        self.assertContains(expired_response, "This conversation is read-only.")
        self.assertNotContains(expired_response, "data-chat-form")

    def test_contact_event_notifications_are_durable_minimized_and_idempotent(self):
        contact_request = self.create(message="Private synthetic message")
        received = Notification.objects.get(
            recipient=self.donor_user,
            notification_type=NotificationType.CONTACT_REQUEST_RECEIVED,
        )
        self.assertEqual(received.delivery_status, "PENDING")
        self.assertEqual(received.channel, "IN_APP")
        self.assertEqual(received.resource_id, contact_request.pk)
        self.assertNotIn("Private synthetic message", received.body)
        self.assertNotIn(self.recipient.email, received.body)
        self.assertEqual(process_notification.run(str(received.pk)), "sent")
        self.assertEqual(process_notification.run(str(received.pk)), "sent")
        received.refresh_from_db()
        self.assertEqual(received.delivery_status, "SENT")

        transition_contact_request(
            user=self.donor_user,
            contact_request_id=contact_request.pk,
            target_status=ContactRequestStatus.ACCEPTED,
        )
        transition_contact_request(
            user=self.donor_user,
            contact_request_id=contact_request.pk,
            target_status=ContactRequestStatus.ACCEPTED,
        )
        accepted = Notification.objects.get(
            recipient=self.recipient,
            notification_type=NotificationType.CONTACT_REQUEST_ACCEPTED,
        )
        self.assertNotIn(self.donor_user.email, accepted.body)
        self.assertEqual(Notification.objects.count(), 2)

    def test_connection_message_notifies_only_the_other_participant_once(self):
        connection = self.accept(self.create())
        private_body = "Synthetic message marker recipient@example.test donor@example.test"
        requester_message = send_conversation_message(
            user=self.recipient,
            connection_id=connection.pk,
            body=private_body,
        )
        donor_message = send_conversation_message(
            user=self.donor_user,
            connection_id=connection.pk,
            body="Synthetic donor reply",
        )

        message_notifications = Notification.objects.filter(
            notification_type=NotificationType.CONNECTION_MESSAGE
        )
        self.assertEqual(message_notifications.count(), 2)
        self.assertCountEqual(
            message_notifications.values_list("recipient_id", flat=True),
            [self.donor_user.pk, self.recipient.pk],
        )
        self.assertFalse(
            message_notifications.filter(recipient=self.other_user).exists()
        )

        for message, recipient in (
            (requester_message, self.donor_user),
            (donor_message, self.recipient),
        ):
            notification = message_notifications.get(idempotency_key=message.pk)
            self.assertEqual(notification.recipient_id, recipient.pk)
            self.assertEqual(notification.channel, NotificationChannel.IN_APP)
            self.assertEqual(notification.resource_type, "connection")
            self.assertEqual(notification.resource_id, connection.pk)
            self.assertEqual(notification.title, "New message")
            self.assertEqual(notification.body, "New message in your blood connection.")
            self.assertNotIn(private_body, notification.body)
            self.assertNotIn(self.recipient.email, notification.body)
            self.assertNotIn(self.donor_user.email, notification.body)

        duplicate = notify_new_connection_message(message=requester_message)
        self.assertEqual(
            duplicate.pk,
            message_notifications.get(idempotency_key=requester_message.pk).pk,
        )
        self.assertEqual(message_notifications.count(), 2)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Notification.objects.create(
                    recipient=self.donor_user,
                    notification_type=NotificationType.CONNECTION_MESSAGE,
                    title="Duplicate",
                    body="Duplicate",
                    resource_type="connection",
                    resource_id=connection.pk,
                    channel=NotificationChannel.IN_APP,
                    idempotency_key=requester_message.pk,
                )

    def test_invalid_or_unrelated_messages_do_not_create_notifications(self):
        connection = self.accept(self.create())
        with self.assertRaises(ValidationError):
            send_conversation_message(
                user=self.recipient,
                connection_id=connection.pk,
                body=" \t ",
            )
        transition_connection(user=self.recipient, connection_id=connection.pk)
        with self.assertRaises(ValidationError):
            send_conversation_message(
                user=self.recipient,
                connection_id=connection.pk,
                body="Synthetic message after close",
            )
        self.assertFalse(
            Notification.objects.filter(
                notification_type=NotificationType.CONNECTION_MESSAGE
            ).exists()
        )

        conversation = Conversation.objects.get(connection=connection)
        unrelated_message = Message.objects.create(
            conversation=conversation,
            author=self.other_user,
            body="Synthetic unauthorized fixture",
        )
        with self.assertRaises(ValueError):
            notify_new_connection_message(message=unrelated_message)
        self.assertFalse(
            Notification.objects.filter(
                notification_type=NotificationType.CONNECTION_MESSAGE
            ).exists()
        )

    def test_message_notification_and_message_share_transaction(self):
        connection = self.accept(self.create())
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                send_conversation_message(
                    user=self.recipient,
                    connection_id=connection.pk,
                    body="Synthetic rolled-back message",
                )
                raise RuntimeError("Rollback the surrounding transaction.")

        self.assertFalse(
            Message.objects.filter(conversation__connection=connection).exists()
        )
        self.assertFalse(
            Notification.objects.filter(
                notification_type=NotificationType.CONNECTION_MESSAGE
            ).exists()
        )

    def test_message_notification_is_enqueued_after_commit_with_stable_task_id(self):
        from unittest.mock import patch

        connection = self.accept(self.create())
        with patch("apps.notifications.tasks.process_notification.apply_async") as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                message = send_conversation_message(
                    user=self.recipient,
                    connection_id=connection.pk,
                    body="Synthetic queued message",
                )

        notification = Notification.objects.get(
            recipient=self.donor_user,
            notification_type=NotificationType.CONNECTION_MESSAGE,
            idempotency_key=message.pk,
        )
        enqueue.assert_called_once_with(
            args=[str(notification.pk)],
            task_id=str(notification.pk),
        )

    def test_message_notification_links_to_chat_and_uses_existing_unread_read_flow(self):
        connection = self.accept(self.create())
        baseline_unread = Notification.objects.filter(
            recipient=self.donor_user,
            channel=NotificationChannel.IN_APP,
            read_at__isnull=True,
        ).count()
        send_conversation_message(
            user=self.recipient,
            connection_id=connection.pk,
            body="Synthetic notification link test",
        )
        notification = Notification.objects.get(
            recipient=self.donor_user,
            notification_type=NotificationType.CONNECTION_MESSAGE,
        )
        self.client.force_login(self.donor_user)

        list_response = self.client.get(reverse("notifications:list"))
        chat_url = reverse(
            "connection_conversation",
            kwargs={"connection_id": connection.pk},
        )
        self.assertEqual(list_response.status_code, 200)
        self.assertContains(list_response, "Open conversation")
        self.assertContains(list_response, chat_url)
        self.assertEqual(
            list_response.context["unread_notification_count"],
            baseline_unread + 1,
        )

        read_response = self.client.post(
            reverse("notifications:read", kwargs={"notification_id": notification.pk})
        )
        self.assertEqual(read_response.status_code, 302)
        notification.refresh_from_db()
        self.assertIsNotNone(notification.read_at)
        dashboard = self.client.get(reverse("home"))
        self.assertEqual(
            dashboard.context["unread_notification_count"],
            baseline_unread,
        )

    def test_pending_notifications_are_redriven_with_bounded_batch_and_stable_task_id(self):
        self.create()
        notification = Notification.objects.get(
            recipient=self.donor_user,
            notification_type=NotificationType.CONTACT_REQUEST_RECEIVED,
        )
        self.assertEqual(notification.delivery_status, "PENDING")
        self.assertEqual(redrive_pending_notifications.run(batch_size=1), 1)
        notification.refresh_from_db()
        self.assertEqual(notification.delivery_status, "SENT")
        self.assertEqual(redrive_pending_notifications.run(batch_size=1), 0)

    def test_notification_queue_failure_does_not_rollback_contact_creation(self):
        from unittest.mock import patch

        with patch(
            "apps.notifications.tasks.process_notification.apply_async",
            side_effect=ConnectionError("synthetic broker outage"),
        ):
            with self.captureOnCommitCallbacks(execute=True):
                contact_request = self.create()

        self.assertTrue(ContactRequest.objects.filter(pk=contact_request.pk).exists())
        notification = Notification.objects.get(
            recipient=self.donor_user,
            notification_type=NotificationType.CONTACT_REQUEST_RECEIVED,
        )
        self.assertEqual(notification.delivery_status, "PENDING")
        self.assertEqual(process_notification.max_retries, 3)
        self.assertEqual(redrive_pending_notifications.max_retries, 3)

    def test_notification_is_enqueued_after_commit_with_stable_uuid_task_id(self):
        from unittest.mock import patch

        with patch("apps.notifications.tasks.process_notification.apply_async") as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                contact_request = self.create()

        notification = Notification.objects.get(
            recipient=self.donor_user,
            notification_type=NotificationType.CONTACT_REQUEST_RECEIVED,
        )
        enqueue.assert_called_once_with(
            args=[str(notification.pk)],
            task_id=str(notification.pk),
        )
        self.assertEqual(contact_request.status, ContactRequestStatus.PENDING)

    def test_optional_email_delivery_uses_mock_and_rechecks_consent(self):
        self.donor_user.email_verified_at = timezone.now()
        self.donor_user.save(update_fields=["email_verified_at", "updated_at"])
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.OPTIONAL_NOTIFICATIONS,
            policy_version="draft-1",
            granted=True,
        )
        self.create()
        notification = Notification.objects.get(
            recipient=self.donor_user,
            notification_type=NotificationType.CONTACT_REQUEST_RECEIVED,
            channel=NotificationChannel.EMAIL,
        )
        self.assertEqual(notification.delivery_status, "PENDING")
        self.assertEqual(process_notification.run(str(notification.pk)), "sent")
        notification.refresh_from_db()
        self.assertEqual(notification.provider_reference, f"mock-email:{notification.pk}")
        self.assertNotIn(self.donor_user.email, notification.body)

    def test_optional_email_delivery_skips_after_consent_is_withdrawn(self):
        self.donor_user.email_verified_at = timezone.now()
        self.donor_user.save(update_fields=["email_verified_at", "updated_at"])
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.OPTIONAL_NOTIFICATIONS,
            policy_version="draft-1",
            granted=True,
        )
        self.create()
        notification = Notification.objects.get(
            recipient=self.donor_user,
            notification_type=NotificationType.CONTACT_REQUEST_RECEIVED,
            channel=NotificationChannel.EMAIL,
        )
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.OPTIONAL_NOTIFICATIONS,
            policy_version="draft-1",
            granted=False,
        )
        self.assertEqual(process_notification.run(str(notification.pk)), "skipped")

    def test_permanent_mock_provider_failure_is_recorded_without_rolling_back_request(self):
        from unittest.mock import patch

        self.donor_user.email_verified_at = timezone.now()
        self.donor_user.save(update_fields=["email_verified_at", "updated_at"])
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.OPTIONAL_NOTIFICATIONS,
            policy_version="draft-1",
            granted=True,
        )
        contact_request = self.create()
        notification = Notification.objects.get(
            recipient=self.donor_user,
            notification_type=NotificationType.CONTACT_REQUEST_RECEIVED,
            channel=NotificationChannel.EMAIL,
        )
        from apps.notifications.adapters import PermanentNotificationDeliveryError

        class FailingAdapter:
            def send(self, **kwargs):
                raise PermanentNotificationDeliveryError("synthetic provider rejection")

        with patch("apps.notifications.tasks.get_notification_adapter", return_value=FailingAdapter()):
            self.assertEqual(process_notification.run(str(notification.pk)), "failed")
        notification.refresh_from_db()
        self.assertEqual(notification.delivery_status, "FAILED")
        self.assertTrue(ContactRequest.objects.filter(pk=contact_request.pk).exists())

    @override_settings(NOTIFICATION_DELIVERY_MODE="disabled")
    def test_production_disabled_mode_never_creates_external_delivery_rows(self):
        self.donor_user.email_verified_at = timezone.now()
        self.donor_user.save(update_fields=["email_verified_at", "updated_at"])
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.OPTIONAL_NOTIFICATIONS,
            policy_version="draft-1",
            granted=True,
        )
        self.create()
        self.assertEqual(
            list(
                Notification.objects.filter(recipient=self.donor_user).values_list(
                    "channel", flat=True
                )
            ),
            [NotificationChannel.IN_APP],
        )

    def test_notification_list_and_read_action_are_owner_scoped(self):
        contact_request = self.create()
        notification = Notification.objects.get(
            recipient=self.donor_user,
            notification_type=NotificationType.CONTACT_REQUEST_RECEIVED,
        )
        list_url = reverse("notifications:list")
        self.client.force_login(self.donor_user)
        response = self.client.get(list_url)
        self.assertContains(response, "New contact request")
        self.assertContains(response, "Open contact request")

        read_url = reverse("notifications:read", kwargs={"notification_id": notification.pk})
        self.client.force_login(self.other_user)
        self.assertEqual(self.client.post(read_url).status_code, 404)
        self.client.force_login(self.donor_user)
        self.assertEqual(self.client.post(read_url).status_code, 302)
        notification.refresh_from_db()
        self.assertIsNotNone(notification.read_at)

    def test_contact_creation_endpoint_is_rate_limited(self):
        self.client.force_login(self.recipient)
        url = reverse("connections:create")
        payload = {
            "donor_profile": str(self.donor.pk),
            "blood_request": str(self.blood_request.pk),
            "message": "Synthetic request message",
        }
        for _ in range(12):
            self.assertEqual(self.client.get(url).status_code, 200)
        for _ in range(10):
            response = self.client.post(url, payload)
            self.assertNotEqual(response.status_code, 429)

        throttled = self.client.post(url, payload)
        self.assertEqual(throttled.status_code, 429)
        self.assertEqual(throttled["Retry-After"], "3600")


class GeoContactRequestFlowTests(TestCase):
    def setUp(self):
        cache.clear()
        self.requester = User.objects.create_user(
            email="geo-req@example.test",
            password="StrongPass!2026",
            display_name="Geo Requester",
        )
        self.requester.account_status = AccountStatus.ACTIVE
        self.requester.email_verified_at = timezone.now()
        self.requester.save(update_fields=["account_status", "email_verified_at"])

        self.donor_user = User.objects.create_user(
            email="geo-donor@example.test",
            password="StrongPass!2026",
            display_name="Geo Donor",
        )
        self.donor_user.account_status = AccountStatus.ACTIVE
        self.donor_user.email_verified_at = timezone.now()
        self.donor_user.phone_e164 = "+8801700000002"
        self.donor_user.phone_verified_at = timezone.now()
        self.donor_user.save(update_fields=["account_status", "email_verified_at", "phone_e164", "phone_verified_at"])

        self.other_user = User.objects.create_user(
            email="geo-other@example.test",
            password="StrongPass!2026",
            display_name="Other User",
        )
        self.other_user.account_status = AccountStatus.ACTIVE
        self.other_user.email_verified_at = timezone.now()
        self.other_user.save(update_fields=["account_status", "email_verified_at"])

        from apps.donors.models import DonorAreaLocationSource

        self.geo_donor = DonorProfile.objects.create(
            user=self.donor_user,
            blood_group=BloodGroup.B_POSITIVE,
            donation_area_label="Mirpur Demo Area (Synthetic)",
            donation_area_latitude="23.80410000",
            donation_area_longitude="90.36670000",
            location_source=DonorAreaLocationSource.MAP_PIN,
            location_confirmed_at=timezone.now(),
            availability_status=AvailabilityStatus.AVAILABLE,
            public_alias="Geo B+ Donor",
            visibility_enabled=True,
            profile_status=DonorProfileStatus.ACTIVE,
        )
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.DONOR_DISCOVERY,
            policy_version="draft-1",
            granted=True,
        )
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.DONOR_AREA_STORAGE,
            policy_version="draft-1",
            granted=True,
        )
        self.blood_request = create_blood_request(
            user=self.requester,
            values={
                "blood_group": BloodGroup.B_POSITIVE,
                "units_requested": 1,
                "required_at": timezone.now() + timedelta(days=2),
                "request_location_label": "Mirpur-1, Dhaka",
                "request_location_latitude": "23.80410000",
                "request_location_longitude": "90.36670000",
                "request_location_source": "MAP_PIN",
                "request_location_confirmed": True,
                "urgency": RequestUrgency.URGENT,
                "public_listing_enabled": True,
            },
        )
        self.blood_request.status = BloodRequestStatus.OPEN
        self.blood_request.save(update_fields=["status"])

    def test_geo_donor_contact_request_accept_and_chat_flow(self):
        self.client.force_login(self.requester)
        create_url = reverse("connections:create")
        get_resp = self.client.get(create_url, {"donor": str(self.geo_donor.pk)})
        self.assertEqual(get_resp.status_code, 200)
        self.assertContains(get_resp, "Geo B+ Donor — Verified donation area")
        self.assertEqual(get_resp.context["form"].initial["donor_profile"].pk, self.geo_donor.pk)

        post_resp = self.client.post(
            f"{create_url}?donor={self.geo_donor.pk}",
            {
                "donor_profile": str(self.geo_donor.pk),
                "blood_request": str(self.blood_request.pk),
                "message": "Need B+ donor near Mirpur.",
            },
        )
        cr = ContactRequest.objects.get(recipient=self.requester, donor_profile=self.geo_donor)
        self.assertRedirects(
            post_resp,
            reverse("connections:outgoing_detail", kwargs={"contact_request_id": cr.pk}),
        )

        # Duplicate pending request is blocked.
        dup_resp = self.client.post(
            create_url,
            {
                "donor_profile": str(self.geo_donor.pk),
                "blood_request": str(self.blood_request.pk),
                "message": "Duplicate attempt",
            },
        )
        self.assertEqual(dup_resp.status_code, 200)
        self.assertContains(dup_resp, "already pending")

        # Donor sees incoming request and accepts it.
        self.client.force_login(self.donor_user)
        inc_resp = self.client.get(reverse("connections:incoming"))
        self.assertContains(inc_resp, str(cr.pk))
        accept_resp = self.client.post(
            reverse("connections:action", kwargs={"contact_request_id": cr.pk, "action": "accept"})
        )
        self.assertEqual(accept_resp.status_code, 302)
        cr.refresh_from_db()
        self.assertEqual(cr.status, ContactRequestStatus.ACCEPTED)
        conn = Connection.objects.get(contact_request=cr)

        # Authorized chat works; unauthorized user is rejected.
        chat_url = reverse("connection_conversation", kwargs={"connection_id": conn.pk})
        self.assertEqual(self.client.get(chat_url).status_code, 200)
        self.client.force_login(self.other_user)
        self.assertEqual(self.client.get(chat_url).status_code, 404)

    def test_empty_blood_request_shows_guidance_and_self_contact_blocked(self):
        self.client.force_login(self.donor_user)
        resp = self.client.get(reverse("connections:create"), {"donor": str(self.geo_donor.pk)})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Send contact request")

        with self.assertRaisesMessage(ValidationError, "own donor profile"):
            create_contact_request(
                recipient=self.donor_user,
                donor_profile_id=self.geo_donor.pk,
                blood_request_id=self.blood_request.pk,
            )

    def test_blood_request_dropdown_filters_eligibility(self):
        from apps.connections.forms import ContactRequestForm
        from apps.requests.models import BloodRequest

        # Expired OPEN request owned by requester -> excluded.
        expired_req = BloodRequest.objects.create(
            requester=self.requester,
            blood_group=BloodGroup.B_POSITIVE,
            units_requested=1,
            required_at=timezone.now() - timedelta(days=2),
            request_location_label="Mirpur-1, Dhaka",
            request_location_latitude="23.80410000",
            request_location_longitude="90.36670000",
            request_location_source="MAP_PIN",
            request_location_confirmed_at=timezone.now() - timedelta(days=3),
            urgency=RequestUrgency.URGENT,
            status=BloodRequestStatus.OPEN,
            created_at=timezone.now() - timedelta(days=3),
            expires_at=timezone.now() - timedelta(hours=1),
        )
        # Closed (FULFILLED) request owned by requester -> excluded.
        closed_req = create_blood_request(
            user=self.requester,
            values={
                "blood_group": BloodGroup.B_POSITIVE,
                "units_requested": 1,
                "required_at": timezone.now() + timedelta(days=2),
                "request_location_label": "Mirpur-1, Dhaka",
                "request_location_latitude": "23.80410000",
                "request_location_longitude": "90.36670000",
                "request_location_source": "MAP_PIN",
                "request_location_confirmed": True,
                "urgency": RequestUrgency.URGENT,
                "public_listing_enabled": True,
            },
        )
        closed_req.status = BloodRequestStatus.FULFILLED
        closed_req.save(update_fields=["status"])

        # Another user's OPEN request -> excluded from self.requester's dropdown.
        other_req = create_blood_request(
            user=self.other_user,
            values={
                "blood_group": BloodGroup.B_POSITIVE,
                "units_requested": 1,
                "required_at": timezone.now() + timedelta(days=2),
                "request_location_label": "Mirpur-1, Dhaka",
                "request_location_latitude": "23.80410000",
                "request_location_longitude": "90.36670000",
                "request_location_source": "MAP_PIN",
                "request_location_confirmed": True,
                "urgency": RequestUrgency.URGENT,
                "public_listing_enabled": True,
            },
        )
        other_req.status = BloodRequestStatus.OPEN
        other_req.save(update_fields=["status"])

        form = ContactRequestForm(user=self.requester, donor_profile_id=str(self.geo_donor.pk))
        qs_pks = list(form.fields["blood_request"].queryset.values_list("pk", flat=True))
        self.assertEqual(qs_pks, [self.blood_request.pk])
        self.assertNotIn(expired_req.pk, qs_pks)
        self.assertNotIn(closed_req.pk, qs_pks)
        self.assertNotIn(other_req.pk, qs_pks)

        # User with no open blood requests sees an empty queryset.
        empty_form = ContactRequestForm(user=self.donor_user, donor_profile_id=str(self.geo_donor.pk))
        self.assertEqual(empty_form.fields["blood_request"].queryset.count(), 0)

    def test_contact_request_post_handles_empty_missing_and_invalid_messages(self):
        self.client.force_login(self.requester)
        create_url = reverse("connections:create")

        # 1. Invalid >500-char message is rejected with form error, no DB row created.
        too_long = self.client.post(
            f"{create_url}?donor={self.geo_donor.pk}",
            {
                "donor_profile": str(self.geo_donor.pk),
                "blood_request": str(self.blood_request.pk),
                "message": "x" * 501,
            },
        )
        self.assertEqual(too_long.status_code, 200)
        self.assertEqual(ContactRequest.objects.count(), 0)

        # 2. Empty message POST (cleaned_data['message'] is None) succeeds cleanly.
        empty_resp = self.client.post(
            f"{create_url}?donor={self.geo_donor.pk}",
            {
                "donor_profile": str(self.geo_donor.pk),
                "blood_request": str(self.blood_request.pk),
                "message": "",
            },
        )
        cr = ContactRequest.objects.get()
        self.assertIsNone(cr.message)
        self.assertRedirects(
            empty_resp,
            reverse("connections:outgoing_detail", kwargs={"contact_request_id": cr.pk}),
        )

        # 3. Repeated submission does not create a duplicate ContactRequest.
        dup_resp = self.client.post(
            f"{create_url}?donor={self.geo_donor.pk}",
            {
                "donor_profile": str(self.geo_donor.pk),
                "blood_request": str(self.blood_request.pk),
            },
        )
        self.assertEqual(dup_resp.status_code, 200)
        self.assertContains(dup_resp, "already pending")
        self.assertEqual(ContactRequest.objects.count(), 1)

        # 4. Direct service call with message=None and non-string validation.
        cr.delete()
        with self.assertRaises(ValidationError):
            create_contact_request(
                recipient=self.requester,
                donor_profile_id=self.geo_donor.pk,
                blood_request_id=self.blood_request.pk,
                message=123,
            )
        direct_cr = create_contact_request(
            recipient=self.requester,
            donor_profile_id=self.geo_donor.pk,
            blood_request_id=self.blood_request.pk,
            message=None,
        )
        self.assertIsNone(direct_cr.message)
        self.assertEqual(ContactRequest.objects.count(), 1)


class IntegrityAndIncrementalChatTests(TestCase):
    def setUp(self):
        cache.clear()
        self.requester = User.objects.create_user(
            email="integ-req@example.test",
            password="StrongPass!2026",
            display_name="Integrity Requester",
        )
        self.requester.account_status = AccountStatus.ACTIVE
        self.requester.email_verified_at = timezone.now()
        self.requester.save(update_fields=["account_status", "email_verified_at"])

        self.donor_user = User.objects.create_user(
            email="integ-donor@example.test",
            password="StrongPass!2026",
            display_name="Integrity Donor",
        )
        self.donor_user.account_status = AccountStatus.ACTIVE
        self.donor_user.email_verified_at = timezone.now()
        self.donor_user.phone_e164 = "+8801700000003"
        self.donor_user.phone_verified_at = timezone.now()
        self.donor_user.save(update_fields=["account_status", "email_verified_at", "phone_e164", "phone_verified_at"])

        from apps.donors.models import DonorAreaLocationSource

        self.donor_profile = DonorProfile.objects.create(
            user=self.donor_user,
            blood_group=BloodGroup.O_POSITIVE,
            donation_area_label="Mirpur Demo Area",
            donation_area_latitude="23.80410000",
            donation_area_longitude="90.36670000",
            location_source=DonorAreaLocationSource.MAP_PIN,
            location_confirmed_at=timezone.now(),
            availability_status=AvailabilityStatus.AVAILABLE,
            visibility_enabled=True,
            profile_status=DonorProfileStatus.ACTIVE,
        )
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.DONOR_DISCOVERY,
            policy_version="draft-1",
            granted=True,
        )
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.DONOR_AREA_STORAGE,
            policy_version="draft-1",
            granted=True,
        )
        self.blood_request = create_blood_request(
            user=self.requester,
            values={
                "blood_group": BloodGroup.O_POSITIVE,
                "units_requested": 1,
                "required_at": timezone.now() + timedelta(days=2),
                "request_location_label": "Mirpur-1, Dhaka",
                "request_location_latitude": "23.80410000",
                "request_location_longitude": "90.36670000",
                "request_location_source": "MAP_PIN",
                "request_location_confirmed": True,
                "urgency": RequestUrgency.URGENT,
                "public_listing_enabled": True,
            },
        )
        self.blood_request.status = BloodRequestStatus.OPEN
        self.blood_request.save(update_fields=["status"])

    def test_duplicate_user_and_donor_profile_rejected_at_db_level(self):
        with self.assertRaises(ValidationError):
            User.objects.create_user(
                email="INTEG-REQ@EXAMPLE.TEST",
                password="StrongPass!2026",
                display_name="Duplicate Email",
            )
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                User.objects.bulk_create(
                    [User(email="integ-req@example.test", display_name="Raw Dup Email")]
                )

        phone_user = User.objects.create_user(
            phone_e164="01711112222",
            password="StrongPass!2026",
            display_name="Phone User",
        )
        self.assertEqual(phone_user.phone_e164, "+8801711112222")
        with self.assertRaises(ValidationError):
            User.objects.create_user(
                phone_e164="+8801711112222",
                password="StrongPass!2026",
                display_name="Duplicate Phone",
            )
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                User.objects.bulk_create(
                    [User(phone_e164="+8801711112222", display_name="Raw Dup Phone")]
                )

        with self.assertRaises(ValidationError):
            DonorProfile.objects.create(
                user=self.donor_user,
                blood_group=BloodGroup.A_POSITIVE,
            )
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                DonorProfile.objects.bulk_create(
                    [DonorProfile(user=self.donor_user, blood_group=BloodGroup.A_POSITIVE)]
                )

    def test_repeated_acceptance_idempotent_and_incremental_messages_api(self):
        cr = create_contact_request(
            recipient=self.requester,
            donor_profile_id=self.donor_profile.pk,
            blood_request_id=self.blood_request.pk,
            message="Hello",
        )
        accepted = transition_contact_request(
            user=self.donor_user,
            contact_request_id=cr.pk,
            target_status=ContactRequestStatus.ACCEPTED,
        )
        repeated = transition_contact_request(
            user=self.donor_user,
            contact_request_id=cr.pk,
            target_status=ContactRequestStatus.ACCEPTED,
        )
        self.assertEqual(accepted.pk, repeated.pk)
        self.assertEqual(Connection.objects.filter(contact_request=cr).count(), 1)
        conn = Connection.objects.get(contact_request=cr)
        self.assertEqual(Conversation.objects.filter(connection=conn).count(), 1)

        with self.assertRaises(ValidationError):
            transition_contact_request(
                user=self.donor_user,
                contact_request_id=cr.pk,
                target_status=ContactRequestStatus.DECLINED,
            )

        m1 = send_conversation_message(user=self.requester, connection_id=conn.pk, body="First")
        m2 = send_conversation_message(user=self.donor_user, connection_id=conn.pk, body="Second")
        m3 = send_conversation_message(user=self.requester, connection_id=conn.pk, body="Third")

        self.client.force_login(self.requester)
        api_url = reverse("api_v1:connection_messages", args=[conn.pk])
        inc_resp = self.client.get(api_url, {"after": str(m1.pk)})
        self.assertEqual(inc_resp.status_code, 200)
        bodies = [row["body"] for row in inc_resp.json()["results"]]
        self.assertEqual(bodies, ["Second", "Third"])

        bad_after = self.client.get(api_url, {"after": "not-a-uuid"})
        self.assertEqual(bad_after.status_code, 400)

    def test_message_idempotency_key_and_accepted_contact_visibility(self):
        import uuid

        cr = create_contact_request(
            recipient=self.requester,
            donor_profile_id=self.donor_profile.pk,
            blood_request_id=self.blood_request.pk,
            message="Hello",
        )
        transition_contact_request(
            user=self.donor_user,
            contact_request_id=cr.pk,
            target_status=ContactRequestStatus.ACCEPTED,
        )
        conn = Connection.objects.get(contact_request=cr)

        # Contact details hidden when consent not granted; connection_detail renders geo-only request cleanly.
        self.client.force_login(self.requester)
        detail_url = reverse("connection_detail", kwargs={"connection_id": conn.pk})
        detail_before = self.client.get(detail_url)
        self.assertEqual(detail_before.status_code, 200)
        self.assertContains(detail_before, "Request area not specified")
        self.assertNotContains(detail_before, self.donor_user.email)
        self.assertNotContains(detail_before, "Mirpur Demo Area")
        self.assertNotContains(detail_before, "MAP_PIN")
        self.assertNotContains(detail_before, "Area Type")

        # Grant email sharing consent + profile preference -> email becomes visible on connection_detail.
        self.donor_profile.share_email_after_accept = True
        self.donor_profile.save(update_fields=["share_email_after_accept"])
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.EMAIL_SHARE_AFTER_ACCEPT,
            policy_version="draft-1",
            granted=True,
        )
        detail_after = self.client.get(detail_url)
        self.assertContains(detail_after, self.donor_user.email)

        # Revoke email sharing consent -> email is hidden again.
        record_consent(
            user=self.donor_user,
            consent_type=ConsentType.EMAIL_SHARE_AFTER_ACCEPT,
            policy_version="draft-1",
            granted=False,
        )
        detail_revoked = self.client.get(detail_url)
        self.assertNotContains(detail_revoked, self.donor_user.email)

        # Unauthorized user cannot access connection_detail.
        other = User.objects.create_user(
            email="integ-other@example.test",
            password="StrongPass!2026",
            display_name="Other",
        )
        other.account_status = AccountStatus.ACTIVE
        other.save(update_fields=["account_status"])
        self.client.force_login(other)
        self.assertEqual(self.client.get(detail_url).status_code, 404)
        self.client.force_login(self.donor_user)
        self.assertEqual(self.client.get(detail_url).status_code, 404)

        # Message idempotency key prevents duplicate messages on retry.
        self.client.force_login(self.requester)
        api_url = reverse("api_v1:connection_messages", args=[conn.pk])
        idem_key = str(uuid.uuid4())
        r1 = self.client.post(
            api_url,
            data={"body": "Idempotent message", "idempotency_key": idem_key},
            content_type="application/json",
        )
        r2 = self.client.post(
            api_url,
            data={"body": "Idempotent message", "idempotency_key": idem_key},
            content_type="application/json",
        )
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(r2.status_code, 201)
        self.assertEqual(r1.json()["id"], r2.json()["id"])
        self.assertEqual(Message.objects.filter(conversation__connection=conn).count(), 1)
