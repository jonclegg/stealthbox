"""The product's Surface in the image: the screenshot is the session browser's own display cropped
to the page and scaled to CSS pixels, input lands where it is aimed, and a window that was
minimized or shrunk is brought back before either."""

from __future__ import annotations

import io
import time
from collections.abc import Iterator

import pytest
from box_support import BOX, TOKEN_FILE, in_page
from PIL import Image, ImageChops, ImageStat

from stealthbox.agent.page import cdp
from stealthbox.agent.types import Screenshot, SurfaceError
from stealthbox.config import Config
from stealthbox.pool.box import Box
from stealthbox.pool.surface import ScreenSurface

pytestmark = pytest.mark.box

KEY = "s_surface-test"
TARGET_COLOUR = (0x88, 0xAA, 0xBB)     # the events page's #target
# JPEG at quality 85 on both sides, and the display's own colour handling.
MOST_DIFFERENCE = 12


@pytest.fixture
def surface(playwright, site, tmp_path) -> Iterator[ScreenSurface]:
    config = Config(data_dir=tmp_path)
    box = Box(BOX, TOKEN_FILE, config)     # opening a browser is the API's: the box's token
    opened = box.open(KEY, None)
    browser = playwright.chromium.connect_over_cdp(box.cdp_url(KEY))
    page = browser.contexts[0].pages[0]
    page.goto(site)
    page.bring_to_front()
    surface = ScreenSurface(box, KEY, opened.display, page, config)
    # A loaded page reaches the display a moment later (Chrome paints, then X shows it): the
    # first run in the image grabbed the screen before it, 2 times in 16.
    # Until then the display is one flat colour where the page has content, which the surface
    # refuses (SurfaceError) as the agent's loop then waits and asks again.
    deadline = time.monotonic() + 5
    while not shows_the_page(surface):
        assert time.monotonic() < deadline, "the page never showed on the display"
        time.sleep(0.1)
    yield surface
    browser.close()
    box.close(KEY)


def image(jpeg: bytes) -> Image.Image:
    return Image.open(io.BytesIO(jpeg)).convert("RGB")


def shows_the_page(surface: ScreenSurface) -> bool:
    try:
        return shows_the_target(surface.screenshot())
    except SurfaceError:
        return False


def shows_the_target(shot: Screenshot) -> bool:
    return all(abs(a - b) <= MOST_DIFFERENCE for a, b in zip(image(shot.jpeg).getpixel((280, 180)), TARGET_COLOUR))


def test_the_screenshot_is_the_page_at_css_pixels(surface):
    shot = surface.screenshot()
    width, height, inner_width = in_page(surface.page,
                                         "[document.documentElement.clientWidth, innerHeight, innerWidth]")
    assert (shot.width, shot.height) == (width, height)
    assert shows_the_target(shot)
    taken = image(shot.jpeg)
    # CDP's screenshot has the page's scrollbar at its right, innerWidth wide (1920 px, first
    # run in the image); the surface stops at the client area (1905 px), as clientWidth does.
    reference = image(surface.page.screenshot(type="jpeg", quality=85, scale="css"))
    assert reference.size == (inner_width, height)
    reference = reference.crop((0, 0, width, height))
    assert max(ImageStat.Stat(ImageChops.difference(reference, taken)).mean) <= MOST_DIFFERENCE


def test_input_lands_where_it_is_aimed_and_the_cursor_is_the_real_one(surface):
    cursor = surface.send([{"type": "click", "x": 280, "y": 180}])
    assert abs(cursor.x - 280) <= 1 and abs(cursor.y - 180) <= 1
    surface.page.wait_for_function("recorded.some((event) => event.type === 'click' && event.target === 'target')")
    assert surface.cursor() == cursor


def test_a_minimized_window_is_brought_back_first(surface):
    window = cdp(surface.page, "Browser.getWindowForTarget")
    cdp(surface.page, "Browser.setWindowBounds", {"windowId": window["windowId"], "bounds": {"windowState": "minimized"}})
    shot = surface.screenshot()
    assert cdp(surface.page, "Browser.getWindowForTarget")["bounds"]["windowState"] != "minimized"
    assert shows_the_target(shot)


def test_a_window_shrunk_below_the_minimum_is_maximized_again(surface):
    window = cdp(surface.page, "Browser.getWindowForTarget")
    cdp(surface.page, "Browser.setWindowBounds", {"windowId": window["windowId"], "bounds": {"windowState": "normal"}})
    cdp(surface.page, "Browser.setWindowBounds",
        {"windowId": window["windowId"], "bounds": {"width": 400, "height": 300}})
    # Shrunk before the run looks, as another client's shrink is: Chrome resizes after
    # answering, and a screenshot racing the resize measured a 508 px window around a 937 px
    # page (first run in the image).
    surface.page.wait_for_function(f"innerWidth < {surface.config.window_min_width}")
    shot = surface.screenshot()
    assert shot.width >= surface.config.window_min_width and shot.height >= surface.config.window_min_height
