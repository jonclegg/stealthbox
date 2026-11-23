"""The flows that must be flawless, each on a phone and on a desktop: a link to a task, signing
out and in, a restart mid-view, a changed password, a saved login."""

from __future__ import annotations

import re

import pytest
from patchright.sync_api import expect

from stealthbox.api.links import LOGIN
from tests.support.console_server import PASSWORD, SECOND_TAB as SECOND, tab

pytestmark = pytest.mark.browser

NEW_PASSWORD = "Blue-Kettle-Morning-42"


def with_own_browser(server, task_id="task-bills", site="example.com"):
    server.create(task_id, "Download my last 12 power bills as PDFs.")
    server.started(task_id, site=site)
    server.browsers(task_id)


# A link to a task: sign in, land on that exact task.

def test_a_link_to_a_task_signs_in_and_lands_on_that_task(console, server):
    server.create("task-other", "Check my order status")
    with_own_browser(server)
    page = console.page
    page.goto("/console#task-bills")
    expect(page.get_by_role("heading", name="Sign in to the console")).to_be_visible()
    expect(page.locator("#task")).to_have_value("task-bills")
    page.get_by_label("Console password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(re.compile(r"/console#task-bills$"))
    expect(page.locator("#browser-title")).to_have_text("example.com · Download my last 12 power bills as PDFs.")
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    expect(console.row("task-bills")).to_have_attribute("aria-current", "page")
    assert console.sockets == ["/viewer/task-bills"]
    console.assert_fits()


# Get signed out, be told why, sign in again and land where you were.

def test_signed_out_told_why_and_back_where_you_were(console, server):
    console.allow(401)
    with_own_browser(server, "task-here")
    page = console.sign_in("task-here")
    expect(page.locator("#browser-title")).to_contain_text("Download my last 12")
    server.context.devices.sign_out_everyone()
    expect(page.get_by_role("heading", name="Sign in to the console")).to_be_visible(timeout=8000)
    expect(page.locator("#signed-out")).to_have_text(
        "You were signed out of the console. Sign in again to go back to where you were.")
    expect(page.locator("#task")).to_have_value("task-here")
    page.get_by_label("Console password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(re.compile(r"/console#task-here$"))
    expect(page.locator("#browser-title")).to_contain_text("Download my last 12")


# Lose the connection or have the server restart mid-view, and recover without a blank screen.

def test_a_restart_mid_view_recovers_without_a_blank_screen(console, server):
    console.lose_network()
    page = console.sign_in()
    console.open_browser()
    expect(page.locator("#browser-title")).to_have_text("https://www.example.com/shop")
    expect(console.row(f"tab/{SECOND}")).to_have_count(1)
    server.stop()
    expect(page.locator("#connection")).to_have_text("Reconnecting…", timeout=8000)
    # What was on screen stays: the address, the list, no blank.
    expect(page.locator("#browser-title")).to_have_text("https://www.example.com/shop")
    expect(console.row(f"tab/{SECOND}")).to_have_count(1)
    server.start()
    expect(page.locator("#connection")).to_be_hidden(timeout=20000)
    expect(page.locator("#view")).to_have_attribute("data-mode", "live", timeout=15000)
    expect(page.locator("#browser-title")).to_have_text("https://www.example.com/shop")


# Change the password and see other devices signed out.

def test_change_the_password_and_other_devices_are_signed_out(devices, server):
    mine, other = devices(), devices()
    other.allow(401)
    page = mine.sign_in()
    other.sign_in()
    page.goto("/console#/settings")
    expect(page.get_by_role("heading", name="Settings")).to_be_visible()
    button = page.get_by_role("button", name="Change password")
    expect(button).to_be_disabled()
    page.get_by_label("Current password").fill(PASSWORD)
    page.get_by_label("New password").fill("short")
    expect(page.locator("#new-password-verdict")).to_have_text("Too short")
    expect(button).to_be_disabled()
    page.get_by_label("New password").fill(NEW_PASSWORD)
    expect(page.locator("#new-password-verdict")).to_have_text(re.compile("Strong|Very strong"))
    page.get_by_label("Confirm password").fill(NEW_PASSWORD + "x")
    page.get_by_label("Confirm password").blur()
    expect(page.locator("#again-password-error")).to_have_text("Doesn’t match the password above")
    expect(button).to_be_disabled()
    page.get_by_label("Confirm password").fill(NEW_PASSWORD)
    expect(button).to_be_enabled()
    mine.tap(button)
    expect(page.locator("#password-note")).to_have_text("Password changed. Every other device is signed out.")
    expect(page.locator("#devices .item")).to_have_count(1)
    expect(page.locator("#devices .item")).to_contain_text("This device")

    expect(other.page.locator("#signed-out")).to_be_visible(timeout=8000)
    other.page.get_by_label("Console password").fill(NEW_PASSWORD)
    other.page.get_by_role("button", name="Sign in").click()
    expect(other.page.locator("#app")).to_be_visible()

    # This device is still signed in: the list still follows the tabs.
    server.tabs(*server.tab_list, tab("c9d8e7f6", "https://third.example.net/", "Third"))
    expect(mine.row("tab/c9d8e7f6")).to_have_count(1, timeout=8000)


# Save a login from a one-time link, and see it in Settings.

def test_save_a_login_from_a_link_and_see_it_in_settings(console, server):
    link = server.context.links.issue(LOGIN, "shop.example")
    page = console.page
    page.goto(f"/link/{link.code}")
    expect(page.get_by_role("heading", name="Save your shop.example login")).to_be_visible()
    console.assert_fits()
    page.get_by_label("Email or mobile number").fill("amy@example.com")
    page.get_by_label("Password").fill("not-a-real-one-9")
    page.get_by_role("button", name="Save login").click()
    expect(page.get_by_role("heading", name="Saved")).to_be_visible()
    expect(page.locator("body")).to_contain_text("Stealthbox will sign in to shop.example with this login.")

    console.sign_in()
    page.goto("/console#/settings")
    logins = page.locator("#logins")
    expect(logins.locator(".item")).to_have_count(1)
    expect(logins).to_contain_text("shop.example")
    expect(logins).to_contain_text("amy@example.com")
    assert "not-a-real-one-9" not in page.content()
    console.assert_fits()
    console.tap(logins.get_by_role("button", name="Forget"))
    expect(logins).to_contain_text("Forget the login for shop.example?")
    console.tap(logins.locator(".confirm").get_by_role("button", name="Forget"))
    expect(page.locator("#logins-note")).to_have_text("Forgot the login for shop.example.")
    expect(logins.locator(".item")).to_have_count(0)
    assert server.logins.list() == []
