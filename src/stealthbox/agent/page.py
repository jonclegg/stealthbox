"""The page: what the agent reads from the tab, and keeping the tab usable.

Every script that runs in the page is a file in page_scripts/, loaded once. A scan is one
script per frame, not one CDP call per element: asking Patchright element by element costs
hundreds of round trips a step, and its locator API sends some 25 CDP calls a lookup,
which a bot-check vendor saw (a search box found that way was challenged at once, found by
one evaluate it passed 3 of 3).
"""

from __future__ import annotations

import contextlib
import functools
import io
import ipaddress
import logging
import os
import re
import socket
import threading
import time
import weakref
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from urllib.parse import urlparse

import stealthbox_botcheck as botcheck
from PIL import Image, ImageDraw, ImageFont
from patchright.sync_api import Browser, BrowserContext, Dialog, Download, ElementHandle, Frame, Page
from patchright.sync_api import Error as PlaywrightError

from stealthbox.agent.types import Controls
from stealthbox.config import Config

# Interactive elements the model is shown, plus challenge wrappers by id.
HINT_SELECTOR = ("button, a[href], input:not([type=hidden]), select, textarea, "
                 "[role=button], [role=link], [role=combobox], " + botcheck.HINT_SELECTOR)
URL_SHOWN = 80
DIALOG_SHOWN = 200
# Names that only ever mean this computer or its network: mDNS, Docker's and OrbStack's
# names for the host and its containers, home routers.
LOCAL_NAME_ENDINGS = (".localhost", ".local", ".internal", ".home.arpa", ".lan")
WEB_SCHEMES = ("http", "https")
URL_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*):")
# http or https, a host of ASCII letters, digits, dots and hyphens, maybe a port, then the end
# or the path, query or fragment. ASCII only: under IGNORECASE alone [a-z] matches the Kelvin
# sign, which Chrome reads as k.
PLAIN_WEB_ADDRESS = re.compile(r"(https?)://(([a-z0-9.-]+)(?::[0-9]+)?)(?=[/?#]|\Z)", re.ASCII | re.IGNORECASE)

logger = logging.getLogger("stealthbox.agent")

_sessions: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_targets: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def site_of(url: str) -> str:
    """The site a URL is on, for the notebook and for goto: its host without www. Only a web
    page is on a site: a run that started on chrome://newtab/ was logged as a site "newtab",
    whose recent runs (every task's) were then shown on the first step of the next task."""
    parsed = urlparse(url or "")
    if parsed.scheme not in ("http", "https"):
        return ""
    return (parsed.hostname or "").lower().removeprefix("www.")


class AddressRefused(ValueError):
    """Why the browser must not load an address for the model."""


@dataclass(frozen=True)
class WebAddress:
    """An address the browser may load for the model, read exactly as Chrome reads it."""

    scheme: str         # http or https, lower case
    authority: str      # the host and port as written
    host: str           # lower case, without a trailing dot
    rest: str           # the path, query and fragment as written

    @property
    def site(self) -> str:
        return self.host.removeprefix("www.")

    @property
    def front_page(self) -> str:
        return f"{self.scheme}://{self.authority}/"


def web_address(url: str, allow_local_sites: bool) -> WebAddress:
    """`url` as an address the browser may load for the model, or AddressRefused. Only the
    web: http and https to a public host. Never another scheme (file:, chrome:, javascript:),
    and never this computer or its network: the box's control server, the API, the owner's
    router and the cloud's metadata address are all a URL away, and a page can talk the model
    into asking for one.

    Between the scheme and the path only a plain host and port are taken. Python and Chrome
    read anything else differently: Chrome takes `\\` for `/`, decodes `%31`, maps fullwidth
    digits to ASCII and drops userinfo, so `http://127.0.0.1:9222\\@example.com/` is
    example.com to urlparse and 127.0.0.1 to Chrome. A plain host is judged as Chrome reads it
    (0x7f.1 is 127.0.0.1), never looked up: a lookup from here would show a site's name
    server a second address."""
    scheme = URL_SCHEME.match(url)
    if scheme and scheme.group(1).lower() not in WEB_SCHEMES:
        raise AddressRefused(f"only http and https addresses are opened, not {scheme.group(1)!r}")
    plain = PLAIN_WEB_ADDRESS.match(url)
    if plain is None:
        raise AddressRefused(f"{url[:URL_SHOWN]!r} is not written plainly (http:// or https://, then a host of "
                             f"letters, digits, dots and hyphens, maybe :port, then the path): write the plain "
                             f"address, or use search")
    address = WebAddress(scheme=plain.group(1).lower(), authority=plain.group(2),
                         host=plain.group(3).lower().rstrip("."), rest=url[plain.end():])
    if not address.host:
        raise AddressRefused("the address names no host")
    if not allow_local_sites:
        refusal = _local_refusal(address.host)
        if refusal:
            raise AddressRefused(refusal)
    return address


def _local_refusal(host: str) -> str | None:
    """Why a plain host is this computer or its network, or None."""
    number = _ip_address(host)
    if number is not None:
        return None if number.is_global else f"{host} is an address on this computer or its network"
    if "." not in host or host.endswith(LOCAL_NAME_ENDINGS) or host == "localhost" \
            or host == socket.gethostname().lower().rstrip("."):
        return f"{host} is a name on this computer or its network"
    return None


def _ip_address(host: str) -> ipaddress.IPv4Address | None:
    """The IPv4 address a plain host is, read as a browser reads it, or None for a name.
    The WHATWG URL rules: a host whose last label is a number is an IPv4 address of one to
    four numbers, each decimal, 0x hex or 0 octal, the last filling the bytes left."""
    labels = host.split(".")
    numbers = [_url_number(label) for label in labels]
    if numbers[-1] is None or None in numbers or len(numbers) > 4:
        return None
    if any(number > 255 for number in numbers[:-1]) or numbers[-1] >= 256 ** (5 - len(numbers)):
        return None
    value = numbers[-1] + sum(number * 256 ** (3 - index) for index, number in enumerate(numbers[:-1]))
    return ipaddress.IPv4Address(value)


def _url_number(label: str) -> int | None:
    if re.fullmatch(r"0[xX][0-9a-fA-F]*", label):
        return int(label[2:] or "0", 16)
    if re.fullmatch(r"0[0-7]+", label):
        return int(label, 8)
    if re.fullmatch(r"0|[1-9][0-9]*", label):
        return int(label)
    return None


@functools.cache
def script(name: str) -> str:
    """A page script, by its file name in page_scripts/ without the .js."""
    return resources.files("stealthbox.agent").joinpath("page_scripts", f"{name}.js").read_text()


def cdp(page: Page, method: str, params: dict | None = None) -> dict:
    """One CDP command to the page's tab, on a session kept for the tab: a step sends a dozen
    of these, and opening and closing a session for each costs two more round trips. A
    session that failed is dropped, so the next command opens a new one."""
    session = _sessions.get(page)
    if session is None:
        session = _sessions[page] = page.context.new_cdp_session(page)
    try:
        return session.send(method, params)
    except PlaywrightError:
        _sessions.pop(page, None)
        raise


def target_id(page: Page) -> str:
    if page not in _targets:
        _targets[page] = cdp(page, "Target.getTargetInfo")["targetInfo"]["targetId"]
    return _targets[page]


def known_target_id(page: Page) -> str | None:
    """The page's target id if it was ever asked for, without asking the browser."""
    return _targets.get(page)


def page_url(page: Page) -> str:
    """The URL of the page's own tab, as the browser reports it. Patchright's page.url can be
    an iframe's: a listings site's tab reported an ad frame's URL, so the agent refused to go
    anywhere on the site."""
    return cdp(page, "Target.getTargetInfo")["targetInfo"]["url"]


def facts(page: Page) -> dict:
    """{width, height, ratio, platform, visibility, now, today}: the viewport, what input needs
    and the browser's local date as [year, month, day]. Read in Patchright's isolated world
    (its evaluate's default), so the page sees none of it."""
    return page.evaluate(script("page_facts"))


def zoom(page: Page) -> float:
    """The page's zoom: Chrome remembers zoom per site, so one stray Ctrl+wheel keeps a site
    zoomed for good, and CSS-scale screenshots of a zoomed page come out shrunken."""
    return cdp(page, "Page.getLayoutMetrics")["cssVisualViewport"].get("zoom", 1)


# ---------------------------------------------------------------- scanning

def _address(url: str) -> str:
    return url.split("#")[0]


def hidden_frames(frames: list, elements: list[dict]) -> set:
    """Of the page's own frames, those that only an <iframe> out of view can hold.

    Each <iframe> holds one frame, found by its name or its address. A frame's name is the
    one its window gives itself, which can differ from the tag's: weather.com's ad frames
    call themselves "gptm-..." in tags named "google_ads_iframe_...". So an <iframe> in view
    that no frame names keeps every frame at its address in play, and a frame matching no
    <iframe> at all (one in a closed shadow root) is kept.
    """
    names = {frame.name for frame in frames}
    shown = [element for element in elements if element["shown"]]
    shown_names = {element["name"] for element in shown if element["name"]}
    shown_addresses = {element["src"] for element in shown if not element["name"] or element["name"] not in names}
    hidden_names = {element["name"] for element in elements if element["name"] and not element["shown"]}
    hidden_addresses = {element["src"] for element in elements if not element["shown"]}
    return {frame for frame in frames
            if frame.name not in shown_names and _address(frame.url) not in shown_addresses
            and (frame.name in hidden_names or _address(frame.url) in hidden_addresses)}


def _unique_boxes(elements: list[dict]) -> tuple[dict[str, dict], dict[str, dict]]:
    """Shown iframe boxes keyed by name or normalized src when unique across ALL iframes on
    the page (including hidden ones), avoiding a synchronous CDP bounding_box() call per
    iframe without misclassifying hidden or closed-shadow-root frames."""
    by_name: dict[str, dict | None] = {}
    by_src: dict[str, dict | None] = {}
    for element in elements:
        name = element["name"]
        src = _address(element["src"]) if element["src"] else ""
        box = element.get("box") if element.get("shown") else None
        if name:
            by_name[name] = None if name in by_name else box
        if src and src not in ("about:blank", "about:srcdoc"):
            by_src[src] = None if src in by_src else box
    return ({key: value for key, value in by_name.items() if value is not None},
            {key: value for key, value in by_src.items() if value is not None})


def screen_frames(page: Page, deadline: float) -> list[tuple[Frame, tuple[float, float]]]:
    """The page's main frame and each frame in view at a real size, with where it sits in
    the page. Children of a frame out of view are skipped, and no frame is asked after
    `deadline` (time.monotonic()).

    A frame's box costs a call into its parent, which waits on that page's main thread: on
    weather.com 2 of 131 frames were in view and asking each for its box took 48 s. A
    challenge frame can be loaded hidden, tiny or off-screen while the real page shows:
    press-and-hold wording on one site and human-verification wording on another sat in
    such frames, and a run counted both homepages as blocked.
    """
    frames = [(page.main_frame, (0.0, 0.0))]
    try:
        width, height, elements = page.main_frame.evaluate(script("iframes"))
    except PlaywrightError:  # the page navigated mid-evaluate; the next step looks again
        return frames
    skipped = hidden_frames(page.main_frame.child_frames, elements)
    by_name, by_src = _unique_boxes(elements)

    def visit(parent: Frame) -> None:
        for frame in parent.child_frames:
            if time.monotonic() > deadline:
                return
            if botcheck.skip_frame(frame) or frame in skipped:
                continue
            box = None
            if parent is page.main_frame:
                box = by_name.get(frame.name) or by_src.get(_address(frame.url))
            if box is None:
                try:
                    box = frame.frame_element().bounding_box()
                except PlaywrightError:  # the frame detached mid-scan
                    continue
            if not (box and box["width"] >= 4 and box["height"] >= 4 and box["x"] < width and box["y"] < height
                    and box["x"] + box["width"] > 0 and box["y"] + box["height"] > 0):
                continue
            frames.append((frame, (box["x"], box["y"])))
            visit(frame)

    visit(page.main_frame)
    return frames


def _refine_challenge_button_hints(page: Page, hints: list[dict], active_blocks: list[str]) -> list[dict]:
    """On press-and-hold pages, replace a wide/tall challenge wrapper div (whose centre can
    miss an off-centre pill button) with its visible inner button-sized iframe(s). When the
    inner iframe is hidden while the challenge reloads, dropping the bare wrapper avoids
    holding empty space."""
    if "press_and_hold" not in active_blocks:
        return hints
    try:
        wrappers = page.main_frame.evaluate(script("challenge_button"))
    except PlaywrightError:
        return hints
    if not wrappers:
        return hints
    filtered = list(hints)
    for info in wrappers:
        wrapper = info["wrapper"]
        wide_wrapper = wrapper["width"] > 420 or wrapper["height"] > 90
        center_x = round(wrapper["x"] + wrapper["width"] / 2)
        center_y = round(wrapper["y"] + wrapper["height"] / 2)
        if wide_wrapper:
            filtered = [hint for hint in filtered if not (
                abs(hint["x"] - center_x) <= 4 and abs(hint["y"] - center_y) <= 4
                and ((hint["box"][2] - hint["box"][0]) > 420 or (hint["box"][3] - hint["box"][1]) > 90)
            )]
        for box in info["visible"]:
            left, top = box["x"], box["y"]
            right, bottom = left + box["width"], top + box["height"]
            if any(left <= hint["x"] <= right and top <= hint["y"] <= bottom
                   and (hint["box"][2] - hint["box"][0]) <= box["width"] + 4
                   and (hint["box"][3] - hint["box"][1]) <= box["height"] + 4 for hint in filtered):
                continue
            filtered.append({"tag": "button", "text": "Press & Hold", "label": "challenge button",
                             "x": round(left + box["width"] / 2), "y": round(top + box["height"] / 2),
                             "box": (left, top, right, bottom)})
    return filtered


def _annotate_closeup_rulers(
    crop: Image.Image,
    left: int,
    top: int,
    right: int,
    bottom: int,
) -> Image.Image:
    """Add top and left page-CSS coordinate rulers (every 50 CSS px) plus faint hairlines so
    the vision model can read exact page-CSS x, y coordinates directly from the zoomed crop."""
    margin_left, margin_top = 42, 24
    grid_step = 50
    crop_rgba = crop.convert("RGBA")
    overlay = Image.new("RGBA", crop_rgba.size, (0, 0, 0, 0))
    overlay_draw = ImageDraw.Draw(overlay)
    canvas = Image.new("RGB", (crop.width + margin_left, crop.height + margin_top), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()
    scale_x = crop.width / max(1, right - left)
    scale_y = crop.height / max(1, bottom - top)

    first_x = ((left + grid_step - 1) // grid_step) * grid_step
    for css_x in range(first_x, right + 1, grid_step):
        pixel_x = round((css_x - left) * scale_x)
        if 0 <= pixel_x < crop.width:
            overlay_draw.line([(pixel_x, 0), (pixel_x, crop.height)], fill=(0, 120, 255, 55), width=1)
            canvas_x = margin_left + pixel_x
            draw.line([(canvas_x, margin_top - 5), (canvas_x, margin_top)], fill=(20, 60, 140), width=1)
            label = str(css_x)
            text_left, _, text_right, _ = draw.textbbox((0, 0), label, font=font)
            text_width = text_right - text_left
            label_x = min(canvas.width - text_width - 2, max(margin_left, canvas_x - text_width // 2))
            draw.text((label_x, 5), label, fill=(20, 60, 140), font=font)

    first_y = ((top + grid_step - 1) // grid_step) * grid_step
    for css_y in range(first_y, bottom + 1, grid_step):
        pixel_y = round((css_y - top) * scale_y)
        if 0 <= pixel_y < crop.height:
            overlay_draw.line([(0, pixel_y), (crop.width, pixel_y)], fill=(0, 120, 255, 55), width=1)
            canvas_y = margin_top + pixel_y
            draw.line([(margin_left - 5, canvas_y), (margin_left, canvas_y)], fill=(20, 60, 140), width=1)
            label = str(css_y)
            _, text_top, _, text_bottom = draw.textbbox((0, 0), label, font=font)
            text_height = text_bottom - text_top
            label_y = min(canvas.height - text_height - 2, max(margin_top, canvas_y - text_height // 2))
            draw.text((4, label_y), label, fill=(20, 60, 140), font=font)

    composited = Image.alpha_composite(crop_rgba, overlay).convert("RGB")
    canvas.paste(composited, (margin_left, margin_top))
    draw.rectangle(
        [(margin_left, margin_top), (margin_left + crop.width - 1, margin_top + crop.height - 1)],
        outline=(20, 60, 140),
        width=1,
    )
    return canvas


def challenge_closeup(
    page: Page,
    screenshot_jpeg: bytes,
    viewport_width: int,
    viewport_height: int,
) -> tuple[bytes, tuple[int, int, int, int]] | None:
    """Return a zoomed JPEG close-up of a visible compact challenge widget (e.g., slider or
    click-in-order puzzle) with page-CSS coordinate rulers along its top and left borders, along
    with its page CSS bounds (left, top, right, bottom)."""
    if viewport_width <= 0 or viewport_height <= 0:
        return None
    try:
        box = page.main_frame.evaluate(script("challenge_box"))
    except PlaywrightError:
        return None
    if not box:
        return None
    padding = 16
    left = max(0, round(box["x"] - padding))
    top = max(0, round(box["y"] - padding))
    right = min(viewport_width, round(box["x"] + box["width"] + padding))
    bottom = min(viewport_height, round(box["y"] + box["height"] + padding))
    if right - left < 120 or bottom - top < 100:
        return None
    with Image.open(io.BytesIO(screenshot_jpeg)) as image:
        scale_x = image.width / viewport_width
        scale_y = image.height / viewport_height
        crop_left = round(left * scale_x)
        crop_top = round(top * scale_y)
        crop_right = round(right * scale_x)
        crop_bottom = round(bottom * scale_y)
        if crop_right <= crop_left or crop_bottom <= crop_top:
            return None
        crop = image.crop((crop_left, crop_top, crop_right, crop_bottom))
    zoom_factor = min(2.0, 1000.0 / max(crop.width, crop.height))
    if zoom_factor > 1.05:
        crop = crop.resize(
            (round(crop.width * zoom_factor), round(crop.height * zoom_factor)),
            Image.Resampling.LANCZOS,
        )
    annotated = _annotate_closeup_rulers(crop, left, top, right, bottom)
    buffer = io.BytesIO()
    annotated.save(buffer, format="JPEG", quality=92)
    return buffer.getvalue(), (left, top, right, bottom)


@dataclass(frozen=True)
class Scan:
    blocks: list[str]       # bot checks the page shows, by the bot-check module's names
    hints: list[dict]       # visible interactive elements: tag, text, label, x, y (page CSS pixels)
    has_password: bool = False


EXTRA_VERIFICATION_PATTERNS = [
    [
        "visual_verification",
        r"security verification[\s\S]{0,260}(?:drag|slide|puzzle|connect|rotate|select in (?:this )?order|"
        r"click in order|fit the piece|help the \w+)|"
        r"drag[\s\S]{0,80}(?:to complete the|into the|to connect|the slider|the puzzle)|"
        r"additional security check is required",
    ],
]


def scan(page: Page, config: Config) -> Scan:
    """The page's bot checks and its visible interactive elements, from the page and the
    frames in view, one script per frame.

    Blocks: challenge text and widgets usually live in a cross-origin iframe, and
    Cloudflare's "Just a moment..." is in the <title>, not the body. Only a visible widget
    in view counts: a listings site ships a hidden captcha frame on its normal homepage.
    """
    found = botcheck.url_blocks(page_url(page).lower())
    arguments = [botcheck.WIDGETS, [*botcheck.PAGE_PATTERNS, *EXTRA_VERIFICATION_PATTERNS], HINT_SELECTOR, config.hints_shown]
    hints = []
    has_password = False
    deadline = time.monotonic() + config.scan_seconds
    for frame, (left, top) in screen_frames(page, deadline):
        if frame is not page.main_frame and time.monotonic() > deadline:
            break
        try:
            result = frame.evaluate(script("scan"), arguments)
        except PlaywrightError:  # a frame detached or navigated mid-scan
            continue
        found.extend(result["found"])
        has_password = has_password or bool(result.get("has_password"))
        for hint in result["hints"]:
            hint["x"] = round(hint["x"] + left)
            hint["y"] = round(hint["y"] + top)
            box_left, box_top, box_right, box_bottom = hint["box"]
            hint["box"] = (box_left + left, box_top + top, box_right + left, box_bottom + top)
            hints.append(hint)
    hints = _refine_challenge_button_hints(page, hints, found)
    hints = botcheck.without_wrappers(hints)
    for hint in hints:
        del hint["box"]
    seen, unique = set(), []
    for hint in botcheck.challenge_hints(page, cdp) + hints:
        key = (hint["x"], hint["y"], hint["text"])
        if key not in seen:
            seen.add(key)
            unique.append(hint)
    return Scan(blocks=botcheck.blocks(found), hints=unique[:config.hints_shown], has_password=has_password)


def read_page(page: Page, config: Config) -> str:
    """The page's visible text and links, for the model to read on its next step."""
    content = page.evaluate(script("read"), [config.read_text_characters, config.read_links])
    return content["text"] + "\n\nLinks:\n" + "\n".join(content["links"])


# ---------------------------------------------------------------- fields

def describe_field(element: ElementHandle) -> dict:
    """{frame, typable, textField, password, labelledPassword, withheld, holds}: describe_field.js."""
    return element.evaluate(script("describe_field"))


def _into_frame(element: ElementHandle) -> tuple[Frame, float, float] | None:
    """The frame an <iframe> element holds and where its viewport starts, or None for one
    no script of ours may run in (Cloudflare's challenge notices code evaluated in it)."""
    frame = element.content_frame()
    if frame is None or botcheck.skip_frame(frame):
        return None
    left, top = element.evaluate(script("frame_offset"))
    return frame, left, top


def element_at(page: Page, x: float, y: float) -> ElementHandle | None:
    """The element at a point, through open shadow roots and into frames, cross-origin ones too."""
    frame = page.main_frame
    while True:
        element = frame.evaluate_handle(script("element_at"), [x, y]).as_element()
        if element is None or not describe_field(element)["frame"]:
            return element
        inside = _into_frame(element)
        if inside is None:
            return element
        frame, left, top = inside
        x, y = x - left, y - top


def focused_element(page: Page) -> ElementHandle | None:
    """The element with focus, through open shadow roots and into frames; None when nothing
    but the page itself has it."""
    frame = page.main_frame
    while True:
        element = frame.evaluate_handle(script("active_element")).as_element()
        if element is None or not describe_field(element)["frame"]:
            return element
        inside = _into_frame(element)
        if inside is None:
            return element
        frame = inside[0]


def focused_field(page: Page) -> tuple[ElementHandle, dict] | None:
    """The focused element and its description, or None."""
    element = focused_element(page)
    return None if element is None else (element, describe_field(element))


# ---------------------------------------------------------------- downloads and dialogs

def deliver_events(browser: Browser) -> None:
    """One round trip to the browser. Sync Patchright reads what its driver sends only during
    a call of its own, and the driver answers in order, so the round trip hands this thread
    every event sent before it: a dialog is then seen about when it opened, not at the
    agent's next call."""
    try:
        browser.new_browser_cdp_session().detach()
    except ValueError as error:
        # Patchright's detach races its own bookkeeping when the browser drops the session
        # first ("list.remove(x): x not in list", 2026-11-14). The round trip was made.
        logger.info("A round trip to the browser: %s", error)


class Watcher:
    """Collects what the pages of the contexts it watches start on their own: downloads, and
    JavaScript dialogs (alert, confirm, prompt, beforeunload).

    A dialog is the agent's to answer only while it acts: from `take_back` (a run starts or a
    takeover ends) to `let_go` (the run ends or the user takes over), and not while the user
    has taken over. Then it is answered at once, so a page never waits on one, and the model is
    told: the model clicked what asked. Any other dialog is left on screen for the person; with
    no listener at all the driver would dismiss it. One the person has not answered when the
    agent takes the browser back is dismissed, never accepted (a confirm left open may be
    "Pay $480?"), and the model is told so it can do the action again: an open dialog blocks
    every script in its page. One watcher serves a browser across its runs.

    A help run in the caller's own page (`callers_page`, its target id) watches that page and
    the windows it opens, and nothing else: the caller's other pages, their dialogs and their
    downloads are the caller's."""

    def __init__(self, callers_page: str | None) -> None:
        self.callers_page = callers_page
        self.controls: Controls | None = None    # the run's, while the agent has the browser
        self.downloads: list[Download] = []
        self.dialogs: list[str] = []
        self.held: list[Dialog] = []
        self.contexts: list[BrowserContext] = []

    def watch(self, context: BrowserContext) -> None:
        if context in self.contexts:
            return
        if self.callers_page is None:
            for page in context.pages:
                self._watch_page(page)
            context.on("page", self._watch_page)
        else:
            for page in context.pages:
                if not page.is_closed() and target_id(page) == self.callers_page:
                    self._watch_page(page)
        self.contexts.append(context)

    def _watch_page(self, page: Page) -> None:
        page.on("download", self._download)
        page.on("dialog", self._dialog)
        if self.callers_page is not None:
            page.on("popup", self._watch_page)

    def _download(self, download: Download) -> None:
        self.downloads.append(download)

    def acting(self) -> bool:
        return self.controls is not None and not self.controls.paused

    def _dialog(self, dialog: Dialog) -> None:
        if not self.acting():
            logger.info("A %s dialog opened; it is left for the person", dialog.type)
            self.held.append(dialog)
            return
        self._answer(dialog)

    def take_back(self, page: Page, controls: Controls) -> list[str]:
        """The agent takes the browser (a run starts, or a takeover ends): a line for the model
        on each dialog that opened while it did not have it and was dismissed now. The round
        trip first hands over the events of dialogs that opened while the person had it.

        In the caller's page none is dismissed: a dialog open there may be the very thing the
        caller is stuck on, so it stays held for the model to answer (`open_dialogs`)."""
        deliver_events(page.context.browser)
        self.controls = controls
        if self.callers_page is not None:
            return []
        held, self.held = self.held, []
        return [self._dismiss(dialog) for dialog in held]

    def open_dialogs(self) -> list[Dialog]:
        """The dialogs held open for the model to answer, handed over once."""
        held, self.held = self.held, []
        return held

    def let_go(self) -> None:
        """The run ends or the user takes over. What the run was told is its own: a line left
        untaken is not shown to the next run as news."""
        self.controls = None
        self.dialogs = []

    def _answer(self, dialog: Dialog) -> None:
        message = _dialog_message(dialog)
        if dialog.type == "alert":
            line = f"the page showed an alert: {message!r}; Stealthbox closed it"
        elif dialog.type == "confirm":
            line = f"the page asked {message!r} in a confirm dialog; Stealthbox answered OK"
        elif dialog.type == "prompt":
            line = (f"the page asked {message!r} in a prompt dialog; Stealthbox answered with its "
                    f"suggested text {dialog.default_value!r}")
        else:
            line = "the page asked whether to leave it (changes may not be saved); Stealthbox left it"
        try:
            dialog.accept(dialog.default_value if dialog.type == "prompt" else None)
        except PlaywrightError:  # the person answered it in the console, or the page closed
            line = f"the page's {dialog.type} dialog {message!r} was answered by the user or closed with its page"
        self.dialogs.append(line)

    def _dismiss(self, dialog: Dialog) -> str:
        message = _dialog_message(dialog)
        try:
            dialog.dismiss()
        except PlaywrightError:  # the person answered it while it was theirs, or the page closed
            return f"a {dialog.type} dialog the page opened while you were not acting, {message!r}, was answered " \
                   f"by the user or closed with its page"
        return (f"a {dialog.type} dialog the page opened while you were not acting, {message!r}, was dismissed "
                f"(cancelled), not answered OK: if the task still needs what it asked, do that again")

    def take_dialogs(self) -> list[str]:
        lines, self.dialogs = self.dialogs, []
        return lines


def _dialog_message(dialog: Dialog) -> str:
    if dialog.type == "beforeunload":
        return "leave the page? changes may not be saved"
    return " ".join(dialog.message.split())[:DIALOG_SHOWN]


def unique_file_name(folder: Path, name: str) -> str:
    """`name` made safe as a file name, numbered when `folder` already has one."""
    stem, extension = os.path.splitext(re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-") or "download")
    candidate, number = stem + extension, 1
    while (folder / candidate).exists():
        number += 1
        candidate = f"{stem}-{number}{extension}"
    return candidate


def save_downloads(watcher: Watcher, folder: Path) -> tuple[list[str], list[str]]:
    """Save what the browser downloaded into `folder`: (a line each for the step log, the
    file names saved). Connected over CDP, Patchright takes over Chrome's downloads: each
    lands under a random name in a temporary folder that goes when the connection closes.
    Ten TurboSquid models came down that way unseen, and the model clicked Download again
    on four; the step log line is how it learns it has the file."""
    lines, names = [], []
    while watcher.downloads:
        download = watcher.downloads.pop(0)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        name = unique_file_name(folder, download.suggested_filename)
        try:
            download.save_as(folder / name)
        except PlaywrightError as error:
            lines.append(f"download of {download.suggested_filename} failed: {str(error).splitlines()[0][:200]}")
            continue
        names.append(name)
        lines.append(f"downloaded {name} ({(folder / name).stat().st_size:,} bytes)")
    return lines, names


# ---------------------------------------------------------------- the tab

class Watchdog:
    """Closes the tab when a browser call has hung, so the run can carry on.

    A hung renderer blocks Patchright's calls with no timeout (one run lost three sites this
    way until a site test killed them after ten minutes). Armed while the run works the
    browser, paused during model calls. Closing the tab, from outside Patchright, makes the
    blocked call fail; the next step replaces the tab. Patchright can hear of the close
    only later, so the tabs it closed are kept in `closed`.

    `on_hang` frees the hung tab and says whether it closed it. The caller's own tab is never
    closed: its page's running script is stopped instead, which lets the blocked call
    return, and `hung` ends the run. Stopping the script does not free every hang (a
    synchronous request, another renderer, the compositor): a call still stuck `grace`
    seconds later, or one whose script could not be stopped, is cut off with `on_stuck`.
    """

    def __init__(self, on_hang: Callable[[str], bool], seconds: float, on_stuck: Callable[[], None] | None = None,
                 grace: float = 0.0):
        self.on_hang = on_hang
        self.on_stuck = on_stuck
        self.grace = grace
        self.hung = False
        self.seconds = seconds
        self.lock = threading.Lock()
        self.target: str | None = None
        self.since = 0.0
        # Moves whenever the run arms or disarms: unmoved since a tab was freed, its call is still stuck.
        self.generation = 0
        self.freed: tuple[float, int] | None = None     # when a tab was freed, and the generation then
        self.closed: set[str] = set()
        self.notes: list[str] = []
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._watch, name="watchdog", daemon=True)
        self.thread.start()

    def arm(self, target: str) -> None:
        with self.lock:
            self.target, self.since = target, time.monotonic()
            self.generation += 1

    def disarm(self) -> None:
        with self.lock:
            self.target = None
            self.generation += 1

    @contextlib.contextmanager
    def paused(self) -> Iterator[None]:
        with self.lock:
            saved, self.target = self.target, None
            self.generation += 1
        try:
            yield
        finally:
            with self.lock:
                self.target, self.since = saved, time.monotonic()
                self.generation += 1

    def stop(self) -> None:
        self.stopping.set()
        self.thread.join()

    def _watch(self) -> None:
        interval = min(5.0, self.seconds / 4, self.grace / 4 if self.on_stuck is not None else 5.0)
        while not self.stopping.wait(interval):
            with self.lock:
                stuck = (self.freed is not None and self.freed[1] == self.generation
                         and time.monotonic() - self.freed[0] > self.grace)
                if stuck:
                    self.freed = None
                target = self.target if self.target and time.monotonic() - self.since > self.seconds else None
                if target:
                    self.target = None
                generation = self.generation
            if stuck:
                self.notes.append(f"the tab was still not answering {self.grace:.0f} s later, so Stealthbox let go "
                                  f"of the browser")
                try:
                    self.on_stuck()
                except Exception as error:  # noqa: BLE001 - the watchdog thread must outlive one failure
                    self.notes.append(f"letting go of the browser failed: {error}")
                continue
            if target is None:
                continue
            try:
                closed = self.on_hang(target)
            except Exception as error:  # noqa: BLE001 - the watchdog thread must outlive one failure
                self.notes.append(f"the tab stopped answering for {self.seconds:.0f} s and could not be freed: {error}")
                if self.on_stuck is None:
                    continue
            else:
                if closed:
                    self.closed.add(target)
                    self.notes.append(f"the tab stopped answering for {self.seconds:.0f} s, so Stealthbox closed it")
                    continue
                self.notes.append(f"the tab stopped answering for {self.seconds:.0f} s, so Stealthbox stopped the "
                                  f"page's running script")
            # The caller's page: never closed; the run ends, and a call still stuck is cut off.
            self.hung = True
            with self.lock:
                self.freed = (time.monotonic(), generation)

    def take_notes(self) -> list[str]:
        notes, self.notes = self.notes, []
        return notes


class TabLost(Exception):
    """The caller's page a run works in has closed, or its browser has gone."""


class Tabs:
    """Which tab the run drives, repaired between steps.

    A closed tab is replaced: by the tab that opened it (a sign-in popup that closed), else
    the newest tab on the same site, else a new one. A window the page opened since the last
    step (a course player, a sign-in popup), maybe a moment after the click, is followed:
    bringing the opener back to the front instead hid a course player behind it.

    A run in the caller's own page (`callers`) never takes another of the caller's pages or
    opens one: a window closed takes it back to the caller's page, and once the caller's page
    itself is closed (`lost`) the run is over.
    """

    def __init__(self, page: Page, watchdog: Watchdog, callers: Page | None):
        self.watchdog = watchdog
        self.seen: set[Page] = set(page.context.pages)
        self.openers: dict[Page, Page] = {}
        self.callers = callers

    def closed(self, page: Page) -> bool:
        return page.is_closed() or known_target_id(page) in self.watchdog.closed

    def lost(self) -> bool:
        """Whether the caller's page the run works in has closed (or its browser gone)."""
        return self.callers is not None and self.closed(self.callers)

    def opened(self, page: Page, new: Page) -> None:
        """A tab the run's own action opened from `page`."""
        self.seen.add(new)
        self.openers[new] = page

    def usable(self, page: Page, last_url: str) -> tuple[Page, list[str]]:
        """The page to drive this step, and what was repaired."""
        repairs = []
        opener = self.openers.get(page)
        if self.closed(page) and opener is not None and not self.closed(opener):
            page = opener
            repairs.append(f"the window closed; back on {page_url(page)[:URL_SHOWN]}")
        if self.lost():
            raise TabLost("the caller's page was closed")
        if self.closed(page) and self.callers is not None:
            page = self.callers
            repairs.append(f"the window closed; back in the caller's page, on {page_url(page)[:URL_SHOWN]}")
        if self.closed(page):
            site = site_of(last_url)
            same_site = [item for item in page.context.pages
                         if site and site_of(item.url) == site and not self.closed(item)]
            page = same_site[-1] if same_site else page.context.new_page()
            repairs.append(f"the tab was closed; now on {page_url(page)[:URL_SHOWN]}")
        popups = [item for item in page.context.pages
                  if item not in self.seen and not self.closed(item) and item.opener() == page]
        self.seen.update(page.context.pages)
        if popups:
            self.openers[popups[-1]] = page
            page = popups[-1]
            page.wait_for_load_state("domcontentloaded")
            repairs.append(f"followed the window the page opened: {page_url(page)[:URL_SHOWN]}")
        # Screenshots and real input go to whatever tab is in front.
        page.bring_to_front()
        return page, repairs
