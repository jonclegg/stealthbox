"""The flows that must be flawless, each on a phone and on a desktop: a link to a browser
signs in and lands on it; signed out, told why and back where you were; take over, type and
paste, hand back; browsers opening and closing under the console; a restart."""

from __future__ import annotations

import re

import pytest
from patchright.sync_api import expect

from tests.support.console_server import PASSWORD

pytestmark = pytest.mark.browser


def two_browsers(server) -> tuple[str, str]:
    """An older browser on a shop and a newer one on a bank; their ids, older first."""
    shop = server.open_browser("https://www.shop.example/cart", "Your cart", opened=1_700_000_000)
    bank = server.open_browser("https://bank.example/sign-in", "Sign in", opened=1_700_000_100)
    return shop, bank


def test_a_link_to_a_browser_signs_in_and_lands_on_it(console, server):
    shop, _ = two_browsers(server)
    # The link a help run's question carries names the API's own port; here the API is on another.
    link = server.console_link(shop)
    assert link.endswith(f"/console#{shop}"), link
    page = console.page
    page.goto(f"/console#{shop}")
    expect(page.get_by_role("heading", name="Sign in to the console")).to_be_visible()
    expect(page.locator("#task")).to_have_value(shop)
    page.get_by_label("Console password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(re.compile(f"/console#{shop}$"))
    expect(page.locator("#browser-title")).to_have_text("shop.example")
    address = page.locator("#browser-address")
    expect(address).to_have_text("https://www.shop.example/cart")
    # A phone has no room for it.
    if console.phone:
        expect(address).to_be_hidden()
    else:
        expect(address).to_be_visible()
    expect(console.preview(shop)).to_have_attribute("aria-current", "page")
    expect(page).to_have_title("shop.example · Stealthbox console")
    console.assert_fits()


def test_signed_out_told_why_and_back_where_you_were(console, server):
    console.allow(401)
    shop, _ = two_browsers(server)
    page = console.sign_in(shop)
    expect(page.locator("#browser-title")).to_have_text("shop.example")
    server.context.devices.sign_out_everyone()
    expect(page.get_by_role("heading", name="Sign in to the console")).to_be_visible(timeout=8000)
    expect(page.locator("#signed-out")).to_have_text(
        "You were signed out of the console. Sign in again to go back to where you were.")
    expect(page.locator("#task")).to_have_value(shop)
    page.get_by_label("Console password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(re.compile(f"/console#{shop}$"))
    expect(page.locator("#browser-title")).to_have_text("shop.example")


def test_handed_over_type_and_paste_then_taken_back(console, server, screen):
    """The console only shows who has the browser: the bot hands it over and takes it back.
    It has no button that changes that (Jon, 2026-11-26)."""
    browser = server.open_browser("https://shop.example/", "Shop")
    server.create("task-drive", "Find a coffee maker under $50", browser=browser)
    server.started("task-drive")
    page = console.sign_in(browser)
    view = page.locator("#view")
    expect(view).to_have_attribute("data-mode", "live")
    tag = page.locator("#view-tag")
    expect(tag).to_have_text("Live")
    expect(tag).to_have_attribute("title", "View only: its agent has not handed it over.")
    for name in ("Take over", "Hand back"):
        expect(page.get_by_role("button", name=name)).to_have_count(0)
    canvas = view.locator("canvas")
    # View only: a tap and keys reach nothing.
    console.tap(canvas)
    page.keyboard.type("no")
    page.wait_for_timeout(400)
    assert screen.clicks() == [] and screen.keys() == [], "view only sent input"
    expect(page.get_by_role("button", name="Paste")).to_be_hidden()
    expect(page.get_by_role("button", name="Keyboard")).to_be_hidden()

    server.hand_over(browser)
    expect(tag).to_have_text("You have control")
    expect(page.locator("#announce")).to_have_text("You have the browser.")
    expect(page.locator("#frame")).to_have_attribute("data-mine", "true")
    expect(console.preview(browser)).to_contain_text("You have it")
    assert server.browser(browser)["held"] is True
    assert server.store.state("task-drive").paused
    # noVNC takes a second tap within a second of the first as a double tap and moves it onto
    # the first; the view-only tap above was elsewhere (the bar under the view was not there yet).
    page.wait_for_timeout(1000)
    box = canvas.bounding_box()
    console.tap(canvas)
    x, y = screen.wait_for(screen.clicks)[-1]
    # The middle of the canvas is the middle of the remote screen, whatever the scale.
    assert abs(x - 640) <= 8 and abs(y - 400) <= 8, (x, y, box)

    if console.phone:
        page.get_by_role("button", name="Keyboard").tap()
        expect(page.locator("#view-keys")).to_be_focused()
    page.keyboard.type("Hi there")
    page.keyboard.press("Backspace")
    # The Backspace comes after the last letter, so it is waited for too.
    screen.wait_for(lambda: "Hi there" in screen.typed() and (True, 0xff08) in screen.keys())

    console.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=console.server.url)
    page.evaluate("navigator.clipboard.writeText('code 481516')", isolated_context=False)
    console.tap(page.get_by_role("button", name="Paste"))
    assert screen.wait_for(screen.clipboard) == ["code 481516"]
    expect(page.locator("#view-note")).to_have_text("Pasted into the browser.")
    # Then Ctrl+V on the remote browser, which runs on Linux.
    screen.wait_for(lambda: (True, 0x76) in screen.keys())
    keys = screen.keys()
    assert keys.index((True, 0xffe3)) < keys.index((True, 0x76)) < keys.index((False, 0xffe3))

    if console.phone:
        # Paste kept the phone's keyboard up; Keyboard puts it away, and the bars come back.
        expect(page.locator("#view-keys")).to_be_focused()
        page.get_by_role("button", name="Keyboard").tap()
        expect(page.get_by_role("button", name="Keyboard")).to_have_attribute("aria-pressed", "false")
    server.take_back(browser)
    expect(tag).to_have_text("Live")
    expect(page.locator("#announce")).to_have_text("Its agent has the browser again.")
    expect(page.get_by_role("button", name="Paste")).to_be_hidden()
    expect(console.preview(browser)).not_to_contain_text("You have it")
    assert server.browser(browser)["held"] is False
    assert not server.store.state("task-drive").paused
    screen.forget()
    console.tap(canvas)
    page.wait_for_timeout(400)
    assert screen.clicks() == [], "view only sent input after it was taken back"


def test_the_newest_shows_first_and_a_new_one_joins_the_strip(console, server):
    shop, bank = two_browsers(server)
    page = console.sign_in()
    expect(page).to_have_url(re.compile(r"/console$"))
    expect(page.locator("#browser-title")).to_have_text("bank.example")
    previews = page.locator("#strip .preview")
    expect(previews).to_have_count(2)
    expect(previews.locator(".site")).to_have_text(["bank.example", "shop.example"])
    expect(console.preview(bank)).to_have_attribute("aria-current", "page")
    # A bot opens another: it joins the strip at the front, and the console shows it as the newest.
    mail = server.open_browser("https://mail.example/", "Inbox")
    expect(previews.locator(".site")).to_have_text(["mail.example", "bank.example", "shop.example"])
    expect(page.locator("#browser-title")).to_have_text("mail.example")
    # Its front page moves: the title and address follow.
    server.navigate(mail, "https://login.mail.example/verify", "Verify it's you")
    expect(page.locator("#browser-title")).to_have_text("login.mail.example")
    expect(console.preview(mail).locator(".site")).to_have_text("login.mail.example")
    expect(page.locator("#browser-address")).to_have_text("https://login.mail.example/verify")
    # A browser with no page yet goes by its title, or as new.
    server.navigate(shop, "about:blank", "")
    expect(console.preview(shop).locator(".site")).to_have_text("New browser")


def test_a_browser_that_closes_says_so_and_never_shows_another_in_its_place(console, server, screen):
    """The owner may be about to sign in, or pay: another bot's browser must not take its place."""
    shop, bank = two_browsers(server)
    page = console.sign_in(bank)
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    server.close_browser(bank)
    expect(console.preview(bank)).to_have_count(0)
    expect(page.get_by_role("heading", name="This browser has closed")).to_be_visible()
    expect(page.locator("#browser-screen")).to_be_hidden()
    expect(console.preview(shop)).to_be_visible()
    expect(console.preview(shop)).not_to_have_attribute("aria-current", "page")
    console.assert_fits()
    # Picking one from the strip shows it.
    console.tap(console.preview(shop))
    expect(page.locator("#browser-title")).to_have_text("shop.example")
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    server.close_browser(shop)
    expect(page.get_by_role("heading", name="This browser has closed")).to_be_visible()
    expect(page.locator("#strip")).to_be_hidden()
    expect(page).to_have_title("Stealthbox console")
    # With no browser asked for, the newest shows, and none at all says so.
    page.goto("/console")
    expect(page.get_by_role("heading", name="No browsers open")).to_be_visible()
    again = server.open_browser("https://shop.example/", "Shop")
    expect(page.locator("#browser-title")).to_have_text("shop.example")
    expect(console.preview(again)).to_be_visible()


def test_an_unknown_browser_in_the_address_says_it_has_closed(console, server):
    page = console.sign_in("b_" + "0" * 22)
    expect(page.get_by_role("heading", name="This browser has closed")).to_be_visible()
    console.assert_fits()
    shop, bank = two_browsers(server)
    expect(page.get_by_role("heading", name="This browser has closed")).to_be_visible()
    expect(page.locator("#browser-screen")).to_be_hidden()
    # The address asks for a browser it has: that one shows.
    console.pick(shop)
    expect(page.locator("#browser-title")).to_have_text("shop.example")
    page.goto("/console")
    expect(page.locator("#browser-title")).to_have_text("bank.example")


def test_a_console_out_of_sight_lets_go_of_the_live_view(console, server, screen):
    shop, _bank = two_browsers(server)
    page = console.sign_in(shop)
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    page.evaluate("""() => {
        Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'hidden'});
        document.dispatchEvent(new Event('visibilitychange'));
    }""", isolated_context=False)
    expect(page.locator("#view")).to_have_attribute("data-mode", "none")
    page.evaluate("""() => {
        Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'visible'});
        document.dispatchEvent(new Event('visibilitychange'));
    }""", isolated_context=False)
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")


def test_stealthbox_helping_shows_on_the_preview_and_the_browser(console, server):
    shop, bank = two_browsers(server)
    page = console.sign_in(bank)
    helping = page.locator("#browser-helping")
    expect(helping).to_be_hidden()
    server.create("task-help", "Get past the check", browser=shop)
    server.started("task-help")
    expect(console.preview(shop).locator(".state")).to_have_text("Stealthbox helping")
    expect(console.preview(bank).locator(".state")).to_have_count(0)
    # The helping line belongs to the browser it works in.
    expect(helping).to_be_hidden()
    console.tap(console.preview(shop))
    expect(page).to_have_url(re.compile(f"#{shop}$"))
    expect(helping).to_have_text("Stealthbox’s agent is working in this browser for the agent that asked.")
    console.assert_fits()
    server.finish("task-help", "Got past it.")
    expect(helping).to_be_hidden()
    expect(console.preview(shop).locator(".state")).to_have_count(0)


def test_a_restart_keeps_the_screen_and_shows_what_is_open_after_it(console, server):
    shop, bank = two_browsers(server)
    console.lose_network()
    page = console.sign_in(shop)
    expect(page.locator("#browser-title")).to_have_text("shop.example")
    server.stop()
    expect(page.locator("#connection")).to_have_text("Reconnecting…", timeout=8000)
    # The page keeps what it showed while Stealthbox is away.
    expect(page.locator("#browser-title")).to_have_text("shop.example")
    expect(page.locator("#strip .preview")).to_have_count(2)
    server.start()
    # The restarted Stealthbox has the shop's browser back (the box keeps bots' browsers), not the bank's.
    server.pool.add_browser("https://www.shop.example/cart", "Your cart", opened=1_700_000_000, key=shop)
    expect(page.locator("#connection")).to_be_hidden(timeout=20000)
    expect(page.locator("#strip .preview")).to_have_count(1)
    expect(console.preview(bank)).to_have_count(0)
    expect(page.locator("#browser-title")).to_have_text("shop.example")
    expect(page.locator("#view")).to_have_attribute("data-mode", "live", timeout=15000)
