"""The main flow with the keyboard alone: sign in, reach a tab in the list, type into the
browser, leave it again."""

from __future__ import annotations

import re

import pytest
from patchright.sync_api import expect

from tests.support.console_server import PASSWORD, SECOND_TAB

pytestmark = pytest.mark.browser


def tab_to(page, locator, most=60, key="Tab"):
    """Press Tab (or Shift+Tab) until `locator` has focus, as a keyboard user would."""
    for _ in range(most):
        if locator.evaluate("node => node === document.activeElement"):
            return
        page.keyboard.press(key)
    raise AssertionError(f"Tab never reached {locator}")


def test_the_main_flow_works_with_the_keyboard_alone(console, server, screen):
    page = console.page
    page.goto("/console")
    expect(page.get_by_label("Console password")).to_be_focused()
    page.keyboard.type(PASSWORD)
    page.keyboard.press("Enter")
    console.wait_until_loaded()

    tab_to(page, console.row(f"tab/{SECOND_TAB}"))
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile(f"#tab/{SECOND_TAB}$"))
    expect(page.locator("#browser-title")).to_have_text("https://news.example.org/today")
    expect(page.locator("#browser-title")).to_be_focused()
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    assert ("show_tab", SECOND_TAB) in server.pool.calls

    tab_to(page, page.locator("#view canvas"))
    page.keyboard.type("abc")
    expect(page.locator(".view-hint")).to_be_visible()
    page.keyboard.press("Tab")
    screen.wait_for(lambda: "abc" in screen.typed() and (True, 0xff09) in screen.keys())
    # Tab went to the remote page; F6 leaves the view for the address.
    page.keyboard.press("F6")
    expect(page.locator("#browser-title")).to_be_focused()
    # The rest of the page is reachable again: Full screen is next.
    page.keyboard.press("Tab")
    expect(page.get_by_role("button", name="Full screen")).to_be_focused()
