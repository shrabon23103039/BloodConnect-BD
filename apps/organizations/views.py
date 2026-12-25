"""Hospital and Blood Bank institutional views."""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.forms import RegistrationForm
from apps.accounts.models import AccountStatus, VerificationChannel, VerificationPurpose
from apps.accounts.permissions import AccountRole, has_role, require_active_account
from apps.accounts.throttling import limited_by_ip
from apps.accounts.verification import (
    VerificationDeliveryError,
    VerificationRateLimited,
    VerificationUnavailable,
    get_verification_provider,
    issue_challenge,
)
from apps.governance.models import ConsentSource, ConsentType, record_consent
from apps.organizations.forms import (
    OrganizationBloodNeedForm,
    OrganizationInventoryForm,
    OrganizationMemberAddForm,
)
from apps.organizations.invitations import accept_role_invitation, get_invitation_by_token
from apps.organizations.models import InvitationCategory, InvitationStatus, OrganizationMemberRole
from apps.organizations.services import (
    add_organization_member,
    create_organization_need,
    deactivate_organization_member,
    get_user_organization_membership,
    transition_organization_need,
    upsert_organization_inventory,
)


@login_required
@require_http_methods(["GET", "POST"])
def organization_register(request):
    """Public/self-service organization registration is disabled; invitations are required."""
    require_active_account(request.user)
    existing = get_user_organization_membership(request.user)
    if existing is not None:
        return redirect("organizations:dashboard")
    if request.method == "POST":
        raise PermissionDenied(
            "Hospital and Blood Bank accounts are invitation-only. Request an invitation from an administrator."
        )
    return render(request, "organizations/register.html", status=403)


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


@limited_by_ip(scope="invitation-accept", limit=15, window_seconds=300)
@require_http_methods(["GET", "POST"])
def accept_invitation(request, token):
    invitation = get_invitation_by_token(token)
    if invitation is None:
        return render(
            request,
            "organizations/accept_invitation.html",
            {"invitation_error": "This invitation link is invalid."},
            status=404,
        )
    if invitation.status != InvitationStatus.PENDING or invitation.is_expired:
        status_messages = {
            InvitationStatus.ACCEPTED: "This invitation has already been accepted.",
            InvitationStatus.REVOKED: "This invitation has been revoked by an administrator.",
            InvitationStatus.EXPIRED: "This invitation has expired. Ask an administrator to reissue it.",
        }
        return render(
            request,
            "organizations/accept_invitation.html",
            {
                "invitation": invitation,
                "invitation_error": status_messages.get(
                    invitation.status,
                    "This invitation is no longer valid.",
                ),
            },
            status=410,
        )

    User = get_user_model()
    existing_account = User.objects.filter(email__iexact=invitation.email).exists()
    login_next_url = f"{reverse('accounts:login')}?{urlencode({'next': request.path})}"

    if request.user.is_authenticated:
        email_matches = (request.user.email or "").strip().lower() == invitation.email
        if request.method == "POST":
            try:
                accepted = accept_role_invitation(raw_token=token, user=request.user)
            except (ValidationError, PermissionDenied) as error:
                msg = (
                    "; ".join(error.messages)
                    if hasattr(error, "messages")
                    else str(error)
                )
                messages.error(request, msg)
                return redirect("organizations:accept_invitation", token=token)
            messages.success(
                request,
                f"Your {accepted.get_category_display()} invitation has been accepted.",
            )
            if accepted.category == InvitationCategory.VOLUNTEER:
                return redirect("moderation:volunteer_queue")
            return redirect("organizations:dashboard")

        return render(
            request,
            "organizations/accept_invitation.html",
            {
                "invitation": invitation,
                "email_matches": email_matches,
                "login_next_url": login_next_url,
            },
        )

    # Unauthenticated visitor
    if existing_account:
        return render(
            request,
            "organizations/accept_invitation.html",
            {
                "invitation": invitation,
                "existing_account": True,
                "login_next_url": login_next_url,
            },
        )

    # New account registration bound to invitation.email
    post_data = None
    if request.method == "POST":
        post_data = request.POST.copy()
        post_data["identifier_type"] = "email"
        post_data["email"] = invitation.email
        post_data.pop("phone_e164", None)
    form = RegistrationForm(
        post_data,
        initial={"identifier_type": "email", "email": invitation.email},
    )
    form.fields["email"].disabled = True

    if request.method == "POST" and form.is_valid():
        try:
            get_verification_provider(VerificationChannel.EMAIL)
        except VerificationUnavailable:
            return render(request, "accounts/registration_unavailable.html", status=503)

        values = form.cleaned_data
        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    email=invitation.email,
                    display_name=values["display_name"],
                    password=values["password1"],
                )
                record_consent(
                    user=user,
                    consent_type=ConsentType.TERMS_ACCEPTED,
                    policy_version="draft-1",
                    granted=True,
                    source=ConsentSource.WEB,
                )
                record_consent(
                    user=user,
                    consent_type=ConsentType.PRIVACY_ACKNOWLEDGED,
                    policy_version="draft-1",
                    granted=True,
                    source=ConsentSource.WEB,
                )
                issue_challenge(user, VerificationPurpose.ACCOUNT)
        except (VerificationRateLimited, VerificationDeliveryError):
            messages.error(
                request,
                "Your account could not be verified right now. Please try again shortly.",
            )
            return redirect("organizations:accept_invitation", token=token)

        request.session["verification_identifier"] = invitation.email
        request.session["verification_code_only"] = True
        request.session["verification_request_submitted"] = True
        cooldown = getattr(settings, "DEVELOPMENT_VERIFICATION_SEND_COOLDOWN_SECONDS", 60)
        request.session["verification_cooldown_until"] = int(timezone.now().timestamp()) + int(cooldown)
        request.session["pending_invitation_next"] = request.path
        messages.info(
            request,
            "Enter the verification code sent to your invited email address, then sign in to complete acceptance.",
        )
        return redirect("accounts:verify")

    return render(
        request,
        "organizations/accept_invitation.html",
        {
            "invitation": invitation,
            "existing_account": False,
            "form": form,
            "login_next_url": login_next_url,
        },
    )
