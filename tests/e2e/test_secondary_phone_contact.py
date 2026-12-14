import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import expect, sync_playwright

from apps.accounts.models import AccountStatus
from apps.accounts.verification import mock_verification_provider
from apps.donors.models import BloodGroup
from apps.governance.models import ConsentType, current_consent_state


PHONE = "+8801700000092"
PASSWORD = "Synthetic-Secondary-Phone!392"
VIEWPORTS = (360, 390, 768, 1366)


@pytest.mark.django_db(transaction=True)
@override_settings(ALLOW_MOCK_VERIFICATION=True)
def test_secondary_phone_verification_and_profile_contact_controls(live_server):
    cache.clear()
    mock_verification_provider.clear()
    user = get_user_model().objects.create_user(
        email="secondary-phone-browser@example.test",
        password=PASSWORD,
        display_name="Synthetic Secondary Phone Browser",
    )
    user.account_status = AccountStatus.ACTIVE
    user.email_verified_at = timezone.now()
    user.save(update_fields=["account_status", "email_verified_at", "updated_at"])

    page_errors = []
    console_errors = []
    failed_requests = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1366, "height": 900})
        page.set_default_timeout(8_000)
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.on(
            "console",
            lambda message: console_errors.append(message.text)
            if message.type == "error"
            else None,
        )
        page.on("requestfailed", lambda request: failed_requests.append(request.url.split("?")[0]))

        page.goto(f"{live_server.url}{reverse('accounts:login')}")
        page.locator("input[name='username']").fill(user.email)
        page.locator("input[name='password']").fill(PASSWORD)
        page.get_by_role("button", name="Sign in").click()
        assert page.url.endswith(reverse("home"))

        profile_url = reverse("donors:profile")
        page.goto(f"{live_server.url}{profile_url}")

        phone_input = page.locator("[data-role='inline-phone-input']")
        expect(phone_input).to_be_visible()
        expect(page.get_by_text("You can create, pause, or deactivate your donor profile without phone verification.")).to_be_visible()

        # Enter phone and trigger inline OTP without navigating away.
        phone_input.fill("01700000092")
        page.locator("[data-role='send-phone-code']").click()
        otp_panel = page.locator("[data-role='phone-otp-panel']")
        expect(otp_panel).to_be_visible()
        assert page.url.endswith(profile_url)

        for width in VIEWPORTS:
            page.set_viewport_size({"width": width, "height": 900})
            assert page.evaluate(
                "document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1"
            ), f"Donor profile with inline OTP overflows at {width}px"

        code = mock_verification_provider.messages[-1].code
        # Invalid OTP shows inline error without navigating away.
        page.locator("[data-role='inline-phone-code']").fill("000000")
        page.locator("[data-role='verify-phone-code']").click()
        expect(page.locator("[data-role='phone-otp-error']")).to_be_visible()
        assert page.url.endswith(profile_url)
        console_errors.clear()

        # Valid OTP verifies phone inline and persists across refresh.
        page.locator("[data-role='inline-phone-code']").fill(code)
        page.locator("[data-role='verify-phone-code']").click()

        expect(page.locator("[data-role='phone-verified-panel']")).to_be_visible()
        expect(page.locator("[data-role='phone-verified-display']")).to_have_text("+880********92")
        expect(page.locator("[data-role='phone-verified-badge']")).to_have_text("Verified")
        assert page.url.endswith(profile_url)

        # Verification enables a separate, optional phone-sharing consent.
        expect(page.get_by_text("Phone sharing requires a current grant in Privacy settings")).to_be_visible()

        page.reload()
        expect(page.locator("[data-role='phone-verified-panel']")).to_be_visible()
        expect(page.locator("[data-role='phone-verified-display']")).to_have_text("+880********92")
        expect(page.locator("[data-role='phone-verified-badge']")).to_have_text("Verified")
        expect(page.get_by_text("Phone sharing requires a current grant in Privacy settings")).to_be_visible()

        # Last donation date is visible without opening Additional details.
        date_input = page.locator("input[name='last_donation_date']")
        never_donated = page.locator("input[name='never_donated_before']")
        expect(date_input).to_be_visible()
        expect(never_donated).to_be_visible()

        # Entering a date then checking "I haven't donated before" clears the date; entering a date unchecks it.
        date_input.fill("2026-01-15")
        never_donated.check()
        expect(date_input).to_have_value("")
        date_input.fill("2026-01-15")
        expect(never_donated).not_to_be_checked()

        # Missing blood group shows accessible validation error.
        page.get_by_role("button", name="Save donor profile").click()
        expect(page.locator(".profile-form-errors")).to_be_visible()

        # Save profile with no donation history; saving does not grant phone-sharing consent.
        never_donated.check()
        expect(date_input).to_have_value("")
        page.locator("select[name='blood_group']").select_option(BloodGroup.O_POSITIVE)
        page.get_by_role("button", name="Save donor profile").click()
        expect(page.get_by_text("Your donor profile has been saved", exact=False)).to_be_visible()

        privacy_url = reverse("governance:privacy_settings")
        page.goto(f"{live_server.url}{privacy_url}")
        phone_consent = page.locator("input[name='phone_share_after_accept']")
        expect(phone_consent).to_be_visible()
        expect(phone_consent).not_to_be_checked()
        phone_consent.check()
        page.get_by_role("button", name="Save privacy choices").click()
        expect(page.locator("input[name='phone_share_after_accept']")).to_be_checked()
        page.locator("input[name='phone_share_after_accept']").uncheck()
        page.get_by_role("button", name="Save privacy choices").click()
        expect(page.locator("input[name='phone_share_after_accept']")).not_to_be_checked()

        # Edit existing profile and save with a donation date.
        page.goto(f"{live_server.url}{profile_url}")
        page.locator("input[name='public_alias']").fill("Updated Donor Name")
        page.locator("input[name='last_donation_date']").fill("2026-01-15")
        expect(page.locator("input[name='never_donated_before']")).not_to_be_checked()
        page.get_by_role("button", name="Save donor profile").click()
        expect(page.get_by_text("Your donor profile has been saved", exact=False)).to_be_visible()
        expect(page.locator("input[name='last_donation_date']")).to_have_value("2026-01-15")
        expect(page.locator("input[name='public_alias']")).to_have_value("Updated Donor Name")

        for width in VIEWPORTS:
            page.set_viewport_size({"width": width, "height": 900})
            assert page.evaluate(
                "document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1"
            ), f"Donor profile overflows at {width}px"

        assert PHONE not in page.content()
        assert not page_errors, page_errors
        assert not console_errors, console_errors
        assert not failed_requests, failed_requests
        browser.close()
    user.refresh_from_db()
    assert user.phone_verified_at is not None
    cache.clear()
