"""Deprecated personal BloodRequest web routes redirected to the simplified contact-request workflow."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.views.decorators.http import require_http_methods

from apps.accounts.models import AccountStatus


def _require_active(user):
    if user.account_status != AccountStatus.ACTIVE:
        raise PermissionDenied("An active account is required.")


@login_required
def request_list(request):
    _require_active(request.user)
    return redirect("connections:outgoing")


@login_required
@require_http_methods(["GET", "POST"])
def request_create(request):
    _require_active(request.user)
    messages.info(
        request,
        "Find an available donor and send a contact request directly.",
    )
    return redirect("donors:search")


@login_required
def request_detail(request, public_id):
    _require_active(request.user)
    return redirect("connections:outgoing")


@login_required
@require_http_methods(["GET", "POST"])
def request_edit(request, public_id):
    _require_active(request.user)
    return redirect("connections:outgoing")


@login_required
@require_http_methods(["GET", "POST"])
def request_transition(request, public_id, target_status):
    _require_active(request.user)
    return redirect("connections:outgoing")
