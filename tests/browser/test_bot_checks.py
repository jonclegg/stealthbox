"""Bot checks, worked by the loop on lookalikes built from the bot-check module's patterns.

The challenge widget's frame is served from challenge.example.localhost, which
Chromium resolves to this machine and runs out of process, as it runs Cloudflare's own.
Measured on a test site (07.11.2026), whose widget rocks on a 3D cube: the point taken
from the frame's bounding box fell 22 px left of the checkbox and 19 px below it, and the
checkbox moved 15-40 px between a scan and a click.
"""

from __future__ import annotations

import math
import time

import pytest
import stealthbox_botcheck as botcheck

from stealthbox.agent.page import cdp, screen_frames
from stealthbox.agent.types import DONE, FAILED
from stealthbox.tasks.log import REPORTED
from tests.support.scripted_model import at, click, hint, reply, url_of

ROTATION = 20


def widget_page(page, sites, turn=0):
    page.goto(f"{sites.base}/checks/turned.html?turn={turn}")
    deadline = time.monotonic() + 10
    while not botcheck.challenge_hints(page, cdp):
        assert time.monotonic() < deadline, "the widget's frame never came up"
        page.wait_for_timeout(100)
    return page


def checkbox(page):
    [found] = botcheck.challenge_hints(page, cdp)
    return found["x"], found["y"]


def test_the_checkbox_of_an_upright_widget_is_28_px_in_at_mid_height(page, sites):
    assert checkbox(widget_page(page, sites)) == (128, 232)


def test_the_checkbox_of_a_turned_widget_is_where_the_widget_draws_it(page, sites):
    widget_page(page, sites, ROTATION)
    angle = math.radians(ROTATION)
    drawn = (100 + 28 * math.cos(angle) - 32.5 * math.sin(angle), 200 + 28 * math.sin(angle) + 32.5 * math.cos(angle))
    assert math.dist(checkbox(page), drawn) <= 1.5
    box = page.locator("#widget").bounding_box()
    assert math.dist((box["x"] + 28, box["y"] + box["height"] / 2), drawn) > 40


def test_no_script_runs_in_the_challenge_frame(page, sites):
    widget_page(page, sites)
    assert [frame for frame, _offset in screen_frames(page, time.monotonic() + 10)] == [page.main_frame]


def moved_then(x, y):
    """A step that moves the widget 30 px down after the scan, then clicks at (x, y)."""
    def answer(request):
        harness_page = answer.page
        harness_page.evaluate("document.getElementById('widget').style.top = '230px'")
        return {"action": "click", "x": x, "y": y}
    return answer


@pytest.mark.parametrize(("x", "y", "sent"), [(125, 240, (128, 262)), (350, 285, (128, 262)), (600, 232, None)])
def test_a_click_meant_for_the_checkbox_goes_where_it_is_now(harness, sites, x, y, sent):
    """Near the checkbox shown, or anywhere on the widget: sent to the checkbox. Off the
    widget: left where the model aimed, since on a form the button under the widget is next."""
    widget_page(harness.page, sites)
    answer = moved_then(x, y)
    answer.page = harness.page
    harness.run(answer, reply())
    if sent:
        assert harness.did()[0] == f"click ({x},{y}), sent to the challenge checkbox where it is now {sent}"
    else:
        assert harness.did()[0] == f"click ({x},{y})"


def test_the_loop_clears_a_checkbox_challenge(harness):
    page = harness.open("/checks/checkbox.html")
    outcome = harness.run(lambda request: click(hint(request, label="challenge checkbox")), reply("In."))
    assert outcome.kind == DONE
    assert page.title() == "Welcome"
    assert "Detected from the DOM right now: blocked, cloudflare_challenge" in harness.requests[0].text
    assert url_of(harness.requests[1]).endswith("/checks/passed.html")


def test_a_check_page_that_clears_by_itself_is_waited_out_without_the_model(harness):
    harness.open("/checks/interstitial.html")
    outcome = harness.run(reply("In."))
    assert outcome.kind == DONE and len(harness.requests) == 1
    assert harness.steps[0].seconds["check_wait"] >= 1
    assert "Just a moment" not in harness.page.title()


def test_a_check_page_waits_only_so_long(harness, monkeypatch):
    monkeypatch.setattr(botcheck, "CHECK_WAIT_SECONDS", 2)
    harness.page.set_content("<title>Just a moment...</title><p>Performing security verification</p>")
    started = time.monotonic()
    assert botcheck.wait_out_check(harness.page, cdp, lambda: False) >= 2
    assert time.monotonic() - started < 4


def test_a_page_that_is_not_a_check_is_not_waited_on(page):
    page.set_content("<title>Cars for sale</title>")
    assert botcheck.wait_out_check(page, cdp, lambda: False) < 0.5


def test_a_check_showing_its_checkbox_goes_to_the_model_at_once(page, sites):
    widget_page(page, sites)
    page.evaluate("document.title = 'Just a moment...'")
    assert botcheck.wait_out_check(page, cdp, lambda: False) < 0.5


def test_a_press_and_hold_check_that_keeps_rejecting_holds_ends_the_message(harness):
    harness.open("/checks/hold.html?reject")

    def hold(request):
        return at(hint(request, text="Press & Hold", tag="div"), "hold", hold_ms=600)
    outcome = harness.run(hold, hold, hold, hold)
    assert outcome.kind == FAILED and outcome.why == REPORTED
    assert outcome.text.startswith("localhost rejected 3 holds on its press-and-hold check")
    assert [step.action for step in harness.steps] == ["hold", "hold", "hold", "reply"]
