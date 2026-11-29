"""The live browser: what it says when there is no picture, a dropped view coming back,
pointer positions under scaling and pinch zoom, the phone's keyboard, and paste. The screen
is the fake RFB server, not a real browser."""

from __future__ import annotations

import re
import socket
import sys

import pytest
from patchright.sync_api import expect

from tests.support.console_server import jpeg
from tests.support.fake_rfb import socket_folder

pytestmark = pytest.mark.browser


def a_browser(server, held: bool = False) -> str:
    browser = server.open_browser("https://shop.example/coffee", "Coffee makers")
    server.shot(browser, jpeg((200, 60, 60), (640, 400)))
    if held:
        server.pool.take(browser)
    return browser


def a_closed_socket() -> str:
    """A unix socket nothing listens on any more."""
    folder = socket_folder()
    with socket.socket(socket.AF_UNIX) as probe:
        probe.bind(str(folder / "screen"))
    return str(folder / "screen")


def test_no_screen_says_so_and_shows_the_last_screenshot(console, server, screen):
    console.allow(502)
    browser = a_browser(server)
    server.pool.screen_socket = a_closed_socket()
    page = console.sign_in(browser)
    message = page.locator("#view-message")
    expect(message).to_contain_text("The browser's screen did not answer. Showing the last screenshot.")
    expect(page.locator("#view")).to_have_attribute("data-mode", "failed")
    expect(page.locator("#view-tag")).to_have_text("Not live")
    poster = page.locator("#view-poster")
    expect(poster).to_be_visible()
    expect(poster).to_have_attribute("src", re.compile(rf"^/v1/browsers/{browser}/shot\?at=\d+$"))
    page.wait_for_function("document.getElementById('view-poster').naturalWidth === 640")
    console.assert_fits()

    server.pool.screen_socket = screen.path
    console.tap(message.get_by_role("button", name="Try again"))
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    expect(page.locator("#view-tag")).to_have_text("Live")
    expect(poster).to_be_hidden()
    expect(message).to_be_hidden()


def test_a_dropped_view_comes_back_by_itself(console, server, screen):
    browser = a_browser(server)
    page = console.sign_in(browser)
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    before = screen.connections
    # Stealthbox restarts under the view: the bridge closes, and the console connects again
    # to the same browser (the box kept it).
    console.lose_network()
    server.restart()
    server.pool.add_browser("https://shop.example/coffee", "Coffee makers", key=browser)
    expect(page.locator("#view")).to_have_attribute("data-mode", "live", timeout=15000)
    assert screen.connections > before
    expect(page.locator("#browser-title")).to_have_text("shop.example")


def test_pinch_zoom_and_scaling_keep_pointer_positions(console, server, screen):
    browser = a_browser(server, held=True)
    page = console.sign_in(browser)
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
    server.open_browser("https://bank.example/", "Bank")
    browser = a_browser(server, held=True)
    page = console.sign_in(browser)
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    page.get_by_role("button", name="Keyboard").tap()
    expect(page.locator("#view-keys")).to_be_focused()
    expect(page.get_by_role("button", name="Keyboard")).to_have_attribute("aria-pressed", "true")
    # The on-screen keyboard takes the lower part of the screen.
    page.set_viewport_size({"width": 375, "height": 420})
    page.wait_for_function("document.getElementById('view').getBoundingClientRect().bottom <= 420")
    view = page.locator("#view").bounding_box()
    assert view["y"] >= 0 and view["y"] + view["height"] <= 420 and view["height"] >= 200, view
    # The screen gets the room: the heading and the strip step aside while typing.
    expect(page.locator("#browser-title")).to_be_hidden()
    expect(page.locator("#strip")).to_be_hidden()
    expect(page.get_by_role("button", name="Paste")).to_be_in_viewport()
    page.keyboard.type("ok")
    page.keyboard.press("Enter")
    screen.wait_for(lambda: "ok" in screen.typed() and (True, 0xff0d) in screen.keys())
    console.assert_fits()
    page.get_by_role("button", name="Keyboard").tap()
    expect(page.locator("#view-keys")).not_to_be_focused()
    expect(page.locator("#browser-title")).to_be_visible()
    expect(page.locator("#strip")).to_be_visible()


@pytest.mark.parametrize("size", ["phone"])
def test_a_wide_font_keeps_keyboard_and_paste_on_one_row(console, server, screen):
    """With the keyboard up every pixel counts: a font wider than the Mac's (Linux's) must not push Paste onto a row
    of its own, which takes 52 px from the view."""
    browser = a_browser(server, held=True)
    page = console.sign_in(browser)
    expect(page.locator("#view-tag")).to_have_text("You have control")
    page.add_style_tag(content=".keys-bar .button { letter-spacing: 6px; font-size: 18px; }")
    keyboard = page.locator("#keyboard-button").bounding_box()
    paste = page.locator("#paste-button").bounding_box()
    assert keyboard["y"] == paste["y"], (keyboard, paste)
    assert keyboard["x"] >= 0 and paste["x"] + paste["width"] <= 375, (keyboard, paste)
    console.assert_fits()


@pytest.mark.parametrize("size", ["desktop"])
def test_ctrl_v_on_the_view_pastes_what_this_computer_copied(console, server, screen):
    browser = a_browser(server, held=True)
    page = console.sign_in(browser)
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
    browser = a_browser(server, held=True)
    page = console.sign_in(browser)
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    console.tap(page.get_by_role("button", name="Paste"))
    error = page.locator("#view-error")
    expect(error).to_contain_text("This browser did not let the console read the clipboard.")
    expect(error).to_contain_text("Tap Keyboard, then paste there." if console.phone
                                  else "Click the browser, then press Ctrl+V (⌘V on a Mac).")
    assert screen.clipboard() == []


def header_under_screen(page) -> bool:
    head = page.locator(".browser-head").bounding_box()
    frame = page.locator("#frame").bounding_box()
    return head["y"] >= frame["y"] + frame["height"] - 1


@pytest.mark.parametrize("size", ["desktop"])
def test_full_screen_fills_the_screen_with_the_header_under_it(console, server, screen):
    """As Stealthbox 1 had it: the browser's own full screen, Take over still to hand, and
    the header under the screen, where the Mac's menu bar cannot take its clicks."""
    browser = a_browser(server)
    page = console.sign_in(browser)
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    button = page.locator("#full-screen")
    expect(button).to_have_accessible_name("Full screen")
    console.tap(button)
    page.wait_for_function("document.fullscreenElement && document.fullscreenElement.id === 'app'")
    expect(button).to_have_accessible_name("Exit full screen")
    assert header_under_screen(page)
    # The bar keeps only the picked browser's controls: the tabs and Settings step aside.
    expect(page.locator("#strip")).to_be_hidden()
    expect(page.get_by_role("button", name="Settings")).to_be_hidden()
    # Taking over works from full screen.
    console.tap(page.get_by_role("button", name="Take over"))
    expect(page.locator("#view-tag")).to_have_text("You have control")
    console.tap(page.get_by_role("button", name="Hand back"))
    expect(page.locator("#view-tag")).to_have_text("Live")
    console.tap(button)
    page.wait_for_function("document.fullscreenElement === null")
    expect(button).to_have_accessible_name("Full screen")
    assert not header_under_screen(page)
    expect(page.locator("#strip")).to_be_visible()


def test_without_element_full_screen_the_view_covers_the_window(console, server, screen):
    """iPhone Safari cannot make an element full screen: the tabs and Settings step aside, the
    bar goes under the screen, and Escape or the button brings them back."""
    console.context.add_init_script("delete Element.prototype.requestFullscreen; "
                                    "delete Element.prototype.webkitRequestFullscreen;")
    browser = a_browser(server)
    page = console.sign_in(browser)
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    button = page.locator("#full-screen")
    console.tap(button)
    expect(page.locator("body")).to_have_class(re.compile(r"\bexpanded\b"))
    expect(button).to_have_accessible_name("Exit full screen")
    # The screen starts at the window's top left and runs its full width; the bar is under it.
    view = page.locator("#browser-screen").bounding_box()
    size = page.viewport_size
    assert view["x"] <= 0.5 and view["y"] <= 0.5
    assert view["width"] >= size["width"] - 1
    assert header_under_screen(page)
    expect(page.locator("#strip")).to_be_hidden()
    expect(page.get_by_role("button", name="Settings")).to_be_hidden()
    console.tap(button)
    expect(page.locator("body")).not_to_have_class(re.compile(r"\bexpanded\b"))
    console.tap(button)
    expect(page.locator("body")).to_have_class(re.compile(r"\bexpanded\b"))
    page.keyboard.press("Escape")
    expect(page.locator("body")).not_to_have_class(re.compile(r"\bexpanded\b"))
    expect(button).to_have_accessible_name("Full screen")
    expect(page.locator("#strip")).to_be_visible()


def test_full_screen_survives_a_hidden_page_and_ends_when_another_browser_takes_the_screen(console, server, screen):
    console.context.add_init_script("delete Element.prototype.requestFullscreen; "
                                    "delete Element.prototype.webkitRequestFullscreen;")
    a_browser(server)
    page = console.sign_in()
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    console.tap(page.locator("#full-screen"))
    expanded = re.compile(r"\bexpanded\b")
    expect(page.locator("body")).to_have_class(expanded)
    for state in ("hidden", "visible"):
        page.evaluate("""(state) => {
            Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => state});
            document.dispatchEvent(new Event('visibilitychange'));
        }""", state, isolated_context=False)
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    expect(page.locator("body")).to_have_class(expanded)
    # An Escape the typing field sent to the remote page is not the console's.
    page.evaluate("""() => {
        const event = new KeyboardEvent('keydown', {key: 'Escape', bubbles: true, cancelable: true});
        document.getElementById('view-keys').dispatchEvent(event);
    }""", isolated_context=False)
    expect(page.locator("body")).to_have_class(expanded)
    # A newer browser takes the screen at /console: not unseen, behind full screen.
    server.open_browser("https://bank.example/", "Bank")
    expect(page.locator("#browser-title")).to_have_text("bank.example")
    expect(page.locator("body")).not_to_have_class(expanded)


def test_leaving_the_browser_ends_full_screen(console, server, screen):
    console.context.add_init_script("delete Element.prototype.requestFullscreen; "
                                    "delete Element.prototype.webkitRequestFullscreen;")
    browser = a_browser(server)
    page = console.sign_in(browser)
    console.tap(page.locator("#full-screen"))
    expect(page.locator("body")).to_have_class(re.compile(r"\bexpanded\b"))
    server.close_browser(browser)
    expect(page.get_by_role("heading", name="This browser has closed")).to_be_visible()
    expect(page.locator("body")).not_to_have_class(re.compile(r"\bexpanded\b"))


def test_a_browser_that_closes_out_of_sight_ends_full_screen_on_return(console, server, screen):
    """Full screen hides the tabs and Settings, and its button goes with the browser: a browser
    that closed while the phone was locked must not leave a bar with nothing in it."""
    console.context.add_init_script("delete Element.prototype.requestFullscreen; "
                                    "delete Element.prototype.webkitRequestFullscreen;")
    browser = a_browser(server)
    page = console.sign_in(browser)
    console.tap(page.locator("#full-screen"))
    expanded = re.compile(r"\bexpanded\b")
    expect(page.locator("body")).to_have_class(expanded)
    page.evaluate("""() => {
        Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'hidden'});
        document.dispatchEvent(new Event('visibilitychange'));
    }""", isolated_context=False)
    server.close_browser(browser)
    page.wait_for_timeout(500)
    page.evaluate("""() => {
        Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'visible'});
        document.dispatchEvent(new Event('visibilitychange'));
    }""", isolated_context=False)
    expect(page.get_by_role("heading", name="This browser has closed")).to_be_visible()
    expect(page.locator("body")).not_to_have_class(expanded)
    expect(page.get_by_role("button", name="Settings")).to_be_visible()
