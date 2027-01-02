from datetime import timedelta
from decimal import Decimal
from urllib.parse import quote
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone


@pytest.fixture(autouse=True)
def _clear_throttle_cache(settings):
    settings.ALLOW_MOCK_VERIFICATION = True
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    mock_verification_provider.clear()
    cache.clear()
    yield
    mock_verification_provider.clear()
    cache.clear()

from apps.accounts.models import AccountStatus, User, VerificationPurpose
from apps.accounts.verification import mock_verification_provider
from apps.connections.models import ContactRequest
from apps.donors.models import (
    AvailabilityStatus,
    BloodGroup,
    DonorAreaLocationSource,
    DonorProfile,
    DonorProfileStatus,
)
from apps.governance.models import ConsentType, record_consent
from apps.locations.models import Location, LocationLevel


@pytest.fixture
def contactable_donor(db):
    div = Location.objects.create(
        name_en="Dhaka",
        level=LocationLevel.DIVISION,
        source_name="Synthetic Test",
        source_version="v1",
        is_active=True,
    )
    dist = Location.objects.create(
        name_en="Dhaka",
        level=LocationLevel.DISTRICT,
        parent=div,
        source_name="Synthetic Test",
        source_version="v1",
        is_active=True,
    )
    donor_user = User.objects.create_user(
        email="donor.continuity@example.test",
        display_name="Donor Continuity",
        password="Synthetic-Donor-Password!123",
    )
    donor_user.account_status = AccountStatus.ACTIVE
    donor_user.email_verified_at = timezone.now()
    donor_user.save(update_fields=["account_status", "email_verified_at", "updated_at"])

    profile = DonorProfile.objects.create(
        user=donor_user,
        blood_group=BloodGroup.O_POSITIVE,
        division=div,
        district=dist,
        donation_area_label="Gulshan 2, Dhaka 1212, Bangladesh",
        donation_area_latitude=Decimal("23.79475360"),
        donation_area_longitude=Decimal("90.41430850"),
        google_place_id="ChIJO1Q4uqfHVTcRLteW0krx1ZE",
        location_source=DonorAreaLocationSource.GOOGLE_PLACE,
        location_confirmed_at=timezone.now(),
        availability_status=AvailabilityStatus.AVAILABLE,
        visibility_enabled=True,
        profile_status=DonorProfileStatus.ACTIVE,
        public_alias="Dhaka Donor Continuity",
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


@pytest.mark.django_db
def test_guest_donor_contact_journey_auto_authenticates_and_restores_donor(
    client, contactable_donor
):
    provider = mock_verification_provider
    # 1. Guest searches donors and sees Contact donor link to register with next=/app/contact-requests/new/?donor=<id>
    search_res = client.get(reverse("donors:search"))
    assert search_res.status_code == 200
    contact_next = f"{reverse('connections:create')}?donor={contactable_donor.pk}"
    register_url = f"{reverse('accounts:register')}?next={reverse('connections:create')}%3Fdonor%3D{contactable_donor.pk}"
    login_url = f"{reverse('accounts:login')}?next={quote(contact_next)}"
    assert register_url in search_res.content.decode()
    assert "Contact donor" in search_res.content.decode()

    # 2. Register page preserves next on Sign in link, and Login page preserves next on Register link
    reg_get = client.get(register_url)
    assert reg_get.status_code == 200
    reg_body = reg_get.content.decode()
    assert f'name="next" value="{contact_next}"' in reg_body
    assert login_url in reg_body

    login_res = client.get(login_url)
    assert login_res.status_code == 200
    assert f"{reverse('accounts:register')}?next={quote(contact_next)}" in login_res.content.decode()

    # 3. Guest submits registration with preserved next

    # Record pre-auth session key to verify rotation after verification
    pre_session_key = client.session.session_key
    reg_post = client.post(
        reverse("accounts:register"),
        {
            "next": contact_next,
            "identifier_type": "email",
            "display_name": "Recipient Continuity",
            "email": "recipient.continuity@example.test",
            "password1": "Synthetic-Recipient-Pass!2026",
            "password2": "Synthetic-Recipient-Pass!2026",
            "accept_terms": "on",
            "accept_privacy": "on",
        },
    )
    assert reg_post.status_code == 302
    assert reg_post.url == reverse("accounts:verify")
    assert "_auth_user_id" not in client.session

    # 4. Complete OTP verification -> auto-authenticates, rotates session, and redirects to contact form
    otp_code = provider.messages[-1].code
    verify_res = client.post(reverse("accounts:verify"), {"code": otp_code})
    assert verify_res.status_code == 302
    assert verify_res.url == contact_next

    recipient = User.objects.get(email="recipient.continuity@example.test")
    assert recipient.account_status == AccountStatus.ACTIVE
    assert str(client.session.get("_auth_user_id")) == str(recipient.pk)
    assert client.session.session_key != pre_session_key

    # 5. Contact request form loads with selected donor & blood group pre-filled (no auto-submit)
    assert ContactRequest.objects.count() == 0
    contact_get = client.get(verify_res.url)
    assert contact_get.status_code == 200
    contact_body = contact_get.content.decode()
    assert "data-selected-donor-card" in contact_body
    assert "Dhaka Donor Continuity" in contact_body
    assert "Gulshan 2, Dhaka" in contact_body
    assert "donor.continuity@example.test" not in contact_body
    assert "ChIJO1Q4uqfHVTcRLteW0krx1ZE" not in contact_body
    form = contact_get.context["form"]
    assert form.initial["donor_profile"].pk == contactable_donor.pk
    assert form.initial["blood_group"] == BloodGroup.O_POSITIVE

    # 6. User explicitly submits the contact request and sees real Pending confirmation
    needed_by = (timezone.now() + timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M")
    contact_post = client.post(
        verify_res.url,
        {
            "donor_profile": str(contactable_donor.pk),
            "blood_group": BloodGroup.O_POSITIVE,
            "units_requested": "1",
            "required_at": needed_by,
            "urgency": "URGENT",
            "facility_name": "Dhaka Medical Center",
            "message": "Coordinating urgent blood need.",
        },
        follow=True,
    )
    assert contact_post.status_code == 200
    confirm_body = contact_post.content.decode()
    assert "Your contact request was sent to the donor." in confirm_body
    assert "Next step:" in confirm_body
    assert "Pending" in confirm_body
    cr = ContactRequest.objects.get(recipient=recipient, donor_profile=contactable_donor)
    assert cr.blood_request.blood_group == BloodGroup.O_POSITIVE


@pytest.mark.django_db
@pytest.mark.parametrize(
    "bad_next",
    [
        "https://evil.example/steal",
        "http://attacker.test/phish",
        "//evil.example/protocol-relative",
        "javascript:alert(1)",
    ],
)
def test_malicious_next_url_is_rejected_across_register_verify_and_oauth(client, bad_next):
    provider = mock_verification_provider
    reg_get = client.get(f"{reverse('accounts:register')}?next={quote(bad_next, safe='')}")
    assert bad_next not in reg_get.content.decode()
    assert "post_auth_next" not in client.session

    client.post(
        reverse("accounts:register"),
        {
            "next": bad_next,
            "identifier_type": "email",
            "display_name": "Safe Redirect User",
            "email": "safe.redirect@example.test",
            "password1": "Synthetic-Safe-Pass!2026",
            "password2": "Synthetic-Safe-Pass!2026",
            "accept_terms": "on",
            "accept_privacy": "on",
        },
    )
    otp_code = provider.messages[-1].code
    verify_res = client.post(reverse("accounts:verify"), {"code": otp_code})
    assert verify_res.status_code == 302
    assert verify_res.url == reverse("home")


@pytest.mark.django_db
@override_settings(
    GOOGLE_OAUTH_ENABLED=True,
    GOOGLE_OAUTH_CLIENT_ID="synthetic-client-id.apps.googleusercontent.com",
    GOOGLE_OAUTH_CLIENT_SECRET="synthetic-client-secret",
)
def test_google_oauth_start_preserves_safe_next_and_rejects_external(client, contactable_donor):
    contact_next = f"{reverse('connections:create')}?donor={contactable_donor.pk}"
    with patch("apps.accounts.views.oauth2_login", side_effect=lambda req: __import__("django.shortcuts").shortcuts.redirect("accounts:verify")):
        client.post(reverse("google_login"), {"next": contact_next})
    assert client.session.get("post_auth_next") == contact_next

    # External next does not overwrite or set post_auth_next
    s = client.session
    s.pop("post_auth_next", None)
    s.save()
    with patch("apps.accounts.views.oauth2_login", side_effect=lambda req: __import__("django.shortcuts").shortcuts.redirect("accounts:login")):
        client.post(reverse("google_login"), {"next": "https://evil.example/steal"})
    assert "post_auth_next" not in client.session


@pytest.mark.django_db
def test_unavailable_or_invalid_donor_shows_meaningful_warning(client, contactable_donor):
    recipient = User.objects.create_user(
        email="active.recipient@example.test",
        display_name="Active Recipient",
        password="Synthetic-Active-Password!2026",
    )
    recipient.account_status = AccountStatus.ACTIVE
    recipient.email_verified_at = timezone.now()
    recipient.save(update_fields=["account_status", "email_verified_at", "updated_at"])
    client.force_login(recipient)

    # Make donor unavailable before recipient loads the contact form
    contactable_donor.availability_status = AvailabilityStatus.UNAVAILABLE
    contactable_donor.save()

    res = client.get(f"{reverse('connections:create')}?donor={contactable_donor.pk}")
    assert res.status_code == 200
    body = res.content.decode()
    assert "no longer available or contactable" in body
    assert reverse("donors:search") in body

    # Invalid UUID also fails cleanly with the warning
    bad_res = client.get(f"{reverse('connections:create')}?donor=not-a-uuid")
    assert bad_res.status_code == 200
    assert "no longer available or contactable" in bad_res.content.decode()


@pytest.mark.django_db
def test_duplicate_direct_contact_request_is_prevented_and_never_shows_success(
    client, contactable_donor
):
    recipient = User.objects.create_user(
        email="dup.recipient@example.test",
        display_name="Duplicate Guard Recipient",
        password="Synthetic-Active-Password!2026",
    )
    recipient.account_status = AccountStatus.ACTIVE
    recipient.email_verified_at = timezone.now()
    recipient.save(update_fields=["account_status", "email_verified_at", "updated_at"])
    client.force_login(recipient)

    url = f"{reverse('connections:create')}?donor={contactable_donor.pk}"
    needed_by = (timezone.now() + timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M")
    payload = {
        "donor_profile": str(contactable_donor.pk),
        "blood_group": BloodGroup.O_POSITIVE,
        "units_requested": "1",
        "required_at": needed_by,
        "urgency": "NORMAL",
        "facility_name": "Dhaka Hospital",
        "message": "First request.",
    }
    first = client.post(url, payload, follow=True)
    assert first.status_code == 200
    assert "Your contact request was sent to the donor." in first.content.decode()
    assert ContactRequest.objects.filter(recipient=recipient, donor_profile=contactable_donor).count() == 1

    second = client.post(url, payload, follow=True)
    assert second.status_code == 200
    second_body = second.content.decode()
    assert "A contact request is already pending for this donor." in second_body
    assert "Your contact request was sent to the donor." not in second_body
    assert ContactRequest.objects.filter(recipient=recipient, donor_profile=contactable_donor).count() == 1


@pytest.mark.django_db
def test_authenticated_user_visiting_register_is_redirected_to_next_or_home(
    client, contactable_donor
):
    recipient = User.objects.create_user(
        email="signedin.recipient@example.test",
        display_name="Signed In Recipient",
        password="Synthetic-Active-Password!2026",
    )
    recipient.account_status = AccountStatus.ACTIVE
    recipient.email_verified_at = timezone.now()
    recipient.save(update_fields=["account_status", "email_verified_at", "updated_at"])
    client.force_login(recipient)

    contact_next = f"{reverse('connections:create')}?donor={contactable_donor.pk}"
    res = client.get(f"{reverse('accounts:register')}?next={quote(contact_next)}")
    assert res.status_code == 302
    assert res.url == contact_next

    home_res = client.get(reverse("accounts:register"))
    assert home_res.status_code == 302
    assert home_res.url == reverse("home")
