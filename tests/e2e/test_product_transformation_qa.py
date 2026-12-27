from pathlib import Path

import pytest
from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import sync_playwright

from apps.accounts.models import AccountStatus, User
from apps.accounts.permissions import AccountRole
from apps.donors.models import AvailabilityStatus, BloodGroup, DonorProfile, DonorProfileStatus
from apps.governance.models import ConsentSource, ConsentType, record_consent
from apps.locations.models import Location, LocationLevel
from apps.moderation.models import ReportReason, UserReport
from apps.organizations.models import Organization, OrganizationMember, OrganizationMemberRole, OrganizationType, OrganizationVerificationStatus

from tests.e2e.throttle_helpers import clear_login_throttle

SCREENSHOT_DIR = Path("docs/product/screenshots/review_2026-12-25_v2")
VIEWPORTS = [
    (360, 800),
    (390, 844),
    (430, 932),
    (768, 1024),
    (1024, 768),
    (1366, 768),
    (1440, 900),
    (1920, 1080),
]


def _make_user(email, name, *, superuser=False):
    user = User.objects.create_user(
        email=email,
        display_name=name,
        password="StrongPassword123!",
    )
    user.account_status = AccountStatus.ACTIVE
    user.email_verified_at = timezone.now()
    if superuser:
        user.is_staff = True
        user.is_superuser = True
    user.save()
    return user


@pytest.mark.django_db
def test_responsive_and_visual_qa_across_all_roles(live_server, client):
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)

    division = Location.objects.create(
        level=LocationLevel.DIVISION,
        name_en="Dhaka",
        is_active=True,
        source_name="Synthetic test fixture",
        source_version="synthetic-v1",
    )
    district = Location.objects.create(
        level=LocationLevel.DISTRICT,
        parent=division,
        name_en="Dhaka",
        is_active=True,
        source_name="Synthetic test fixture",
        source_version="synthetic-v1",
    )

    donor_user = _make_user("qa.donor@example.com", "QA Donor")
    record_consent(
        user=donor_user,
        consent_type=ConsentType.DONOR_DISCOVERY,
        policy_version="draft-1",
        granted=True,
        source=ConsentSource.WEB,
    )
    DonorProfile.objects.create(
        user=donor_user,
        public_alias="Dhaka QA Donor",
        blood_group=BloodGroup.O_POSITIVE,
        availability_status=AvailabilityStatus.AVAILABLE,
        profile_status=DonorProfileStatus.ACTIVE,
        visibility_enabled=True,
        division=division,
        district=district,
    )

    recipient_user = _make_user("qa.recipient@example.com", "QA Recipient")
    org_user = _make_user("qa.hospital@example.com", "QA Hospital Admin")
    org = Organization.objects.create(
        name="Dhaka Community Blood Bank",
        organization_type=OrganizationType.BLOOD_BANK,
        registration_number="DGHS-QA-001",
        division=division,
        district=district,
        address="Dhanmondi, Dhaka",
        verification_status=OrganizationVerificationStatus.VERIFIED,
        created_by=org_user,
    )
    OrganizationMember.objects.create(
        organization=org,
        user=org_user,
        member_role=OrganizationMemberRole.ADMIN,
        is_active=True,
    )
    org_group, _ = Group.objects.get_or_create(name=AccountRole.ORGANIZATION_USER)
    org_user.groups.add(org_group)

    volunteer_user = _make_user("qa.volunteer@example.com", "QA Volunteer")
    vol_group, _ = Group.objects.get_or_create(name=AccountRole.VOLUNTEER)
    volunteer_user.groups.add(vol_group)
    UserReport.objects.create(
        reporter=recipient_user,
        reported_user=donor_user,
        reason=ReportReason.OTHER,
        description="QA triage report",
        assigned_admin=volunteer_user,
    )

    superadmin = _make_user("qa.superadmin@example.com", "QA SuperAdmin", superuser=True)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context()
        page = context.new_page()

        def assert_no_overflow(label):
            overflow = page.evaluate(
                "() => document.documentElement.scrollWidth - window.innerWidth"
            )
            assert overflow <= 1, f"{label} overflowed horizontally by {overflow}px"

        # 1. Guest Landing & Donor Search across all 8 viewports
        for w, h in VIEWPORTS:
            page.set_viewport_size({"width": w, "height": h})
            page.goto(f"{live_server.url}/", wait_until="networkidle")
            assert_no_overflow(f"landing-{w}x{h}")
            if (w, h) in {(390, 844), (1440, 900)}:
                page.screenshot(path=str(SCREENSHOT_DIR / f"landing_{w}x{h}.png"), full_page=True)

            page.goto(f"{live_server.url}{reverse('donors:search')}", wait_until="networkidle")
            assert_no_overflow(f"search-{w}x{h}")
            if (w, h) in {(390, 844), (1440, 900)}:
                page.screenshot(path=str(SCREENSHOT_DIR / f"guest_search_{w}x{h}.png"), full_page=True)

        # 2. Login & Registration pages
        page.set_viewport_size({"width": 1440, "height": 900})
        page.goto(f"{live_server.url}{reverse('accounts:login')}", wait_until="networkidle")
        assert_no_overflow("login-1440")
        page.screenshot(path=str(SCREENSHOT_DIR / "login_1440x900.png"), full_page=True)

        page.goto(f"{live_server.url}{reverse('accounts:register')}", wait_until="networkidle")
        assert_no_overflow("register-1440")
        page.screenshot(path=str(SCREENSHOT_DIR / "register_1440x900.png"), full_page=True)

        def login_as(email):
            clear_login_throttle()
            page.goto(f"{live_server.url}{reverse('accounts:login')}", wait_until="networkidle")
            page.fill("input[name='username']", email)
            page.fill("input[name='password']", "StrongPassword123!")
            page.click("button[type='submit']")
            page.wait_for_load_state("networkidle")

        # 3. Donor Dashboard
        login_as("qa.donor@example.com")
        for w, h in [(390, 844), (1440, 900)]:
            page.set_viewport_size({"width": w, "height": h})
            page.goto(f"{live_server.url}/", wait_until="networkidle")
            assert_no_overflow(f"donor-dashboard-{w}")
            page.screenshot(path=str(SCREENSHOT_DIR / f"donor_dashboard_{w}x{h}.png"), full_page=True)

        # 4. Recipient Dashboard + Simplified Contact Composer
        context.clear_cookies()
        login_as("qa.recipient@example.com")
        page.set_viewport_size({"width": 1440, "height": 900})
        page.goto(f"{live_server.url}/", wait_until="networkidle")
        assert_no_overflow("recipient-dashboard-1440")
        page.screenshot(path=str(SCREENSHOT_DIR / "recipient_dashboard_1440x900.png"), full_page=True)

        # 5. Hospital / Blood Bank Dashboard
        context.clear_cookies()
        login_as("qa.hospital@example.com")
        page.goto(f"{live_server.url}{reverse('organizations:dashboard')}", wait_until="networkidle")
        assert_no_overflow("hospital-dashboard-1440")
        page.screenshot(path=str(SCREENSHOT_DIR / "hospital_dashboard_1440x900.png"), full_page=True)

        # 6. Volunteer Queue
        context.clear_cookies()
        login_as("qa.volunteer@example.com")
        page.goto(f"{live_server.url}{reverse('moderation:volunteer_queue')}", wait_until="networkidle")
        assert_no_overflow("volunteer-dashboard-1440")
        page.screenshot(path=str(SCREENSHOT_DIR / "volunteer_dashboard_1440x900.png"), full_page=True)

        # 7. Super Admin Console
        context.clear_cookies()
        login_as("qa.superadmin@example.com")
        page.goto(f"{live_server.url}{reverse('superadmin_console')}", wait_until="networkidle")
        assert_no_overflow("superadmin-console-1440")
        page.screenshot(path=str(SCREENSHOT_DIR / "superadmin_dashboard_1440x900.png"), full_page=True)

        browser.close()
