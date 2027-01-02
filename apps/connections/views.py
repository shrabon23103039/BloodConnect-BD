"""Authenticated contact request pages and POST-only state actions."""

from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.models import AccountStatus
from apps.accounts.throttling import limited_by_ip
from apps.connections.forms import ContactRequestForm
from apps.donors.models import DonorProfile
from apps.donors.services import get_public_area_label
from apps.connections.models import (
    Connection,
    ConnectionStatus,
    ContactRequest,
    ContactRequestStatus,
    Message,
)
from apps.connections.services import (
    create_contact_request,
    create_direct_contact_request,
    get_conversation_for_participant,
    get_conversations_for_participant,
    get_disclosed_contact_channels,
    transition_contact_request,
)
from apps.notifications.models import (
    Notification,
    NotificationChannel,
    NotificationType,
)
from apps.requests.models import BloodRequestStatus


def _require_active_account(user):
    if user.account_status != AccountStatus.ACTIVE:
        raise PermissionDenied("An active account is required.")


@login_required
def contact_request_home(request):
    return redirect("connections:outgoing")


@login_required
def outgoing_contact_requests(request):
    _require_active_account(request.user)
    contact_requests = ContactRequest.objects.filter(
        recipient=request.user
    ).select_related("donor_profile", "donor_profile__district", "blood_request")
    return render(
        request,
        "connections/outgoing.html",
        {"contact_requests": contact_requests},
    )


@login_required
def incoming_contact_requests(request):
    _require_active_account(request.user)
    contact_requests = ContactRequest.objects.filter(
        donor_profile__user=request.user
    ).select_related("recipient", "blood_request")
    return render(
        request,
        "connections/incoming.html",
        {"contact_requests": contact_requests},
    )


@login_required
@limited_by_ip(
    scope="contact-create", limit=10, window_seconds=3600, methods={"POST"}
)
@require_http_methods(["GET", "POST"])
def create_contact_request_view(request):
    _require_active_account(request.user)
    requested_donor_id = request.GET.get("donor")
    selected_donor = None
    selected_donor_area = ""
    selected_donor_unavailable = False
    if requested_donor_id:
        try:
            selected_donor = (
                DonorProfile.objects.contactable()
                .select_related("district", "division")
                .get(pk=requested_donor_id)
            )
            selected_donor_area = get_public_area_label(selected_donor)
        except (DonorProfile.DoesNotExist, ValueError, ValidationError):
            selected_donor_unavailable = True

    if request.method == "POST":
        form = ContactRequestForm(
            request.POST,
            user=request.user,
            donor_profile_id=requested_donor_id,
        )
        if form.is_valid():
            try:
                existing_request = form.cleaned_data.get("blood_request")
                contact_request = create_direct_contact_request(
                    recipient=request.user,
                    donor_profile_id=form.cleaned_data["donor_profile"].pk,
                    blood_request_id=existing_request.pk if existing_request else None,
                    blood_group=form.cleaned_data.get("blood_group"),
                    units_requested=form.cleaned_data.get("units_requested") or 1,
                    required_at=form.cleaned_data.get("required_at"),
                    urgency=form.cleaned_data.get("urgency"),
                    facility_name=form.cleaned_data.get("facility_name", ""),
                    message=form.cleaned_data["message"],
                )
            except ValidationError as error:
                form.add_error(None, error)
            else:
                messages.success(request, "Your contact request was sent to the donor.")
                return redirect("connections:outgoing_detail", contact_request_id=contact_request.pk)
    else:
        form = ContactRequestForm(
            user=request.user,
            donor_profile_id=requested_donor_id,
        )
        if requested_donor_id and form.initial.get("donor_profile") is None:
            selected_donor_unavailable = True
    return render(
        request,
        "connections/create.html",
        {
            "form": form,
            "selected_donor": selected_donor,
            "selected_donor_area": selected_donor_area,
            "selected_donor_unavailable": selected_donor_unavailable,
        },
    )


@login_required
def outgoing_contact_request_detail(request, contact_request_id):
    _require_active_account(request.user)
    contact_request = get_object_or_404(
        ContactRequest.objects.select_related("donor_profile", "blood_request"),
        pk=contact_request_id,
        recipient=request.user,
    )
    return render(
        request,
        "connections/detail.html",
        {"contact_request": contact_request, "audience": "recipient"},
    )


@login_required
def incoming_contact_request_detail(request, contact_request_id):
    _require_active_account(request.user)
    contact_request = get_object_or_404(
        ContactRequest.objects.select_related("recipient", "blood_request"),
        pk=contact_request_id,
        donor_profile__user=request.user,
    )
    return render(
        request,
        "connections/detail.html",
        {"contact_request": contact_request, "audience": "donor"},
    )


@login_required
@require_POST
def contact_request_action(request, contact_request_id, action):
    _require_active_account(request.user)
    transitions = {
        "accept": ContactRequestStatus.ACCEPTED,
        "decline": ContactRequestStatus.DECLINED,
        "cancel": ContactRequestStatus.CANCELLED,
    }
    if action not in transitions:
        raise Http404
    contact_request = get_object_or_404(ContactRequest, pk=contact_request_id)
    try:
        contact_request = transition_contact_request(
            user=request.user,
            contact_request_id=contact_request.pk,
            target_status=transitions[action],
        )
    except ValidationError as error:
        message = error.messages[0] if getattr(error, "messages", None) else str(error)
        messages.error(request, message)
        if contact_request.recipient_id == request.user.pk:
            return redirect("connections:outgoing_detail", contact_request_id=contact_request.pk)
        return redirect("connections:incoming_detail", contact_request_id=contact_request.pk)
    if contact_request.status == ContactRequestStatus.EXPIRED:
        messages.info(request, "This contact request has expired.")
    else:
        messages.success(request, f"Contact request {contact_request.status.lower()}.")
    if contact_request.recipient_id == request.user.pk:
        return redirect("connections:outgoing_detail", contact_request_id=contact_request.pk)
    return redirect("connections:incoming_detail", contact_request_id=contact_request.pk)


@login_required
def accepted_connection_detail(request, connection_id):
    _require_active_account(request.user)
    connection = get_object_or_404(
        Connection.objects.select_related(
            "contact_request",
            "contact_request__donor_profile",
            "contact_request__blood_request",
        ),
        pk=connection_id,
    )
    try:
        channels = get_disclosed_contact_channels(
            recipient=request.user,
            connection_id=connection.pk,
        )
    except (PermissionDenied, ValidationError) as error:
        raise Http404 from error
    return render(
        request,
        "connections/connection_detail.html",
        {"connection": connection, "channels": channels},
    )


def _build_inbox_conversations(user):
    latest_messages = Message.objects.filter(
        conversation_id=OuterRef("pk")
    ).order_by("-created_at", "-pk")
    conversations = list(
        get_conversations_for_participant(user=user)
        .select_related(
            "connection__contact_request__recipient",
            "connection__contact_request__donor_profile__user",
            "connection__contact_request__blood_request",
        )
        .annotate(
            latest_message_at=Subquery(latest_messages.values("created_at")[:1]),
            latest_message_body=Subquery(latest_messages.values("body")[:1]),
        )
        .annotate(latest_activity_at=Coalesce("latest_message_at", "created_at"))
        .order_by("-latest_activity_at", "-created_at", "-pk")
    )

    unread_counts = {}
    if conversations:
        counts = (
            Notification.objects.filter(
                recipient=user,
                notification_type=NotificationType.CONNECTION_MESSAGE,
                channel=NotificationChannel.IN_APP,
                resource_type="connection",
                resource_id__in=[
                    conversation.connection_id for conversation in conversations
                ],
                read_at__isnull=True,
            )
            .values("resource_id")
            .annotate(unread_count=Count("pk"))
            .values_list("resource_id", "unread_count")
        )
        unread_counts = dict(counts)

    now = timezone.now()
    for conversation in conversations:
        conversation.unread_notification_count = unread_counts.get(
            conversation.connection_id, 0
        )
        conn = conversation.connection
        blood_req = conn.contact_request.blood_request
        conversation.is_active_chat = (
            conn.status == ConnectionStatus.ACTIVE
            and blood_req.status == BloodRequestStatus.OPEN
            and blood_req.expires_at > now
        )
    return conversations


@login_required
def connection_conversation(request, connection_id):
    _require_active_account(request.user)
    try:
        conversation = get_conversation_for_participant(
            user=request.user,
            connection_id=connection_id,
        )
    except (PermissionDenied, ValidationError) as error:
        raise Http404 from error

    connection = conversation.connection
    Notification.objects.filter(
        recipient=request.user,
        notification_type=NotificationType.CONNECTION_MESSAGE,
        channel=NotificationChannel.IN_APP,
        resource_type="connection",
        resource_id=connection.pk,
        read_at__isnull=True,
    ).update(read_at=timezone.now())
    blood_request = connection.contact_request.blood_request
    can_send = (
        connection.status == ConnectionStatus.ACTIVE
        and blood_request.status == BloodRequestStatus.OPEN
        and blood_request.expires_at > timezone.now()
    )
    contact_request = connection.contact_request
    if contact_request.recipient_id == request.user.pk:
        other_participant_name = (
            contact_request.donor_profile.user.display_name
            or "Conversation participant"
        )
    else:
        other_participant_name = (
            contact_request.recipient.display_name or "Conversation participant"
        )

    return render(
        request,
        "connections/conversation.html",
        {
            "api_url": reverse("api_v1:connection_messages", args=[connection.pk]),
            "can_send": can_send,
            "connection": connection,
            "conversations": _build_inbox_conversations(request.user),
            "active_connection_id": connection.pk,
            "other_participant_name": other_participant_name,
            "connection_status_label": (
                "Active connection" if can_send else "Read-only connection"
            ),
        },
    )


@login_required
def connection_inbox(request):
    _require_active_account(request.user)
    conversations = _build_inbox_conversations(request.user)
    return render(
        request,
        "connections/inbox.html",
        {"conversations": conversations, "active_connection_id": None},
    )
