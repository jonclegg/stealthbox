"""The product's Surface: what the agent sees is the browser's X display, and what it
touches is real X11 input through the box. And the console's preview of a browser, grabbed
from its display too.

The screenshot is taken from the display, not with CDP: input is real X11 events, so the
model has to see what they land on. A CDP screenshot leaves out browser UI drawn over the
page (a permission prompt, the crash-restore bubble, an open dropdown or autofill list),
and each of those took clicks the model could not explain. The display is cropped to the
page's viewport, placed from the window's real bounds as the box places input
(stealthbox.box.geometry), and scaled to CSS pixels, so a screenshot pixel is a CSS pixel.
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.util
import functools
import io
import random
from typing import Protocol

import mss
import mss.exception
from patchright.sync_api import Error as PlaywrightError
from patchright.sync_api import Page
from PIL import Image, ImageStat

from stealthbox.agent.page import cdp, target_id
from stealthbox.agent.types import Cursor, Screenshot, Surface, SurfaceError
from stealthbox.box.geometry import GeometryError, viewport
from stealthbox.config import Config
from stealthbox.pool.box import Box, BoxError

JPEG_QUALITY = 85
# How small Chrome's own render of the page is taken when the display is one flat colour:
# enough to see whether the page has anything on it.
RENDER_SCALE = 0.25


class TabSurface(Surface, Protocol):
    """A Surface that says which tab it is on: the run's last tab, once the run is over."""

    page: Page


def crop(bounds: dict, metrics: dict, inner_width: float) -> tuple[dict, tuple[int, int]]:
    """Where the page's viewport is on the display, as an mss region in X11 pixels, and its
    size in CSS pixels. `bounds` are Browser.getWindowForTarget's, `metrics` are
    Page.getLayoutMetrics', `inner_width` the page's innerWidth. Raises GeometryError for a
    window wider than its page plus a frame (a docked DevTools pane) or a pinch-zoomed page.

    The frame's width is measured, not assumed: a normal Chrome window has a 4 px frame,
    but a popup (Stripe's Link checkout) gets the window manager's title bar and none at
    the sides. Assuming 4 px there put the capture 8 device pixels past the screen's edge,
    and every screenshot of it failed (17.11.2026). innerWidth, unlike the visual viewport,
    counts a classic scrollbar, so the difference is the frame alone."""
    placed = viewport(bounds, metrics, inner_width)
    device, css = metrics["visualViewport"], metrics["cssVisualViewport"]
    region = {"left": placed.origin[0], "top": placed.origin[1],
              "width": round(device["clientWidth"]), "height": round(device["clientHeight"])}
    return region, (round(css["clientWidth"]), round(css["clientHeight"]))


def to_css_pixels(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    """The grab at CSS scale. A whole-number scale (the HiDPI personas' 2x) averages each
    block of pixels: 6 ms on a Linux laptop against 95 ms for LANCZOS (06.11.2026,
    2880x1376)."""
    if image.size == size:
        return image
    factor = image.width // size[0]
    whole = factor >= 1 and image.width == factor * size[0] and image.height == factor * size[1]
    return image.reduce(factor) if whole else image.resize(size, Image.LANCZOS)


def flat(image: Image.Image, most_stddev: float) -> bool:
    """Whether the image is essentially one colour: no channel varies more than most_stddev."""
    return max(ImageStat.Stat(image).stddev) <= most_stddev


@functools.cache
def _x11() -> ctypes.CDLL:
    name = ctypes.util.find_library("X11")
    if name is None:
        raise SurfaceError("libX11 is not installed")
    x11 = ctypes.CDLL(name)
    x11.XOpenDisplay.argtypes, x11.XOpenDisplay.restype = [ctypes.c_char_p], ctypes.c_void_p
    x11.XInternAtom.argtypes, x11.XInternAtom.restype = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int], ctypes.c_ulong
    x11.XSetSelectionOwner.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
    x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    return x11


def release_clipboard(display: str) -> None:
    """Leave the display's clipboard (CLIPBOARD and PRIMARY) with no owner. The console's next
    paste then makes the RFB server its owner afresh, and Chrome hears of the new owner and
    reads the new text. While x11vnc stayed the owner from one paste to the next, Chrome
    pasted the text it had kept from the first paste, every time."""
    x11 = _x11()
    connection = x11.XOpenDisplay(display.encode())
    if not connection:
        raise SurfaceError(f"the display {display} could not be opened")
    try:
        for name in (b"CLIPBOARD", b"PRIMARY"):
            x11.XSetSelectionOwner(connection, x11.XInternAtom(connection, name, 0), 0, 0)   # no owner, now
        x11.XSync(connection, 0)
    finally:
        x11.XCloseDisplay(connection)


def display_shot(display: str, most_width: int) -> bytes:
    """The whole X display now, as a JPEG at most `most_width` wide. Grabbed from the display,
    not with CDP, so a resting browser is not woken: it shows its last frame."""
    try:
        with mss.MSS(display=display) as screen:
            raw = screen.grab(screen.monitors[0])
    except mss.exception.ScreenShotError as error:
        raise SurfaceError(f"the display {display} could not be read: {error}") from error
    image = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    if image.width > most_width:
        image = image.resize((most_width, round(image.height * most_width / image.width)), Image.LANCZOS)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=JPEG_QUALITY)
    return out.getvalue()


class ScreenSurface:
    def __init__(self, box: Box, key: str, display: str, page: Page, config: Config):
        self.box = box
        self.key = key                        # the browser's, as the box names it
        self.display = display
        self.page = page
        self.config = config

    def use(self, page: Page) -> None:
        self.page = page

    def screenshot(self) -> Screenshot:
        try:
            if self.page.evaluate("document.visibilityState") != "visible":
                # A hidden tab brought to the front restores its minimized window too, and
                # the display shows the page only once Chrome paints it again: grabbed at
                # once, it was black (the first run in the image, 0.05-0.3 s).
                self.page.bring_to_front()
                self.page.wait_for_timeout(random.uniform(*self.config.window_restore_seconds) * 1000)
            bounds, inner_width = self._window_on_screen()
            metrics = cdp(self.page, "Page.getLayoutMetrics")
        except PlaywrightError as error:  # the page navigated or closed mid-call; the loop retries
            raise SurfaceError(f"the window could not be read: {str(error).splitlines()[0][:200]}") from error
        try:
            region, size = crop(bounds, metrics, inner_width)
        except GeometryError as error:
            raise SurfaceError(str(error)) from error
        try:
            with mss.MSS(display=self.display) as screen:
                raw = screen.grab(region)
        except mss.exception.ScreenShotError as error:  # the region is off the X screen; the loop retries
            raise SurfaceError(f"the display could not be read at {region}: {error}") from error
        image = to_css_pixels(Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX"), size)
        if flat(image, self.config.flat_screenshot_stddev):
            self._refuse_flat(image, region, size)
        out = io.BytesIO()
        image.save(out, "JPEG", quality=JPEG_QUALITY)
        return Screenshot(jpeg=out.getvalue(), width=image.width, height=image.height)

    def _refuse_flat(self, image: Image.Image, region: dict, size: tuple[int, int]) -> None:
        """A grab of one flat colour where Chrome's own render of the page is not flat is not
        the page: the window is not drawing on the display (SwiftShader's Vulkan swapchain
        left it a light grey, and the model was handed six of those as the page, 22.11.2026),
        or has not drawn yet (a new browser's first tab). A page that is one colour, such
        as a white page of invisible controls, renders flat too and is let through: asking
        whether the page laid out elements refused those (22.11.2026). Chrome renders the
        page itself for this, not through the window, so it shows what the window should."""
        clip = {"x": 0, "y": 0, "width": size[0], "height": size[1], "scale": RENDER_SCALE}
        try:
            render = cdp(self.page, "Page.captureScreenshot", {"format": "png", "clip": clip})
        except PlaywrightError as error:
            raise SurfaceError(f"the page could not be rendered: {str(error).splitlines()[0][:200]}") from error
        rendered = Image.open(io.BytesIO(base64.b64decode(render["data"]))).convert("RGB")
        if not flat(rendered, self.config.flat_screenshot_stddev):
            raise SurfaceError(f"the display shows one flat colour {image.getpixel((0, 0))} at {region} "
                               "where the page has content: the window is not drawing")

    def send(self, actions: list[dict]) -> Cursor:
        try:
            self._window_on_screen()
            target = target_id(self.page)
        except PlaywrightError as error:
            raise SurfaceError(f"the tab could not be reached: {str(error).splitlines()[0][:200]}") from error
        try:
            x, y = self.box.input(self.key, target, actions)
        except BoxError as error:
            raise SurfaceError(f"input was not delivered: {error}") from error
        return Cursor(x, y)

    def cursor(self) -> Cursor:
        """The real pointer: every move starts from it, or the page sees one pointermove
        hundreds of pixels long."""
        return self.send([])

    def _window_on_screen(self) -> tuple[dict, float]:
        """The window's bounds and the page's innerWidth, once it is on screen at a usable size.

        Real X11 input needs the window on screen. Chrome restores a window's saved state
        after a crash, and a minimized one stays unmapped: every click and key then lands
        nowhere while CDP screenshots still render the page (a whole site-test shard typed
        into an empty Bing box). A CDP client sharing the browser shrank a run's viewport to
        300x250 for seven minutes; a window under the minimum size is maximized again."""
        window = cdp(self.page, "Browser.getWindowForTarget")
        if window["bounds"]["windowState"] == "minimized":
            self._set_window(window["windowId"], "normal")
        width, height = self.page.evaluate("[innerWidth, innerHeight]")
        if width < self.config.window_min_width or height < self.config.window_min_height:
            self._set_window(window["windowId"], "normal")
            self._set_window(window["windowId"], "maximized")
            # Measured again: the width from before measured a maximized window as a 500 px
            # page in a 710 px frame, and the screenshot was refused (first run in the image).
            width = self.page.evaluate("innerWidth")
        return cdp(self.page, "Browser.getWindowForTarget")["bounds"], width

    def _set_window(self, window: int, state: str) -> None:
        cdp(self.page, "Browser.setWindowBounds", {"windowId": window, "bounds": {"windowState": state}})
        self.page.wait_for_timeout(random.uniform(*self.config.window_restore_seconds) * 1000)


def screen_surfaces(box: Box, config: Config):
    """The product's surface factory: a ScreenSurface on the browser's display."""
    def make(key: str, display: str, page: Page) -> ScreenSurface:
        return ScreenSurface(box, key, display, page, config)
    return make
