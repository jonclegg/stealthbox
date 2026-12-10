"""Page helpers that need no browser."""

from __future__ import annotations

import io
import re
import threading
import time

import pytest
from PIL import Image
from patchright.sync_api import Error as PlaywrightError

from stealthbox.agent.page import (
    EXTRA_VERIFICATION_PATTERNS, TabLost, Tabs, Watchdog, _annotate_closeup_rulers,
    _refine_challenge_button_hints, _unique_boxes, challenge_closeup, hidden_frames, site_of, unique_file_name,
)


class Frame:
    """A frame as hidden_frames sees it: its window's name and its address."""

    def __init__(self, name, url):
        self.name, self.url = name, url


def element(name, src, shown):
    return {"name": name, "src": src, "shown": shown}


def test_frames_only_an_iframe_out_of_view_can_hold_are_hidden():
    shown_ad = Frame("google_ads_iframe_1", "about:blank")
    renamed_ads = [Frame("gptm-WX_MidLeader", "about:blank"), Frame("gptm-WX_Bot300", "about:blank")]
    sync = Frame("", "https://ads.example/sync#x")
    unknown = Frame("", "https://vendor.example/widget")
    elements = [element("google_ads_iframe_1", "about:blank", True), element("google_ads_iframe_2", "about:blank", False),
                element("", "about:blank", False), element("", "https://ads.example/sync", False)]
    assert hidden_frames([shown_ad, *renamed_ads, sync, unknown], elements) == {*renamed_ads, sync}


def test_an_iframe_in_view_whose_frame_renamed_itself_keeps_its_address_in_play():
    renamed = Frame("gptm-WX_Top", "about:blank")
    elements = [element("google_ads_iframe_1", "about:blank", True), element("", "about:blank", False)]
    assert hidden_frames([renamed], elements) == set()


def test_unique_boxes_keeps_only_unique_shown_iframes():
    first_box = {"x": 10, "y": 20, "width": 300, "height": 50}
    second_box = {"x": 40, "y": 80, "width": 300, "height": 50}
    elements = [
        {"name": "unique_frame", "src": "about:blank", "shown": True, "box": first_box},
        {"name": "dup_name", "src": "https://a.example/1#frag", "shown": True, "box": first_box},
        {"name": "dup_name", "src": "https://a.example/2", "shown": True, "box": second_box},
        {"name": "shared_hidden", "src": "https://shared.example/frame", "shown": True, "box": first_box},
        {"name": "shared_hidden", "src": "https://shared.example/frame", "shown": False, "box": None},
        {"name": "hidden", "src": "https://h.example/", "shown": False, "box": None},
    ]
    by_name, by_src = _unique_boxes(elements)
    assert by_name == {"unique_frame": first_box}
    assert by_src == {"https://a.example/1": first_box, "https://a.example/2": second_box}


def test_refine_challenge_button_hints_only_applies_to_press_and_hold_and_deduplicates():
    class FakeFrame:
        def __init__(self, wrappers):
            self.wrappers = wrappers
            self.called = False

        def evaluate(self, _script):
            self.called = True
            return self.wrappers

    class FakePage:
        def __init__(self, wrappers):
            self.main_frame = FakeFrame(wrappers)

    wrappers = [{
        "wrapper": {"x": 100, "y": 100, "width": 600, "height": 100},
        "visible": [{"x": 120, "y": 120, "width": 200, "height": 50}],
    }]
    wide_hint = {"tag": "div", "text": "", "label": "", "x": 400, "y": 150, "box": (100, 100, 700, 200)}
    # Non-press-and-hold blocks do not trigger synthetic "Press & Hold" hints.
    checkbox_page = FakePage(wrappers)
    assert _refine_challenge_button_hints(checkbox_page, [wide_hint], ["cloudflare_challenge"]) == [wide_hint]
    assert not checkbox_page.main_frame.called

    # Press-and-hold drops the wide wrapper and exposes the visible inner iframe button.
    hold_page = FakePage(wrappers)
    refined = _refine_challenge_button_hints(hold_page, [wide_hint], ["press_and_hold"])
    assert len(refined) == 1
    assert refined[0]["text"] == "Press & Hold"
    assert (refined[0]["x"], refined[0]["y"]) == (220, 145)

    # An existing button filling 100% of the inner iframe is kept without adding a duplicate.
    real_button = {"tag": "button", "text": "Hold me", "label": "", "x": 220, "y": 145, "box": (120, 120, 320, 170)}
    deduped = _refine_challenge_button_hints(FakePage(wrappers), [wide_hint, real_button], ["press_and_hold"])
    assert deduped == [real_button]


def test_a_site_is_its_host_without_www():
    assert site_of("https://www.Example.com/a?b") == "example.com"
    assert site_of("https://m.example.com/") == "m.example.com"
    assert site_of("not a url") == ""


def test_a_page_that_is_not_the_web_is_on_no_site():
    assert site_of("chrome://newtab/") == ""
    assert site_of("about:blank") == ""
    assert site_of("http://example.com/") == "example.com"


def test_a_download_name_is_made_safe_and_numbered(tmp_path):
    assert unique_file_name(tmp_path, "../../etc/pass wd.csv") == "etc-pass-wd.csv"
    (tmp_path / "report.csv").write_text("x")
    assert unique_file_name(tmp_path, "report.csv") == "report-2.csv"
    assert unique_file_name(tmp_path, "...") == "download"


class Context:
    def __init__(self):
        self.pages = []
        self.made = 0

    def new_page(self):
        self.made += 1
        raise AssertionError("a run in the caller's page opened a tab")


class TabPage:
    def __init__(self, context, url, closed=False):
        self.context, self.url, self.closed = context, url, closed
        context.pages.append(self)

    def is_closed(self):
        return self.closed


class ClosedNothing:
    closed: set = set()


def test_once_the_callers_tab_is_closed_no_other_tab_is_taken_and_the_run_is_told():
    context = Context()
    callers = TabPage(context, "https://shop.example/checkout")
    TabPage(context, "https://shop.example/cart")
    tabs = Tabs(callers, ClosedNothing(), callers)
    callers.closed = True
    with pytest.raises(TabLost):
        tabs.usable(callers, "https://shop.example/checkout")
    assert context.made == 0


def until(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.02)


@pytest.mark.parametrize("frees", ["returns", "raises"])
def test_a_call_still_stuck_after_the_callers_tab_was_freed_is_cut_off(frees):
    """Stopping the page's script does not free every hang (a synchronous request, another
    renderer, the compositor): after the grace the run's connection is cut, never the tab."""
    stuck = threading.Event()

    def free(target):
        if frees == "raises":
            raise TimeoutError("no answer")
        return False
    watchdog = Watchdog(free, 0.2, on_stuck=stuck.set, grace=0.2)
    try:
        watchdog.arm("CALLERS")
        until(lambda: watchdog.hung)
        until(stuck.is_set)
        assert any("still not answering" in note for note in watchdog.take_notes())
    finally:
        watchdog.stop()


def test_a_call_that_returns_after_its_tab_was_freed_is_not_cut_off():
    stuck = threading.Event()
    watchdog = Watchdog(lambda target: False, 0.2, on_stuck=stuck.set, grace=0.4)
    try:
        watchdog.arm("CALLERS")
        until(lambda: watchdog.hung)
        watchdog.disarm()   # the call returned
        time.sleep(0.8)
        assert not stuck.is_set()
    finally:
        watchdog.stop()


class FakeMainFrame:
    def __init__(self, result=None, error: Exception | None = None):
        self.result = result
        self.error = error

    def evaluate(self, _script):
        if self.error is not None:
            raise self.error
        return self.result


class FakeChallengePage:
    def __init__(self, result=None, error: Exception | None = None):
        self.main_frame = FakeMainFrame(result=result, error=error)


def _sample_jpeg(width: int = 1280, height: int = 800) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (240, 240, 240)).save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def test_closeup_rulers_add_top_and_left_coordinate_margins():
    crop = Image.new("RGB", (400, 300), (220, 220, 220))
    annotated = _annotate_closeup_rulers(crop, 400, 200, 600, 350)
    assert annotated.mode == "RGB"
    assert annotated.size == (442, 324)


def test_challenge_closeup_crops_zooms_and_returns_clamped_page_css_bounds():
    screenshot = _sample_jpeg(1280, 800)
    page = FakeChallengePage({"x": 420, "y": 210, "width": 320, "height": 260})
    result = challenge_closeup(page, screenshot, 1280, 800)
    assert result is not None
    jpeg, box = result
    assert box == (404, 194, 756, 486)
    image = Image.open(io.BytesIO(jpeg))
    # 352x292 crop zoomed 2x = 704x584, plus 42x24 ruler margins.
    assert image.size == (746, 608)


def test_challenge_closeup_returns_none_when_absent_too_small_or_script_fails():
    screenshot = _sample_jpeg(1280, 800)
    assert challenge_closeup(FakeChallengePage(None), screenshot, 1280, 800) is None
    assert challenge_closeup(FakeChallengePage({"x": 10, "y": 10, "width": 50, "height": 40}), screenshot, 1280, 800) is None
    assert challenge_closeup(FakeChallengePage(error=PlaywrightError("detached")), screenshot, 1280, 800) is None
    assert challenge_closeup(FakeChallengePage({"x": 100, "y": 100, "width": 300, "height": 300}), screenshot, 0, 800) is None
    # A tiny downscaled screenshot that maps the box to a 0-px crop returns None cleanly.
    tiny = _sample_jpeg(2, 2)
    assert challenge_closeup(FakeChallengePage({"x": 100, "y": 100, "width": 150, "height": 150}), tiny, 2000, 2000) is None


def test_challenge_closeup_clamps_ruler_labels_near_edges_and_skips_upscale_when_large():
    screenshot = _sample_jpeg(1280, 800)
    page = FakeChallengePage({"x": 200, "y": 50, "width": 968, "height": 700})
    result = challenge_closeup(page, screenshot, 1280, 800)
    assert result is not None
    jpeg, box = result
    assert box == (184, 34, 1184, 766)
    image = Image.open(io.BytesIO(jpeg))
    # 1000x732 crop has zoom_factor == 1.0 (<= 1.05), so no resize; just +42x24 ruler margins.
    assert image.size == (1042, 756)


@pytest.mark.parametrize(("text", "matched"), [
    ("Security Verification. Drag the piece to complete the puzzle.", True),
    ("Security Verification: help the bear connect the path", True),
    ("Drag the slider into the gap to verify", True),
    ("Additional security check is required to proceed.", True),
    ("Security verification: select a method to complete your sign-in.", False),
    ("Complete the verification to continue using your SMS code.", False),
    ("Welcome to our store. Add items to your cart.", False),
])
def test_extra_verification_patterns_detect_generic_security_verification_modals(text, matched):
    assert any(re.search(pattern, text, re.IGNORECASE) for _, pattern in EXTRA_VERIFICATION_PATTERNS) is matched

