"""Targeted cache-key reset helpers for isolated E2E browser tests."""

import hmac
from hashlib import sha256

from django.conf import settings
from django.core.cache import cache


def clear_login_throttle() -> None:
    """Clear only the login IP-throttle cache keys for local test addresses."""
    secret = settings.SECRET_KEY.encode("utf-8")
    for ip in ("127.0.0.1", "localhost", "::1", "unknown"):
        digest = hmac.new(secret, ip.encode("utf-8"), sha256).hexdigest()
        cache.delete(f"accounts:throttle:login:{digest}")
