import pytest
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AccountStatus, User
from apps.connections.models import ContactRequest, ContactRequestStatus
from apps.connections.services import create_direct_contact_request
from apps.donors.models import AvailabilityStatus, BloodGroup, DonorProfile, DonorProfileStatus
from apps.governance.models import ConsentSource, ConsentType, record_consent
from apps.locations.models import Location, LocationLevel
from apps.requests.models import BloodRequest, BloodRequestStatus


@pytest.mark.django_db
def test_direct_contact_request_creates_private_blood_request_and_contact_request(client):
    division = Location.objects.create(
        level=LocationLevel.DIVISION,
        name_en="Dhaka",
        is_active=True,
        source_name="Synthetic test fixture",
        source_version="synthetic-v1",
    )
    district = Location.objects.create(
        level=LocationLevel.DISTRICT,
        parent=division,
        name_en="Dhaka",
        is_active=True,
        source_name="Synthetic test fixture",
        source_version="synthetic-v1",
    )
    donor_user = User.objects.create_user(
        email="donor.direct@example.com",
        display_name="Direct Donor",
        password="StrongPassword123!",
    )
    donor_user.account_status = AccountStatus.ACTIVE
    donor_user.email_verified_at = timezone.now()
    donor_user.save()
    record_consent(
        user=donor_user,
        consent_type=ConsentType.DONOR_DISCOVERY,
        policy_version="draft-1",
        granted=True,
        source=ConsentSource.WEB,
    )
    donor_profile = DonorProfile.objects.create(
        user=donor_user,
        public_alias="Direct Donor",
        blood_group=BloodGroup.O_POSITIVE,
        availability_status=AvailabilityStatus.AVAILABLE,
        profile_status=DonorProfileStatus.ACTIVE,
        visibility_enabled=True,
        division=division,
        district=district,
    )

    recipient = User.objects.create_user(
        email="recipient.direct@example.com",
        display_name="Direct Recipient",
        password="StrongPassword123!",
    )
    recipient.account_status = AccountStatus.ACTIVE
    recipient.email_verified_at = timezone.now()
    recipient.save()

    client.force_login(recipient)
    url = f"{reverse('connections:create')}?donor={donor_profile.pk}"
    get_res = client.get(url)
    assert get_res.status_code == 200

    post_res = client.post(
        url,
        {
            "donor_profile": str(donor_profile.pk),
            "blood_group": BloodGroup.O_POSITIVE,
            "units_requested": 1,
            "urgency": "URGENT",
            "facility_name": "Dhaka Medical",
            "message": "Urgent need for surgery.",
        },
    )
    assert post_res.status_code == 302
    assert ContactRequest.objects.filter(recipient=recipient, donor_profile=donor_profile).count() == 1
    cr = ContactRequest.objects.get(recipient=recipient, donor_profile=donor_profile)
    assert cr.status == ContactRequestStatus.PENDING
    assert cr.blood_request.status == BloodRequestStatus.OPEN
    assert cr.blood_request.public_listing_enabled is False
    assert cr.blood_request.facility_name == "Dhaka Medical"


@pytest.mark.django_db
def test_guest_search_preserves_next_redirect_to_contact_request(client):
    division = Location.objects.create(
        level=LocationLevel.DIVISION,
        name_en="Dhaka",
        is_active=True,
        source_name="Synthetic test fixture",
        source_version="synthetic-v1",
    )
    district = Location.objects.create(
        level=LocationLevel.DISTRICT,
        parent=division,
        name_en="Dhaka",
        is_active=True,
        source_name="Synthetic test fixture",
        source_version="synthetic-v1",
    )
    donor_user = User.objects.create_user(
        email="donor.guest@example.com",
        display_name="Guest Search Donor",
        password="StrongPassword123!",
    )
    donor_user.account_status = AccountStatus.ACTIVE
    donor_user.email_verified_at = timezone.now()
    donor_user.save()
    record_consent(
        user=donor_user,
        consent_type=ConsentType.DONOR_DISCOVERY,
        policy_version="draft-1",
        granted=True,
        source=ConsentSource.WEB,
    )
    donor_profile = DonorProfile.objects.create(
        user=donor_user,
        public_alias="Guest Visible Donor",
        blood_group=BloodGroup.A_POSITIVE,
        availability_status=AvailabilityStatus.AVAILABLE,
        profile_status=DonorProfileStatus.ACTIVE,
        visibility_enabled=True,
        division=division,
        district=district,
    )

    res = client.get(reverse("donors:search"))
    assert res.status_code == 200
    assert b"Guest Visible Donor" in res.content
    assert b"donor.guest@example.com" not in res.content
    assert b"Contact donor" in res.content
    assert f"{reverse('accounts:register')}?next=".encode() in res.content
    assert f"donor%3D{donor_profile.pk}".encode() in res.content
