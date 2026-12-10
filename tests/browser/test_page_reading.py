"""What the agent reads from a page: frames in view, open shadow roots, bot-check recognition.

Measured on a Linux laptop (05.11.2026): weather.com had 131 frames, 2 in view, and asking
every frame for its box made one scan take 47 s.
"""

from __future__ import annotations

import datetime
import time
import zoneinfo

import pytest

from stealthbox.agent.page import element_at, focused_element, scan, screen_frames
from stealthbox.config import Config
from tests.support.page_surface import PageSurface
from tests.support.scripted_model import reply
from tests.support.sites_server import CHECK_KINDS


@pytest.fixture
def config(tmp_path):
    return Config(data_dir=tmp_path)


@pytest.fixture
def frames_page(page, sites):
    page.goto(sites.base + "/frames/")
    page.wait_for_load_state("load")
    return page


def frame_names(frames):
    return sorted(frame.url.rsplit("/", 1)[-1] or "page" for frame, _offset in frames)


def test_only_frames_in_view_are_read_and_hidden_ones_are_never_asked(frames_page, monkeypatch):
    asked = []
    frame_class = type(frames_page.main_frame)
    frame_element = frame_class.frame_element

    def counting(frame):
        asked.append(frame.url.rsplit("/", 1)[-1])
        return frame_element(frame)

    monkeypatch.setattr(frame_class, "frame_element", counting)
    frames = screen_frames(frames_page, time.monotonic() + 10)
    # The frame in the open shadow root, and the cross-origin one, are listed and in view,
    # and reuse the boxes iframes.js already read without calling frame_element() for them.
    assert frame_names(frames) == ["page", "shadow.html", "shown.html", "shown.html?other"]
    assert asked == []


def test_wording_in_a_frame_out_of_view_is_not_a_block(frames_page, config):
    assert scan(frames_page, config).blocks == []


def test_hints_come_from_the_page_frames_cross_origin_frames_and_shadow_roots(frames_page, config):
    hints = scan(frames_page, config).hints
    texts = [hint["text"] for hint in hints]
    assert texts.count("Today") == 2 and "Go" in texts and "Shadow button" in texts
    other = [hint for hint in hints if hint["text"] == "Today" and hint["x"] > 450]
    assert other, "the cross-origin frame's button is placed where the page shows it"


def test_a_scan_past_its_deadline_reads_only_the_page(frames_page):
    assert frame_names(screen_frames(frames_page, time.monotonic() - 1)) == ["page"]


def test_a_frame_in_view_that_renamed_itself_is_still_read(page):
    page.set_content('<iframe name="ad" srcdoc="<script>window.name=\'renamed\'</script><button>Ad</button>" '
                     'style="width:400px; height:200px"></iframe>')
    page.wait_for_timeout(200)
    frames = screen_frames(page, time.monotonic() + 10)
    assert len(frames) == 2 and frames[1][0].evaluate("window.name") == "renamed"


@pytest.mark.parametrize("kind", sorted(CHECK_KINDS))
def test_each_kind_of_bot_check_is_recognised(page, sites, config, kind):
    page.goto(f"{sites.base}/checks/kind/{kind}")
    blocks = scan(page, config).blocks
    assert kind in blocks
    if kind == "interstitial":
        assert "blocked" in blocks


def test_a_challenge_address_is_a_block(page, sites, config):
    page.goto(f"{sites.base}/checks/challenge")  # a 404 at a /challenge address
    assert "blocked_url" in scan(page, config).blocks


def test_a_plain_page_shows_no_block(page, sites, config):
    page.goto(sites.base + "/shop/")
    assert scan(page, config).blocks == []


def test_the_hint_for_a_press_and_hold_button_in_a_frame_is_the_button_not_its_wrapper(page, sites, config):
    page.goto(sites.base + "/checks/hold.html")
    page.wait_for_load_state("load")
    hints = scan(page, config).hints
    assert [hint["label"] for hint in hints if hint["label"] == "hold-captcha"] == []
    [button] = [hint for hint in hints if hint["text"] == "Press & Hold"]
    box = page.locator("#frame").bounding_box()
    assert abs(button["y"] - (box["y"] + 26)) <= 3


def test_elements_are_found_through_shadow_roots_and_cross_origin_frames(page, sites):
    page.goto(sites.base + "/signin/framed.html")
    page.wait_for_load_state("load")
    box = page.locator("#auth").bounding_box()
    inside = page.frame_locator("#auth").locator("#password").bounding_box()
    element = element_at(page, inside["x"] + 20, inside["y"] + 10)
    assert element.evaluate("element => element.id") == "password"
    page.frame_locator("#auth").locator("#email").click()
    assert focused_element(page).evaluate("element => element.id") == "email"
    assert box is not None
    page.goto(sites.base + "/signup/")
    shadow = page.locator("#shadow-password").bounding_box()
    assert element_at(page, shadow["x"] + 10, shadow["y"] + 10).evaluate("element => element.id") == "shadow-password"


def far_timezone() -> tuple[str, datetime.date]:
    """A timezone whose date now is not this machine's, and that date: of the two farthest
    apart, 25 hours, at least one is a day off whatever the machine's own zone."""
    here = datetime.datetime.now().date()
    for name in ("Pacific/Kiritimati", "Pacific/Pago_Pago"):
        there = datetime.datetime.now(zoneinfo.ZoneInfo(name)).date()
        if there != here:
            return name, there
    raise AssertionError("no timezone has another date than this machine's")


def test_the_model_is_told_the_date_the_browser_shows(browser, sites, harness):
    """A site's calendar shows the browser's date, whose timezone is the exit address's, not
    the machine's: "two weeks from today" counts from that date."""
    name, there = far_timezone()
    context = browser.new_context(viewport={"width": 1280, "height": 720}, timezone_id=name)
    try:
        harness.page = context.new_page()
        harness.surface = PageSurface(harness.page)
        page = harness.open("/shop/")
        # The page's own Date, as a site that watches for scripts would wrap it: the date is
        # read in the helper world, which never calls it.
        page.evaluate("""() => { for (const name of ['getFullYear', 'getMonth', 'getDate']) {
            const original = Date.prototype[name];
            Date.prototype[name] = function () { window.dateRead = true; return original.call(this); };
        } }""", isolated_context=False)
        harness.run(reply(), message="Book one night two weeks from today")
        assert page.evaluate("() => window.dateRead === undefined", isolated_context=False)
    finally:
        context.close()
    assert f"Today is {there.strftime('%A %d %B %Y')}." in harness.requests[0].text
