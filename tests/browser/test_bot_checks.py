"""Bot checks the loop waits out or gives up on, on lookalikes built from the bot-check module's
patterns. The vendor widgets (a challenge checkbox in its own frame) are tested in the module's
own repository."""

from __future__ import annotations

import time

import stealthbox_botcheck as botcheck

from stealthbox.agent.page import cdp
from stealthbox.agent.types import DONE, FAILED
from stealthbox.tasks.log import REPORTED
from tests.support.scripted_model import at, hint, reply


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


def test_a_press_and_hold_check_that_keeps_rejecting_holds_ends_the_message(harness):
    harness.open("/checks/hold.html?reject")

    def hold(request):
        return at(hint(request, text="Press & Hold", tag="div"), "hold", hold_ms=600)
    outcome = harness.run(hold, hold, hold, hold)
    assert outcome.kind == FAILED and outcome.why == REPORTED
    assert outcome.text.startswith("localhost rejected 3 holds on its press-and-hold check")
    assert [step.action for step in harness.steps] == ["hold", "hold", "hold", "reply"]
