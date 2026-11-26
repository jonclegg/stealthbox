"""Settings: the signed-in devices, signing one out or all of them, what is set up, the
address to share, and a new password signing the other devices out."""

from __future__ import annotations

import re

import pytest
from patchright.sync_api import expect

from tests.support.console_server import PASSWORD

pytestmark = pytest.mark.browser

NEW_PASSWORD = "Blue-Kettle-Morning-42"


def open_settings(console):
    page = console.page
    page.goto("/console#/settings")
    expect(page.get_by_role("heading", name="Settings")).to_be_visible()
    expect(page).to_have_title("Settings · Stealthbox console")
    return page


def test_settings_lists_devices_and_signs_one_out_after_asking(devices, server):
    mine, other = devices(), devices()
    other.allow(401)
    mine.sign_in()
    other.sign_in()
    page = open_settings(mine)
    items = page.locator("#devices .item")
    expect(items).to_have_count(2)
    expect(items.filter(has_text="This device")).to_have_count(1)
    second = items.filter(has_not_text="This device")
    mine.tap(second.get_by_role("button", name="Sign out"))
    expect(second.locator(".confirm")).to_be_visible()
    expect(second.get_by_role("button", name="Cancel")).to_be_focused()
    mine.tap(second.get_by_role("button", name="Cancel"))
    expect(second.locator(".confirm")).to_be_hidden()
    mine.tap(second.get_by_role("button", name="Sign out"))
    mine.tap(second.locator(".confirm").get_by_role("button", name="Sign out"))
    expect(items).to_have_count(1)
    expect(page.locator("#devices-note")).to_contain_text("Signed out")
    expect(other.page.locator("#signed-out")).to_be_visible(timeout=8000)
    mine.assert_fits()


def test_sign_out_everywhere_asks_then_signs_this_device_out_too(console, server):
    console.allow(401)
    console.sign_in()
    page = open_settings(console)
    console.tap(page.get_by_role("button", name="Sign out everywhere"))
    expect(page.locator("#sign-out-all-confirm")).to_contain_text("Sign out every device, this one too?")
    console.tap(page.locator("#sign-out-all-confirm").get_by_role("button", name="Sign out everywhere"))
    expect(page.locator("#signed-out")).to_be_visible()
    # Settings is not where a sign-in brings anyone back to.
    expect(page.locator("#task")).to_have_value("")
    assert server.context.devices.listing(None) == []


def test_settings_says_what_is_set_up_and_gives_the_share_address(console, server):
    console.sign_in()
    page = open_settings(console)
    setup = page.locator("#setup")
    expect(setup.locator(".item")).to_have_count(4)
    expect(setup.locator(".item").filter(has_text="Browser")).to_contain_text("Ready")
    expect(setup.locator(".item").filter(has_text="Model key")).to_contain_text("Set")
    expect(setup.locator(".item").filter(has_text="Share link")).to_contain_text("Off")
    expect(setup.locator(".item").filter(has_text="Version")).to_be_visible()
    # Opened on this computer, with no share, there is no address another device can open.
    expect(page.locator("#share-local")).to_be_visible()
    expect(page.locator("#share-remote")).to_be_hidden()
    address = server.share()
    page.reload()
    expect(setup.locator(".item").filter(has_text="Share link")).to_contain_text("On")
    expect(page.locator("#share-local")).to_be_hidden()
    expect(page.locator("#share-address")).to_have_text(f"{address}/console")
    console.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=console.server.url)
    console.tap(page.get_by_role("button", name="Copy"))
    expect(page.locator("#copy-note")).to_have_text("Copied.")
    assert page.evaluate("navigator.clipboard.readText()", isolated_context=False) == f"{address}/console"
    console.assert_fits()


def test_opened_by_another_name_the_share_address_is_this_one(elsewhere, server):
    elsewhere.sign_in()
    page = open_settings(elsewhere)
    expect(page.locator("#share-address")).to_have_text(f"{elsewhere.url}/console")
    expect(page.locator("#share-local")).to_be_hidden()
    elsewhere.assert_fits()


def test_changing_the_password_signs_the_other_devices_out(devices, server):
    mine, other = devices(), devices()
    other.allow(401)
    mine.sign_in()
    other.sign_in()
    page = open_settings(mine)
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
    other.wait_until_loaded()

    # This device is still signed in: the console still follows the browsers.
    browser = server.open_browser("https://shop.example/", "Shop")
    page.goto("/console")
    expect(page.locator("#browser-title")).to_have_text("shop.example")
    expect(mine.preview(browser)).to_be_visible()
