from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import expect, sync_playwright

from apps.accounts.models import AccountStatus
from apps.connections.models import (
    Connection,
    ContactRequestStatus,
    Message,
)
from apps.connections.services import (
    create_contact_request,
    send_conversation_message,
    transition_contact_request,
)
from apps.donors.models import (
    AvailabilityStatus,
    BloodGroup,
    DonorProfile,
    DonorProfileStatus,
)
from apps.governance.models import ConsentType, record_consent
from apps.locations.models import Location, LocationLevel
from apps.requests.models import RequestUrgency
from apps.requests.services import create_blood_request


User = get_user_model()


@pytest.mark.django_db(transaction=True)
def test_chat_paginates_safely_sends_text_and_fits_mobile(live_server):
    division = Location.objects.create(
        name_en="Chat synthetic division",
        level=LocationLevel.DIVISION,
        source_name="Synthetic browser fixture",
        source_version="synthetic-v1",
    )
    district = Location.objects.create(
        name_en="Chat synthetic district",
        level=LocationLevel.DISTRICT,
        parent=division,
        source_name="Synthetic browser fixture",
        source_version="synthetic-v1",
    )
    recipient = User.objects.create_user(
        email="chat-recipient@example.test",
        password="Synthetic-Chat-Password!947",
        display_name="Synthetic chat recipient",
    )
    recipient.account_status = AccountStatus.ACTIVE
    recipient.save(update_fields=["account_status", "updated_at"])
    donor_user = User.objects.create_user(
        email="chat-donor@example.test",
        password="Synthetic-Chat-Donor!947",
        display_name="Synthetic chat donor",
    )
    donor_user.account_status = AccountStatus.ACTIVE
    donor_user.phone_e164 = "+8801700000401"
    donor_user.phone_verified_at = timezone.now()
    donor_user.save(update_fields=["account_status", "phone_e164", "phone_verified_at", "updated_at"])
    donor = DonorProfile.objects.create(
        user=donor_user,
        blood_group=BloodGroup.O_POSITIVE,
        division=division,
        district=district,
        availability_status=AvailabilityStatus.AVAILABLE,
        visibility_enabled=True,
        profile_status=DonorProfileStatus.ACTIVE,
    )
    record_consent(
        user=donor_user,
        consent_type=ConsentType.DONOR_DISCOVERY,
        policy_version="draft-1",
        granted=True,
    )
    blood_request = create_blood_request(
        user=recipient,
        values={
            "blood_group": BloodGroup.O_POSITIVE,
            "units_requested": 1,
            "required_at": timezone.now() + timedelta(days=2),
            "division": division,
            "district": district,
            "urgency": RequestUrgency.NORMAL,
        },
        publish=True,
    )
    contact_request = create_contact_request(
        recipient=recipient,
        donor_profile_id=donor.pk,
        blood_request_id=blood_request.pk,
        message="Synthetic browser contact request",
    )
    transition_contact_request(
        user=donor_user,
        contact_request_id=contact_request.pk,
        target_status=ContactRequestStatus.ACCEPTED,
    )
    connection = Connection.objects.get(contact_request=contact_request)
    base_time = timezone.now() - timedelta(minutes=1)
    for index in range(21):
        message = send_conversation_message(
            user=recipient,
            connection_id=connection.pk,
            body=f"Synthetic message {index + 1}",
        )
        Message.objects.filter(pk=message.pk).update(
            created_at=base_time + timedelta(seconds=index)
        )

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(8_000)
        page.goto(f"{live_server.url}{reverse('accounts:login')}")
        page.locator("input[name='username']").fill(recipient.email)
        page.locator("input[name='password']").fill("Synthetic-Chat-Password!947")
        page.get_by_role("button", name="Sign in").click()
        inbox_url = f"{live_server.url}{reverse('connection_inbox')}"
        page.goto(inbox_url)
        expect(page.get_by_role("heading", name="Chats")).to_be_visible()
        expect(page.get_by_text("Synthetic chat donor", exact=True)).to_be_visible()
        expect(page.get_by_text("Latest: Synthetic message 21", exact=True)).to_be_visible()

        for width in (360, 390, 1366):
            page.set_viewport_size({"width": width, "height": 900})
            page.goto(inbox_url)
            assert page.evaluate(
                "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
            )
            if width == 360:
                page.get_by_role("button", name="Open navigation menu").click()
                mobile_navigation = page.get_by_role(
                    "navigation",
                    name="Mobile application navigation",
                )
                expect(
                    mobile_navigation.get_by_role("link", name="Chat inbox")
                ).to_have_attribute("aria-current", "page")
                page.get_by_role("button", name="Close navigation").click()

        page.get_by_role("link", name="Open chat with Synthetic chat donor").click()
        expect(page).to_have_url(
            f"{live_server.url}{reverse('connection_conversation', args=[connection.pk])}"
        )

        expect(page.get_by_text("Synthetic message 21", exact=True)).to_be_visible()
        expect(page.locator("[data-chat-messages] > li")).to_have_count(20)
        latest_message_bodies = page.locator(
            ".connection-chat__message-body"
        ).all_text_contents()
        assert latest_message_bodies == [
            f"Synthetic message {index}" for index in range(2, 22)
        ]
        page.get_by_role("button", name="Load older messages").click()
        expect(page.locator("[data-chat-messages] > li")).to_have_count(21)
        message_bodies = page.locator(".connection-chat__message-body").all_text_contents()
        assert message_bodies == [f"Synthetic message {index}" for index in range(1, 22)]

        def reject_post(route):
            if route.request.method == "POST":
                route.abort()
            else:
                route.continue_()

        page.route("**/api/v1/connections/*/messages/", reject_post)
        page.get_by_label("Your message").fill("Synthetic text preserved after failure")
        page.get_by_role("button", name="Send message").click()
        expect(page.locator("[data-chat-error]")).to_contain_text("your text is preserved")
        assert (
            page.get_by_label("Your message").input_value()
            == "Synthetic text preserved after failure"
        )
        page.unroute("**/api/v1/connections/*/messages/", reject_post)

        hostile_text = '<img src=x onerror="window.chatPwned=true">'
        page.get_by_label("Your message").fill(hostile_text)
        page.get_by_role("button", name="Send message").click()
        expect(page.get_by_text(hostile_text, exact=True)).to_be_visible()
        assert page.locator("[data-chat-messages] img").count() == 0
        assert page.evaluate("window.chatPwned === undefined")
        expect(page.get_by_label("Your message")).to_have_value("")

        for width in (360, 390, 1366):
            page.set_viewport_size({"width": width, "height": 900})
            assert page.evaluate(
                "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
            )
        browser.close()


@pytest.mark.django_db(transaction=True)
def test_requester_and_donor_complete_contact_chat_and_notification_workflow(live_server):
    cache.clear()
    division = Location.objects.create(
        name_en="Workflow synthetic division",
        level=LocationLevel.DIVISION,
        source_name="Synthetic browser fixture",
        source_version="synthetic-v1",
    )
    district = Location.objects.create(
        name_en="Workflow synthetic district",
        level=LocationLevel.DISTRICT,
        parent=division,
        source_name="Synthetic browser fixture",
        source_version="synthetic-v1",
    )
    requester_password = "Synthetic-Workflow-Requester!947"
    donor_password = "Synthetic-Workflow-Donor!947"
    other_password = "Synthetic-Workflow-Other!947"

    def create_active_user(email, password, display_name):
        user = User.objects.create_user(
            email=email,
            password=password,
            display_name=display_name,
        )
        user.account_status = AccountStatus.ACTIVE
        suffix = f"{sum(ord(c) for c in email) % 10000:04d}"
        user.phone_e164 = f"+880170000{suffix}"
        user.phone_verified_at = timezone.now()
        user.save(update_fields=["account_status", "phone_e164", "phone_verified_at", "updated_at"])
        return user

    requester = create_active_user(
        "workflow-recipient@example.test",
        requester_password,
        "Synthetic workflow recipient",
    )
    donor_user = create_active_user(
        "workflow-donor@example.test",
        donor_password,
        "Synthetic workflow donor",
    )
    other_donor_user = create_active_user(
        "workflow-other-donor@example.test",
        other_password,
        "Synthetic unrelated donor",
    )

    def create_discoverable_donor(user):
        profile = DonorProfile.objects.create(
            user=user,
            blood_group=BloodGroup.O_POSITIVE,
            division=division,
            district=district,
            availability_status=AvailabilityStatus.AVAILABLE,
            visibility_enabled=True,
            profile_status=DonorProfileStatus.ACTIVE,
        )
        record_consent(
            user=user,
            consent_type=ConsentType.DONOR_DISCOVERY,
            policy_version="draft-1",
            granted=True,
        )
        return profile

    donor = create_discoverable_donor(donor_user)
    create_discoverable_donor(other_donor_user)
    blood_request = create_blood_request(
        user=requester,
        values={
            "blood_group": BloodGroup.O_POSITIVE,
            "units_requested": 1,
            "required_at": timezone.now() + timedelta(days=2),
            "division": division,
            "district": district,
            "urgency": RequestUrgency.NORMAL,
        },
        publish=True,
    )

    def sign_in(page, email, password):
        page.goto(f"{live_server.url}{reverse('accounts:login')}")
        page.locator("input[name='username']").fill(email)
        page.locator("input[name='password']").fill(password)
        page.get_by_role("button", name="Sign in").click()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        requester_context = browser.new_context()
        donor_context = browser.new_context()
        other_context = browser.new_context()
        requester_page = requester_context.new_page()
        donor_page = donor_context.new_page()
        other_page = other_context.new_page()
        for page in (requester_page, donor_page, other_page):
            page.set_default_timeout(8_000)

        sign_in(requester_page, requester.email, requester_password)
        create_url = reverse("connections:create")
        requester_page.goto(
            f"{live_server.url}{create_url}?donor={donor.pk}"
        )
        requester_page.locator("select[name='donor_profile']").select_option(
            str(donor.pk)
        )
        requester_page.locator("textarea[name='message']").fill(
            "Synthetic contact request text"
        )
        requester_page.get_by_role(
            "button",
            name="Send contact request",
        ).click()

        contact_request_id = requester_page.url.rstrip("/").split("/")[-1]
        outgoing_url = reverse(
            "connections:outgoing_detail",
            kwargs={"contact_request_id": contact_request_id},
        )
        requester_page.goto(f"{live_server.url}{outgoing_url}")
        expect(requester_page.get_by_text("Pending", exact=False)).to_be_visible()
        expect(requester_page.get_by_role("link", name="Open chat")).to_have_count(0)

        sign_in(donor_page, donor_user.email, donor_password)
        incoming_url = reverse(
            "connections:incoming_detail",
            kwargs={"contact_request_id": contact_request_id},
        )
        donor_page.goto(f"{live_server.url}{incoming_url}")
        donor_page.get_by_role("button", name="Accept").click()
        expect(donor_page.get_by_role("link", name="Open chat")).to_be_visible()

        chat_url = donor_page.get_by_role(
            "link",
            name="Open chat",
        ).get_attribute("href")
        expect(donor_page.get_by_role("link", name="Open chat")).to_have_attribute(
            "href",
            chat_url,
        )
        donor_page.get_by_role("link", name="Open chat").click()
        expect(donor_page.locator("[data-chat-status]")).to_contain_text(
            "Conversation loaded."
        )

        requester_page.goto(f"{live_server.url}{outgoing_url}")
        requester_page.get_by_role("link", name="Open chat").click()
        expect(requester_page.locator("[data-chat-status]")).to_contain_text(
            "Conversation loaded."
        )
        requester_message = "Synthetic requester chat message"
        requester_page.get_by_label("Your message").fill(requester_message)
        requester_page.get_by_role("button", name="Send message").click()
        expect(requester_page.locator("[data-chat-status]")).to_contain_text(
            "Message sent."
        )
        expect(requester_page.get_by_text(requester_message, exact=True)).to_be_visible()

        donor_page.goto(f"{live_server.url}{reverse('notifications:list')}")
        expect(
            donor_page.get_by_text("New message in your blood connection.", exact=True)
        ).to_be_visible()
        expect(donor_page.get_by_text(requester_message, exact=True)).to_have_count(0)
        expect(
            donor_page.get_by_role("link", name="Open conversation")
        ).to_have_attribute("href", chat_url)
        donor_page.get_by_role("link", name="Open conversation").click()
        expect(donor_page).to_have_url(f"{live_server.url}{chat_url}")
        expect(donor_page.get_by_text(requester_message, exact=True)).to_be_visible()

        donor_reply = "Synthetic donor chat reply"
        donor_page.get_by_label("Your message").fill(donor_reply)
        donor_page.get_by_role("button", name="Send message").click()
        expect(donor_page.locator("[data-chat-status]")).to_contain_text(
            "Message sent."
        )
        expect(donor_page.get_by_text(donor_reply, exact=True)).to_be_visible()

        requester_page.get_by_role("button", name="Refresh messages").click()
        expect(requester_page.get_by_text(donor_reply, exact=True)).to_be_visible()

        sign_in(other_page, other_donor_user.email, other_password)
        denied = other_page.goto(f"{live_server.url}{chat_url}")
        assert denied.status == 404
        assert requester_message not in other_page.locator("body").inner_text()
        assert donor_reply not in other_page.locator("body").inner_text()

        other_context.close()
        donor_context.close()
        requester_context.close()
        browser.close()


@pytest.mark.django_db(transaction=True)
def test_chat_polling_updates_without_duplicates_and_recovers_from_network_error(live_server):
    cache.clear()
    division = Location.objects.create(
        name_en="Poll synthetic division",
        level=LocationLevel.DIVISION,
        source_name="Synthetic browser fixture",
        source_version="synthetic-v1",
    )
    district = Location.objects.create(
        name_en="Poll synthetic district",
        level=LocationLevel.DISTRICT,
        parent=division,
        source_name="Synthetic browser fixture",
        source_version="synthetic-v1",
    )
    requester_password = "Synthetic-Poll-Requester!947"
    donor_password = "Synthetic-Poll-Donor!947"
    requester = User.objects.create_user(
        email="poll-req@example.test",
        password=requester_password,
        display_name="Poll Requester",
    )
    requester.account_status = AccountStatus.ACTIVE
    requester.save(update_fields=["account_status", "updated_at"])

    donor_user = User.objects.create_user(
        email="poll-donor@example.test",
        password=donor_password,
        display_name="Poll Donor",
    )
    donor_user.account_status = AccountStatus.ACTIVE
    donor_user.phone_e164 = "+8801700000402"
    donor_user.phone_verified_at = timezone.now()
    donor_user.save(update_fields=["account_status", "phone_e164", "phone_verified_at", "updated_at"])

    donor_profile = DonorProfile.objects.create(
        user=donor_user,
        blood_group=BloodGroup.B_POSITIVE,
        division=division,
        district=district,
        availability_status=AvailabilityStatus.AVAILABLE,
        visibility_enabled=True,
        profile_status=DonorProfileStatus.ACTIVE,
    )
    record_consent(
        user=donor_user,
        consent_type=ConsentType.DONOR_DISCOVERY,
        policy_version="draft-1",
        granted=True,
    )
    blood_request = create_blood_request(
        user=requester,
        values={
            "blood_group": BloodGroup.B_POSITIVE,
            "units_requested": 1,
            "required_at": timezone.now() + timedelta(days=2),
            "division": division,
            "district": district,
            "urgency": RequestUrgency.URGENT,
            "public_listing_enabled": True,
        },
        publish=True,
    )
    cr = create_contact_request(
        recipient=requester,
        donor_profile_id=donor_profile.pk,
        blood_request_id=blood_request.pk,
    )
    transition_contact_request(
        user=donor_user,
        contact_request_id=cr.pk,
        target_status=ContactRequestStatus.ACCEPTED,
    )
    connection = Connection.objects.get(contact_request=cr)
    send_conversation_message(user=requester, connection_id=connection.pk, body="Initial poll message")

    chat_url = reverse("connection_conversation", kwargs={"connection_id": connection.pk})
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1366, "height": 900})
        page.set_default_timeout(10_000)
        page.goto(f"{live_server.url}{reverse('accounts:login')}", wait_until="domcontentloaded")
        page.locator("input[name='username']").fill(requester.email)
        page.locator("input[name='password']").fill(requester_password)
        page.get_by_role("button", name="Sign in").click()
        expect(page).to_have_url(f"{live_server.url}/")

        page.goto(f"{live_server.url}{chat_url}", wait_until="domcontentloaded")
        expect(page.get_by_text("Initial poll message", exact=True)).to_be_visible()

        # Donor sends a reply in a worker thread; requester page receives it via automatic polling.
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(
                send_conversation_message,
                user=donor_user,
                connection_id=connection.pk,
                body="Auto-polled reply",
            ).result()
        expect(page.get_by_text("Auto-polled reply", exact=True)).to_be_visible(timeout=8_000)
        expect(page.get_by_text("Auto-polled reply", exact=True)).to_have_count(1)

        # Simulate transient network error during polling, then recover.
        def abort_poll(route):
            route.abort()

        page.route("**/api/v1/connections/*/messages/*", abort_poll)
        expect(page.locator("[data-chat-status]")).to_contain_text("Connection interrupted", timeout=8_000)
        page.unroute("**/api/v1/connections/*/messages/*", abort_poll)

        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(
                send_conversation_message,
                user=donor_user,
                connection_id=connection.pk,
                body="Recovered poll message",
            ).result()
        expect(page.get_by_text("Recovered poll message", exact=True)).to_be_visible(timeout=12_000)
        expect(page.get_by_text("Initial poll message", exact=True)).to_have_count(1)
        expect(page.get_by_text("Auto-polled reply", exact=True)).to_have_count(1)
        browser.close()
