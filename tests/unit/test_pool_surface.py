"""The product surface's screenshot maths: where the page's viewport is on the display and how
the grab is brought to CSS pixels. The numbers are what Stealthbox 1's safe_screenshot
computed for the same windows (its arithmetic, run line for line on these cases)."""

from __future__ import annotations

import base64
import io
from types import SimpleNamespace

import pytest
from PIL import Image

from stealthbox.agent.types import SurfaceError
from stealthbox.box.geometry import GeometryError
from stealthbox.config import Config
from stealthbox.pool import surface
from stealthbox.pool.surface import ScreenSurface, crop, flat, to_css_pixels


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


class ShrunkWindow:
    """A tab whose window a CDP client shrank to Chrome's smallest, 500 px wide, on a
    1920x1080 display: maximizing it gives the page 1920 px again."""

    def __init__(self):
        self.maximized = False
        self.context = SimpleNamespace(new_cdp_session=lambda page: SimpleNamespace(send=self.send))

    def inner(self) -> tuple[int, int]:
        return (1920, 1055) if self.maximized else (500, 300)

    def evaluate(self, expression):
        return {"document.visibilityState": "visible", "innerWidth": self.inner()[0],
                "[innerWidth, innerHeight]": list(self.inner())}[expression]

    def send(self, method, params=None):
        if method == "Browser.setWindowBounds":
            self.maximized = params["bounds"]["windowState"] == "maximized"
            return {}
        if method == "Browser.getWindowForTarget":
            bounds = {"left": 0, "top": 25, "width": 1920, "height": 1055} if self.maximized else \
                {"left": 0, "top": 25, "width": 500, "height": 400}
            return {"windowId": 1, "bounds": {**bounds, "windowState": "maximized" if self.maximized else "normal"}}
        assert method == "Page.getLayoutMetrics"
        width, height = self.inner()
        return metrics(width, height - 87, width, height - 87)

    def wait_for_timeout(self, milliseconds):
        pass


@pytest.fixture
def display() -> dict:
    """What the fake display shows: a page's varied pixels, or one flat colour."""
    return {"flat": None}


@pytest.fixture
def grabbed(monkeypatch, display) -> list:
    """The regions grabbed from the display, in order, among whatever else the test records."""
    grabbed = []

    class Screen:
        def __init__(self, display):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exception):
            return False

        def grab(self, region):
            grabbed.append(region)
            pixels = region["width"] * region["height"]
            bgra = bytes(display["flat"]) * pixels if display["flat"] else bytes(range(256)) * (4 * pixels // 256 + 1)
            return SimpleNamespace(size=(region["width"], region["height"]), bgra=bgra[:4 * pixels])

    monkeypatch.setattr(surface.mss, "MSS", Screen)
    return grabbed


def test_a_window_maximized_again_is_measured_after_it_is(grabbed):
    page = ShrunkWindow()
    shot = ScreenSurface(None, "s_one", ":100", page, Config(data_dir="/data")).screenshot()
    assert page.maximized
    assert grabbed == [{"left": 0, "top": 25 + 1055 - 968, "width": 1920, "height": 968}]
    assert (shot.width, shot.height) == (1920, 968)


class MinimizedWindow(ShrunkWindow):
    """A tab in a minimized window: bringing it to the front restores the window at once,
    and the display shows the page only some time later."""

    def __init__(self, done: list):
        super().__init__()
        self.maximized, self.hidden, self.done = True, True, done

    def evaluate(self, expression):
        if expression == "document.visibilityState":
            return "hidden" if self.hidden else "visible"
        return super().evaluate(expression)

    def bring_to_front(self):
        self.hidden = False
        self.done.append("bring to front")

    def wait_for_timeout(self, milliseconds):
        self.done.append(milliseconds)


def test_a_hidden_tab_brought_to_the_front_is_painted_before_it_is_grabbed(grabbed):
    page = MinimizedWindow(grabbed)
    ScreenSurface(None, "s_one", ":100", page, Config(data_dir="/data")).screenshot()
    bring, wait, region = grabbed
    assert bring == "bring to front" and 400 <= wait <= 800 and region["width"] == 1920


def test_the_wait_for_a_restored_window_is_the_configs(grabbed):
    page = MinimizedWindow(grabbed)
    ScreenSurface(None, "s_one", ":100", page, Config(data_dir="/data", window_restore_seconds=(1.0, 1.0))).screenshot()
    assert grabbed[1] == 1000


def test_only_an_image_of_essentially_one_colour_is_flat():
    assert flat(Image.new("RGB", (1440, 688), (245, 244, 242)), 1.0)
    page = Image.new("RGB", (1440, 688), (245, 244, 242))
    page.paste((0, 0, 0), (600, 300, 840, 330))      # one line of text
    assert not flat(page, 1.0)


class RenderedPage(ShrunkWindow):
    """A maximized tab that Chrome renders (Page.captureScreenshot) with content, or as one
    colour."""

    def __init__(self, has_content: bool):
        super().__init__()
        self.maximized, self.has_content, self.rendered = True, has_content, []

    def send(self, method, params=None):
        if method != "Page.captureScreenshot":
            return super().send(method, params)
        self.rendered.append(params)
        width, height = round(params["clip"]["width"] * params["clip"]["scale"]), \
            round(params["clip"]["height"] * params["clip"]["scale"])
        image = Image.new("RGB", (width, height), (255, 255, 255))
        if self.has_content:
            image.paste((0, 0, 0), (width // 3, height // 3, width // 2, height // 2))
        out = io.BytesIO()
        image.save(out, "PNG")
        return {"data": base64.b64encode(out.getvalue()).decode()}


def test_a_flat_grab_of_a_page_with_content_is_refused(grabbed, display):
    # The window stayed a light grey on a Mac host while the page had content: six such
    # screenshots went to the model as the page (22.11.2026). A new tab not drawn yet
    # looked the same.
    display["flat"] = (242, 244, 245, 255)
    page = RenderedPage(has_content=True)
    with pytest.raises(SurfaceError, match="flat colour"):
        ScreenSurface(None, "s_one", ":100", page, Config(data_dir="/data")).screenshot()
    assert page.rendered[0]["clip"] == {"x": 0, "y": 0, "width": 1920, "height": 968, "scale": surface.RENDER_SCALE}


def test_a_flat_grab_of_a_page_of_one_colour_is_the_page(grabbed, display):
    # An empty page, or a white page of invisible controls: refusing every page that laid
    # out elements failed the in-image screen tests, whose pages are just that (22.11.2026).
    display["flat"] = (255, 255, 255, 255)
    shot = ScreenSurface(None, "s_one", ":100", RenderedPage(has_content=False), Config(data_dir="/data")).screenshot()
    assert (shot.width, shot.height) == (1920, 968)


def test_a_grab_with_content_is_not_rendered_again(grabbed, display):
    page = RenderedPage(has_content=True)
    ScreenSurface(None, "s_one", ":100", page, Config(data_dir="/data")).screenshot()
    assert page.rendered == []
