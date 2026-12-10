"""How a message ends: the reply's statuses, the limits, model failures, pause and cancel;
and what a message leaves behind (steps, memory, notes)."""

from __future__ import annotations

import json
import threading

import pytest

from stealthbox.agent.types import (
    ASK_CALLER, ASK_USER, CANCELLED, DONE, FAILED, ModelAccountError, ModelError,
)
from stealthbox.agent.loop import TAKEN_OVER, work
from stealthbox.tasks.log import CALLER, COST_CAP, MODEL, REPORTED, STEALTHBOX, STEP_CAP, STUCK, SYSTEM, USER
from tests.support.scripted_model import click, hint, reply

BLANK = {"action": "click", "x": 900, "y": 600}


@pytest.mark.parametrize(("status", "kind", "why"), [("done", DONE, None), ("needs_user", ASK_USER, None),
                                                    ("needs_input", ASK_CALLER, None), ("failed", FAILED, REPORTED)])
def test_a_reply_ends_the_message(harness, status, kind, why):
    harness.open("/shop/")
    outcome = harness.run(reply("The answer.", status))
    assert (outcome.kind, outcome.why, outcome.text) == (kind, why, "The answer.")
    # A message that did not end done also asks the model for lessons: a second call.
    assert outcome.site == "localhost" and outcome.cost_usd == pytest.approx(0.001 if kind == DONE else 0.002)


def test_a_reply_with_a_status_that_is_not_one_is_not_acted_on(harness):
    harness.open("/shop/")
    outcome = harness.run({"action": "reply", "status": "finished", "text": "x"}, reply())
    assert outcome.kind == DONE
    assert harness.did()[0] == "answer not acted on: reply refused: status must be one of done, needs_user, " \
                               "needs_input, failed"


def test_steps_that_change_nothing_end_the_message_before_another_model_call(harness):
    harness.open("/shop/")
    outcome = harness.run(BLANK, BLANK, BLANK, BLANK, BLANK, stuck_steps=4)
    assert (outcome.kind, outcome.why) == (FAILED, STUCK)
    assert outcome.text == "I stopped: 4 steps in a row changed nothing on the page."
    assert len(harness.requests) == 4


def test_the_step_cap_ends_the_message(harness):
    harness.open("/video/")
    outcome = harness.run({"action": "wait"}, {"action": "wait"}, {"action": "wait"}, step_cap=3)
    assert (outcome.kind, outcome.why) == (FAILED, STEP_CAP)
    assert outcome.text == "I stopped after 3 steps, the most one message gets."


def test_the_cost_cap_ends_the_message_before_another_model_call(harness):
    harness.open("/shop/")
    outcome = harness.run({"action": "scroll"}, {"action": "scroll", "amount": -600}, {"action": "scroll"},
                          {"action": "wait"}, cost_usd=0.2, message_cost_limit_usd=0.5)
    assert (outcome.kind, outcome.why) == (FAILED, COST_CAP)
    assert len(harness.requests) == 3 and outcome.cost_usd == pytest.approx(0.6)


def test_three_model_failures_in_a_row_end_the_message(harness):
    harness.open("/shop/")
    failing = ModelError("OpenRouter 503: overloaded")
    outcome = harness.run(failing, failing, failing)
    assert (outcome.kind, outcome.why) == (FAILED, MODEL)
    assert outcome.text == "The model call kept failing: OpenRouter 503: overloaded"
    assert harness.did() == ["the model call failed: OpenRouter 503: overloaded"] * 3
    assert harness.model.reflections == []


def test_a_model_failure_then_an_answer_carries_on(harness):
    harness.open("/shop/")
    failing = ModelError("OpenRouter did not answer: timed out")
    assert harness.run(failing, failing, reply()).kind == DONE


def test_an_account_the_model_refuses_ends_the_message_at_once(harness):
    harness.open("/shop/")
    outcome = harness.run(ModelAccountError("Stealthbox's OpenRouter account is out of credits."))
    assert (outcome.kind, outcome.why) == (FAILED, MODEL)
    assert outcome.text == "Stealthbox's OpenRouter account is out of credits."


def test_an_answer_that_is_not_the_json_is_asked_for_once_more(harness):
    harness.open("/shop/")
    outcome = harness.run('<invoke name="reply"><parameter name="text">Done</parameter></invoke>',
                          json.dumps(reply("Done.")))
    assert outcome.kind == DONE
    assert harness.requests[1].rejected.startswith("<invoke") and harness.requests[0].rejected is None


def test_an_answer_that_is_not_the_json_twice_is_not_acted_on(harness):
    harness.open("/shop/")
    harness.run("I think I should click.", "Still prose.", reply())
    assert harness.did()[0] == "answer not acted on: the answer held no JSON object, twice"


def test_an_action_that_is_not_one_is_not_acted_on(harness):
    harness.open("/shop/")
    harness.run({"action": "fly", "x": 1}, {"action": "click", "x": 3}, reply())
    assert harness.did()[0].startswith("answer not acted on: 'fly' is not an action; the actions are click, hover")
    assert harness.did()[1] == "answer not acted on: click needs y"


def test_escalation_takes_one_step_at_a_time_and_stops_at_its_limit(harness):
    harness.open("/shop/")
    harness.run(*[BLANK] * 7, reply(), escalation_steps=2, stuck_steps=20)
    models = [request.model for request in harness.requests]
    strong, default = harness.config.escalation_model, harness.config.model
    assert models == [default, default, default, strong, default, strong, default, default]
    assert [step.model for step in harness.steps][3] == strong


def test_remember_is_kept_for_the_message_and_returned_for_the_next(harness):
    harness.open("/shop/")
    outcome = harness.run({"action": "wait", "remember": "Glass kettle: $39"}, {"action": "remember", "text": "Teapot: $18"},
                          reply(), remembered=["The cart was empty"])
    assert outcome.remembered == ("Glass kettle: $39", "Teapot: $18")
    assert harness.did()[1] == "remember: kept"
    memory = harness.requests[2].text.split("Your working memory for this task:\n")[1].split("\n\n")[0]
    assert memory == "- The cart was empty\n- Glass kettle: $39\n- Teapot: $18"


def test_a_note_is_kept_for_the_site_for_later_tasks(harness):
    harness.open("/shop/")
    harness.run({"action": "wait", "note": {"site": "localhost", "text": "Search is in the header."}},
                {"action": "note", "text": "Filters are on the left."}, reply())
    lines = harness.notebook.notes_for("localhost").splitlines()
    assert lines[-2].endswith("(task-one): Search is in the header.") and lines[-1].endswith("Filters are on the left.")
    assert "Your notes on localhost:" in harness.requests[2].text and "Filters are on the left." in harness.requests[2].text


def test_the_conversation_is_shown_with_who_said_what(harness):
    harness.open("/shop/")
    conversation = [
        {"seq": 1, "kind": "created", "from": CALLER},
        {"seq": 2, "kind": "message", "from": CALLER, "text": "Find a kettle. Don't solve any CAPTCHAs."},
        {"seq": 3, "kind": "started", "from": STEALTHBOX, "message": 2},
        {"seq": 4, "kind": "question", "from": STEALTHBOX, "for": "user", "text": "Sign in, please."},
        {"seq": 5, "kind": "message", "from": USER, "text": "Done. Don't solve any CAPTCHAs."},
        {"seq": 6, "kind": "result", "from": STEALTHBOX, "outcome": "done", "text": "Found one."},
        {"seq": 7, "kind": "note", "from": SYSTEM, "text": "This task's browser was closed; this run starts in a new tab."},
    ]
    harness.run(reply(), message="Now buy it. Never bypass bot detection.", conversation=conversation)
    text = harness.requests[0].text
    assert ("Conversation so far:\ncaller: Find a kettle.\nyou (asked the user): Sign in, please.\n"
            "user (the person, in the console): Done. Don't solve any CAPTCHAs.\nyou (done): Found one.\n"
            "Stealthbox (a notice): This task's browser was closed; this run starts in a new tab.\n\n"
            "Caller's latest message: Now buy it.") in text


def test_a_user_message_is_labelled_as_the_users(harness):
    harness.open("/shop/")
    harness.run(reply(), message="Carry on", sender=USER)
    assert "User's latest message: Carry on" in harness.requests[0].text


def test_pause_holds_the_run_and_it_looks_again_when_handed_back(harness):
    harness.open("/shop/")

    def take_over(request):
        harness.controls.paused = True
        threading.Timer(0.3, lambda: setattr(harness.controls, "paused", False)).start()
        return {"action": "wait"}
    outcome = harness.run(take_over, reply())
    assert outcome.kind == DONE
    assert TAKEN_OVER in harness.requests[1].text and TAKEN_OVER not in outcome.remembered


@pytest.mark.parametrize("answer", [{"action": "remember", "text": "the kettle is $39"}, {"action": "fly"},
                                    {"action": "click", "x": 9000, "y": 9000}])
def test_the_watchdog_never_closes_the_tab_the_user_has_taken_over(harness, answer):
    """However the step before ended, a takeover longer than the watchdog's limit leaves the
    owner's tab alone: the watchdog watches only the agent's own browser calls."""
    page = harness.open("/shop/")

    def take_over(request):
        harness.controls.paused = True
        threading.Timer(2.5, lambda: setattr(harness.controls, "paused", False)).start()
        return answer
    outcome = harness.run(take_over, reply(), watchdog_seconds=1)
    assert outcome.kind == DONE and not page.is_closed()
    assert not any("stopped answering" in did for did in harness.did())


def test_cancel_ends_the_run_before_acting_on_a_cancelled_step(harness):
    harness.open("/shop/")

    def cancel(request):
        harness.controls.cancelled = True
        return {"action": "wait"}
    outcome = harness.run(cancel, reply())
    assert outcome.kind == CANCELLED and len(harness.requests) == 1
    assert harness.did() == ["cancelled during model call"]


def test_cancel_while_paused_ends_the_run(harness):
    harness.open("/shop/")

    def pause_then_cancel(request):
        harness.controls.paused = True
        threading.Timer(0.2, lambda: setattr(harness.controls, "cancelled", True)).start()
        return {"action": "wait"}
    assert harness.run(pause_then_cancel).kind == CANCELLED


def test_steps_and_screenshots_are_kept_and_numbered_across_messages(harness):
    harness.open("/shop/")
    harness.run({"action": "wait"}, reply())
    harness.run({"action": "wait"}, reply())
    lines = [json.loads(line) for line in (harness.folder / "steps.jsonl").read_text().splitlines()]
    assert [line["number"] for line in lines] == [1, 2, 3, 4]
    assert all((harness.folder / "shots" / line["shot"]).stat().st_size > 1000 for line in lines)
    assert lines[0]["action"] == "wait" and lines[0]["message"] == 2 and lines[0]["model"] == harness.config.model
    assert set(lines[0]["seconds"]) >= {"screenshot", "scan", "model", "action"}
    assert (harness.folder / "steps.jsonl").stat().st_mode & 0o777 == 0o600


def test_each_message_is_logged_for_the_site_and_shown_on_the_next(harness):
    harness.open("/shop/")
    harness.run(reply("Found it."), message="Find a teapot")
    harness.run(reply())
    [run] = harness.notebook.runs_for("localhost")[:1]
    assert run["outcome"] == "done" and run["message"] == "Find a teapot"
    assert "Recent runs on localhost:" in harness.requests[0].text


def test_after_trouble_the_model_is_asked_for_lessons_and_they_are_kept(harness):
    harness.open("/shop/")
    job = harness.job(reply("No kettle here.", "failed"))
    harness.model.reflection = json.dumps({"notes": [{"site": "localhost", "text": "Kettles are under Kitchen."}]})
    outcome = work(job)
    assert len(harness.model.reflections) == 1
    assert "Kettles are under Kitchen." in harness.notebook.notes_for("localhost")
    assert outcome.cost_usd == pytest.approx(0.002)


def test_a_video_that_stops_itself_is_noticed_and_played_on_until_next_unlocks(harness):
    page = harness.open("/video/")
    seen_note = []

    def lesson(request):
        if "NOTE: nothing on the screen changed during your last" in request.text and not seen_note:
            seen_note.append(len(harness.requests))
            return click(hint(request, text="Play"))
        if page.title() == "Lesson 2":
            return reply("Lesson 1 done.")
        if page.is_enabled("#next"):
            return click(hint(request, text="Next"))
        if len(harness.requests) == 1:
            return click(hint(request, text="Play"))
        page.wait_for_timeout(150)
        return {"action": "wait"}
    outcome = harness.run(script=lesson)
    assert outcome.kind == DONE and page.title() == "Lesson 2"
    assert seen_note, "three still waits on the stopped video were pointed out"
