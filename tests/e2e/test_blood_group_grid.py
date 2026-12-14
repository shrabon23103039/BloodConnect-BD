"""Playwright E2E tests for the Find Donors visible Blood Group selection grid."""

from decimal import Decimal
import re

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import expect, sync_playwright
import pytest

from apps.accounts.models import AccountStatus
from apps.donors.models import (
    AvailabilityStatus,
    BloodGroup,
    DonorAreaLocationSource,
    DonorProfile,
    DonorProfileStatus,
)
from apps.governance.models import ConsentRecord, ConsentSource, ConsentType
from apps.locations.models import Location, LocationLevel

User = get_user_model()


def _create_geo_donor(
    *,
    email: str,
    alias: str,
    blood_group: str,
    lat: str,
    lon: str,
    division: Location,
    district: Location,
):
    user = User.objects.create_user(
        email=email,
        password="GridTestPassword!123",
        display_name=alias,
    )
    user.account_status = AccountStatus.ACTIVE
    user.email_verified_at = timezone.now()
    user.save(update_fields=["account_status", "email_verified_at", "updated_at"])
    profile = DonorProfile.objects.create(
        user=user,
        public_alias=alias,
        blood_group=blood_group,
        availability_status=AvailabilityStatus.AVAILABLE,
        visibility_enabled=True,
        profile_status=DonorProfileStatus.ACTIVE,
        division=division,
        district=district,
        donation_area_label="Mirpur-1, Dhaka",
        donation_area_latitude=Decimal(lat),
        donation_area_longitude=Decimal(lon),
        location_source=DonorAreaLocationSource.MAP_PIN,
        location_confirmed_at=timezone.now(),
    )
    for consent_type in (ConsentType.DONOR_DISCOVERY, ConsentType.DONOR_AREA_STORAGE):
        ConsentRecord.objects.create(
            user=user,
            consent_type=consent_type,
            granted=True,
            policy_version="2026.1",
            source=ConsentSource.WEB,
        )
    return profile


@pytest.mark.django_db(transaction=True)
def test_blood_group_selection_grid_filtering_keyboard_and_responsive(live_server):
    division = Location.objects.create(
        name_en="Synthetic division",
        level=LocationLevel.DIVISION,
        source_name="Synthetic test fixture",
        source_version="synthetic-v1",
        is_active=True,
    )
    district = Location.objects.create(
        name_en="Synthetic district",
        level=LocationLevel.DISTRICT,
        parent=division,
        source_name="Synthetic test fixture",
        source_version="synthetic-v1",
        is_active=True,
    )
    requester = User.objects.create_user(
        email="bg-grid-requester@example.test",
        password="GridTestPassword!123",
        display_name="Grid Requester",
    )
    requester.account_status = AccountStatus.ACTIVE
    requester.save(update_fields=["account_status", "updated_at"])

    _create_geo_donor(
        email="bg-bplus@example.test",
        alias="Donor B Plus",
        blood_group=BloodGroup.B_POSITIVE,
        lat="23.80420000",
        lon="90.36670000",
        division=division,
        district=district,
    )
    _create_geo_donor(
        email="bg-oneg@example.test",
        alias="Donor O Neg",
        blood_group=BloodGroup.O_NEGATIVE,
        lat="23.80500000",
        lon="90.36700000",
        division=division,
        district=district,
    )

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.set_default_timeout(8_000)

        page.goto(f"{live_server.url}{reverse('accounts:login')}")
        page.locator("input[name='username']").fill(requester.email)
        page.locator("input[name='password']").fill("GridTestPassword!123")
        page.get_by_role("button", name="Sign in").click()

        search_url = f"{live_server.url}{reverse('donors:search')}"
        page.goto(search_url)

        # 1. All 8 blood groups + "Any blood group" are visible without opening a dropdown.
        group = page.get_by_role("radiogroup", name="Blood group")
        expect(group).to_be_visible()
        expect(page.locator("form input[name='latitude']")).to_have_count(0)
        expect(page.locator("form input[name='longitude']")).to_have_count(0)
        expect(page.locator("form input[name='radius_km']")).to_have_count(0)
        for label_text in ("Any blood group", "A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"):
            expect(group.get_by_text(label_text, exact=True)).to_be_visible()

        # 2. Coordinate and radius searches fail closed without echoing the submitted values.
        expect(group.locator("input[value='']")).to_be_checked()
        page.goto(f"{search_url}?latitude=23.8042&longitude=90.3667&radius_km=10")
        expect(group.locator("input[value='']")).to_be_checked()
        expect(page.get_by_text("Nearby donor matching is unavailable", exact=False).first).to_be_visible()
        expect(page.get_by_text("Donor B Plus", exact=True)).to_be_hidden()
        expect(page.get_by_text("Donor O Neg", exact=True)).to_be_hidden()
        expect(page.locator("body")).not_to_contain_text("23.8042")
        expect(page.locator("body")).not_to_contain_text("90.3667")

        # 3. Administrative search returns both synthetic donors.
        page.goto(search_url)
        expect(page.get_by_text("Donor B Plus", exact=True)).to_be_visible()
        expect(page.get_by_text("Donor O Neg", exact=True)).to_be_visible()

        # 4. Select B+ and submit -> filters to B+ only & persists on reload.
        group.get_by_text("B+", exact=True).click()
        expect(group.locator("input[value='B+']")).to_be_checked()
        page.get_by_role("button", name="Search donors").click()
        expect(page).to_have_url(re.compile(r"blood_group=B%2B"))
        expect(page.get_by_text("Donor B Plus", exact=True)).to_be_visible()
        expect(page.get_by_text("Donor O Neg", exact=True)).to_be_hidden()

        page.reload()
        expect(group.locator("input[value='B+']")).to_be_checked()

        # 5. Switch from B+ to O- and submit -> filters to O- only.
        group.get_by_text("O-", exact=True).click()
        expect(group.locator("input[value='O-']")).to_be_checked()
        page.get_by_role("button", name="Search donors").click()
        expect(page.get_by_text("Donor O Neg", exact=True)).to_be_visible()
        expect(page.get_by_text("Donor B Plus", exact=True)).to_be_hidden()

        # 6. Location + radius are not submitted; coordinate-based results are rejected.
        page.goto(f"{search_url}?blood_group=B%2B&latitude=23.8042&longitude=90.3667&radius_km=10")
        expect(group.locator("input[value='B+']")).to_be_checked()
        expect(page.get_by_text("Nearby donor matching is unavailable", exact=False).first).to_be_visible()
        expect(page.get_by_text("Donor B Plus", exact=True)).to_be_hidden()
        expect(page.locator("body")).not_to_contain_text("23.8042")
        expect(page.locator("body")).not_to_contain_text("90.3667")

        # 7. "Any blood group" clears selection and shows both donors.
        group.get_by_text("Any blood group", exact=True).click()
        expect(group.locator("input[value='']")).to_be_checked()
        page.get_by_role("button", name="Search donors").click()
        expect(page.get_by_text("Donor B Plus", exact=True)).to_be_visible()
        expect(page.get_by_text("Donor O Neg", exact=True)).to_be_visible()

        # 8. Keyboard navigation works across radio group.
        any_radio = group.locator("input[value='']")
        any_radio.focus()
        page.keyboard.press("ArrowRight")
        expect(group.locator("input[value='A+']")).to_be_checked()

        # 9. Responsive layout across all 11 viewports without horizontal overflow.
        for w in (1920, 1440, 1366, 1280, 1024, 820, 768, 430, 390, 375, 320):
            page.set_viewport_size({"width": w, "height": 900})
            ov = page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
            assert not ov, f"Horizontal overflow at {w}px"

        browser.close()
