"""Clean previous synthetic demo donors and seed 100 complete Dhaka donors."""

from __future__ import annotations

import csv
import ipaddress
import json
import os
import secrets
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit
from html import escape

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import AccountStatus, User
from apps.accounts.phone_numbers import allow_synthetic_bd_test_phones
from apps.audit.models import AuditEvent
from apps.connections.models import Connection, ContactRequest, Conversation, Message
from apps.donors.models import (
    AvailabilityStatus,
    BloodGroup,
    DonorAreaLocationSource,
    DonorProfile,
    DonorProfileStatus,
    PreferredContactMethod,
)
from apps.governance.models import ConsentRecord, ConsentSource, ConsentType, record_consent
from apps.locations.models import Location, LocationLevel
from apps.moderation.models import UserBlock, UserReport
from apps.requests.models import BloodRequest

APPROVED_LOCAL_DB_HOSTS = {"localhost", "127.0.0.1", "::1", ""}
APPROVED_LOCAL_DB_NAME = "bcbd_dev"
PLACES_AUTOCOMPLETE_URL = "https://places.googleapis.com/v1/places:autocomplete"
PLACES_DETAILS_URL = "https://places.googleapis.com/v1/places/"
DHAKA_LAT_BOUNDS = (23.65, 23.95)
DHAKA_LNG_BOUNDS = (90.30, 90.52)

SYNTHETIC_EMAIL_PREFIXES = (
    "local_demo_user_",
    "dhaka_area_donor_",
    "demo_donor_",
    "dhaka_donor_100_",
)
SYNTHETIC_EXACT_EMAILS = ("dhaka_donor@example.com",)
SYNTHETIC_PHONE_NUMBERS = tuple(
    [f"+1202555{n:04d}" for n in range(100, 200)]
    + [f"+880100000{n:04d}" for n in range(1, 101)]
)

BLOOD_GROUP_QUOTAS = (
    (BloodGroup.B_POSITIVE, 24),
    (BloodGroup.O_POSITIVE, 22),
    (BloodGroup.A_POSITIVE, 20),
    (BloodGroup.AB_POSITIVE, 10),
    (BloodGroup.O_NEGATIVE, 7),
    (BloodGroup.B_NEGATIVE, 6),
    (BloodGroup.A_NEGATIVE, 6),
    (BloodGroup.AB_NEGATIVE, 5),
)

# 18 required Dhaka neighbourhoods (2 real sub-area queries per neighbourhood = 36 unique Places queries across 100 donors)
DHAKA_NEIGHBOURHOOD_SLOTS: tuple[tuple[str, tuple[str, str], int], ...] = (
    ("Mirpur", ("Mirpur-1, Dhaka, Bangladesh", "Mirpur-10, Dhaka, Bangladesh"), 6),
    ("Pallabi", ("Pallabi, Mirpur, Dhaka, Bangladesh", "Pallabi Phase 2, Dhaka, Bangladesh"), 6),
    ("Kazipara", ("Kazipara, Mirpur, Dhaka, Bangladesh", "West Kazipara, Dhaka, Bangladesh"), 6),
    ("Shewrapara", ("Shewrapara, Mirpur, Dhaka, Bangladesh", "East Shewrapara, Dhaka, Bangladesh"), 6),
    ("Dhanmondi", ("Dhanmondi 27, Dhaka, Bangladesh", "Dhanmondi 15, Dhaka, Bangladesh"), 6),
    ("Mohammadpur", ("Mohammadpur Town Hall, Dhaka, Bangladesh", "Lalmatia, Mohammadpur, Dhaka, Bangladesh"), 6),
    ("Adabor", ("Adabor, Mohammadpur, Dhaka, Bangladesh", "Shyamoli Housing, Adabor, Dhaka, Bangladesh"), 6),
    ("Uttara", ("Uttara Sector 3, Dhaka, Bangladesh", "Uttara Sector 10, Dhaka, Bangladesh"), 6),
    ("Badda", ("Middle Badda, Dhaka, Bangladesh", "Merul Badda, Dhaka, Bangladesh"), 6),
    ("Gulshan", ("Gulshan 1, Dhaka, Bangladesh", "Gulshan 2, Dhaka, Bangladesh"), 6),
    ("Banani", ("Banani Road 11, Dhaka, Bangladesh", "Banani Chairman Bari, Dhaka, Bangladesh"), 5),
    ("Rampura", ("Rampura Bazar, Dhaka, Bangladesh", "Banasree Block B, Rampura, Dhaka, Bangladesh"), 5),
    ("Malibagh", ("Malibagh Chowdhurypara, Dhaka, Bangladesh", "Shantinagar, Malibagh, Dhaka, Bangladesh"), 5),
    ("Motijheel", ("Motijheel Commercial Area, Dhaka, Bangladesh", "Arambagh, Motijheel, Dhaka, Bangladesh"), 5),
    ("Jatrabari", ("Jatrabari, Dhaka, Bangladesh", "Shanir Akhra, Jatrabari, Dhaka, Bangladesh"), 5),
    ("Lalbagh", ("Lalbagh Fort, Dhaka, Bangladesh", "Azimpur, Lalbagh, Dhaka, Bangladesh"), 5),
    ("Old Dhaka", ("Sadarghat, Old Dhaka, Bangladesh", "Wari, Old Dhaka, Bangladesh"), 5),
    ("Khilkhet", ("Khilkhet, Dhaka, Bangladesh", "Nikunja 2, Khilkhet, Dhaka, Bangladesh"), 5),
)

MALE_FIRST_NAMES = (
    "Aarav", "Adnan", "Arif", "Ashfaq", "Farhan", "Faisal", "Hasib", "Imran",
    "Jubayer", "Kamrul", "Mahmud", "Mehedi", "Nafis", "Naim", "Omar", "Rafiq",
    "Rashed", "Reza", "Sajid", "Shakib", "Tahmid", "Tanvir", "Tariq", "Zahin",
    "Zubair",
)
FEMALE_FIRST_NAMES = (
    "Ananya", "Anika", "Ayesha", "Fariha", "Farzana", "Humayra", "Ishrat", "Jannat",
    "Lamia", "Maliha", "Meher", "Nadia", "Nafisa", "Nusrat", "Orpa", "Raisa",
    "Sadia", "Samira", "Sanjida", "Shaila", "Sumaiya", "Tabassum", "Tasnim", "Tumpa",
    "Zara",
)
LAST_NAMES = (
    "Ahmed", "Akter", "Alam", "Bhuiyan", "Chowdhury", "Hasan", "Hossain", "Islam",
    "Kabir", "Karim", "Khan", "Mahmud", "Mia", "Rahman", "Sarker", "Siddiqui",
    "Talukder", "Uddin", "Zaman", "Haque",
)


@dataclass(frozen=True)
class GeocodedPoint:
    query: str
    formatted_address: str
    latitude: Decimal | None
    longitude: Decimal | None
    place_id: str
    status: str
    error: str = ""


def _validate_local_database_target(
    *,
    settings_module: str,
    debug: bool,
    environment: Mapping[str, str],
    database: Mapping[str, object],
) -> None:
    if settings_module != "config.settings.development":
        raise CommandError("Use config.settings.development for this local-only command.")
    if not debug:
        raise CommandError("Refusing to run seed_dhaka_donors when DEBUG is False.")
    for env_key in ("RENDER", "RAILWAY_ENVIRONMENT", "HEROKU_APP_NAME", "FLY_APP_NAME"):
        if environment.get(env_key):
            raise CommandError(f"Refusing to run in hosted environment ({env_key} is set).")

    if database.get("ENGINE") != "django.db.backends.postgresql":
        raise CommandError("Only the approved local PostgreSQL database is permitted.")
    if database.get("NAME") != APPROVED_LOCAL_DB_NAME:
        raise CommandError(
            f"Only the approved local database {APPROVED_LOCAL_DB_NAME!r} is permitted."
        )
    db_host = (database.get("HOST") or "").strip().lower()
    if db_host not in APPROVED_LOCAL_DB_HOSTS:
        raise CommandError("Only a loopback or local-socket database host is permitted.")


def _assert_local_environment() -> None:
    _validate_local_database_target(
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
                address = ipaddress.ip_interface(server_addr).ip
            except ValueError as error:
                raise CommandError("Refusing to run against an unrecognized PostgreSQL server.") from error
            if not address.is_loopback:
                raise CommandError("Refusing to run against a non-loopback PostgreSQL server.")


def _build_donor_identities(count: int = 100) -> list[dict]:
    blood_groups: list[str] = []
    for bg, quota in BLOOD_GROUP_QUOTAS:
        blood_groups.extend([bg] * quota)
    if len(blood_groups) != count:
        raise CommandError(f"Blood group quotas sum to {len(blood_groups)}, expected {count}.")

    # Spread blood groups evenly across neighbourhoods rather than clustering by neighbourhood
    ordered_bgs: list[str] = []
    stride = 7
    used_indices: set[int] = set()
    idx = 0
    while len(ordered_bgs) < count:
        while idx in used_indices:
            idx = (idx + 1) % count
        used_indices.add(idx)
        ordered_bgs.append(blood_groups[idx])
        idx = (idx + stride) % count

    area_slots: list[tuple[str, str]] = []
    for neighbourhood, queries, slot_count in DHAKA_NEIGHBOURHOOD_SLOTS:
        for slot_idx in range(slot_count):
            area_slots.append((neighbourhood, queries[slot_idx % len(queries)]))
    if len(area_slots) != count:
        raise CommandError(f"Dhaka area slots total {len(area_slots)}, expected {count}.")

    identities: list[dict] = []
    used_names: set[str] = set()
    for i in range(count):
        gender = "Male" if i % 2 == 0 else "Female"
        first_pool = MALE_FIRST_NAMES if gender == "Male" else FEMALE_FIRST_NAMES
        first = first_pool[(i // 2) % len(first_pool)]
        last = LAST_NAMES[((i // 2) // len(first_pool) * 3 + i) % len(LAST_NAMES)]
        candidate_name = f"{first} {last}"
        offset = 1
        while candidate_name in used_names:
            last = LAST_NAMES[((i // 2) + offset) % len(LAST_NAMES)]
            candidate_name = f"{first} {last}"
            offset += 1
        used_names.add(candidate_name)

        age_years = 21 + (i % 26)
        dob = date(2026 - age_years, ((i * 5) % 12) + 1, ((i * 7) % 28) + 1)
        if i % 4 == 0:
            donation_history = "First-time eligible donor"
            last_donation = None
        else:
            donations_count = 1 + (i % 4)
            donation_history = f"{donations_count} previous voluntary donation(s)"
            last_donation = date(2026, 12, 13) - timedelta(days=135 + (i * 9) % 240)

        neighbourhood, query = area_slots[i]
        identities.append(
            {
                "synthetic_id": f"DHAKA-DONOR-{i + 1:03d}",
                "name": candidate_name,
                "email": f"dhaka_donor_100_{i + 1:03d}@example.com",
                "phone": f"+880100000{i + 1:04d}",
                "blood_group": ordered_bgs[i],
                "gender": gender,
                "dob": dob.isoformat(),
                "neighbourhood": neighbourhood,
                "address_query": query,
                "donation_history": donation_history,
                "last_donation_date": last_donation,
            }
        )
    return identities


def _query_google_places(query: str, api_key: str) -> GeocodedPoint:
    ac_payload = json.dumps(
        {"input": query, "includedRegionCodes": ["bd"], "languageCode": "en"}
    ).encode("utf-8")
    ac_req = urllib.request.Request(
        PLACES_AUTOCOMPLETE_URL,
        data=ac_payload,
        headers={
            "Content-Type": "application/json",
            "X-Goog-Api-Key": api_key,
            "Referer": "http://127.0.0.1:8080/",
        },
        method="POST",
    )
    if not ac_req.full_url.startswith("https://places.googleapis.com/"):
        raise ValueError("Unexpected Places URL scheme")
    try:
        with urllib.request.urlopen(ac_req, timeout=12) as resp:  # nosec B310 - HTTPS-only Places URL validated above
            ac_body = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return GeocodedPoint(
            query=query,
            formatted_address="",
            latitude=None,
            longitude=None,
            place_id="",
            status="FAILED",
            error=str(exc),
        )

    suggestions = ac_body.get("suggestions") or []
    place_id = ""
    for item in suggestions:
        pred = item.get("placePrediction") or {}
        if pred.get("placeId"):
            place_id = pred["placeId"]
            break
    if not place_id:
        return GeocodedPoint(
            query=query,
            formatted_address="",
            latitude=None,
            longitude=None,
            place_id="",
            status="UNRESOLVED",
            error="No Places autocomplete predictions returned",
        )

    det_req = urllib.request.Request(
        f"{PLACES_DETAILS_URL}{place_id}",
        headers={
            "X-Goog-Api-Key": api_key,
            "X-Goog-FieldMask": "id,displayName,formattedAddress,location",
            "Referer": "http://127.0.0.1:8080/",
        },
    )
    if not det_req.full_url.startswith("https://places.googleapis.com/"):
        raise ValueError("Unexpected Places URL scheme")
    try:
        with urllib.request.urlopen(det_req, timeout=12) as resp:  # nosec B310 - HTTPS-only Places URL validated above
            place = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return GeocodedPoint(
            query=query,
            formatted_address="",
            latitude=None,
            longitude=None,
            place_id="",
            status="FAILED",
            error=str(exc),
        )

    loc = place.get("location") or {}
    lat_raw = loc.get("latitude")
    lng_raw = loc.get("longitude")
    if lat_raw is None or lng_raw is None:
        return GeocodedPoint(
            query=query,
            formatted_address="",
            latitude=None,
            longitude=None,
            place_id="",
            status="UNRESOLVED",
            error="Missing latitude/longitude in Places response",
        )
    lat = float(lat_raw)
    lng = float(lng_raw)
    if not (DHAKA_LAT_BOUNDS[0] <= lat <= DHAKA_LAT_BOUNDS[1] and DHAKA_LNG_BOUNDS[0] <= lng <= DHAKA_LNG_BOUNDS[1]):
        return GeocodedPoint(
            query=query,
            formatted_address=place.get("formattedAddress") or "",
            latitude=None,
            longitude=None,
            place_id="",
            status="OUT_OF_BOUNDS",
            error=f"Coordinates ({lat}, {lng}) outside Dhaka bounds",
        )
    formatted = (place.get("formattedAddress") or (place.get("displayName") or {}).get("text") or query).strip()
    return GeocodedPoint(
        query=query,
        formatted_address=formatted[:180],
        latitude=Decimal(f"{lat:.8f}"),
        longitude=Decimal(f"{lng:.8f}"),
        place_id=(place.get("id") or "")[:256],
        status="GOOGLE_PLACES_VERIFIED",
    )


def _col_letter(idx: int) -> str:
    result = ""
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result


def _write_xlsx(path: Path, headers: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    all_rows = [headers, *rows]
    sheet_rows_xml = []
    for r_idx, row in enumerate(all_rows, start=1):
        cells = []
        for c_idx, val in enumerate(row):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            text = escape("" if val is None else str(val))
            cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>')
        sheet_rows_xml.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

    worksheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(sheet_rows_xml)}</sheetData>'
        "</worksheet>"
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/relationships">'
        '<sheets><sheet name="Dhaka 100 Donors" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    root_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    wb_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml)
        zf.writestr("_rels/.rels", root_rels_xml)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels_xml)
        zf.writestr("xl/worksheets/sheet1.xml", worksheet_xml)


class Command(BaseCommand):
    help = "Safely replace previous synthetic demo donors with 100 complete Dhaka donors."

    def add_arguments(self, parser):
        parser.add_argument("--count", type=int, default=100)
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--reset-existing-demo", action="store_true")
        parser.add_argument("--confirm-local-demo", action="store_true")
        parser.add_argument("--confirm-reset-existing-demo", action="store_true")
        parser.add_argument("--skip-export", action="store_true")
        parser.add_argument(
            "--cache-file",
            default="data/demo/dhaka_places_cache.json",
        )
        parser.add_argument("--export-dir", default="data/demo")

    def _find_synthetic_users(self):
        q = Q(email__in=SYNTHETIC_EXACT_EMAILS) | Q(phone_e164__in=SYNTHETIC_PHONE_NUMBERS)
        for prefix in SYNTHETIC_EMAIL_PREFIXES:
            q |= Q(email__startswith=prefix)
        return User.objects.filter(q).distinct()

    def handle(self, *args, **options):
        _assert_local_environment()
        count = options["count"]
        if count != 100:
            raise CommandError("This workflow is configured for --count=100.")
        dry_run = options["dry_run"]
        reset_existing = options["reset_existing_demo"]
        if options["confirm_reset_existing_demo"] and not reset_existing:
            raise CommandError("--confirm-reset-existing-demo requires --reset-existing-demo.")
        if not dry_run and not options["confirm_local_demo"]:
            raise CommandError("Pass --confirm-local-demo to authorize local demo writes.")
        if reset_existing and not options["confirm_reset_existing_demo"]:
            raise CommandError(
                "Pass --confirm-reset-existing-demo with --reset-existing-demo to authorize deletion."
            )

        synthetic_users = self._find_synthetic_users()
        synthetic_ids = list(synthetic_users.values_list("id", flat=True))
        synthetic_profile_count = DonorProfile.objects.filter(user_id__in=synthetic_ids).count()
        preserved_users = User.objects.exclude(id__in=synthetic_ids)

        self.stdout.write(
            f"Deletion preview: synthetic_users={len(synthetic_ids)}, "
            f"synthetic_donor_profiles={synthetic_profile_count}, "
            f"preserved_users={preserved_users.count()}"
        )

        if dry_run:
            self.stdout.write("Dry-run complete. No database or file changes performed.")
            return

        if synthetic_ids and not reset_existing:
            raise CommandError(
                "Existing synthetic demo donor accounts detected. Pass --reset-existing-demo to replace them."
            )

        dhaka_div = Location.objects.filter(
            level=LocationLevel.DIVISION, name_en="Dhaka", is_active=True
        ).first()
        dhaka_dist = Location.objects.filter(
            level=LocationLevel.DISTRICT, name_en="Dhaka", parent=dhaka_div, is_active=True
        ).first() if dhaka_div else None
        if not dhaka_div or not dhaka_dist:
            raise CommandError(
                "Official Dhaka Division/District rows are missing from Location. Run load_locations first."
            )

        api_key = getattr(settings, "GOOGLE_MAPS_BROWSER_API_KEY", "") or os.environ.get("GOOGLE_MAPS_BROWSER_API_KEY", "")
        cache_path = Path(options["cache_file"])
        cache: dict[str, dict] = {}
        if cache_path.exists():
            cache = json.loads(cache_path.read_text(encoding="utf-8"))

        identities = _build_donor_identities(count)
        geocoded_by_query: dict[str, GeocodedPoint] = {}
        for item in identities:
            q = item["address_query"]
            if q in geocoded_by_query:
                continue
            cached = cache.get(q)
            if cached and cached.get("status") == "GOOGLE_PLACES_VERIFIED":
                geocoded_by_query[q] = GeocodedPoint(
                    query=q,
                    formatted_address=cached["formatted_address"],
                    latitude=Decimal(cached["latitude"]),
                    longitude=Decimal(cached["longitude"]),
                    place_id=cached["place_id"],
                    status=cached["status"],
                )
                continue
            if not api_key:
                raise CommandError("GOOGLE_MAPS_BROWSER_API_KEY is required for Google Places geocoding.")
            result = _query_google_places(q, api_key)
            if result.status != "GOOGLE_PLACES_VERIFIED":
                # Retry once with broader neighbourhood query
                fallback_q = f"{item['neighbourhood']}, Dhaka, Bangladesh"
                result = _query_google_places(fallback_q, api_key)
            geocoded_by_query[q] = result
            if result.status == "GOOGLE_PLACES_VERIFIED":
                cache[q] = {
                    "formatted_address": result.formatted_address,
                    "latitude": str(result.latitude),
                    "longitude": str(result.longitude),
                    "place_id": result.place_id,
                    "status": result.status,
                }
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cache_path.write_text(json.dumps(cache, indent=2), encoding="utf-8")
            time.sleep(0.3)

        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, indent=2), encoding="utf-8")

        original_email_backend = settings.EMAIL_BACKEND
        settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
        try:
            with allow_synthetic_bd_test_phones(), transaction.atomic():
                if synthetic_ids:
                    cr_q = (
                        Q(recipient_id__in=synthetic_ids)
                        | Q(donor_profile__user_id__in=synthetic_ids)
                        | Q(blood_request__requester_id__in=synthetic_ids)
                    )
                    cr_ids = list(ContactRequest.objects.filter(cr_q).values_list("id", flat=True))
                    conn_ids = list(Connection.objects.filter(contact_request_id__in=cr_ids).values_list("id", flat=True))
                    conv_ids = list(Conversation.objects.filter(connection_id__in=conn_ids).values_list("id", flat=True))

                    Message.objects.filter(Q(author_id__in=synthetic_ids) | Q(conversation_id__in=conv_ids)).delete()
                    Conversation.objects.filter(id__in=conv_ids).delete()
                    Connection.objects.filter(id__in=conn_ids).delete()
                    ContactRequest.objects.filter(id__in=cr_ids).delete()
                    BloodRequest.objects.filter(requester_id__in=synthetic_ids).delete()
                    DonorProfile.objects.filter(user_id__in=synthetic_ids).delete()
                    ConsentRecord.objects.filter(user_id__in=synthetic_ids).delete()
                    UserReport.objects.filter(
                        Q(reporter_id__in=synthetic_ids)
                        | Q(reported_user_id__in=synthetic_ids)
                        | Q(assigned_admin_id__in=synthetic_ids)
                    ).delete()
                    UserBlock.objects.filter(Q(blocker_id__in=synthetic_ids) | Q(blocked_id__in=synthetic_ids)).delete()
                    AuditEvent.objects.filter(actor_id__in=synthetic_ids).delete()
                    User.objects.filter(id__in=synthetic_ids).delete()

                now = timezone.now()
                hashed_pw = make_password(f"Bc!{secrets.token_urlsafe(12)}9a")
                export_rows: list[list[str]] = []
                resolved_count = 0
                unresolved_count = 0

                for item in identities:
                    geo = geocoded_by_query[item["address_query"]]
                    user = User.objects.create(
                        email=item["email"],
                        phone_e164=item["phone"],
                        display_name=item["name"],
                        account_status=AccountStatus.ACTIVE,
                        email_verified_at=now,
                        phone_verified_at=None,
                        password=hashed_pw,
                    )
                    has_coords = geo.latitude is not None and geo.longitude is not None
                    if has_coords:
                        resolved_count += 1
                    else:
                        unresolved_count += 1

                    DonorProfile.objects.create(
                        user=user,
                        blood_group=item["blood_group"],
                        division=dhaka_div,
                        district=dhaka_dist,
                        upazila=None,
                        thana_name=item["neighbourhood"],
                        donation_area_label=geo.formatted_address if has_coords else f"{item['neighbourhood']}, Dhaka",
                        donation_area_latitude=geo.latitude,
                        donation_area_longitude=geo.longitude,
                        google_place_id=geo.place_id if has_coords else "",
                        location_source=DonorAreaLocationSource.GOOGLE_PLACE if has_coords else "",
                        location_confirmed_at=now if has_coords else None,
                        availability_status=AvailabilityStatus.AVAILABLE,
                        availability_updated_at=now,
                        public_alias=item["name"],
                        visibility_enabled=True,
                        preferred_contact_method=PreferredContactMethod.PHONE_AFTER_ACCEPT,
                        share_phone_after_accept=True,
                        share_email_after_accept=False,
                        last_donation_date=item["last_donation_date"],
                        profile_status=DonorProfileStatus.ACTIVE,
                    )
                    record_consent(
                        user=user,
                        consent_type=ConsentType.DONOR_DISCOVERY,
                        policy_version="dhaka-100-seed-v1",
                        granted=True,
                        source=ConsentSource.WEB,
                    )
                    record_consent(
                        user=user,
                        consent_type=ConsentType.DONOR_AREA_STORAGE,
                        policy_version="dhaka-100-seed-v1",
                        granted=True,
                        source=ConsentSource.WEB,
                    )
                    export_rows.append(
                        [
                            item["synthetic_id"],
                            item["name"],
                            item["email"],
                            item["phone"],
                            item["blood_group"],
                            item["gender"],
                            item["dob"],
                            geo.formatted_address if has_coords else item["address_query"],
                            dhaka_div.name_en,
                            dhaka_dist.name_en,
                            "",
                            str(geo.latitude) if geo.latitude is not None else "",
                            str(geo.longitude) if geo.longitude is not None else "",
                            geo.status,
                            geo.place_id,
                            item["donation_history"],
                            item["last_donation_date"].isoformat() if item["last_donation_date"] else "",
                            "AVAILABLE",
                            "DISCOVERABLE",
                            "COMPLETE",
                        ]
                    )

            if not options["skip_export"]:
                export_dir = Path(options["export_dir"])
                export_dir.mkdir(parents=True, exist_ok=True)
                headers = [
                    "Synthetic donor ID",
                    "Name",
                    "Email",
                    "Phone",
                    "Blood group",
                    "Gender",
                    "Date of birth",
                    "Address",
                    "Division",
                    "District",
                    "Upazila",
                    "Latitude",
                    "Longitude",
                    "Geocoding status",
                    "Place ID",
                    "Donation history",
                    "Last donation date",
                    "Availability",
                    "Discoverability",
                    "Profile completion",
                ]
                csv_path = export_dir / "dhaka_100_donors.csv"
                with csv_path.open("w", encoding="utf-8", newline="") as f:
                    writer = csv.writer(f)
                    writer.writerow(headers)
                    writer.writerows(export_rows)
                xlsx_path = export_dir / "dhaka_100_donors.xlsx"
                _write_xlsx(xlsx_path, headers, export_rows)

            self.stdout.write(
                self.style.SUCCESS(
                    f"Seeded {count} Dhaka donors (removed_old={len(synthetic_ids)}, "
                    f"preserved={preserved_users.count()}, geocoded={resolved_count}, unresolved={unresolved_count})."
                )
            )
        finally:
            settings.EMAIL_BACKEND = original_email_backend
