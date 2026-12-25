from decimal import Decimal, InvalidOperation
import math
import uuid

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q

from apps.donors.models import AvailabilityStatus, BloodGroup
from apps.locations.models import Location, LocationLevel

DONOR_LOCATION_SEARCH_PARAMS = frozenset({"latitude", "longitude", "radius_km"})

DONOR_SEARCH_RADIUS_CHOICES = [
    ("5", "5 km"),
    ("10", "10 km"),
    ("20", "20 km"),
    ("50", "50 km"),
]
DEFAULT_DONOR_SEARCH_RADIUS_KM = "10"
VALID_DONOR_SEARCH_RADII = frozenset(choice[0] for choice in DONOR_SEARCH_RADIUS_CHOICES)


class DonorSearchForm(forms.Form):
    blood_group = forms.ChoiceField(
        required=False,
        choices=[("", "Any blood group"), *BloodGroup.choices],
    )
    availability = forms.ChoiceField(
        required=False,
        choices=[("", "Available donors"), (AvailabilityStatus.AVAILABLE, "Available")],
    )
    location_label = forms.CharField(
        required=False,
        max_length=180,
        label="Location",
        widget=forms.TextInput(
            attrs={
                "placeholder": "Search hospital, landmark, or area",
                "autocomplete": "off",
                "data-role": "location-input",
            }
        ),
    )
    place_id = forms.CharField(
        required=False,
        max_length=256,
        widget=forms.HiddenInput(attrs={"data-role": "place-id"}),
    )
    latitude = forms.DecimalField(
        required=False,
        max_digits=11,
        decimal_places=8,
        min_value=Decimal("-90"),
        max_value=Decimal("90"),
        widget=forms.HiddenInput(attrs={"data-role": "latitude"}),
    )
    longitude = forms.DecimalField(
        required=False,
        max_digits=11,
        decimal_places=8,
        min_value=Decimal("-180"),
        max_value=Decimal("180"),
        widget=forms.HiddenInput(attrs={"data-role": "longitude"}),
    )
    radius_km = forms.ChoiceField(
        required=False,
        choices=[("", "Any radius"), *DONOR_SEARCH_RADIUS_CHOICES],
        widget=forms.HiddenInput(attrs={"data-role": "radius-input"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["blood_group"].widget.attrs.setdefault("class", "form-select")
        self.fields["availability"].widget.attrs.setdefault("class", "form-select")
        self.fields["location_label"].widget.attrs.setdefault("class", "form-control")

    def clean_location_label(self):
        return (self.cleaned_data.get("location_label") or "").strip()

    def clean_place_id(self):
        return (self.cleaned_data.get("place_id") or "").strip()

    def clean_latitude(self):
        value = self.cleaned_data.get("latitude")
        if value is not None:
            try:
                if not math.isfinite(float(value)):
                    raise ValidationError("Enter a valid latitude.")
            except (TypeError, ValueError, InvalidOperation) as error:
                raise ValidationError("Enter a valid latitude.") from error
        return value

    def clean_longitude(self):
        value = self.cleaned_data.get("longitude")
        if value is not None:
            try:
                if not math.isfinite(float(value)):
                    raise ValidationError("Enter a valid longitude.")
            except (TypeError, ValueError, InvalidOperation) as error:
                raise ValidationError("Enter a valid longitude.") from error
        return value

    def clean(self):
        cleaned = super().clean()
        if self.errors:
            return cleaned

        lat = cleaned.get("latitude")
        lng = cleaned.get("longitude")
        label = cleaned.get("location_label", "")
        place_id = cleaned.get("place_id", "")
        radius_km = cleaned.get("radius_km", "")

        if (lat is None) != (lng is None):
            raise ValidationError(
                "Select a valid location from Google search or clear the location filter."
            )

        if (label or place_id) and (lat is None or lng is None):
            raise ValidationError(
                "Select a suggested place or address from Google search so we can match nearby donors."
            )

        if lat is not None and lng is not None:
            if not radius_km:
                cleaned["radius_km"] = DEFAULT_DONOR_SEARCH_RADIUS_KM
            elif radius_km not in VALID_DONOR_SEARCH_RADII:
                raise ValidationError("Select a supported search radius.")

        return cleaned


class AdministrativeDonorSearchForm(forms.Form):
    """Preserved administrative-area search form for API v1 compatibility."""

    blood_group = forms.ChoiceField(
        required=False,
        choices=[("", "Any blood group"), *BloodGroup.choices],
    )
    division = forms.ModelChoiceField(
        required=False,
        queryset=Location.objects.none(),
        empty_label="Any division",
    )
    district = forms.ModelChoiceField(
        required=False,
        queryset=Location.objects.none(),
        empty_label="Any district",
    )
    upazila = forms.ModelChoiceField(
        required=False,
        queryset=Location.objects.none(),
        empty_label="Any upazila",
    )
    union = forms.ModelChoiceField(required=False, queryset=Location.objects.none(), empty_label="Any union")
    city_corporation = forms.ModelChoiceField(required=False, queryset=Location.objects.none(), empty_label="Any city corporation")
    city_zone = forms.ModelChoiceField(required=False, queryset=Location.objects.none(), empty_label="Any city zone")
    ward = forms.ModelChoiceField(required=False, queryset=Location.objects.none(), empty_label="Any ward")
    availability = forms.ChoiceField(
        required=False,
        choices=[("", "Available donors"), (AvailabilityStatus.AVAILABLE, "Available")],
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        active = Location.objects.filter(is_active=True)
        self.fields["division"].queryset = active.filter(
            level=LocationLevel.DIVISION
        ).order_by("name_en")
        division_id = self._selected_parent_id("division")
        self.fields["district"].queryset = active.filter(
            level=LocationLevel.DISTRICT,
            parent_id=division_id,
            parent__level=LocationLevel.DIVISION,
            parent__is_active=True,
        ).order_by("name_en") if division_id else Location.objects.none()
        district_id = self._selected_parent_id("district")
        self.fields["upazila"].queryset = active.filter(
            level=LocationLevel.UPAZILA,
            parent_id=district_id,
            parent__level=LocationLevel.DISTRICT,
            parent__is_active=True,
            parent__parent__level=LocationLevel.DIVISION,
            parent__parent__is_active=True,
        ).order_by("name_en") if district_id else Location.objects.none()
        upazila_id = self._selected_parent_id("upazila")
        self.fields["union"].queryset = active.filter(
            level=LocationLevel.UNION,
            parent_id=upazila_id,
            parent__is_active=True,
            parent__parent__is_active=True,
            parent__parent__parent__is_active=True,
        ).order_by("name_en") if upazila_id else Location.objects.none()
        self.fields["city_corporation"].queryset = active.filter(
            level=LocationLevel.CITY_CORPORATION,
            parent_id=district_id,
            parent__is_active=True,
            parent__parent_id=division_id,
            parent__parent__is_active=True,
        ).order_by("name_en") if district_id and division_id else Location.objects.none()
        city_id = self._selected_parent_id("city_corporation")
        self.fields["city_zone"].queryset = active.filter(
            level=LocationLevel.ZONE,
            parent_id=city_id,
            parent__is_active=True,
            parent__parent__is_active=True,
            parent__parent__parent__is_active=True,
        ).order_by("name_en") if city_id else Location.objects.none()
        zone_id = self._selected_parent_id("city_zone")
        if city_id:
            ward_queryset = active.filter(
                level=LocationLevel.WARD,
                parent__is_active=True,
                parent__parent__is_active=True,
                parent__parent__parent__is_active=True,
            ).filter(
                Q(parent_id=zone_id, parent__parent_id=city_id)
                if zone_id
                else Q(parent_id=city_id) | Q(parent__parent_id=city_id)
            )
            self.fields["ward"].queryset = ward_queryset.order_by("name_en")

    def _selected_parent_id(self, name):
        if not self.is_bound:
            return None
        value = self.data.get(name)
        try:
            uuid.UUID(str(value))
        except (ValueError, TypeError, AttributeError):
            return None
        return value

        lat = cleaned.get("latitude")
        lng = cleaned.get("longitude")
        label = cleaned.get("location_label", "")
        place_id = cleaned.get("place_id", "")
        radius_km = cleaned.get("radius_km", "")

        if (lat is None) != (lng is None):
            raise ValidationError(
                "Select a valid location from Google search or clear the location filter."
            )

        if (label or place_id) and (lat is None or lng is None):
            raise ValidationError(
                "Select a suggested place or address from Google search so we can match nearby donors."
            )

        if lat is not None and lng is not None:
            if not radius_km:
                cleaned["radius_km"] = DEFAULT_DONOR_SEARCH_RADIUS_KM
            elif radius_km not in VALID_DONOR_SEARCH_RADII:
                raise ValidationError("Select a supported search radius.")

        return cleaned


class AdministrativeDonorSearchForm(forms.Form):
    """Preserved administrative-area search form for API v1 compatibility."""

    blood_group = forms.ChoiceField(
        required=False,
        choices=[("", "Any blood group"), *BloodGroup.choices],
    )
    division = forms.ModelChoiceField(
        required=False,
        queryset=Location.objects.none(),
        empty_label="Any division",
    )
    district = forms.ModelChoiceField(
        required=False,
        queryset=Location.objects.none(),
        empty_label="Any district",
    )
    upazila = forms.ModelChoiceField(
        required=False,
        queryset=Location.objects.none(),
        empty_label="Any upazila",
    )
    union = forms.ModelChoiceField(required=False, queryset=Location.objects.none(), empty_label="Any union")
    city_corporation = forms.ModelChoiceField(required=False, queryset=Location.objects.none(), empty_label="Any city corporation")
    city_zone = forms.ModelChoiceField(required=False, queryset=Location.objects.none(), empty_label="Any city zone")
    ward = forms.ModelChoiceField(required=False, queryset=Location.objects.none(), empty_label="Any ward")
    availability = forms.ChoiceField(
        required=False,
        choices=[("", "Available donors"), (AvailabilityStatus.AVAILABLE, "Available")],
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        active = Location.objects.filter(is_active=True)
        self.fields["division"].queryset = active.filter(
            level=LocationLevel.DIVISION
        ).order_by("name_en")
        division_id = self._selected_parent_id("division")
        self.fields["district"].queryset = active.filter(
            level=LocationLevel.DISTRICT,
            parent_id=division_id,
            parent__level=LocationLevel.DIVISION,
            parent__is_active=True,
        ).order_by("name_en") if division_id else Location.objects.none()
        district_id = self._selected_parent_id("district")
        self.fields["upazila"].queryset = active.filter(
            level=LocationLevel.UPAZILA,
            parent_id=district_id,
            parent__level=LocationLevel.DISTRICT,
            parent__is_active=True,
            parent__parent__level=LocationLevel.DIVISION,
            parent__parent__is_active=True,
        ).order_by("name_en") if district_id else Location.objects.none()
        upazila_id = self._selected_parent_id("upazila")
        self.fields["union"].queryset = active.filter(
            level=LocationLevel.UNION,
            parent_id=upazila_id,
            parent__is_active=True,
            parent__parent__is_active=True,
            parent__parent__parent__is_active=True,
        ).order_by("name_en") if upazila_id else Location.objects.none()
        self.fields["city_corporation"].queryset = active.filter(
            level=LocationLevel.CITY_CORPORATION,
            parent_id=district_id,
            parent__is_active=True,
            parent__parent_id=division_id,
            parent__parent__is_active=True,
        ).order_by("name_en") if district_id and division_id else Location.objects.none()
        city_id = self._selected_parent_id("city_corporation")
        self.fields["city_zone"].queryset = active.filter(
            level=LocationLevel.ZONE,
            parent_id=city_id,
            parent__is_active=True,
            parent__parent__is_active=True,
            parent__parent__parent__is_active=True,
        ).order_by("name_en") if city_id else Location.objects.none()
        zone_id = self._selected_parent_id("city_zone")
        if city_id:
            ward_queryset = active.filter(
                level=LocationLevel.WARD,
                parent__is_active=True,
                parent__parent__is_active=True,
                parent__parent__parent__is_active=True,
            ).filter(
                Q(parent_id=zone_id, parent__parent_id=city_id)
                if zone_id
                else Q(parent_id=city_id) | Q(parent__parent_id=city_id)
            )
            self.fields["ward"].queryset = ward_queryset.order_by("name_en")

    def _selected_parent_id(self, name):
        if not self.is_bound:
            return None
        value = self.data.get(name)
        try:
            uuid.UUID(str(value))
        except (ValueError, TypeError, AttributeError):
            return None
        return value
