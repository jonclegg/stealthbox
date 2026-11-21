"""The main flow with the keyboard alone: sign in, start a task, open one that needs you,
press Done, take over and type into the browser, hand back."""

from __future__ import annotations

import re

import pytest
from patchright.sync_api import expect

from stealthbox.tasks.log import USER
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
    server.create("task-needs", "Download my bills")
    server.started("task-needs")
    server.ask("task-needs", USER, "Sign in, then press Done, carry on.")
    page = console.page
    page.goto("/console")
    expect(page.get_by_label("Console password")).to_be_focused()
    page.keyboard.type(PASSWORD)
    page.keyboard.press("Enter")
    console.wait_until_loaded()

    start = page.get_by_label("Ask Stealthbox to do something")
    tab_to(page, start)
    page.keyboard.type("Check my order status")
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile(r"#task-[a-z0-9]+$"))
    expect(page.locator("#task-message")).to_have_text("Check my order status")
    expect(page.locator("#task-title")).to_be_focused()
    new_task = page.url.split("#")[1]

    if console.phone:
        tab_to(page, page.locator("#task-screen .back"))
        page.keyboard.press("Enter")
    row = page.locator('.row[href="#task-needs"]')
    tab_to(page, row)
    page.keyboard.press("Enter")
    expect(page.locator("#task-state")).to_have_text("Needs you")
    tab_to(page, page.get_by_role("button", name="Done, carry on"))
    page.keyboard.press("Enter")
    expect(page.locator("#task-state")).to_have_text("Working")

    server.started("task-needs")
    take_over = page.get_by_role("button", name="Take over")
    tab_to(page, take_over)
    page.keyboard.press("Enter")
    expect(page.locator("#task-state")).to_have_text("Paused")
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    tab_to(page, page.locator("#view canvas"))
    page.keyboard.type("abc")
    expect(page.locator(".view-hint")).to_be_visible()
    page.keyboard.press("Tab")
    screen.wait_for(lambda: "abc" in screen.typed() and (True, 0xff09) in screen.keys())
    # Tab went to the remote page; F6 leaves the view.
    page.keyboard.press("F6")
    expect(page.get_by_role("button", name="Hand back")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator("#task-state")).to_have_text("Working")
    assert server.pool.runs(new_task) == [2]
