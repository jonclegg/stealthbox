"""The sign-in page and the one-time pages: their feedback as you type and after you send."""

from __future__ import annotations

import re

import pytest
from patchright.sync_api import expect

from stealthbox.api.auth import GUESSABLE, strength
from stealthbox.api.links import KEY, PASSWORD
from stealthbox.api.pages import CONSOLE
from stealthbox.config import Config
from tests.support.console_server import PASSWORD as CONSOLE_PASSWORD

pytestmark = pytest.mark.browser

SAMPLES = ["", "short", "abcdefghij", "aaaaaaaaaaaa", "MyPassword123", "stealthbox-2026!", "sunshinees7",
           "sunshinee", "Summer2024!", "correct horse battery staple", "Tr0ub4dor&3xyz", "ñandú-über-straße"]


def test_a_wrong_password_says_how_many_tries_are_left_and_keeps_the_browser(console, server):
    console.allow(401)
    browser = server.open_browser("https://shop.example/", "Shop")
    page = console.page
    page.goto(f"/console#{browser}")
    page.get_by_label("Console password").fill("not it")
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("alert")).to_have_text("Wrong password. 4 tries left, then sign-in locks for 15 minutes.")
    expect(page.locator("#task")).to_have_value(browser)
    expect(page.locator("#signed-out")).to_be_hidden()
    console.assert_fits()
    page.get_by_label("Console password").fill(CONSOLE_PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(re.compile(f"/console#{browser}$"))
    expect(page.locator("#browser-title")).to_have_text("shop.example")


def test_locked_out_says_for_how_long(console, server):
    console.allow(401, 429)
    page = console.page
    page.goto("/console")
    for _ in range(Config(data_dir=server.data.root).sign_in_tries):
        page.get_by_label("Console password").fill("not it")
        page.get_by_role("button", name="Sign in").click()
        expect(page.get_by_role("alert")).to_be_visible()
    expect(page.get_by_role("alert")).to_have_text("Wrong password. Sign-in is locked for 15 minutes.")
    page.get_by_label("Console password").fill("not it either")
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("alert")).to_have_text(re.compile(r"^Too many wrong passwords\. Try again in 15 minutes"))


def test_the_password_page_shows_strength_and_match_as_you_type(console, server):
    link = server.context.links.issue(PASSWORD)
    page = console.page
    page.goto(f"/link/{link.code}")
    expect(page.get_by_role("heading", name="Choose a new console password")).to_be_visible()
    save = page.get_by_role("button", name="Save password")
    expect(save).to_be_disabled()
    password, again = page.get_by_label("New password"), page.get_by_label("Confirm password")
    password.fill("abc")
    expect(page.locator("#password-verdict")).to_have_text("Too short")
    expect(page.locator("#password-advice")).to_have_text("At least 8 characters")
    password.fill("Blue-Kettle-Morning-42")
    expect(page.locator("#password-verdict")).to_have_text("Very strong")
    expect(page.locator("#password-advice")).to_have_text("")
    expect(save).to_be_disabled()
    again.fill("Blue-Kettle-Morning-4")
    again.blur()
    expect(page.locator("#again-error")).to_have_text("Doesn’t match the password above")
    again.fill("Blue-Kettle-Morning-42")
    expect(page.locator(".tick")).to_have_class("tick on")
    expect(save).to_be_enabled()
    save.click()
    expect(page.get_by_role("heading", name="Saved")).to_be_visible()
    expect(page.locator("body")).to_contain_text("Password saved. Every other device is signed out.")
    page.get_by_role("link", name="Open the console").click()
    expect(page.locator("#app")).to_be_visible()
    console.wait_until_loaded()


def test_the_key_page_says_it_is_checking_then_that_it_is_saved(console, server):
    link = server.context.links.issue(KEY)
    page = console.page
    page.goto(f"/link/{link.code}")
    key = page.get_by_label("OpenRouter key")
    expect(key).to_have_attribute("placeholder", "sk-or-v1-...")
    key.fill("sk-or-v1-new")
    button = page.get_by_role("button", name="Check and save")
    # What the button says once the form is on its way (the page's own handler runs first).
    page.evaluate("""document.forms[0].addEventListener('submit', (event) => {
        const button = event.target.querySelector('button[type=submit]');
        sessionStorage.setItem('seen', JSON.stringify([button.textContent, button.disabled]));
    })""", isolated_context=False)
    button.click()
    expect(page.get_by_role("heading", name="Saved")).to_be_visible()
    expect(page.locator("body")).to_contain_text("OpenRouter accepted the key.")
    expect(page.locator(".next-step")).to_contain_text("You can close this tab.")
    expect(page.locator("body")).not_to_contain_text("only you can read")
    assert page.evaluate("JSON.parse(sessionStorage.getItem('seen'))", isolated_context=False) == ["Checking the key…", True]
    assert server.data.model_key.read_text() == "sk-or-v1-new\n"


@pytest.mark.parametrize("size", ["desktop"])
def test_the_settings_meter_scores_passwords_exactly_as_the_server_does(console, server):
    page = console.sign_in()
    scored = page.evaluate("""async (samples) => {
        const { strength, MIN_STRENGTH } = await import('/console/strength.js');
        return { scores: samples.map(strength), least: MIN_STRENGTH };
    }""", SAMPLES, isolated_context=False)
    config = Config(data_dir=server.data.root)
    assert scored["scores"] == [list(strength(sample, config.password_min_length)) for sample in SAMPLES]
    assert scored["least"] == config.password_min_strength
    module = (CONSOLE / "strength.js").read_text()
    assert f"const MIN_LENGTH = {config.password_min_length};" in module
    assert str(list(GUESSABLE)) in module
