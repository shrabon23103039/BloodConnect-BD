"""Idempotently initialize the 500 synthetic Dhaka donors in the local Docker database."""

from __future__ import annotations

import csv
import ipaddress
import os
import secrets
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from apps.accounts.managers import UserManager
from apps.accounts.models import AccountStatus, User
from apps.donors.management.commands.seed_dhaka_donors import (
    DHAKA_LAT_BOUNDS,
    DHAKA_LNG_BOUNDS,
    GeocodedPoint,
)
from apps.donors.models import (
    AvailabilityStatus,
    BloodGroup,
    DonorAreaLocationSource,
    DonorProfile,
    DonorProfileStatus,
)
from apps.governance.models import ConsentRecord, ConsentSource, ConsentType, current_consent_state
from apps.locations.models import Location, LocationLevel

EXPECTED_SYNTHETIC_DONOR_COUNT = 500
LOCAL_LOCATION_SOURCE = "BloodConnect local demo"
LOCAL_LOCATION_VERSION = "local-demo-v1"
DEFAULT_DATASET_CSV = Path("synthetic-donors/donor_dataset.csv")
DEFAULT_MANIFEST_CSV = Path("synthetic-donors/location_manifest.csv")
_RFC1918_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)
REQUIRED_CONSENT_TYPES = (
    ConsentType.TERMS_ACCEPTED,
    ConsentType.PRIVACY_ACKNOWLEDGED,
    ConsentType.DONOR_AREA_STORAGE,
    ConsentType.DONOR_DISCOVERY,
)


def _is_rfc1918_docker_bridge(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return isinstance(address, ipaddress.IPv4Address) and any(
        address in network for network in _RFC1918_NETWORKS
    )


def _load_verified_manifest(manifest_path: Path) -> dict[str, GeocodedPoint]:
    if not manifest_path.exists():
        raise CommandError(f"Location manifest file not found: {manifest_path}")
    manifest: dict[str, GeocodedPoint] = {}
    with manifest_path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            place_id = (row.get("google_place_id") or "").strip()
            status = (row.get("status") or "").strip()
            label = (row.get("donation_area_label") or "").strip()
            if not place_id or status != "GOOGLE_PLACES_VERIFIED" or not label:
                raise CommandError(f"Unverified or incomplete manifest entry for {place_id!r}.")
            try:
                lat = Decimal((row.get("latitude") or "").strip())
                lng = Decimal((row.get("longitude") or "").strip())
            except InvalidOperation as exc:
                raise CommandError(f"Invalid manifest coordinates for {place_id!r}.") from exc
            if not (
                DHAKA_LAT_BOUNDS[0] <= float(lat) <= DHAKA_LAT_BOUNDS[1]
                and DHAKA_LNG_BOUNDS[0] <= float(lng) <= DHAKA_LNG_BOUNDS[1]
            ):
                raise CommandError(f"Manifest coordinates out of Dhaka bounds for {place_id!r}.")
            manifest[place_id] = GeocodedPoint(
                query=(row.get("place_query") or "").strip(),
                formatted_address=label,
                latitude=lat,
                longitude=lng,
                place_id=place_id,
                status=status,
            )
    if not manifest:
        raise CommandError(f"Location manifest is empty: {manifest_path}")
    return manifest


def _validate_local_500_target(
    *,
    confirmed: bool,
    settings_module: str,
    debug: bool,
    environment: Mapping[str, str],
    database: Mapping[str, object],
) -> None:
    if not confirmed:
        raise CommandError("Refusing to seed local database without --confirm-local-demo.")
    if settings_module != "config.settings.development":
        raise CommandError("Use config.settings.development for local 500-donor initialization.")
    if not debug:
        raise CommandError("Refusing to run seed_local_500_donors when DEBUG is False.")
    for env_key in ("RENDER", "RAILWAY_ENVIRONMENT", "HEROKU_APP_NAME", "FLY_APP_NAME"):
        if environment.get(env_key):
            raise CommandError(f"Refusing to run in hosted environment ({env_key} is set).")
    if database.get("ENGINE") != "django.db.backends.postgresql":
        raise CommandError("Only local PostgreSQL is permitted.")
    if database.get("NAME") != "bcbd_dev":
        raise CommandError("Only the local development database 'bcbd_dev' is permitted.")
    db_host = str(database.get("HOST") or "").strip().lower()
    if "neon.tech" in db_host:
        raise CommandError("Refusing to run local initialization against a Neon host.")
    db_port = str(database.get("PORT") or "").strip()
    if db_host == "db":
        if db_port != "5432":
            raise CommandError("Docker service host 'db' must use PostgreSQL port 5432.")
    elif db_host in {"127.0.0.1", "localhost", "::1"}:
        if db_port != "55432":
            raise CommandError("Localhost Docker PostgreSQL must use port 55432.")
    else:
        raise CommandError(f"Unapproved database host for local seeding: {db_host!r}")


def _assert_local_environment(*, confirmed: bool) -> None:
    _validate_local_500_target(
        confirmed=confirmed,
        settings_module=os.environ.get("DJANGO_SETTINGS_MODULE", ""),
        debug=settings.DEBUG,
        environment=os.environ,
        database=settings.DATABASES["default"],
    )
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT inet_server_addr()")
            row = cursor.fetchone()
        server_addr = str(row[0]) if row and row[0] else ""
        if server_addr:
            try:
                ip = ipaddress.ip_address(server_addr.split("/")[0])
            except ValueError as exc:
                raise CommandError(
                    f"Unable to verify local PostgreSQL server address ({server_addr!r})."
                ) from exc
            if not (ip.is_loopback or _is_rfc1918_docker_bridge(ip)):
                raise CommandError(
                    f"Refusing to run against non-local PostgreSQL server {server_addr!r}."
                )


def _load_500_local_specs(dataset_path: Path, manifest_path: Path) -> list[dict[str, object]]:
    if not dataset_path.exists():
        raise CommandError(f"Donor dataset file not found: {dataset_path}")
    manifest = _load_verified_manifest(manifest_path)

    specs: list[dict[str, object]] = []
    seen_emails: set[str] = set()
    with dataset_path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            email = UserManager.normalize_email_identifier(row.get("email") or "")
            if not email or "@" not in email or email in seen_emails:
                raise CommandError(f"Invalid or duplicate email in dataset: {row.get('email')!r}")
            seen_emails.add(email)

            blood_group = (row.get("blood_group") or "").strip()
            if blood_group not in BloodGroup.values:
                raise CommandError(f"Invalid blood_group {blood_group!r} for {email}.")
            availability = (row.get("availability") or "").strip()
            if availability not in AvailabilityStatus.values:
                raise CommandError(f"Invalid availability {availability!r} for {email}.")
            if (row.get("division") or "").strip() != "Dhaka" or (row.get("district") or "").strip() != "Dhaka":
                raise CommandError(f"Only Dhaka division/district rows are supported ({email}).")

            place_id = (row.get("google_place_id") or "").strip()
            if place_id in manifest:
                geo = manifest[place_id]
                label = geo.formatted_address
                lat = geo.latitude
                lng = geo.longitude
            else:
                label = (row.get("donation_area_label") or "").strip()
                try:
                    lat = Decimal((row.get("latitude") or "").strip())
                    lng = Decimal((row.get("longitude") or "").strip())
                except InvalidOperation as exc:
                    raise CommandError(f"Invalid coordinates for {email}.") from exc
                if not place_id or not label:
                    raise CommandError(f"Missing place_id or label for {email}.")
                if not (
                    DHAKA_LAT_BOUNDS[0] <= float(lat) <= DHAKA_LAT_BOUNDS[1]
                    and DHAKA_LNG_BOUNDS[0] <= float(lng) <= DHAKA_LNG_BOUNDS[1]
                ):
                    raise CommandError(f"Coordinates out of Dhaka bounds for {email}.")

            specs.append(
                {
                    "account_number": (row.get("account_number") or "").strip(),
                    "email": email,
                    "display_name": (row.get("display_name") or "").strip(),
                    "blood_group": blood_group,
                    "availability": availability,
                    "place_id": place_id,
                    "donation_area_label": label,
                    "latitude": lat,
                    "longitude": lng,
                }
            )

    if len(specs) != EXPECTED_SYNTHETIC_DONOR_COUNT:
        raise CommandError(
            f"Expected {EXPECTED_SYNTHETIC_DONOR_COUNT} records in {dataset_path}, found {len(specs)}."
        )
    return specs


def _ensure_dhaka_locations() -> tuple[Location, Location]:
    dhaka_div = Location.objects.filter(
        level=LocationLevel.DIVISION,
        name_en__iexact="Dhaka",
    ).first()
    if dhaka_div is None:
        dhaka_div = Location.objects.create(
            name_en="Dhaka",
            level=LocationLevel.DIVISION,
            source_name=LOCAL_LOCATION_SOURCE,
            source_version=LOCAL_LOCATION_VERSION,
            is_active=True,
        )
    elif not dhaka_div.is_active:
        dhaka_div.is_active = True
        dhaka_div.save(update_fields=["is_active"])

    dhaka_dist = Location.objects.filter(
        level=LocationLevel.DISTRICT,
        name_en__iexact="Dhaka",
        parent=dhaka_div,
    ).first()
    if dhaka_dist is None:
        dhaka_dist = Location.objects.create(
            name_en="Dhaka",
            level=LocationLevel.DISTRICT,
            parent=dhaka_div,
            source_name=LOCAL_LOCATION_SOURCE,
            source_version=LOCAL_LOCATION_VERSION,
            is_active=True,
        )
    elif not dhaka_dist.is_active:
        dhaka_dist.is_active = True
        dhaka_dist.save(update_fields=["is_active"])

    return dhaka_div, dhaka_dist


class Command(BaseCommand):
    help = "Idempotently initialize all 500 synthetic Dhaka donors in the local Docker database."

    def add_arguments(self, parser):
        parser.add_argument(
            "--confirm-local-demo",
            action="store_true",
            help="Explicit confirmation required to seed the local bcbd_dev database.",
        )
        parser.add_argument(
            "--demo-password",
            default="",
            help="Optional local-only demo password (falls back to BLOODCONNECT_LOCAL_DEMO_PASSWORD or random).",
        )
        parser.add_argument(
            "--dataset-csv",
            default=str(DEFAULT_DATASET_CSV),
            help="Path to synthetic-donors/donor_dataset.csv.",
        )
        parser.add_argument(
            "--manifest-csv",
            default=str(DEFAULT_MANIFEST_CSV),
            help="Path to synthetic-donors/location_manifest.csv.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Validate and roll back all changes without committing.",
        )

    def handle(self, *args, **options):
        confirmed = bool(options["confirm_local_demo"])
        dry_run = bool(options["dry_run"])
        _assert_local_environment(confirmed=confirmed)

        specs = _load_500_local_specs(
            Path(options["dataset_csv"]),
            Path(options["manifest_csv"]),
        )
        raw_password = (
            (options["demo_password"] or "").strip()
            or os.environ.get("BLOODCONNECT_LOCAL_DEMO_PASSWORD", "").strip()
        )
        generated_password = False
        if not raw_password:
            raw_password = secrets.token_urlsafe(16)
            generated_password = True
        password_hash = make_password(raw_password)

        now = timezone.now()
        created_users = 0
        created_profiles = 0
        created_consents = 0

        with transaction.atomic():
            dhaka_div, dhaka_dist = _ensure_dhaka_locations()
            emails = [str(s["email"]) for s in specs]
            existing_users = {
                u.email: u for u in User.objects.filter(email__in=emails)
            }
            for existing_user in existing_users.values():
                if existing_user.is_staff or existing_user.is_superuser:
                    raise CommandError(
                        f"Refusing to touch privileged account {existing_user.email!r}."
                    )

            new_users: list[User] = []
            for spec in specs:
                email = str(spec["email"])
                if email not in existing_users:
                    new_users.append(
                        User(
                            email=email,
                            display_name=str(spec["display_name"]),
                            password=password_hash,
                            account_status=AccountStatus.ACTIVE,
                            email_verified_at=now,
                            is_staff=False,
                            is_superuser=False,
                        )
                    )
            if new_users:
                User.objects.bulk_create(new_users, batch_size=200)
                created_users = len(new_users)

            all_users = {u.email: u for u in User.objects.filter(email__in=emails)}
            user_ids = [u.pk for u in all_users.values()]
            existing_profiles = set(
                DonorProfile.objects.filter(user_id__in=user_ids).values_list("user_id", flat=True)
            )

            # Reconcile missing consents for any partial or new users
            new_consents: list[ConsentRecord] = []
            for spec in specs:
                email = str(spec["email"])
                user = all_users[email]
                state = current_consent_state(user) if email in existing_users else {}
                for ctype in REQUIRED_CONSENT_TYPES:
                    if not state.get(ctype):
                        new_consents.append(
                            ConsentRecord(
                                user=user,
                                consent_type=ctype,
                                policy_version="draft-1",
                                granted=True,
                                source=ConsentSource.WEB,
                            )
                        )
            if new_consents:
                ConsentRecord.objects.bulk_create(new_consents, batch_size=500)
                created_consents = len(new_consents)

            new_profiles: list[DonorProfile] = []
            for spec in specs:
                user = all_users[str(spec["email"])]
                if user.pk in existing_profiles:
                    continue
                profile = DonorProfile(
                    user=user,
                    blood_group=str(spec["blood_group"]),
                    division=dhaka_div,
                    district=dhaka_dist,
                    donation_area_label=str(spec["donation_area_label"]),
                    donation_area_latitude=spec["latitude"],
                    donation_area_longitude=spec["longitude"],
                    google_place_id=str(spec["place_id"]),
                    location_source=DonorAreaLocationSource.GOOGLE_PLACE,
                    location_confirmed_at=now,
                    availability_status=str(spec["availability"]),
                    visibility_enabled=True,
                    profile_status=DonorProfileStatus.ACTIVE,
                    public_alias=str(spec["display_name"]),
                )
                try:
                    profile.full_clean()
                except ValidationError as exc:
                    raise CommandError(
                        f"DonorProfile validation failed for {user.email}: {exc}"
                    ) from exc
                new_profiles.append(profile)

            if new_profiles:
                DonorProfile.objects.bulk_create(new_profiles, batch_size=200)
                created_profiles = len(new_profiles)

            available_emails = [
                str(s["email"])
                for s in specs
                if s["availability"] == AvailabilityStatus.AVAILABLE
            ]
            discoverable_count = (
                DonorProfile.objects.discoverable()
                .filter(user__email__in=available_emails)
                .count()
            )
            if discoverable_count != len(available_emails):
                raise CommandError(
                    f"Expected {len(available_emails)} discoverable AVAILABLE donors, found {discoverable_count}."
                )

            if dry_run:
                transaction.set_rollback(True)

        if created_users == 0 and created_profiles == 0 and created_consents == 0:
            self.stdout.write(
                self.style.SUCCESS(
                    "Local 500 synthetic donor dataset is already initialized (500/500)."
                )
            )
            return

        mode = "DRY-RUN (rolled back)" if dry_run else "INITIALIZED"
        self.stdout.write(
            self.style.SUCCESS(
                f"[{mode}] users_created={created_users} profiles_created={created_profiles} "
                f"consents_created={created_consents} discoverable={discoverable_count}"
            )
        )
        if generated_password and not dry_run and created_users > 0:
            self.stdout.write(
                f"LOCAL_DEMO_PASSWORD (development-only, not persisted): {raw_password}"
            )
