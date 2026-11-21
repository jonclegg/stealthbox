"""The live browser: what it says when there is no picture, pointer positions under scaling
and pinch zoom, the phone's keyboard, and paste. The screen is the fake RFB server, not a
real browser."""

from __future__ import annotations

import socket
import sys

import pytest
from patchright.sync_api import expect

from tests.support.console_server import jpeg
from tests.support.fake_rfb import socket_folder

pytestmark = pytest.mark.browser


def working_task(server, task_id="task-live"):
    server.create(task_id, "Find a coffee maker under $50")
    server.started(task_id)
    server.step(task_id, 'click (45,355) "Under $50"', "48 results", "Only makers under $50.", shot=jpeg((200, 60, 60)))


def a_closed_socket() -> str:
    """A unix socket nothing listens on any more."""
    folder = socket_folder()
    with socket.socket(socket.AF_UNIX) as probe:
        probe.bind(str(folder / "screen"))
    return str(folder / "screen")


def test_no_browser_says_so_and_shows_the_last_screenshot(console, server, screen):
    console.allow(503)
    working_task(server)
    server.pool.viewer_socket = None
    page = console.sign_in("task-live")
    message = page.locator("#view-message")
    expect(message).to_contain_text("No browser can be opened for this task right now. Showing the last screenshot.")
    expect(page.locator("#view")).to_have_attribute("data-mode", "failed")
    expect(page.locator("#view-tag")).to_have_text("Not live")
    poster = page.locator("#view-poster")
    expect(poster).to_be_visible()
    expect(poster).to_have_attribute("src", "/v1/tasks/task-live/shots/00001.jpg")
    assert poster.evaluate("image => image.complete && image.naturalWidth") == 1280

    server.pool.viewer_socket = screen.path
    console.tap(message.get_by_role("button", name="Try again"))
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    expect(poster).to_be_hidden()


def test_a_screen_that_does_not_answer_says_so(console, server):
    console.allow(502)
    working_task(server)
    server.pool.viewer_socket = a_closed_socket()
    page = console.sign_in("task-live")
    expect(page.locator("#view-message")).to_contain_text(
        "The browser's screen did not answer. Showing the last screenshot.")
    expect(page.get_by_role("button", name="Try again")).to_be_visible()
    console.assert_fits()


def test_a_dropped_view_comes_back_by_itself(console, server, screen):
    working_task(server)
    page = console.sign_in("task-live")
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    before = screen.connections
    # The screen goes away under the view: the bridge closes, and the console connects again.
    server.restart()
    console.lose_network()
    expect(page.locator("#view")).to_have_attribute("data-mode", "live", timeout=15000)
    assert screen.connections > before


def test_pinch_zoom_and_scaling_keep_pointer_positions(console, server, screen):
    working_task(server)
    server.store.pause("task-live")
    page = console.sign_in("task-live")
    canvas = page.locator("#view canvas")
    expect(page.locator("#view-tag")).to_have_text("You have control")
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
    working_task(server)
    server.store.pause("task-live")
    page = console.sign_in("task-live")
    page.get_by_role("button", name="Keyboard").tap()
    expect(page.locator("#view-keys")).to_be_focused()
    expect(page.get_by_role("button", name="Keyboard")).to_have_attribute("aria-pressed", "true")
    # The on-screen keyboard takes the lower part of the screen.
    page.set_viewport_size({"width": 375, "height": 420})
    page.wait_for_function("document.getElementById('view').getBoundingClientRect().bottom <= 420")
    view = page.locator("#view").bounding_box()
    assert view["y"] >= 0 and view["y"] + view["height"] <= 420 and view["height"] >= 200, view
    expect(page.locator("#task-message")).to_be_hidden()
    expect(page.locator("#banner")).to_be_hidden()
    page.keyboard.type("ok")
    page.keyboard.press("Enter")
    screen.wait_for(lambda: "ok" in screen.typed() and (True, 0xff0d) in screen.keys())
    console.assert_fits()


@pytest.mark.parametrize("size", ["phone"])
def test_a_wide_font_keeps_the_view_buttons_on_one_row_with_the_tag(console, server, screen):
    """With the keyboard up every pixel counts: a font wider than the Mac's (Linux's) must not push Paste onto a row
    of its own, which took 52 px from the view."""
    working_task(server)
    server.store.pause("task-live")
    page = console.sign_in("task-live")
    expect(page.locator("#view-tag")).to_have_text("You have control")
    page.locator("#view-tag").evaluate("tag => { tag.textContent = 'You have control of the browser, all of it'; }")
    tag = page.locator("#view-tag").bounding_box()
    keyboard = page.locator("#keyboard-button").bounding_box()
    paste = page.locator("#paste-button").bounding_box()
    assert keyboard["y"] == paste["y"], (keyboard, paste)
    assert keyboard["y"] < tag["y"] + tag["height"] and tag["y"] < keyboard["y"] + keyboard["height"], (tag, keyboard)


@pytest.mark.parametrize("size", ["desktop"])
def test_ctrl_v_on_the_view_pastes_what_this_computer_copied(console, server, screen):
    working_task(server)
    server.store.pause("task-live")
    page = console.sign_in("task-live")
    expect(page.locator("#view-tag")).to_have_text("You have control")
    page.locator("#view canvas").click()
    console.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=console.server.url)
    page.evaluate("navigator.clipboard.writeText('from my clipboard')", isolated_context=False)
    # The press itself stays here; the browser's paste event carries the text.
    page.keyboard.down("Control")
    page.keyboard.press("v")
    page.keyboard.up("Control")
    if sys.platform == "darwin":
        # Chromium on a Mac pastes with Command, so Control+V fires no paste event there. On Linux it
        # fires one by itself, carrying the clipboard written above (an earlier test's text without it).
        page.locator("#view canvas").evaluate("""canvas => {
            const data = new DataTransfer();
            data.setData('text/plain', 'from my clipboard');
            canvas.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
        }""")
    assert screen.wait_for(screen.clipboard) == ["from my clipboard"]
    assert (True, 0x76) not in screen.keys()[:2], "the V reached the remote before the text did"


def test_a_clipboard_the_browser_will_not_read_is_explained(console, server, screen):
    working_task(server)
    server.store.pause("task-live")
    page = console.sign_in("task-live")
    console.tap(page.get_by_role("button", name="Paste"))
    expect(page.locator("#view-error")).to_contain_text("This browser did not let the console read the clipboard.")
    assert screen.clipboard() == []
