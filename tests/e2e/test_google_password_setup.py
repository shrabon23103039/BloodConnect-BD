"""Browser flow for setting a local password on a Google-only account."""

import base64
import os
import re
from pathlib import Path

import pytest
from allauth.socialaccount.models import SocialAccount
from django.contrib.auth import get_user_model
from django.core import mail
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import sync_playwright

from apps.accounts.models import AccountStatus


_NUMBER_TOKEN_RE = re.compile(r"(-?\d+(?:\.\d+)?)")


def _assert_box_shadow_close(actual, expected, *, tolerance_px=0.05, label=""):
    if actual == expected:
        return
    actual_tokens = _NUMBER_TOKEN_RE.split(actual)
    expected_tokens = _NUMBER_TOKEN_RE.split(expected)
    assert len(actual_tokens) == len(expected_tokens), (
        f"{label} boxShadow structure differs: {actual!r} != {expected!r}"
    )
    for idx, (a_tok, e_tok) in enumerate(zip(actual_tokens, expected_tokens)):
        if idx % 2 == 0:
            assert a_tok == e_tok, (
                f"{label} boxShadow format differs: {actual!r} != {expected!r}"
            )
        else:
            next_tok = actual_tokens[idx + 1] if idx + 1 < len(actual_tokens) else ""
            tol = tolerance_px if next_tok.startswith("px") else 1e-3
            assert abs(float(a_tok) - float(e_tok)) <= tol, (
                f"{label} boxShadow value differs beyond {tol}: {actual!r} != {expected!r}"
            )


def _assert_dict_with_box_shadow(actual, expected, *, label=""):
    actual_copy = dict(actual)
    expected_copy = dict(expected)
    actual_shadow = actual_copy.pop("boxShadow", None)
    expected_shadow = expected_copy.pop("boxShadow", None)
    assert actual_copy == expected_copy, f"{label}: {actual_copy} != {expected_copy}"
    if actual_shadow is not None or expected_shadow is not None:
        _assert_box_shadow_close(actual_shadow, expected_shadow, label=label)


def _password_field_appearance(page, field_id):
    return page.locator(f"#{field_id}").evaluate(
        """input => {
          const button = input.parentElement.querySelector('[data-password-toggle]');
          const label = document.querySelector(`label[for="${input.id}"]`);
          [input, button, label].forEach(el => {
            if (!el) return;
            el.getAnimations().forEach(animation => {
              try {
                animation.finish();
              } catch (_) {}
            });
          });
          const inputRect = input.getBoundingClientRect();
          const buttonRect = button.getBoundingClientRect();
          const labelRect = label.getBoundingClientRect();
          const inputStyle = getComputedStyle(input);
          const buttonStyle = getComputedStyle(button);
          const labelStyle = getComputedStyle(label);
          const formStyle = getComputedStyle(input.closest('form'));
          const invalidStyle = () => {
            const previousTransition = input.style.transition;
            input.style.transition = 'none';
            input.setAttribute('aria-invalid', 'true');
            void input.offsetWidth;
            const style = getComputedStyle(input);
            const state = {
              borderColor: style.borderColor,
              boxShadow: style.boxShadow,
              outline: style.outline,
            };
            input.removeAttribute('aria-invalid');
            void input.offsetWidth;
            input.style.transition = previousTransition;
            return state;
          };
          return {
            initial: {
              ariaInvalid: input.getAttribute('aria-invalid'),
              nativeInvalid: input.matches(':invalid'),
              borderColor: inputStyle.borderColor,
              boxShadow: inputStyle.boxShadow,
              outline: inputStyle.outline,
            },
            invalid: invalidStyle(),
            input: {
              height: inputRect.height,
              padding: inputStyle.padding,
              borderRadius: inputStyle.borderRadius,
              borderColor: inputStyle.borderColor,
              fontSize: inputStyle.fontSize,
              lineHeight: inputStyle.lineHeight,
              fontFamily: inputStyle.fontFamily,
              background: inputStyle.backgroundColor,
            },
            button: {
              className: button.className,
              height: buttonRect.height,
              width: buttonRect.width,
              minWidth: buttonStyle.minWidth,
              position: buttonStyle.position,
              rightInset: inputRect.right - buttonRect.right,
              centerOffset: (buttonRect.top + buttonRect.height / 2)
                - (inputRect.top + inputRect.height / 2),
              border: buttonStyle.border,
              borderRadius: buttonStyle.borderRadius,
              background: buttonStyle.backgroundColor,
              color: buttonStyle.color,
              fontSize: buttonStyle.fontSize,
              fontWeight: buttonStyle.fontWeight,
              appearance: buttonStyle.appearance,
              text: button.textContent.trim(),
              childTags: Array.from(button.children, child => child.tagName),
              iconCount: button.querySelectorAll('svg, i, [class*="icon"]').length,
            },
            label: {
              fontSize: labelStyle.fontSize,
              fontWeight: labelStyle.fontWeight,
              color: labelStyle.color,
              lineHeight: labelStyle.lineHeight,
              marginBottom: labelStyle.marginBottom,
            },
            labelGap: inputRect.top - labelRect.bottom,
            formRowGap: formStyle.rowGap,
          };
        }"""
    )


def _keyboard_focus_appearance(page, field_id):
    input_locator = page.locator(f"#{field_id}")
    input_locator.click()
    page.keyboard.press("Tab")
    toggle_locator = page.locator(f"[data-password-toggle='{field_id}']")
    toggle_state = toggle_locator.evaluate(
        """button => ({
          focused: button.matches(':focus-visible'),
          outline: getComputedStyle(button).outline,
          background: getComputedStyle(button).backgroundColor,
          color: getComputedStyle(button).color,
        })"""
    )
    page.keyboard.press("Shift+Tab")
    page.wait_for_timeout(300)
    input_state = input_locator.evaluate(
        """input => {
          input.getAnimations().forEach(animation => {
            try {
              animation.finish();
            } catch (_) {}
          });
          const style = getComputedStyle(input);
          return {
            focused: input.matches(':focus-visible'),
            borderColor: style.borderColor,
            boxShadow: style.boxShadow,
            outline: style.outline,
          };
        }"""
    )
    toggle_locator.hover()
    hover_state = toggle_locator.evaluate(
        """button => ({
          background: getComputedStyle(button).backgroundColor,
          color: getComputedStyle(button).color,
          border: getComputedStyle(button).border,
        })"""
    )
    page.mouse.down()
    active_state = toggle_locator.evaluate(
        """button => ({
          active: button.matches(':active'),
          background: getComputedStyle(button).backgroundColor,
          color: getComputedStyle(button).color,
          border: getComputedStyle(button).border,
        })"""
    )
    page.mouse.up()
    toggle_locator.click()
    return {
        "toggle": toggle_state,
        "input": input_state,
        "hover": hover_state,
        "active": active_state,
    }


def _save_side_by_side_controls(browser, signup_png, reset_png, width, directory, prefix):
    signup_source = base64.b64encode(signup_png).decode("ascii")
    reset_source = base64.b64encode(reset_png).decode("ascii")
    comparison = browser.new_page(
        viewport={"width": width * 2 + 40, "height": 140}
    )
    comparison.set_content(
        f"""<!doctype html>
          <html lang="en"><meta charset="utf-8">
          <style>
            body {{ display: flex; align-items: flex-start; gap: 16px; margin: 0;
                   padding: 12px; background: #fff; color: #14213d;
                   font: 14px system-ui, sans-serif; }}
            figure {{ display: grid; gap: 8px; margin: 0; }}
            img {{ display: block; }}
          </style>
          <figure><figcaption>Signup ({width}px)</figcaption>
            <img src="data:image/png;base64,{signup_source}" alt="Signup password control">
          </figure>
          <figure><figcaption>Password reset ({width}px)</figcaption>
            <img src="data:image/png;base64,{reset_source}" alt="Password-reset control">
          </figure></html>"""
    )
    comparison.screenshot(
        path=str(Path(directory) / f"{prefix}-comparison-{width}.png"),
        full_page=True,
    )
    comparison.close()


@pytest.mark.django_db(transaction=True)
def test_google_only_account_sets_local_password_from_email_reset(live_server):
    mail.outbox.clear()
    user = get_user_model().objects.create_user(
        email="google.password.browser@example.test",
        display_name="Synthetic Google Password Setup",
        password=None,
    )
    user.account_status = AccountStatus.ACTIVE
    user.email_verified_at = timezone.now()
    user.save(update_fields=["account_status", "email_verified_at", "updated_at"])
    google_account = SocialAccount.objects.create(
        user=user,
        provider="google",
        uid="synthetic-google-password-browser",
    )

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.set_default_timeout(8_000)
        page.goto(
            f"{live_server.url}{reverse('accounts:password_reset')}",
            wait_until="domcontentloaded",
        )
        page.locator("input[name='email']").fill(user.email)
        page.get_by_role("button", name="Send reset instructions").click()
        assert page.wait_for_url(f"**{reverse('accounts:password_reset_done')}") is None
        assert page.get_by_text("If an active account matches").is_visible()
        assert len(mail.outbox) == 1

        reset_path = re.search(
            r"https?://[^\s]+(/accounts/password-reset/[^\s]+)",
            mail.outbox[0].body,
        )
        assert reset_path is not None
        reset_url = f"{live_server.url}{reset_path.group(1)}"
        page.goto(reset_url, wait_until="domcontentloaded")
        assert page.locator(
            "form[data-password-reset-form]"
        ).get_attribute("novalidate") == ""
        password_input = page.locator("input[name='new_password1']")
        confirmation_input = page.locator("input[name='new_password2']")
        assert password_input.get_attribute("type") == "password"
        assert password_input.get_attribute("aria-invalid") is None
        assert confirmation_input.get_attribute("type") == "password"
        assert confirmation_input.get_attribute("aria-invalid") is None
        assert page.locator("[data-confirmation-feedback]").is_hidden()
        assert page.locator(
            "[data-password-requirements] [data-password-requirement]"
        ).count() == 6
        assert page.locator(
            "[data-password-requirements] [data-password-requirement]"
        ).locator(".password-reset-requirement__label").all_text_contents() == [
            "At least 8 characters",
            "Contains a number",
            "Contains a symbol",
            "Not entirely numeric",
            "Not a commonly used password",
            "Not too similar to your info",
        ]

        widths = (360, 390, 1366)
        signup_appearance = {}
        signup_keyboard_appearance = {}
        signup_control_images = {}
        screenshot_dir = os.environ.get("BLOODCONNECT_PASSWORD_RESET_SCREENSHOT_DIR")
        screenshot_prefix = os.environ.get(
            "BLOODCONNECT_PASSWORD_RESET_SCREENSHOT_PREFIX"
        )
        if screenshot_dir and screenshot_prefix:
            Path(screenshot_dir).mkdir(parents=True, exist_ok=True)

        page.goto(
            f"{live_server.url}{reverse('accounts:register')}",
            wait_until="domcontentloaded",
        )
        for width in widths:
            page.set_viewport_size({"width": width, "height": 900})
            signup_appearance[width] = [
                _password_field_appearance(page, field_id)
                for field_id in ("id_password1", "id_password2")
            ]
            signup_keyboard_appearance[width] = [
                _keyboard_focus_appearance(page, field_id)
                for field_id in ("id_password1", "id_password2")
            ]
            page.evaluate(
                "document.activeElement.blur(); "
                "document.querySelectorAll('.form-control, .registration-password__toggle')"
                ".forEach(el => el.getAnimations().forEach(a => { try { a.finish(); } catch (_) {} }));"
            )
            signup_control_images[width] = page.locator(
                ".registration-password__control"
            ).first.screenshot()
            if screenshot_dir and screenshot_prefix:
                page.screenshot(
                    path=str(
                        Path(screenshot_dir)
                        / f"{screenshot_prefix}-signup-{width}.png"
                    ),
                    full_page=True,
                )

        page.goto(reset_url, wait_until="domcontentloaded")
        reset_appearance = {}
        reset_keyboard_appearance = {}
        for width in widths:
            page.set_viewport_size({"width": width, "height": 900})
            assert page.evaluate(
                "document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1"
            ), f"Password reset confirmation overflows at {width}px"
            reset_appearance[width] = [
                _password_field_appearance(page, field_id)
                for field_id in ("id_new_password1", "id_new_password2")
            ]
            reset_keyboard_appearance[width] = [
                _keyboard_focus_appearance(page, field_id)
                for field_id in ("id_new_password1", "id_new_password2")
            ]
            page.evaluate(
                "document.activeElement.blur(); "
                "document.querySelectorAll('.form-control, .registration-password__toggle')"
                ".forEach(el => el.getAnimations().forEach(a => { try { a.finish(); } catch (_) {} }));"
            )
            reset_control_image = page.locator(
                ".registration-password__control"
            ).first.screenshot()
            if screenshot_dir and screenshot_prefix:
                page.screenshot(
                    path=str(
                        Path(screenshot_dir)
                        / f"{screenshot_prefix}-reset-{width}.png"
                    ),
                    full_page=True,
                )
                _save_side_by_side_controls(
                    browser,
                    signup_control_images[width],
                    reset_control_image,
                    width,
                    screenshot_dir,
                    screenshot_prefix,
                )

        for width in widths:
            for signup_field, reset_field in zip(
                signup_appearance[width], reset_appearance[width]
            ):
                signup_cmp = {**signup_field}
                reset_cmp = {**reset_field}
                for key in ("initial", "invalid"):
                    s_state = {**signup_cmp[key]}
                    r_state = {**reset_cmp[key]}
                    s_state.pop("nativeInvalid", None)
                    r_state.pop("nativeInvalid", None)
                    _assert_dict_with_box_shadow(
                        r_state,
                        s_state,
                        label=f"Password field {key} style differs from signup at {width}px",
                    )
                    signup_cmp.pop(key)
                    reset_cmp.pop(key)
                assert reset_cmp == signup_cmp, (
                    f"Password field appearance differs from signup at {width}px: "
                    f"{reset_cmp} != {signup_cmp}"
                )
                assert reset_field["initial"]["ariaInvalid"] is None
                assert reset_field["button"]["className"] == (
                    "registration-password__toggle"
                )
                assert reset_field["button"]["position"] == "absolute"
                assert reset_field["button"]["width"] == 60
                assert reset_field["button"]["height"] == 36
                assert reset_field["button"]["text"] == "Show"
                assert reset_field["button"]["childTags"] == ["SPAN"]
                assert reset_field["button"]["iconCount"] == 0
                assert reset_field["button"]["rightInset"] >= 0
            for s_kbd, r_kbd in zip(
                signup_keyboard_appearance[width], reset_keyboard_appearance[width]
            ):
                _assert_dict_with_box_shadow(
                    r_kbd["input"],
                    s_kbd["input"],
                    label=f"Password field keyboard focus style differs from signup at {width}px",
                )
                s_rest = {k: v for k, v in s_kbd.items() if k != "input"}
                r_rest = {k: v for k, v in r_kbd.items() if k != "input"}
                assert r_rest == s_rest, (
                    f"Password field interaction states differ from signup at {width}px: "
                    f"{s_rest} != {r_rest}"
                )
        assert page.locator(
            ".password-reset-requirement__icon"
        ).count() == 6
        assert page.locator(
            "[data-password-requirements]"
        ).evaluate("element => getComputedStyle(element).listStyleType") == "none"
        assert page.locator(
            "[data-password-requirement]"
        ).evaluate_all(
            """items => items.every(item =>
              getComputedStyle(item).whiteSpace === 'nowrap'
            )"""
        )
        assert page.locator(
            "[data-password-requirement][data-state='neutral'] .password-reset-requirement__icon"
        ).first.evaluate("element => getComputedStyle(element).color") == "rgb(152, 162, 179)"
        assert page.locator(
            "[data-password-requirement]"
        ).evaluate_all(
            """items => items.every(item =>
              item.querySelector('[data-requirement-status]').textContent
                .trim().endsWith(': not yet satisfied')
            )"""
        )

        password_input.fill("🍎" * 7)
        assert page.locator(
            "li[data-password-rule='minimum-length']"
        ).get_attribute("data-state") == "neutral"
        assert page.locator(
            "li[data-password-rule='contains-symbol']"
        ).get_attribute("data-state") == "met"
        assert page.locator(
            "li[data-password-rule='contains-symbol'] .password-reset-requirement__icon"
        ).evaluate(
            "element => getComputedStyle(element).color"
        ) == "rgb(6, 118, 71)"
        page.locator("input[name='new_password1']").fill(
            "Cobalt-Compass-Canvas!6284"
        )
        assert page.locator(
            "li[data-password-rule='minimum-length']"
        ).get_attribute("data-state") == "met"
        assert page.locator(
            "li[data-password-rule='contains-number'], li[data-password-rule='contains-symbol'], li[data-password-rule='not-entirely-numeric']"
        ).evaluate_all("items => items.every(item => item.dataset.state === 'met')")
        assert page.locator(
            "li[data-password-rule='not-common'], li[data-password-rule='not-similar']"
        ).evaluate_all("items => items.every(item => item.dataset.state === 'neutral')")

        page.get_by_role("button", name="Show password", exact=True).click()
        assert password_input.get_attribute("type") == "text"
        assert confirmation_input.get_attribute("type") == "password"
        assert password_input.input_value() == "Cobalt-Compass-Canvas!6284"
        page.get_by_role("button", name="Hide password", exact=True).click()
        assert password_input.get_attribute("type") == "password"

        confirmation_input.fill("Different-Confirmation!6284")
        assert confirmation_input.get_attribute("aria-invalid") == "true"
        assert page.locator("[data-confirmation-feedback]").inner_text() == (
            "Passwords do not match."
        )
        page.get_by_role("button", name="Show confirm password").focus()
        confirmation_toggle = page.locator(
            "[data-password-toggle='id_new_password2']"
        )
        page.keyboard.press("Enter")
        assert confirmation_input.get_attribute("type") == "text"
        assert password_input.get_attribute("type") == "password"
        assert confirmation_toggle.get_attribute("aria-pressed") == "true"
        assert confirmation_input.input_value() == "Different-Confirmation!6284"
        page.keyboard.press("Enter")
        assert confirmation_input.get_attribute("type") == "password"

        page.locator("input[name='new_password2']").fill(
            "Cobalt-Compass-Canvas!6284"
        )
        assert confirmation_input.get_attribute("aria-invalid") is None
        assert page.locator("[data-confirmation-feedback]").is_hidden()

        confirmation_input.fill("Different-Server-Confirmation!6284")
        with page.expect_navigation(wait_until="domcontentloaded"):
            page.get_by_role("button", name="Save password").click()
        assert page.locator("[data-server-mismatch-error]").is_visible()
        assert confirmation_input.get_attribute("aria-invalid") == "true"
        reset_invalid_style = confirmation_input.evaluate(
            """input => {
              input.getAnimations().forEach(animation => animation.finish());
              const style = getComputedStyle(input);
              return {
                borderColor: style.borderColor,
                boxShadow: style.boxShadow,
                outline: style.outline,
              };
            }"""
        )
        _assert_dict_with_box_shadow(
            reset_invalid_style,
            {
                key: signup_appearance[390][0]["invalid"][key]
                for key in ("borderColor", "boxShadow", "outline")
            },
            label="Password reset invalid style at 390px",
        )

        password_input.fill("Cobalt-Compass-Canvas!6284")
        assert page.locator("[data-server-mismatch-error]").is_hidden()
        confirmation_input.fill("Cobalt-Compass-Canvas!6284")
        assert confirmation_input.get_attribute("aria-invalid") is None
        assert page.locator("[data-confirmation-feedback]").is_hidden()

        password_input.fill("password123")
        confirmation_input.fill("password123")
        with page.expect_navigation(wait_until="domcontentloaded"):
            page.get_by_role("button", name="Save password").click()
        common_requirement = page.locator("li[data-password-rule='not-common']")
        assert common_requirement.get_attribute("data-server-checked") == "true"
        assert common_requirement.get_attribute("data-server-failed") == "true"
        assert common_requirement.get_attribute("data-state") == "neutral"
        assert common_requirement.locator(
            "[data-requirement-status]"
        ).text_content().strip() == (
            "Not a commonly used password: not yet satisfied"
        )
        similar_requirement = page.locator("li[data-password-rule='not-similar']")
        assert similar_requirement.get_attribute("data-server-checked") == "true"
        assert similar_requirement.get_attribute("data-server-failed") == "true"
        assert similar_requirement.get_attribute("data-state") == "neutral"
        assert page.get_by_role("alert").count() >= 2
        assert page.get_by_role("alert").first.is_visible()

        password_input = page.locator("input[name='new_password1']")
        confirmation_input = page.locator("input[name='new_password2']")
        password_input.fill("Cobalt-Compass-Canvas!6284")
        confirmation_input.fill("Cobalt-Compass-Canvas!6284")

        for width in (320, 390, 768, 1280):
            page.set_viewport_size({"width": width, "height": 900})
            assert page.evaluate(
                "document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1"
            ), f"Password reset confirmation overflows at {width}px"
            for field_id in ("id_new_password1", "id_new_password2"):
                geometry = page.locator(f"#{field_id}").evaluate(
                    """input => {
                      const toggle = input.parentElement.querySelector('[data-password-toggle]');
                      const inputRect = input.getBoundingClientRect();
                      const toggleRect = toggle.getBoundingClientRect();
                      return {
                        inputLeft: inputRect.left,
                        inputRight: inputRect.right,
                        toggleLeft: toggleRect.left,
                        toggleRight: toggleRect.right,
                        toggleWidth: toggleRect.width,
                        paddingRight: parseFloat(getComputedStyle(input).paddingRight),
                      };
                    }"""
                )
                assert geometry["toggleLeft"] >= geometry["inputLeft"]
                assert geometry["toggleRight"] <= geometry["inputRight"]
                assert geometry["paddingRight"] >= geometry["toggleWidth"]

        page.get_by_role("button", name="Save password").click()
        assert page.wait_for_url(f"**{reverse('accounts:password_reset_complete')}") is None

        page.goto(
            f"{live_server.url}{reverse('accounts:login')}",
            wait_until="domcontentloaded",
        )
        page.locator("input[name='username']").fill(user.email)
        page.locator("input[name='password']").fill(
            "Cobalt-Compass-Canvas!6284"
        )
        page.locator("button.login-submit").click()
        page.wait_for_url(f"**{reverse('home')}")
        assert page.get_by_role("button", name="Sign out").is_visible()
        browser.close()

    user.refresh_from_db()
    assert user.has_usable_password()
    assert user.check_password("Cobalt-Compass-Canvas!6284")
    assert SocialAccount.objects.filter(
        pk=google_account.pk, user=user, provider="google"
    ).exists()
