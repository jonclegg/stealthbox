"""Page helpers that need no browser."""

from __future__ import annotations

import pytest

import threading
import time

from stealthbox.agent.page import TabLost, Tabs, Watchdog, _unique_boxes, hidden_frames, site_of, unique_file_name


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
    b1 = {"x": 10, "y": 20, "width": 300, "height": 50}
    b2 = {"x": 40, "y": 80, "width": 300, "height": 50}
    elements = [
        {"name": "unique_frame", "src": "about:blank", "shown": True, "box": b1},
        {"name": "dup_name", "src": "https://a.example/1", "shown": True, "box": b1},
        {"name": "dup_name", "src": "https://a.example/2", "shown": True, "box": b2},
        {"name": "hidden", "src": "https://h.example/", "shown": False, "box": None},
    ]
    by_name, by_src = _unique_boxes(elements)
    assert by_name == {"unique_frame": b1}
    assert by_src == {"about:blank": b1, "https://a.example/1": b1, "https://a.example/2": b2}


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
