"""Settings, a dialog over the console: opening and closing it, the signed-in devices, signing
one out or all of them, the address for a phone, the model key (said whether it is set, and
pasted in behind its Add button), a new password (behind its Change button) signing the other
devices out, and, with no password, the console on this computer choosing its first one."""

from __future__ import annotations

import re

import pytest
from patchright.sync_api import expect

from tests.support.console_server import PASSWORD

pytestmark = pytest.mark.browser

NEW_PASSWORD = "Blue-Kettle-Morning-42"


def open_settings(console):
    page = console.page
    console.tap(page.get_by_role("button", name="Settings"))
    expect(page.get_by_role("dialog", name="Settings")).to_be_visible()
    return page


def test_settings_opens_over_the_console_and_closes_three_ways(console, server, screen):
    browser = server.open_browser("https://shop.example/", "Shop")
    console.sign_in(browser)
    page = open_settings(console)
    dialog = page.get_by_role("dialog", name="Settings")
    # The console stays as it was behind it: the same browser, still live, its address kept.
    expect(page).to_have_url(re.compile(f"#{browser}$"))
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    expect(page.locator("#strip")).to_be_visible()
    # Nothing to fill in until it is asked for.
    expect(page.locator("#password-form")).to_be_hidden()
    expect(dialog.locator("#version")).to_have_text(re.compile(r"^Stealthbox \S+$"))
    console.assert_fits()
    console.tap(dialog.get_by_role("button", name="Close"))
    expect(dialog).to_be_hidden()
    open_settings(console)
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    open_settings(console)
    page.mouse.click(5, page.viewport_size["height"] - 5)
    expect(dialog).to_be_hidden()
    # A press that begins in the dialog and ends outside (selecting text) does not close it.
    open_settings(console)
    console.tap(dialog.get_by_role("button", name="Change…"))
    field = page.get_by_label("Current password")
    field.fill("typed, then dragged over")
    box = field.bounding_box()
    page.mouse.move(box["x"] + box["width"] - 10, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(5, page.viewport_size["height"] - 5)
    page.mouse.up()
    expect(dialog).to_be_visible()
    expect(field).to_have_value("typed, then dragged over")
    # Closed, it keeps nothing half done: shown passwords are hidden again, a question is put away.
    console.tap(page.get_by_role("button", name="Show"))
    console.tap(dialog.get_by_role("button", name="Sign out everywhere"))
    expect(page.locator("#sign-out-all-confirm")).to_be_visible()
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    open_settings(console)
    expect(page.locator("#sign-out-all-confirm")).to_be_hidden()
    expect(page.locator("#password-form")).to_be_hidden()
    console.tap(dialog.get_by_role("button", name="Change…"))
    expect(field).to_have_value("")
    expect(page.get_by_label("New password")).to_have_attribute("type", "password")
    expect(page.get_by_role("button", name="Show")).to_have_attribute("aria-pressed", "false")
    # It ends above the window's edge, whatever it holds.
    edges = dialog.bounding_box()
    assert edges["y"] + edges["height"] <= page.viewport_size["height"]
    page.keyboard.press("Escape")
    expect(page.locator("#browser-title")).to_have_text("shop.example")


def test_the_settings_address_opens_the_dialog_over_the_newest_browser(console, server):
    server.open_browser("https://shop.example/", "Shop")
    console.sign_in()
    page = console.page
    page.goto("/console#/settings")
    expect(page.get_by_role("dialog", name="Settings")).to_be_visible()
    expect(page).to_have_url(re.compile(r"/console$"))
    expect(page.locator("#browser-title")).to_have_text("shop.example")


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


def test_settings_says_whether_the_key_is_set_and_gives_the_share_address(console, server):
    console.sign_in()
    page = open_settings(console)
    expect(page.locator("#key-note")).to_have_text(re.compile(r"^Set\."))
    expect(page.get_by_role("button", name="Replace…")).to_be_visible()
    expect(page.get_by_role("dialog")).not_to_contain_text("Browser")
    # Opened on this computer, with no share, there is no address another device can open.
    expect(page.locator("#share-local")).to_be_visible()
    expect(page.locator("#share-remote")).to_be_hidden()
    address = server.share()
    server.data.model_key.unlink()
    page.keyboard.press("Escape")
    open_settings(console)
    expect(page.locator("#key-note")).to_contain_text("Not set. Optional: add an OpenRouter key")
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
    form = page.locator("#password-form")
    opener = page.get_by_role("button", name="Change…")
    button = page.get_by_role("button", name="Change password")
    expect(form).to_be_hidden()
    mine.tap(opener)
    expect(form).to_be_visible()
    expect(opener).to_be_hidden()
    expect(page.get_by_label("Current password")).to_be_focused()
    # Cancel puts it away and forgets what was typed.
    page.get_by_label("Current password").fill("typed and dropped")
    mine.tap(page.locator("#password-cancel"))
    expect(form).to_be_hidden()
    expect(opener).to_be_focused()
    mine.tap(opener)
    expect(page.get_by_label("Current password")).to_have_value("")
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
    expect(form).to_be_hidden()
    expect(opener).to_be_visible()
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


def test_the_model_key_is_pasted_in_settings_and_checked_first(console, server):
    server.data.model_key.unlink()
    console.allow(400)
    console.sign_in()
    page = open_settings(console)
    expect(page.locator("#key-form")).to_be_hidden()
    console.tap(page.get_by_role("button", name="Add…"))
    field = page.get_by_label("OpenRouter key")
    expect(field).to_be_focused()
    expect(page.locator("#key-form")).to_contain_text("openrouter.ai/keys")
    field.fill("bad-key")
    console.tap(page.get_by_role("button", name="Save key"))
    expect(page.locator("#key-error")).to_contain_text("OpenRouter does not recognise that key")
    assert not server.data.model_key.exists()
    field.fill("sk-or-v1-from-settings")
    console.tap(page.get_by_role("button", name="Save key"))
    expect(page.locator("#key-note")).to_have_text("Saved. OpenRouter accepted the key.")
    expect(page.locator("#key-form")).to_be_hidden()
    assert server.data.model_key.read_text() == "sk-or-v1-from-settings\n"
    console.assert_fits()


def test_with_no_password_this_computer_opens_the_console_and_can_choose_one(console, server):
    server.context.data.console_password.unlink()
    page = console.page
    page.goto("/console")
    console.wait_until_loaded()
    page = open_settings(console)
    expect(page.locator("#password-note")).to_contain_text("The console opens without one on this computer only")
    expect(page.locator("#devices-group")).to_be_hidden()
    console.tap(page.get_by_role("button", name="Set…"))
    expect(page.locator("#current-password-part")).to_be_hidden()
    page.locator("#new-password").fill(NEW_PASSWORD)
    page.locator("#again-password").fill(NEW_PASSWORD)
    console.tap(page.get_by_role("button", name="Set password"))
    expect(page.locator("#password-note")).to_have_text("Password set. This browser is signed in with it.")
    expect(page.get_by_role("button", name="Change…")).to_be_visible()
    expect(page.locator("#devices-group")).to_be_visible()
    assert server.context.password.is_set()
    # Signed in with it: the console still answers after the dialog closes.
    page.keyboard.press("Escape")
    page.reload()
    console.wait_until_loaded()
