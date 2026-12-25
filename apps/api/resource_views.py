"""Paginated API resource endpoints backed by existing domain services."""

from uuid import UUID

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import NotAuthenticated, NotFound, PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import SAFE_METHODS, AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import AccountRole, IsActiveAccount, has_role
from apps.accounts.throttling import limited_by_ip
from apps.connections.consumers import broadcast_chat_message
from apps.api.serializers import (
    BloodRequestOwnerReadSerializer,
    BloodRequestReadSerializer,
    BloodRequestWriteSerializer,
    ConnectionReadSerializer,
    ContactRequestCreateSerializer,
    ContactRequestDetailSerializer,
    ContactRequestReadSerializer,
    ConversationMessageReadSerializer,
    ConversationMessageWriteSerializer,
    DonorSearchSerializer,
    PaginatedBloodRequestSerializer,
    PaginatedConnectionSerializer,
    PaginatedConversationMessageSerializer,
    PaginatedContactRequestSerializer,
    PaginatedDonorSearchSerializer,
)
from apps.connections.models import Connection, ConnectionStatus, ContactRequest, ContactRequestStatus
from apps.connections.services import (
    create_contact_request,
    get_conversation_for_participant,
    get_disclosed_contact_channels,
    send_conversation_message,
    transition_connection,
    transition_contact_request,
)
from apps.connections.throttling import (
    CONNECTION_CHAT_SEND_LIMIT,
    CONNECTION_CHAT_SEND_SCOPE,
    CONNECTION_CHAT_SEND_WINDOW_SECONDS,
)
from apps.donors.models import AvailabilityStatus, DonorProfile
from apps.donors.search_forms import (
    DONOR_LOCATION_SEARCH_PARAMS,
    AdministrativeDonorSearchForm as DonorSearchForm,
)
from apps.requests.models import BloodRequest, BloodRequestStatus
from apps.requests.services import create_blood_request, transition_blood_request, update_blood_request


def _raise_validation(error):
    if getattr(error, "message_dict", None):
        raise ValidationError(error.message_dict) from error
    raise ValidationError(getattr(error, "messages", [str(error)])) from error


def _require_active(user):
    if not user.is_authenticated:
        raise NotAuthenticated("Authentication is required.")
    if not has_role(user, AccountRole.AUTHENTICATED_USER):
        raise PermissionDenied("An active account is required.")


def _connection_payload(connection, user):
    channels = None
    if (
        connection.status == ConnectionStatus.ACTIVE
        and connection.contact_request.status == ContactRequestStatus.ACCEPTED
        and connection.contact_request.recipient_id == user.pk
    ):
        channels = get_disclosed_contact_channels(
            recipient=user,
            connection_id=connection.pk,
        ) or None
    return ConnectionReadSerializer({
        "id": connection.pk,
        "status": connection.status,
        "created_at": connection.created_at,
        "contact": channels,
    }).data


class DonorSearchApiView(APIView):
    permission_classes = [AllowAny]
    pagination_class = PageNumberPagination

    @limited_by_ip(scope="api-donor-search", limit=30, window_seconds=60, api_response=True)
    @extend_schema(operation_id="donor_search_list", responses=PaginatedDonorSearchSerializer)
    def get(self, request):
        if any(name in request.query_params for name in DONOR_LOCATION_SEARCH_PARAMS):
            raise ValidationError(
                {
                    "location": [
                        "Nearby donor matching is unavailable. Use administrative area filters."
                    ]
                }
            )
        form = DonorSearchForm(request.query_params or None)
        if form.is_bound and not form.is_valid():
            raise ValidationError(form.errors)
        base_qs = DonorProfile.objects.filter(
            availability_status=AvailabilityStatus.AVAILABLE
        )
        filters = form.cleaned_data if form.is_bound else {}
        for field in (
            "blood_group", "division", "district", "upazila", "union",
            "city_corporation", "city_zone", "ward",
        ):
            value = filters.get(field)
            if value:
                base_qs = base_qs.filter(**{field: value})
        profiles = (
            base_qs.discoverable()
            .select_related(
                "division", "district", "upazila", "union",
                "city_corporation", "city_zone", "ward",
            )
            .order_by("district__name_en", "public_alias", "id")
        )
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(profiles, request, view=self)
        return paginator.get_paginated_response(DonorSearchSerializer(page, many=True).data)


class DonorDetailApiView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(operation_id="donor_search_detail", responses=DonorSearchSerializer)
    def get(self, request, donor_id):
        profile = get_object_or_404(
            DonorProfile.objects.contactable().select_related(
                "division", "district", "upazila", "union",
                "city_corporation", "city_zone", "ward",
            ),
            pk=donor_id,
            availability_status=AvailabilityStatus.AVAILABLE,
        )
        return Response(DonorSearchSerializer(profile).data)


class BloodRequestListCreateApiView(APIView):
    def get_permissions(self):
        if self.request.method in SAFE_METHODS:
            return [AllowAny()]
        return [IsAuthenticated(), IsActiveAccount()]

    @extend_schema(operation_id="blood_request_list", responses=PaginatedBloodRequestSerializer)
    def get(self, request):
        requests = BloodRequest.objects.filter(
            status=BloodRequestStatus.OPEN,
            public_listing_enabled=True,
            expires_at__gt=timezone.now(),
        ).select_related("division", "district", "upazila").order_by("-created_at", "id")
        paginator = PageNumberPagination()
        page = paginator.paginate_queryset(requests, request, view=self)
        return paginator.get_paginated_response(BloodRequestReadSerializer(page, many=True).data)

    @extend_schema(
        operation_id="blood_request_create",
        request=BloodRequestWriteSerializer,
        responses={201: BloodRequestOwnerReadSerializer},
    )
    def post(self, request):
        _require_active(request.user)
        return self._create(request)

    @limited_by_ip(
        scope="api-blood-request-create",
        limit=10,
        window_seconds=3600,
        api_response=True,
    )
    def _create(self, request):
        _require_active(request.user)
        serializer = BloodRequestWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            blood_request = create_blood_request(
                user=request.user,
                values=serializer.validated_data,
                publish=True,
            )
        except DjangoValidationError as error:
            _raise_validation(error)
        return Response(
            BloodRequestOwnerReadSerializer(blood_request).data,
            status=status.HTTP_201_CREATED,
        )


class BloodRequestDetailApiView(APIView):
    def get_permissions(self):
        if self.request.method in SAFE_METHODS:
            return [AllowAny()]
        return [IsAuthenticated(), IsActiveAccount()]

    @extend_schema(operation_id="blood_request_detail", responses=BloodRequestOwnerReadSerializer)
    def get(self, request, request_id):
        queryset = BloodRequest.objects.select_related("division", "district", "upazila").filter(
            status=BloodRequestStatus.OPEN,
            public_listing_enabled=True,
            expires_at__gt=timezone.now(),
        )
        if request.user.is_authenticated:
            _require_active(request.user)
            queryset = BloodRequest.objects.select_related(
                "division", "district", "upazila"
            ).filter(
                Q(
                    status=BloodRequestStatus.OPEN,
                    public_listing_enabled=True,
                    expires_at__gt=timezone.now(),
                )
                | Q(requester=request.user)
            )
        blood_request = get_object_or_404(queryset, pk=request_id)
        is_owner = request.user.is_authenticated and blood_request.requester_id == request.user.pk
        if is_owner:
            return Response(BloodRequestOwnerReadSerializer(blood_request).data)
        return Response(BloodRequestReadSerializer(blood_request).data)

    @limited_by_ip(
        scope="api-blood-request-update",
        limit=30,
        window_seconds=3600,
        api_response=True,
    )
    @extend_schema(
        operation_id="blood_request_update",
        request=BloodRequestWriteSerializer,
        responses=BloodRequestOwnerReadSerializer,
    )
    def patch(self, request, request_id):
        _require_active(request.user)
        serializer = BloodRequestWriteSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            blood_request = update_blood_request(
                user=request.user,
                blood_request_id=request_id,
                values=serializer.validated_data,
            )
        except (DjangoPermissionDenied, DjangoValidationError) as error:
            if isinstance(error, DjangoPermissionDenied):
                raise PermissionDenied(str(error)) from error
            _raise_validation(error)
        return Response(BloodRequestOwnerReadSerializer(blood_request).data)


class BloodRequestTransitionApiView(APIView):
    permission_classes = [IsAuthenticated, IsActiveAccount]
    transitions = {"cancel": BloodRequestStatus.CANCELLED, "close": BloodRequestStatus.FULFILLED}

    @limited_by_ip(
        scope="api-blood-request-transition",
        limit=30,
        window_seconds=3600,
        api_response=True,
    )
    @extend_schema(operation_id="blood_request_transition", request=None, responses=BloodRequestReadSerializer)
    def post(self, request, request_id, action):
        _require_active(request.user)
        target = self.transitions.get(action)
        if target is None:
            raise NotFound("Unsupported action.")
        try:
            blood_request = transition_blood_request(
                user=request.user,
                blood_request_id=request_id,
                target_status=target,
            )
        except DjangoPermissionDenied as error:
            raise PermissionDenied(str(error)) from error
        except DjangoValidationError as error:
            _raise_validation(error)
        return Response(BloodRequestReadSerializer(blood_request).data)


class ContactRequestListCreateApiView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(operation_id="contact_request_list", responses=PaginatedContactRequestSerializer)
    def get(self, request):
        _require_active(request.user)
        direction = request.query_params.get("direction")
        if direction == "incoming":
            queryset = ContactRequest.objects.filter(donor_profile__user=request.user)
        elif direction == "outgoing":
            queryset = ContactRequest.objects.filter(recipient=request.user)
        else:
            raise ValidationError({"direction": "Choose incoming or outgoing."})
        queryset = queryset.order_by("-created_at", "id")
        paginator = PageNumberPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response(ContactRequestReadSerializer(page, many=True).data)

    @limited_by_ip(
        scope="api-contact-create",
        limit=10,
        window_seconds=3600,
        api_response=True,
    )
    @extend_schema(
        operation_id="contact_request_create",
        request=ContactRequestCreateSerializer,
        responses={201: ContactRequestDetailSerializer},
    )
    def post(self, request):
        _require_active(request.user)
        serializer = ContactRequestCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            contact_request = create_contact_request(
                recipient=request.user,
                donor_profile_id=data["donor_id"],
                blood_request_id=data["blood_request_id"],
                message=data.get("message", ""),
            )
        except DjangoValidationError as error:
            _raise_validation(error)
        return Response(
            ContactRequestDetailSerializer(contact_request).data,
            status=status.HTTP_201_CREATED,
        )


def _get_contact_request_for_participant(request, contact_request_id):
    _require_active(request.user)
    contact_request = ContactRequest.objects.select_related(
        "donor_profile", "donor_profile__user"
    ).filter(pk=contact_request_id).first()
    if contact_request is None or not (
        contact_request.recipient_id == request.user.pk
        or contact_request.donor_profile.user_id == request.user.pk
    ):
        from rest_framework.exceptions import NotFound

        raise NotFound("Contact request not found.")
    return contact_request


class ContactRequestDetailApiView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(operation_id="contact_request_detail", responses=ContactRequestDetailSerializer)
    def get(self, request, contact_request_id):
        contact_request = _get_contact_request_for_participant(request, contact_request_id)
        channels = None
        if (
            contact_request.recipient_id == request.user.pk
            and contact_request.status == ContactRequestStatus.ACCEPTED
        ):
            connection = getattr(contact_request, "connection", None)
            if connection:
                channels = get_disclosed_contact_channels(
                    recipient=request.user,
                    connection_id=connection.pk,
                ) or None
        return Response(ContactRequestDetailSerializer(contact_request, context={"contact": channels}).data)



class ContactRequestTransitionApiView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="contact_request_transition",
        request=None,
        responses=ContactRequestDetailSerializer,
    )
    def post(self, request, contact_request_id, action):
        contact_request = _get_contact_request_for_participant(request, contact_request_id)
        transitions = {
            "accept": ContactRequestStatus.ACCEPTED,
            "decline": ContactRequestStatus.DECLINED,
            "cancel": ContactRequestStatus.CANCELLED,
        }
        target = transitions.get(action)
        if target is None:
            raise NotFound("Unsupported action.")
        try:
            updated = transition_contact_request(
                user=request.user,
                contact_request_id=contact_request.pk,
                target_status=target,
            )
        except DjangoPermissionDenied as error:
            raise PermissionDenied(str(error)) from error
        except DjangoValidationError as error:
            _raise_validation(error)
        channels = None
        if (
            updated.recipient_id == request.user.pk
            and updated.status == ContactRequestStatus.ACCEPTED
            and getattr(updated, "connection", None)
        ):
            channels = get_disclosed_contact_channels(
                recipient=request.user,
                connection_id=updated.connection.pk,
            ) or None
        return Response(ContactRequestDetailSerializer(updated, context={"contact": channels}).data)


class ConnectionListApiView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(operation_id="connection_list", responses=PaginatedConnectionSerializer)
    def get(self, request):
        _require_active(request.user)
        connections = Connection.objects.select_related("contact_request").filter(
            Q(contact_request__recipient=request.user)
            | Q(contact_request__donor_profile__user=request.user)
        ).order_by("-created_at", "id")
        paginator = PageNumberPagination()
        page = paginator.paginate_queryset(connections, request, view=self)
        return paginator.get_paginated_response([
            _connection_payload(connection, request.user) for connection in page
        ])


class ConnectionDetailApiView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(operation_id="connection_detail", responses=ConnectionReadSerializer)
    def get(self, request, connection_id):
        _require_active(request.user)
        connection = get_object_or_404(
            Connection.objects.select_related("contact_request", "contact_request__donor_profile"),
            Q(pk=connection_id)
            & (
                Q(contact_request__recipient=request.user)
                | Q(contact_request__donor_profile__user=request.user)
            ),
        )
        return Response(_connection_payload(connection, request.user))


def _get_conversation_for_api_participant(request, connection_id):
    _require_active(request.user)
    try:
        return get_conversation_for_participant(
            user=request.user,
            connection_id=connection_id,
        )
    except (DjangoPermissionDenied, DjangoValidationError) as error:
        raise NotFound("Conversation not found.") from error


class ConnectionMessagesApiView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="connection_messages_list",
        responses=PaginatedConversationMessageSerializer,
    )
    def get(self, request, connection_id):
        conversation = _get_conversation_for_api_participant(request, connection_id)
        messages = conversation.messages.order_by("created_at", "id")
        after_raw = (request.query_params.get("after") or "").strip()
        if after_raw:
            try:
                after_uuid = UUID(after_raw)
            except ValueError as error:
                raise ValidationError({"after": "Enter a valid message ID."}) from error
            anchor = conversation.messages.filter(pk=after_uuid).only("id", "created_at").first()
            if anchor is not None:
                messages = messages.filter(
                    Q(created_at__gt=anchor.created_at)
                    | Q(created_at=anchor.created_at, id__gt=anchor.pk)
                )
        paginator = PageNumberPagination()
        page = paginator.paginate_queryset(messages, request, view=self)
        if request.query_params.get("mark_read") == "1":
            from apps.notifications.models import (
                Notification,
                NotificationChannel,
                NotificationType,
            )

            Notification.objects.filter(
                recipient=request.user,
                notification_type=NotificationType.CONNECTION_MESSAGE,
                channel=NotificationChannel.IN_APP,
                resource_type="connection",
                resource_id=conversation.connection_id,
                read_at__isnull=True,
            ).update(read_at=timezone.now())
        serialized = ConversationMessageReadSerializer(
            page,
            many=True,
            context={"request": request},
        )
        return paginator.get_paginated_response(serialized.data)

    @limited_by_ip(
        scope=CONNECTION_CHAT_SEND_SCOPE,
        limit=CONNECTION_CHAT_SEND_LIMIT,
        window_seconds=CONNECTION_CHAT_SEND_WINDOW_SECONDS,
        api_response=True,
    )
    @extend_schema(
        operation_id="connection_message_create",
        request=ConversationMessageWriteSerializer,
        responses={201: ConversationMessageReadSerializer},
    )
    def post(self, request, connection_id):
        _get_conversation_for_api_participant(request, connection_id)
        serializer = ConversationMessageWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            message = send_conversation_message(
                user=request.user,
                connection_id=connection_id,
                body=serializer.validated_data["body"],
                idempotency_key=serializer.validated_data.get("idempotency_key"),
            )
        except DjangoPermissionDenied as error:
            raise NotFound("Conversation not found.") from error
        except DjangoValidationError as error:
            _raise_validation(error)
        broadcast_chat_message(connection_id=connection_id, message=message)
        return Response(
            ConversationMessageReadSerializer(
                message,
                context={"request": request},
            ).data,
            status=status.HTTP_201_CREATED,
        )


class ConnectionTransitionApiView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="connection_transition",
        request=None,
        responses=ConnectionReadSerializer,
    )
    def post(self, request, connection_id, action):
        _require_active(request.user)
        if action != "close":
            raise NotFound("Unsupported action.")
        try:
            connection = transition_connection(user=request.user, connection_id=connection_id)
        except DjangoPermissionDenied as error:
            raise PermissionDenied(str(error)) from error
        except DjangoValidationError as error:
            _raise_validation(error)
        connection = Connection.objects.select_related("contact_request").get(pk=connection.pk)
        return Response(_connection_payload(connection, request.user))
