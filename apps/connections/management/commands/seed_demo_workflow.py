"""Create a repeatable, synthetic local donor-coordination and chat workflow."""

import ipaddress
import os
import secrets
from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import (
    AccountStatus,
    VerificationPurpose,
    User,
)
from apps.accounts.verification import (
    MockVerificationProvider,
    consume_challenge,
    issue_challenge,
)
from apps.connections.models import (
    Connection,
    ConnectionStatus,
    ContactRequest,
    ContactRequestStatus,
    Conversation,
    Message,
)
from apps.connections.services import (
    create_contact_request,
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
from apps.governance.models import (
    ConsentSource,
    ConsentType,
    current_consent_state,
    record_consent,
)
from apps.locations.models import Location, LocationLevel
from apps.notifications.models import (
    Notification,
    NotificationChannel,
    NotificationType,
)
from apps.requests.models import (
    BloodRequest,
    BloodRequestStatus,
    RequestUrgency,
)
from apps.requests.services import (
    create_blood_request,
    transition_blood_request,
)


DEMO_REQUEST_PREFIX = "[BloodConnect local demo request:"
DEMO_LOCATION_SOURCE = "BloodConnect local demo"
DEMO_LOCATION_VERSION = "local-demo-v1"


def _generate_local_demo_password() -> str:
    return f"Bc!{secrets.token_urlsafe(12)}9a"

ACCOUNT_SPECS = {
    "requester_alpha": {
        "email": "demo_requester_alpha@example.com",
        "display_name": "Demo requester alpha",
    },
    "requester_beta": {
        "email": "demo_requester_beta@example.com",
        "display_name": "Demo requester beta",
    },
    "requester_gamma": {
        "email": "demo_requester_gamma@example.com",
        "display_name": "Demo requester gamma",
    },
    "donor_01": {
        "phone_e164": "+12025550101",
        "display_name": "Demo donor 01",
    },
    "donor_02": {
        "email": "demo_donor_02@example.com",
        "display_name": "Demo donor 02",
    },
    "donor_03": {
        "email": "demo_donor_03@example.com",
        "display_name": "Demo donor 03",
    },
    "donor_04": {
        "phone_e164": "+12025550104",
        "display_name": "Demo donor 04",
    },
    "donor_05": {
        "email": "demo_donor_05@example.com",
        "display_name": "Demo donor 05",
    },
}

DONOR_SPECS = {
    "donor_01": (BloodGroup.O_POSITIVE, "phone", True),
    "donor_02": (BloodGroup.A_POSITIVE, None, False),
    "donor_03": (BloodGroup.B_POSITIVE, "email", True),
    "donor_04": (BloodGroup.AB_POSITIVE, "phone", False),
    "donor_05": (BloodGroup.O_NEGATIVE, None, False),
}

REQUEST_SPECS = {
    "alpha_primary": {
        "owner": "requester_alpha",
        "blood_group": BloodGroup.O_POSITIVE,
    },
    "beta_connection_closed": {
        "owner": "requester_beta",
        "blood_group": BloodGroup.A_POSITIVE,
    },
    "gamma_request_fulfilled": {
        "owner": "requester_gamma",
        "blood_group": BloodGroup.B_POSITIVE,
    },
    "gamma_terminal_states": {
        "owner": "requester_gamma",
        "blood_group": BloodGroup.AB_POSITIVE,
    },
}

CONTACT_SPECS = (
    ("requester_alpha", "donor_01", "alpha_primary", ContactRequestStatus.ACCEPTED),
    ("requester_alpha", "donor_02", "alpha_primary", ContactRequestStatus.ACCEPTED),
    ("requester_alpha", "donor_03", "alpha_primary", ContactRequestStatus.ACCEPTED),
    ("requester_beta", "donor_04", "beta_connection_closed", ContactRequestStatus.ACCEPTED),
    ("requester_gamma", "donor_05", "gamma_request_fulfilled", ContactRequestStatus.ACCEPTED),
    ("requester_gamma", "donor_01", "gamma_terminal_states", ContactRequestStatus.PENDING),
    ("requester_gamma", "donor_02", "gamma_terminal_states", ContactRequestStatus.DECLINED),
    ("requester_gamma", "donor_03", "gamma_terminal_states", ContactRequestStatus.CANCELLED),
    ("requester_gamma", "donor_04", "gamma_terminal_states", ContactRequestStatus.EXPIRED),
)

DEMO_MODEL_NAMES = (
    "locations",
    "users",
    "donor_profiles",
    "blood_requests",
    "contact_requests",
    "connections",
    "conversations",
)


def _settings_module():
    return os.environ.get("DJANGO_SETTINGS_MODULE", "")


def _is_local_server_address(server_address):
    try:
        address = ipaddress.ip_interface(server_address).ip
    except ValueError as error:
        raise CommandError("Unable to verify that the PostgreSQL server is local.") from error
    return address.is_private or address.is_loopback


def _assert_safe_database():
    """Refuse any settings/database combination outside local dev or isolated tests."""
    module = _settings_module()
    if module == "config.settings.test":
        if connection.vendor != "sqlite":
            raise CommandError("The test profile is allowed only with its isolated SQLite database.")
        return

    if module != "config.settings.development" or not settings.DEBUG:
        raise CommandError("This command is restricted to DEBUG local development settings.")
    if connection.vendor != "postgresql":
        raise CommandError("Local demo seeding requires the configured local PostgreSQL database.")

    database = connection.settings_dict
    host = (database.get("HOST") or "").strip().lower()
    port = str(database.get("PORT") or "5432")
    if database.get("NAME") != "bcbd_dev":
        raise CommandError("Refusing to seed a database not named bcbd_dev.")
    if host not in {"db", "localhost", "127.0.0.1", "::1", ""}:
        raise CommandError("Refusing to seed a database with a non-local host.")
    if port not in {"5432", "55432"}:
        raise CommandError("Refusing to seed a database with an unexpected local PostgreSQL port.")

    connection.ensure_connection()
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), inet_server_addr()::text")
        database_name, server_address = cursor.fetchone()
    if database_name != "bcbd_dev":
        raise CommandError("The connected PostgreSQL database is not bcbd_dev.")
    if server_address:
        if not _is_local_server_address(server_address):
            raise CommandError("Refusing to seed a PostgreSQL server outside a local/private network.")
    elif host not in {"", "localhost", "127.0.0.1", "::1"}:
        raise CommandError("Unable to verify that the PostgreSQL server is local.")


def _active_location_pairs():
    return list(
        Location.objects.filter(
            level=LocationLevel.DISTRICT,
            is_active=True,
            parent__level=LocationLevel.DIVISION,
            parent__is_active=True,
        )
        .select_related("parent")
        .order_by("parent__name_en", "name_en", "pk")
    )


def _ensure_demo_location(*, name, level, parent, source_id):
    existing = Location.objects.filter(
        source_name=DEMO_LOCATION_SOURCE,
        source_id=source_id,
    ).first()
    expected_parent_id = parent.pk if parent else None
    if existing:
        if (
            existing.name_en != name
            or existing.level != level
            or existing.parent_id != expected_parent_id
            or existing.source_version != DEMO_LOCATION_VERSION
            or existing.is_active
        ):
            raise CommandError(
                f"Existing demo location {source_id!r} differs from the seed; refusing to modify it."
            )
        return existing, False

    name_conflict = Location.objects.filter(
        name_en__iexact=name,
        level=level,
        parent_id=expected_parent_id,
    ).exists()
    if name_conflict:
        raise CommandError(
            f"A location already conflicts with demo location {name!r}; refusing to reuse or modify it."
        )

    return (
        Location.objects.create(
            name_en=name,
            level=level,
            parent=parent,
            source_name=DEMO_LOCATION_SOURCE,
            source_version=DEMO_LOCATION_VERSION,
            source_id=source_id,
            is_active=True,
        ),
        True,
    )


def _ensure_demo_location_pair():
    division, division_created = _ensure_demo_location(
        name="DEMO ONLY - Synthetic Division (not a real administrative area)",
        level=LocationLevel.DIVISION,
        parent=None,
        source_id="demo-division",
    )
    district, district_created = _ensure_demo_location(
        name="DEMO ONLY - Synthetic District (not a real administrative area)",
        level=LocationLevel.DISTRICT,
        parent=division,
        source_id="demo-district",
    )
    return [district], int(division_created) + int(district_created)


def _activate_demo_location_pair(district):
    division = district.parent
    for location in (division, district):
        if not location.is_active:
            location.is_active = True
            location.save(update_fields=["is_active"])


def _deactivate_demo_location_pair(district):
    for location in (district, district.parent):
        if location.is_active:
            location.is_active = False
            location.save(update_fields=["is_active"])


def _ensure_demo_user(key, spec, demo_password, *, explicit_password):
    email = spec.get("email")
    phone = spec.get("phone_e164")
    lookup = {"email": email} if email else {"phone_e164": phone}
    user = User.objects.filter(**lookup).first()
    if user:
        verified_at = user.email_verified_at if email else user.phone_verified_at
        password_ok = (
            user.check_password(demo_password)
            if explicit_password
            else user.has_usable_password()
        )
        if (
            user.display_name != spec["display_name"]
            or user.account_status != AccountStatus.ACTIVE
            or verified_at is None
            or not password_ok
        ):
            raise CommandError(
                f"Existing account for {key} does not match the untouched demo credentials; refusing to overwrite it."
            )
        created = False
    else:
        user = User(email=email, phone_e164=phone, display_name=spec["display_name"])
        try:
            validate_password(demo_password, user=user)
        except ValidationError as error:
            raise CommandError("The supplied demo password does not meet the configured password policy.") from error

        user = User.objects.create_user(
            email=email,
            phone_e164=phone,
            password=demo_password,
            display_name=spec["display_name"],
        )
        provider = MockVerificationProvider()
        try:
            with patch(
                "apps.accounts.verification.get_verification_provider",
                return_value=provider,
            ):
                challenge = issue_challenge(user, VerificationPurpose.ACCOUNT)
                message = next(
                    item for item in provider.messages if item.challenge_id == challenge.pk
                )
                if not consume_challenge(user, VerificationPurpose.ACCOUNT, message.code):
                    raise CommandError(f"Local mock verification did not activate {key}.")
        finally:
            provider.clear()
        user.refresh_from_db()
        if user.account_status != AccountStatus.ACTIVE:
            raise CommandError(f"Local mock verification did not activate {key}.")
        created = True

    record_consent(
        user=user,
        consent_type=ConsentType.TERMS_ACCEPTED,
        policy_version=settings.TERMS_POLICY_VERSION,
        granted=True,
        source=ConsentSource.WEB,
    )
    record_consent(
        user=user,
        consent_type=ConsentType.PRIVACY_ACKNOWLEDGED,
        policy_version=settings.PRIVACY_POLICY_VERSION,
        granted=True,
        source=ConsentSource.WEB,
    )
    return user, created


def _ensure_donor_profile(*, user, key, spec, location):
    blood_group, contact_channel, contact_consent = spec
    profile = DonorProfile.objects.filter(user=user).first()
    expected = {
        "blood_group": blood_group,
        "division_id": location.parent_id,
        "district_id": location.pk,
        "availability_status": AvailabilityStatus.AVAILABLE,
        "visibility_enabled": True,
        "profile_status": DonorProfileStatus.ACTIVE,
        "share_email_after_accept": contact_channel == "email" and contact_consent,
    }
    if profile:
        if any(getattr(profile, field) != value for field, value in expected.items()):
            raise CommandError(
                f"Existing donor profile for {key} differs from the seed; refusing to overwrite it."
            )
        created = False
    else:
        profile = DonorProfile.objects.create(user=user, **expected)
        created = True

    record_consent(
        user=user,
        consent_type=ConsentType.DONOR_DISCOVERY,
        policy_version=settings.PRIVACY_POLICY_VERSION,
        granted=True,
        source=ConsentSource.WEB,
    )
    if contact_channel == "phone":
        consent_type = ConsentType.PHONE_SHARE_AFTER_ACCEPT
    elif contact_channel == "email":
        consent_type = ConsentType.EMAIL_SHARE_AFTER_ACCEPT
    elif user.email:
        consent_type = ConsentType.EMAIL_SHARE_AFTER_ACCEPT
    else:
        consent_type = None
    if consent_type:
        record_consent(
            user=user,
            consent_type=consent_type,
            policy_version=settings.PRIVACY_POLICY_VERSION,
            granted=contact_consent,
            source=ConsentSource.WEB,
        )
    return profile, created


def _ensure_blood_request(*, owner, key, spec, location, now):
    description = f"{DEMO_REQUEST_PREFIX} {key}] Synthetic coordination scenario."
    matches = BloodRequest.objects.filter(requester=owner, description=description)
    if matches.count() > 1:
        raise CommandError(f"Multiple seed-marked requests exist for {key}; refusing to choose one.")
    existing = matches.first()
    if existing:
        if (
            existing.blood_group != spec["blood_group"]
            or existing.division_id != location.parent_id
            or existing.district_id != location.pk
            or existing.units_requested != 2
        ):
            raise CommandError(f"Existing request {key} differs from the seed; refusing to overwrite it.")
        return existing, False

    request = create_blood_request(
        user=owner,
        values={
            "blood_group": spec["blood_group"],
            "units_requested": 2,
            "required_at": now + timedelta(hours=12),
            "expires_at": now + timedelta(days=5),
            "division": location.parent,
            "district": location,
            "urgency": RequestUrgency.NORMAL,
            "description": description,
        },
        publish=True,
    )
    return request, True


def _ensure_contact_request(*, recipient, donor_profile, blood_request, expected_status, now):
    matches = ContactRequest.objects.filter(
        recipient=recipient,
        donor_profile=donor_profile,
        blood_request=blood_request,
    ).order_by("created_at", "pk")
    if matches.count() > 1:
        raise CommandError("Multiple contact requests match a demo workflow step; refusing to choose one.")
    contact_request = matches.first()
    if contact_request:
        if contact_request.status != expected_status:
            raise CommandError(
                "An existing demo contact request has a different state; refusing to overwrite it."
            )
        if expected_status == ContactRequestStatus.ACCEPTED:
            if not Connection.objects.filter(contact_request=contact_request).exists():
                raise CommandError("An accepted demo contact request is missing its Connection.")
            if not Conversation.objects.filter(connection__contact_request=contact_request).exists():
                raise CommandError("An accepted demo Connection is missing its Conversation.")
        return contact_request, False, False, False

    contact_request = create_contact_request(
        recipient=recipient,
        donor_profile_id=donor_profile.pk,
        blood_request_id=blood_request.pk,
        message="Local demo workflow test.",
        now=now,
    )
    connection_created = conversation_created = False
    if expected_status == ContactRequestStatus.EXPIRED:
        ContactRequest.objects.filter(pk=contact_request.pk).update(
            created_at=now - timedelta(days=3),
            expires_at=now - timedelta(days=1),
            updated_at=now - timedelta(days=3),
        )
        contact_request = transition_contact_request(
            user=recipient,
            contact_request_id=contact_request.pk,
            target_status=ContactRequestStatus.CANCELLED,
            now=now,
        )
    elif expected_status != ContactRequestStatus.PENDING:
        before_connection = Connection.objects.filter(contact_request=contact_request).exists()
        before_conversation = Conversation.objects.filter(
            connection__contact_request=contact_request
        ).exists()
        actor = (
            recipient
            if expected_status == ContactRequestStatus.CANCELLED
            else donor_profile.user
        )
        if expected_status == ContactRequestStatus.ACCEPTED and not actor.phone_verified_at:
            if not actor.phone_e164:
                suffix = int(actor.pk.int % 900000) + 100000
                candidate = f"+8801700{suffix:06d}"
                while User.objects.filter(phone_e164=candidate).exclude(pk=actor.pk).exists():
                    suffix = ((suffix - 100000 + 1) % 900000) + 100000
                    candidate = f"+8801700{suffix:06d}"
                actor.phone_e164 = candidate
            actor.phone_verified_at = now
            actor.save(update_fields=["phone_e164", "phone_verified_at", "updated_at"])
        contact_request = transition_contact_request(
            user=actor,
            contact_request_id=contact_request.pk,
            target_status=expected_status,
            now=now,
        )
        connection_created = (
            not before_connection
            and Connection.objects.filter(contact_request=contact_request).exists()
        )
        conversation_created = (
            not before_conversation
            and Conversation.objects.filter(connection__contact_request=contact_request).exists()
        )
    return contact_request, True, connection_created, conversation_created


def _ensure_message(*, conversation, author, body):
    matches = Message.objects.filter(conversation=conversation, author=author, body=body)
    if matches.count() > 1:
        raise CommandError("Duplicate seed-marked messages exist; refusing to add more.")
    message = matches.first()
    if message:
        return message, False
    return (
        send_conversation_message(
            user=author,
            connection_id=conversation.connection_id,
            body=body,
        ),
        True,
    )


def _ensure_read_message_notification(*, recipient, message):
    notification = Notification.objects.filter(
        recipient=recipient,
        notification_type=NotificationType.CONNECTION_MESSAGE,
        channel=NotificationChannel.IN_APP,
        idempotency_key=message.pk,
    ).first()
    if notification is None:
        raise CommandError("A demo message is missing its generic in-app notification.")
    if notification.read_at is None:
        notification.read_at = timezone.now()
        notification.save(update_fields=["read_at"])


class Command(BaseCommand):
    help = "Seed a repeatable synthetic donor/contact/chat workflow in a local development database."

    def add_arguments(self, parser):
        parser.add_argument(
            "--confirm-local-demo",
            action="store_true",
            help="Confirm that this is the intended local development database.",
        )
        parser.add_argument(
            "--create-demo-locations",
            action="store_true",
            help="Create and use an inactive, clearly labeled synthetic location pair.",
        )
        parser.add_argument(
            "--demo-password",
            default="",
            help="Optional local-only password for synthetic demo accounts (defaults to a generated password).",
        )

    def handle(self, *args, **options):
        if not options["confirm_local_demo"]:
            raise CommandError("Pass --confirm-local-demo before writing local demo data.")
        _assert_safe_database()

        supplied_password = (
            options.get("demo_password")
            or os.environ.get("BLOODCONNECT_LOCAL_DEMO_PASSWORD", "")
        )
        explicit_password = bool(supplied_password)
        demo_password = supplied_password or _generate_local_demo_password()

        created_counts = {name: 0 for name in DEMO_MODEL_NAMES}
        created_counts.update(messages=0)
        now = timezone.now()
        users = {}
        profiles = {}
        requests = {}
        contacts = {}

        with transaction.atomic():
            if options["create_demo_locations"]:
                locations, created_counts["locations"] = _ensure_demo_location_pair()
                _activate_demo_location_pair(locations[0])
            else:
                locations = _active_location_pairs()
                if not locations:
                    raise CommandError(
                        "No active division/district location pairs exist. Load an approved "
                        "active location snapshot or pass --create-demo-locations; "
                        "no demo records were written."
                    )

            existing_users = []
            for spec in ACCOUNT_SPECS.values():
                lookup = {"email": spec["email"]} if spec.get("email") else {
                    "phone_e164": spec["phone_e164"]
                }
                existing_users.extend(User.objects.filter(**lookup))
            for user in existing_users:
                if current_consent_state(user).get(ConsentType.OPTIONAL_NOTIFICATIONS, False):
                    raise CommandError(
                        "A demo account has optional delivery enabled. Disable that preference "
                        "before rerunning so the seed sends no email or SMS."
                    )

            for key, spec in ACCOUNT_SPECS.items():
                users[key], created = _ensure_demo_user(
                    key,
                    spec,
                    demo_password,
                    explicit_password=explicit_password,
                )
                created_counts["users"] += int(created)

            for index, (key, spec) in enumerate(DONOR_SPECS.items()):
                location = locations[index % len(locations)]
                profiles[key], created = _ensure_donor_profile(
                    user=users[key],
                    key=key,
                    spec=spec,
                    location=location,
                )
                created_counts["donor_profiles"] += int(created)

            for index, (key, spec) in enumerate(REQUEST_SPECS.items()):
                location = locations[index % len(locations)]
                requests[key], created = _ensure_blood_request(
                    owner=users[spec["owner"]],
                    key=key,
                    spec=spec,
                    location=location,
                    now=now,
                )
                created_counts["blood_requests"] += int(created)

            for requester_key, donor_key, request_key, status in CONTACT_SPECS:
                contact_request, created, connection_created, conversation_created = (
                    _ensure_contact_request(
                        recipient=users[requester_key],
                        donor_profile=profiles[donor_key],
                        blood_request=requests[request_key],
                        expected_status=status,
                        now=now,
                    )
                )
                contacts[(requester_key, donor_key, request_key)] = contact_request
                created_counts["contact_requests"] += int(created)
                created_counts["connections"] += int(connection_created)
                created_counts["conversations"] += int(conversation_created)

            read_message = None
            for requester_key, donor_key, request_key, status in CONTACT_SPECS:
                if status != ContactRequestStatus.ACCEPTED:
                    continue
                contact_request = contacts[(requester_key, donor_key, request_key)]
                conversation = Conversation.objects.get(
                    connection__contact_request=contact_request
                )
                thread_key = f"{requester_key}_{donor_key}_{request_key}"
                _, created = _ensure_message(
                    conversation=conversation,
                    author=users[requester_key],
                    body=f"Demo message {thread_key}: requester coordination check.",
                )
                created_counts["messages"] += int(created)
                donor_message, created = _ensure_message(
                    conversation=conversation,
                    author=users[donor_key],
                    body=f"Demo message {thread_key}: donor received the message.",
                )
                created_counts["messages"] += int(created)
                if requester_key == "requester_alpha" and donor_key == "donor_01":
                    read_message = donor_message

            closed_connection_request = contacts[
                ("requester_beta", "donor_04", "beta_connection_closed")
            ]
            transition_connection(
                user=users["requester_beta"],
                connection_id=closed_connection_request.connection.pk,
                now=now,
            )
            transition_blood_request(
                user=users["requester_gamma"],
                blood_request_id=requests["gamma_request_fulfilled"].pk,
                target_status=BloodRequestStatus.FULFILLED,
                now=now,
            )

            if read_message is None:
                raise CommandError("The seed did not create its expected requester message.")
            _ensure_read_message_notification(
                recipient=users["requester_alpha"],
                message=read_message,
            )
            if options["create_demo_locations"]:
                _deactivate_demo_location_pair(locations[0])

        contact_ids = [item.pk for item in contacts.values()]
        connection_ids = list(
            Connection.objects.filter(contact_request_id__in=contact_ids).values_list(
                "pk", flat=True
            )
        )
        conversation_ids = list(
            Conversation.objects.filter(connection_id__in=connection_ids).values_list(
                "pk", flat=True
            )
        )
        message_ids = list(
            Message.objects.filter(conversation_id__in=conversation_ids).values_list(
                "pk", flat=True
            )
        )
        in_app_notifications = Notification.objects.filter(
            channel=NotificationChannel.IN_APP,
        ).filter(
            Q(resource_type="contact_request", resource_id__in=contact_ids)
            | Q(
                resource_type="connection",
                resource_id__in=connection_ids,
                idempotency_key__in=message_ids,
            )
        ).count()

        self.stdout.write(self.style.SUCCESS("Local synthetic demo workflow is ready."))
        self.stdout.write("Current demo-owned record counts:")
        for name, count in (
            ("locations", Location.objects.filter(
                source_name=DEMO_LOCATION_SOURCE,
                source_version=DEMO_LOCATION_VERSION,
            ).count()),
            ("users", len(users)),
            ("donor profiles", len(profiles)),
            ("blood requests", len(requests)),
            ("contact requests", len(contacts)),
            ("connections", len(connection_ids)),
            ("conversations", len(conversation_ids)),
            ("messages", len(message_ids)),
            ("in-app notifications", in_app_notifications),
        ):
            self.stdout.write(f"  {name}: {count}")
        self.stdout.write("Created during this run:")
        for name, count in created_counts.items():
            self.stdout.write(f"  {name}: {count}")

        if _settings_module() == "config.settings.development" and settings.DEBUG:
            self.stdout.write("Local demo login identifiers (same password for each):")
            for key, spec in ACCOUNT_SPECS.items():
                identifier = spec.get("email") or spec["phone_e164"]
                self.stdout.write(f"  demo_{key}: {identifier}")
            if explicit_password or created_counts["users"] > 0:
                self.stdout.write(f"  password: {demo_password}")
            else:
                self.stdout.write(
                    "  password: (existing local demo password retained; pass --demo-password to verify)"
                )
        self.stdout.write(
            "All names, messages, requests, and contact values are synthetic. "
            "Blood-group labels are not compatibility or eligibility decisions."
        )
