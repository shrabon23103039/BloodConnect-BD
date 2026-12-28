from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AccountStatus
from apps.donors.models import (
    AvailabilityStatus,
    BloodGroup,
    DonorAreaLocationSource,
    DonorProfile,
    DonorProfileStatus,
)
from apps.governance.models import ConsentType, record_consent
from apps.locations.models import Location, LocationLevel

User = get_user_model()


class DonorSearchTests(TestCase):
    def setUp(self):
        cache.clear()
        self.division = self.location("Test division", LocationLevel.DIVISION)
        self.other_division = self.location("Other division", LocationLevel.DIVISION)
        self.district = self.location(
            "Test district", LocationLevel.DISTRICT, self.division
        )
        self.other_district = self.location(
            "Other district", LocationLevel.DISTRICT, self.other_division
        )
        self.upazila = self.location(
            "Test upazila", LocationLevel.UPAZILA, self.district
        )
        self.user = self.make_user(0)
        self.client.force_login(self.user)

    @staticmethod
    def location(name, level, parent=None, **extra):
        return Location.objects.create(
            name_en=name,
            level=level,
            parent=parent,
            source_name="Synthetic test fixture",
            source_version="synthetic-v1",
            **extra,
        )

    @staticmethod
    def make_user(index):
        user = User.objects.create_user(
            email=f"private-{index}@example.test",
            password="Synthetic-Unique-Password!947",
            display_name=f"Private Name {index}",
        )
        user.account_status = AccountStatus.ACTIVE
        user.email_verified_at = timezone.now()
        user.save(update_fields=["account_status", "email_verified_at", "updated_at"])
        return user

    def make_profile(self, index, **overrides):
        user = self.make_user(index)
        values = {
            "user": user,
            "blood_group": BloodGroup.O_POSITIVE,
            "division": self.division,
            "district": self.district,
            "upazila": self.upazila,
            "availability_status": AvailabilityStatus.AVAILABLE,
            "visibility_enabled": True,
            "public_alias": f"Public Alias {index}",
            "profile_status": DonorProfileStatus.ACTIVE,
        }
        values.update(overrides)
        profile = DonorProfile.objects.create(**values)
        record_consent(
            user=user,
            consent_type=ConsentType.DONOR_DISCOVERY,
            policy_version="draft-1",
            granted=True,
        )
        return profile

    def test_filters_use_exact_blood_group_and_api_preserves_administrative_locations(self):
        rural_union = self.location("Synthetic Rural Union", LocationLevel.UNION, self.upazila)
        match = self.make_profile(1, union=rural_union)
        self.make_profile(2, blood_group=BloodGroup.A_POSITIVE)
        self.make_profile(
            3,
            district=self.other_district,
            division=self.other_division,
            upazila=None,
        )
        web_response = self.client.get(
            reverse("donors:search"),
            {"blood_group": BloodGroup.O_POSITIVE},
        )
        self.assertEqual(web_response.status_code, 200)
        self.assertIn(match, list(web_response.context["page_obj"].object_list))
        self.assertNotContains(web_response, "Public Alias 2")

        api_response = self.client.get(
            reverse("api_v1:donor_list"),
            {
                "blood_group": BloodGroup.O_POSITIVE,
                "division": str(self.division.pk),
                "district": str(self.district.pk),
                "upazila": str(self.upazila.pk),
                "union": str(rural_union.pk),
            },
        )
        self.assertEqual(api_response.status_code, 200)
        self.assertEqual(api_response.json()["count"], 1)
        self.assertEqual(api_response.json()["results"][0]["public_alias"], "Public Alias 1")

    def test_api_filters_and_displays_city_corporation_zone_and_ward(self):
        north = self.location("Synthetic DNCC", LocationLevel.CITY_CORPORATION, self.district)
        south = self.location("Synthetic DSCC", LocationLevel.CITY_CORPORATION, self.district)
        north_zone = self.location("Synthetic North Zone", LocationLevel.ZONE, north)
        south_zone = self.location("Synthetic South Zone", LocationLevel.ZONE, south)
        north_ward = self.location(
            "Ward 1", LocationLevel.WARD, north_zone, corporation_scope=north
        )
        self.location("Ward 1", LocationLevel.WARD, south_zone, corporation_scope=south)
        self.make_profile(
            50,
            upazila=None,
            city_corporation=north,
            city_zone=north_zone,
            ward=north_ward,
        )
        response = self.client.get(
            reverse("api_v1:donor_list"),
            {
                "division": str(self.division.pk),
                "district": str(self.district.pk),
                "city_corporation": str(north.pk),
                "city_zone": str(north_zone.pk),
                "ward": str(north_ward.pk),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 1)
        invalid = self.client.get(
            reverse("api_v1:donor_list"),
            {
                "division": str(self.division.pk),
                "district": str(self.district.pk),
                "city_corporation": str(north.pk),
                "city_zone": str(north_zone.pk),
                "ward": str(Location.objects.get(name_en="Ward 1", corporation_scope=south).pk),
            },
        )
        self.assertEqual(invalid.status_code, 400)

    def test_synthetic_corporation_counts_can_be_represented(self):
        north = self.location("Synthetic DNCC counts", LocationLevel.CITY_CORPORATION, self.district)
        south = self.location("Synthetic DSCC counts", LocationLevel.CITY_CORPORATION, self.district)
        north_zones = [
            self.location(f"North Zone {index}", LocationLevel.ZONE, north)
            for index in range(1, 11)
        ]
        south_zones = [
            self.location(f"South Zone {index}", LocationLevel.ZONE, south)
            for index in range(1, 11)
        ]
        for corporation, zones, ward_count in ((north, north_zones, 54), (south, south_zones, 75)):
            for number in range(1, ward_count + 1):
                zone = zones[(number - 1) % len(zones)]
                self.location(
                    f"Ward {number}", LocationLevel.WARD, zone,
                    corporation_scope=corporation,
                )
        self.assertEqual(Location.objects.filter(parent=north, level=LocationLevel.ZONE).count(), 10)
        self.assertEqual(Location.objects.filter(corporation_scope=north, level=LocationLevel.WARD).count(), 54)
        self.assertEqual(Location.objects.filter(corporation_scope=south, level=LocationLevel.WARD).count(), 75)

    def test_guest_search_shows_only_profiles_with_discovery_consent(self):
        no_consent = self.make_user(1)
        DonorProfile.objects.create(
            user=no_consent,
            blood_group=BloodGroup.O_POSITIVE,
            division=self.division,
            district=self.district,
            availability_status=AvailabilityStatus.AVAILABLE,
            visibility_enabled=True,
            profile_status=DonorProfileStatus.ACTIVE,
        )
        self.client.logout()
        response = self.client.get(reverse("donors:search"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["page_obj"].paginator.count, 0)

    def test_search_card_omits_private_account_and_profile_fields(self):
        profile = self.make_profile(
            1,
            donation_area_label="Private synthetic general area",
            donation_area_latitude="23.74650000",
            donation_area_longitude="90.37600000",
            google_place_id="private-synthetic-place-id",
            location_source=DonorAreaLocationSource.GOOGLE_PLACE,
            location_confirmed_at=timezone.now(),
        )
        profile.user.phone_e164 = "+8801700000011"
        profile.user.phone_verified_at = timezone.now()
        profile.user.save(update_fields=["phone_e164", "phone_verified_at", "updated_at"])
        record_consent(
            user=profile.user,
            consent_type=ConsentType.PHONE_SHARE_AFTER_ACCEPT,
            policy_version="draft-1",
            granted=True,
        )
        response = self.client.get(reverse("donors:search"))
        content = response.content.decode()
        self.assertContains(response, profile.public_alias)
        self.assertNotContains(response, profile.user.email)
        self.assertNotContains(response, "Private Name 1")
        self.assertNotContains(response, "PHONE_AFTER_ACCEPT")
        self.assertNotContains(response, "share_phone_after_accept")
        self.assertNotIn("phone_e164", content)
        self.assertNotIn(profile.user.phone_e164, content)
        self.assertNotIn("23.74650000", content)
        self.assertNotIn("90.37600000", content)
        self.assertNotIn("Private synthetic general area", content)
        self.assertNotIn("private-synthetic-place-id", content)
        api_response = self.client.get(reverse("api_v1:donor_list"))
        self.assertEqual(api_response.status_code, 200)
        api_result = api_response.json()["results"][0]
        self.assertNotIn("donation_area_latitude", api_result)
        self.assertNotIn("donation_area_longitude", api_result)
        self.assertNotIn("google_place_id", api_result)
        self.assertNotIn("location_source", api_result)
        self.assertNotIn("Private synthetic general area", str(api_result))

    def test_map_only_profile_is_not_added_to_existing_discovery_results(self):
        map_only_user = self.make_user(82)
        map_only_profile = DonorProfile.objects.create(
            user=map_only_user,
            blood_group=BloodGroup.O_POSITIVE,
            donation_area_label="Private synthetic area",
            donation_area_latitude="23.74650000",
            donation_area_longitude="90.37600000",
            location_source=DonorAreaLocationSource.MAP_PIN,
            location_confirmed_at=timezone.now(),
            availability_status=AvailabilityStatus.AVAILABLE,
            visibility_enabled=True,
            profile_status=DonorProfileStatus.ACTIVE,
        )
        record_consent(
            user=map_only_user,
            consent_type=ConsentType.DONOR_DISCOVERY,
            policy_version="draft-1",
            granted=True,
        )
        self.assertFalse(DonorProfile.objects.discoverable().filter(pk=map_only_profile.pk).exists())

        html_response = self.client.get(reverse("donors:search"))
        api_response = self.client.get(reverse("api_v1:donor_list"))

        self.assertEqual(html_response.context["page_obj"].paginator.count, 0)
        self.assertNotContains(html_response, "Private synthetic area")
        self.assertEqual(api_response.json()["count"], 0)

    def test_search_exposes_list_without_donor_markers(self):
        profile = self.make_profile(2)

        response = self.client.get(reverse("donors:search"))
        content = response.content.decode()

        self.assertContains(response, "Matching Donors")
        self.assertContains(response, profile.get_availability_status_display())
        self.assertContains(response, profile.public_alias)
        self.assertNotContains(response, "data-donor-marker")
        self.assertNotContains(response, profile.user.email)
        self.assertNotIn("phone_e164", content)
        self.assertNotIn("donation_area_latitude", content)
        self.assertNotIn("donation_area_longitude", content)

    def test_pagination_is_fixed_and_filter_query_is_preserved(self):
        for index in range(1, 22):
            self.make_profile(index)
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(
                reverse("donors:search"), {"blood_group": BloodGroup.O_POSITIVE}
            )
        self.assertEqual(response.context["page_obj"].paginator.per_page, 20)
        self.assertEqual(len(response.context["page_obj"].object_list), 20)
        self.assertLessEqual(len(queries), 10)
        self.assertContains(response, "page=2")
        second_page = self.client.get(
            reverse("donors:search"),
            {"blood_group": BloodGroup.O_POSITIVE, "page": "2"},
        )
        self.assertEqual(second_page.context["page_obj"].number, 2)
        self.assertEqual(len(second_page.context["page_obj"].object_list), 1)

    def test_invalid_filter_values_show_error_without_broadening_results(self):
        self.make_profile(1)
        response = self.client.get(
            reverse("donors:search"), {"blood_group": "X+", "division": "not-a-uuid"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["invalid_filters"])
        self.assertEqual(response.context["page_obj"].paginator.count, 0)

    def test_search_page_uses_google_location_picker_without_admin_dropdowns(self):
        response = self.client.get(reverse("donors:search"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(reverse("donors:search"), "/app/")
        content = response.content.decode()
        self.assertIn('class="donor-search__dashboard"', content)
        self.assertIn('data-location-picker-mode="find-donor"', content)
        self.assertIn('name="location_label"', content)
        self.assertIn('name="place_id"', content)
        self.assertIn('name="latitude"', content)
        self.assertIn('name="longitude"', content)
        self.assertIn('name="radius_km"', content)
        for radius in ("5", "10", "20", "50"):
            self.assertIn(f'data-radius="{radius}"', content)
        for admin_field in ("division", "district", "upazila", "union", "city_corporation", "city_zone", "ward"):
            self.assertNotIn(f'name="{admin_field}"', content)
        self.assertIn('id="donor-blood-group"', content)
        for value in ("A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"):
            self.assertIn(f'value="{value}"', content)
        self.assertIn("Search donors", content)

    def test_empty_results_show_zero_count_and_helpful_state(self):
        response = self.client.get(reverse("donors:search"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "potential donors found")
        self.assertContains(response, "No donors found")

    @override_settings(DEBUG=True, GOOGLE_MAPS_BROWSER_API_KEY="synthetic-restricted-browser-key")
    def test_find_donor_page_renders_browser_key_when_configured(self):
        response = self.client.get(reverse("donors:search"))

        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('data-google-maps-api-key="synthetic-restricted-browser-key"', content)

    @override_settings(DEBUG=False, GOOGLE_MAPS_BROWSER_API_KEY="")
    def test_find_donor_page_does_not_render_browser_key_when_unconfigured(self):
        response = self.client.get(reverse("donors:search"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "data-google-maps-api-key")

    @override_settings(DEBUG=False, GOOGLE_MAPS_BROWSER_API_KEY="synthetic-staging-browser-key")
    def test_profile_page_renders_browser_key_when_configured_without_debug(self):
        self.client.force_login(self.make_user(99))
        response = self.client.get(reverse("donors:profile"))

        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('data-google-maps-api-key="synthetic-staging-browser-key"', content)
        self.assertEqual(content.count("synthetic-staging-browser-key"), 1)

    def test_search_is_throttled_per_ip_after_thirty_requests_per_minute(self):
        self.client.logout()
        for _ in range(30):
            response = self.client.get(reverse("donors:search"))
            self.assertEqual(response.status_code, 200)

        throttled = self.client.get(reverse("donors:search"))
        self.assertEqual(throttled.status_code, 429)
        self.assertEqual(throttled["Retry-After"], "60")
        self.assertNotContains(throttled, "donor", status_code=429)

    def test_search_throttle_uses_hmac_ip_key_and_separate_scope(self):
        from unittest.mock import patch

        with patch("apps.accounts.throttling.cache.add", wraps=cache.add) as cache_add:
            self.client.get(reverse("donors:search"), REMOTE_ADDR="203.0.113.42")

        key = cache_add.call_args.args[0]
        self.assertTrue(key.startswith("accounts:throttle:donor-search:"))
        self.assertNotIn("203.0.113.42", key)

        for _ in range(29):
            self.client.get(reverse("donors:search"), REMOTE_ADDR="203.0.113.42")
        other_ip_response = self.client.get(
            reverse("donors:search"), REMOTE_ADDR="203.0.113.43"
        )
        self.assertEqual(other_ip_response.status_code, 200)


class GeographicDonorSearchTests(TestCase):
    def setUp(self):
        cache.clear()
        self.division = DonorSearchTests.location("Dhaka", LocationLevel.DIVISION)
        self.district = DonorSearchTests.location("Dhaka", LocationLevel.DISTRICT, self.division)

    def _make_geo_donor(
        self,
        index,
        *,
        lat,
        lon,
        blood_group=BloodGroup.O_POSITIVE,
        consented=True,
        available=True,
        donation_area_label=None,
    ):
        user = DonorSearchTests.make_user(200 + index)
        profile = DonorProfile.objects.create(
            user=user,
            blood_group=blood_group,
            division=self.division,
            district=self.district,
            donation_area_label=f"Private Area {index}" if donation_area_label is None else donation_area_label,
            donation_area_latitude=lat,
            donation_area_longitude=lon,
            google_place_id=f"place-{index}",
            location_source=DonorAreaLocationSource.GOOGLE_PLACE,
            location_confirmed_at=timezone.now(),
            availability_status=AvailabilityStatus.AVAILABLE if available else AvailabilityStatus.UNAVAILABLE,
            visibility_enabled=True,
            public_alias=f"Geo Donor {index}",
            profile_status=DonorProfileStatus.ACTIVE,
        )
        record_consent(
            user=user,
            consent_type=ConsentType.DONOR_DISCOVERY,
            policy_version="draft-1",
            granted=consented,
        )
        return profile

    def test_google_location_radius_matching_respects_distance_consent_and_privacy(self):
        near = self._make_geo_donor(1, lat="23.74650000", lon="90.37600000")  # Dhanmondi
        far = self._make_geo_donor(2, lat="23.87590000", lon="90.37950000")   # Uttara (~14.4 km away)
        self._make_geo_donor(3, lat="23.74700000", lon="90.37650000", consented=False)
        self._make_geo_donor(4, lat="23.74700000", lon="90.37650000", available=False)

        response = self.client.get(
            reverse("donors:search"),
            {
                "location_label": "Dhanmondi, Dhaka",
                "place_id": "ChIJ-dhanmondi",
                "latitude": "23.74610000",
                "longitude": "90.37420000",
                "radius_km": "5",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["invalid_filters"])
        self.assertEqual(list(response.context["page_obj"].object_list), [near])
        content = response.content.decode()
        self.assertIn("Geo Donor 1", content)
        self.assertNotIn("Geo Donor 2", content)
        self.assertNotIn("Geo Donor 3", content)
        self.assertNotIn("Geo Donor 4", content)
        # Never expose donor coordinates, private donation_area_label, or donor google_place_id
        self.assertNotIn("23.74650000", content)
        self.assertNotIn("90.37600000", content)
        self.assertNotIn("Private Area 1", content)
        self.assertNotIn("place-1", content)

        # Expanding radius to 20 km includes Uttara donor
        wider = self.client.get(
            reverse("donors:search"),
            {
                "location_label": "Dhanmondi, Dhaka",
                "latitude": "23.74610000",
                "longitude": "90.37420000",
                "radius_km": "20",
            },
        )
        self.assertEqual(list(wider.context["page_obj"].object_list), [near, far])

    def test_invalid_or_partial_location_parameters_fail_closed(self):
        self._make_geo_donor(10, lat="23.74650000", lon="90.37600000")
        for params in (
            {"latitude": "23.8069"},  # missing longitude
            {"location_label": "Dhanmondi"},  # text without coordinates
            {"latitude": "99.0", "longitude": "90.3687", "radius_km": "10"},  # out-of-range lat
            {"latitude": "23.8069", "longitude": "90.3687", "radius_km": "999"},  # invalid radius
            {"latitude": "NaN", "longitude": "90.3687", "radius_km": "10"},  # non-finite
        ):
            response = self.client.get(reverse("donors:search"), params)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["invalid_filters"])
            self.assertEqual(response.context["page_obj"].paginator.count, 0)

    def test_generalized_area_display_protects_street_addresses_and_falls_back(self):
        from apps.donors.services import coarse_distance_band, get_public_area_label

        gulshan = self._make_geo_donor(
            21,
            lat="23.79475360",
            lon="90.41430850",
            donation_area_label="Gulshan 2, Dhaka 1212, Bangladesh",
        )
        street_donor = self._make_geo_donor(
            22,
            lat="23.79006910",
            lon="90.41087350",
            donation_area_label="House 45, Road 7, Block C, Banani, Dhaka 1213, Bangladesh",
        )
        road_only = self._make_geo_donor(
            23,
            lat="23.75387770",
            lon="90.37124990",
            donation_area_label="Road No. 16, Dhaka 1205, Bangladesh",
        )
        empty_area = DonorProfile.objects.create(
            user=DonorSearchTests.make_user(224),
            blood_group=BloodGroup.O_POSITIVE,
            division=self.division,
            district=self.district,
            availability_status=AvailabilityStatus.AVAILABLE,
            visibility_enabled=True,
            public_alias="Admin Area Donor",
            profile_status=DonorProfileStatus.ACTIVE,
        )

        self.assertEqual(get_public_area_label(gulshan), "Gulshan 2, Dhaka")
        self.assertEqual(get_public_area_label(street_donor), "Banani, Dhaka")
        self.assertEqual(get_public_area_label(road_only), "Dhaka")
        self.assertEqual(get_public_area_label(empty_area), "Dhaka")
        self.assertEqual(
            get_public_area_label(DonorProfile(donation_area_label="")),
            "Area shared on acceptance",
        )

        # Distance band thresholds
        self.assertEqual(coarse_distance_band(1.5), "Within 2 km")
        self.assertEqual(coarse_distance_band(4.2), "Within 5 km")
        self.assertEqual(coarse_distance_band(9.8), "Within 10 km")
        self.assertEqual(coarse_distance_band(15.0), "Within 20 km")
        self.assertEqual(coarse_distance_band(35.0), "Within 50 km")
        self.assertEqual(coarse_distance_band(60.0), "Over 50 km")

        # Without location filter (authenticated): generalized area shown, NO distance band shown
        self.client.force_login(gulshan.user)
        no_loc = self.client.get(reverse("donors:search"))
        no_loc_html = no_loc.content.decode()
        self.assertIn("Gulshan 2, Dhaka", no_loc_html)
        self.assertIn("Banani, Dhaka", no_loc_html)
        self.assertNotIn("House 45", no_loc_html)
        self.assertNotIn("Road 7", no_loc_html)
        self.assertNotIn("Road No. 16", no_loc_html)
        self.assertNotIn("Within 5 km", no_loc_html)
        self.assertNotIn("Within 10 km", no_loc_html)

        # With location filter: coarse distance band shown, no exact donor coordinates or Place ID
        with_loc = self.client.get(
            reverse("donors:search"),
            {
                "location_label": "Gulshan 2, Dhaka",
                "latitude": "23.79400000",
                "longitude": "90.41400000",
                "radius_km": "10",
            },
        )
        with_loc_html = with_loc.content.decode()
        self.assertIn("Gulshan 2, Dhaka", with_loc_html)
        self.assertIn("Within 2 km", with_loc_html)
        self.assertNotIn("23.79475360", with_loc_html)
        self.assertNotIn("90.41430850", with_loc_html)
        self.assertNotIn("place-21", with_loc_html)

        # Guest vs authenticated parity: logout does not hide/change generalized area
        self.client.logout()
        guest_loc = self.client.get(
            reverse("donors:search"),
            {
                "location_label": "Gulshan 2, Dhaka",
                "latitude": "23.79400000",
                "longitude": "90.41400000",
                "radius_km": "10",
            },
        )
        guest_html = guest_loc.content.decode()
        self.assertIn("Gulshan 2, Dhaka", guest_html)
        self.assertIn("Within 2 km", guest_html)
        self.assertNotIn("House 45", guest_html)
