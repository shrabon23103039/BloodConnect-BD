import pytest
from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AccountStatus, User
from apps.accounts.permissions import AccountRole
from apps.moderation.models import ReportReason, ReportStatus, UserReport
from apps.organizations.models import (
    Organization,
    OrganizationBloodNeed,
    OrganizationInventory,
    OrganizationType,
    OrganizationVerificationStatus,
)


def _active_user(email, name, *, is_superuser=False):
    user = User.objects.create_user(
        email=email,
        display_name=name,
        password="StrongPassword123!",
    )
    user.account_status = AccountStatus.ACTIVE
    user.email_verified_at = timezone.now()
    if is_superuser:
        user.is_staff = True
        user.is_superuser = True
    user.save()
    return user


@pytest.mark.django_db
def test_organization_verification_gate_and_superadmin_approval(client):
    from apps.organizations.invitations import accept_role_invitation, create_role_invitation
    from apps.organizations.models import InvitationCategory
    from django.core import mail

    org_user = _active_user("org.admin@example.com", "Dhaka Clinic Admin")
    superadmin = _active_user("super.admin@example.com", "Platform Super Admin", is_superuser=True)

    # Public/self-service organization registration is blocked
    client.force_login(org_user)
    assert client.get(reverse("organizations:register")).status_code == 403
    assert client.post(
        reverse("organizations:register"),
        {
            "name": "Dhaka Central Blood Bank",
            "organization_type": OrganizationType.BLOOD_BANK,
            "registration_number": "DGHS-BB-991",
            "address": "Mirpur Road, Dhaka",
        },
    ).status_code == 403
    assert not Organization.objects.filter(registration_number="DGHS-BB-991").exists()

    # Super Admin invites Blood Bank administrator
    res = create_role_invitation(
        actor=superadmin,
        email="org.admin@example.com",
        category=InvitationCategory.BLOOD_BANK,
        organization_name="Dhaka Central Blood Bank",
        organization_registration_number="DGHS-BB-991",
        organization_address="Mirpur Road, Dhaka",
    )
    assert res.email_sent is True
    raw_token = mail.outbox[-1].body.split("/app/organization/invitations/")[1].split("/")[0]

    # Invited user accepts invitation -> creates PENDING organization (not auto-verified)
    accept_role_invitation(raw_token=raw_token, user=org_user)
    org = Organization.objects.get(registration_number="DGHS-BB-991")
    assert org.verification_status == OrganizationVerificationStatus.PENDING

    # Pending org cannot publish needs or inventory
    need_denied = client.post(
        reverse("organizations:add_need"),
        {"blood_group": "O+", "units_needed": 2, "urgency": "URGENT", "notes": "ER"},
    )
    assert need_denied.status_code == 403
    inv_denied = client.post(
        reverse("organizations:update_inventory"),
        {"blood_group": "O+", "units_available": 5},
    )
    assert inv_denied.status_code == 403

    # Non-superadmin cannot access superadmin console or verify
    assert client.get(reverse("superadmin_console")).status_code == 403
    assert client.post(reverse("superadmin_verify_org", args=[org.pk, "verify"])).status_code == 403

    # Super Admin approves organization
    client.force_login(superadmin)
    assert client.get(reverse("superadmin_console")).status_code == 200
    verify_res = client.post(reverse("superadmin_verify_org", args=[org.pk, "verify"]))
    assert verify_res.status_code == 302
    org.refresh_from_db()
    assert org.verification_status == OrganizationVerificationStatus.VERIFIED

    # Verified org can now publish blood needs & inventory
    client.force_login(org_user)
    assert client.post(
        reverse("organizations:add_need"),
        {"blood_group": "O+", "units_needed": 2, "urgency": "URGENT", "notes": "ER"},
    ).status_code == 302
    assert OrganizationBloodNeed.objects.filter(organization=org, blood_group="O+").exists()

    assert client.post(
        reverse("organizations:update_inventory"),
        {"blood_group": "O+", "units_available": 5},
    ).status_code == 302
    assert OrganizationInventory.objects.get(organization=org, blood_group="O+").units_available == 5


@pytest.mark.django_db
def test_volunteer_queue_escalation_and_strict_permission_boundaries(client):
    reporter = _active_user("reporter@example.com", "Reporter")
    reported = _active_user("reported@example.com", "Reported")
    volunteer = _active_user("volunteer@example.com", "Volunteer Triage")
    moderator = _active_user("moderator@example.com", "Moderator Lead")

    vol_group, _ = Group.objects.get_or_create(name=AccountRole.VOLUNTEER)
    mod_group, _ = Group.objects.get_or_create(name=AccountRole.MODERATOR)
    volunteer.groups.add(vol_group)
    moderator.groups.add(mod_group)

    report = UserReport.objects.create(
        reporter=reporter,
        reported_user=reported,
        reason=ReportReason.HARASSMENT,
        description="Abusive message in chat.",
        assigned_admin=volunteer,
    )

    client.force_login(volunteer)
    assert client.get(reverse("moderation:volunteer_queue")).status_code == 200
    assert client.get(reverse("moderation:volunteer_detail", args=[report.pk])).status_code == 200
    # Volunteer cannot access moderator queue, resolve reports, or view operational analytics
    assert client.get(reverse("moderation:list")).status_code == 403
    assert client.post(
        reverse("moderation:transition", args=[report.pk]),
        {"status": ReportStatus.RESOLVED, "resolution_note": "Trying"},
    ).status_code == 403
    assert client.get(reverse("analytics:operational_dashboard")).status_code == 403

    # Volunteer can escalate assigned report
    esc_res = client.post(
        reverse("moderation:volunteer_escalate", args=[report.pk]),
        {"escalation_note": "Confirmed harassment, needs moderator review."},
    )
    assert esc_res.status_code == 302
    report.refresh_from_db()
    assert report.status == ReportStatus.UNDER_REVIEW
    assert report.escalated_by == volunteer

    # Moderator can view & resolve
    client.force_login(moderator)
    assert client.get(reverse("moderation:list")).status_code == 200
    assert client.get(reverse("analytics:operational_dashboard")).status_code == 200
