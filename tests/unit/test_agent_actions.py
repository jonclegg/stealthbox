"""The action table and the check of the model's answer, which is made from it."""

from __future__ import annotations

import pytest

from stealthbox.agent.actions import ACTIONS, BY_NAME, KEPT_ASIDE, STATUSES, Decision, check, open_target
from stealthbox.agent.loop import ENDINGS
from stealthbox.agent.types import ASK_CALLER, ASK_USER, DONE, FAILED
from stealthbox.tasks.log import REPORTED

ARCHITECTURE_ACTIONS = ["click", "hover", "type", "select", "press", "hold", "drag", "scroll", "wait", "back",
                        "search", "open", "goto", "read", "save_images", "reply"]


def test_the_table_holds_the_sixteen_actions_once_each():
    assert [action.name for action in ACTIONS] == ARCHITECTURE_ACTIONS
    assert len(BY_NAME) == 16


def test_every_action_but_reply_has_a_handler_and_reply_has_none():
    assert all(action.handler is not None for action in ACTIONS if action.name != "reply")
    assert BY_NAME["reply"].handler is None


def test_every_coordinate_pair_checked_on_the_page_is_an_argument_of_its_action():
    for action in ACTIONS:
        names = {argument.name for argument, _required in action.arguments}
        for x_name, y_name in action.points:
            assert {x_name, y_name} <= names, action.name


def test_a_reply_status_maps_to_an_ending():
    assert set(ENDINGS) == set(STATUSES)
    assert ENDINGS == {"done": (DONE, None), "needs_user": (ASK_USER, None), "needs_input": (ASK_CALLER, None),
                       "failed": (FAILED, REPORTED)}


@pytest.mark.parametrize(("answer", "expected"), [
    ({"action": "click", "x": 10, "y": 20}, Decision(action="click", x=10, y=20)),
    ({"action": " Click ", "x": 10.6, "y": "20"}, Decision(action="click", x=11, y=20)),
    ({"action": "type", "text": "kettle", "submit": "true"}, Decision(action="type", text="kettle", submit=True)),
    ({"action": "type", "text": 12345}, Decision(action="type", text="12345")),
    ({"action": "select", "text": 19, "x": 1, "y": 2}, Decision(action="select", text="19", x=1, y=2)),
    ({"action": "hold", "x": 1, "y": 2}, Decision(action="hold", x=1, y=2)),
    ({"action": "hold", "x": 1, "y": 2, "hold_ms": 9000}, Decision(action="hold", x=1, y=2, hold_ms=9000)),
    ({"action": "scroll", "amount": -300}, Decision(action="scroll", amount=-300)),
    ({"action": "scroll", "amount": None, "x": None}, Decision(action="scroll")),
    ({"action": "wait", "x": 5, "y": 5, "text": "ignored"}, Decision(action="wait")),
    ({"action": "reply", "text": "Done.", "status": "Needs_User"}, Decision(action="reply", text="Done.",
                                                                          status="needs_user")),
    ({"action": "save_images"}, Decision(action="save_images")),
    ({"action": "type", "text": "{login.new_password}", "username": "a@b.example", "x": 1, "y": 2},
     Decision(action="type", text="{login.new_password}", username="a@b.example", x=1, y=2)),
])
def test_an_answer_becomes_a_decision_with_only_its_actions_arguments(answer, expected):
    assert check(answer) == expected


def test_the_answers_own_words_are_kept():
    decision = check({"observation": "A shop", "action": "wait", "reason": "loading", "remember": "Teapot: $18",
                      "note": {"site": "example.com", "text": "Slow."}, "blocked": False, "block_type": "none"})
    assert (decision.observation, decision.reason, decision.remember) == ("A shop", "loading", "Teapot: $18")
    assert decision.note == {"site": "example.com", "text": "Slow."}


@pytest.mark.parametrize("note", [{"site": "a.example"}, {"text": "  "}, "a string", ["a list"]])
def test_a_note_without_text_is_dropped(note):
    assert check({"action": "wait", "note": note}).note is None


@pytest.mark.parametrize(("answer", "why"), [
    ({}, "the answer named no action"),
    ({"action": 3}, "the answer named no action"),
    ({"action": "fly"}, "'fly' is not an action; the actions are click, hover"),
    ({"action": "tool", "text": "mail.search"}, "'tool' is not an action"),
    ({"action": "click", "x": 1}, "click needs y"),
    ({"action": "drag", "x": 1, "y": 2}, "drag needs x2, y2"),
    ({"action": "type", "x": 1, "y": 2}, "type needs text"),
    ({"action": "type", "text": "a", "x": 1}, "type needs both x and y"),
    ({"action": "click", "x": "left", "y": 2}, "click refused: x must be a number, not 'left'"),
    ({"action": "click", "x": True, "y": 2}, "click refused: x must be a number"),
    ({"action": "type", "text": "a", "submit": "maybe"}, "type refused: submit must be true or false"),
    ({"action": "type", "text": {"value": "a"}}, "type refused: text must be text"),
    ({"action": "reply", "text": "x", "status": "finished"}, "reply refused: status must be one of done, needs_user"),
    ({"action": "reply", "status": "done"}, "reply needs text"),
    ({"action": "remember"}, "remember needs text"),
])
def test_an_answer_that_cannot_be_acted_on_says_why(answer, why):
    result = check(answer)
    assert isinstance(result, str) and result.startswith(why), result


def test_remember_or_note_given_as_the_action_is_kept_aside():
    remembered = check({"action": "remember", "text": " L21: $54,500 "})
    assert (remembered.action, remembered.remember) == ("remember", "L21: $54,500")
    noted = check({"action": "note", "text": "Search is under the menu"})
    assert noted.note == {"site": None, "text": "Search is under the menu"}
    assert check({"action": "remember", "text": "b", "remember": "a"}).remember == "a"
    assert set(KEPT_ASIDE) == {"remember", "note"}


@pytest.mark.parametrize(("text", "expected"), [
    ("shop.example", ("shop.example", "https://shop.example/", None)),
    ("www.shop.example", ("shop.example", "https://www.shop.example/", None)),
    ("https://www.shop.example/us/en/", ("shop.example", "https://www.shop.example/", "https://www.shop.example/us/en/")),
    ("http://localhost:8080/shop?q=1", ("localhost", "http://localhost:8080/", "http://localhost:8080/shop?q=1")),
    ("  example.com/  ", ("example.com", "https://example.com/", None)),
])
def test_open_enters_the_front_page_then_the_page_named(text, expected):
    assert open_target(text, allow_local_sites=True) == expected


def test_open_needs_a_domain():
    with pytest.raises(ValueError, match="write the plain address, or use search"):
        open_target("https://", allow_local_sites=True)


def test_open_enters_only_the_web():
    with pytest.raises(ValueError, match="localhost is a name on this computer"):
        open_target("http://localhost:8080/shop", allow_local_sites=False)
    with pytest.raises(ValueError, match="only http and https"):
        open_target("file://localhost/etc/passwd", allow_local_sites=True)
