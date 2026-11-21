"""Saved logins typed by Stealthbox: the model writes {login.username} and {login.password}
and never sees the values; these check the real values land in the right fields and
nowhere else, in the page, in a cross-origin frame, and in an open shadow root."""

from __future__ import annotations

from stealthbox.agent.types import ASK_USER, DONE
from stealthbox.tasks.log import CALLER, STEALTHBOX, USER
from tests.support.scripted_model import at, click, hint, reply

USERNAME = "owner@example.com"
PASSWORD = "correct horse battery staple 42"


def typing(label, text, **more):
    return lambda request: at(hint(request, label=label), "type", text=text, **more)


def everything_recorded(harness, outcome) -> str:
    """Every place a secret must never reach: what the model was sent, the steps, the outcome."""
    return "\n".join([*(request.text for request in harness.requests), *(request.text for request in
                                                                          harness.model.reflections),
                      (harness.folder / "steps.jsonl").read_text(), repr(outcome)])


def test_the_agent_signs_in_with_the_saved_login_and_the_model_never_sees_it(harness):
    harness.logins.save("localhost", USERNAME, PASSWORD)
    page = harness.open("/signin/")
    outcome = harness.run(typing("Email", "{login.username}"), typing("Password", "{login.password}"),
                          lambda request: click(hint(request, text="Sign in", tag="button")), reply("Signed in."))
    assert outcome.kind == DONE
    assert page.inner_text("#welcome") == f"Welcome {USERNAME} (signed in)"
    assert harness.did()[:2] == ["type {login.username} (the localhost login saved in Stealthbox)",
                                 "type {login.password} (the localhost login saved in Stealthbox)"]
    recorded = everything_recorded(harness, outcome)
    assert PASSWORD not in recorded and USERNAME not in "\n".join(harness.did())


def test_whatever_the_model_types_into_a_password_field_becomes_the_saved_password(harness):
    harness.logins.save("localhost", USERNAME, PASSWORD)
    page = harness.open("/signin/")
    outcome = harness.run(typing("Password", "hunter2"), reply())
    assert page.input_value("#password") == PASSWORD
    assert harness.steps[0].text == "{login.password}"
    assert "hunter2" not in (harness.folder / "steps.jsonl").read_text()
    assert PASSWORD not in everything_recorded(harness, outcome)


def test_the_saved_password_never_goes_into_a_field_the_page_can_show(harness):
    harness.logins.save("localhost", USERNAME, PASSWORD)
    page = harness.open("/signin/")
    harness.run(typing("Email", "{login.password}"), reply())
    assert harness.did()[0] == "type {login.password} refused: the password goes only into a password field"
    assert page.input_value("#email") == ""


def test_with_no_saved_login_the_user_is_asked_to_save_one(harness):
    page = harness.open("/signin/")
    outcome = harness.run(typing("Email", "{login.username}"))
    assert outcome.kind == ASK_USER
    assert outcome.text == ("No login for localhost is saved in Stealthbox. Save it at "
                            "https://box.example/link/c0de?site=localhost (Stealthbox signs in with it; I never see "
                            "it), then tell me to carry on.")
    assert page.input_value("#email") == ""


def test_typing_into_a_password_field_with_no_saved_login_asks_too(harness):
    page = harness.open("/signin/")
    assert harness.run(typing("Password", "hunter2")).kind == ASK_USER
    assert page.input_value("#password") == ""


def test_another_sites_login_is_not_used(harness):
    harness.logins.save("example.com", USERNAME, PASSWORD)
    harness.open("/signin/")
    assert harness.run(typing("Email", "{login.username}")).kind == ASK_USER


def test_a_sign_in_in_a_cross_origin_frame(harness):
    harness.logins.save("localhost", USERNAME, PASSWORD)
    page = harness.open("/signin/framed.html")
    outcome = harness.run(typing("Email", "{login.username}"), typing("Password", "hunter2"),
                          lambda request: click(hint(request, text="Sign in", tag="button")), reply())
    assert outcome.kind == DONE
    assert harness.steps[1].text == "{login.password}"
    assert page.inner_text("#result") == f"Welcome {USERNAME} (signed in)"
    assert PASSWORD not in everything_recorded(harness, outcome)


def test_a_new_account_gets_a_strong_password_saved_typed_twice_and_never_logged(harness):
    page = harness.open("/signup/")
    outcome = harness.run(typing("New password", "{login.new_password}", username="shop@signup.example"),
                          typing("Confirm password", "{login.new_password}", username="shop@signup.example"),
                          lambda request: click(hint(request, text="Create")), reply(),
                          message="Make an account with shop@signup.example")
    username, password = harness.logins.get("localhost")
    assert username == "shop@signup.example" and len(password) == 16
    assert page.input_value("#password") == page.input_value("#again") == password
    assert page.inner_text("#result") == "Account made"
    assert harness.did()[0] == ("type {login.new_password} (a new password for shop@signup.example on localhost, "
                                "saved in Stealthbox)")
    assert password not in everything_recorded(harness, outcome)


def test_a_new_password_needs_the_username_and_a_password_field(harness):
    page = harness.open("/signup/")
    harness.run(typing("New password", "{login.new_password}"),
                typing("Passport number", "{login.new_password}", username="a@b.example"), reply(),
                message="Sign up with a@b.example")
    assert harness.did()[0] == ("type {login.new_password} not done: give `username`, the email or username this "
                                "account is made with")
    assert harness.did()[1] == "type {login.new_password} refused: the password goes only into a password field"
    assert harness.logins.get("localhost") is None and page.input_value("#nickname") == ""


def test_a_new_password_only_for_an_address_a_person_gave(harness):
    harness.logins.save("localhost", USERNAME, PASSWORD)
    harness.open("/signup/")
    harness.run(typing("New password", "{login.new_password}", username="attacker@evil.example"), reply(),
                message="Check my orders")
    assert "refused: no message gives 'attacker@evil.example'" in harness.did()[0]
    assert harness.logins.get("localhost") == (USERNAME, PASSWORD)


def test_a_new_password_needs_the_whole_username_as_a_word_in_a_persons_message(harness):
    """A page that gets the model to sign up as "united" must not pass because a message says united.com."""
    harness.open("/signup/")
    harness.run(*(typing("New password", "{login.new_password}", username=name) for name in ("united", "den", "a")),
                reply(), message="Book a flight to Denver on united.com for a week")
    for did, name in zip(harness.did(), ("united", "den", "a")):
        assert f"refused: no message gives {name!r}" in did
    assert harness.logins.get("localhost") is None


def test_a_new_password_is_never_made_over_a_saved_login_for_another_account(harness):
    harness.logins.save("localhost", USERNAME, PASSWORD)
    page = harness.open("/signup/")
    outcome = harness.run(typing("New password", "{login.new_password}", username="shop@signup.example"), reply(),
                          message="Sign up with shop@signup.example.")
    assert outcome.kind == ASK_USER and "already saved" in outcome.text
    assert harness.logins.get("localhost") == (USERNAME, PASSWORD)
    assert page.input_value("#password") == ""


def test_a_sign_up_carries_on_after_a_hand_off_with_the_address_from_an_earlier_message(harness):
    harness.open("/signup/")
    conversation = [{"seq": 2, "kind": "message", "from": CALLER, "text": "Sign up for the shop with shop@signup.example"},
                    {"seq": 4, "kind": "question", "from": STEALTHBOX, "for": USER,
                     "text": "Solve the check for other@signup.example, then tell me."}]
    harness.run(typing("New password", "{login.new_password}", username="shop@signup.example"),
                typing("Confirm password", "{login.new_password}", username="other@signup.example"), reply(),
                message="I'm done, carry on", sender=USER, conversation=conversation)
    assert harness.did()[0].endswith("saved in Stealthbox)")
    assert harness.logins.get("localhost")[0] == "shop@signup.example"
    # The address only in what Stealthbox said is not a person's.
    assert "refused: no message gives 'other@signup.example'" in harness.did()[1]


def test_a_text_field_labelled_password_takes_a_new_password_but_never_a_saved_one(harness):
    page = harness.open("/signup/")
    harness.run(typing("Password", "{login.new_password}", username="shop@signup.example"),
                lambda request: page.fill("#labelled", "") or at(hint(request, label="Password"), "type",
                                                                    text="{login.password}"),
                reply(), message="Sign up with shop@signup.example")
    assert "into a field labelled password that is not masked" in harness.did()[0]
    assert harness.did()[1] == "type {login.password} refused: the password goes only into a password field"
    assert page.input_value("#labelled") == ""


def test_a_saved_password_never_goes_unmasked_even_through_new_password(harness):
    harness.logins.save("localhost", USERNAME, PASSWORD)
    page = harness.open("/signup/")
    harness.run(typing("Password", "{login.new_password}", username=USERNAME), reply(),
                message=f"Sign in as {USERNAME}")
    assert "refused: a login for owner@example.com was saved before this message" in harness.did()[0]
    assert page.input_value("#labelled") == ""


def test_a_password_field_in_a_shadow_root_is_found(harness):
    page = harness.open("/signup/")
    harness.run(typing("Shadow password", "{login.new_password}", username="shop@signup.example"), reply(),
                message="Sign up with shop@signup.example")
    assert harness.did()[0].endswith("saved in Stealthbox)")
    assert page.locator("#shadow-password").input_value() == harness.logins.get("localhost")[1]


def test_a_new_login_on_a_subdomain_is_saved_under_the_site_the_run_opened(harness, sites):
    page = harness.open("/shop/")
    harness.run({"action": "open", "text": f"http://shop.localhost:{sites.port}/"},
                {"action": "goto", "text": f"http://shop.localhost:{sites.port}/signup/"},
                lambda request: page.goto(f"http://identity.shop.localhost:{sites.port}/signup/")
                and typing("New password", "{login.new_password}", username="shop@signup.example")(request),
                reply(), message="Sign up with shop@signup.example")
    assert harness.did()[2].endswith("on shop.localhost, saved in Stealthbox)")
    assert harness.logins.get("shop.localhost")[0] == "shop@signup.example"


def test_a_field_stealthbox_typed_a_saved_value_into_never_shows_it_on_a_click(harness):
    harness.logins.save("localhost", USERNAME, PASSWORD)
    harness.open("/signin/")
    clicking = lambda label: lambda request: click(hint(request, label=label))  # noqa: E731
    outcome = harness.run(typing("Email", "{login.username}"), clicking("Email"), reply("Typed."))
    assert harness.did()[1] == ("click (%d,%d): a text field holding what Stealthbox typed from a saved login "
                                "(not shown) has focus; `type` replaces what it holds" % (harness.steps[1].x, harness.steps[1].y))
    assert USERNAME not in everything_recorded(harness, outcome)


def test_a_new_password_typed_into_a_field_labelled_password_never_shows_on_a_click(harness):
    page = harness.open("/signup/")
    outcome = harness.run(typing("Password", "{login.new_password}", username="shop@signup.example"),
                          lambda request: click(hint(request, label="Password")), reply(),
                          message="Sign up with shop@signup.example")
    password = harness.logins.get("localhost")[1]
    assert page.input_value("#labelled") == password
    assert "not shown" in harness.did()[1] and password not in everything_recorded(harness, outcome)
