"""Layout: a hundred tabs and long text fit, nothing scrolls sideways at 375px, every tap
target is at least 44px on a phone, and dark mode has its own colours."""

from __future__ import annotations

import pytest
from patchright.sync_api import expect

from tests.support.console_server import FRONT_TAB, tab

pytestmark = pytest.mark.browser

LONG_WORD = "https://example.com/" + "a" * 400
LONG_TEXT = ("Find every 12-cup programmable coffee maker under $50 with at least four stars, compare their "
             "carafes, warming plates and brew-strength settings, ") * 8


def crowd(server):
    tabs = [tab(f"{number:08x}", LONG_WORD if number % 3 else f"https://shop-{number}.example.com/path?q=1",
                LONG_TEXT if number % 2 else "") for number in range(100)]
    server.tabs(*tabs)
    for number in range(5):
        task_id = f"task-{number:03d}"
        server.create(task_id, LONG_TEXT)
        server.started(task_id, site=f"a-very-long-site-name-for-testing-{number}.example.com")
    server.browsers(*(f"task-{number:03d}" for number in range(5)))


def test_a_hundred_tabs_and_long_text_fit(console, server):
    crowd(server)
    page = console.sign_in()
    expect(page.locator(".row")).to_have_count(105)
    console.assert_fits()
    heights = page.locator(".row").evaluate_all("rows => rows.map((row) => row.getBoundingClientRect().height)")
    assert max(heights) < 150, max(heights)
    # The list scrolls, not the page.
    assert page.evaluate("document.scrollingElement.scrollHeight <= innerHeight + 1", isolated_context=False)
    for key in ("tab/00000001", "tab/00000063", "task-000"):
        console.open_browser(key)
        expect(page.locator("#browser-title")).not_to_have_text("")
        console.assert_fits()


@pytest.mark.parametrize("size", ["phone"])
def test_every_tap_target_is_at_least_44px_on_a_phone(console, server):
    server.create("task-taps", "Find a coffee maker")
    server.started("task-taps", site="shop.example")
    server.browsers("task-taps")
    page = console.sign_in()
    small = []

    def measure(where):
        small.extend(page.evaluate("""(where) => [...document.querySelectorAll(
            'button, a.button, a.row, a.back, a.brand, .topbar nav a, summary, input, textarea')]
            .filter((node) => node.getClientRects().length && getComputedStyle(node).visibility !== 'hidden'
                    && !node.classList.contains('view-keys') && node.type !== 'hidden')
            .map((node) => [where, node.id || node.textContent.trim().slice(0, 30), node.getBoundingClientRect().height])
            .filter(([, , height]) => height < 44)""", where, isolated_context=False))

    measure("list")
    console.open_browser(f"tab/{FRONT_TAB}")
    measure("browser")
    console.open_browser("task-taps")
    measure("task browser")
    page.goto("/console#/settings")
    expect(page.locator("#devices .item")).to_have_count(1)
    measure("settings")
    console.allow(404)
    page.goto("/console#task-nowhere")
    expect(page.locator("#missing-screen")).to_be_visible()
    measure("not open")
    assert small == [], small


def test_dark_mode_has_its_own_colours(devices, server):
    colours = {}
    for scheme in ("light", "dark"):
        console = devices(scheme)
        page = console.sign_in()
        console.open_browser()
        colours[scheme] = page.evaluate("""() => ['body', '.browser-bar', '#browser-title', '.rail', '#full-screen']
            .map((selector) => {
              const style = getComputedStyle(document.querySelector(selector));
              return [style.backgroundColor, style.color];
            })""", isolated_context=False)
    for (light_background, light_text), (dark_background, dark_text) in zip(colours["light"], colours["dark"]):
        assert light_background != dark_background or light_text != dark_text
    assert colours["light"][0] != colours["dark"][0]


def test_sign_in_and_one_time_pages_fit(console, server):
    from stealthbox.api.links import KEY, LOGIN, PASSWORD
    page = console.page
    page.goto("/console")
    console.assert_fits()
    for kind, site in ((KEY, None), (PASSWORD, None), (LOGIN, "a-very-long-site-name-for-testing-it.example.com")):
        link = server.context.links.issue(kind, site)
        page.goto(f"/link/{link.code}")
        expect(page.locator("h1")).to_be_visible()
        console.assert_fits()
    console.allow(410)
    page.goto("/link/not-a-code-at-all")
    expect(page.get_by_role("heading", name="This link has expired")).to_be_visible()
    console.assert_fits()
