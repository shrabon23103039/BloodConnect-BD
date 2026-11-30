"""One-time verification challenges and mock-only delivery adapter."""

from collections import deque
from dataclasses import dataclass
from datetime import timedelta
import secrets
from typing import Protocol
from uuid import UUID

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from apps.accounts.models import (
    AccountStatus,
    VerificationChallenge,
    VerificationChannel,
    VerificationPurpose,
    User,
)

CODE_LIFETIME_SECONDS = 10 * 60
MAX_FAILED_ATTEMPTS = 5
SEND_COOLDOWN_SECONDS = 60
MAX_SENDS_PER_HOUR = 3


@dataclass(frozen=True)
class MockVerificationMessage:
    challenge_id: UUID
    purpose: str
    channel: str
    destination: str
    code: str


class VerificationUnavailable(Exception):
    """Raised when this environment has no authorized verification adapter."""


class VerificationDeliveryError(Exception):
    """Raised when the configured provider cannot deliver a verification code."""


class VerificationRateLimited(Exception):
    """Raised for per-account challenge issue limits."""

    def __init__(self, retry_after: int):
        self.retry_after = retry_after
        super().__init__("Verification request was rate limited.")


class VerificationProvider(Protocol):
    """Delivery boundary for approved email or phone verification providers."""

    def deliver(
        self,
        *,
        challenge_id: UUID,
        purpose: str,
        channel: str,
        destination: str,
        code: str,
    ) -> None: ...


class MockVerificationProvider:
    """In-memory local/test sink; it never sends or logs a code."""

    def __init__(self):
        self.messages: deque[MockVerificationMessage] = deque(maxlen=100)

    def deliver(
        self,
        *,
        challenge_id: UUID,
        purpose: str,
        channel: str,
        destination: str,
        code: str,
    ) -> None:
        self.messages.append(
            MockVerificationMessage(
                challenge_id=challenge_id,
                purpose=purpose,
                channel=channel,
                destination=destination,
                code=code,
            )
        )

    def clear(self) -> None:
        self.messages.clear()


class DjangoEmailVerificationProvider:
    """Deliver email codes using Django's configured email backend."""

    def deliver(
        self,
        *,
        challenge_id: UUID,
        purpose: str,
        channel: str,
        destination: str,
        code: str,
    ) -> None:
        if channel != VerificationChannel.EMAIL:
            raise VerificationUnavailable("The configured provider sends email only.")
        message = render_to_string(
            "accounts/verification_code_email.txt",
            {
                "code": code,
                "expires_minutes": CODE_LIFETIME_SECONDS // 60,
            },
        ).strip()
        try:
            sent = send_mail(
                subject="Your BloodConnect BD verification code",
                message=message,
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[destination],
                fail_silently=False,
            )
        except Exception as error:
            raise VerificationDeliveryError() from error
        if sent != 1:
            raise VerificationDeliveryError()


mock_verification_provider = MockVerificationProvider()


def get_verification_provider(channel: str | None = None) -> VerificationProvider:
    email_backend = settings.EMAIL_BACKEND
    smtp_backend = "django.core.mail.backends.smtp.EmailBackend"
    brevo_backend = "apps.accounts.email_backends.BrevoAPIEmailBackend"
    dummy_backend = "django.core.mail.backends.dummy.EmailBackend"
    if channel == VerificationChannel.EMAIL and email_backend == smtp_backend:
        if (
            not settings.EMAIL_HOST
            or not 1 <= settings.EMAIL_PORT <= 65535
            or not settings.EMAIL_HOST_USER
            or not settings.EMAIL_HOST_PASSWORD
            or settings.EMAIL_USE_TLS == settings.EMAIL_USE_SSL
            or not settings.EMAIL_USE_TLS and not settings.EMAIL_USE_SSL
            or not settings.DEFAULT_FROM_EMAIL
        ):
            raise VerificationUnavailable("SMTP verification is not configured securely.")
        return DjangoEmailVerificationProvider()
    if channel == VerificationChannel.EMAIL and email_backend == brevo_backend:
        if (
            not getattr(settings, "BREVO_API_KEY", "").strip()
            or not getattr(settings, "DEFAULT_FROM_EMAIL", "").strip()
            or not getattr(settings, "BREVO_API_URL", "https://api.brevo.com/v3/smtp/email")
            .strip()
            .startswith("https://")
        ):
            raise VerificationUnavailable("Brevo API verification is not configured securely.")
        return DjangoEmailVerificationProvider()
    if channel == VerificationChannel.EMAIL and email_backend == dummy_backend:
        if settings.ALLOW_MOCK_VERIFICATION:
            return mock_verification_provider
        raise VerificationUnavailable("No authorized verification provider is configured.")
    if channel == VerificationChannel.EMAIL and settings.DEFAULT_FROM_EMAIL:
        return DjangoEmailVerificationProvider()
    if settings.ALLOW_MOCK_VERIFICATION:
        return mock_verification_provider
    raise VerificationUnavailable("No authorized verification provider is configured.")


def _code_digest(challenge_id: UUID, purpose: str, code: str) -> str:
    payload = f"{challenge_id.hex}:{purpose}:{code}"
    return salted_hmac(
        "apps.accounts.verification",
        payload,
        secret=settings.SECRET_KEY,
        algorithm="sha256",
    ).hexdigest()


def _channel_and_destination(user, purpose: str) -> tuple[str, str]:
    if purpose == VerificationPurpose.PASSWORD_RESET:
        if user.email or not user.phone_e164:
            raise VerificationUnavailable("Phone reset is available only for phone accounts.")
        return VerificationChannel.PHONE, user.phone_e164
    if purpose == VerificationPurpose.PHONE_CONTACT:
        if (
            not user.email
            or not user.email_verified_at
            or not user.phone_e164
            or user.phone_verified_at
        ):
            raise VerificationUnavailable("A verified email account and unverified phone are required.")
        return VerificationChannel.PHONE, user.phone_e164
    if user.email:
        return VerificationChannel.EMAIL, user.email
    if user.phone_e164:
        return VerificationChannel.PHONE, user.phone_e164
    raise VerificationUnavailable("The account has no verification channel.")


def issue_challenge(
    user: User,
    purpose: str,
    *,
    reuse_unexpired: bool = False,
) -> VerificationChallenge:
    """Create and deliver a bounded one-time challenge for an account."""
    if purpose not in VerificationPurpose.values:
        raise ValueError("Unsupported verification purpose.")
    with transaction.atomic():
        locked_user = User.objects.select_for_update().get(pk=user.pk)
        if purpose == VerificationPurpose.ACCOUNT and locked_user.account_status != AccountStatus.PENDING:
            raise VerificationUnavailable("Only pending accounts can be verified.")
        if purpose == VerificationPurpose.PASSWORD_RESET and not locked_user.is_active:
            raise VerificationUnavailable("Only active accounts can reset a password.")
        if purpose == VerificationPurpose.PASSWORD_RESET and (
            not locked_user.phone_verified_at or locked_user.email
        ):
            raise VerificationUnavailable("Phone reset requires a verified phone account.")
        if purpose == VerificationPurpose.PHONE_CONTACT and not locked_user.is_active:
            raise VerificationUnavailable("Only active accounts can verify a secondary phone.")
        channel, destination = _channel_and_destination(locked_user, purpose)
        provider = get_verification_provider(channel)

        now = timezone.now()
        if reuse_unexpired:
            existing = (
                VerificationChallenge.objects.select_for_update()
                .filter(
                    user=locked_user,
                    purpose=purpose,
                    channel=channel,
                    consumed_at__isnull=True,
                    expires_at__gt=now,
                    failed_attempts__lt=MAX_FAILED_ATTEMPTS,
                )
                .order_by("-created_at")
                .first()
            )
            if existing:
                return existing

        # Only the dedicated DEBUG development profile supplies these local
        # overrides. Expiry and failed-code limits intentionally stay fixed.
        if settings.DEBUG:
            send_cooldown = getattr(
                settings, "DEVELOPMENT_VERIFICATION_SEND_COOLDOWN_SECONDS",
                SEND_COOLDOWN_SECONDS,
            )
            max_sends_per_hour = getattr(
                settings, "DEVELOPMENT_VERIFICATION_MAX_SENDS_PER_HOUR",
                MAX_SENDS_PER_HOUR,
            )
        else:
            send_cooldown = SEND_COOLDOWN_SECONDS
            max_sends_per_hour = MAX_SENDS_PER_HOUR

        recent = VerificationChallenge.objects.filter(
            user=locked_user,
            purpose=purpose,
            created_at__gte=now - timedelta(hours=1),
        )
        latest = recent.order_by("-created_at").first()
        if latest:
            seconds_since_send = int((now - latest.created_at).total_seconds())
            if seconds_since_send < send_cooldown:
                raise VerificationRateLimited(send_cooldown - seconds_since_send)
            if recent.count() >= max_sends_per_hour:
                oldest = recent.order_by("created_at").first()
                retry_after = max(
                    1,
                    int((oldest.created_at + timedelta(hours=1) - now).total_seconds()),
                )
                raise VerificationRateLimited(retry_after)

        code = f"{secrets.randbelow(1_000_000):06d}"
        VerificationChallenge.objects.select_for_update().filter(
            user=locked_user,
            purpose=purpose,
            consumed_at__isnull=True,
        ).update(consumed_at=now)
        challenge = VerificationChallenge.objects.create(
            user=locked_user,
            purpose=purpose,
            channel=channel,
            code_digest="0" * 64,
            expires_at=now + timedelta(seconds=CODE_LIFETIME_SECONDS),
        )
        challenge.code_digest = _code_digest(challenge.id, purpose, code)
        challenge.save(update_fields=["code_digest"])

    try:
        provider.deliver(
            challenge_id=challenge.id,
            purpose=purpose,
            channel=channel,
            destination=destination,
            code=code,
        )
    except VerificationDeliveryError:
        VerificationChallenge.objects.filter(
            pk=challenge.pk,
            consumed_at__isnull=True,
        ).update(consumed_at=timezone.now())
        raise
    return challenge


def consume_challenge(user: User, purpose: str, code: str) -> bool:
    """Consume a valid code once, applying account verification atomically."""
    if purpose not in VerificationPurpose.values:
        return False
    now = timezone.now()
    with transaction.atomic():
        locked_user = User.objects.select_for_update().get(pk=user.pk)
        challenge = (
            VerificationChallenge.objects.select_for_update()
            .filter(user=locked_user, purpose=purpose, consumed_at__isnull=True)
            .order_by("-created_at")
            .first()
        )
        if challenge is None:
            return False
        if challenge.expires_at <= now or challenge.failed_attempts >= MAX_FAILED_ATTEMPTS:
            challenge.consumed_at = now
            challenge.save(update_fields=["consumed_at"])
            return False

        expected_digest = _code_digest(challenge.id, purpose, code)
        if not constant_time_compare(challenge.code_digest, expected_digest):
            challenge.failed_attempts += 1
            update_fields = ["failed_attempts"]
            if challenge.failed_attempts >= MAX_FAILED_ATTEMPTS:
                challenge.consumed_at = now
                update_fields.append("consumed_at")
            challenge.save(update_fields=update_fields)
            return False

        challenge.consumed_at = now
        challenge.save(update_fields=["consumed_at"])
        if purpose == VerificationPurpose.ACCOUNT:
            if locked_user.account_status != AccountStatus.PENDING:
                return False
            locked_user.account_status = AccountStatus.ACTIVE
            verified_field = (
                "email_verified_at"
                if challenge.channel == VerificationChannel.EMAIL
                else "phone_verified_at"
            )
            setattr(locked_user, verified_field, now)
            locked_user.save(update_fields=["account_status", verified_field, "updated_at"])
        elif purpose == VerificationPurpose.PASSWORD_RESET:
            if (
                not locked_user.is_active
                or not locked_user.phone_e164
                or not locked_user.phone_verified_at
                or locked_user.email
                or challenge.channel != VerificationChannel.PHONE
            ):
                return False
        elif purpose == VerificationPurpose.PHONE_CONTACT:
            if (
                not locked_user.is_active
                or not locked_user.email
                or not locked_user.email_verified_at
                or not locked_user.phone_e164
                or locked_user.phone_verified_at
                or challenge.channel != VerificationChannel.PHONE
            ):
                return False
            locked_user.phone_verified_at = now
            locked_user.save(update_fields=["phone_verified_at", "updated_at"])
        return True
