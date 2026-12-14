"""Seed a reproducible, idempotent, local-only synthetic dataset for demonstration."""

import ipaddress
import os
import random
import secrets
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from apps.accounts.models import AccountStatus, User
from apps.connections.models import (
    Connection,
    ConnectionStatus,
    ContactRequest,
    ContactRequestStatus,
    Conversation,
    Message,
)
from apps.connections.services import create_contact_request
from apps.donors.models import (
    AvailabilityStatus,
    BloodGroup,
    DonorAreaLocationSource,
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
    DeliveryStatus,
    Notification,
    NotificationChannel,
    NotificationType,
)
from apps.requests.models import (
    BloodRequest,
    BloodRequestStatus,
    RequestLocationSource,
    RequestUrgency,
)

DEMO_LOCATION_SOURCE = "BloodConnect local demo"
DEMO_LOCATION_VERSION = "local-demo-v1"
DEMO_EMAIL_DOMAIN = "example.com"
DEMO_USER_EMAIL_PREFIX = "local_demo_user_"
DEMO_REQUEST_TAG = "[Local Demo Request #"

# Synthetic area-level anchor points for demonstration only (not real donor locations).
DEMO_GEO_REGIONS = (
    ("Dhaka Mirpur", 23.8041, 90.3667),
    ("Dhaka Dhanmondi", 23.7461, 90.3742),
    ("Dhaka Uttara", 23.8759, 90.3795),
    ("Chattogram Agrabad", 22.3239, 91.8123),
    ("Sylhet Zindabazar", 24.8949, 91.8687),
    ("Rajshahi Shaheb Bazar", 24.3636, 88.6241),
    ("Khulna Shib Bari", 22.8200, 89.5500),
    ("Barishal Sadar", 22.7010, 90.3535),
)

# Synthetic area-level coordinates for the Dhaka Metropolitan chat demonstration.
DHAKA_DEMO_AREAS = (
    ("Mirpur", 23.8041, 90.3667),
    ("Dhanmondi", 23.7461, 90.3742),
    ("Uttara", 23.8759, 90.3795),
    ("Mohammadpur", 23.7657, 90.3587),
    ("Gulshan", 23.7925, 90.4078),
    ("Banani", 23.7937, 90.4066),
    ("Badda", 23.7806, 90.4267),
    ("Rampura", 23.7612, 90.4208),
    ("Motijheel", 23.7330, 90.4172),
    ("Jatrabari", 23.7104, 90.4353),
)
DHAKA_REQUESTER_EMAIL = "dhaka_requester@example.com"
DHAKA_DONOR_EMAIL = "dhaka_donor@example.com"
DHAKA_DEMO_REQUEST_FACILITY = "[Dhaka Demo Request] Synthetic Teaching Hospital"

FIRST_NAMES = (
    "Aarav", "Ananya", "Farhan", "Fariha", "Imran", "Jannat",
    "Kamrul", "Lamia", "Mahmud", "Nadia", "Nafis", "Nusrat",
    "Rafiq", "Sadia", "Sajid", "Samira", "Tahmid", "Tasnim",
    "Tariq", "Zara",
)
LAST_NAMES = (
    "Ahmed", "Akter", "Chowdhury", "Hasan", "Hossain", "Islam",
    "Kabir", "Karim", "Khan", "Mahmud", "Rahman", "Sarker",
)

LOCAL_REDIS_HOSTS = {"redis", "localhost", "127.0.0.1", "::1"}
LOCAL_DB_HOSTS = {"db", "localhost", "127.0.0.1", "::1", ""}


def _generate_local_demo_password() -> str:
    return f"Bc!{secrets.token_urlsafe(12)}9a"


def _is_local_server_address(server_address: str) -> bool:
    try:
        address = ipaddress.ip_interface(server_address).ip
    except ValueError as error:
        raise CommandError("Unable to verify that the PostgreSQL server is local.") from error
    return address.is_private or address.is_loopback


def _assert_local_redis_url(label: str, raw_url: str, *, allow_memory: bool = False) -> None:
    if not raw_url or (allow_memory and raw_url == "memory://"):
        return
    parsed = urlsplit(raw_url)
    host = (parsed.hostname or "").strip().lower()
    if parsed.scheme != "redis" or host not in LOCAL_REDIS_HOSTS:
        raise CommandError(f"Refusing to run with non-local {label} host ({host or 'unknown'}).")


def _assert_safe_local_demo_environment(*, confirm_local_demo: bool, dry_run: bool) -> None:
    """Refuse any settings, database, or Redis target outside local development or isolated tests."""
    module = os.environ.get("DJANGO_SETTINGS_MODULE", "")
    if module == "config.settings.test":
        if connection.vendor != "sqlite":
            raise CommandError("The test profile is allowed only with its isolated SQLite database.")
        _assert_local_redis_url("REDIS_URL", getattr(settings, "REDIS_URL", ""), allow_memory=True)
        _assert_local_redis_url("CELERY_BROKER_URL", getattr(settings, "CELERY_BROKER_URL", ""), allow_memory=True)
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
    if host not in LOCAL_DB_HOSTS:
        raise CommandError("Refusing to seed a database with a non-local host.")
    if port not in {"5432", "55432"}:
        raise CommandError("Refusing to seed a database with an unexpected local PostgreSQL port.")

    _assert_local_redis_url("REDIS_URL", getattr(settings, "REDIS_URL", ""))
    _assert_local_redis_url("CELERY_BROKER_URL", getattr(settings, "CELERY_BROKER_URL", ""))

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

    if not dry_run and not confirm_local_demo:
        raise CommandError("Pass --confirm-local-demo to write synthetic demo data to local bcbd_dev.")


def _ensure_demo_location(*, name: str, level: str, parent: Location | None, source_id: str) -> tuple[Location, bool]:
    existing = Location.objects.filter(
        source_name=DEMO_LOCATION_SOURCE,
        source_id=source_id,
    ).first()
    if existing:
        return existing, False

    parent_id = parent.pk if parent else None
    by_name = Location.objects.filter(
        name_en__iexact=name,
        level=level,
        parent_id=parent_id,
    ).first()
    if by_name:
        return by_name, False

    location = Location.objects.create(
        name_en=name,
        level=level,
        parent=parent,
        source_name=DEMO_LOCATION_SOURCE,
        source_version=DEMO_LOCATION_VERSION,
        source_id=source_id,
        is_active=False,
    )
    return location, True


def _ensure_consent(*, user: User, consent_type: str, policy_version: str | None = None) -> bool:
    if current_consent_state(user).get(consent_type) is True:
        return False
    record_consent(
        user=user,
        consent_type=consent_type,
        policy_version=policy_version or settings.PRIVACY_POLICY_VERSION,
        granted=True,
        source=ConsentSource.WEB,
    )
    return True


def _ensure_dhaka_user(*, email: str, display_name: str, password_hash: str, now) -> tuple[User, bool]:
    user = User.objects.filter(email=email).first()
    created = False
    if user is None:
        user = User.objects.create_user(
            email=email,
            password=None,
            display_name=display_name,
            is_staff=False,
            is_superuser=False,
        )
        user.password = password_hash
        user.account_status = AccountStatus.ACTIVE
        user.email_verified_at = now
        user.save(update_fields=["password", "account_status", "email_verified_at"])
        created = True
    _ensure_consent(
        user=user,
        consent_type=ConsentType.TERMS_ACCEPTED,
        policy_version=settings.TERMS_POLICY_VERSION,
    )
    _ensure_consent(user=user, consent_type=ConsentType.PRIVACY_ACKNOWLEDGED)
    return user, created


def _seed_dhaka_chat_demo(*, division: Location, district: Location, password_hash: str, now, counts: dict) -> None:
    """Create the Dhaka Metropolitan approval-to-chat demonstration scenario idempotently."""
    requester, req_created = _ensure_dhaka_user(
        email=DHAKA_REQUESTER_EMAIL,
        display_name="Dhaka Demo Requester",
        password_hash=password_hash,
        now=now,
    )
    counts["users"]["created" if req_created else "skipped"] += 1

    donor_user, donor_created = _ensure_dhaka_user(
        email=DHAKA_DONOR_EMAIL,
        display_name="Dhaka Demo Donor",
        password_hash=password_hash,
        now=now,
    )
    if not donor_user.phone_verified_at:
        donor_user.phone_e164 = "+8801700000901"
        donor_user.phone_verified_at = now
        donor_user.save(update_fields=["phone_e164", "phone_verified_at", "updated_at"])
    counts["users"]["created" if donor_created else "skipped"] += 1

    donor_profile = DonorProfile.objects.filter(user=donor_user).first()
    if donor_profile is None:
        donor_profile = DonorProfile.objects.create(
            user=donor_user,
            blood_group=BloodGroup.B_POSITIVE,
            division=division,
            district=district,
            donation_area_label="Dhanmondi, Dhaka (Synthetic Demo Area)",
            donation_area_latitude=Decimal("23.74610000"),
            donation_area_longitude=Decimal("90.37420000"),
            google_place_id="",
            location_source=DonorAreaLocationSource.MAP_PIN,
            location_confirmed_at=now,
            availability_status=AvailabilityStatus.AVAILABLE,
            public_alias="Dhaka Donor (Dhanmondi)",
            visibility_enabled=True,
            profile_status=DonorProfileStatus.ACTIVE,
        )
        counts["donor_profiles"]["created"] += 1
    else:
        counts["donor_profiles"]["skipped"] += 1
    _ensure_consent(user=donor_user, consent_type=ConsentType.DONOR_DISCOVERY)
    _ensure_consent(user=donor_user, consent_type=ConsentType.DONOR_AREA_STORAGE)

    dhaka_request = BloodRequest.objects.filter(
        requester=requester,
        facility_name=DHAKA_DEMO_REQUEST_FACILITY,
    ).first()
    if dhaka_request is None:
        dhaka_request = BloodRequest.objects.create(
            requester=requester,
            blood_group=BloodGroup.B_POSITIVE,
            units_requested=2,
            required_at=now + timedelta(hours=24),
            division=division,
            district=district,
            request_location_label="Mirpur, Dhaka (Synthetic Demo Area)",
            request_location_latitude=Decimal("23.80410000"),
            request_location_longitude=Decimal("90.36670000"),
            request_location_place_id="",
            request_location_source=RequestLocationSource.MAP_PIN,
            request_location_confirmed_at=now,
            facility_name=DHAKA_DEMO_REQUEST_FACILITY,
            facility_address="Mirpur Road, Dhaka (Synthetic Demo Facility)",
            urgency=RequestUrgency.URGENT,
            description="Synthetic Dhaka Metropolitan demonstration blood request (B+).",
            status=BloodRequestStatus.OPEN,
            public_listing_enabled=True,
            expires_at=now + timedelta(days=7),
        )
        counts["blood_requests"]["created"] += 1
    else:
        counts["blood_requests"]["skipped"] += 1

    # Seed one pending ContactRequest without Connection/Conversation so donor approval can be demonstrated live.
    existing_cr = ContactRequest.objects.filter(
        recipient=requester,
        donor_profile=donor_profile,
        blood_request=dhaka_request,
    ).first()
    if existing_cr is None:
        create_contact_request(
            recipient=requester,
            donor_profile_id=donor_profile.pk,
            blood_request_id=dhaka_request.pk,
            message="[Dhaka Demo] Requesting B+ donor support near Mirpur/Dhanmondi.",
            now=now,
        )
        counts["contact_requests"]["created"] += 1
    else:
        counts["contact_requests"]["skipped"] += 1

    # Seed 10 additional Dhaka area donors (covering Mirpur, Dhanmondi, Uttara, Mohammadpur,
    # Gulshan, Banani, Badda, Rampura, Motijheel, Jatrabari).
    area_blood_groups = (
        BloodGroup.B_POSITIVE,
        BloodGroup.O_POSITIVE,
        BloodGroup.B_POSITIVE,
        BloodGroup.A_POSITIVE,
        BloodGroup.B_POSITIVE,
        BloodGroup.AB_POSITIVE,
        BloodGroup.O_NEGATIVE,
        BloodGroup.A_NEGATIVE,
        BloodGroup.B_POSITIVE,
        BloodGroup.B_NEGATIVE,
    )
    for idx, (area_name, lat, lng) in enumerate(DHAKA_DEMO_AREAS, start=1):
        area_email = f"dhaka_area_donor_{idx:02d}@{DEMO_EMAIL_DOMAIN}"
        area_user, area_user_created = _ensure_dhaka_user(
            email=area_email,
            display_name=f"Dhaka {area_name} Donor (Demo {idx:02d})",
            password_hash=password_hash,
            now=now,
        )
        counts["users"]["created" if area_user_created else "skipped"] += 1

        area_profile = DonorProfile.objects.filter(user=area_user).first()
        if area_profile is None:
            DonorProfile.objects.create(
                user=area_user,
                blood_group=area_blood_groups[idx - 1],
                division=division,
                district=district,
                donation_area_label=f"{area_name}, Dhaka (Synthetic Demo Area)",
                donation_area_latitude=Decimal(f"{lat:.6f}"),
                donation_area_longitude=Decimal(f"{lng:.6f}"),
                google_place_id="",
                location_source=DonorAreaLocationSource.MAP_PIN,
                location_confirmed_at=now,
                availability_status=AvailabilityStatus.AVAILABLE,
                public_alias=f"Dhaka Donor ({area_name})",
                visibility_enabled=True,
                profile_status=DonorProfileStatus.ACTIVE,
            )
            counts["donor_profiles"]["created"] += 1
        else:
            counts["donor_profiles"]["skipped"] += 1
        _ensure_consent(user=area_user, consent_type=ConsentType.DONOR_DISCOVERY)
        _ensure_consent(user=area_user, consent_type=ConsentType.DONOR_AREA_STORAGE)


def _scaled_targets(user_count: int) -> dict[str, int]:
    donor_count = max(1, round(user_count * 200 / 300))
    request_count = max(1, round(user_count * 60 / 300))
    contact_count = max(1, round(user_count * 100 / 300))
    connection_count = min(contact_count, max(1, round(user_count * 70 / 300)))
    conversation_count = min(connection_count, max(1, round(user_count * 50 / 300)))
    message_count = max(conversation_count, round(user_count * 300 / 300))
    notification_count = max(1, round(user_count * 400 / 300))
    return {
        "users": user_count,
        "donor_profiles": donor_count,
        "blood_requests": request_count,
        "contact_requests": contact_count,
        "connections": connection_count,
        "conversations": conversation_count,
        "messages": message_count,
        "notifications": notification_count,
    }


class Command(BaseCommand):
    help = "Create a reproducible, idempotent synthetic dataset in the local development database."

    def add_arguments(self, parser):
        parser.add_argument(
            "--count",
            type=int,
            default=1000,
            help="Number of synthetic users to ensure (other entities scale proportionally; default: 1000).",
        )
        parser.add_argument(
            "--seed",
            type=int,
            default=20261207,
            help="Fixed random seed for reproducible generation (default: 20261207).",
        )
        parser.add_argument(
            "--demo-password",
            default="",
            help="Optional password for newly created local demo accounts (otherwise a random password is generated).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Validate and simulate inside a rolled-back transaction without committing changes.",
        )
        parser.add_argument(
            "--confirm-local-demo",
            action="store_true",
            help="Required safety confirmation to write synthetic demo data to local bcbd_dev.",
        )
        parser.add_argument(
            "--include-dhaka-chat-demo",
            action="store_true",
            help="Also seed the Dhaka Metropolitan requester/donor/pending-contact approval-to-chat scenario.",
        )

    def handle(self, *args, **options):
        count = options["count"]
        if count < 10 or count > 2000:
            raise CommandError("--count must be between 10 and 2000.")

        seed = options["seed"]
        dry_run = options["dry_run"]
        confirm_local_demo = options["confirm_local_demo"]
        demo_password = (options["demo_password"] or "").strip() or _generate_local_demo_password()
        if options["demo_password"]:
            try:
                validate_password(demo_password)
            except ValidationError as error:
                raise CommandError("Supplied --demo-password does not meet password policy.") from error
        demo_password_hash = make_password(demo_password)

        _assert_safe_local_demo_environment(
            confirm_local_demo=confirm_local_demo,
            dry_run=dry_run,
        )

        rng = random.Random(seed)  # nosec B311 - deterministic non-security synthetic demo data
        now = timezone.now()
        targets = _scaled_targets(count)
        counts = {key: {"created": 0, "skipped": 0} for key in (*targets.keys(), "locations")}

        # Suppress all external email or Celery notification dispatches during seeding.
        with (
            patch("apps.notifications.tasks.process_notification.delay", return_value=None),
            patch("django.core.mail.send_mail", return_value=0),
            transaction.atomic(),
        ):
            division, div_created = _ensure_demo_location(
                name="Demo Division",
                level=LocationLevel.DIVISION,
                parent=None,
                source_id="demo-division",
            )
            counts["locations"]["created" if div_created else "skipped"] += 1

            district, dist_created = _ensure_demo_location(
                name="Demo District",
                level=LocationLevel.DISTRICT,
                parent=division,
                source_id="demo-district",
            )
            counts["locations"]["created" if dist_created else "skipped"] += 1

            users: list[User] = []
            for idx in range(1, targets["users"] + 1):
                email = f"{DEMO_USER_EMAIL_PREFIX}{idx:04d}@{DEMO_EMAIL_DOMAIN}"
                display_name = f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)} (Demo {idx:04d})"
                user = User.objects.filter(email=email).first()
                if user is None:
                    user = User.objects.create_user(
                        email=email,
                        password=None,
                        display_name=display_name,
                        is_staff=False,
                        is_superuser=False,
                    )
                    user.password = demo_password_hash
                    user.account_status = AccountStatus.ACTIVE
                    user.email_verified_at = now
                    user.save(update_fields=["password", "account_status", "email_verified_at"])
                    counts["users"]["created"] += 1
                else:
                    counts["users"]["skipped"] += 1
                _ensure_consent(
                    user=user,
                    consent_type=ConsentType.TERMS_ACCEPTED,
                    policy_version=settings.TERMS_POLICY_VERSION,
                )
                _ensure_consent(user=user, consent_type=ConsentType.PRIVACY_ACKNOWLEDGED)
                users.append(user)
                if idx % 250 == 0:
                    self.stdout.write(f"  progress: {idx}/{targets['users']} users processed...")

            blood_groups = list(BloodGroup.values)
            donor_profiles: list[DonorProfile] = []
            for idx in range(targets["donor_profiles"]):
                user = users[idx]
                profile = DonorProfile.objects.filter(user=user).first()
                if profile is None:
                    region_name, base_lat, base_lng = DEMO_GEO_REGIONS[idx % len(DEMO_GEO_REGIONS)]
                    lat_offset = rng.uniform(-0.035, 0.035)
                    lng_offset = rng.uniform(-0.035, 0.035)
                    availability = (
                        AvailabilityStatus.AVAILABLE
                        if rng.random() < 0.8
                        else AvailabilityStatus.UNAVAILABLE
                    )
                    profile = DonorProfile.objects.create(
                        user=user,
                        blood_group=blood_groups[idx % len(blood_groups)],
                        division=division,
                        district=district,
                        donation_area_label=f"{region_name} (Synthetic Demo Area)",
                        donation_area_latitude=Decimal(f"{base_lat + lat_offset:.6f}"),
                        donation_area_longitude=Decimal(f"{base_lng + lng_offset:.6f}"),
                        google_place_id="",
                        location_source=DonorAreaLocationSource.MAP_PIN,
                        location_confirmed_at=now,
                        availability_status=availability,
                        public_alias=f"Demo Donor {idx + 1:03d}",
                        visibility_enabled=True,
                        profile_status=DonorProfileStatus.ACTIVE,
                    )
                    counts["donor_profiles"]["created"] += 1
                else:
                    counts["donor_profiles"]["skipped"] += 1

                _ensure_consent(user=user, consent_type=ConsentType.DONOR_DISCOVERY)
                _ensure_consent(user=user, consent_type=ConsentType.DONOR_AREA_STORAGE)
                donor_profiles.append(profile)

            requester_pool = users[targets["donor_profiles"] :] or users
            blood_requests: list[BloodRequest] = []
            urgencies = list(RequestUrgency.values)
            req_statuses = [
                BloodRequestStatus.OPEN,
                BloodRequestStatus.OPEN,
                BloodRequestStatus.OPEN,
                BloodRequestStatus.FULFILLED,
                BloodRequestStatus.CANCELLED,
            ]
            for idx in range(1, targets["blood_requests"] + 1):
                facility_name = f"{DEMO_REQUEST_TAG}{idx:04d}] Synthetic Teaching Hospital"
                blood_request = BloodRequest.objects.filter(facility_name=facility_name).first()
                if blood_request is None:
                    requester = requester_pool[(idx - 1) % len(requester_pool)]
                    region_name, base_lat, base_lng = DEMO_GEO_REGIONS[idx % len(DEMO_GEO_REGIONS)]
                    blood_request = BloodRequest.objects.create(
                        requester=requester,
                        blood_group=blood_groups[(idx - 1) % len(blood_groups)],
                        units_requested=rng.randint(1, 3),
                        required_at=now + timedelta(hours=rng.randint(6, 72)),
                        division=division,
                        district=district,
                        request_location_label=f"{region_name} (Synthetic Demo Area)",
                        request_location_latitude=Decimal(f"{base_lat:.6f}"),
                        request_location_longitude=Decimal(f"{base_lng:.6f}"),
                        request_location_place_id="",
                        request_location_source=RequestLocationSource.MAP_PIN,
                        request_location_confirmed_at=now,
                        facility_name=facility_name,
                        facility_address="Synthetic Demo Facility Address",
                        urgency=urgencies[(idx - 1) % len(urgencies)],
                        description=f"Synthetic demonstration blood request #{idx:04d}.",
                        status=req_statuses[(idx - 1) % len(req_statuses)],
                        public_listing_enabled=True,
                        expires_at=now + timedelta(days=7),
                    )
                    counts["blood_requests"]["created"] += 1
                else:
                    counts["blood_requests"]["skipped"] += 1
                blood_requests.append(blood_request)

            open_requests = [br for br in blood_requests if br.status == BloodRequestStatus.OPEN] or blood_requests
            contact_requests: list[ContactRequest] = []
            for idx in range(targets["contact_requests"]):
                blood_request = open_requests[idx % len(open_requests)]
                donor_profile = donor_profiles[(idx * 3) % len(donor_profiles)]
                if donor_profile.user_id == blood_request.requester_id:
                    donor_profile = donor_profiles[(idx * 3 + 1) % len(donor_profiles)]
                tag = f"[Local Demo Contact #{idx + 1:04d}]"
                contact_request = ContactRequest.objects.filter(
                    recipient=blood_request.requester,
                    donor_profile=donor_profile,
                    blood_request=blood_request,
                    message__startswith=tag,
                ).first()
                if contact_request is None:
                    if idx < targets["connections"]:
                        status = ContactRequestStatus.ACCEPTED
                    else:
                        extra_statuses = (
                            ContactRequestStatus.PENDING,
                            ContactRequestStatus.DECLINED,
                            ContactRequestStatus.CANCELLED,
                            ContactRequestStatus.EXPIRED,
                        )
                        status = extra_statuses[(idx - targets["connections"]) % len(extra_statuses)]
                    contact_request = ContactRequest.objects.create(
                        recipient=blood_request.requester,
                        donor_profile=donor_profile,
                        blood_request=blood_request,
                        message=f"{tag} Synthetic donor coordination request.",
                        status=status,
                        expires_at=now + timedelta(days=3),
                        decided_at=None if status == ContactRequestStatus.PENDING else now,
                    )
                    counts["contact_requests"]["created"] += 1
                else:
                    counts["contact_requests"]["skipped"] += 1
                contact_requests.append(contact_request)

            connections: list[Connection] = []
            for idx in range(targets["connections"]):
                contact_request = contact_requests[idx]
                conn = Connection.objects.filter(contact_request=contact_request).first()
                if conn is None:
                    is_closed = idx >= round(targets["connections"] * 0.8)
                    conn = Connection.objects.create(
                        contact_request=contact_request,
                        status=ConnectionStatus.CLOSED if is_closed else ConnectionStatus.ACTIVE,
                        closed_at=now if is_closed else None,
                    )
                    counts["connections"]["created"] += 1
                else:
                    counts["connections"]["skipped"] += 1
                connections.append(conn)

            conversations: list[Conversation] = []
            for idx in range(targets["conversations"]):
                conn = connections[idx]
                conv = Conversation.objects.filter(connection=conn).first()
                if conv is None:
                    conv = Conversation.objects.create(connection=conn)
                    counts["conversations"]["created"] += 1
                else:
                    counts["conversations"]["skipped"] += 1
                conversations.append(conv)

            for idx in range(targets["messages"]):
                conv = conversations[idx % len(conversations)]
                msg_tag = f"[Demo Msg #{idx + 1:04d}]"
                if Message.objects.filter(conversation=conv, body__startswith=msg_tag).exists():
                    counts["messages"]["skipped"] += 1
                    continue
                is_requester_turn = (idx // len(conversations)) % 2 == 0
                author = (
                    conv.connection.contact_request.recipient
                    if is_requester_turn
                    else conv.connection.contact_request.donor_profile.user
                )
                Message.objects.create(
                    conversation=conv,
                    author=author,
                    body=f"{msg_tag} Synthetic coordination message for demonstration.",
                )
                counts["messages"]["created"] += 1

            notif_types = list(NotificationType.values)
            for idx in range(targets["notifications"]):
                recipient = users[idx % len(users)]
                notif_type = notif_types[idx % len(notif_types)]
                idem_key = uuid.uuid5(uuid.NAMESPACE_DNS, f"bloodconnect-local-demo-notif-{idx + 1:04d}")
                if Notification.objects.filter(
                    recipient=recipient,
                    notification_type=notif_type,
                    channel=NotificationChannel.IN_APP,
                    idempotency_key=idem_key,
                ).exists():
                    counts["notifications"]["skipped"] += 1
                    continue
                Notification.objects.create(
                    recipient=recipient,
                    notification_type=notif_type,
                    title="Synthetic Demo Notification",
                    body=f"Synthetic demonstration notification #{idx + 1:04d}.",
                    channel=NotificationChannel.IN_APP,
                    delivery_status=DeliveryStatus.SENT,
                    idempotency_key=idem_key,
                )
                counts["notifications"]["created"] += 1

            if options["include_dhaka_chat_demo"]:
                _seed_dhaka_chat_demo(
                    division=division,
                    district=district,
                    password_hash=demo_password_hash,
                    now=now,
                    counts=counts,
                )

            if dry_run:
                transaction.set_rollback(True)

        mode_label = "DRY-RUN (rolled back)" if dry_run else "COMMITTED"
        self.stdout.write(f"seed_local_demo [{mode_label}] seed={seed} count={count}")
        for model_name, stat in counts.items():
            self.stdout.write(
                f"  {model_name}: created={stat['created']}, skipped={stat['skipped']}"
            )
