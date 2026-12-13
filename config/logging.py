"""Privacy-preserving structured request log formatting."""

import json
import logging
import re
from datetime import datetime, timezone

_EVENTS = {
    "request_completed",
    "request_failed",
    "oauth_start_failed",
    "oauth_callback_failed",
    "google_verification_delivery_unavailable",
    "throttle_cache_unavailable",
    "brevo_email_accepted",
    "brevo_email_delivery_failed",
    "verification_delivery_failed",
    "password_reset_delivery_failed",
    "password_reset_delivery_result",
    "notification_retry",
    "notification_failed",
    "blood_requests_expired",
}
_ERROR_TYPE_EVENTS = {
    "oauth_start_failed",
    "oauth_callback_failed",
    "google_verification_delivery_unavailable",
    "throttle_cache_unavailable",
    "brevo_email_delivery_failed",
    "verification_delivery_failed",
    "password_reset_delivery_failed",
    "notification_retry",
    "notification_failed",
}
_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
_REQUEST_ID_RE = re.compile(r"[A-Za-z0-9_-]+")


class JsonFormatter(logging.Formatter):
    """Serialize an allowlist of operational fields; omit messages and tracebacks."""

    def format(self, record: logging.LogRecord) -> str:
        event = getattr(record, "event", "")
        method = getattr(record, "method", "")
        status_code = getattr(record, "status_code", 0)
        duration_ms = getattr(record, "duration_ms", 0)
        request_id = getattr(record, "request_id", "")
        if not request_id:
            record_request = getattr(record, "request", None)
            request_id = getattr(record_request, "request_id", "")
        error_type = getattr(record, "error_type", "")
        if not error_type and isinstance(record.exc_info, tuple) and record.exc_info[0] is not None:
            error_type = getattr(record.exc_info[0], "__name__", "")
        error_category = getattr(record, "error_category", "")
        has_message_id = getattr(record, "has_message_id", None)
        sanitized_error = getattr(record, "sanitized_error", "")
        message_count = getattr(record, "message_count", None)
        sent_count = getattr(record, "sent_count", None)
        send_attempted = getattr(record, "send_attempted", None)

        normalized_request_id = (
            request_id
            if isinstance(request_id, str)
            and len(request_id) <= 64
            and _REQUEST_ID_RE.fullmatch(request_id)
            else ""
        )
        normalized_event = event if isinstance(event, str) and event in _EVENTS else "application_event"
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": normalized_event,
            "request_id": normalized_request_id,
        }
        if method:
            payload["method"] = method if method in _METHODS else "OTHER"
        if isinstance(status_code, int) and 100 <= status_code <= 599:
            payload["status_code"] = status_code
        if isinstance(duration_ms, (int, float)) and 0 <= duration_ms < 86_400_000:
            payload["duration_ms"] = round(duration_ms, 2)
        if (
            (normalized_event in _ERROR_TYPE_EVENTS or record.name == "django.request")
            and isinstance(error_type, str)
            and error_type.isidentifier()
            and len(error_type) <= 80
        ):
            payload["error_type"] = error_type
        if (
            normalized_event == "brevo_email_delivery_failed"
            and isinstance(error_category, str)
            and error_category.isidentifier()
            and len(error_category) <= 40
        ):
            payload["error_category"] = error_category
        if normalized_event == "brevo_email_accepted" and isinstance(has_message_id, bool):
            payload["has_message_id"] = has_message_id
        if event == "password_reset_delivery_failed" and sanitized_error == "Password reset email delivery failed.":
            payload["sanitized_error"] = sanitized_error
        if event == "password_reset_delivery_failed":
            if isinstance(message_count, int) and 0 <= message_count <= 100:
                payload["message_count"] = message_count
            if isinstance(send_attempted, bool):
                payload["send_attempted"] = send_attempted
        if event == "password_reset_delivery_result":
            if isinstance(message_count, int) and 0 <= message_count <= 100:
                payload["message_count"] = message_count
            if isinstance(sent_count, int) and 0 <= sent_count <= 100:
                payload["sent_count"] = sent_count
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=True)


LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "privacy_json": {"()": "config.logging.JsonFormatter"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "privacy_json",
        },
    },
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        "bloodconnect.request": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "django.request": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
        "django.server": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "bloodconnect.password_reset": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "bloodconnect.oauth": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
        "bloodconnect.verification": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
        "bloodconnect.email": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
    },
}
