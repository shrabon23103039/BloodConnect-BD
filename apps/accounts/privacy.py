"""Formatting helpers for owner-visible contact details."""


def mask_phone_number(phone_e164: str | None) -> str:
    if not phone_e164:
        return ""
    if len(phone_e164) <= 6:
        return f"{'*' * (len(phone_e164) - 2)}{phone_e164[-2:]}"
    return f"{phone_e164[:4]}{'*' * (len(phone_e164) - 6)}{phone_e164[-2:]}"
