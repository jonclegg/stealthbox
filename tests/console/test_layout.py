"""Layout: a hundred browsers and long addresses fit, nothing but the strip scrolls sideways,
every tap target is at least 44px on a phone, and dark mode has its own colours."""

from __future__ import annotations

import pytest
from patchright.sync_api import expect

from stealthbox.api.links import KEY, PASSWORD

pytestmark = pytest.mark.browser

LONG_ADDRESS = "https://example.com/" + "a" * 400
LONG_SITE = "a-very-long-site-name-for-testing-how-the-console-wraps-it.shop.example.com"
LONG_TITLE = "Find every 12-cup programmable coffee maker under $50 with at least four stars " * 3


def crowd(server) -> list[str]:
    """A hundred browsers, newest first: long addresses, long site names, long titles and no page."""
    made = []
    for number in range(100):
        url, title = [(LONG_ADDRESS, "Example"), (f"https://{LONG_SITE}/{'b' * 300}", "Shop"),
                      ("about:blank", LONG_TITLE), ("about:blank", "")][number % 4]
        made.append(server.open_browser(url, title, opened=1_700_000_000 + number))
    return made[::-1]


def test_a_hundred_browsers_and_long_addresses_fit(console, server):
    newest_first = crowd(server)
    server.create("task-help", "Get past the check", browser=newest_first[2])
    server.started("task-help")
    server.pool.take(newest_first[1])
    page = console.sign_in()
    previews = page.locator("#strip .preview")
    expect(previews).to_have_count(100)
    console.assert_fits()
    # The strip scrolls sideways, the page does not.
    strip = page.locator("#strip")
    assert strip.evaluate("strip => strip.scrollWidth > strip.clientWidth")
    assert page.evaluate("document.scrollingElement.scrollWidth <= innerWidth", isolated_context=False)
    assert page.evaluate("document.scrollingElement.scrollHeight <= innerHeight + 1", isolated_context=False)
    # Every preview is the same size, whatever its words.
    sizes = previews.evaluate_all("all => [...new Set(all.map((each) => { const box = each.getBoundingClientRect(); "
                                  "return `${box.width}x${box.height}`; }))]")
    assert len(sizes) == 1, sizes
    strip.evaluate("strip => { strip.scrollLeft = strip.scrollWidth; }")
    expect(previews.last).to_be_in_viewport()
    assert page.evaluate("document.scrollingElement.scrollLeft", isolated_context=False) == 0
    for browser in newest_first[:4]:
        console.pick(browser)
        console.assert_fits()
        # The view keeps room for the browser, whatever the heading says.
        assert page.locator("#view").bounding_box()["height"] >= 160


@pytest.mark.parametrize("size", ["phone"])
def test_every_tap_target_is_at_least_44px_on_a_phone(console, server):
    shop = server.open_browser("https://shop.example/", "Shop")
    server.open_browser("https://bank.example/", "Bank")
    server.pool.take(shop)
    page = console.sign_in(shop)
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    small = []

    def measure(where):
        small.extend(page.evaluate("""(where) => [...document.querySelectorAll(
            'button, a.button, a.preview, a.back, a.brand, .topbar nav a, input')]
            .filter((node) => node.getClientRects().length && getComputedStyle(node).visibility !== 'hidden'
                    && !node.classList.contains('view-keys') && node.type !== 'hidden')
            .map((node) => [where, node.id || node.textContent.trim().slice(0, 30), node.getBoundingClientRect().height,
                            node.getBoundingClientRect().width])
            .filter(([, , height, width]) => height < 44 || width < 44)""", where, isolated_context=False))

    measure("taken over")
    console.tap(page.get_by_role("button", name="Hand back"))
    expect(page.get_by_role("button", name="Take over")).to_be_visible()
    measure("watching")
    server.close_browser(shop)
    server.pool.close_browser(server.pool.views()[0]["id"])
    expect(page.get_by_role("heading", name="This browser has closed")).to_be_visible()
    measure("closed")
    page.goto("/console")
    expect(page.get_by_role("heading", name="No browsers open")).to_be_visible()
    measure("empty")
    console.tap(page.get_by_role("button", name="Settings"))
    expect(page.locator("#devices .item")).to_have_count(1)
    measure("settings")
    console.tap(page.get_by_role("button", name="Change…"))
    measure("settings, changing the password")
    assert small == [], small


def test_dark_mode_has_its_own_colours(devices, server):
    browser = server.open_browser("https://shop.example/", "Shop")
    colours = {}
    for scheme in ("light", "dark"):
        console = devices(scheme)
        page = console.sign_in(browser)
        colours[scheme] = page.evaluate("""() => ['body', '.topbar', '#browser-title', '#browser-address', '#take-over',
                                                  '#strip', '#strip .preview .site']
            .map((selector) => {
              const style = getComputedStyle(document.querySelector(selector));
              return [selector, style.backgroundColor, style.color];
            })""", isolated_context=False)
    for (selector, light_background, light_text), (_, dark_background, dark_text) in zip(colours["light"],
                                                                                          colours["dark"]):
        assert light_background != dark_background or light_text != dark_text, selector
    assert colours["light"][0] != colours["dark"][0]


@pytest.mark.parametrize("size", ["desktop"])
def test_the_live_screen_gets_most_of_the_window(console, server):
    """One bar for the tabs and the controls, and the screen under it with only a thin margin
    round it: before, the bar, a heading row, the frame's margins and a strip of large previews
    took about a third."""
    server.open_browser("https://shop.example/", "Shop")
    page = console.sign_in(server.open_browser("https://bank.example/", "Bank"))
    view = page.locator("#view").bounding_box()
    size = page.viewport_size
    assert view["x"] <= 6 and view["width"] >= size["width"] - 12, view
    assert view["y"] + view["height"] >= size["height"] - 6, view
    assert view["y"] <= 70, view


@pytest.mark.parametrize("size", ["desktop"])
def test_many_tabs_keep_the_bar_to_one_row(console, server):
    """On a wide window the bar is one row however many browsers are open: the tabs scroll."""
    newest_first = crowd(server)[:12]
    page = console.sign_in(newest_first[0])
    bar = page.locator(".topbar").bounding_box()
    assert bar["height"] <= 70, bar
    strip = page.locator("#strip").bounding_box()
    head = page.locator("#browser-head").bounding_box()
    assert abs(strip["y"] - head["y"]) < 20 and head["x"] > strip["x"], (strip, head)


@pytest.mark.parametrize("size", ["phone"])
def test_a_phone_on_its_side_keeps_the_bar_to_one_short_row(console, server, screen):
    """Height is what a phone on its side lacks: one row of tabs and controls, the screen the rest."""
    server.open_browser("https://bank.example/", "Bank")
    shop = server.open_browser("https://shop.example/", "Shop")
    console.page.set_viewport_size({"width": 812, "height": 375})
    page = console.sign_in(shop)
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    bar = page.locator(".topbar").bounding_box()
    assert bar["height"] <= 56, bar
    strip = page.locator("#strip").bounding_box()
    head = page.locator("#browser-head").bounding_box()
    assert abs(strip["y"] - head["y"]) < 12, (strip, head)
    take_over = page.get_by_role("button", name="Take over").bounding_box()
    assert take_over["height"] >= 44 and take_over["x"] + take_over["width"] <= 812, take_over
    view = page.locator("#view").bounding_box()
    assert view["y"] + view["height"] >= 375 - 1, view
    console.assert_fits()


def test_sign_in_and_one_time_pages_fit(console, server):
    page = console.page
    page.goto("/console")
    console.assert_fits()
    for kind in (KEY, PASSWORD):
        link = server.context.links.issue(kind)
        page.goto(f"/link/{link.code}")
        expect(page.locator("h1")).to_be_visible()
        console.assert_fits()
    console.allow(410)
    page.goto("/link/not-a-code-at-all")
    expect(page.get_by_role("heading", name="This link has expired")).to_be_visible()
    console.assert_fits()
