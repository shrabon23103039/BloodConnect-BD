"""Explicit allowlisted serializers for versioned API resources."""

from rest_framework import serializers

from apps.connections.models import ContactRequest, Message
from apps.donors.models import DonorProfile
from apps.requests.models import BloodRequest


class TokenObtainSerializer(serializers.Serializer):
    identifier = serializers.CharField(max_length=254)
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class RefreshTokenSerializer(serializers.Serializer):
    refresh_token = serializers.CharField(write_only=True, min_length=32, max_length=128)


class TokenPairSerializer(serializers.Serializer):
    access_token = serializers.CharField()
    refresh_token = serializers.CharField()
    token_type = serializers.CharField()
    expires_in = serializers.IntegerField()


class BloodRequestWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = BloodRequest
        fields = (
            "blood_group",
            "units_requested",
            "required_at",
            "division",
            "district",
            "upazila",
            "facility_name",
            "facility_address",
            "urgency",
            "description",
            "public_listing_enabled",
            "expires_at",
        )


class ContactRequestCreateSerializer(serializers.Serializer):
    donor_id = serializers.UUIDField()
    blood_request_id = serializers.UUIDField()
    message = serializers.CharField(required=False, allow_blank=True, max_length=500)


class ContactRequestDetailSerializer(serializers.ModelSerializer):
    contact = serializers.SerializerMethodField()

    class Meta:
        model = ContactRequest
        fields = ("id", "status", "created_at", "expires_at", "message", "contact")
        read_only_fields = fields

    def get_contact(self, _instance) -> dict[str, str] | None:
        return self.context.get("contact")


class ConnectionReadSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    status = serializers.CharField()
    created_at = serializers.DateTimeField()
    contact = serializers.DictField(allow_null=True)


class ConversationMessageWriteSerializer(serializers.ModelSerializer):
    idempotency_key = serializers.UUIDField(required=False, allow_null=True, write_only=True)

    class Meta:
        model = Message
        fields = ("body", "idempotency_key")
        extra_kwargs = {
            "body": {
                "write_only": True,
                "trim_whitespace": False,
            },
        }

    def validate(self, attrs):
        unknown_fields = set(self.initial_data.keys()) - {"body", "idempotency_key"}
        if unknown_fields:
            raise serializers.ValidationError(
                {"non_field_errors": ["Only a text body is accepted."]}
            )
        if not isinstance(self.initial_data.get("body"), str):
            raise serializers.ValidationError(
                {"body": ["Enter a text message."]}
            )
        return attrs


class ConversationMessageReadSerializer(serializers.ModelSerializer):
    is_mine = serializers.SerializerMethodField()

    class Meta:
        model = Message
        fields = ("id", "body", "created_at", "is_mine")
        read_only_fields = fields

    def get_is_mine(self, message) -> bool:
        request = self.context.get("request")
        return bool(request and message.author_id == request.user.pk)


class DonorSearchSerializer(serializers.ModelSerializer):
    division = serializers.CharField(source="division.name_en", read_only=True, allow_null=True, default=None)
    district = serializers.CharField(source="district.name_en", read_only=True, allow_null=True, default=None)
    upazila = serializers.CharField(source="upazila.name_en", read_only=True, allow_null=True)
    union = serializers.CharField(source="union.name_en", read_only=True, allow_null=True)
    city_corporation = serializers.CharField(source="city_corporation.name_en", read_only=True, allow_null=True)
    city_zone = serializers.CharField(source="city_zone.name_en", read_only=True, allow_null=True)
    ward = serializers.CharField(source="ward.name_en", read_only=True, allow_null=True)

    class Meta:
        model = DonorProfile
        fields = (
            "id",
            "public_alias",
            "blood_group",
            "availability_status",
            "division",
            "district",
            "upazila",
            "union",
            "city_corporation",
            "city_zone",
            "ward",
        )
        read_only_fields = fields


class BloodRequestReadSerializer(serializers.ModelSerializer):
    division = serializers.SerializerMethodField()
    district = serializers.SerializerMethodField()
    upazila = serializers.SerializerMethodField()
    request_location_label = serializers.SerializerMethodField()

    class Meta:
        model = BloodRequest
        fields = (
            "id",
            "blood_group",
            "units_requested",
            "required_at",
            "division",
            "district",
            "upazila",
            "request_location_label",
            "urgency",
            "status",
            "expires_at",
            "created_at",
        )
        read_only_fields = fields

    def _legacy_location_name(self, instance, field_name):
        if instance.request_location_latitude is not None:
            return None
        location = getattr(instance, field_name)
        return location.name_en if location else None

    def get_division(self, instance) -> str | None:
        return self._legacy_location_name(instance, "division")

    def get_district(self, instance) -> str | None:
        return self._legacy_location_name(instance, "district")

    def get_upazila(self, instance) -> str | None:
        return self._legacy_location_name(instance, "upazila")

    def get_request_location_label(self, instance) -> str | None:
        # User-submitted map labels are not authoritative and may be exact
        # addresses. Keep them out of public API responses until a reviewed
        # server-side generalization source is available.
        return None


class BloodRequestOwnerReadSerializer(BloodRequestReadSerializer):
    class Meta(BloodRequestReadSerializer.Meta):
        fields = BloodRequestReadSerializer.Meta.fields + (
            "facility_name",
            "facility_address",
            "description",
            "public_listing_enabled",
        )

    def get_request_location_label(self, instance) -> str | None:
        return instance.request_location_label or None


class ContactRequestReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContactRequest
        fields = ("id", "status", "created_at", "expires_at")
        read_only_fields = fields


class PaginatedDonorSearchSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = DonorSearchSerializer(many=True)


class PaginatedBloodRequestSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = BloodRequestReadSerializer(many=True)


class PaginatedContactRequestSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = ContactRequestReadSerializer(many=True)


class PaginatedConnectionSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = ConnectionReadSerializer(many=True)


class PaginatedConversationMessageSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = ConversationMessageReadSerializer(many=True)
