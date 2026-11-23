"""A sign-in is the user's: the agent never types into a password field.

A `type` that would land in one becomes a hand-off: the user signs in in the console and
tells the run to carry on. The browser profile keeps the session after that.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from stealthbox.agent.page import describe_field, element_at, focused_element, page_url, site_of

if TYPE_CHECKING:  # the run's state is defined with the actions, which call in here
    from stealthbox.agent.actions import Decision, Run


def types_into_password(run: Run, decision: Decision) -> bool:
    """Whether a `type` would land in a password field, a masked one or one the page only
    labels a password (Temu's sign-up password is type=text): the field at x,y or the focused
    one, through open shadow roots (a shop's sign-up modal lives in one, 16.11.2026) and in
    frames, cross-origin ones too."""
    elements = [focused_element(run.page)]
    if decision.x is not None and decision.y is not None:
        elements.insert(0, element_at(run.page, decision.x, decision.y))
    fields = [describe_field(element) for element in elements if element is not None]
    return any(field["password"] or field["labelledPassword"] for field in fields)


def settle(run: Run, decision: Decision) -> Decision:
    """A `type` into a password field, settled before it runs: it goes to the user instead."""
    if decision.action != "type" or not types_into_password(run, decision):
        return decision
    url = page_url(run.page)
    site = site_of(url) or url
    text = f"{site} wants a password. Sign in (or make the account) in the console, then tell me to carry on."
    return dataclasses.replace(decision, action="reply", status="needs_user", text=text,
                               reason="a password field: sign-ins are the user's")
