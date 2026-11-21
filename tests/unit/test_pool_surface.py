"""The product surface's screenshot maths: where the page's viewport is on the display and how
the grab is brought to CSS pixels. The numbers are what Stealthbox 1's safe_screenshot
computed for the same windows (its arithmetic, run line for line on these cases)."""

from __future__ import annotations

import pytest
from PIL import Image

from stealthbox.box.geometry import GeometryError
from stealthbox.pool.surface import crop, to_css_pixels


def metrics(device_width, device_height, css_width, css_height, zoom=1):
    return {"visualViewport": {"clientWidth": device_width, "clientHeight": device_height, "zoom": zoom},
            "cssVisualViewport": {"clientWidth": css_width, "clientHeight": css_height}}


@pytest.mark.parametrize("bounds, page, inner_width, region, size", [
    # Maximized on a 1920x1080 display, a classic scrollbar: flush with the window's bottom.
    ({"left": 0, "top": 0, "width": 1920, "height": 1080}, metrics(1905, 907, 1905, 907), 1920,
     {"left": 0, "top": 173, "width": 1905, "height": 907}, (1905, 907)),
    # A window with Chrome's 4 px frame.
    ({"left": 64, "top": 51, "width": 1400, "height": 900}, metrics(1377, 779, 1377, 779), 1392,
     {"left": 68, "top": 168, "width": 1377, "height": 779}, (1377, 779)),
    # A Mac persona at 2x: the grab is in device pixels, the size in CSS pixels.
    ({"left": 64, "top": 102, "width": 1224, "height": 684}, metrics(2432, 1118, 1216, 559), 1216,
     {"left": 136, "top": 446, "width": 2432, "height": 1118}, (1216, 559)),
    # A popup with the window manager's title bar and no side frame (Stripe's Link checkout).
    ({"left": 300, "top": 120, "width": 500, "height": 700}, metrics(500, 640, 500, 640), 500,
     {"left": 300, "top": 180, "width": 500, "height": 640}, (500, 640)),
    # A page zoomed to 125%.
    ({"left": 0, "top": 0, "width": 1920, "height": 1080}, metrics(1905, 907, 1524, 725.6, zoom=1.25), 1536,
     {"left": 0, "top": 173, "width": 1905, "height": 907}, (1524, 726)),
])
def test_the_crop_is_the_viewport_where_the_window_puts_it(bounds, page, inner_width, region, size):
    assert crop(bounds, page, inner_width) == (region, size)


def test_a_window_wider_than_its_page_and_a_frame_is_refused():
    # A docked DevTools pane beside the page: a crop would show the pane as the page.
    with pytest.raises(GeometryError):
        crop({"left": 0, "top": 0, "width": 1920, "height": 1080}, metrics(1200, 907, 1200, 907), 1200)


def test_a_pinch_zoomed_page_is_refused():
    pinched = metrics(1905, 907, 1905, 907)
    pinched["visualViewport"]["scale"] = 2
    with pytest.raises(GeometryError):
        crop({"left": 0, "top": 0, "width": 1920, "height": 1080}, pinched, 1920)


def test_a_whole_number_scale_averages_each_block_of_pixels():
    grab = Image.new("RGB", (4, 2))
    grab.putdata([(0, 0, 0), (200, 200, 200), (10, 10, 10), (10, 10, 10)] * 2)
    shot = to_css_pixels(grab, (2, 1))
    assert shot.size == (2, 1) and shot.getpixel((0, 0)) == (100, 100, 100) and shot.getpixel((1, 0)) == (10, 10, 10)


def test_any_other_scale_is_resampled_and_the_same_size_is_left_alone():
    grab = Image.new("RGB", (1905, 907), (30, 60, 90))
    assert to_css_pixels(grab, (1905, 907)) is grab
    assert to_css_pixels(grab, (1524, 726)).size == (1524, 726)
