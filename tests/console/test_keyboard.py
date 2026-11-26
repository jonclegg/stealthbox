"""The main flow with the keyboard alone: sign in, Tab to a preview and pick it with Enter,
take over and type into the browser, leave the view with F6, hand back."""

from __future__ import annotations

import re

import pytest
from patchright.sync_api import expect

from tests.support.console_server import PASSWORD

pytestmark = pytest.mark.browser


def tab_to(page, locator, most=60, key="Tab"):
    """Press Tab (or Shift+Tab) until `locator` has focus, as a keyboard user would."""
    for _ in range(most):
        if locator.evaluate("node => node === document.activeElement"):
            return
        page.keyboard.press(key)
    raise AssertionError(f"Tab never reached {locator}")


def test_the_main_flow_works_with_the_keyboard_alone(console, server, screen):
    shop = server.open_browser("https://shop.example/", "Shop", opened=1_700_000_000)
    server.open_browser("https://bank.example/", "Bank", opened=1_700_000_100)
    page = console.page
    page.goto("/console")
    expect(page.get_by_label("Console password")).to_be_focused()
    page.keyboard.type(PASSWORD)
    page.keyboard.press("Enter")
    console.wait_until_loaded()
    expect(page.locator("#browser-title")).to_have_text("bank.example")

    tab_to(page, console.preview(shop))
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile(f"#{shop}$"))
    expect(page.locator("#browser-title")).to_have_text("shop.example")
    expect(page.locator("#browser-title")).to_be_focused()
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    # Watching, the view is not a stop on the way: Tab passes it by, and the phone's typing
    # field (focused by the Keyboard button only) never is one.
    assert page.locator("#view canvas").get_attribute("tabindex") == "-1"
    assert page.locator("#view-keys").get_attribute("tabindex") == "-1"

    tab_to(page, page.get_by_role("button", name="Take over"))
    page.keyboard.press("Enter")
    expect(page.locator("#view-tag")).to_have_text("You have control")
    expect(page.get_by_role("button", name="Hand back")).to_be_focused()
    tab_to(page, page.locator("#view canvas"))
    page.keyboard.type("abc")
    expect(page.locator(".view-hint")).to_be_visible()
    page.keyboard.press("Tab")
    screen.wait_for(lambda: "abc" in screen.typed() and (True, 0xff09) in screen.keys())
    # Tab went to the remote page; F6 leaves the view.
    page.keyboard.press("F6")
    expect(page.get_by_role("button", name="Hand back")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator("#view-tag")).to_have_text("Live")
    expect(page.get_by_role("button", name="Take over")).to_be_focused()
    assert server.browser(shop)["held"] is False
