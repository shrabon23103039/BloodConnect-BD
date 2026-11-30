import http.client
import json
import logging
import os
import subprocess
import sys
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives, send_mail
from django.test import override_settings
from django.urls import reverse
import pytest

from apps.accounts.email_backends import BrevoAPIEmailBackend, BrevoEmailDeliveryError
from apps.accounts.models import AccountStatus, VerificationPurpose
from apps.accounts.verification import (
    VerificationChannel,
    VerificationDeliveryError,
    VerificationUnavailable,
    get_verification_provider,
    issue_challenge,
)


def _mock_https_response(status=201, body=b'{"messageId":"<msg@brevo>"}'):
    conn = MagicMock()
    response = MagicMock()
    response.status = status
    response.read.return_value = body
    conn.getresponse.return_value = response
    return conn


@override_settings(
    EMAIL_BACKEND="apps.accounts.email_backends.BrevoAPIEmailBackend",
    BREVO_API_KEY="synthetic-brevo-key",
    BREVO_API_URL="https://api.brevo.com/v3/smtp/email",
    DEFAULT_FROM_EMAIL="BloodConnect BD <noreply@example.test>",
    EMAIL_TIMEOUT=10,
)
def test_brevo_backend_sends_expected_sender_recipient_and_content():
    conn = _mock_https_response(status=201)
    with patch("apps.accounts.email_backends.http.client.HTTPSConnection", return_value=conn) as conn_cls:
        message = EmailMultiAlternatives(
            subject="Test Subject",
            body="Plain text body",
            from_email="BloodConnect BD <noreply@example.test>",
            to=["Recipient User <recipient@example.test>"],
        )
        message.attach_alternative("<p>HTML body</p>", "text/html")
        sent = message.send(fail_silently=False)

    assert sent == 1
    conn_cls.assert_called_once_with("api.brevo.com", 443, timeout=10)
    conn.request.assert_called_once()
    method, path = conn.request.call_args[0][:2]
    kwargs = conn.request.call_args[1]
    assert method == "POST"
    assert path == "/v3/smtp/email"
    assert kwargs["headers"]["api-key"] == "synthetic-brevo-key"
    assert kwargs["headers"]["content-type"] == "application/json"

    payload = json.loads(kwargs["body"].decode("utf-8"))
    assert payload["sender"] == {"email": "noreply@example.test", "name": "BloodConnect BD"}
    assert payload["to"] == [{"email": "recipient@example.test", "name": "Recipient User"}]
    assert payload["subject"] == "Test Subject"
    assert payload["textContent"] == "Plain text body"
    assert payload["htmlContent"] == "<p>HTML body</p>"
    conn.close.assert_called_once()


def test_brevo_backend_rejects_unauthorized_api_key_without_logging_secret(caplog):
    conn = _mock_https_response(status=401, body=b'{"message":"Key not found"}')
    secret_key = "xkeysib-sensitive-synthetic-secret"
    backend = BrevoAPIEmailBackend(
        fail_silently=False,
        api_key=secret_key,
        api_url="https://api.brevo.com/v3/smtp/email",
        timeout=10,
    )
    msg = EmailMultiAlternatives(
        subject="Secret Reset",
        body="Sensitive reset token",
        from_email="noreply@example.test",
        to=["user@example.test"],
    )
    with (
        caplog.at_level(logging.WARNING, logger="bloodconnect.email"),
        patch("apps.accounts.email_backends.http.client.HTTPSConnection", return_value=conn),
    ):
        with pytest.raises(BrevoEmailDeliveryError, match="HTTP 401"):
            backend.send_messages([msg])

    assert secret_key not in caplog.text
    assert "Sensitive reset token" not in caplog.text
    assert "user@example.test" not in caplog.text
    assert "Key not found" not in caplog.text
    conn.close.assert_called_once()


@pytest.mark.parametrize(
    "exc",
    [TimeoutError("timed out"), OSError("network unreachable"), http.client.HTTPException("bad response")],
)
def test_brevo_backend_handles_timeout_and_network_failures(exc):
    conn = MagicMock()
    conn.request.side_effect = exc
    backend = BrevoAPIEmailBackend(
        fail_silently=False,
        api_key="synthetic-brevo-key",
        timeout=5,
    )
    msg = EmailMultiAlternatives(
        subject="Test",
        body="Body",
        from_email="noreply@example.test",
        to=["user@example.test"],
    )
    with patch("apps.accounts.email_backends.http.client.HTTPSConnection", return_value=conn):
        with pytest.raises(BrevoEmailDeliveryError, match="network failure"):
            backend.send_messages([msg])
    conn.close.assert_called_once()


def test_brevo_backend_fails_closed_when_api_key_missing():
    backend = BrevoAPIEmailBackend(fail_silently=False, api_key="")
    msg = EmailMultiAlternatives(
        subject="Test",
        body="Body",
        from_email="noreply@example.test",
        to=["user@example.test"],
    )
    with pytest.raises(BrevoEmailDeliveryError, match="not configured"):
        backend.send_messages([msg])


@override_settings(
    EMAIL_BACKEND="apps.accounts.email_backends.BrevoAPIEmailBackend",
    BREVO_API_KEY="",
    DEFAULT_FROM_EMAIL="noreply@example.test",
    ALLOW_MOCK_VERIFICATION=False,
)
def test_verification_provider_fails_closed_when_brevo_key_missing():
    with pytest.raises(VerificationUnavailable):
        get_verification_provider(VerificationChannel.EMAIL)


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.dummy.EmailBackend",
    DEFAULT_FROM_EMAIL="noreply@example.test",
    ALLOW_MOCK_VERIFICATION=False,
)
def test_verification_provider_never_uses_dummy_backend_as_email_provider():
    with pytest.raises(VerificationUnavailable):
        get_verification_provider(VerificationChannel.EMAIL)


@pytest.mark.django_db
@override_settings(
    EMAIL_BACKEND="apps.accounts.email_backends.BrevoAPIEmailBackend",
    BREVO_API_KEY="synthetic-brevo-key",
    BREVO_API_URL="https://api.brevo.com/v3/smtp/email",
    DEFAULT_FROM_EMAIL="BloodConnect BD <noreply@example.test>",
    ALLOW_MOCK_VERIFICATION=False,
)
def test_verification_challenge_delivers_via_brevo_api():
    user = get_user_model().objects.create_user(
        email="verify-brevo@example.test",
        password="Synthetic-Password!947",
        display_name="Brevo Verify",
    )
    conn = _mock_https_response(status=201)
    with patch("apps.accounts.email_backends.http.client.HTTPSConnection", return_value=conn):
        challenge = issue_challenge(user, VerificationPurpose.ACCOUNT)

    assert challenge.consumed_at is None
    payload = json.loads(conn.request.call_args[1]["body"].decode("utf-8"))
    assert payload["sender"] == {"email": "noreply@example.test", "name": "BloodConnect BD"}
    assert payload["to"] == [{"email": "verify-brevo@example.test"}]
    assert "verification code" in payload["subject"].lower()


@pytest.mark.django_db
@override_settings(
    EMAIL_BACKEND="apps.accounts.email_backends.BrevoAPIEmailBackend",
    BREVO_API_KEY="synthetic-brevo-key",
    BREVO_API_URL="https://api.brevo.com/v3/smtp/email",
    DEFAULT_FROM_EMAIL="noreply@example.test",
    ALLOW_MOCK_VERIFICATION=False,
)
def test_verification_challenge_invalidated_when_brevo_delivery_fails(caplog):
    user = get_user_model().objects.create_user(
        email="verify-fail@example.test",
        password="Synthetic-Password!947",
        display_name="Brevo Fail",
    )
    conn = _mock_https_response(status=503)
    with (
        caplog.at_level(logging.WARNING),
        patch("apps.accounts.email_backends.http.client.HTTPSConnection", return_value=conn),
    ):
        with pytest.raises(VerificationDeliveryError):
            issue_challenge(user, VerificationPurpose.ACCOUNT)

    challenge = user.verification_challenges.get()
    assert challenge.consumed_at is not None
    assert "synthetic-brevo-key" not in caplog.text


@pytest.mark.django_db
@override_settings(
    EMAIL_BACKEND="apps.accounts.email_backends.BrevoAPIEmailBackend",
    BREVO_API_KEY="synthetic-brevo-key",
    BREVO_API_URL="https://api.brevo.com/v3/smtp/email",
    DEFAULT_FROM_EMAIL="BloodConnect BD <noreply@example.test>",
    ALLOW_MOCK_VERIFICATION=False,
)
def test_password_reset_integration_delivers_via_brevo_api(client):
    user = get_user_model().objects.create_user(
        email="reset-brevo@example.test",
        password="Synthetic-Password!947",
        display_name="Brevo Reset",
    )
    user.account_status = AccountStatus.ACTIVE
    user.email_verified_at = user.created_at
    user.save(update_fields=["account_status", "email_verified_at", "updated_at"])

    conn = _mock_https_response(status=201)
    with patch("apps.accounts.email_backends.http.client.HTTPSConnection", return_value=conn):
        response = client.post(
            reverse("accounts:password_reset"),
            {"email": "reset-brevo@example.test"},
        )

    assert response.status_code == 302
    assert response.url == reverse("accounts:password_reset_done")
    payload = json.loads(conn.request.call_args[1]["body"].decode("utf-8"))
    assert payload["sender"] == {"email": "noreply@example.test", "name": "BloodConnect BD"}
    assert payload["to"] == [{"email": "reset-brevo@example.test"}]
    assert "reset" in payload["textContent"].lower()


def test_free_staging_selects_brevo_api_and_fails_closed_without_credentials():
    base_env = os.environ.copy()
    base_env.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.free_staging",
            "DJANGO_SECRET_KEY": "synthetic-free-staging-secret",
            "DJANGO_ALLOWED_HOSTS": "staging.example.test",
            "DJANGO_CSRF_TRUSTED_ORIGINS": "https://staging.example.test",
            "DATABASE_URL": "postgresql://user:pass@db.example.test:5432/bcbd?sslmode=require",
            "REDIS_URL": "rediss://default:pass@redis.example.test:6379/0",
            "EMAIL_PROVIDER": "brevo_api",
            "BREVO_API_KEY": "synthetic-brevo-key",
            "DEFAULT_FROM_EMAIL": "noreply@example.test",
        }
    )
    ok_result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import django; django.setup(); from django.conf import settings; "
            "assert settings.EMAIL_BACKEND == 'apps.accounts.email_backends.BrevoAPIEmailBackend'; "
            "assert settings.DEFAULT_FROM_EMAIL == 'noreply@example.test'",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=base_env,
    )
    assert ok_result.returncode == 0, ok_result.stderr

    missing_key_env = dict(base_env, BREVO_API_KEY="")
    fail_result = subprocess.run(
        [sys.executable, "-c", "import django; django.setup()"],
        check=False,
        capture_output=True,
        text=True,
        env=missing_key_env,
    )
    assert fail_result.returncode != 0
    assert "BREVO_API_KEY" in fail_result.stderr


def test_development_preserves_smtp_when_email_provider_unset():
    environment = os.environ.copy()
    environment.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.development",
            "DATABASE_URL": "postgresql://test:test@db:5432/bloodconnect",
            "EMAIL_PROVIDER": "",
            "EMAIL_BACKEND": "",
            "EMAIL_HOST": "smtp-relay.brevo.com",
            "EMAIL_PORT": "587",
            "EMAIL_USE_TLS": "true",
            "EMAIL_USE_SSL": "false",
            "EMAIL_HOST_USER": "synthetic-smtp-user",
            "EMAIL_HOST_PASSWORD": "synthetic-smtp-key",
            "DEFAULT_FROM_EMAIL": "verified@example.test",
        }
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import django; django.setup(); from django.conf import settings; "
            "assert settings.EMAIL_BACKEND == 'django.core.mail.backends.smtp.EmailBackend'",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )
    assert result.returncode == 0, result.stderr


def test_brevo_backend_logs_sanitized_accepted_and_classified_failure_events(caplog):
    from config.logging import JsonFormatter

    formatter = JsonFormatter()
    conn_ok = _mock_https_response(status=201, body=b'{"messageId":"<123@brevo.test>"}')
    backend = BrevoAPIEmailBackend(
        fail_silently=False,
        api_key="xkeysib-synthetic-secret-value",
        api_url="https://api.brevo.com/v3/smtp/email",
        timeout=10,
    )
    msg = EmailMultiAlternatives(
        subject="Verification code",
        body="Your code is 654321",
        from_email="noreply@example.test",
        to=["user@example.test"],
    )
    with (
        caplog.at_level(logging.INFO, logger="bloodconnect.email"),
        patch("apps.accounts.email_backends.http.client.HTTPSConnection", return_value=conn_ok),
    ):
        assert backend.send_messages([msg]) == 1

    accepted_logs = [
        json.loads(formatter.format(r))
        for r in caplog.records
        if getattr(r, "event", "") == "brevo_email_accepted"
    ]
    assert accepted_logs[0]["status_code"] == 201
    assert accepted_logs[0]["has_message_id"] is True
    assert "654321" not in json.dumps(accepted_logs[0])
    assert "user@example.test" not in json.dumps(accepted_logs[0])

    for status_code, expected_category in (
        (401, "authentication_failed"),
        (400, "sender_or_payload_rejected"),
        (429, "rate_limited"),
        (503, "provider_unavailable"),
    ):
        caplog.clear()
        conn_err = _mock_https_response(status=status_code, body=b'{"message":"detail"}')
        with (
            caplog.at_level(logging.WARNING, logger="bloodconnect.email"),
            patch("apps.accounts.email_backends.http.client.HTTPSConnection", return_value=conn_err),
        ):
            with pytest.raises(BrevoEmailDeliveryError):
                backend.send_messages([msg])
        failed_logs = [
            json.loads(formatter.format(r))
            for r in caplog.records
            if getattr(r, "event", "") == "brevo_email_delivery_failed"
        ]
        assert failed_logs[0]["status_code"] == status_code
        assert failed_logs[0]["error_category"] == expected_category
        assert "xkeysib-synthetic-secret-value" not in json.dumps(failed_logs[0])
