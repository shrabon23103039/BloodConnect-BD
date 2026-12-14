"""Owner-scoped setup for a verified secondary phone contact."""

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction

from apps.accounts.models import AccountStatus, User
from apps.accounts.phone_numbers import normalize_and_validate_phone
from apps.governance.models import (
    ConsentSource,
    ConsentType,
    current_consent_state,
    record_consent,
)


class PhoneContactUnavailable(Exception):
    """Raised when a secondary phone cannot be assigned to this account."""


def prepare_secondary_phone(*, user, phone_e164: str) -> User:
    """Store an unverified phone on an eligible email account for OTP delivery."""
    normalized_phone = normalize_and_validate_phone(phone_e164)
    if not normalized_phone:
        raise PhoneContactUnavailable("Enter a valid phone number.")
    with transaction.atomic():
        locked_user = User.objects.select_for_update().get(pk=user.pk)
        if (
            locked_user.account_status != AccountStatus.ACTIVE
            or not locked_user.email
            or not locked_user.email_verified_at
            or locked_user.phone_verified_at
        ):
            raise PermissionDenied(
                "An active verified email account without a verified phone is required."
            )

        if User.objects.filter(phone_e164=normalized_phone).exclude(pk=locked_user.pk).exists():
            raise PhoneContactUnavailable

        try:
            with transaction.atomic():
                locked_user.phone_e164 = normalized_phone
                locked_user.phone_verified_at = None
                locked_user.save(
                    update_fields=["phone_e164", "phone_verified_at", "updated_at"]
                )
        except IntegrityError as error:
            raise PhoneContactUnavailable from error

        if current_consent_state(locked_user).get(
            ConsentType.PHONE_SHARE_AFTER_ACCEPT,
            False,
        ):
            record_consent(
                user=locked_user,
                consent_type=ConsentType.PHONE_SHARE_AFTER_ACCEPT,
                policy_version=settings.PRIVACY_POLICY_VERSION,
                granted=False,
                source=ConsentSource.WEB,
            )
        return locked_user
