"""Reusable Playwright regression test for global responsive shell and sidebar visibility."""

import re

from django.contrib.auth import get_user_model
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright
import pytest

from apps.accounts.models import AccountStatus

User = get_user_model()


@pytest.mark.django_db(transaction=True)
def test_global_shell_responsive_visibility_and_sidebar_states(live_server):
    user = User.objects.create_user(
        email="responsive-shell@example.test",
        password="Responsive-Shell-Password!123",
        display_name="Responsive Audit User",
    )
    user.account_status = AccountStatus.ACTIVE
    user.save(update_fields=["account_status"])

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.set_default_timeout(8_000)

        page.goto(f"{live_server.url}{reverse('accounts:login')}")
        page.locator("input[name='username']").fill(user.email)
        page.locator("input[name='password']").fill("Responsive-Shell-Password!123")
        page.get_by_role("button", name="Sign in").click()
        expect(page).to_have_url(f"{live_server.url}{reverse('home')}")

        # Desktop & laptop expanded / collapsed sidebar states without content overlap.
        for width, height in ((1920, 1080), (1440, 900), (1024, 768)):
            page.set_viewport_size({"width": width, "height": height})
            page.goto(f"{live_server.url}{reverse('home')}")
            metrics = page.evaluate(
                """() => ({
                    sw: document.documentElement.scrollWidth,
                    cw: document.documentElement.clientWidth,
                    sidebarW: Math.round(document.querySelector('#app-sidebar').getBoundingClientRect().width),
                    mainLeft: Math.round(document.querySelector('#main-content').getBoundingClientRect().left),
                    topbarH: Math.round(document.querySelector('.app-topbar').getBoundingClientRect().height),
                })"""
            )
            assert metrics["sw"] <= metrics["cw"], metrics
            assert abs(metrics["sidebarW"] - 240) <= 2, metrics
            assert metrics["mainLeft"] >= metrics["sidebarW"] - 1, metrics
            assert metrics["topbarH"] > 0, metrics

            page.locator("#app-sidebar-toggle").click()
            collapsed = page.evaluate(
                """() => ({
                    sw: document.documentElement.scrollWidth,
                    cw: document.documentElement.clientWidth,
                    sidebarW: Math.round(document.querySelector('#app-sidebar').getBoundingClientRect().width),
                    mainLeft: Math.round(document.querySelector('#main-content').getBoundingClientRect().left),
                })"""
            )
            assert collapsed["sw"] <= collapsed["cw"], collapsed
            assert abs(collapsed["sidebarW"] - 76) <= 2, collapsed
            assert collapsed["mainLeft"] >= collapsed["sidebarW"] - 1, collapsed

            # Persistence across navigation.
            page.goto(f"{live_server.url}{reverse('connections:outgoing')}")
            assert page.locator("#app-shell.is-sidebar-collapsed").count() == 1
            page.locator("#app-sidebar-toggle").click()
            assert page.locator("#app-shell.is-sidebar-collapsed").count() == 0

        # Intermediate, tablet, mobile portrait, and mobile landscape viewports.
        for width, height in (
            (950, 700),
            (900, 700),
            (768, 1024),
            (768, 600),
            (390, 844),
            (320, 640),
            (844, 390),
            (667, 375),
        ):
            page.set_viewport_size({"width": width, "height": height})
            page.goto(f"{live_server.url}{reverse('home')}")
            state = page.evaluate(
                """() => ({
                    sw: document.documentElement.scrollWidth,
                    cw: document.documentElement.clientWidth,
                    menuToggleVis: getComputedStyle(document.querySelector('.app-menu-toggle')).display !== 'none',
                    titleVis: getComputedStyle(document.querySelector('.app-topbar-title')).display !== 'none',
                    profileVis: getComputedStyle(document.querySelector('#app-profile-trigger')).display !== 'none',
                })"""
            )
            assert state["sw"] <= state["cw"], f"Overflow at {width}x{height}: {state}"
            assert state["menuToggleVis"], f"Menu toggle hidden at {width}x{height}"
            assert state["titleVis"], f"Topbar title hidden at {width}x{height}"
            assert state["profileVis"], f"Profile trigger hidden at {width}x{height}"

        # Drawer open, Escape close, and outside click close at 768x600.
        page.set_viewport_size({"width": 768, "height": 600})
        page.goto(f"{live_server.url}{reverse('home')}")
        drawer = page.locator("#mobile-app-navigation")
        page.locator(".app-menu-toggle").click()
        expect(drawer).to_have_class(re.compile(r"\bshow\b"))
        page.keyboard.press("Escape")
        expect(drawer).not_to_have_class(re.compile(r"\bshow\b"))

        page.locator(".app-menu-toggle").click()
        expect(drawer).to_have_class(re.compile(r"\bshow\b"))
        page.locator(".offcanvas-backdrop").click(position={"x": 600, "y": 300}, force=True)
        expect(drawer).not_to_have_class(re.compile(r"\bshow\b"))

        browser.close()
