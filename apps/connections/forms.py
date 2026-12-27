"""Forms for starting a private contact request (guided inline or linked)."""

from datetime import timedelta

from django import forms
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone

from apps.connections.models import ContactRequest
from apps.donors.models import BloodGroup, DonorProfile
from apps.requests.models import BloodRequest, BloodRequestStatus, RequestUrgency


class ContactRequestForm(forms.ModelForm):
    donor_profile = forms.ModelChoiceField(
        queryset=DonorProfile.objects.none(),
        empty_label="Choose a potential donor",
    )
    blood_request = forms.ModelChoiceField(
        queryset=BloodRequest.objects.none(),
        required=False,
        empty_label="Create a new private request below (recommended)",
    )
    blood_group = forms.ChoiceField(
        choices=[("", "Select blood group"), *BloodGroup.choices],
        required=False,
        label="Blood group needed",
    )
    units_requested = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=10,
        initial=1,
        label="Units needed",
    )
    required_at = forms.DateTimeField(
        required=False,
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        label="Needed by",
    )
    urgency = forms.ChoiceField(
        choices=RequestUrgency.choices,
        required=False,
        initial=RequestUrgency.NORMAL,
        label="Urgency",
    )
    facility_name = forms.CharField(
        max_length=160,
        required=False,
        label="Hospital or clinic (optional)",
    )

    class Meta:
        model = ContactRequest
        fields = ("donor_profile", "blood_request", "message")
        widgets = {
            "message": forms.Textarea(
                attrs={
                    "rows": 3,
                    "maxlength": 500,
                    "placeholder": "Share patient or coordination context (no sensitive medical records).",
                }
            ),
        }

    def __init__(self, *args, user, donor_profile_id=None, **kwargs):
        super().__init__(*args, **kwargs)
        donors = DonorProfile.objects.contactable().select_related(
            "district", "division"
        )
        self.fields["donor_profile"].queryset = donors.order_by(
            "district__name_en", "public_alias", "id"
        )
        self.fields["donor_profile"].label_from_instance = self._donor_label
        self.fields["blood_request"].queryset = BloodRequest.objects.filter(
            requester=user,
            status=BloodRequestStatus.OPEN,
            expires_at__gt=timezone.now(),
        ).order_by("-created_at")

        selected_donor = None
        if donor_profile_id:
            try:
                selected_donor = donors.get(pk=donor_profile_id)
                self.initial["donor_profile"] = selected_donor
            except (DonorProfile.DoesNotExist, ValueError, DjangoValidationError):
                pass
        if not self.is_bound:
            if selected_donor:
                self.initial["blood_group"] = selected_donor.blood_group
            default_needed = (timezone.now() + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M")
            self.initial["required_at"] = default_needed

        for name, field in self.fields.items():
            field.widget.attrs["class"] = (
                "form-select"
                if name in {"donor_profile", "blood_request", "blood_group", "urgency"}
                else "form-control"
            )

    def clean(self):
        cleaned = super().clean()
        blood_request = cleaned.get("blood_request")
        donor_profile = cleaned.get("donor_profile")
        if blood_request is None:
            if not cleaned.get("blood_group"):
                if donor_profile is not None:
                    cleaned["blood_group"] = donor_profile.blood_group
                else:
                    self.add_error("blood_group", "Select the needed blood group.")
            if not cleaned.get("units_requested"):
                cleaned["units_requested"] = 1
            if not cleaned.get("required_at"):
                cleaned["required_at"] = timezone.now() + timedelta(hours=24)
            if not cleaned.get("urgency"):
                cleaned["urgency"] = RequestUrgency.NORMAL
        return cleaned

    @staticmethod
    def _donor_label(profile):
        alias = profile.public_alias or "Blood donor"
        area = profile.district.name_en if profile.district else "Verified donation area"
        return f"{alias} — {area}"
