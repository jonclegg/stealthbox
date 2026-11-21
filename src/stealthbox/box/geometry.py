"""Where a page's viewport is on the X display, from Chrome's real window bounds. The
input route aims with it, and a screenshot of the display crops with it, so both see the
page where it is.

The page's own screenX and screenY are the persona's, so they cannot be used.
"""

from __future__ import annotations

from dataclasses import dataclass

# Widest side frame a window can have, in device-independent pixels: Chrome's own is 4,
# a popup with the window manager's title bar has none.
WINDOW_FRAME_MAX = 8


class GeometryError(ValueError):
    """The page cannot be placed on the display: input or a crop would miss it."""


@dataclass(frozen=True)
class Viewport:
    origin: tuple[int, int]      # the viewport's top-left corner, in X11 pixels
    zoom: float                  # CSS pixels to X11 pixels: page zoom times device scale factor


def viewport_origin(bounds: dict, viewport_width: float, viewport_height: float,
                    device_scale_factor: float = 1.0) -> tuple[int, int]:
    """Real screen position, in X11 pixels, of a page's viewport top-left corner.

    bounds are CDP window bounds (device-independent pixels); viewport_width (the page's
    innerWidth, scrollbar included) and viewport_height are in device pixels. The
    viewport sits inside the frame border, flush with the bottom of the window, below
    Chrome's toolbars. The border is measured from the widths: a normal window has a
    4 px frame, a popup with the window manager's title bar has none at the sides.
    Assumes no horizontal scrollbar on the top-level page.
    """
    border = (bounds["width"] * device_scale_factor - viewport_width) / 2
    if not -device_scale_factor <= border <= WINDOW_FRAME_MAX * device_scale_factor:
        # Something besides the frame sits beside the page (a docked DevTools pane).
        raise GeometryError(f"the window is {border:.0f} px per side wider than the page; "
                            f"no frame is that wide (window {bounds}, page {viewport_width:.0f} px)")
    left = bounds["left"] * device_scale_factor + border
    top = (bounds["top"] + bounds["height"]) * device_scale_factor - border - viewport_height
    return round(left), round(top)


def viewport(bounds: dict, metrics: dict, inner_width: float) -> Viewport:
    """The viewport from Browser.getWindowForTarget's bounds, Page.getLayoutMetrics and
    the page's innerWidth (read in an isolated world)."""
    visual = metrics["visualViewport"]
    if visual.get("scale", 1) != 1:
        raise GeometryError("native input needs a page without pinch zoom")
    # CSS to device pixels covers page zoom and the device scale factor together.
    zoom = visual["clientWidth"] / metrics["cssVisualViewport"]["clientWidth"]
    device_scale_factor = zoom / visual.get("zoom", 1)
    return Viewport(viewport_origin(bounds, inner_width * zoom, visual["clientHeight"], device_scale_factor), zoom)
