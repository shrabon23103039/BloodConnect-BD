import os
import subprocess
import sys

import pytest
from django.conf import settings


def test_test_profile_isolated_and_debug_disabled():
    assert settings.DEBUG is False
    assert settings.PASSWORD_RESET_REQUEST_THROTTLE_LIMIT == 10
    assert settings.PASSWORD_RESET_REQUEST_THROTTLE_WINDOW_SECONDS == 3600
    assert settings.SECRET_KEY
    assert settings.PASSWORD_HASHERS == ["django.contrib.auth.hashers.MD5PasswordHasher"]
    assert "django.middleware.csrf.CsrfViewMiddleware" in settings.MIDDLEWARE


def test_development_selects_smtp_only_when_full_configuration_is_present():
    environment = os.environ.copy()
    environment.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.development",
            "DATABASE_URL": "postgresql://test:test@db:5432/bloodconnect",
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
            "assert settings.EMAIL_BACKEND == 'django.core.mail.backends.smtp.EmailBackend'; "
            "assert settings.ALLOW_MOCK_VERIFICATION",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )
    assert result.returncode == 0, result.stderr


def test_development_keeps_mock_backend_when_smtp_configuration_is_incomplete():
    environment = os.environ.copy()
    environment.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.development",
            "DATABASE_URL": "postgresql://test:test@db:5432/bloodconnect",
            "EMAIL_BACKEND": "",
            "EMAIL_HOST": "smtp-relay.brevo.com",
            "EMAIL_HOST_USER": "",
            "EMAIL_HOST_PASSWORD": "",
            "DEFAULT_FROM_EMAIL": "",
        }
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import django; django.setup(); from django.conf import settings; "
            "assert settings.EMAIL_BACKEND == 'django.core.mail.backends.locmem.EmailBackend'",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )
    assert result.returncode == 0, result.stderr


def test_development_throttle_overrides_are_large_and_production_does_not_load_them():
    development_environment = os.environ.copy()
    development_environment.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.development",
            "DJANGO_DEBUG": "true",
            "DATABASE_URL": "postgresql://test:test@db:5432/bloodconnect",
            "EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend",
        }
    )
    development_result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import django; django.setup(); from django.conf import settings; "
            "assert settings.DEBUG; "
            "assert len(settings.DEVELOPMENT_THROTTLE_OVERRIDES) == 16; "
            "assert all(v == (1000, 3600) for v in settings.DEVELOPMENT_THROTTLE_OVERRIDES.values()); "
            "assert settings.PASSWORD_RESET_REQUEST_THROTTLE_LIMIT == 20; "
            "assert settings.PASSWORD_RESET_REQUEST_THROTTLE_WINDOW_SECONDS == 3600; "
            "assert settings.DEVELOPMENT_VERIFICATION_SEND_COOLDOWN_SECONDS == 0; "
            "assert settings.DEVELOPMENT_VERIFICATION_MAX_SENDS_PER_HOUR == 1000; "
            "assert len(settings.ACCOUNT_RATE_LIMITS) == 12; "
            "assert all(v.startswith('1000/h') for v in settings.ACCOUNT_RATE_LIMITS.values())",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=development_environment,
    )
    assert development_result.returncode == 0, development_result.stderr

    debug_disabled_environment = os.environ.copy()
    debug_disabled_environment.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.development",
            "DJANGO_DEBUG": "false",
            "DATABASE_URL": "postgresql://test:test@db:5432/bloodconnect",
            "EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend",
        }
    )
    debug_disabled_result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import django; django.setup(); from django.conf import settings; "
            "assert settings.DEBUG is False; "
            "assert settings.PASSWORD_RESET_REQUEST_THROTTLE_LIMIT == 10; "
            "assert 'password-reset' not in settings.DEVELOPMENT_THROTTLE_OVERRIDES",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=debug_disabled_environment,
    )
    assert debug_disabled_result.returncode == 0, debug_disabled_result.stderr

    production_environment = os.environ.copy()
    production_environment.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.production",
            "DJANGO_SECRET_KEY": "synthetic-test-only-secret-value",
            "DJANGO_ALLOWED_HOSTS": "bloodconnect.example.test",
            "DJANGO_CSRF_TRUSTED_ORIGINS": "https://bloodconnect.example.test",
            "DATABASE_URL": "postgresql://test:test@db:5432/bloodconnect?sslmode=require",
            "DATABASE_SSLMODE": "require",
            "REDIS_URL": "rediss://cache:6379/0",
            "BLOODCONNECT_PROCESS_ROLE": "worker",
        }
    )
    production_result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import django; django.setup(); from django.conf import settings; "
            "assert settings.DEBUG is False; "
            "assert not hasattr(settings, 'DEVELOPMENT_THROTTLE_OVERRIDES'); "
            "assert not hasattr(settings, 'DEVELOPMENT_VERIFICATION_MAX_SENDS_PER_HOUR'); "
            "from allauth.account import app_settings; "
            "assert app_settings.RATE_LIMITS['signup'] == '20/m/ip'; "
            "assert app_settings.RATE_LIMITS['login_failed'] == '10/m/ip,5/300s/key'; "
            "assert settings.REGISTRATION_THROTTLE_LIMIT == 5; "
            "assert settings.PASSWORD_RESET_REQUEST_THROTTLE_LIMIT == 10; "
            "assert settings.PASSWORD_RESET_REQUEST_THROTTLE_WINDOW_SECONDS == 3600",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=production_environment,
    )
    assert production_result.returncode == 0, production_result.stderr


def test_production_profile_fails_closed_without_required_environment():
    environment = os.environ.copy()
    for name in (
        "DJANGO_SECRET_KEY",
        "DJANGO_ALLOWED_HOSTS",
        "DJANGO_CSRF_TRUSTED_ORIGINS",
    ):
        environment.pop(name, None)
    environment["DJANGO_SETTINGS_MODULE"] = "config.settings.production"

    result = subprocess.run(
        [sys.executable, "-c", "import django; django.setup()"],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )

    assert result.returncode != 0
    assert "DJANGO_SECRET_KEY must be set in production." in result.stderr


def test_production_profile_accepts_synthetic_secure_environment():
    environment = os.environ.copy()
    environment.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.production",
            "DJANGO_SECRET_KEY": "synthetic-test-only-secret-value",
            "DJANGO_ALLOWED_HOSTS": "bloodconnect.example.test",
            "DJANGO_CSRF_TRUSTED_ORIGINS": "https://bloodconnect.example.test",
            "DATABASE_URL": "postgresql://test:test@db:5432/bloodconnect?sslmode=require",
            "EMAIL_HOST": "smtp.example.test",
            "EMAIL_HOST_USER": "synthetic-user",
            "EMAIL_HOST_PASSWORD": "synthetic-password",
            "DEFAULT_FROM_EMAIL": "verification@example.test",
            "EMAIL_USE_TLS": "true",
            "REDIS_URL": "rediss://cache:6379/0",
            "DATABASE_SSLMODE": "require",
            "BLOODCONNECT_PROCESS_ROLE": "web",
        }
    )

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import django; django.setup(); from django.conf import settings; "
            "assert settings.DEBUG is False; "
            "assert settings.DATABASES['default']['ENGINE'] == 'django.db.backends.postgresql'; "
            "assert settings.SESSION_COOKIE_SECURE; "
            "assert settings.CACHES['default']['LOCATION'] == 'rediss://cache:6379/0'; "
            "assert settings.CELERY_BROKER_URL == 'rediss://cache:6379/1'; "
            "assert settings.CELERY_RESULT_BACKEND is None; "
            "assert settings.CELERY_TASK_ACKS_LATE; "
            "assert settings.NOTIFICATION_DELIVERY_MODE == 'disabled'",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )

    assert result.returncode == 0, result.stderr


def test_production_profile_rejects_plaintext_smtp():
    environment = os.environ.copy()
    environment.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.production",
            "DJANGO_SECRET_KEY": "synthetic-test-only-secret-value",
            "DJANGO_ALLOWED_HOSTS": "bloodconnect.example.test",
            "DJANGO_CSRF_TRUSTED_ORIGINS": "https://bloodconnect.example.test",
            "DATABASE_URL": "postgresql://test:test@db:5432/bloodconnect?sslmode=require",
            "EMAIL_HOST": "smtp.example.test",
            "EMAIL_HOST_USER": "synthetic-user",
            "EMAIL_HOST_PASSWORD": "synthetic-password",
            "DEFAULT_FROM_EMAIL": "verification@example.test",
            "EMAIL_USE_TLS": "false",
            "EMAIL_USE_SSL": "false",
            "REDIS_URL": "rediss://cache:6379/0",
        }
    )

    result = subprocess.run(
        [sys.executable, "-c", "import django; django.setup()"],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )

    assert result.returncode != 0
    assert "Production SMTP must use TLS or SSL." in result.stderr


def test_production_worker_profile_does_not_require_web_smtp_credentials():
    environment = os.environ.copy()
    for name in ("EMAIL_HOST", "EMAIL_HOST_USER", "EMAIL_HOST_PASSWORD"):
        environment.pop(name, None)
    environment.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.production",
            "DJANGO_SECRET_KEY": "synthetic-test-only-secret-value",
            "DJANGO_ALLOWED_HOSTS": "bloodconnect.example.test",
            "DJANGO_CSRF_TRUSTED_ORIGINS": "https://bloodconnect.example.test",
            "DATABASE_URL": "postgresql://test:test@db:5432/bloodconnect",
            "DATABASE_SSLMODE": "require",
            "REDIS_URL": "rediss://cache:6379/0",
            "BLOODCONNECT_PROCESS_ROLE": "worker",
        }
    )

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import django; django.setup(); from django.conf import settings; "
            "assert settings.PROCESS_ROLE == 'worker'; "
            "assert settings.DATABASES['default']['OPTIONS']['sslmode'] == 'require'",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )

    assert result.returncode == 0, result.stderr


def test_production_profile_rejects_plaintext_redis():
    environment = os.environ.copy()
    environment.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.production",
            "DJANGO_SECRET_KEY": "synthetic-test-only-secret-value",
            "DJANGO_ALLOWED_HOSTS": "bloodconnect.example.test",
            "DJANGO_CSRF_TRUSTED_ORIGINS": "https://bloodconnect.example.test",
            "DATABASE_URL": "postgresql://test:test@db:5432/bloodconnect?sslmode=require",
            "DATABASE_SSLMODE": "require",
            "REDIS_URL": "redis://cache:6379/0",
            "BLOODCONNECT_PROCESS_ROLE": "worker",
        }
    )

    result = subprocess.run(
        [sys.executable, "-c", "import django; django.setup()"],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )

    assert result.returncode != 0
    assert "Production REDIS_URL must use rediss://." in result.stderr


def test_production_profile_rejects_database_tls_disabled():
    environment = os.environ.copy()
    environment.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.production",
            "DJANGO_SECRET_KEY": "synthetic-test-only-secret-value",
            "DJANGO_ALLOWED_HOSTS": "bloodconnect.example.test",
            "DJANGO_CSRF_TRUSTED_ORIGINS": "https://bloodconnect.example.test",
            "DATABASE_URL": "postgresql://test:test@db:5432/bloodconnect?sslmode=disable",
            "DATABASE_SSLMODE": "require",
            "EMAIL_HOST": "smtp.example.test",
            "EMAIL_HOST_USER": "synthetic-user",
            "EMAIL_HOST_PASSWORD": "synthetic-password",
            "EMAIL_USE_TLS": "true",
            "REDIS_URL": "rediss://cache:6379/0",
        }
    )

    result = subprocess.run(
        [sys.executable, "-c", "import django; django.setup()"],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )

    assert result.returncode != 0
    assert "Production DATABASE_URL must require PostgreSQL TLS" in result.stderr


def test_database_url_configures_postgres_without_leaking_credentials():
    from config.database import database_config_from_url

    config = database_config_from_url(
        "postgresql://bloodconnect:synthetic%40pass@db:5433/bloodconnect?sslmode=require&connect_timeout=5"
    )["default"]

    assert config["ENGINE"] == "django.db.backends.postgresql"
    assert config["NAME"] == "bloodconnect"
    assert config["PASSWORD"] == "synthetic@pass"
    assert config["HOST"] == "db"
    assert config["PORT"] == "5433"
    assert config["OPTIONS"] == {"sslmode": "require", "connect_timeout": "5"}


def test_database_url_rejects_non_postgres_and_unsupported_options():
    import pytest
    from django.core.exceptions import ImproperlyConfigured

    from config.database import database_config_from_url

    with pytest.raises(ImproperlyConfigured, match="valid PostgreSQL URL"):
        database_config_from_url("sqlite:///db.sqlite3")
    with pytest.raises(ImproperlyConfigured, match="valid PostgreSQL URL"):
        database_config_from_url(
            "postgresql://test:supersecret@db/bloodconnect?options=-csearch_path=public"
        )


def test_database_url_errors_do_not_echo_credentials():
    import pytest
    from django.core.exceptions import ImproperlyConfigured

    from config.database import database_config_from_url

    with pytest.raises(ImproperlyConfigured) as error:
        database_config_from_url(
            "postgresql://test:supersecret@db/bloodconnect?options=-csearch_path=public"
        )
    assert "supersecret" not in str(error.value)


def test_redis_database_urls_validate_and_separate_consumers():
    import pytest
    from django.core.exceptions import ImproperlyConfigured

    from config.redis import redis_database_url

    assert redis_database_url("rediss://user:secret@cache.example.test:6380/0?ssl_cert_reqs=required", 0) == (
        "rediss://user:secret@cache.example.test:6380/0?ssl_cert_reqs=required"
    )
    assert redis_database_url("redis://cache:6379/0", 1) == "redis://cache:6379/1"
    with pytest.raises(ImproperlyConfigured, match="Production REDIS_URL must use rediss"):
        redis_database_url("redis://cache:6379/0", 1, require_tls=True)
    assert redis_database_url(
        "rediss://cache.example.test:6380/0", 1, require_tls=True
    ) == "rediss://cache.example.test:6380/1"
    with pytest.raises(ImproperlyConfigured) as error:
        redis_database_url("postgresql://user:secret@db/name", 0)
    assert "secret" not in str(error.value)


def test_test_profile_uses_isolated_database():
    assert settings.DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3"
    assert settings.DATABASES["default"]["NAME"].startswith("file:memorydb_default")


def test_free_staging_profile_allows_missing_smtp_and_disables_celery():
    environment = os.environ.copy()
    for name in (
        "EMAIL_HOST",
        "EMAIL_HOST_USER",
        "EMAIL_HOST_PASSWORD",
        "DEFAULT_FROM_EMAIL",
    ):
        environment.pop(name, None)
    environment.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.free_staging",
            "DJANGO_SECRET_KEY": "synthetic-test-only-secret-value",
            "DJANGO_ALLOWED_HOSTS": "bloodconnect-free.onrender.com",
            "DJANGO_CSRF_TRUSTED_ORIGINS": "https://bloodconnect-free.onrender.com",
            "DATABASE_URL": "postgresql://test:test@ep-pooler.example.neon.tech:5432/neondb?sslmode=require&channel_binding=require",
            "REDIS_URL": "rediss://default:token@upstash.example.test:6379",
            "DATABASE_SSLMODE": "require",
        }
    )

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import django; django.setup(); from django.conf import settings; "
            "assert settings.DEBUG is False; "
            "assert settings.ALLOW_MOCK_VERIFICATION is False; "
            "assert settings.SECURE_SSL_REDIRECT is True; "
            "assert settings.SESSION_COOKIE_SECURE is True; "
            "assert settings.CSRF_COOKIE_SECURE is True; "
            "assert settings.CACHES['default']['LOCATION'].startswith('rediss://'); "
            "assert settings.CELERY_BROKER_URL == ''; "
            "assert settings.EMAIL_BACKEND == 'django.core.mail.backends.dummy.EmailBackend'; "
            "assert settings.DATABASES['default']['OPTIONS']['channel_binding'] == 'require'",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )

    assert result.returncode == 0, result.stderr


def test_production_profile_allows_disabling_celery_for_free_tier():
    environment = os.environ.copy()
    environment.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.production",
            "DJANGO_SECRET_KEY": "synthetic-test-only-secret-value",
            "DJANGO_ALLOWED_HOSTS": "bloodconnect-free.onrender.com",
            "DJANGO_CSRF_TRUSTED_ORIGINS": "https://bloodconnect-free.onrender.com",
            "DATABASE_URL": "postgresql://test:test@ep-pooler.example.neon.tech:5432/neondb?sslmode=require&channel_binding=require",
            "EMAIL_HOST": "smtp.example.test",
            "EMAIL_HOST_USER": "synthetic-user",
            "EMAIL_HOST_PASSWORD": "synthetic-password",
            "DEFAULT_FROM_EMAIL": "verification@example.test",
            "EMAIL_USE_TLS": "true",
            "REDIS_URL": "rediss://default:token@upstash.example.test:6379",
            "DATABASE_SSLMODE": "require",
            "BLOODCONNECT_PROCESS_ROLE": "web",
            "BLOODCONNECT_CELERY_ENABLED": "false",
        }
    )

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import django; django.setup(); from django.conf import settings; "
            "assert settings.DEBUG is False; "
            "assert settings.ALLOW_MOCK_VERIFICATION is False; "
            "assert settings.CACHES['default']['LOCATION'].startswith('rediss://'); "
            "assert settings.CELERY_BROKER_URL == ''; "
            "assert settings.DATABASES['default']['OPTIONS']['channel_binding'] == 'require'",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )

    assert result.returncode == 0, result.stderr


def test_database_url_accepts_neon_channel_binding_and_rejects_invalid():
    import pytest
    from django.core.exceptions import ImproperlyConfigured

    from config.database import database_config_from_url

    parsed = database_config_from_url(
        "postgresql://test:test@ep-example.neon.tech:5432/neondb?sslmode=require&channel_binding=require"
    )
    assert parsed["default"]["OPTIONS"]["sslmode"] == "require"
    assert parsed["default"]["OPTIONS"]["channel_binding"] == "require"

    with pytest.raises(ImproperlyConfigured, match="valid PostgreSQL URL"):
        database_config_from_url(
            "postgresql://test:test@ep-example.neon.tech:5432/neondb?sslmode=require&channel_binding=bogus"
        )


@pytest.mark.django_db
def test_in_app_notification_persists_when_celery_disabled_and_dummy_email_fails_closed(
    client,
):
    from unittest.mock import patch
    from django.contrib.auth import get_user_model
    from django.test import override_settings
    from django.urls import reverse
    from apps.accounts.models import AccountStatus
    from apps.notifications.models import Notification, NotificationChannel, NotificationType
    from apps.notifications.services import notify_contact_event

    user = get_user_model().objects.create_user(
        email="free-staging-check@example.test",
        password="Synthetic-Free-Staging!947",
        display_name="Free Staging Check",
    )
    user.account_status = AccountStatus.ACTIVE
    user.save(update_fields=["account_status", "updated_at"])

    with (
        override_settings(CELERY_BROKER_URL="", NOTIFICATION_DELIVERY_MODE="disabled"),
        patch("apps.notifications.tasks.process_notification.apply_async") as apply_async_mock,
    ):
        notification = notify_contact_event(
            recipient=user,
            notification_type=NotificationType.CONTACT_REQUEST_RECEIVED,
            contact_request_id="00000000-0000-0000-0000-000000000001",
        )
        apply_async_mock.assert_not_called()
        assert Notification.objects.filter(
            pk=notification.pk,
            recipient=user,
            channel=NotificationChannel.IN_APP,
        ).exists()

    with override_settings(
        EMAIL_BACKEND="django.core.mail.backends.dummy.EmailBackend",
        DEFAULT_FROM_EMAIL="",
        ALLOW_MOCK_VERIFICATION=False,
    ):
        reg_resp = client.post(
            reverse("accounts:register"),
            {
                "display_name": "Unavailable Test",
                "identifier_type": "email",
                "email": "unavailable-test@example.test",
                "password1": "Synthetic-Free-Staging!947",
                "password2": "Synthetic-Free-Staging!947",
                "accept_terms": "on",
                "accept_privacy": "on",
            },
        )
        assert reg_resp.status_code == 503

        reset_resp = client.post(
            reverse("accounts:password_reset"),
            {"email": "free-staging-check@example.test"},
        )
        assert reset_resp.status_code == 503
        assert b"Email delivery is not configured in this environment" in reset_resp.content


def test_collectstatic_manifest_includes_bootstrap_css(tmp_path):
    environment = os.environ.copy()
    environment.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.base",
            "DJANGO_SECRET_KEY": "synthetic-collectstatic-check",
        }
    )
    script = (
        "import json, django; "
        "django.setup(); "
        "from django.conf import settings; "
        "from django.core.management import call_command; "
        "from django.contrib.staticfiles.storage import staticfiles_storage; "
        f"settings.STATIC_ROOT = r'{tmp_path}'; "
        "call_command('collectstatic', '--noinput', verbosity=0); "
        f"manifest = json.load(open(r'{tmp_path}/staticfiles.json')); "
        "assert 'vendor/bootstrap/bootstrap.min.css' in manifest['paths']; "
        "resolved = staticfiles_storage.url('vendor/bootstrap/bootstrap.min.css'); "
        "assert 'bootstrap.min.' in resolved"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )
    assert result.returncode == 0, result.stderr


def test_server_error_template_renders_without_static_manifest(rf, tmp_path):
    from django.test import override_settings
    from config.views import server_error

    request = rf.get("/boom/")
    with override_settings(
        STATIC_ROOT=str(tmp_path / "missing_staticfiles"),
        STORAGES={
            "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
            "staticfiles": {
                "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
            },
        },
    ):
        response = server_error(request)

    assert response.status_code == 500
    assert b"Something went wrong" in response.content
    assert b"/static/" not in response.content


def test_google_maps_browser_key_supported_in_development_and_free_staging_without_debug():
    dev_env = os.environ.copy()
    dev_env.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.development",
            "DATABASE_URL": "postgresql://test:test@db:5432/bloodconnect",
            "GOOGLE_MAPS_BROWSER_API_KEY": "synthetic-browser-key-dev",
        }
    )
    dev_res = subprocess.run(
        [
            sys.executable,
            "-c",
            "import django; django.setup(); from django.conf import settings; "
            "assert settings.GOOGLE_MAPS_BROWSER_API_KEY == 'synthetic-browser-key-dev'",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=dev_env,
    )
    assert dev_res.returncode == 0, dev_res.stderr

    staging_env = os.environ.copy()
    staging_env.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.free_staging",
            "DJANGO_SECRET_KEY": "synthetic-free-staging-secret",
            "DJANGO_ALLOWED_HOSTS": "staging.example.test",
            "DJANGO_CSRF_TRUSTED_ORIGINS": "https://staging.example.test",
            "DATABASE_URL": "postgresql://user:pass@db.example.test:5432/bcbd?sslmode=require",
            "REDIS_URL": "rediss://default:pass@redis.example.test:6379/0",
            "GOOGLE_MAPS_BROWSER_API_KEY": "synthetic-browser-key-staging",
        }
    )
    staging_res = subprocess.run(
        [
            sys.executable,
            "-c",
            "import django; django.setup(); from django.conf import settings; "
            "assert settings.DEBUG is False; "
            "assert settings.GOOGLE_MAPS_BROWSER_API_KEY == 'synthetic-browser-key-staging'",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=staging_env,
    )
    assert staging_res.returncode == 0, staging_res.stderr

    absent_env = dict(staging_env, GOOGLE_MAPS_BROWSER_API_KEY="")
    absent_res = subprocess.run(
        [
            sys.executable,
            "-c",
            "import django; django.setup(); from django.conf import settings; "
            "assert settings.GOOGLE_MAPS_BROWSER_API_KEY == ''",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=absent_env,
    )
    assert absent_res.returncode == 0, absent_res.stderr


@pytest.mark.django_db
def test_donor_search_passes_google_maps_key_when_configured_even_with_debug_false(client):
    from django.test import override_settings
    from django.urls import reverse
    from apps.accounts.models import AccountStatus, User

    user = User.objects.create_user(
        email="maps-settings@example.test",
        display_name="Maps Settings User",
        password="StrongPassword123!",
    )
    user.account_status = AccountStatus.ACTIVE
    user.save(update_fields=["account_status"])

    with override_settings(DEBUG=False, GOOGLE_MAPS_BROWSER_API_KEY=""):
        search_resp = client.get(reverse("donors:search"))
        assert search_resp.status_code == 200
        assert b"data-google-maps-api-key" not in search_resp.content

        client.force_login(user)
        empty_resp = client.get(reverse("donors:profile"))
        assert empty_resp.status_code == 200
        assert b'data-google-maps-api-key=""' in empty_resp.content

    with override_settings(DEBUG=False, GOOGLE_MAPS_BROWSER_API_KEY="synthetic-staging-maps-key"):
        enabled_resp = client.get(reverse("donors:profile"))
        assert enabled_resp.status_code == 200
        assert b'data-google-maps-api-key="synthetic-staging-maps-key"' in enabled_resp.content


def test_free_staging_uses_redis_db_0_for_channel_layer():
    environment = os.environ.copy()
    environment.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.free_staging",
            "DJANGO_SECRET_KEY": "synthetic-free-staging-secret",
            "DJANGO_ALLOWED_HOSTS": "staging.example.test",
            "DJANGO_CSRF_TRUSTED_ORIGINS": "https://staging.example.test",
            "DATABASE_URL": "postgresql://user:pass@db.example.test:5432/bcbd?sslmode=require",
            "REDIS_URL": "rediss://default:pass@upstash.example.test:6379",
        }
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import django; django.setup(); from django.conf import settings; "
            "cfg = settings.CHANNEL_LAYERS['default']['CONFIG']; "
            "assert cfg['hosts'] == ['rediss://default:pass@upstash.example.test:6379/0']; "
            "assert cfg['prefix'] == 'asgi:'",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )
    assert result.returncode == 0, result.stderr

