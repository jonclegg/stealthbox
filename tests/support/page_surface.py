"""A Surface for tests: the Patchright page's own screenshot, mouse and keyboard.

The product's Surface grabs the X display and sends real X11 input through the box; this
one lets the whole loop run on a laptop with stock Chromium. It plays the box's /input
actions as they are, with their timing scaled by `time_scale` so tests run fast (a hold
of 8000 ms is held 800 ms at 0.1). `jump` plays only each path's last point, for tests
that time what the agent waits for rather than how the hand moves.
"""

from __future__ import annotations

import io

from PIL import Image
from patchright.sync_api import Error as PlaywrightError
from patchright.sync_api import Page

from stealthbox.agent.input import notch_pixels
from stealthbox.agent.types import Cursor, Screenshot, SurfaceError

# The box's X11 keysyms back to Playwright's key names.
KEYS = {"Return": "Enter", "BackSpace": "Backspace", "Down": "ArrowDown", "Up": "ArrowUp", "Left": "ArrowLeft",
        "Right": "ArrowRight", "Next": "PageDown", "Prior": "PageUp", "space": "Space", "ctrl": "Control",
        "shift": "Shift", "alt": "Alt", "super": "Meta"}


class PageSurface:
    def __init__(self, page: Page, time_scale: float = 0.1, jump: bool = False):
        self.page = page
        self.time_scale = time_scale
        self.jump = jump
        self.position = Cursor(0.0, 0.0)
        self.sent: list[list[dict]] = []

    def use(self, page: Page) -> None:
        self.page = page

    def screenshot(self) -> Screenshot:
        try:
            jpeg = self.page.screenshot(type="jpeg", quality=85, scale="css", timeout=10000)
        except PlaywrightError as error:
            raise SurfaceError(f"no screenshot: {error}") from error
        with Image.open(io.BytesIO(jpeg)) as image:
            return Screenshot(jpeg=jpeg, width=image.width, height=image.height)

    def cursor(self) -> Cursor:
        return self.position

    def send(self, actions: list[dict]) -> Cursor:
        self.sent.append(actions)
        try:
            for action in actions:
                self._play(action)
        except PlaywrightError as error:
            raise SurfaceError(f"input not delivered: {error}") from error
        return self.position

    def _wait(self, ms: float) -> None:
        if ms * self.time_scale >= 1:
            self.page.wait_for_timeout(ms * self.time_scale)

    def _play(self, action: dict) -> None:
        kind, mouse = action["type"], self.page.mouse
        if kind == "path":
            for x, y, ms in action["points"][-1:] if self.jump else action["points"]:
                self._wait(ms)
                mouse.move(x, y)
                self.position = Cursor(x, y)
        elif kind == "move":
            mouse.move(action["x"], action["y"])
            self.position = Cursor(action["x"], action["y"])
        elif kind == "sleep":
            self._wait(action["ms"])
        elif kind == "click":
            try:
                mouse.click(self.position.x, self.position.y)
            except PlaywrightError:
                # A click whose press closed its window (a "Close" button in a popup) was
                # delivered: CDP's click then fails sending the release to a gone page, which the
                # box's X input never does (a slow CI runner, 22.11.2026).
                if not self.page.is_closed():
                    raise
        elif kind == "down":
            mouse.down()
        elif kind == "up":
            mouse.up()
        elif kind == "wheel":
            pixels = action["clicks"] * notch_pixels(self.page.evaluate("navigator.platform"))
            mouse.wheel(0, pixels if action["direction"] == "down" else -pixels)
        elif kind == "type":
            self.page.keyboard.type(action["text"], delay=action["delay_ms"] * self.time_scale)
        elif kind == "key":
            self.page.keyboard.press("+".join(KEYS.get(part, part) for part in action["keys"].split("+")))
        else:
            raise ValueError(f"not an input action: {kind}")
