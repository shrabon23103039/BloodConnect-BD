"""Expose only whether backend Google OAuth is configured and role flags."""

from django.conf import settings

from apps.accounts.models import AccountStatus
from apps.accounts.permissions import AccountRole
from apps.donors.models import DonorProfile


def google_oauth(request):
    return {"google_oauth_enabled": settings.GOOGLE_OAUTH_ENABLED}


def role_flags(request):
    user = getattr(request, "user", None)
    if not getattr(user, "is_authenticated", False) or getattr(
        user, "account_status", None
    ) != AccountStatus.ACTIVE:
        return {
            "is_volunteer": False,
            "is_moderator": False,
            "is_organization_user": False,
            "is_superadmin": False,
            "has_donor_profile": False,
        }
    group_names = set(user.groups.values_list("name", flat=True))
    return {
        "is_volunteer": AccountRole.VOLUNTEER in group_names,
        "is_moderator": AccountRole.MODERATOR in group_names,
        "is_organization_user": AccountRole.ORGANIZATION_USER in group_names,
        "is_superadmin": bool(getattr(user, "is_superuser", False)),
        "has_donor_profile": DonorProfile.objects.filter(user=user).exists(),
    }
