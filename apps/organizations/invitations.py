"""Secure invitation-only onboarding services for Hospitals, Blood Banks, and Volunteers."""

from dataclasses import dataclass
from datetime import timedelta
import hashlib
import logging
import secrets

from django.conf import settings
from django.contrib.auth.models import Group
from django.core.exceptions import DisallowedHost, PermissionDenied, ValidationError
from django.core.mail import EmailMultiAlternatives
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AccountStatus
from apps.accounts.permissions import AccountRole, has_role
from apps.audit.services import record_audit_event
from apps.organizations.models import (
    InvitationCategory,
    InvitationStatus,
    Organization,
    OrganizationMember,
    OrganizationMemberRole,
    OrganizationType,
    OrganizationVerificationStatus,
    RoleInvitation,
)

INVITATION_EXPIRY_HOURS = 72
INVITATION_HOURLY_CREATE_LIMIT = 20
email_logger = logging.getLogger("bloodconnect.email")


@dataclass(frozen=True)
class CreatedInvitationResult:
    invitation: RoleInvitation
    email_sent: bool
    email_error: str = ""


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _generate_raw_token() -> str:
    return secrets.token_urlsafe(32)


def _normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def _trusted_base_url(request=None) -> str:
    trusted_origins = getattr(settings, "CSRF_TRUSTED_ORIGINS", []) or []
    for origin in trusted_origins:
        cleaned = (origin or "").strip().rstrip("/")
        if cleaned.startswith(("https://", "http://")):
            return cleaned

    allowed_hosts = [
        host.strip()
        for host in (getattr(settings, "ALLOWED_HOSTS", []) or [])
        if host and host.strip() and host.strip() != "*"
    ]
    if request is not None:
        try:
            host = request.get_host()
            hostname = host.split(":")[0].lower()
            if hostname in {h.lower() for h in allowed_hosts} or hostname in {"127.0.0.1", "localhost"}:
                scheme = "https" if request.is_secure() else "http"
                return f"{scheme}://{host}"
        except DisallowedHost:
            email_logger.warning(
                "Invalid or disallowed request host while building invitation URL; using configured fallback.",
                extra={"event": "invitation_url_host_fallback"},
            )
    if allowed_hosts:
        host = allowed_hosts[0]
        scheme = "http" if host in {"127.0.0.1", "localhost"} else "https"
        return f"{scheme}://{host}"
    return "http://127.0.0.1:8000"


def build_invitation_url(raw_token: str, *, request=None) -> str:
    path = reverse("organizations:accept_invitation", kwargs={"token": raw_token})
    return f"{_trusted_base_url(request=request)}{path}"


def _send_invitation_email(*, invitation: RoleInvitation, raw_token: str, actor, request=None) -> tuple[bool, str]:
    accept_url = build_invitation_url(raw_token, request=request)
    org_name = (
        invitation.organization.name
        if invitation.organization is not None
        else invitation.organization_name
    )
    context = {
        "invitation": invitation,
        "category_label": invitation.get_category_display(),
        "organization_name": org_name,
        "accept_url": accept_url,
        "expires_at": invitation.expires_at,
        "expiry_hours": INVITATION_EXPIRY_HOURS,
    }
    subject = render_to_string(
        "organizations/emails/role_invitation_subject.txt", context
    ).strip()
    body = render_to_string("organizations/emails/role_invitation.txt", context)
    from_email = (getattr(settings, "DEFAULT_FROM_EMAIL", "") or "").strip() or "no-reply@bloodconnect.local"

    try:
        message = EmailMultiAlternatives(
            subject=subject,
            body=body,
            from_email=from_email,
            to=[invitation.email],
        )
        sent_count = message.send(fail_silently=False)
        if sent_count < 1:
            raise RuntimeError("Email backend returned 0 sent messages.")
        return True, ""
    except Exception:
        email_logger.warning(
            "Role invitation email submission failed",
            extra={"event": "invitation_email_failed", "invitation_id": str(invitation.pk)},
        )
        record_audit_event(
            actor=actor,
            action="invitation.email_failed",
            resource_type="role_invitation",
            resource_id=invitation.pk,
            metadata={"to_status": invitation.status, "reason_code": "EMAIL_DELIVERY_FAILED"},
        )
        return False, "Invitation was created, but the invitation email could not be delivered right now."


def _expire_stale_pending_invitations(*, email: str, category: str, organization=None) -> None:
    now = timezone.now()
    qs = RoleInvitation.objects.filter(
        email=email,
        category=category,
        status=InvitationStatus.PENDING,
        expires_at__lte=now,
    )
    if organization is not None:
        qs = qs.filter(organization=organization)
    else:
        qs = qs.filter(organization__isnull=True)
    qs.update(status=InvitationStatus.EXPIRED)


@transaction.atomic
def create_role_invitation(
    *,
    actor,
    email: str,
    category: str,
    organization: Organization | None = None,
    organization_name: str = "",
    organization_registration_number: str = "",
    organization_address: str = "",
    request=None,
) -> CreatedInvitationResult:
    if not has_role(actor, AccountRole.SUPERADMIN):
        raise PermissionDenied("Only a Super Admin may issue role invitations.")

    normalized_email = _normalize_email(email)
    if not normalized_email:
        raise ValidationError({"email": "Enter a valid recipient email address."})

    if category not in InvitationCategory.values:
        raise ValidationError({"category": "Select a valid invitation category."})

    recent_count = RoleInvitation.objects.filter(
        invited_by=actor,
        created_at__gte=timezone.now() - timedelta(hours=1),
    ).count()
    if recent_count >= INVITATION_HOURLY_CREATE_LIMIT:
        raise ValidationError("Hourly invitation creation limit reached. Try again later.")

    org_name = (organization_name or "").strip()
    org_reg = (organization_registration_number or "").strip()
    org_addr = (organization_address or "").strip()

    if category == InvitationCategory.VOLUNTEER:
        if organization is not None or org_name or org_reg or org_addr:
            raise ValidationError("Volunteer invitations cannot specify an organization.")
    else:
        expected_org_type = (
            OrganizationType.HOSPITAL
            if category == InvitationCategory.HOSPITAL
            else OrganizationType.BLOOD_BANK
        )
        if organization is not None:
            if organization.organization_type != expected_org_type:
                raise ValidationError(
                    {"organization": f"Selected organization must be a {category.replace('_', ' ').title()}."}
                )
            org_name = organization.name
            org_reg = ""
            org_addr = ""
        else:
            if not org_name or not org_reg or not org_addr:
                raise ValidationError(
                    "Select an existing organization or provide name, registration number, and address for a new organization."
                )
            if Organization.objects.filter(registration_number=org_reg).exists():
                raise ValidationError(
                    {"organization_registration_number": "An organization with this registration number already exists."}
                )

    _expire_stale_pending_invitations(
        email=normalized_email,
        category=category,
        organization=organization,
    )

    duplicate_qs = RoleInvitation.objects.filter(
        email=normalized_email,
        category=category,
        status=InvitationStatus.PENDING,
        expires_at__gt=timezone.now(),
    )
    if organization is not None:
        duplicate_qs = duplicate_qs.filter(organization=organization)
    else:
        duplicate_qs = duplicate_qs.filter(organization__isnull=True)
    if duplicate_qs.exists():
        raise ValidationError("An active pending invitation already exists for this email and role.")

    raw_token = _generate_raw_token()
    now = timezone.now()
    try:
        invitation = RoleInvitation.objects.create(
            email=normalized_email,
            category=category,
            organization=organization,
            organization_name=org_name,
            organization_registration_number=org_reg,
            organization_address=org_addr,
            invited_by=actor,
            token_hash=_hash_token(raw_token),
            status=InvitationStatus.PENDING,
            created_at=now,
            expires_at=now + timedelta(hours=INVITATION_EXPIRY_HOURS),
        )
    except IntegrityError as error:
        raise ValidationError("An active pending invitation already exists for this email.") from error

    record_audit_event(
        actor=actor,
        action="invitation.created",
        resource_type="role_invitation",
        resource_id=invitation.pk,
        metadata={"to_status": invitation.status, "reason_code": f"INVITE_{category}"},
    )
    email_sent, email_error = _send_invitation_email(
        invitation=invitation,
        raw_token=raw_token,
        actor=actor,
        request=request,
    )
    return CreatedInvitationResult(
        invitation=invitation,
        email_sent=email_sent,
        email_error=email_error,
    )


@transaction.atomic
def get_invitation_by_token(raw_token: str) -> RoleInvitation | None:
    token = (raw_token or "").strip()
    if not token:
        return None
    invitation = (
        RoleInvitation.objects.select_for_update(of=("self",))
        .select_related("organization", "invited_by")
        .filter(token_hash=_hash_token(token))
        .first()
    )
    if invitation is None:
        return None
    if invitation.status == InvitationStatus.PENDING and timezone.now() >= invitation.expires_at:
        invitation.status = InvitationStatus.EXPIRED
        invitation.save(update_fields=["status"])
        record_audit_event(
            actor=None,
            action="invitation.expired_rejected",
            resource_type="role_invitation",
            resource_id=invitation.pk,
            metadata={"from_status": InvitationStatus.PENDING, "to_status": InvitationStatus.EXPIRED, "reason_code": "TOKEN_EXPIRED"},
        )
    return invitation


def accept_role_invitation(*, raw_token: str, user) -> RoleInvitation:
    token = (raw_token or "").strip()
    if not token:
        raise ValidationError("Invalid invitation link.")

    # Persist any expiry transition + audit event outside the acceptance transaction
    # so raising ValidationError below does not roll back the audit record.
    preflight = get_invitation_by_token(token)
    if preflight is None:
        raise ValidationError("This invitation link is invalid.")

    with transaction.atomic():
        invitation = (
            RoleInvitation.objects.select_for_update(of=("self",))
            .select_related("organization")
            .get(pk=preflight.pk)
        )
        if invitation.status == InvitationStatus.REVOKED:
            raise ValidationError("This invitation has been revoked.")
        if invitation.status == InvitationStatus.ACCEPTED:
            raise ValidationError("This invitation has already been accepted.")
        if invitation.status == InvitationStatus.EXPIRED or timezone.now() >= invitation.expires_at:
            raise ValidationError("This invitation has expired.")

        if not getattr(user, "is_authenticated", False):
            raise PermissionDenied("Sign in with the invited email address to accept this invitation.")

        locked_user = user.__class__.objects.select_for_update().get(pk=user.pk)
        if locked_user.account_status != AccountStatus.ACTIVE or locked_user.email_verified_at is None:
            raise PermissionDenied("Verify your email address before accepting this invitation.")

        if _normalize_email(locked_user.email) != invitation.email:
            raise PermissionDenied(
                "This invitation belongs to a different email address."
            )

        now = timezone.now()
        if invitation.category in {InvitationCategory.HOSPITAL, InvitationCategory.BLOOD_BANK}:
            org = invitation.organization
            expected_type = (
                OrganizationType.HOSPITAL
                if invitation.category == InvitationCategory.HOSPITAL
                else OrganizationType.BLOOD_BANK
            )
            if org is None:
                if Organization.objects.filter(
                    registration_number=invitation.organization_registration_number
                ).exists():
                    raise ValidationError(
                        "An organization with this registration number already exists."
                    )
                org = Organization.objects.create(
                    name=invitation.organization_name,
                    organization_type=expected_type,
                    registration_number=invitation.organization_registration_number,
                    address=invitation.organization_address,
                    verification_status=OrganizationVerificationStatus.PENDING,
                    created_by=locked_user,
                )
                invitation.organization = org
            elif org.organization_type != expected_type:
                raise ValidationError("Organization type does not match this invitation.")

            member, created = OrganizationMember.objects.get_or_create(
                organization=org,
                user=locked_user,
                defaults={
                    "member_role": OrganizationMemberRole.ADMIN,
                    "is_active": True,
                },
            )
            if not created:
                member.member_role = OrganizationMemberRole.ADMIN
                member.is_active = True
                member.save(update_fields=["member_role", "is_active"])

            org_group, _ = Group.objects.get_or_create(name=AccountRole.ORGANIZATION_USER)
            locked_user.groups.add(org_group)
            record_audit_event(
                actor=locked_user,
                action="organization.membership_created",
                resource_type="organization",
                resource_id=org.pk,
                metadata={"to_status": org.verification_status, "reason_code": f"INVITE_{invitation.category}"},
            )
        elif invitation.category == InvitationCategory.VOLUNTEER:
            vol_group, _ = Group.objects.get_or_create(name=AccountRole.VOLUNTEER)
            locked_user.groups.add(vol_group)
            record_audit_event(
                actor=locked_user,
                action="volunteer.role_assigned",
                resource_type="user",
                resource_id=locked_user.pk,
                metadata={"to_status": AccountRole.VOLUNTEER, "reason_code": "INVITATION_ACCEPTED"},
            )

        invitation.status = InvitationStatus.ACCEPTED
        invitation.accepted_by = locked_user
        invitation.accepted_at = now
        invitation.save(update_fields=["status", "accepted_by", "accepted_at", "organization"])
        record_audit_event(
            actor=locked_user,
            action="invitation.accepted",
            resource_type="role_invitation",
            resource_id=invitation.pk,
            metadata={
                "from_status": InvitationStatus.PENDING,
                "to_status": InvitationStatus.ACCEPTED,
                "reason_code": f"ACCEPTED_{invitation.category}",
            },
        )
        return invitation


@transaction.atomic
def revoke_role_invitation(*, actor, invitation_id) -> RoleInvitation:
    if not has_role(actor, AccountRole.SUPERADMIN):
        raise PermissionDenied("Only a Super Admin may revoke invitations.")
    invitation = RoleInvitation.objects.select_for_update().get(pk=invitation_id)
    if invitation.status != InvitationStatus.PENDING:
        raise ValidationError("Only pending invitations can be revoked.")
    invitation.status = InvitationStatus.REVOKED
    invitation.revoked_at = timezone.now()
    invitation.save(update_fields=["status", "revoked_at"])
    record_audit_event(
        actor=actor,
        action="invitation.revoked",
        resource_type="role_invitation",
        resource_id=invitation.pk,
        metadata={
            "from_status": InvitationStatus.PENDING,
            "to_status": InvitationStatus.REVOKED,
            "reason_code": "ADMIN_REVOKED",
        },
    )
    return invitation


@transaction.atomic
def reissue_role_invitation(*, actor, invitation_id, request=None) -> CreatedInvitationResult:
    if not has_role(actor, AccountRole.SUPERADMIN):
        raise PermissionDenied("Only a Super Admin may reissue invitations.")
    old = RoleInvitation.objects.select_for_update(of=("self",)).select_related("organization").get(
        pk=invitation_id
    )
    if old.status == InvitationStatus.ACCEPTED:
        raise ValidationError("Accepted invitations cannot be reissued.")
    if old.status == InvitationStatus.PENDING and timezone.now() < old.expires_at:
        old.status = InvitationStatus.REVOKED
        old.revoked_at = timezone.now()
        old.save(update_fields=["status", "revoked_at"])
    elif old.status == InvitationStatus.PENDING:
        old.status = InvitationStatus.EXPIRED
        old.save(update_fields=["status"])

    return create_role_invitation(
        actor=actor,
        email=old.email,
        category=old.category,
        organization=old.organization,
        organization_name=old.organization_name,
        organization_registration_number=old.organization_registration_number,
        organization_address=old.organization_address,
        request=request,
    )
