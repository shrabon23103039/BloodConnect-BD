"""Authorization and atomic service operations for hospitals and blood banks."""

from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import AccountStatus
from apps.accounts.permissions import AccountRole, has_role, require_active_account
from apps.audit.services import record_audit_event
from apps.organizations.models import (
    Organization,
    OrganizationBloodNeed,
    OrganizationInventory,
    OrganizationMember,
    OrganizationMemberRole,
    OrganizationVerificationStatus,
)


def _ensure_org_group(user) -> None:
    group, _ = Group.objects.get_or_create(name=AccountRole.ORGANIZATION_USER)
    user.groups.add(group)


def get_user_organization_membership(user) -> OrganizationMember | None:
    if not has_role(user, AccountRole.ORGANIZATION_USER):
        return None
    return (
        OrganizationMember.objects.select_related("organization")
        .filter(user=user, is_active=True)
        .order_by("-created_at")
        .first()
    )


def require_verified_organization_member(user, organization=None) -> OrganizationMember:
    require_active_account(user)
    if not has_role(user, AccountRole.ORGANIZATION_USER):
        raise PermissionDenied("An authorized organization account is required.")
    qs = OrganizationMember.objects.select_related("organization").filter(
        user=user,
        is_active=True,
    )
    if organization is not None:
        qs = qs.filter(organization=organization)
    membership = qs.first()
    if membership is None:
        raise PermissionDenied("You are not an active member of this organization.")
    if membership.organization.verification_status != OrganizationVerificationStatus.VERIFIED:
        raise PermissionDenied("This organization must be verified by an administrator first.")
    return membership


@transaction.atomic
def register_organization(*, user, values) -> Organization:
    require_active_account(user)
    org = Organization.objects.create(
        name=values["name"].strip(),
        organization_type=values["organization_type"],
        registration_number=values["registration_number"].strip(),
        division=values.get("division"),
        district=values.get("district"),
        address=values["address"].strip(),
        verification_status=OrganizationVerificationStatus.PENDING,
        created_by=user,
    )
    OrganizationMember.objects.create(
        organization=org,
        user=user,
        member_role=OrganizationMemberRole.ADMIN,
        is_active=True,
    )
    _ensure_org_group(user)
    record_audit_event(
        actor=user,
        action="organization.registered",
        resource_type="organization",
        resource_id=org.pk,
        metadata={"to_status": org.verification_status, "reason_code": "INSTITUTION_REGISTERED"},
    )
    return org


@transaction.atomic
def set_organization_verification(*, admin_user, organization_id, target_status) -> Organization:
    if not has_role(admin_user, AccountRole.SUPERADMIN):
        raise PermissionDenied("Only a Super Admin may verify or suspend organizations.")
    if target_status not in OrganizationVerificationStatus.values:
        raise ValidationError("Unsupported verification status.")
    org = Organization.objects.select_for_update().get(pk=organization_id)
    previous = org.verification_status
    org.verification_status = target_status
    if target_status == OrganizationVerificationStatus.VERIFIED:
        org.verified_by = admin_user
        org.verified_at = timezone.now()
    org.save(update_fields=["verification_status", "verified_by", "verified_at", "updated_at"])
    record_audit_event(
        actor=admin_user,
        action="organization.verification_changed",
        resource_type="organization",
        resource_id=org.pk,
        metadata={"from_status": previous, "to_status": target_status},
    )
    return org


@transaction.atomic
def create_organization_need(*, user, organization, values) -> OrganizationBloodNeed:
    require_verified_organization_member(user, organization)
    need = OrganizationBloodNeed.objects.create(
        organization=organization,
        blood_group=values["blood_group"],
        units_needed=values["units_needed"],
        urgency=values["urgency"],
        notes=values.get("notes", "").strip(),
        created_by=user,
    )
    record_audit_event(
        actor=user,
        action="organization.need_created",
        resource_type="organization",
        resource_id=organization.pk,
        metadata={"to_status": need.status, "reason_code": "ORG_BLOOD_NEED_CREATED"},
    )
    return need


@transaction.atomic
def upsert_organization_inventory(*, user, organization, blood_group, units_available) -> OrganizationInventory:
    require_verified_organization_member(user, organization)
    item, _ = OrganizationInventory.objects.update_or_create(
        organization=organization,
        blood_group=blood_group,
        defaults={"units_available": units_available, "updated_by": user},
    )
    record_audit_event(
        actor=user,
        action="organization.inventory_updated",
        resource_type="organization",
        resource_id=organization.pk,
        metadata={"reason_code": "ORG_INVENTORY_UPSERTED"},
    )
    return item


@transaction.atomic
def add_organization_member(*, actor, organization, target_user, member_role) -> OrganizationMember:
    membership = require_verified_organization_member(actor, organization)
    if membership.member_role != OrganizationMemberRole.ADMIN:
        raise PermissionDenied("Only an organization admin may add staff members.")
    if target_user.account_status != AccountStatus.ACTIVE:
        raise ValidationError("Staff accounts must be active before being added.")
    member, _ = OrganizationMember.objects.update_or_create(
        organization=organization,
        user=target_user,
        defaults={"member_role": member_role, "is_active": True},
    )
    _ensure_org_group(target_user)
    record_audit_event(
        actor=actor,
        action="organization.member_added",
        resource_type="organization",
        resource_id=organization.pk,
        metadata={"reason_code": f"MEMBER_{member_role}"},
    )
    return member
