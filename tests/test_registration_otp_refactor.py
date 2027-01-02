from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AccountStatus, User, VerificationChallenge, VerificationPurpose
from apps.accounts.verification import (
    VerificationDeliveryError,
    get_verification_provider,
)

PASSWORD = "Strong-Registration-Password!2026"


def _register_payload(email="shrabon.test@gmail.com", **overrides):
    data = {
        "display_name": "Shrabon Test",
        "identifier_type": "email",
        "email": email,
        "password1": PASSWORD,
        "password2": PASSWORD,
        "accept_terms": "on",
        "accept_privacy": "on",
    }
    data.update(overrides)
    return data


@pytest.mark.django_db
def test_one_form_registration_auto_sends_otp_masks_email_and_clears_session(client):
    cache.clear()
    provider = get_verification_provider("EMAIL")
    provider.clear()

    # 1-4: Valid registration automatically sends OTP and redirects to /accounts/verify/
    res = client.post(reverse("accounts:register"), _register_payload())
    assert res.status_code == 302
    assert res.url == reverse("accounts:verify")
    assert len(provider.messages) == 1
    assert provider.messages[0].destination == "shrabon.test@gmail.com"
    otp_code = provider.messages[0].code

    # 14: Password is never stored in session
    session_dump = str(dict(client.session))
    assert PASSWORD not in session_dump

    # 3-4: Verify page displays masked email and requires no second email input
    verify_get = client.get(reverse("accounts:verify"))
    assert verify_get.status_code == 200
    html = verify_get.content.decode()
    assert "Verify your email address" in html
    assert "sh*****@gmail.com" in html
    assert 'type="hidden" name="identifier"' in html

    # 6: Incorrect OTP rejected
    bad_res = client.post(reverse("accounts:verify"), {"code": "000000" if otp_code != "000000" else "999999"})
    assert bad_res.status_code == 200
    assert "incorrect" in bad_res.content.decode().lower()

    # 5 & 15: Correct OTP activates account, authenticates session, and clears temporary verification keys
    ok_res = client.post(reverse("accounts:verify"), {"code": otp_code})
    assert ok_res.status_code == 302
    assert ok_res.url == reverse("home")
    user = User.objects.get(email="shrabon.test@gmail.com")
    assert str(client.session.get("_auth_user_id")) == str(user.pk)
    assert user.account_status == AccountStatus.ACTIVE
    assert user.email_verified_at is not None
    assert "verification_identifier" not in client.session
    assert "verification_code_only" not in client.session


@pytest.mark.django_db
def test_expired_and_max_attempts_otp_rejected_and_resend_limits_enforced(client):
    cache.clear()
    provider = get_verification_provider("EMAIL")
    provider.clear()

    client.post(reverse("accounts:register"), _register_payload("limits.test@gmail.com"))
    user = User.objects.get(email="limits.test@gmail.com")
    challenge = VerificationChallenge.objects.get(user=user, purpose=VerificationPurpose.ACCOUNT)

    # 9: Resend cooldown enforced (60s) immediately after sending
    resend_cooldown = client.post(reverse("accounts:verification_resend"), follow=True)
    assert "wait" in resend_cooldown.content.decode().lower()

    # 7: Expired OTP rejected with clear message
    VerificationChallenge.objects.filter(pk=challenge.pk).update(
        created_at=timezone.now() - timedelta(minutes=15),
        expires_at=timezone.now() - timedelta(minutes=1),
    )
    exp_res = client.post(reverse("accounts:verify"), {"code": provider.messages[-1].code})
    assert exp_res.status_code == 200
    assert "expired" in exp_res.content.decode().lower()

    # Advance past cooldown and resend -> succeeds
    VerificationChallenge.objects.filter(user=user).update(
        created_at=timezone.now() - timedelta(seconds=65)
    )
    resend_ok = client.post(reverse("accounts:verification_resend"))
    assert resend_ok.status_code == 302
    new_code = provider.messages[-1].code
    wrong_code = "111111" if new_code != "111111" else "222222"

    # 8: Maximum 5 failed attempts enforced
    for _ in range(5):
        client.post(reverse("accounts:verify"), {"code": wrong_code})
    locked_res = client.post(reverse("accounts:verify"), {"code": new_code})
    assert locked_res.status_code == 200
    user.refresh_from_db()
    assert user.account_status == AccountStatus.PENDING


@pytest.mark.django_db
def test_duplicate_verified_account_and_pending_resume_and_change_email(client):
    cache.clear()
    provider = get_verification_provider("EMAIL")
    provider.clear()

    # 11: Already verified account redirects to login without duplicate user
    active = User.objects.create_user(
        email="verified.user@gmail.com",
        display_name="Verified",
        password=PASSWORD,
    )
    active.account_status = AccountStatus.ACTIVE
    active.email_verified_at = timezone.now()
    active.save()
    dup_res = client.post(reverse("accounts:register"), _register_payload("verified.user@gmail.com"))
    assert dup_res.status_code == 302
    assert dup_res.url == reverse("accounts:login")
    assert User.objects.filter(email="verified.user@gmail.com").count() == 1

    # 12: Existing unverified pending registration resumes verification safely
    pending = User.objects.create_user(
        email="pending.user@gmail.com",
        display_name="Pending",
        password=PASSWORD,
    )
    resume_res = client.post(reverse("accounts:register"), _register_payload("pending.user@gmail.com"))
    assert resume_res.status_code == 302
    assert resume_res.url == reverse("accounts:verify")
    assert User.objects.filter(email="pending.user@gmail.com").count() == 1

    # Change email invalidates pending challenge and returns to /accounts/register/
    chg_res = client.post(reverse("accounts:verification_change_email"))
    assert chg_res.status_code == 302
    assert chg_res.url == reverse("accounts:register")
    assert "verification_identifier" not in client.session
    assert not VerificationChallenge.objects.filter(
        user=pending, consumed_at__isnull=True
    ).exists()


@pytest.mark.django_db
def test_email_delivery_failure_is_handled_without_claiming_success(client):
    cache.clear()
    with patch(
        "apps.accounts.views.issue_challenge",
        side_effect=VerificationDeliveryError("SMTP unreachable"),
    ):
        res = client.post(reverse("accounts:register"), _register_payload("fail.mail@gmail.com"))
    assert res.status_code == 200
    assert "could not send the verification code" in res.content.decode().lower()
    assert not User.objects.filter(email="fail.mail@gmail.com").exists()
