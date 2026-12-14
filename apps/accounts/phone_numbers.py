"""Shared Bangladesh-first phone number normalization and validation service."""

from __future__ import annotations

import contextlib
import contextvars
import re
import unicodedata

from django.conf import settings
from django.core.exceptions import ValidationError

BD_COUNTRY_CODE = "+880"
BD_MOBILE_E164_RE = re.compile(r"^\+8801[3-9][0-9]{8}$")
SYNTHETIC_BD_TEST_PHONE_RE = re.compile(r"^\+8801000000(0[0-9]{2}|100)$")
GENERIC_E164_RE = re.compile(r"^\+[1-9][0-9]{6,14}$")
ALLOWED_SEPARATORS_RE = re.compile(r"[\s().-]+")

_allow_synthetic_bd_test_phones: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "allow_synthetic_bd_test_phones",
    default=False,
)


@contextlib.contextmanager
def allow_synthetic_bd_test_phones():
    """Allow local-only synthetic +8801000000XXX test phones when DEBUG=True."""
    if not getattr(settings, "DEBUG", False):
        raise RuntimeError("Synthetic Bangladesh test phones are only allowed when DEBUG=True.")
    token = _allow_synthetic_bd_test_phones.set(True)
    try:
        yield
    finally:
        _allow_synthetic_bd_test_phones.reset(token)


def is_synthetic_bd_test_phone_allowed() -> bool:
    return bool(getattr(settings, "DEBUG", False) and _allow_synthetic_bd_test_phones.get())


def _transliterate_digits(raw: str) -> str:
    return "".join(
        str(unicodedata.digit(ch)) if ch.isdecimal() else ch
        for ch in raw.strip()
    )


def _strip_separators(raw: str) -> str:
    return ALLOWED_SEPARATORS_RE.sub("", _transliterate_digits(raw))


def normalize_phone_number(
    raw_value: str | None,
    *,
    default_country: str = "BD",
) -> str | None:
    """Normalize Bangladesh and international phone inputs toward E.164 without inventing digits.

    Accepted Bangladesh formats normalize to ``+8801XXXXXXXXX``:
    - ``01712345678`` -> ``+8801712345678``
    - ``8801712345678`` -> ``+8801712345678``
    - ``+8801712345678`` -> ``+8801712345678``
    - ``008801712345678`` -> ``+8801712345678``

    Invalid or malformed inputs are returned in a canonicalized form (or with ``+``
    preserved) so ``validate_phone_number`` can emit a specific, actionable error.
    """
    if raw_value is None:
        return None
    cleaned = _strip_separators(raw_value)
    if not cleaned:
        return None

    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]

    if default_country == "BD":
        if cleaned.startswith("+8801") and len(cleaned) == 14 and cleaned[1:].isdigit():
            return cleaned
        if cleaned.startswith("8801") and len(cleaned) == 13 and cleaned.isdigit():
            return "+" + cleaned
        if cleaned.startswith("01") and len(cleaned) == 11 and cleaned.isdigit():
            return "+880" + cleaned[1:]

    return cleaned


def validate_phone_number(
    value: str | None,
    *,
    allow_international: bool = True,
    country: str = "BD",
) -> str | None:
    """Validate a normalized phone number and enforce Bangladesh mobile rules."""
    if not value:
        return None

    if any(ch.isalpha() for ch in value):
        raise ValidationError(
            "Phone number must contain only digits and an optional leading +."
        )

    # Reject repeated + signs or non-digit characters after leading +
    if value.count("+") > 1 or ("+" in value and not value.startswith("+")):
        if "880" in value:
            raise ValidationError(
                "Enter a single Bangladesh mobile number without repeating +880 (example: 01712345678)."
            )
        raise ValidationError("Enter a valid phone number with only one leading +.")

    digits_part = value[1:] if value.startswith("+") else value
    if not digits_part.isdigit():
        raise ValidationError(
            "Phone number must contain only digits and an optional leading +."
        )

    # Catch double country code patterns like +880880..., 880880..., +88000880...
    if (
        value.startswith("+880880")
        or value.startswith("880880")
        or value.startswith("+88000880")
    ):
        raise ValidationError(
            "Enter a single Bangladesh mobile number without repeating +880 (example: 01712345678)."
        )

    # Catch +88001... (extra leading 0 after +880)
    if value.startswith("+88001"):
        raise ValidationError(
            "Do not include a leading 0 after +880 (example: +8801712345678 or 01712345678)."
        )

    # Any number targeting Bangladesh (+880...) or non-international input
    is_bd_prefixed = value.startswith("+880") or value.startswith("880") or value.startswith("01")
    if is_bd_prefixed or not value.startswith("+"):
        if value.startswith("01") and len(value) != 11:
            raise ValidationError(
                "Bangladesh mobile numbers must be 11 digits in national format (example: 01712345678)."
            )
        if value.startswith("+880") and len(value) != 14:
            raise ValidationError(
                "Bangladesh mobile numbers must be 11 digits after +880 (example: +8801712345678)."
            )
        if value.startswith("880") and len(value) != 13:
            raise ValidationError(
                "Bangladesh mobile numbers must be 11 digits after 880 (example: 8801712345678)."
            )
        if not value.startswith("+"):
            raise ValidationError(
                "Enter a valid Bangladesh mobile number starting with 01 or +8801 (example: 01712345678)."
            )
        if (
            is_synthetic_bd_test_phone_allowed()
            and SYNTHETIC_BD_TEST_PHONE_RE.fullmatch(value)
        ):
            return value
        if not BD_MOBILE_E164_RE.fullmatch(value):
            raise ValidationError(
                "Enter a valid Bangladesh mobile number (prefixes 013–019, example: 01712345678)."
            )
        return value

    # Foreign E.164 numbers
    if not allow_international or country == "BD_ONLY":
        raise ValidationError(
            "Enter a valid Bangladesh mobile number (+8801XXXXXXXXX or 01XXXXXXXXX)."
        )
    if not GENERIC_E164_RE.fullmatch(value):
        raise ValidationError(
            "Enter a phone number in E.164 format, including the leading + and country code."
        )
    return value


def normalize_and_validate_phone(
    raw_value: str | None,
    *,
    country: str = "BD",
    allow_international: bool = True,
) -> str | None:
    """Normalize input (accepting BD national/880/00880/+880) and validate."""
    default_country = "BD" if country in {"BD", "BD_ONLY"} else "INTL"
    normalized = normalize_phone_number(raw_value, default_country=default_country)
    if normalized is None:
        return None
    return validate_phone_number(
        normalized,
        allow_international=allow_international and country != "BD_ONLY",
        country=country,
    )


def format_bangladesh_national(phone_e164: str | None) -> str:
    """Return national 01XXXXXXXXX display for +8801... numbers, or original E.164."""
    if not phone_e164:
        return ""
    if phone_e164.startswith("+8801") and len(phone_e164) == 14:
        return "0" + phone_e164[4:]
    return phone_e164
