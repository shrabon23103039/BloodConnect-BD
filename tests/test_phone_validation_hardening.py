"""Tests for Bangladesh-first phone normalization, validation, and frontend UX."""

import pytest
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright

from apps.accounts.forms import (
    PhoneResetCodeForm,
    PhoneResetIdentifierForm,
    RegistrationForm,
    SecondaryPhoneForm,
    VerificationIdentifierForm,
)
from apps.accounts.models import AccountStatus, User
from apps.accounts.phone_contacts import PhoneContactUnavailable, prepare_secondary_phone
from apps.accounts.phone_numbers import (
    allow_synthetic_bd_test_phones,
    format_bangladesh_national,
    normalize_and_validate_phone,
)


@pytest.mark.parametrize(
    "raw_input,expected",
    [
        ("01712345678", "+8801712345678"),
        ("8801712345678", "+8801712345678"),
        ("+8801712345678", "+8801712345678"),
        ("008801712345678", "+8801712345678"),
        ("01712-345 678", "+8801712345678"),
        ("(+880) 1712-345.678", "+8801712345678"),
        ("০১৭১২৩৪৫৬৭৮", "+8801712345678"),
    ],
)
def test_bangladesh_formats_normalize_to_e164(raw_input, expected):
    assert normalize_and_validate_phone(raw_input) == expected
    assert format_bangladesh_national(expected) == "01712345678"


def test_empty_input_returns_none():
    assert normalize_and_validate_phone("") is None
    assert normalize_and_validate_phone("   ") is None
    assert normalize_and_validate_phone(None) is None


@pytest.mark.parametrize(
    "bad_input",
    [
        "0171234567",          # too short (10 digits)
        "017123456789",        # too long (12 digits)
        "+880171234567",       # too short after +880
        "+88017123456789",     # too long after +880
        "01012345678",         # invalid prefix 010
        "01112345678",         # invalid prefix 011
        "01212345678",         # invalid prefix 012
        "+880212345678",       # non-mobile BD prefix
        "+8808801712345678",   # double country code
        "8808801712345678",    # double country code without +
        "+880+8801712345678",  # double +880
        "+88001712345678",     # extra leading 0 after +880
        "01712abc678",         # alphabetic
        "not-a-phone",         # alphabetic
    ],
)
def test_invalid_bangladesh_inputs_raise_validation_error(bad_input):
    with pytest.raises(ValidationError):
        normalize_and_validate_phone(bad_input)


def test_foreign_e164_handling():
    assert normalize_and_validate_phone("+12025550101") == "+12025550101"
    with pytest.raises(ValidationError):
        normalize_and_validate_phone("+12025550101", country="BD_ONLY", allow_international=False)


def test_fixed_line_e164_is_identity_only_not_a_mobile_verification_contact():
    phone = "+880212345678"
    forms = (
        (RegistrationForm, {"phone_e164": phone}, "phone_e164"),
        (VerificationIdentifierForm, {"identifier": phone}, "identifier"),
        (PhoneResetIdentifierForm, {"phone_e164": phone}, "phone_e164"),
        (PhoneResetCodeForm, {"phone_e164": phone, "code": "123456"}, "phone_e164"),
        (SecondaryPhoneForm, {"phone_e164": phone}, "phone_e164"),
    )
    for form_class, data, field_name in forms:
        form = form_class(data=data)
        assert not form.is_valid()
        assert field_name in form.errors


def test_synthetic_bd_test_phone_context_restrictions():
    with pytest.raises(ValidationError):
        normalize_and_validate_phone("+8801000000001")

    with override_settings(DEBUG=False):
        with pytest.raises(RuntimeError):
            with allow_synthetic_bd_test_phones():
                pass

    with override_settings(DEBUG=True):
        with allow_synthetic_bd_test_phones():
            assert normalize_and_validate_phone("+8801000000001") == "+8801000000001"
        with pytest.raises(ValidationError):
            normalize_and_validate_phone("+8801000000001")


@pytest.mark.django_db
def test_registration_and_secondary_phone_enforce_normalized_uniqueness():
    existing = User.objects.create_user(
        phone_e164="01712345678",
        display_name="Existing BD User",
        password="StrongPassword!123",
    )
    assert existing.phone_e164 == "+8801712345678"

    reg_form = RegistrationForm(
        data={
            "display_name": "Duplicate Phone User",
            "identifier_type": "phone",
            "phone_e164": "00880 1712-345678",
            "password1": "StrongPassword!123",
            "password2": "StrongPassword!123",
            "accept_terms": True,
            "accept_privacy": True,
        }
    )
    assert reg_form.is_valid()
    assert reg_form.cleaned_data["phone_e164"] == "+8801712345678"
    duplicate = User(
        phone_e164=reg_form.cleaned_data["phone_e164"],
        display_name="Duplicate Phone User",
    )
    with pytest.raises(ValidationError):
        duplicate.full_clean()

    sec_form = SecondaryPhoneForm(data={"phone_e164": "01812-345678"})
    assert sec_form.is_valid()
    assert sec_form.cleaned_data["phone_e164"] == "+8801812345678"


@pytest.mark.django_db
def test_prepare_secondary_phone_normalizes_and_clears_previous_unverified_phone():
    user = User.objects.create_user(
        email="phone-change-test@example.com",
        display_name="Phone Change Test",
        password="StrongPassword!123",
    )
    user.account_status = AccountStatus.ACTIVE
    user.email_verified_at = user.created_at
    user.save(update_fields=["account_status", "email_verified_at"])

    updated = prepare_secondary_phone(user=user, phone_e164="01812-345 678")
    assert updated.phone_e164 == "+8801812345678"
    assert updated.phone_verified_at is None

    other = User.objects.create_user(
        email="other-phone-owner@example.com",
        display_name="Other Owner",
        password="StrongPassword!123",
    )
    other.account_status = AccountStatus.ACTIVE
    other.email_verified_at = other.created_at
    other.save(update_fields=["account_status", "email_verified_at"])
    with pytest.raises(PhoneContactUnavailable):
        prepare_secondary_phone(user=other, phone_e164="+8801812345678")


@pytest.mark.django_db(transaction=True)
def test_bangladesh_first_phone_input_frontend_ux(live_server):
    cache.clear()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.goto(f"{live_server.url}{reverse('accounts:register')}")

        page.locator('label.registration-mode__option:has-text("Phone")').click()
        prefix = page.locator(".bd-phone-input__prefix")
        expect(prefix).to_be_visible()
        expect(prefix).to_contain_text("+880")

        phone_input = page.locator('input[name="phone_e164"]')
        expect(phone_input).to_have_attribute("placeholder", "01XXXXXXXXX")

        phone_input.fill("+880 1712-345678")
        phone_input.blur()
        expect(phone_input).to_have_value("01712345678")
        feedback = page.locator("[data-bd-phone-feedback]")
        expect(feedback).to_contain_text("+8801712345678")

        phone_input.fill("01212345678")
        phone_input.blur()
        expect(feedback).to_contain_text("013")

        browser.close()
