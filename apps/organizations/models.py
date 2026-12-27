"""Institutional hospital and blood bank coordination models."""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.donors.models import BloodGroup
from apps.locations.models import Location
from apps.requests.models import RequestUrgency


class OrganizationType(models.TextChoices):
    HOSPITAL = "HOSPITAL", "Hospital"
    BLOOD_BANK = "BLOOD_BANK", "Blood Bank"


class OrganizationVerificationStatus(models.TextChoices):
    PENDING = "PENDING", "Pending verification"
    VERIFIED = "VERIFIED", "Verified"
    SUSPENDED = "SUSPENDED", "Suspended"


class OrganizationMemberRole(models.TextChoices):
    ADMIN = "ADMIN", "Organization Admin"
    COORDINATOR = "COORDINATOR", "Coordinator"


class OrganizationNeedStatus(models.TextChoices):
    OPEN = "OPEN", "Open"
    FULFILLED = "FULFILLED", "Fulfilled"
    CLOSED = "CLOSED", "Closed"


class Organization(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=180)
    organization_type = models.CharField(
        max_length=24,
        choices=OrganizationType.choices,
        default=OrganizationType.HOSPITAL,
    )
    registration_number = models.CharField(max_length=100, unique=True)
    division = models.ForeignKey(
        Location,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="organizations_by_division",
    )
    district = models.ForeignKey(
        Location,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="organizations_by_district",
    )
    address = models.CharField(max_length=255)
    verification_status = models.CharField(
        max_length=20,
        choices=OrganizationVerificationStatus.choices,
        default=OrganizationVerificationStatus.PENDING,
    )
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="verified_organizations",
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_organizations",
    )
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "organizations_organization"
        ordering = ["-created_at", "name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(verification_status__in=OrganizationVerificationStatus.values),
                name="org_verification_status_valid",
            ),
            models.CheckConstraint(
                condition=Q(organization_type__in=OrganizationType.values),
                name="org_type_valid",
            ),
        ]

    @property
    def is_verified(self) -> bool:
        return self.verification_status == OrganizationVerificationStatus.VERIFIED

    def __str__(self) -> str:
        return f"{self.name} ({self.get_verification_status_display()})"


class OrganizationMember(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="members",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="organization_memberships",
    )
    member_role = models.CharField(
        max_length=24,
        choices=OrganizationMemberRole.choices,
        default=OrganizationMemberRole.COORDINATOR,
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        db_table = "organizations_member"
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "user"],
                name="org_member_unique",
            )
        ]


class OrganizationBloodNeed(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="blood_needs",
    )
    blood_group = models.CharField(max_length=3, choices=BloodGroup.choices)
    units_needed = models.PositiveSmallIntegerField(default=1)
    urgency = models.CharField(
        max_length=16,
        choices=RequestUrgency.choices,
        default=RequestUrgency.NORMAL,
    )
    notes = models.CharField(max_length=400, blank=True, default="")
    status = models.CharField(
        max_length=20,
        choices=OrganizationNeedStatus.choices,
        default=OrganizationNeedStatus.OPEN,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_org_needs",
    )
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "organizations_bloodneed"
        ordering = ["-created_at"]


class OrganizationInventory(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="inventory_items",
    )
    blood_group = models.CharField(max_length=3, choices=BloodGroup.choices)
    units_available = models.PositiveSmallIntegerField(default=0)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="updated_org_inventories",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "organizations_inventory"
        ordering = ["blood_group"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "blood_group"],
                name="org_inventory_group_unique",
            )
        ]


class InvitationCategory(models.TextChoices):
    HOSPITAL = "HOSPITAL", "Hospital"
    BLOOD_BANK = "BLOOD_BANK", "Blood Bank"
    VOLUNTEER = "VOLUNTEER", "Volunteer"


class InvitationStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    ACCEPTED = "ACCEPTED", "Accepted"
    EXPIRED = "EXPIRED", "Expired"
    REVOKED = "REVOKED", "Revoked"


class RoleInvitation(models.Model):
    """Single-use, email-bound, hashed-token invitation for privileged onboarding."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(max_length=254)
    category = models.CharField(max_length=20, choices=InvitationCategory.choices)
    organization = models.ForeignKey(
        Organization,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="invitations",
    )
    organization_name = models.CharField(max_length=180, blank=True, default="")
    organization_registration_number = models.CharField(
        max_length=100, blank=True, default=""
    )
    organization_address = models.CharField(max_length=255, blank=True, default="")
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="sent_role_invitations",
    )
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="accepted_role_invitations",
    )
    token_hash = models.CharField(max_length=128, unique=True)
    status = models.CharField(
        max_length=20,
        choices=InvitationStatus.choices,
        default=InvitationStatus.PENDING,
    )
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "organizations_roleinvitation"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["email", "status"], name="org_invite_email_status_idx"),
            models.Index(fields=["status", "-created_at"], name="org_invite_status_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(category__in=InvitationCategory.values),
                name="org_invite_category_valid",
            ),
            models.CheckConstraint(
                condition=Q(status__in=InvitationStatus.values),
                name="org_invite_status_valid",
            ),
            models.CheckConstraint(
                condition=Q(expires_at__gt=models.F("created_at")),
                name="org_invite_expiry_after_create",
            ),
            models.UniqueConstraint(
                fields=["email", "category", "organization"],
                condition=Q(status=InvitationStatus.PENDING, organization__isnull=False),
                name="org_invite_one_pending_per_org",
            ),
            models.UniqueConstraint(
                fields=["email", "category"],
                condition=Q(status=InvitationStatus.PENDING, organization__isnull=True),
                name="org_invite_one_pending_no_org",
            ),
        ]

    @property
    def is_expired(self) -> bool:
        return self.status == InvitationStatus.EXPIRED or timezone.now() >= self.expires_at

    def __str__(self) -> str:
        return f"{self.get_category_display()} invitation ({self.get_status_display()})"
