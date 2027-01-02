"""Browser E2E coverage for the registration-first recipient contact journey."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import expect, sync_playwright

from apps.accounts.models import AccountStatus
from apps.accounts.verification import mock_verification_provider
from apps.donors.models import (
    AvailabilityStatus,
    BloodGroup,
    DonorAreaLocationSource,
    DonorProfile,
    DonorProfileStatus,
)
from apps.governance.models import ConsentType, record_consent
from apps.locations.models import Location, LocationLevel
from tests.e2e.throttle_helpers import clear_login_throttle


User = get_user_model()


def _create_contactable_donor(email="e2e.donor@example.test", alias="E2E Dhaka Donor"):
    division = Location.objects.create(
        name_en="Dhaka",
        level=LocationLevel.DIVISION,
        source_name="Synthetic E2E",
        source_version="v1",
        is_active=True,
    )
    district = Location.objects.create(
        name_en="Dhaka",
        level=LocationLevel.DISTRICT,
        parent=division,
        source_name="Synthetic E2E",
        source_version="v1",
        is_active=True,
    )
    donor_user = User.objects.create_user(
        email=email,
        display_name=alias,
        password="Synthetic-Donor-Pass!2026",
    )
    donor_user.account_status = AccountStatus.ACTIVE
    donor_user.email_verified_at = timezone.now()
    donor_user.save(update_fields=["account_status", "email_verified_at", "updated_at"])

    profile = DonorProfile.objects.create(
        user=donor_user,
        blood_group=BloodGroup.O_POSITIVE,
        division=division,
        district=district,
        donation_area_label="Gulshan 2, Dhaka 1212, Bangladesh",
        donation_area_latitude=Decimal("23.79475360"),
        donation_area_longitude=Decimal("90.41430850"),
        google_place_id="ChIJO1Q4uqfHVTcRLteW0krx1ZE",
        location_source=DonorAreaLocationSource.GOOGLE_PLACE,
        location_confirmed_at=timezone.now(),
        availability_status=AvailabilityStatus.AVAILABLE,
        visibility_enabled=True,
        profile_status=DonorProfileStatus.ACTIVE,
        public_alias=alias,
    )
    record_consent(
        user=donor_user,
        consent_type=ConsentType.DONOR_AREA_STORAGE,
        policy_version="draft-1",
        granted=True,
    )
    record_consent(
        user=donor_user,
        consent_type=ConsentType.DONOR_DISCOVERY,
        policy_version="draft-1",
        granted=True,
    )
    return profile


@pytest.mark.django_db(transaction=True)
def test_guest_recipient_signup_otp_autologin_contact_and_confirmation_e2e(
    live_server, settings
):
    cache.clear()
    clear_login_throttle()
    settings.ALLOW_MOCK_VERIFICATION = True
    mock_verification_provider.clear()

    donor = _create_contactable_donor()
    page_errors = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(viewport={"width": 390, "height": 844})
        page = context.new_page()
        page.set_default_timeout(8_000)
        page.on("pageerror", lambda error: page_errors.append(str(error)))

        # Scenario A: Guest -> Donor search -> Contact donor -> Register -> OTP -> Auto-login -> Selected donor -> Submit
        page.goto(f"{live_server.url}{reverse('donors:search')}")
        expect(page.get_by_role("heading", name="E2E Dhaka Donor")).to_be_visible()
        page.get_by_role("link", name="Contact donor").click()

        expect(page).to_have_url(
            f"{live_server.url}{reverse('accounts:register')}?next=/app/contact-requests/new/%3Fdonor%3D{donor.pk}"
        )
        expect(page.get_by_role("heading", name="Create your account")).to_be_visible()

        # Verify mobile has no horizontal overflow on register
        overflow = page.evaluate(
            "() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1"
        )
        assert overflow

        page.locator("input[name='display_name']").fill("E2E Synthetic Recipient")
        page.locator("input[name='email']").fill("e2e.recipient@example.test")
        page.locator("input[name='password1']").fill("Synthetic-Recipient-Pass!2026")
        page.locator("input[name='password2']").fill("Synthetic-Recipient-Pass!2026")
        page.locator("input[name='accept_terms']").check()
        page.locator("input[name='accept_privacy']").check()
        page.get_by_role("button", name="Create account").click()

        expect(page).to_have_url(f"{live_server.url}{reverse('accounts:verify')}")
        code = mock_verification_provider.messages[-1].code
        page.locator("input[name='code']").fill(code)
        page.get_by_role("button", name="Verify Email").click()

        expected_contact_url = f"{live_server.url}{reverse('connections:create')}?donor={donor.pk}"
        expect(page).to_have_url(expected_contact_url)
        expect(page.locator("[data-selected-donor-card]")).to_be_visible()
        expect(page.locator("[data-selected-donor-card]")).to_contain_text("E2E Dhaka Donor")
        expect(page.locator("[data-selected-donor-card]")).to_contain_text("Gulshan 2, Dhaka")
        expect(page.locator("select[name='donor_profile']")).to_have_value(str(donor.pk))

        needed_by = (timezone.now() + timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M")
        page.locator("input[name='required_at']").fill(needed_by)
        page.locator("input[name='facility_name']").fill("Dhaka Medical College Hospital")
        page.locator("textarea[name='message']").fill("Coordinating urgent synthetic blood need.")
        page.locator("[data-contact-submit]").click()

        expect(page.get_by_role("status").first).to_contain_text(
            "Your contact request was sent to the donor."
        )
        expect(page.locator("body")).to_contain_text("Next step:")
        expect(page.locator("body")).to_contain_text("Pending")
        assert not page_errors, page_errors
        context.close()
        browser.close()
    cache.clear()


@pytest.mark.django_db(transaction=True)
def test_guest_recipient_switches_to_login_and_unavailable_donor_warning_e2e(
    live_server,
):
    cache.clear()
    clear_login_throttle()
    donor = _create_contactable_donor(
        email="e2e.donor2@example.test", alias="E2E Switch Donor"
    )
    existing_user = User.objects.create_user(
        email="e2e.existing@example.test",
        display_name="E2E Existing User",
        password="Synthetic-Existing-Pass!2026",
    )
    existing_user.account_status = AccountStatus.ACTIVE
    existing_user.email_verified_at = timezone.now()
    existing_user.save(update_fields=["account_status", "email_verified_at", "updated_at"])

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()
        page.set_default_timeout(8_000)

        # Scenario B: Guest -> Contact donor -> Register -> Switch to Sign in -> Same donor restored
        page.goto(f"{live_server.url}{reverse('donors:search')}")
        page.get_by_role("link", name="Contact donor").click()
        expect(page).to_have_url(
            f"{live_server.url}{reverse('accounts:register')}?next=/app/contact-requests/new/%3Fdonor%3D{donor.pk}"
        )

        page.locator(".registration-sign-in a").click()
        expect(page).to_have_url(
            f"{live_server.url}{reverse('accounts:login')}?next=/app/contact-requests/new/%3Fdonor%3D{donor.pk}"
        )

        # Scenario D: Donor becomes unavailable before login completes -> warning + search link
        def _mark_unavailable():
            donor.availability_status = AvailabilityStatus.UNAVAILABLE
            donor.save(update_fields=["availability_status", "updated_at"])

        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(_mark_unavailable).result()

        page.locator("input[name='username']").fill("e2e.existing@example.test")
        page.locator("input[name='password']").fill("Synthetic-Existing-Pass!2026")
        page.get_by_role("button", name="Sign in").click()

        expect(page).to_have_url(
            f"{live_server.url}{reverse('connections:create')}?donor={donor.pk}"
        )
        expect(page.get_by_role("alert")).to_contain_text(
            "no longer available or contactable"
        )
        expect(page.get_by_role("link", name="return to donor search")).to_be_visible()
        context.close()
        browser.close()
    cache.clear()
