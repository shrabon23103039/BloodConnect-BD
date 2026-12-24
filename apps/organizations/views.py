"""Hospital and Blood Bank institutional views."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.permissions import require_active_account
from apps.organizations.forms import (
    OrganizationBloodNeedForm,
    OrganizationInventoryForm,
    OrganizationMemberAddForm,
    OrganizationRegistrationForm,
)
from apps.organizations.models import OrganizationMemberRole
from apps.organizations.services import (
    add_organization_member,
    create_organization_need,
    deactivate_organization_member,
    get_user_organization_membership,
    register_organization,
    transition_organization_need,
    upsert_organization_inventory,
)


@login_required
@require_http_methods(["GET", "POST"])
def organization_register(request):
    require_active_account(request.user)
    existing = get_user_organization_membership(request.user)
    if existing is not None:
        return redirect("organizations:dashboard")

    form = OrganizationRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        org = register_organization(user=request.user, values=form.cleaned_data)
        messages.success(
            request,
            f"{org.name} submitted for verification. An administrator will review it shortly.",
        )
        return redirect("organizations:dashboard")
    return render(request, "organizations/register.html", {"form": form})


@login_required
def organization_dashboard(request):
    require_active_account(request.user)
    membership = get_user_organization_membership(request.user)
    if membership is None:
        return redirect("organizations:register")

    org = membership.organization
    needs = org.blood_needs.all()[:12]
    inventory = org.inventory_items.all()
    members = list(org.members.select_related("user").filter(is_active=True))
    active_admin_count = sum(
        1 for member in members if member.member_role == OrganizationMemberRole.ADMIN
    )

    return render(
        request,
        "organizations/dashboard.html",
        {
            "organization": org,
            "membership": membership,
            "is_org_admin": membership.member_role == OrganizationMemberRole.ADMIN,
            "active_admin_count": active_admin_count,
            "needs": needs,
            "inventory": inventory,
            "members": members,
            "need_form": OrganizationBloodNeedForm(),
            "inventory_form": OrganizationInventoryForm(),
            "member_form": OrganizationMemberAddForm(),
        },
    )


@login_required
@require_POST
def organization_add_need(request):
    membership = get_user_organization_membership(request.user)
    if membership is None:
        raise PermissionDenied("Organization membership is required.")
    form = OrganizationBloodNeedForm(request.POST)
    if form.is_valid():
        create_organization_need(
            user=request.user,
            organization=membership.organization,
            values=form.cleaned_data,
        )
        messages.success(request, "Blood requirement posted.")
    else:
        messages.error(request, "Please check the blood requirement details.")
    return redirect("organizations:dashboard")


@login_required
@require_POST
def organization_update_inventory(request):
    membership = get_user_organization_membership(request.user)
    if membership is None:
        raise PermissionDenied("Organization membership is required.")
    form = OrganizationInventoryForm(request.POST)
    if form.is_valid():
        upsert_organization_inventory(
            user=request.user,
            organization=membership.organization,
            blood_group=form.cleaned_data["blood_group"],
            units_available=form.cleaned_data["units_available"],
        )
        messages.success(request, "Inventory updated.")
    else:
        messages.error(request, "Please provide valid inventory units.")
    return redirect("organizations:dashboard")


@login_required
@require_POST
def organization_add_member(request):
    membership = get_user_organization_membership(request.user)
    if membership is None:
        raise PermissionDenied("Organization membership is required.")
    form = OrganizationMemberAddForm(request.POST)
    if form.is_valid():
        try:
            add_organization_member(
                actor=request.user,
                organization=membership.organization,
                target_user=form.cleaned_data["email"],
                member_role=form.cleaned_data["member_role"],
            )
        except (PermissionDenied, ValidationError) as error:
            messages.error(request, str(error))
        else:
            messages.success(request, "Staff member added.")
    else:
        messages.error(request, form.errors.get("email", ["Invalid staff details."])[0])
    return redirect("organizations:dashboard")


@login_required
@require_POST
def organization_transition_need(request, need_id, target_status):
    membership = get_user_organization_membership(request.user)
    if membership is None:
        raise PermissionDenied("Organization membership is required.")
    try:
        need = transition_organization_need(
            user=request.user,
            organization=membership.organization,
            need_id=need_id,
            target_status=target_status,
        )
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages) if hasattr(error, "messages") else str(error))
    else:
        messages.success(request, f"Blood requirement marked {need.get_status_display().lower()}.")
    return redirect("organizations:dashboard")


@login_required
@require_POST
def organization_remove_member(request, member_id):
    membership = get_user_organization_membership(request.user)
    if membership is None:
        raise PermissionDenied("Organization membership is required.")
    try:
        deactivate_organization_member(
            actor=request.user,
            organization=membership.organization,
            member_id=member_id,
        )
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages) if hasattr(error, "messages") else str(error))
    else:
        messages.success(request, "Staff member removed.")
    return redirect("organizations:dashboard")
