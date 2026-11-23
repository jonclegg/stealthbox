"""How the console reads and writes: only the long poll, no faster; deep links and the back
button; a missing task or tab; settings."""

from __future__ import annotations

import re
import time

import pytest
from patchright.sync_api import expect

from tests.support.console_server import FRONT_TAB, LONGEST_WAIT_SECONDS, SECOND_TAB

pytestmark = pytest.mark.browser

POLL = re.compile(r"/v1/open\?wait=(0|25)(&seen=\w+)?$")


def test_only_the_long_poll_and_never_faster_than_it_returns(console, server):
    page = console.sign_in()
    console.open_browser()
    seen = []
    page.on("request", lambda request: seen.append(request.url.split(server.url)[1]))
    seconds = 4 * LONGEST_WAIT_SECONDS
    started = time.monotonic()
    page.wait_for_timeout(seconds * 1000)
    elapsed = time.monotonic() - started
    assert all(POLL.search(url) for url in seen), seen
    # The poll returns after the server's longest wait when nothing changed, and the console
    # asks again only then.
    most = int(elapsed / LONGEST_WAIT_SECONDS) + 1
    assert 1 <= len(seen) <= most, seen


def test_the_address_follows_what_is_open_and_back_and_reload_work(console, server):
    page = console.sign_in()
    console.tap(console.row(f"tab/{SECOND_TAB}"))
    expect(page).to_have_url(re.compile(f"#tab/{SECOND_TAB}$"))
    expect(page.locator("#browser-title")).to_have_text("https://news.example.org/today")
    if console.phone:
        page.locator("#browser-screen .back").tap()
        expect(page.locator(".rail")).to_be_visible()
    console.tap(console.row(f"tab/{FRONT_TAB}"))
    expect(page.locator("#browser-title")).to_have_text("https://www.example.com/shop")
    page.go_back()
    if console.phone:
        expect(page.locator(".rail")).to_be_visible()
        page.go_back()
    expect(page).to_have_url(re.compile(f"#tab/{SECOND_TAB}$"))
    expect(page.locator("#browser-title")).to_have_text("https://news.example.org/today")
    page.reload()
    expect(page.locator("#browser-title")).to_have_text("https://news.example.org/today")
    page.goto("/console#/settings")
    expect(page.get_by_role("heading", name="Settings")).to_be_visible()
    page.go_back()
    expect(page.locator("#browser-title")).to_have_text("https://news.example.org/today")


def test_a_task_that_does_not_exist_says_so(console, server):
    console.allow(404)
    page = console.sign_in()
    page.goto("/console#task-nowhere")
    expect(page.get_by_role("heading", name="Not open")).to_be_visible()
    expect(page.locator("#missing-text")).to_have_text("Stealthbox has no task task-nowhere.")
    console.tap(page.get_by_role("link", name="Show what is open"))
    expect(page).to_have_url(re.compile(r"/console#?$"))
    expect(page.locator("#missing-screen")).to_be_hidden()


def test_a_closed_task_says_its_browser_is_gone(console, server):
    server.create("task-closed", "Find a kettle")
    server.started("task-closed")
    server.finish("task-closed", "Found one.")
    server.store.close("task-closed", "user")
    page = console.sign_in("task-closed")
    expect(page.locator("#missing-text")).to_have_text("Task task-closed is closed; its browser is gone.")
    assert console.sockets == []


def test_a_tab_that_closed_says_so(console, server):
    console.allow(404)
    page = console.sign_in()
    page.goto("/console#tab/deadbeef00")
    expect(page.get_by_role("heading", name="Not open")).to_be_visible()
    expect(page.locator("#missing-text")).to_have_text("That tab is not open any more.")
    console.assert_fits()


def test_settings_lists_devices_and_signs_one_out_after_asking(devices, server):
    mine, other = devices(), devices()
    other.allow(401)
    page = mine.sign_in()
    other.sign_in()
    page.goto("/console#/settings")
    items = page.locator("#devices .item")
    expect(items).to_have_count(2)
    expect(items.filter(has_text="This device")).to_have_count(1)
    expect(page.locator("#share-local")).to_be_visible()
    second = items.filter(has_not_text="This device")
    mine.tap(second.get_by_role("button", name="Sign out"))
    expect(second.locator(".confirm")).to_be_visible()
    mine.tap(second.locator(".confirm").get_by_role("button", name="Sign out"))
    expect(items).to_have_count(1)
    expect(page.locator("#devices-note")).to_contain_text("Signed out")
    expect(other.page.locator("#signed-out")).to_be_visible(timeout=8000)


def test_settings_says_what_is_set_up_and_gives_the_share_address(console, server):
    page = console.sign_in()
    page.goto("/console#/settings")
    setup = page.locator("#setup")
    expect(setup.locator(".item")).to_have_count(4)
    expect(setup.locator(".item").filter(has_text="Model key")).to_contain_text("Set")
    expect(setup.locator(".item").filter(has_text="Share link")).to_contain_text("Off")
    expect(page.locator("#share-local")).to_be_visible()
    address = server.share()
    page.reload()
    expect(setup.locator(".item").filter(has_text="Share link")).to_contain_text("On")
    expect(page.locator("#share-local")).to_be_hidden()
    expect(page.locator("#share-address")).to_have_text(f"{address}/console")


def test_sign_out_everywhere_asks_then_signs_this_device_out_too(console, server):
    console.allow(401)
    page = console.sign_in()
    page.goto("/console#/settings")
    console.tap(page.get_by_role("button", name="Sign out everywhere"))
    expect(page.locator("#sign-out-all-confirm")).to_contain_text("Sign out every device, this one too?")
    console.tap(page.locator("#sign-out-all-confirm").get_by_role("button", name="Sign out everywhere"))
    expect(page.locator("#signed-out")).to_be_visible()
    assert server.context.devices.listing(None) == []
