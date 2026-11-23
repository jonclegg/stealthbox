"""What is open: the main browser's tabs and the tasks with a browser of their own, one of
them live and used directly, on a phone and on a desktop."""

from __future__ import annotations

import re

import pytest
from patchright.sync_api import expect

from tests.support.console_server import FRONT_TAB, SECOND_TAB, tab

pytestmark = pytest.mark.browser

THIRD_TAB = "c9d8e7f6"
ESCAPE = 0xff1b


def keys_of_rows(page) -> list[str]:
    return page.locator(".row").evaluate_all("rows => rows.map((row) => row.dataset.key)")


def test_clicking_a_tab_brings_it_to_the_front_and_shows_it(console, server):
    page = console.sign_in()
    expect(page.locator(".row")).to_have_count(2)
    expect(console.row(f"tab/{FRONT_TAB}")).to_contain_text("example.com")
    expect(console.row(f"tab/{FRONT_TAB}")).to_contain_text("Example shop")
    console.tap(console.row(f"tab/{SECOND_TAB}"))
    expect(page).to_have_url(re.compile(f"#tab/{SECOND_TAB}$"))
    expect(console.row(f"tab/{SECOND_TAB}")).to_have_attribute("aria-current", "page")
    assert ("show_tab", SECOND_TAB) in server.pool.calls
    expect(console.row(f"tab/{FRONT_TAB}")).not_to_have_attribute("aria-current", "page")
    expect(page.locator("#browser-title")).to_have_text("https://news.example.org/today")
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    assert console.sockets[-1] == "/viewer/main"
    expect(page).to_have_title("news.example.org · Stealthbox console")
    console.assert_fits()


def test_the_tab_in_front_changing_by_itself_moves_the_highlight_not_the_rows(console, server):
    server.tabs(tab(FRONT_TAB, "https://www.example.com/shop", "Example shop"),
                tab(SECOND_TAB, "https://news.example.org/today", "Today's news"),
                tab(THIRD_TAB, "https://third.example.net/", "Third"))
    page = console.sign_in()
    console.open_browser()
    fronted = [call for call in server.pool.calls if call[0] == "show_tab"]
    expect(console.row(f"tab/{FRONT_TAB}")).to_have_attribute("aria-current", "page")
    order = keys_of_rows(page)
    assert order == [f"tab/{FRONT_TAB}", f"tab/{SECOND_TAB}", f"tab/{THIRD_TAB}"]
    # Someone (an agent, a person at the browser) brings the last tab forward: Chrome lists it first.
    server.pool.listed_tabs.sort(key=lambda listed: listed["id"] != THIRD_TAB)
    expect(console.row(f"tab/{THIRD_TAB}")).to_have_attribute("aria-current", "page", timeout=8000)
    expect(console.row(f"tab/{FRONT_TAB}")).not_to_have_attribute("aria-current", "page")
    expect(page.locator("#browser-title")).to_have_text("https://third.example.net/")
    assert keys_of_rows(page) == order
    assert [call for call in server.pool.calls if call[0] == "show_tab"] == fronted, "nobody clicked"


def test_a_tab_opening_and_closing_appears_and_disappears(console, server):
    page = console.sign_in()
    console.open_browser()
    server.pool.listed_tabs.append(tab(THIRD_TAB, "https://third.example.net/", "Third"))
    expect(console.row(f"tab/{THIRD_TAB}")).to_have_count(1, timeout=8000)
    expect(console.row(f"tab/{THIRD_TAB}")).to_contain_text("third.example.net")
    # The tab in front closes: the next one is in front now.
    server.pool.listed_tabs.pop(0)
    expect(console.row(f"tab/{FRONT_TAB}")).to_have_count(0, timeout=8000)
    expect(console.row(f"tab/{SECOND_TAB}")).to_have_attribute("aria-current", "page")
    expect(page.locator("#browser-title")).to_have_text("https://news.example.org/today")
    server.pool.listed_tabs.pop()
    expect(console.row(f"tab/{THIRD_TAB}")).to_have_count(0, timeout=8000)


def test_nothing_open_says_so_and_the_first_tab_brings_the_browser_back(console, server):
    server.tabs()
    page = console.sign_in()
    if console.phone:
        expect(page.locator("#list-empty")).to_contain_text("Nothing open.")
    else:
        expect(page.get_by_role("heading", name="Nothing open")).to_be_visible()
        expect(page.locator("#browser-screen")).to_be_hidden()
        console.assert_fits()
    server.pool.listed_tabs.append(tab(FRONT_TAB, "https://www.example.com/shop", "Example shop"))
    expect(console.row(f"tab/{FRONT_TAB}")).to_have_count(1, timeout=8000)
    if not console.phone:
        expect(page.get_by_role("heading", name="Nothing open")).to_be_hidden()
        expect(page.locator("#browser-title")).to_have_text("https://www.example.com/shop")
        expect(page.locator("#view")).to_have_attribute("data-mode", "live")


def test_typing_and_clicking_in_the_view_reach_the_screen_with_no_take_over(console, server, screen):
    page = console.sign_in()
    console.open_browser()
    expect(page.get_by_role("button", name="Take over")).to_have_count(0)
    expect(page.locator("#view-tag")).to_have_text("")
    canvas = page.locator("#view canvas")
    console.tap(canvas)
    x, y = screen.wait_for(screen.clicks)[-1]
    assert abs(x - 640) <= 8 and abs(y - 400) <= 8, (x, y)
    if console.phone:
        page.get_by_role("button", name="Keyboard").tap()
        expect(page.locator("#view-keys")).to_be_focused()
    page.keyboard.type("Hi there")
    screen.wait_for(lambda: "Hi there" in screen.typed())
    assert not [call for call in server.pool.calls if call[0] in ("pause", "resume")]


def test_a_task_with_a_browser_of_its_own_is_listed_and_opens_its_own_view(console, server):
    server.create("task-own", "Find a coffee maker under $50")
    server.started("task-own", site="shop.example")
    server.browsers("task-own")
    page = console.sign_in()
    tasks = page.get_by_role("list", name="Stealthbox tasks")
    expect(tasks.locator(".row")).to_have_count(1)
    expect(tasks.locator(".row")).to_contain_text("shop.example")
    expect(tasks.locator(".row")).to_contain_text("Find a coffee maker under $50")
    expect(page.get_by_role("heading", name="Stealthbox tasks")).to_be_visible()
    console.tap(console.row("task-own"))
    expect(page).to_have_url(re.compile("#task-own$"))
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    expect(page.locator("#browser-title")).to_have_text("shop.example · Find a coffee maker under $50")
    expect(console.row("task-own")).to_have_attribute("aria-current", "page")
    assert console.sockets[-1] == "/viewer/task-own"
    assert ("viewer", "task-own") in server.pool.calls
    assert not [call for call in server.pool.calls if call[0] == "show_tab"]
    console.assert_fits()
    # Back to the main browser: its own view, and its tab in front is highlighted.
    with page.expect_websocket() as opened:
        console.go(f"tab/{SECOND_TAB}")
    assert opened.value.url.endswith("/viewer/main")
    expect(console.row(f"tab/{SECOND_TAB}")).to_have_attribute("aria-current", "page")
    expect(console.row("task-own")).not_to_have_attribute("aria-current", "page")


def test_a_task_in_a_callers_tab_opens_the_main_browser_with_that_tab_in_front(console, server):
    server.create("task-tabbed", "Compare two kettles", tab=SECOND_TAB)
    server.started("task-tabbed", site="news.example.org")
    page = console.sign_in("task-tabbed")
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    assert ("show_tab", SECOND_TAB) in server.pool.calls
    assert console.sockets == ["/viewer/main"]
    expect(page.locator("#browser-title")).to_have_text("https://news.example.org/today")
    expect(console.row(f"tab/{SECOND_TAB}")).to_have_attribute("aria-current", "page")
    # The task's own address stays the address, so the link keeps working.
    expect(page).to_have_url(re.compile("#task-tabbed$"))


def test_full_screen_fills_the_window_and_escape_or_the_button_leaves_it(console, server, screen):
    page = console.sign_in()
    console.open_browser()
    size = page.viewport_size
    view = page.locator("#view")
    before = view.bounding_box()
    assert before["width"] < size["width"] or before["height"] < size["height"]
    expect(page.locator("#exit-full")).to_be_hidden()
    console.tap(page.get_by_role("button", name="Full screen"))
    expect(page.locator("#app")).to_have_attribute("data-full", "")
    expect(page.locator("#exit-full")).to_be_visible()
    box = view.bounding_box()
    assert (box["x"], box["y"], box["width"], box["height"]) == (0, 0, size["width"], size["height"]), box
    console.assert_fits()
    # Esc leaves, and is the console's: it does not reach the remote page.
    page.keyboard.press("Escape")
    expect(page.locator("#app")).not_to_have_attribute("data-full", "")
    assert view.bounding_box() == before
    page.wait_for_timeout(300)
    assert all(keysym != ESCAPE for _, keysym in screen.keys()), screen.keys()
    console.tap(page.get_by_role("button", name="Full screen"))
    expect(page.locator("#app")).to_have_attribute("data-full", "")
    console.tap(page.locator("#exit-full"))
    expect(page.locator("#app")).not_to_have_attribute("data-full", "")
    expect(page.get_by_role("button", name="Full screen")).to_be_focused()
