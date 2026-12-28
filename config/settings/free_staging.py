"""Fail-closed $0 free-tier staging settings (Render Free + Neon + Upstash)."""

import os

from django.core.exceptions import ImproperlyConfigured

from config.database import database_config_from_url
from config.redis import redis_database_url
from .base import *  # noqa: F403

DEBUG = False
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    raise RuntimeError("DJANGO_SECRET_KEY must be set in free staging.")

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "").split(",")
    if host.strip()
]
if not ALLOWED_HOSTS:
    raise RuntimeError("DJANGO_ALLOWED_HOSTS must contain at least one host in free staging.")

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]
if not CSRF_TRUSTED_ORIGINS:
    raise RuntimeError("DJANGO_CSRF_TRUSTED_ORIGINS must contain HTTPS origins in free staging.")
if any(not origin.startswith("https://") for origin in CSRF_TRUSTED_ORIGINS):
    raise RuntimeError("Free staging CSRF trusted origins must use HTTPS.")

DATABASE_URL = os.environ.get("DATABASE_URL", "")
if not DATABASE_URL:
    raise ImproperlyConfigured("DATABASE_URL must be set in free staging.")
DATABASES = database_config_from_url(DATABASE_URL)
database_sslmode = os.environ.get("DATABASE_SSLMODE", "require").strip().lower()
tls_sslmodes = {"require", "verify-ca", "verify-full"}
if database_sslmode not in tls_sslmodes:
    raise ImproperlyConfigured("DATABASE_SSLMODE must require PostgreSQL TLS.")
configured_sslmode = DATABASES["default"]["OPTIONS"].get("sslmode")
if configured_sslmode and configured_sslmode not in tls_sslmodes:
    raise ImproperlyConfigured("Free staging DATABASE_URL must require PostgreSQL TLS with sslmode.")
DATABASES["default"]["OPTIONS"].setdefault("sslmode", database_sslmode)

REDIS_URL = os.environ.get("REDIS_URL", "")
if not REDIS_URL:
    raise ImproperlyConfigured("REDIS_URL must be set in free staging.")
redis_database_url(REDIS_URL, 0, require_tls=True)

# Upstash Free provides a single Redis database (DB 0); use DB 0 with a dedicated
# channel-layer prefix rather than inheriting DB 2 from base settings.
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {
            "hosts": [redis_database_url(REDIS_URL, 0, require_tls=True)],
            "prefix": "asgi:",
        },
    }
}

# Render Free does not include a background worker or Beat scheduler.
# Disable Celery broker queueing so in-app notifications persist in PostgreSQL
# without accumulating unconsumed tasks in Upstash Redis.
CELERY_BROKER_URL = ""
NOTIFICATION_DELIVERY_MODE = "disabled"
ALLOW_MOCK_VERIFICATION = False

# Email behavior: allow explicit Brevo HTTPS API or SMTP, otherwise boot safely
# with DummyBackend and no mock OTP when outbound email is unconfigured.
if EMAIL_PROVIDER not in {"", "smtp", "brevo_api"}:  # noqa: F405
    raise ImproperlyConfigured("EMAIL_PROVIDER must be empty, 'smtp', or 'brevo_api'.")
if EMAIL_PROVIDER == "brevo_api":  # noqa: F405
    if not BREVO_API_KEY or not DEFAULT_FROM_EMAIL:  # noqa: F405
        raise ImproperlyConfigured(
            "BREVO_API_KEY and DEFAULT_FROM_EMAIL must be set when EMAIL_PROVIDER=brevo_api."
        )
    if not BREVO_API_URL.startswith("https://"):  # noqa: F405
        raise ImproperlyConfigured("BREVO_API_URL must use HTTPS.")
    EMAIL_BACKEND = "apps.accounts.email_backends.BrevoAPIEmailBackend"
else:
    if EMAIL_PROVIDER == "smtp" and not EMAIL_HOST:  # noqa: F405
        raise ImproperlyConfigured("EMAIL_HOST must be set when EMAIL_PROVIDER=smtp.")
    if EMAIL_HOST:  # noqa: F405
        if not EMAIL_HOST_USER or not EMAIL_HOST_PASSWORD or not DEFAULT_FROM_EMAIL:  # noqa: F405
            raise ImproperlyConfigured(
                "EMAIL_HOST_USER, EMAIL_HOST_PASSWORD and DEFAULT_FROM_EMAIL must be set when EMAIL_HOST is configured."
            )
        if EMAIL_USE_TLS == EMAIL_USE_SSL:  # noqa: F405
            raise ImproperlyConfigured("Configure SMTP with TLS or SSL, not both.")
    else:
        EMAIL_BACKEND = "django.core.mail.backends.dummy.EmailBackend"
        DEFAULT_FROM_EMAIL = ""

SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = True
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_HSTS_SECONDS = 31_536_000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
