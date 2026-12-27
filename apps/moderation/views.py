"""Least-privilege server-rendered moderation workflows."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.permissions import AccountRole, has_role, require_active_account
from apps.accounts.throttling import limited_by_ip
from apps.connections.services import get_conversation_for_participant
from apps.moderation.forms import ReportTransitionForm, UserReportForm
from apps.moderation.models import ReportStatus, UserReport
from apps.moderation.services import (
    create_user_report,
    escalate_user_report,
    get_report_for_moderator,
    get_report_for_volunteer,
    list_reports_for_moderator,
    list_reports_for_volunteer,
    transition_user_report,
)


def _authorize(request):
    if not has_role(request.user, AccountRole.MODERATOR):
        raise PermissionDenied("An explicitly authorized moderator account is required.")


@login_required
def report_list(request):
    _authorize(request)
    status = request.GET.get("status") or None
    reports = list_reports_for_moderator(moderator=request.user, status=status)
    return render(
        request,
        "moderation/report_list.html",
        {"reports": reports, "status": status, "status_choices": ReportStatus.choices},
    )


@login_required
def report_detail(request, report_id):
    _authorize(request)
    report = get_report_for_moderator(moderator=request.user, report_id=report_id)
    form = ReportTransitionForm(report=report)
    return render(request, "moderation/report_detail.html", {"report": report, "form": form})


@login_required
@require_POST
def report_transition(request, report_id):
    _authorize(request)
    report = get_object_or_404(UserReport, pk=report_id)
    form = ReportTransitionForm(request.POST, report=report)
    if form.is_valid():
        try:
            transition_user_report(
                moderator=request.user,
                report_id=report.pk,
                target_status=form.cleaned_data["status"],
                resolution_note=form.cleaned_data["resolution_note"],
            )
        except ValidationError as error:
            for field, errors in getattr(error, "message_dict", {}).items():
                for message in errors:
                    form.add_error(field if field in form.fields else None, message)
        else:
            messages.success(request, "Report status updated.")
            return redirect("moderation:detail", report_id=report.pk)
    return render(request, "moderation/report_detail.html", {"report": report, "form": form}, status=400)


def _authorize_volunteer(request):
    if not has_role(request.user, AccountRole.VOLUNTEER):
        raise PermissionDenied("An explicitly authorized volunteer account is required.")


@login_required
def volunteer_queue(request):
    _authorize_volunteer(request)
    reports = list_reports_for_volunteer(volunteer=request.user)
    return render(request, "moderation/volunteer_queue.html", {"reports": reports})


@login_required
def volunteer_report_detail(request, report_id):
    _authorize_volunteer(request)
    report = get_report_for_volunteer(volunteer=request.user, report_id=report_id)
    return render(request, "moderation/volunteer_detail.html", {"report": report})


@login_required
@require_POST
def volunteer_escalate(request, report_id):
    _authorize_volunteer(request)
    try:
        escalate_user_report(
            volunteer=request.user,
            report_id=report_id,
            escalation_note=request.POST.get("escalation_note", ""),
        )
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages) if hasattr(error, "messages") else str(error))
        return redirect("moderation:volunteer_detail", report_id=report_id)
    messages.success(request, "Report escalated to moderators.")
    return redirect("moderation:volunteer_queue")


@login_required
@limited_by_ip(
    scope="user-report-create", limit=5, window_seconds=3600, methods={"POST"}
)
@require_http_methods(["GET", "POST"])
def submit_connection_report(request, connection_id):
    require_active_account(request.user)
    conversation = get_conversation_for_participant(
        user=request.user,
        connection_id=connection_id,
    )
    connection = conversation.connection
    contact_request = connection.contact_request
    is_recipient = contact_request.recipient_id == request.user.pk
    if is_recipient:
        target_user_id = contact_request.donor_profile.user_id
        target_label = contact_request.donor_profile.public_alias or "Blood donor"
        return_url_name = "connection_detail"
    else:
        target_user_id = contact_request.recipient_id
        target_label = contact_request.recipient.display_name or "Conversation participant"
        return_url_name = "connection_conversation"

    form = UserReportForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            create_user_report(
                reporter=request.user,
                reported_user_id=target_user_id,
                reason=form.cleaned_data["reason"],
                description=form.cleaned_data["description"],
            )
        except ValidationError as error:
            for field, errors in getattr(error, "message_dict", {None: error.messages}).items():
                for message in errors:
                    form.add_error(field if field in form.fields else None, message)
        else:
            messages.success(request, "Your report has been submitted to our safety team.")
            return redirect(return_url_name, connection_id=connection.pk)

    return render(
        request,
        "moderation/submit_report.html",
        {
            "form": form,
            "connection": connection,
            "target_label": target_label,
            "return_url_name": return_url_name,
        },
    )
