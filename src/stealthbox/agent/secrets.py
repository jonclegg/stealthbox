"""Saved logins in a run: the model writes placeholders, Stealthbox types the values.

The model never sees a password. It types {login.username} and {login.password}, and
Stealthbox types the login the user saved for the site; the step log keeps the
placeholder. Anything headed for a password field becomes the saved password, or, with
none saved, a hand-off asking the user to save one. For a new account the model types
{login.new_password} with the address it signs up with, and Stealthbox makes a strong
password, saves the login, and types it.
"""

from __future__ import annotations

import dataclasses
import re
from typing import TYPE_CHECKING

from stealthbox.agent import input
from stealthbox.agent.page import describe_field, element_at, focused_element, focused_field, page_url, site_of
from stealthbox.logins import LoginSaved
from stealthbox.tasks.log import CALLER, USER

if TYPE_CHECKING:  # the run's state is defined with the actions, which call in here
    from stealthbox.agent.actions import Decision, Run

LOGIN_USERNAME = "{login.username}"
LOGIN_PASSWORD = "{login.password}"
LOGIN_NEW_PASSWORD = "{login.new_password}"
# A username a person gave is one of these, whole: an email address, a handle, a word. The
# dots and @ inside keep united.com one token, so "united" is not in it.
USERNAME_TOKEN = re.compile(r"[\w.@+-]+")


def types_into_password(run: Run, decision: Decision) -> bool:
    """Whether a `type` would land in a password field: the one at x,y or the focused one,
    through open shadow roots (a shop's sign-up modal lives in one, 16.11.2026) and in frames,
    cross-origin ones too."""
    elements = [focused_element(run.page)]
    if decision.x is not None and decision.y is not None:
        elements.insert(0, element_at(run.page, decision.x, decision.y))
    return any(element is not None and describe_field(element)["password"] for element in elements)


def settle(run: Run, decision: Decision) -> Decision:
    """A `type` that signs in, settled before it runs: into a password field goes the saved
    password, whatever the model wrote; with no login saved, the run asks the user to save one."""
    if decision.action != "type":
        return decision
    if decision.text == LOGIN_NEW_PASSWORD:
        return _settle_new_password(run, decision)
    into_password = types_into_password(run, decision)
    if not into_password and decision.text not in (LOGIN_USERNAME, LOGIN_PASSWORD):
        return decision
    url = page_url(run.page)
    site = site_of(url) or url
    if run.job.logins.site_for(url) is None:
        text = (f"No login for {site} is saved in Stealthbox. Save it at {run.job.login_link(site)} "
                f"(Stealthbox signs in with it; I never see it), then tell me to carry on.")
        return dataclasses.replace(decision, action="reply", status="needs_user", text=text,
                                   reason="a sign-in, and no login is saved for the site")
    if into_password:
        return dataclasses.replace(decision, text=LOGIN_PASSWORD)
    return decision


def type_text(run: Run, text: str, username: str | None) -> str:
    """Type `text` into the focused field, a placeholder's value in its place; the log line,
    which never holds a secret."""
    if text == LOGIN_NEW_PASSWORD:
        return _type_new_password(run, username)
    if text in (LOGIN_USERNAME, LOGIN_PASSWORD):
        return _type_login(run, text)
    run.send(input.typing(text))
    return f"type {text!r}"


def _type_login(run: Run, placeholder: str) -> str:
    url = page_url(run.page)
    site = run.job.logins.site_for(url)
    login = run.job.logins.get(site) if site else None
    if login is None:
        return f"type {placeholder} not done: no login is saved for {site_of(url)}"
    focused = focused_field(run.page)
    # A field the page merely labels a password never gets a saved one: it shows on screen.
    if placeholder == LOGIN_PASSWORD and (focused is None or not focused[1]["password"]):
        return f"type {placeholder} refused: the password goes only into a password field"
    value = login[0] if placeholder == LOGIN_USERNAME else login[1]
    run.typed_secrets.append(value)
    run.send(input.typing(value))
    return f"type {placeholder} (the {site} login saved in Stealthbox)"


def named_in(messages: list[str], username: str, shortest: int) -> bool:
    """Whether one of `messages` gives `username` whole, as a token of its own, and it is long
    enough to be one (`shortest`, Config.username_min_length): "a" or "den" is in nearly every
    message."""
    if len(username) < shortest:
        return False
    wanted = username.lower()
    return any(token.strip(".").lower() == wanted for message in messages for token in USERNAME_TOKEN.findall(message))


def _asked_by_a_person(run: Run, username: str) -> bool:
    """Whether a message from the caller or the user names `username`: this message or an
    earlier one, so "I'm done, carry on" after a hand-off continues the sign-up the first
    message asked for. What Stealthbox said, or a page, does not count."""
    messages = [run.job.message] + [entry["text"] for entry in run.job.conversation
                                    if entry["kind"] == "message" and entry["from"] in (CALLER, USER)]
    return named_in(messages, username, run.job.config.username_min_length)


def _new_login_site(run: Run, url: str) -> str:
    """The site a new account's login is saved under: the one a sign-in there would look up (a
    saved google.com covers accounts.google.com), else the site the run opened when the form is
    on a subdomain of it (a login saved as identity.shop.example was not found by a sign-in that
    starts on shop.example, 16.11.2026), else the page's own site."""
    logins = run.job.logins
    saved = logins.site_for(url)
    if saved:
        return saved
    site = site_of(url)
    if run.entered and site.endswith("." + run.entered):
        return run.entered
    return site


def _settle_new_password(run: Run, decision: Decision) -> Decision:
    """A new account a person asked for, where a login for another account is saved, goes to
    the user: making it would put a new password in front of theirs. One nobody asked for is
    refused when it is typed."""
    username = (decision.username or "").strip()
    if not username or not _asked_by_a_person(run, username):
        return decision
    site = _new_login_site(run, page_url(run.page))
    saved = run.job.logins.get(site)
    if saved is None or saved[0] == username:
        return decision
    text = (f"A login for another account on {site} is already saved in Stealthbox, so I did not make a new "
            f"account there. To make one anyway, forget the saved login (Settings in the console, or "
            f"`stealthbox forget-login {site}`) and tell me to carry on; otherwise tell me to sign in with it.")
    return dataclasses.replace(decision, action="reply", status="needs_user", text=text,
                               reason="a new account, and a login for another account is saved for the site")


def _type_new_password(run: Run, username: str | None) -> str:
    """Type a new account's password into the focused password field, saved under the site a
    sign-in there would look up (a saved google.com covers accounts.google.com)."""
    if not username or not username.strip():
        return f"type {LOGIN_NEW_PASSWORD} not done: give `username`, the email or username this account is made with"
    username = username.strip()
    if not _asked_by_a_person(run, username):
        # Without that, a page could talk the model into replacing a real saved login (the
        # user's own) with a new one.
        return (f"type {LOGIN_NEW_PASSWORD} refused: no message gives {username!r}; make an account only "
                f"with an address you were given")
    focused = focused_field(run.page)
    kind = None if focused is None else "password" if focused[1]["password"] else \
        "labelled" if focused[1]["labelledPassword"] else None
    if kind is None:
        return f"type {LOGIN_NEW_PASSWORD} refused: the password goes only into a password field"
    logins = run.job.logins
    site = _new_login_site(run, page_url(run.page))
    key = (site, username)
    saved = logins.get(site)
    if kind == "labelled" and saved and saved[0] == username and key not in run.new_passwords:
        # An unmasked field takes only a password this message made: one saved before may be
        # the user's own, and it would show on screen.
        return (f"type {LOGIN_NEW_PASSWORD} refused: a login for {username} was saved before this "
                f"message, and this field is not masked")
    try:
        password, made = logins.new_password(site, username)
    except LoginSaved as error:
        return f"type {LOGIN_NEW_PASSWORD} refused: {error}; ask the user"
    if made:
        run.new_passwords.add(key)
    run.typed_secrets.append(password)
    run.send(input.typing(password))
    shown = " into a field labelled password that is not masked" if kind == "labelled" else ""
    return f"type {LOGIN_NEW_PASSWORD}{shown} (a new password for {username} on {site}, saved in Stealthbox)"
