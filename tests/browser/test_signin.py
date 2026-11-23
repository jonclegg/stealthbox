"""A sign-in is the user's: a `type` that would land in a password field (masked, labelled
only, in a cross-origin frame or an open shadow root) becomes a hand-off, and nothing is typed."""

from __future__ import annotations

from stealthbox.agent.types import ASK_USER
from tests.support.scripted_model import at, hint, reply

HAND_OFF = "localhost wants a password. Sign in (or make the account) in the console, then tell me to carry on."


def typing(label, text):
    return lambda request: at(hint(request, label=label), "type", text=text)


def test_typing_into_a_password_field_is_handed_to_the_user(harness):
    page = harness.open("/signin/")
    outcome = harness.run(typing("Password", "hunter2"))
    assert outcome.kind == ASK_USER and outcome.text == HAND_OFF
    assert page.input_value("#password") == ""
    assert "hunter2" not in (harness.folder / "steps.jsonl").read_text()


def test_an_ordinary_field_is_still_typed_into(harness):
    page = harness.open("/signin/")
    harness.run(typing("Email", "amy@example.com"), reply())
    assert page.input_value("#email") == "amy@example.com"


def test_a_password_field_in_a_cross_origin_frame_is_handed_over_too(harness):
    page = harness.open("/signin/framed.html")
    outcome = harness.run(typing("Email", "amy@example.com"), typing("Password", "hunter2"))
    assert outcome.kind == ASK_USER and outcome.text == HAND_OFF
    assert "hunter2" not in (harness.folder / "steps.jsonl").read_text()
    assert page.frames and all("hunter2" not in frame.content() for frame in page.frames)


def test_a_text_field_labelled_password_is_handed_over_too(harness):
    page = harness.open("/signup/")
    outcome = harness.run(typing("Password", "hunter2"))
    assert outcome.kind == ASK_USER and outcome.text == HAND_OFF
    assert page.input_value("#labelled") == ""


def test_a_password_field_in_a_shadow_root_is_found(harness):
    page = harness.open("/signup/")
    outcome = harness.run(typing("Shadow password", "hunter2"))
    assert outcome.kind == ASK_USER and outcome.text == HAND_OFF
    assert page.locator("#shadow-password").input_value() == ""
