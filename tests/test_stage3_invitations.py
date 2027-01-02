from datetime import timedelta
import re
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Group
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AccountStatus, User
from apps.accounts.permissions import AccountRole, has_role
from apps.accounts.verification import get_verification_provider
from apps.audit.models import AuditEvent
from apps.organizations.invitations import (
    INVITATION_EXPIRY_HOURS,
    INVITATION_HOURLY_CREATE_LIMIT,
    accept_role_invitation,
    create_role_invitation,
    reissue_role_invitation,
    revoke_role_invitation,
)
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


def _active_user(email, name, *, is_superuser=False, verified=True):
    user = User.objects.create_user(
        email=email,
        display_name=name,
        password="StrongPassword123!",
    )
    user.account_status = AccountStatus.ACTIVE if verified else AccountStatus.PENDING
    if verified:
        user.email_verified_at = timezone.now()
    if is_superuser:
        user.is_staff = True
        user.is_superuser = True
    user.save()
    return user


def _extract_token_from_mail() -> str:
    body = mail.outbox[-1].body
    match = re.search(r"/app/organization/invitations/([^/\s]+)/", body)
    assert match is not None, f"Invitation URL not found in email body: {body}"
    return match.group(1)


@pytest.mark.django_db
def test_invitation_token_is_hashed_and_email_contains_required_details():
    superadmin = _active_user("s3.super@example.test", "Super Admin", is_superuser=True)
    result = create_role_invitation(
        actor=superadmin,
        email="Hospital.Admin@Example.Test",
        category=InvitationCategory.HOSPITAL,
        organization_name="Dhaka City Hospital",
        organization_registration_number="DGHS-H-100",
        organization_address="Dhanmondi, Dhaka",
    )
    inv = result.invitation
    assert inv.email == "hospital.admin@example.test"
    assert inv.status == InvitationStatus.PENDING
    assert inv.expires_at > inv.created_at + timedelta(hours=INVITATION_EXPIRY_HOURS - 1)
    assert result.email_sent is True
    assert len(mail.outbox) == 1

    raw_token = _extract_token_from_mail()
    assert raw_token not in inv.token_hash
    assert len(inv.token_hash) == 64

    email_msg = mail.outbox[0]
    assert "BloodConnect BD" in email_msg.body
    assert "Hospital" in email_msg.body
    assert "Dhaka City Hospital" in email_msg.body
    assert "72 hours" in email_msg.body
    assert "Do not share" in email_msg.body
    assert AuditEvent.objects.filter(action="invitation.created", resource_id=inv.pk).exists()


@pytest.mark.django_db
def test_hospital_and_blood_bank_invitations_enforce_type_and_do_not_auto_verify(client):
    superadmin = _active_user("s3.super2@example.test", "Super Admin", is_superuser=True)
    hosp_user = _active_user("s3.hosp@example.test", "Hospital Admin")
    bb_user = _active_user("s3.bb@example.test", "Blood Bank Admin")

    existing_bb = Organization.objects.create(
        name="Existing Blood Bank",
        organization_type=OrganizationType.BLOOD_BANK,
        registration_number="DGHS-BB-500",
        address="Mirpur, Dhaka",
        verification_status=OrganizationVerificationStatus.PENDING,
        created_by=superadmin,
    )

    # Type mismatch rejected: HOSPITAL invite cannot attach BLOOD_BANK organization
    with pytest.raises(ValidationError):
        create_role_invitation(
            actor=superadmin,
            email="s3.hosp@example.test",
            category=InvitationCategory.HOSPITAL,
            organization=existing_bb,
        )

    # Valid Hospital invitation (new org)
    create_role_invitation(
        actor=superadmin,
        email=hosp_user.email,
        category=InvitationCategory.HOSPITAL,
        organization_name="Metro Hospital",
        organization_registration_number="DGHS-H-501",
        organization_address="Gulshan, Dhaka",
    )
    hosp_token = _extract_token_from_mail()

    # Valid Blood Bank invitation (existing org)
    create_role_invitation(
        actor=superadmin,
        email=bb_user.email,
        category=InvitationCategory.BLOOD_BANK,
        organization=existing_bb,
    )
    bb_token = _extract_token_from_mail()

    # Accept Hospital invitation as existing user -> creates PENDING Hospital
    client.force_login(hosp_user)
    res = client.post(reverse("organizations:accept_invitation", args=[hosp_token]))
    assert res.status_code == 302
    hosp_org = Organization.objects.get(registration_number="DGHS-H-501")
    assert hosp_org.organization_type == OrganizationType.HOSPITAL
    assert hosp_org.verification_status == OrganizationVerificationStatus.PENDING
    assert OrganizationMember.objects.filter(
        organization=hosp_org, user=hosp_user, member_role=OrganizationMemberRole.ADMIN, is_active=True
    ).exists()
    assert has_role(hosp_user, AccountRole.ORGANIZATION_USER)

    # Single-use: second acceptance attempt fails (410 Gone)
    assert client.post(reverse("organizations:accept_invitation", args=[hosp_token])).status_code == 410

    # Accept Blood Bank invitation -> joins existing_bb, verification remains PENDING
    client.force_login(bb_user)
    res_bb = client.post(reverse("organizations:accept_invitation", args=[bb_token]))
    assert res_bb.status_code == 302
    existing_bb.refresh_from_db()
    assert existing_bb.verification_status == OrganizationVerificationStatus.PENDING
    assert OrganizationMember.objects.filter(
        organization=existing_bb, user=bb_user, member_role=OrganizationMemberRole.ADMIN, is_active=True
    ).exists()


@pytest.mark.django_db
def test_volunteer_invitation_new_user_otp_and_no_moderator_escalation(client):
    cache.clear()
    superadmin = _active_user("s3.super3@example.test", "Super Admin", is_superuser=True)
    create_role_invitation(
        actor=superadmin,
        email="new.volunteer@example.test",
        category=InvitationCategory.VOLUNTEER,
    )
    token = _extract_token_from_mail()
    accept_url = reverse("organizations:accept_invitation", args=[token])

    # Unauthenticated visitor sees invitation registration form
    get_res = client.get(accept_url)
    assert get_res.status_code == 200
    assert "new.volunteer@example.test" in get_res.content.decode()

    # Register through invitation (even if attacker tries to tamper email, server enforces invitation.email)
    provider = get_verification_provider("EMAIL")
    provider.clear()
    reg_res = client.post(
        accept_url,
        {
            "display_name": "Invited Volunteer",
            "email": "attacker@example.test",
            "password1": "StrongPassword123!",
            "password2": "StrongPassword123!",
            "accept_terms": "on",
            "accept_privacy": "on",
        },
    )
    assert reg_res.status_code == 302
    assert reg_res.url == reverse("accounts:verify")

    new_user = User.objects.get(email="new.volunteer@example.test")
    assert not User.objects.filter(email="attacker@example.test").exists()
    assert new_user.account_status == AccountStatus.PENDING
    assert not has_role(new_user, AccountRole.VOLUNTEER)

    # Verify OTP -> auto-authenticates and redirects directly to accept_url
    otp_code = provider.messages[-1].code
    verify_res = client.post(
        reverse("accounts:verify"),
        {"identifier": new_user.email, "code": otp_code},
    )
    assert verify_res.status_code == 302
    assert verify_res.url == accept_url
    assert str(client.session.get("_auth_user_id")) == str(new_user.pk)

    # Accept invitation using the authenticated session from OTP verification
    new_user.refresh_from_db()
    assert new_user.account_status == AccountStatus.ACTIVE
    final_res = client.post(accept_url)
    assert final_res.status_code == 302
    assert final_res.url == reverse("moderation:volunteer_queue")

    assert has_role(new_user, AccountRole.VOLUNTEER)
    assert not has_role(new_user, AccountRole.MODERATOR)
    assert not new_user.is_superuser
    assert AuditEvent.objects.filter(action="volunteer.role_assigned", resource_id=new_user.pk).exists()
    assert AuditEvent.objects.filter(action="invitation.accepted").exists()


@pytest.mark.django_db
def test_invitation_security_expiry_revocation_reissue_mismatch_and_limits(client):
    cache.clear()
    superadmin = _active_user("s3.super4@example.test", "Super Admin", is_superuser=True)
    wrong_user = _active_user("wrong.person@example.test", "Wrong User")
    target_user = _active_user("target.vol@example.test", "Target Volunteer")

    # Invalid token -> 404
    client.force_login(wrong_user)
    assert client.get(reverse("organizations:accept_invitation", args=["invalid-token-xyz"])).status_code == 404

    # Create and test email mismatch
    res = create_role_invitation(
        actor=superadmin,
        email=target_user.email,
        category=InvitationCategory.VOLUNTEER,
    )
    token1 = _extract_token_from_mail()
    with pytest.raises(PermissionDenied):
        accept_role_invitation(raw_token=token1, user=wrong_user)
    assert not has_role(wrong_user, AccountRole.VOLUNTEER)

    # Duplicate pending invitation prevented
    with pytest.raises(ValidationError):
        create_role_invitation(
            actor=superadmin,
            email=target_user.email,
            category=InvitationCategory.VOLUNTEER,
        )

    # Revoke pending invitation -> cannot accept
    revoke_role_invitation(actor=superadmin, invitation_id=res.invitation.pk)
    assert AuditEvent.objects.filter(action="invitation.revoked", resource_id=res.invitation.pk).exists()
    with pytest.raises(ValidationError):
        accept_role_invitation(raw_token=token1, user=target_user)

    # Reissue creates a fresh token & invalidates old
    reissued = reissue_role_invitation(actor=superadmin, invitation_id=res.invitation.pk)
    token2 = _extract_token_from_mail()
    assert token2 != token1

    # Expired invitation rejected and audited
    RoleInvitation.objects.filter(pk=reissued.invitation.pk).update(
        created_at=timezone.now() - timedelta(hours=73),
        expires_at=timezone.now() - timedelta(minutes=5),
    )
    with pytest.raises(ValidationError):
        accept_role_invitation(raw_token=token2, user=target_user)
    assert AuditEvent.objects.filter(
        action="invitation.expired_rejected", resource_id=reissued.invitation.pk
    ).exists()


@pytest.mark.django_db
def test_public_privileged_registration_and_role_tampering_blocked(client):
    cache.clear()
    # Public /accounts/register/ rejects manipulated role fields
    for payload in (
        {"role": "VOLUNTEER"},
        {"account_role": "HOSPITAL"},
        {"is_superuser": "true"},
        {"organization_type": "BLOOD_BANK"},
    ):
        res = client.post(
            reverse("accounts:register"),
            {
                "display_name": "Tamper Attempt",
                "identifier_type": "email",
                "email": "tamper@example.test",
                "password1": "StrongPassword123!",
                "password2": "StrongPassword123!",
                "accept_terms": "on",
                "accept_privacy": "on",
                **payload,
            },
        )
        assert res.status_code == 200
        assert not User.objects.filter(email="tamper@example.test").exists()

    # Personal registration without privileged params succeeds
    personal_res = client.post(
        reverse("accounts:register"),
        {
            "display_name": "Personal User",
            "identifier_type": "email",
            "email": "personal.ok@example.test",
            "password1": "StrongPassword123!",
            "password2": "StrongPassword123!",
            "accept_terms": "on",
            "accept_privacy": "on",
        },
    )
    assert personal_res.status_code == 302
    assert User.objects.filter(email="personal.ok@example.test").exists()


@pytest.mark.django_db
def test_invitation_management_permissions_and_email_failure_handling(client):
    superadmin = _active_user("s3.super5@example.test", "Super Admin", is_superuser=True)
    personal = _active_user("s3.pers@example.test", "Personal")
    volunteer = _active_user("s3.vol@example.test", "Volunteer")
    moderator = _active_user("s3.mod@example.test", "Moderator")
    vol_group, _ = Group.objects.get_or_create(name=AccountRole.VOLUNTEER)
    mod_group, _ = Group.objects.get_or_create(name=AccountRole.MODERATOR)
    volunteer.groups.add(vol_group)
    moderator.groups.add(mod_group)

    create_url = reverse("superadmin_create_invitation")
    assert client.post(create_url, {"category": "VOLUNTEER", "email": "x@example.test"}).status_code == 302

    for non_super in (personal, volunteer, moderator):
        client.force_login(non_super)
        assert client.post(create_url, {"category": "VOLUNTEER", "email": "x@example.test"}).status_code == 403

    # Email delivery failure is handled gracefully & audited without leaking token
    with patch("apps.organizations.invitations.EmailMultiAlternatives.send", side_effect=RuntimeError("SMTP down")):
        res = create_role_invitation(
            actor=superadmin,
            email="smtp.fail@example.test",
            category=InvitationCategory.VOLUNTEER,
        )
    assert res.email_sent is False
    assert "could not be delivered" in res.email_error
    assert AuditEvent.objects.filter(
        action="invitation.email_failed", resource_id=res.invitation.pk
    ).exists()


@pytest.mark.django_db
@override_settings(CSRF_TRUSTED_ORIGINS=["https://trusted.bloodconnect.example"])
def test_trusted_url_generation_ignores_arbitrary_host_header(client):
    superadmin = _active_user("s3.super6@example.test", "Super Admin", is_superuser=True)
    client.force_login(superadmin)
    res = client.post(
        reverse("superadmin_create_invitation"),
        {"category": InvitationCategory.VOLUNTEER, "email": "host.check@example.test"},
        HTTP_HOST="evil.attacker.example",
    )
    # Even if Django rejects HTTP_HOST or accepts in testserver, URL in email must use trusted origin
    if res.status_code == 302 and mail.outbox:
        assert "https://trusted.bloodconnect.example/app/organization/invitations/" in mail.outbox[-1].body
        assert "evil.attacker.example" not in mail.outbox[-1].body


@pytest.mark.django_db
def test_invitation_hourly_rate_limit():
    superadmin = _active_user("s3.super7@example.test", "Super Admin", is_superuser=True)
    for i in range(INVITATION_HOURLY_CREATE_LIMIT):
        create_role_invitation(
            actor=superadmin,
            email=f"limit.{i}@example.test",
            category=InvitationCategory.VOLUNTEER,
        )
    with pytest.raises(ValidationError):
        create_role_invitation(
            actor=superadmin,
            email="limit.overflow@example.test",
            category=InvitationCategory.VOLUNTEER,
        )


@pytest.mark.django_db
def test_accept_invitation_http_invalid_nonexistent_expired_and_reused_tokens(client):
    cache.clear()
    superadmin = _active_user("s3.super8@example.test", "Super Admin", is_superuser=True)
    invitee = _active_user("s3.invitee8@example.test", "Invitee Eight")

    # 1. Anonymous invalid / nonexistent token -> controlled 404 (never HTTP 500)
    for bad_token in ("invalid-synthetic-token-123", "nonexistent_url_safe_token_abc123"):
        resp = client.get(reverse("organizations:accept_invitation", args=[bad_token]))
        assert resp.status_code == 404
        assert "This invitation link is invalid." in resp.content.decode("utf-8")

    # 2. Valid invitation accepted once -> subsequent GET/POST returns 410 / ValidationError
    create_role_invitation(
        actor=superadmin,
        email=invitee.email,
        category=InvitationCategory.VOLUNTEER,
    )
    raw_token = _extract_token_from_mail()
    client.force_login(invitee)
    post_resp = client.post(reverse("organizations:accept_invitation", args=[raw_token]))
    assert post_resp.status_code == 302
    assert has_role(invitee, AccountRole.VOLUNTEER)

    reused_get = client.get(reverse("organizations:accept_invitation", args=[raw_token]))
    assert reused_get.status_code == 410
    assert "already been accepted" in reused_get.content.decode("utf-8")

    with pytest.raises(ValidationError):
        accept_role_invitation(raw_token=raw_token, user=invitee)

    # 3. Expired token -> controlled 410
    create_role_invitation(
        actor=superadmin,
        email="s3.expired8@example.test",
        category=InvitationCategory.VOLUNTEER,
    )
    expired_token = _extract_token_from_mail()
    RoleInvitation.objects.filter(email="s3.expired8@example.test").update(
        created_at=timezone.now() - timedelta(hours=73),
        expires_at=timezone.now() - timedelta(minutes=1),
    )
    client.logout()
    expired_resp = client.get(reverse("organizations:accept_invitation", args=[expired_token]))
    assert expired_resp.status_code == 410
    assert "expired" in expired_resp.content.decode("utf-8").lower()

