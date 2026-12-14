"""Small cache-backed fixed-window throttles for sensitive account forms."""

from functools import wraps
import hmac
from hashlib import sha256
import ipaddress
import logging

from django.conf import settings
from django.core.cache import cache
from django.core.cache.backends.locmem import LocMemCache
from django.http import HttpResponse, JsonResponse
from django.utils.html import format_html

try:
    from redis.exceptions import RedisError
except ImportError:  # pragma: no cover - optional if redis client is absent
    RedisError = OSError

_CACHE_ERRORS = (OSError, RedisError)
_fallback_cache = LocMemCache(
    "bloodconnect-throttle-fallback",
    {"OPTIONS": {"MAX_ENTRIES": 10000}},
)

throttle_logger = logging.getLogger("bloodconnect.request")


def _increment_counter(backend, cache_key: str, window_seconds: int) -> int:
    if backend.add(cache_key, 1, timeout=window_seconds):
        return 1
    try:
        return backend.incr(cache_key)
    except ValueError:
        backend.add(cache_key, 1, timeout=window_seconds)
        return 1


def _ip_in_trusted_proxies(address: str, trusted_proxies) -> bool:
    try:
        ip_obj = ipaddress.ip_address(address)
    except ValueError:
        return False
    for entry in trusted_proxies:
        try:
            if ip_obj in ipaddress.ip_network(entry, strict=False):
                return True
        except ValueError:
            continue
    return False


def client_ip_from_address(remote_address: str, forwarded_for: str = "") -> str:
    """Return client IP, trusting forwarded hops only from configured proxies."""
    remote_address = (remote_address or "").strip()
    if not remote_address:
        return "unknown"

    trusted_proxies = getattr(settings, "TRUSTED_PROXY_IPS", ())
    if not trusted_proxies or not _ip_in_trusted_proxies(remote_address, trusted_proxies):
        return remote_address

    forwarded_for = (forwarded_for or "").strip()
    if not forwarded_for:
        return remote_address

    hops = [hop.strip() for hop in forwarded_for.split(",") if hop.strip()]
    for hop in reversed(hops):
        try:
            ipaddress.ip_address(hop)
        except ValueError:
            return remote_address
        if not _ip_in_trusted_proxies(hop, trusted_proxies):
            return hop
    return remote_address


def client_ip_from_request(request) -> str:
    """Return client IP, honoring X-Forwarded-For only when REMOTE_ADDR is a trusted proxy."""
    return client_ip_from_address(
        request.META.get("REMOTE_ADDR") or "",
        request.META.get("HTTP_X_FORWARDED_FOR") or "",
    )


def limited_by_ip(
    *, scope: str, limit: int, window_seconds: int, methods=None,
    api_response=False, limit_setting=None, window_setting=None,
    message="Too many attempts. Please wait before trying again.",
    accessible_response=False,
    include_retry_after=True,
):
    """Rate-limit requests by remote address without storing the address itself."""

    def decorate(view_func):
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            request = args[0] if hasattr(args[0], "META") else args[1]
            if methods is None or request.method.upper() in methods:
                effective_limit = (
                    getattr(settings, limit_setting, limit)
                    if limit_setting
                    else limit
                )
                effective_window = (
                    getattr(settings, window_setting, window_seconds)
                    if window_setting
                    else window_seconds
                )
                # This override map exists only in development.py. Requiring
                # DEBUG as well keeps local testing overrides inert in any
                # non-debug settings profile, including production.
                development_overrides = getattr(
                    settings, "DEVELOPMENT_THROTTLE_OVERRIDES", {}
                )
                if settings.DEBUG and scope in development_overrides:
                    effective_limit, effective_window = development_overrides[scope]
                remote_address = client_ip_from_request(request)
                digest = hmac.new(
                    settings.SECRET_KEY.encode("utf-8"),
                    remote_address.encode("utf-8"),
                    sha256,
                ).hexdigest()
                cache_key = f"accounts:throttle:{scope}:{digest}"
                try:
                    count = _increment_counter(cache, cache_key, effective_window)
                except _CACHE_ERRORS as error:
                    request_id = getattr(
                        getattr(request, "_request", request),
                        "request_id",
                        "",
                    )
                    throttle_logger.warning(
                        "Throttle cache unavailable",
                        extra={
                            "event": "throttle_cache_unavailable",
                            "request_id": request_id,
                            "error_type": type(error).__name__,
                        },
                    )
                    count = _increment_counter(_fallback_cache, cache_key, effective_window)

                if count > effective_limit:
                    if api_response:
                        request_id = getattr(
                            getattr(request, "_request", request),
                            "request_id",
                            "",
                        )
                        response = JsonResponse(
                            {
                                "error": {
                                    "code": "RATE_LIMITED",
                                    "message": "Too many requests. Please wait before trying again.",
                                    "request_id": request_id,
                                }
                            },
                            status=429,
                        )
                        if include_retry_after:
                            response["Retry-After"] = str(effective_window)
                        return response
                    if accessible_response:
                        content = format_html(
                            "<!doctype html><html lang='en'><head><title>"
                            "Too many requests</title></head><body><main>"
                            "<h1>Too many requests</h1>"
                            "<p role=\"alert\">{}</p></main></body></html>",
                            message,
                        )
                        response = HttpResponse(
                            content,
                            status=429,
                            content_type="text/html; charset=utf-8",
                        )
                    else:
                        response = HttpResponse(
                            message,
                            status=429,
                            content_type="text/plain; charset=utf-8",
                        )
                    if include_retry_after:
                        response["Retry-After"] = str(effective_window)
                    return response
            return view_func(*args, **kwargs)

        return wrapped

    return decorate
