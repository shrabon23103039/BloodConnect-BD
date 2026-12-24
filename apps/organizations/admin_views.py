"""Super Admin platform governance, organization verification, and role console."""

import uuid

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.models import AccountStatus
from apps.accounts.permissions import AccountRole, has_role
from apps.audit.models import AuditEvent
from apps.audit.services import record_audit_event
from apps.donors.models import DonorProfile
from apps.moderation.models import ReportStatus, UserReport
from apps.organizations.models import Organization, OrganizationVerificationStatus
from apps.organizations.services import set_organization_verification
from apps.requests.models import BloodRequest, BloodRequestStatus


def _require_superadmin(user):
    if not has_role(user, AccountRole.SUPERADMIN):
        raise PermissionDenied("Super Admin privileges are required.")


@login_required
def superadmin_console(request):
    _require_superadmin(request.user)
    User = get_user_model()
    organizations = Organization.objects.select_related("district", "created_by").order_by(
        "verification_status", "-created_at"
    )[:25]
    reports = UserReport.objects.select_related(
        "reporter", "reported_user", "assigned_admin", "escalated_by"
    ).filter(status__in=[ReportStatus.OPEN, ReportStatus.UNDER_REVIEW])[:20]
    audit_events = AuditEvent.objects.select_related("actor").order_by("-created_at")[:20]
    staff_candidates = User.objects.filter(account_status=AccountStatus.ACTIVE).order_by(
        "-created_at"
    )[:30]
    volunteers = User.objects.filter(groups__name=AccountRole.VOLUNTEER)
    moderators = User.objects.filter(groups__name=AccountRole.MODERATOR)

    metrics = {
        "active_users": User.objects.filter(account_status=AccountStatus.ACTIVE).count(),
        "discoverable_donors": DonorProfile.objects.discoverable().count(),
        "open_requests": BloodRequest.objects.filter(status=BloodRequestStatus.OPEN).count(),
        "pending_orgs": Organization.objects.filter(
            verification_status=OrganizationVerificationStatus.PENDING
        ).count(),
        "open_reports": UserReport.objects.filter(
            status__in=[ReportStatus.OPEN, ReportStatus.UNDER_REVIEW]
        ).count(),
    }
    return render(
        request,
        "organizations/superadmin_console.html",
        {
            "metrics": metrics,
            "organizations": organizations,
            "reports": reports,
            "audit_events": audit_events,
            "staff_candidates": staff_candidates,
            "volunteers": volunteers,
            "moderators": moderators,
        },
    )


@login_required
@require_POST
def superadmin_verify_org(request, org_id, action):
    _require_superadmin(request.user)
    mapping = {
        "verify": OrganizationVerificationStatus.VERIFIED,
        "suspend": OrganizationVerificationStatus.SUSPENDED,
    }
    if action not in mapping:
        raise PermissionDenied("Invalid verification action.")
    org = set_organization_verification(
        admin_user=request.user,
        organization_id=org_id,
        target_status=mapping[action],
    )
    messages.success(request, f"{org.name} marked {org.get_verification_status_display()}.")
    return redirect("superadmin_console")


@login_required
@require_POST
def superadmin_assign_role(request):
    _require_superadmin(request.user)
    User = get_user_model()
    user_id = request.POST.get("user_id")
    role = request.POST.get("role")
    mode = request.POST.get("mode", "grant")
    if role not in {AccountRole.VOLUNTEER, AccountRole.MODERATOR}:
        raise PermissionDenied("Only Volunteer or Moderator roles can be assigned here.")
    target = get_object_or_404(User, pk=user_id, account_status=AccountStatus.ACTIVE)
    group, _ = Group.objects.get_or_create(name=role)
    if mode == "revoke":
        target.groups.remove(group)
        messages.success(request, f"Removed {role} from {target.display_name}.")
    else:
        target.groups.add(group)
        messages.success(request, f"Granted {role} to {target.display_name}.")
    record_audit_event(
        actor=request.user,
        action="admin.role_updated",
        resource_type="user",
        resource_id=target.pk,
        metadata={"reason_code": f"{mode.upper()}_{role}"},
    )
    return redirect("superadmin_console")


@login_required
@require_POST
def superadmin_assign_report(request, report_id):
    _require_superadmin(request.user)
    raw_volunteer_id = (request.POST.get("volunteer_id") or "").strip()
    try:
        volunteer_uuid = uuid.UUID(raw_volunteer_id)
    except (ValueError, TypeError):
        messages.error(request, "Select a valid volunteer.")
        return redirect("superadmin_console")

    User = get_user_model()
    with transaction.atomic():
        report = get_object_or_404(UserReport.objects.select_for_update(), pk=report_id)
        if report.status not in {ReportStatus.OPEN, ReportStatus.UNDER_REVIEW}:
            messages.error(request, "Closed reports cannot be assigned.")
            return redirect("superadmin_console")

        volunteer = get_object_or_404(User, pk=volunteer_uuid)
        if not has_role(volunteer, AccountRole.VOLUNTEER):
            messages.error(request, "Selected user is not an active volunteer.")
            return redirect("superadmin_console")

        report.assigned_admin = volunteer
        report.save(update_fields=["assigned_admin"])
        record_audit_event(
            actor=request.user,
            action="admin.report_assigned",
            resource_type="user_report",
            resource_id=report.pk,
            metadata={"to_status": report.status, "reason_code": "ASSIGNED_TO_VOLUNTEER"},
        )
    messages.success(request, f"Report assigned to {volunteer.display_name}.")
    return redirect("superadmin_console")
