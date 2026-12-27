from datetime import timedelta

import pytest
from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AccountStatus, User
from apps.accounts.permissions import AccountRole
from apps.audit.models import AuditEvent
from apps.connections.models import Connection, ContactRequest, ContactRequestStatus, Conversation
from apps.donors.models import AvailabilityStatus, BloodGroup, DonorProfile, DonorProfileStatus
from apps.locations.models import Location, LocationLevel
from apps.moderation.models import ReportReason, ReportStatus, UserReport
from apps.organizations.models import (
    Organization,
    OrganizationBloodNeed,
    OrganizationMember,
    OrganizationMemberRole,
    OrganizationType,
    OrganizationVerificationStatus,
)
from apps.requests.models import BloodRequest, BloodRequestStatus


def _active_user(email, name, *, phone_e164=None, is_superuser=False):
    user = User.objects.create_user(
        email=email,
        display_name=name,
        password="StrongPassword123!",
    )
    user.account_status = AccountStatus.ACTIVE
    user.email_verified_at = timezone.now()
    if phone_e164:
        user.phone_e164 = phone_e164
        user.phone_verified_at = timezone.now()
    if is_superuser:
        user.is_staff = True
        user.is_superuser = True
    user.save()
    return user


def _make_accepted_connection():
    division = Location.objects.create(
        level=LocationLevel.DIVISION,
        name_en="Dhaka",
        is_active=True,
        source_name="Synthetic test fixture",
        source_version="synthetic-v1",
    )
    district = Location.objects.create(
        level=LocationLevel.DISTRICT,
        parent=division,
        name_en="Dhaka",
        is_active=True,
        source_name="Synthetic test fixture",
        source_version="synthetic-v1",
    )
    donor = _active_user(
        "donor.report@example.test",
        "Donor Participant",
        phone_e164="+8801711000011",
    )
    requester = _active_user(
        "requester.report@example.test",
        "Requester Participant",
        phone_e164="+8801711000022",
    )
    donor_profile = DonorProfile.objects.create(
        user=donor,
        public_alias="Donor Alias",
        blood_group=BloodGroup.O_POSITIVE,
        availability_status=AvailabilityStatus.AVAILABLE,
        profile_status=DonorProfileStatus.ACTIVE,
        division=division,
        district=district,
    )
    blood_request = BloodRequest.objects.create(
        requester=requester,
        blood_group=BloodGroup.O_POSITIVE,
        units_requested=1,
        urgency="URGENT",
        required_at=timezone.now() + timedelta(days=1),
        expires_at=timezone.now() + timedelta(days=2),
        division=division,
        district=district,
        status=BloodRequestStatus.OPEN,
    )
    contact_request = ContactRequest.objects.create(
        recipient=requester,
        donor_profile=donor_profile,
        blood_request=blood_request,
        status=ContactRequestStatus.ACCEPTED,
        expires_at=timezone.now() + timedelta(days=2),
        decided_at=timezone.now(),
    )
    connection = Connection.objects.create(contact_request=contact_request)
    Conversation.objects.create(connection=connection)
    return donor, requester, connection


@pytest.mark.django_db
def test_task1_moderator_sees_escalation_details_only_when_escalated(client):
    reporter = _active_user("t1.reporter@example.test", "Reporter User")
    reported = _active_user("t1.reported@example.test", "Reported User")
    volunteer = _active_user("t1.volunteer@example.test", "Volunteer Triage")
    moderator = _active_user("t1.moderator@example.test", "Moderator Lead")
    outsider = _active_user("t1.outsider@example.test", "Regular User")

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

    detail_url = reverse("moderation:detail", args=[report.pk])

    # Before escalation: moderator sees report detail without escalation block
    client.force_login(moderator)
    res_before = client.get(detail_url)
    assert res_before.status_code == 200
    assert "Volunteer Escalation Details" not in res_before.content.decode()

    # Volunteer escalates report
    client.force_login(volunteer)
    esc_res = client.post(
        reverse("moderation:volunteer_escalate", args=[report.pk]),
        {"escalation_note": "Repeated harassment confirmed in thread."},
    )
    assert esc_res.status_code == 302

    # Non-moderators cannot access moderator detail
    for user in (outsider, reporter, reported, volunteer):
        client.force_login(user)
        assert client.get(detail_url).status_code == 403

    # Moderator sees escalation note, escalated_by, and timestamp
    client.force_login(moderator)
    res_after = client.get(detail_url)
    assert res_after.status_code == 200
    body = res_after.content.decode()
    assert "Volunteer Escalation Details" in body
    assert "Repeated harassment confirmed in thread." in body
    assert "Volunteer Triage" in body


@pytest.mark.django_db
def test_task2_hospital_need_transitions_and_staff_management(client):
    admin_user = _active_user("t2.admin@example.test", "Hospital Admin")
    coord_user = _active_user("t2.coord@example.test", "Hospital Coordinator")
    other_org_admin = _active_user("t2.other@example.test", "Other Org Admin")

    org_group, _ = Group.objects.get_or_create(name=AccountRole.ORGANIZATION_USER)
    admin_user.groups.add(org_group)
    coord_user.groups.add(org_group)
    other_org_admin.groups.add(org_group)

    org = Organization.objects.create(
        name="Dhaka Medical Blood Bank",
        organization_type=OrganizationType.HOSPITAL,
        registration_number="DGHS-HOSP-202",
        address="Bakshibazar, Dhaka",
        verification_status=OrganizationVerificationStatus.VERIFIED,
        created_by=admin_user,
    )
    admin_member = OrganizationMember.objects.create(
        organization=org,
        user=admin_user,
        member_role=OrganizationMemberRole.ADMIN,
        is_active=True,
    )
    coord_member = OrganizationMember.objects.create(
        organization=org,
        user=coord_user,
        member_role=OrganizationMemberRole.COORDINATOR,
        is_active=True,
    )

    other_org = Organization.objects.create(
        name="Other Clinic",
        organization_type=OrganizationType.BLOOD_BANK,
        registration_number="DGHS-CLN-999",
        address="Uttara, Dhaka",
        verification_status=OrganizationVerificationStatus.VERIFIED,
        created_by=other_org_admin,
    )
    OrganizationMember.objects.create(
        organization=other_org,
        user=other_org_admin,
        member_role=OrganizationMemberRole.ADMIN,
        is_active=True,
    )

    need_open = OrganizationBloodNeed.objects.create(
        organization=org,
        blood_group="A+",
        units_needed=3,
        urgency="URGENT",
        notes="Surgery unit",
        created_by=admin_user,
    )
    need_to_close = OrganizationBloodNeed.objects.create(
        organization=org,
        blood_group="B-",
        units_needed=1,
        urgency="ROUTINE",
        notes="Standby",
        created_by=admin_user,
    )

    fulfill_url = reverse("organizations:transition_need", args=[need_open.pk, "FULFILLED"])
    close_url = reverse("organizations:transition_need", args=[need_to_close.pk, "CLOSED"])
    remove_coord_url = reverse("organizations:remove_member", args=[coord_member.pk])
    remove_last_admin_url = reverse("organizations:remove_member", args=[admin_member.pk])

    # Cross-org admin cannot modify another org's need or staff
    client.force_login(other_org_admin)
    assert client.post(fulfill_url).status_code == 403
    assert client.post(remove_coord_url).status_code == 403

    # Non-admin coordinator cannot remove staff, and GET is rejected with 405
    client.force_login(coord_user)
    assert client.get(fulfill_url).status_code == 405
    assert client.get(remove_coord_url).status_code == 405
    assert client.post(remove_coord_url).status_code == 403

    # Verified org admin can fulfill and close needs
    client.force_login(admin_user)
    assert client.post(fulfill_url).status_code == 302
    need_open.refresh_from_db()
    assert need_open.status == "FULFILLED"

    # Re-transitioning already-fulfilled need fails cleanly (redirects with error)
    assert client.post(reverse("organizations:transition_need", args=[need_open.pk, "CLOSED"])).status_code == 302
    need_open.refresh_from_db()
    assert need_open.status == "FULFILLED"

    assert client.post(close_url).status_code == 302
    need_to_close.refresh_from_db()
    assert need_to_close.status == "CLOSED"

    # Admin can remove coordinator; ORGANIZATION_USER group is revoked when no active memberships remain
    assert client.post(remove_coord_url).status_code == 302
    coord_member.refresh_from_db()
    assert coord_member.is_active is False
    assert not coord_user.groups.filter(name=AccountRole.ORGANIZATION_USER).exists()

    # Last active admin cannot be removed, and dashboard hides Remove action for sole admin
    dash_html = client.get(reverse("organizations:dashboard")).content.decode()
    assert "Required admin" in dash_html
    assert remove_last_admin_url not in dash_html
    assert client.post(remove_last_admin_url).status_code == 302
    admin_member.refresh_from_db()
    assert admin_member.is_active is True

    assert AuditEvent.objects.filter(action="organization.need_transitioned").count() == 2
    assert AuditEvent.objects.filter(action="organization.member_deactivated", resource_id=org.pk).exists()


@pytest.mark.django_db
def test_task3_connection_report_submission_and_privacy(client):
    donor, requester, connection = _make_accepted_connection()
    outsider = _active_user("t3.outsider@example.test", "Outsider User")
    report_url = reverse("moderation:submit_report", args=[connection.pk])

    # Non-participant gets 403
    client.force_login(outsider)
    assert client.get(report_url).status_code == 403
    assert client.post(report_url, {"reason": ReportReason.SPAM, "description": "Test"}).status_code == 403

    # Participant sees report form without private phone or email exposure
    client.force_login(requester)
    form_res = client.get(report_url)
    assert form_res.status_code == 200
    form_html = form_res.content.decode()
    assert "+8801711000011" not in form_html
    assert "donor.report@example.test" not in form_html

    # Valid report submission creates UserReport targeting the other participant
    post_res = client.post(
        report_url,
        {
            "reason": ReportReason.HARASSMENT,
            "description": "Unhelpful and rude behavior in coordination.",
        },
    )
    assert post_res.status_code == 302
    report = UserReport.objects.get(reporter=requester, reported_user=donor)
    assert report.status == ReportStatus.OPEN

    # Duplicate open report from same requester to same donor is prevented
    dup_res = client.post(
        report_url,
        {
            "reason": ReportReason.HARASSMENT,
            "description": "Duplicate attempt while open.",
        },
    )
    assert dup_res.status_code == 200
    assert UserReport.objects.filter(reporter=requester, reported_user=donor).count() == 1

    # Reported donor cannot view moderator list/detail (reporter identity stays private)
    client.force_login(donor)
    assert client.get(reverse("moderation:detail", args=[report.pk])).status_code == 403


@pytest.mark.django_db
def test_task4_superadmin_assigns_volunteer_to_report(client):
    reporter = _active_user("t4.reporter@example.test", "Reporter User")
    reported = _active_user("t4.reported@example.test", "Reported User")
    volunteer = _active_user("t4.volunteer@example.test", "Active Volunteer")
    moderator = _active_user("t4.moderator@example.test", "Moderator User")
    superadmin = _active_user("t4.super@example.test", "Super Admin", is_superuser=True)

    vol_group, _ = Group.objects.get_or_create(name=AccountRole.VOLUNTEER)
    mod_group, _ = Group.objects.get_or_create(name=AccountRole.MODERATOR)
    volunteer.groups.add(vol_group)
    moderator.groups.add(mod_group)

    report = UserReport.objects.create(
        reporter=reporter,
        reported_user=reported,
        reason=ReportReason.OTHER,
        description="Needs volunteer triage.",
    )
    assign_url = reverse("superadmin_assign_report", args=[report.pk])

    # Unauthenticated redirected to login
    assert client.post(assign_url, {"volunteer_id": str(volunteer.pk)}).status_code == 302

    # Non-superadmins denied
    for user in (reporter, volunteer, moderator):
        client.force_login(user)
        assert client.post(assign_url, {"volunteer_id": str(volunteer.pk)}).status_code == 403

    # Superadmin GET is 405
    client.force_login(superadmin)
    assert client.get(assign_url).status_code == 405

    # Empty or malformed volunteer_id returns a controlled redirect instead of HTTP 500
    for bad_id in ("", "not-a-uuid"):
        bad_res = client.post(assign_url, {"volunteer_id": bad_id})
        assert bad_res.status_code == 302
        report.refresh_from_db()
        assert report.assigned_admin is None

    # Assigning a non-volunteer user is rejected
    client.post(assign_url, {"volunteer_id": str(moderator.pk)})
    report.refresh_from_db()
    assert report.assigned_admin is None

    # Assigning an active volunteer succeeds and records audit event
    res = client.post(assign_url, {"volunteer_id": str(volunteer.pk)})
    assert res.status_code == 302
    report.refresh_from_db()
    assert report.assigned_admin == volunteer
    assert AuditEvent.objects.filter(
        action="admin.report_assigned",
        resource_id=report.pk,
    ).exists()

    # Volunteer now sees the assigned report in their queue
    client.force_login(volunteer)
    queue_res = client.get(reverse("moderation:volunteer_queue"))
    assert queue_res.status_code == 200
    assert report.get_reason_display() in queue_res.content.decode()
