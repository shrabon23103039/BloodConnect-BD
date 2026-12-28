"""Owner-scoped donor profile writes, geo filtering, and lifecycle transitions."""

import math
import re

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import AccountStatus
from apps.accounts.permissions import AccountRole, has_role
from apps.donors.models import (
    AvailabilityStatus,
    DonorProfile,
    DonorProfileStatus,
    PreferredContactMethod,
)
from apps.governance.models import (
    ConsentSource,
    ConsentType,
    current_consent_state,
    record_consent,
)


def _lock_active_owner(user):
    if not has_role(user, AccountRole.AUTHENTICATED_USER):
        raise PermissionDenied("An active account is required.")
    locked_user = user.__class__.objects.select_for_update().get(pk=user.pk)
    if locked_user.account_status != AccountStatus.ACTIVE:
        raise PermissionDenied("An active account is required.")
    return locked_user


def has_current_contact_consent(*, profile, channel):
    """Return whether the donor's verified contact channel can be disclosed on an accepted connection."""
    if channel == "phone":
        return bool(
            profile.user.phone_e164
            and profile.user.phone_verified_at
            and current_consent_state(profile.user).get(
                ConsentType.PHONE_SHARE_AFTER_ACCEPT,
                False,
            )
        )
    if channel == "email":
        if not profile.share_email_after_accept:
            return False
        return bool(
            profile.user.email
            and profile.user.email_verified_at
            and current_consent_state(profile.user).get(
                ConsentType.EMAIL_SHARE_AFTER_ACCEPT, False
            )
        )
    return False


@transaction.atomic
def save_donor_profile(*, user, profile, values, consent_fields):
    """Create or update only the active account's own profile and consent state."""
    locked_user = _lock_active_owner(user)
    if not profile._state.adding:
        try:
            profile = DonorProfile.objects.select_for_update().get(
                pk=profile.pk,
                user=locked_user,
            )
        except DonorProfile.DoesNotExist as error:
            raise PermissionDenied("You may only update your own donor profile.") from error
    else:
        profile.user = locked_user

    for field in (
        "blood_group",
        "public_alias",
        "preferred_contact_method",
        "last_donation_date",
    ):
        setattr(profile, field, values[field])
    if (
        profile.preferred_contact_method == PreferredContactMethod.PHONE_AFTER_ACCEPT
        and not (locked_user.phone_e164 and locked_user.phone_verified_at)
    ):
        raise ValidationError(
            {"preferred_contact_method": "A verified phone number is required for this contact method."}
        )

    has_donation_area = (
        values.get("donation_area_latitude") is not None
        and values.get("donation_area_longitude") is not None
    )
    if has_donation_area and (
        not values.get("location_confirmed")
        or "store_donation_area" not in consent_fields
        or not values.get("store_donation_area")
    ):
        raise ValidationError(
            {"donation_area_label": "Confirm and consent to store the selected donation area."}
        )

    if has_donation_area:
        profile.division = None
        profile.district = None
        profile.upazila = None
        profile.union = None
        profile.city_corporation = None
        profile.city_zone = None
        profile.ward = None
    profile.thana_name = values.get("thana_name") or ""
    profile.donation_area_label = values.get("donation_area_label") or ""
    profile.donation_area_latitude = values.get("donation_area_latitude")
    profile.donation_area_longitude = values.get("donation_area_longitude")
    profile.google_place_id = values.get("google_place_id") or ""
    profile.location_source = values.get("location_source") or ""
    profile.location_confirmed_at = timezone.now() if has_donation_area else None

    previous_availability = profile.availability_status
    if "availability_status" in values:
        profile.availability_status = values["availability_status"]
        if profile.availability_status != previous_availability:
            profile.availability_updated_at = timezone.now()

    if "visibility_enabled" in consent_fields:
        profile.visibility_enabled = bool(values.get("visibility_enabled"))
        if profile.profile_status != DonorProfileStatus.SUSPENDED:
            profile.profile_status = (
                DonorProfileStatus.ACTIVE
                if profile.visibility_enabled
                else (
                    DonorProfileStatus.HIDDEN
                    if profile.profile_status == DonorProfileStatus.ACTIVE
                    else profile.profile_status
                )
            )

    for field, consent_type, identifier, verified_at in (
        (
            "share_email_after_accept",
            ConsentType.EMAIL_SHARE_AFTER_ACCEPT,
            locked_user.email,
            locked_user.email_verified_at,
        ),
    ):
        if field not in consent_fields:
            continue
        granted = bool(values.get(field))
        if granted and (not identifier or not verified_at):
            raise ValidationError({field: "Only a verified contact method can be shared."})
        setattr(profile, field, granted)

    profile.save()
    for field, consent_type in (
        ("share_email_after_accept", ConsentType.EMAIL_SHARE_AFTER_ACCEPT),
        ("visibility_enabled", ConsentType.DONOR_DISCOVERY),
        ("store_donation_area", ConsentType.DONOR_AREA_STORAGE),
    ):
        if field in consent_fields:
            granted = bool(values.get(field))
            if field == "store_donation_area":
                granted = has_donation_area and granted
            record_consent(
                user=locked_user,
                consent_type=consent_type,
                policy_version=settings.PRIVACY_POLICY_VERSION,
                granted=granted,
                source=ConsentSource.WEB,
            )
    return profile


@transaction.atomic
def pause_donor_profile(*, user, profile):
    locked_user = _lock_active_owner(user)
    try:
        profile = DonorProfile.objects.select_for_update().get(pk=profile.pk, user=locked_user)
    except DonorProfile.DoesNotExist as error:
        raise PermissionDenied("You may only pause your own donor profile.") from error
    profile.availability_status = AvailabilityStatus.PAUSED
    profile.availability_updated_at = timezone.now()
    profile.save(update_fields=["availability_status", "availability_updated_at", "updated_at"])
    return profile


@transaction.atomic
def deactivate_donor_profile(*, user, profile):
    locked_user = _lock_active_owner(user)
    try:
        profile = DonorProfile.objects.select_for_update().get(pk=profile.pk, user=locked_user)
    except DonorProfile.DoesNotExist as error:
        raise PermissionDenied("You may only deactivate your own donor profile.") from error
    if profile.profile_status != DonorProfileStatus.SUSPENDED:
        profile.profile_status = DonorProfileStatus.HIDDEN
    profile.visibility_enabled = False
    profile.availability_status = AvailabilityStatus.UNAVAILABLE
    profile.availability_updated_at = timezone.now()
    profile.save(
        update_fields=[
            "profile_status",
            "visibility_enabled",
            "availability_status",
            "availability_updated_at",
            "updated_at",
        ]
    )
    record_consent(
        user=locked_user,
        consent_type=ConsentType.DONOR_DISCOVERY,
        policy_version=settings.PRIVACY_POLICY_VERSION,
        granted=False,
        source=ConsentSource.WEB,
    )
    return profile


EARTH_RADIUS_KM = 6371.0


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Return great-circle distance in kilometers between two WGS84 points."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * (math.sin(d_lambda / 2.0) ** 2)
    )
    return 2.0 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def bounding_box_for_radius(
    latitude: float,
    longitude: float,
    radius_km: float,
) -> tuple[float, float, float, float]:
    """Return (min_lat, max_lat, min_lng, max_lng) bounding box for fast SQL pre-filtering."""
    lat_delta = math.degrees(radius_km / EARTH_RADIUS_KM)
    min_lat = max(-90.0, latitude - lat_delta)
    max_lat = min(90.0, latitude + lat_delta)
    cos_lat = max(0.01, abs(math.cos(math.radians(latitude))))
    lng_delta = math.degrees(radius_km / (EARTH_RADIUS_KM * cos_lat))
    min_lng = max(-180.0, longitude - lng_delta)
    max_lng = min(180.0, longitude + lng_delta)
    return min_lat, max_lat, min_lng, max_lng


_STREET_LEVEL_PATTERN = re.compile(
    r"(?:^\s*#?\d)|"
    r"\b(?:road|rd|street|st|lane|ln|avenue|ave|house|plot|holding|flat|"
    r"apartment|apt|floor|suite|building|bldg|tower|plaza|bridge|gate|"
    r"block|sarani|soroni|goli|bypass|highway|expressway)\b",
    re.IGNORECASE,
)
_TRAILING_POSTCODE_PATTERN = re.compile(r"\s+\b\d{4}\b$")
_PURE_POSTCODE_PATTERN = re.compile(r"^\d{4}$")


def coarse_distance_band(distance_km: float) -> str:
    """Return a privacy-safe coarse straight-line distance band label."""
    if distance_km <= 2.0:
        return "Within 2 km"
    if distance_km <= 5.0:
        return "Within 5 km"
    if distance_km <= 10.0:
        return "Within 10 km"
    if distance_km <= 20.0:
        return "Within 20 km"
    if distance_km <= 50.0:
        return "Within 50 km"
    return "Over 50 km"


def _generalize_area_text(raw_label: str, district_name: str) -> str:
    """Extract a generalized neighbourhood/district label, stripping street-level parts."""
    clean_district = (district_name or "").strip()
    segments = [part.strip() for part in (raw_label or "").split(",") if part.strip()]
    if len(segments) < 2:
        return clean_district
    safe_segments: list[str] = []
    for segment in segments:
        if segment.lower() == "bangladesh":
            continue
        segment = _TRAILING_POSTCODE_PATTERN.sub("", segment).strip()
        if not segment or _PURE_POSTCODE_PATTERN.match(segment):
            continue
        if _STREET_LEVEL_PATTERN.search(segment):
            continue
        if clean_district and segment.lower() == clean_district.lower():
            continue
        if not any(existing.lower() == segment.lower() for existing in safe_segments):
            safe_segments.append(segment)

    if safe_segments:
        neighbourhood = safe_segments[-1]
        if clean_district:
            return f"{neighbourhood}, {clean_district}"
        return neighbourhood
    return clean_district


def get_public_area_label(profile: DonorProfile) -> str:
    """Return a privacy-safe generalized area label for public donor search cards."""
    district_name = profile.district.name_en.strip() if profile.district_id and profile.district else ""

    if getattr(profile, "city_zone_id", None) and profile.city_zone:
        zone_name = profile.city_zone.name_en.strip()
        return f"{zone_name}, {district_name}" if district_name else zone_name
    if getattr(profile, "upazila_id", None) and profile.upazila:
        upazila_name = profile.upazila.name_en.strip()
        return f"{upazila_name}, {district_name}" if district_name else upazila_name

    generalized = _generalize_area_text(
        getattr(profile, "donation_area_label", "") or "",
        district_name,
    )
    if generalized and generalized.lower() != district_name.lower():
        return generalized
    return district_name or "Area shared on acceptance"


def filter_discoverable_donors_by_location(
    queryset,
    *,
    latitude: float,
    longitude: float,
    radius_km: float,
):
    """Filter discoverable donors within radius_km without exposing raw coordinates."""
    min_lat, max_lat, min_lng, max_lng = bounding_box_for_radius(
        latitude, longitude, radius_km
    )
    candidates = queryset.filter(
        donation_area_latitude__isnull=False,
        donation_area_longitude__isnull=False,
        donation_area_latitude__gte=min_lat,
        donation_area_latitude__lte=max_lat,
        donation_area_longitude__gte=min_lng,
        donation_area_longitude__lte=max_lng,
    )
    matched: list[tuple[float, str, str, DonorProfile]] = []
    for profile in candidates:
        dist = haversine_km(
            latitude,
            longitude,
            float(profile.donation_area_latitude),
            float(profile.donation_area_longitude),
        )
        if dist <= radius_km:
            profile.public_distance_band = coarse_distance_band(dist)
            matched.append((dist, (profile.public_alias or "").lower(), str(profile.id), profile))
    matched.sort(key=lambda item: (item[0], item[1], item[2]))
    return [item[3] for item in matched]
