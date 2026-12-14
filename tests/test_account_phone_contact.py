from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AccountStatus, VerificationChannel, VerificationPurpose
from apps.accounts.verification import mock_verification_provider
from apps.donors.models import PreferredContactMethod
from apps.governance.models import ConsentRecord, ConsentType, current_consent_state

User = get_user_model()
PASSWORD = "Synthetic-Secondary-Phone!392"
PHONE = "+8801700000091"


class SecondaryPhoneContactTests(TestCase):
    def setUp(self):
        cache.clear()
        mock_verification_provider.clear()
        self.user = User.objects.create_user(
            email="secondary-phone@example.test",
            password=PASSWORD,
            display_name="Synthetic Secondary Phone",
        )
        self.user.account_status = AccountStatus.ACTIVE
        self.user.email_verified_at = timezone.now()
        self.user.save(update_fields=["account_status", "email_verified_at", "updated_at"])
        self.client.force_login(self.user)
        self.add_url = reverse("accounts:phone_add")
        self.verify_url = reverse("accounts:phone_verify")
        self.profile_url = reverse("donors:profile")

    def test_owner_can_add_and_verify_phone_without_implicitly_granting_consent(self):
        with override_settings(ALLOW_MOCK_VERIFICATION=True):
            response = self.client.post(self.add_url, {"phone_e164": "01700000091"})

        self.assertRedirects(response, self.verify_url)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "secondary-phone@example.test")
        self.assertEqual(self.user.phone_e164, PHONE)
        self.assertIsNone(self.user.phone_verified_at)
        self.assertEqual(
            mock_verification_provider.messages[-1].channel,
            VerificationChannel.PHONE,
        )
        self.assertEqual(
            mock_verification_provider.messages[-1].purpose,
            VerificationPurpose.PHONE_CONTACT,
        )
        self.assertFalse(
            current_consent_state(self.user).get(
                ConsentType.PHONE_SHARE_AFTER_ACCEPT,
                False,
            )
        )
        self.assertFalse(
            ConsentRecord.objects.filter(
                user=self.user,
                consent_type=ConsentType.PHONE_SHARE_AFTER_ACCEPT,
                granted=True,
            ).exists()
        )

        response = self.client.get(self.verify_url)
        self.assertContains(response, "+880********91")
        self.assertNotContains(response, PHONE)
        code = mock_verification_provider.messages[-1].code
        response = self.client.post(self.verify_url, {"code": code})

        self.assertRedirects(response, self.profile_url)
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.phone_verified_at)
        self.assertEqual(self.user.account_status, AccountStatus.ACTIVE)
        self.assertFalse(
            current_consent_state(self.user).get(
                ConsentType.PHONE_SHARE_AFTER_ACCEPT,
                False,
            )
        )

        profile_response = self.client.get(self.profile_url)
        self.assertContains(profile_response, "+880********91")
        self.assertNotContains(profile_response, PHONE)
        self.assertEqual(
            [
                value
                for value, label in profile_response.context["form"].fields[
                    "preferred_contact_method"
                ].choices
            ],
            [
                PreferredContactMethod.IN_APP,
                PreferredContactMethod.PHONE_AFTER_ACCEPT,
                PreferredContactMethod.EMAIL_AFTER_ACCEPT,
            ],
        )
        privacy_response = self.client.get(reverse("governance:privacy_settings"))
        self.assertIn(
            "phone_share_after_accept",
            privacy_response.context["form"].fields,
        )
        self.assertFalse(
            privacy_response.context["form"]["phone_share_after_accept"].value()
        )

        privacy_url = reverse("governance:privacy_settings")
        response = self.client.post(privacy_url, {"phone_share_after_accept": "on"})
        self.assertRedirects(response, privacy_url)
        self.assertTrue(
            current_consent_state(self.user).get(
                ConsentType.PHONE_SHARE_AFTER_ACCEPT,
                False,
            )
        )
        response = self.client.post(privacy_url, {})
        self.assertRedirects(response, privacy_url)
        self.assertFalse(
            current_consent_state(self.user).get(
                ConsentType.PHONE_SHARE_AFTER_ACCEPT,
                False,
            )
        )

    @override_settings(ALLOW_MOCK_VERIFICATION=True)
    def test_number_already_owned_by_another_account_is_not_disclosed_or_sent(self):
        other = User.objects.create_user(
            phone_e164=PHONE,
            password=PASSWORD,
            display_name="Synthetic Other Phone Owner",
        )
        response = self.client.post(self.add_url, {"phone_e164": PHONE})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This number could not be used.")
        self.assertNotContains(response, other.display_name)
        self.assertEqual(len(mock_verification_provider.messages), 0)
        self.user.refresh_from_db()
        self.assertIsNone(self.user.phone_e164)

    @override_settings(ALLOW_MOCK_VERIFICATION=True)
    def test_wrong_code_does_not_verify_phone(self):
        self.client.post(self.add_url, {"phone_e164": PHONE})

        response = self.client.post(self.verify_url, {"code": "999999"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "The code is invalid, expired, or already used.")
        self.user.refresh_from_db()
        self.assertIsNone(self.user.phone_verified_at)

    def test_phone_contact_flow_requires_authenticated_active_verified_email_account(self):
        self.client.logout()
        response = self.client.get(self.add_url)
        self.assertRedirects(
            response,
            f"{reverse('accounts:login')}?next={self.add_url}",
        )

        self.client.force_login(self.user)
        self.user.account_status = AccountStatus.SUSPENDED
        self.user.save(update_fields=["account_status", "updated_at"])
        response = self.client.get(self.add_url)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("accounts:login")))

    @override_settings(ALLOW_MOCK_VERIFICATION=True)
    def test_phone_contact_ip_throttle_is_separate_and_enforced(self):
        response = None
        for _ in range(6):
            response = self.client.post(
                self.add_url,
                {"phone_e164": "01700000091"},
            )

        self.assertIsNotNone(response)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(len(mock_verification_provider.messages), 1)

    @override_settings(ALLOW_MOCK_VERIFICATION=True)
    def test_secondary_phone_does_not_enable_phone_account_password_reset(self):
        self.user.phone_e164 = PHONE
        self.user.phone_verified_at = timezone.now()
        self.user.save(
            update_fields=["phone_e164", "phone_verified_at", "updated_at"]
        )
        self.client.post(
            reverse("accounts:phone_password_reset"),
            {"phone_e164": PHONE},
        )

        self.assertEqual(self.user.verification_challenges.count(), 0)
        self.assertEqual(len(mock_verification_provider.messages), 0)

    def test_inline_json_phone_add_and_verify_without_navigation(self):
        with override_settings(ALLOW_MOCK_VERIFICATION=True):
            add_resp = self.client.post(
                self.add_url,
                {"phone_e164": "01700000091"},
                HTTP_ACCEPT="application/json",
            )
        self.assertEqual(add_resp.status_code, 200)
        add_data = add_resp.json()
        self.assertTrue(add_data["ok"])
        self.assertEqual(add_data["phone_display"], "+880********91")

        bad_resp = self.client.post(
            self.verify_url,
            {"code": "000000"},
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(bad_resp.status_code, 400)
        self.assertFalse(bad_resp.json()["ok"])

        code = mock_verification_provider.messages[-1].code
        verify_resp = self.client.post(
            self.verify_url,
            {"code": code},
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(verify_resp.status_code, 200)
        verify_data = verify_resp.json()
        self.assertTrue(verify_data["ok"])
        self.assertTrue(verify_data["phone_verified"])
        self.assertEqual(verify_data["phone_display"], "+880********91")
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.phone_verified_at)
        self.assertFalse(
            current_consent_state(self.user).get(
                ConsentType.PHONE_SHARE_AFTER_ACCEPT,
                False,
            )
        )
