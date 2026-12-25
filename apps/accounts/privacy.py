"""Formatting helpers for owner-visible contact details."""


def mask_phone_number(phone_e164: str | None) -> str:
    if not phone_e164:
        return ""
    if len(phone_e164) <= 6:
        return f"{'*' * (len(phone_e164) - 2)}{phone_e164[-2:]}"
    return f"{phone_e164[:4]}{'*' * (len(phone_e164) - 6)}{phone_e164[-2:]}"


def mask_email_address(email: str | None) -> str:
    if not email or "@" not in email:
        return ""
    local, domain = email.split("@", 1)
    if len(local) <= 1:
        masked_local = "*"
    elif len(local) == 2:
        masked_local = f"{local[0]}*"
    else:
        masked_local = f"{local[:2]}{'*' * min(5, len(local) - 2)}"
    return f"{masked_local}@{domain}"
