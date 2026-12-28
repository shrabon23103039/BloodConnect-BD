from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_http_methods

from apps.accounts.forms import SecondaryPhoneCodeForm, SecondaryPhoneForm
from apps.accounts.models import (
    AccountStatus,
    VerificationChallenge,
    VerificationChannel,
    VerificationPurpose,
)
from apps.accounts.permissions import require_active_account
from apps.accounts.privacy import mask_phone_number
from apps.accounts.throttling import limited_by_ip
from apps.donors.forms import DonorProfileForm
from apps.donors.models import AvailabilityStatus, DonorProfile
from apps.donors.search_forms import DEFAULT_DONOR_SEARCH_RADIUS_KM, DonorSearchForm
from apps.donors.services import (
    deactivate_donor_profile,
    filter_discoverable_donors_by_location,
    get_public_area_label,
    pause_donor_profile,
    save_donor_profile,
)
from apps.governance.models import ConsentType, current_consent_state

DONOR_SEARCH_PAGE_SIZE = 20


@limited_by_ip(scope="donor-search", limit=30, window_seconds=60)
def donor_search(request):
    form = DonorSearchForm(request.GET or None)
    profiles = DonorProfile.objects.none()
    has_location_filter = False
    search_location_label = ""
    selected_radius = ""

    if not form.is_bound or form.is_valid():
        base_qs = DonorProfile.objects.filter(
            availability_status=AvailabilityStatus.AVAILABLE
        )
        filters = form.cleaned_data if form.is_bound else {}
        if filters.get("blood_group"):
            base_qs = base_qs.filter(blood_group=filters["blood_group"])
        if filters.get("availability"):
            base_qs = base_qs.filter(availability_status=filters["availability"])

        base_qs = (
            base_qs.discoverable()
            .select_related("district", "upazila", "city_zone")
            .only(
                "id",
                "public_alias",
                "blood_group",
                "availability_status",
                "donation_area_label",
                "donation_area_latitude",
                "donation_area_longitude",
                "district__name_en",
                "upazila__name_en",
                "city_zone__name_en",
            )
        )

        latitude = filters.get("latitude")
        longitude = filters.get("longitude")
        if latitude is not None and longitude is not None:
            has_location_filter = True
            selected_radius = filters.get("radius_km") or DEFAULT_DONOR_SEARCH_RADIUS_KM
            search_location_label = filters.get("location_label") or "Selected area"
            profiles = filter_discoverable_donors_by_location(
                base_qs,
                latitude=float(latitude),
                longitude=float(longitude),
                radius_km=float(selected_radius),
            )
        else:
            profiles = base_qs.order_by("public_alias", "id")

    paginator = Paginator(profiles, DONOR_SEARCH_PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get("page"))
    for profile in page_obj.object_list:
        profile.public_area_label = get_public_area_label(profile)
        if not has_location_filter:
            profile.public_distance_band = ""
    query_params = request.GET.copy()
    query_params.pop("page", None)
    return render(
        request,
        "donors/search.html",
        {
            "form": form,
            "page_obj": page_obj,
            "query_string": urlencode(query_params),
            "invalid_filters": form.is_bound and not form.is_valid(),
            "has_location_filter": has_location_filter,
            "search_location_label": search_location_label,
            "selected_radius": selected_radius,
            "google_maps_browser_api_key": getattr(
                settings, "GOOGLE_MAPS_BROWSER_API_KEY", ""
            ),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def donor_profile_editor(request):
    require_active_account(request.user)
    profile = DonorProfile.objects.filter(user=request.user).first()

    if request.method == "POST":
        action = request.POST.get("action", "save")
        if action in {"pause", "deactivate"}:
            if profile is None:
                raise Http404
            if action == "pause":
                pause_donor_profile(user=request.user, profile=profile)
                messages.success(request, "Your donor profile is paused.")
            else:
                deactivate_donor_profile(user=request.user, profile=profile)
                messages.success(request, "Your donor profile is hidden and unavailable.")
            return redirect("donors:profile")

        form = DonorProfileForm(
            request.POST,
            instance=profile,
            user=request.user,
        )
        if form.is_valid():
            profile = save_donor_profile(
                user=request.user,
                profile=form.save(commit=False),
                values=form.cleaned_data,
                consent_fields=form.share_fields
                | form.consent_fields
                | ({"visibility_enabled"} if "visibility_enabled" in form.fields else set()),
            )
            messages.success(request, "Your donor profile has been saved as a self-reported profile.")
            return redirect("donors:profile")
    else:
        form = DonorProfileForm(instance=profile, user=request.user)

    phone_verified = bool(request.user.phone_e164 and request.user.phone_verified_at)
    can_add_secondary_phone = bool(
        request.user.account_status == AccountStatus.ACTIVE
        and request.user.email
        and request.user.email_verified_at
        and not phone_verified
    )
    phone_challenge_pending = bool(
        can_add_secondary_phone
        and request.user.phone_e164
        and VerificationChallenge.objects.filter(
            user=request.user,
            purpose=VerificationPurpose.PHONE_CONTACT,
            channel=VerificationChannel.PHONE,
            consumed_at__isnull=True,
            expires_at__gt=timezone.now(),
            failed_attempts__lt=5,
        ).exists()
    )

    return render(
        request,
        "donors/profile_form.html",
        {
            "form": form,
            "profile": profile,
            "profile_is_discoverable": (
                DonorProfile.objects.discoverable().filter(pk=profile.pk).exists()
                if profile
                else False
            ),
            "phone_display": mask_phone_number(request.user.phone_e164),
            "phone_verified": phone_verified,
            "can_add_secondary_phone": can_add_secondary_phone,
            "phone_challenge_pending": phone_challenge_pending,
            "secondary_phone_form": SecondaryPhoneForm() if can_add_secondary_phone else None,
            "secondary_phone_code_form": SecondaryPhoneCodeForm() if can_add_secondary_phone else None,
            "google_maps_browser_api_key": getattr(
                settings, "GOOGLE_MAPS_BROWSER_API_KEY", ""
            ),
        },
    )
