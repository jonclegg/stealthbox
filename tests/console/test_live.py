"""The live browser, always the person's to use: what it says when there is no picture, pointer positions under scaling
and pinch zoom, the phone's keyboard, and paste. The screen is the fake RFB server, not a
real browser."""

from __future__ import annotations

import socket
import sys

import pytest
from patchright.sync_api import expect

from tests.support.console_server import FRONT_TAB
from tests.support.fake_rfb import socket_folder

pytestmark = pytest.mark.browser


def a_closed_socket() -> str:
    """A unix socket nothing listens on any more."""
    folder = socket_folder()
    with socket.socket(socket.AF_UNIX) as probe:
        probe.bind(str(folder / "screen"))
    return str(folder / "screen")


def test_no_main_browser_says_so_and_try_again_connects(console, server, screen):
    console.allow(503)
    server.pool.main_socket = None
    page = console.sign_in()
    console.go(f"tab/{FRONT_TAB}")
    message = page.locator("#view-message")
    expect(message).to_contain_text("The main browser is not running")
    expect(page.locator("#view")).to_have_attribute("data-mode", "failed")
    expect(page.locator("#view-tag")).to_have_text("Not live")
    console.assert_fits()

    server.pool.main_socket = screen.path
    console.tap(message.get_by_role("button", name="Try again"))
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    expect(message).to_be_hidden()


def test_a_task_whose_browser_cannot_open_says_so(console, server):
    console.allow(503)
    server.create("task-own", "Find a coffee maker")
    server.started("task-own")
    server.browsers("task-own")
    server.pool.viewer_socket = None
    page = console.sign_in("task-own")
    expect(page.locator("#view-message")).to_contain_text("No browser can be opened for this task right now.")


def test_a_screen_that_does_not_answer_says_so(console, server):
    console.allow(502)
    server.pool.main_socket = a_closed_socket()
    page = console.sign_in()
    console.go(f"tab/{FRONT_TAB}")
    expect(page.locator("#view-message")).to_contain_text("The browser's screen did not answer.")
    expect(page.get_by_role("button", name="Try again")).to_be_visible()
    console.assert_fits()


def test_a_dropped_view_comes_back_by_itself(console, server, screen):
    page = console.sign_in()
    console.open_browser()
    before = screen.connections
    # The API goes away under the view: the bridge closes, and the console connects again.
    server.restart()
    console.lose_network()
    expect(page.locator("#view")).to_have_attribute("data-mode", "live", timeout=15000)
    assert screen.connections > before


def test_pinch_zoom_and_scaling_keep_pointer_positions(console, server, screen):
    page = console.sign_in()
    console.open_browser()
    canvas = page.locator("#view canvas")
    box = canvas.bounding_box()
    # A quarter of the way across and down the canvas is a quarter of the way across the remote screen.
    console.page.mouse.click(box["x"] + box["width"] / 4, box["y"] + box["height"] / 4)
    x, y = screen.wait_for(screen.clicks)[-1]
    assert abs(x - 320) <= 8 and abs(y - 200) <= 8, (x, y)
    # The tap moved nothing on the page.
    assert canvas.bounding_box() == box

    session = console.context.new_cdp_session(page)
    session.send("Emulation.setPageScaleFactor", {"pageScaleFactor": 2})
    page.wait_for_timeout(200)
    screen.forget()
    # Pinched in, the page is drawn twice as large; a pointer at a spot of the canvas still
    # lands on the matching spot of the remote screen.
    assert page.evaluate("visualViewport.scale", isolated_context=False) == 2
    box = canvas.bounding_box()
    page.mouse.click(box["x"] + box["width"] * 0.1, box["y"] + box["height"] * 0.1)
    x, y = screen.wait_for(screen.clicks)[-1]
    assert abs(x - 128) <= 8 and abs(y - 80) <= 8, (x, y)
    session.send("Emulation.setPageScaleFactor", {"pageScaleFactor": 1})


@pytest.mark.parametrize("size", ["phone"])
def test_the_view_stays_in_sight_with_the_phone_keyboard_up(console, server, screen):
    page = console.sign_in()
    console.open_browser()
    page.get_by_role("button", name="Keyboard").tap()
    expect(page.locator("#view-keys")).to_be_focused()
    expect(page.get_by_role("button", name="Keyboard")).to_have_attribute("aria-pressed", "true")
    # The on-screen keyboard takes the lower part of the screen.
    page.set_viewport_size({"width": 375, "height": 420})
    page.wait_for_function("document.getElementById('view').getBoundingClientRect().bottom <= 420")
    view = page.locator("#view").bounding_box()
    assert view["y"] >= 0 and view["y"] + view["height"] <= 420 and view["height"] >= 200, view
    expect(page.locator(".browser-bar")).to_be_hidden()
    page.keyboard.type("ok")
    page.keyboard.press("Enter")
    screen.wait_for(lambda: "ok" in screen.typed() and (True, 0xff0d) in screen.keys())
    console.assert_fits()


@pytest.mark.parametrize("size", ["phone"])
def test_a_wide_font_keeps_the_view_buttons_on_one_row_with_the_tag(console, server, screen):
    """With the keyboard up every pixel counts: a font wider than the Mac's (Linux's) must not push Paste onto a row
    of its own, which took 52 px from the view."""
    page = console.sign_in()
    console.open_browser()
    page.locator("#view-tag").evaluate("tag => { tag.textContent = 'Not live, and a long way from it, all of it'; }")
    tag = page.locator("#view-tag").bounding_box()
    keyboard = page.locator("#keyboard-button").bounding_box()
    paste = page.locator("#paste-button").bounding_box()
    assert keyboard["y"] == paste["y"], (keyboard, paste)
    assert keyboard["y"] < tag["y"] + tag["height"] and tag["y"] < keyboard["y"] + keyboard["height"], (tag, keyboard)


# The shortcut this computer pastes and copies with: Command on a Mac, Control elsewhere.
SHORTCUT = "Meta" if sys.platform == "darwin" else "Control"
CONTROL_L, ALT_L, SUPER_L = 0xFFE3, 0xFFE9, 0xFFEB


@pytest.mark.parametrize("size", ["desktop"])
def test_ctrl_v_on_the_view_pastes_what_this_computer_copied(console, server, screen):
    """The real key press: ⌘V on a Mac, Ctrl+V elsewhere. The browser's paste event carries the text."""
    page = console.sign_in()
    console.open_browser()
    page.locator("#view canvas").click()
    console.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=console.server.url)
    page.evaluate("navigator.clipboard.writeText('from my clipboard')", isolated_context=False)
    screen.forget()
    page.keyboard.press(f"{SHORTCUT}+v")
    assert screen.wait_for(screen.clipboard) == ["from my clipboard"]
    keys = screen.wait_for(lambda: [key for key in screen.keys() if key == (False, CONTROL_L)] and screen.keys())
    # Control+V on the remote, with nothing else held: Alt+V or Super+V is no paste on Linux.
    assert not any(keysym in (ALT_L, SUPER_L) for _, keysym in keys), keys
    assert keys.index((True, CONTROL_L)) < keys.index((True, 0x76)) < keys.index((False, CONTROL_L)), keys


@pytest.mark.parametrize("size", ["desktop"])
def test_command_works_as_control_on_a_mac(console, server, screen):
    """noVNC sends a Mac's Command as Alt; the console sends it as Control, so ⌘A selects all there."""
    console.context.add_init_script("Object.defineProperty(navigator, 'platform', { get: () => 'MacIntel' });")
    page = console.sign_in()
    console.open_browser()
    page.locator("#view canvas").click()
    screen.forget()
    page.keyboard.down("Meta")
    page.keyboard.press("a")
    page.keyboard.up("Meta")
    keys = screen.wait_for(lambda: (False, CONTROL_L) in screen.keys() and screen.keys())
    assert keys == [(True, CONTROL_L), (True, 0x61), (False, 0x61), (False, CONTROL_L)], keys


@pytest.mark.parametrize("size", ["desktop"])
def test_what_the_box_copies_comes_back_to_this_computer(console, server, screen):
    """After ⌘C or Ctrl+C in the view, the remote's new clipboard is written here."""
    page = console.sign_in()
    console.open_browser()
    console.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=console.server.url)
    page.locator("#view canvas").click()
    page.keyboard.press(f"{SHORTCUT}+c")
    screen.copy("copied in the box")
    expect(page.locator("#view-note")).to_have_text("Copied to this computer.")
    assert page.evaluate("navigator.clipboard.readText()", isolated_context=False) == "copied in the box"


@pytest.mark.parametrize("size", ["desktop"])
def test_a_page_writing_the_remote_clipboard_does_not_overwrite_this_one(console, server, screen):
    """With no copy pressed, the text waits for the Copy button: a page or the agent must not
    replace what the person copied on their own computer."""
    page = console.sign_in()
    console.open_browser()
    console.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=console.server.url)
    page.evaluate("navigator.clipboard.writeText('mine')", isolated_context=False)
    expect(page.get_by_role("button", name="Copy")).to_be_hidden()
    screen.copy("written by a page")
    expect(page.get_by_role("button", name="Copy")).to_be_visible()
    assert page.evaluate("navigator.clipboard.readText()", isolated_context=False) == "mine"
    page.get_by_role("button", name="Copy").click()
    expect(page.locator("#view-note")).to_have_text("Copied to this computer.")
    assert page.evaluate("navigator.clipboard.readText()", isolated_context=False) == "written by a page"


def test_a_clipboard_the_browser_will_not_read_is_explained(console, server, screen):
    page = console.sign_in()
    console.open_browser()
    console.tap(page.get_by_role("button", name="Paste"))
    expect(page.locator("#view-error")).to_contain_text("This browser did not let the console read the clipboard.")
    assert screen.clipboard() == []
