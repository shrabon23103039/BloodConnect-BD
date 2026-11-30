"""HTTPS transactional email backend for Brevo API v3."""

from email.utils import parseaddr
import http.client
import json
import logging
from urllib.parse import urlparse

from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend

DEFAULT_BREVO_API_URL = "https://api.brevo.com/v3/smtp/email"
DEFAULT_BREVO_TIMEOUT_SECONDS = 10
MAX_BREVO_TIMEOUT_SECONDS = 30

logger = logging.getLogger("bloodconnect.email")


class BrevoEmailDeliveryError(RuntimeError):
    """Raised when Brevo HTTPS email delivery fails without leaking secrets."""


def _parse_email_address(raw_address: str) -> dict[str, str]:
    name, address = parseaddr((raw_address or "").strip())
    if not address or "@" not in address:
        raise BrevoEmailDeliveryError("Invalid email address configuration.")
    entry: dict[str, str] = {"email": address}
    if name:
        entry["name"] = name
    return entry


def _build_brevo_payload(email_message) -> dict:
    from_email = (
        getattr(email_message, "from_email", "")
        or getattr(settings, "DEFAULT_FROM_EMAIL", "")
        or ""
    ).strip()
    sender = _parse_email_address(from_email)
    recipients = [
        _parse_email_address(addr)
        for addr in (getattr(email_message, "to", None) or [])
        if str(addr).strip()
    ]
    if not recipients:
        raise BrevoEmailDeliveryError("At least one recipient email is required.")

    payload: dict = {
        "sender": sender,
        "to": recipients,
        "subject": getattr(email_message, "subject", "") or "",
    }
    cc_list = [
        _parse_email_address(addr)
        for addr in (getattr(email_message, "cc", None) or [])
        if str(addr).strip()
    ]
    if cc_list:
        payload["cc"] = cc_list

    bcc_list = [
        _parse_email_address(addr)
        for addr in (getattr(email_message, "bcc", None) or [])
        if str(addr).strip()
    ]
    if bcc_list:
        payload["bcc"] = bcc_list

    reply_to = getattr(email_message, "reply_to", None) or []
    if reply_to:
        payload["replyTo"] = _parse_email_address(reply_to[0])

    body = getattr(email_message, "body", "") or ""
    if getattr(email_message, "content_subtype", "plain") == "html":
        payload["htmlContent"] = body
    else:
        payload["textContent"] = body

    for content, mimetype in getattr(email_message, "alternatives", None) or []:
        if mimetype == "text/html" and content:
            payload["htmlContent"] = content

    return payload


class BrevoAPIEmailBackend(BaseEmailBackend):
    """Send transactional email over HTTPS using Brevo's v3 SMTP API."""

    def __init__(
        self,
        fail_silently=False,
        api_key=None,
        api_url=None,
        timeout=None,
        **kwargs,
    ):
        super().__init__(fail_silently=fail_silently, **kwargs)
        self.api_key = (
            api_key
            if api_key is not None
            else getattr(settings, "BREVO_API_KEY", "")
        ).strip()
        self.api_url = (
            api_url
            if api_url is not None
            else getattr(settings, "BREVO_API_URL", DEFAULT_BREVO_API_URL)
        ).strip() or DEFAULT_BREVO_API_URL
        raw_timeout = (
            timeout
            if timeout is not None
            else getattr(settings, "EMAIL_TIMEOUT", DEFAULT_BREVO_TIMEOUT_SECONDS)
        )
        self.timeout = max(1, min(int(raw_timeout), MAX_BREVO_TIMEOUT_SECONDS))

    def _send_one(self, email_message) -> None:
        if not self.api_key:
            raise BrevoEmailDeliveryError("Brevo API key is not configured.")
        parsed = urlparse(self.api_url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise BrevoEmailDeliveryError("Brevo API URL must use HTTPS.")

        payload = _build_brevo_payload(email_message)
        body = json.dumps(payload).encode("utf-8")
        path = parsed.path or "/v3/smtp/email"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        headers = {
            "api-key": self.api_key,
            "accept": "application/json",
            "content-type": "application/json",
        }
        conn = http.client.HTTPSConnection(
            parsed.hostname,
            parsed.port or 443,
            timeout=self.timeout,
        )
        try:
            conn.request("POST", path, body=body, headers=headers)
            response = conn.getresponse()
            response.read()
        except (TimeoutError, OSError, http.client.HTTPException) as exc:
            raise BrevoEmailDeliveryError(
                f"Brevo API network failure ({type(exc).__name__})."
            ) from exc
        finally:
            conn.close()

        if response.status not in {200, 201, 202}:
            raise BrevoEmailDeliveryError(
                f"Brevo API delivery failed with HTTP {response.status}."
            )

    def send_messages(self, email_messages) -> int:
        if not email_messages:
            return 0
        sent_count = 0
        for message in email_messages:
            try:
                self._send_one(message)
                sent_count += 1
            except Exception as exc:
                logger.warning(
                    "Brevo email delivery failed",
                    extra={
                        "event": "brevo_email_delivery_failed",
                        "error_type": type(exc).__name__,
                    },
                )
                if not self.fail_silently:
                    raise
        return sent_count
