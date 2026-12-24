"""Forms for institutional onboarding, blood needs, inventory, and staff."""

from django import forms
from django.contrib.auth import get_user_model

from apps.donors.models import BloodGroup
from apps.locations.models import Location, LocationLevel
from apps.organizations.models import (
    Organization,
    OrganizationBloodNeed,
    OrganizationInventory,
    OrganizationMemberRole,
)


class OrganizationRegistrationForm(forms.ModelForm):
    class Meta:
        model = Organization
        fields = (
            "name",
            "organization_type",
            "registration_number",
            "division",
            "district",
            "address",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["division"].queryset = Location.objects.filter(
            level=LocationLevel.DIVISION, is_active=True
        ).order_by("name_en")
        self.fields["district"].queryset = Location.objects.filter(
            level=LocationLevel.DISTRICT, is_active=True
        ).order_by("name_en")
        for name, field in self.fields.items():
            field.widget.attrs["class"] = (
                "form-select"
                if name in {"organization_type", "division", "district"}
                else "form-control"
            )


class OrganizationBloodNeedForm(forms.ModelForm):
    class Meta:
        model = OrganizationBloodNeed
        fields = ("blood_group", "units_needed", "urgency", "notes")
        widgets = {"notes": forms.Textarea(attrs={"rows": 2, "maxlength": 400})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            field.widget.attrs["class"] = (
                "form-select" if name in {"blood_group", "urgency"} else "form-control"
            )


class OrganizationInventoryForm(forms.ModelForm):
    class Meta:
        model = OrganizationInventory
        fields = ("blood_group", "units_available")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["blood_group"].choices = BloodGroup.choices
        self.fields["blood_group"].widget.attrs["class"] = "form-select"
        self.fields["units_available"].widget.attrs["class"] = "form-control"


class OrganizationMemberAddForm(forms.Form):
    email = forms.EmailField(label="Staff account email")
    member_role = forms.ChoiceField(choices=OrganizationMemberRole.choices)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].widget.attrs["class"] = "form-control"
        self.fields["member_role"].widget.attrs["class"] = "form-select"

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        User = get_user_model()
        user = User.objects.filter(email__iexact=email).first()
        if user is None:
            raise forms.ValidationError("No registered account found with that email.")
        return user
