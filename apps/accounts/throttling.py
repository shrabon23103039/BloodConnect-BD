"""Small cache-backed fixed-window throttles for sensitive account forms."""

from functools import wraps
import hmac
from hashlib import sha256

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse, JsonResponse
from django.utils.html import format_html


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
                remote_address = request.META.get("REMOTE_ADDR", "unknown")
                digest = hmac.new(
                    settings.SECRET_KEY.encode("utf-8"),
                    remote_address.encode("utf-8"),
                    sha256,
                ).hexdigest()
                cache_key = f"accounts:throttle:{scope}:{digest}"
                if not cache.add(cache_key, 1, timeout=effective_window):
                    try:
                        count = cache.incr(cache_key)
                    except ValueError:
                        cache.add(cache_key, 1, timeout=effective_window)
                        count = 1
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
