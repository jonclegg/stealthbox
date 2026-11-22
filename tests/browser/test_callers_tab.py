"""A run in the caller's own tab of the main browser: the caller drove it there and is stuck.
The run works in that tab and the windows it opens, never another of the caller's tabs, never
a new one; the caller's other tabs and their dialogs stay the caller's; a tab closed under it
ends the run, saying so."""

from __future__ import annotations

from stealthbox.agent.loop import IN_CALLERS_TAB, TAB_CLOSED
from stealthbox.agent.page import Watcher, target_id
from stealthbox.agent.types import DONE, FAILED
from stealthbox.tasks.log import BROWSER
from tests.support.scripted_model import click, hint, reply, url_of


def in_the_callers_tab(harness):
    """The harness's page as the caller's tab: the watcher a task in that tab has, and its id."""
    tab = target_id(harness.page)
    harness.watcher = Watcher(tab)
    return tab


def test_the_model_is_told_it_works_in_the_callers_tab(harness):
    harness.open("/shop/")
    tab = in_the_callers_tab(harness)
    outcome = harness.run(reply("Done."), tab=tab)
    assert outcome.kind == DONE and IN_CALLERS_TAB in harness.requests[0].text


def test_the_callers_tab_closed_mid_run_ends_it_and_no_other_tab_is_taken(harness, context, sites):
    other = context.new_page()
    other.goto(sites.base + "/shop/cart.html")
    harness.open("/shop/")
    tab = in_the_callers_tab(harness)

    def close_it(request):
        harness.page.close()
        return {"action": "wait"}
    outcome = harness.run(close_it, tab=tab)
    assert (outcome.kind, outcome.why, outcome.text) == (FAILED, BROWSER, TAB_CLOSED)
    assert len(harness.requests) == 1 and [page.url for page in context.pages] == [sites.base + "/shop/cart.html"]


def test_a_window_the_callers_tab_opens_is_followed_and_left_when_it_closes(harness, sites):
    page = harness.open("/newtab/")
    tab = in_the_callers_tab(harness)

    def until_it_opens(request):
        page.wait_for_event("popup", timeout=5000)
        return {"action": "wait"}
    outcome = harness.run(lambda request: click(hint(request, text="Open the player")), until_it_opens,
                          lambda request: click(hint(request, text="Close the player")), reply(), tab=tab)
    assert outcome.kind == DONE
    assert harness.did()[3] == f"(the window closed; back on {sites.base}/newtab/) reply (done)"


def test_a_dialog_in_the_callers_window_is_answered_and_one_in_another_tab_is_left_alone(harness, context, sites):
    other = context.new_page()
    other.goto(sites.base + "/dialogs/")
    harness.open("/dialogs/")
    harness.page.bring_to_front()
    tab = in_the_callers_tab(harness)
    seen = []
    other.on("dialog", lambda dialog: seen.append(dialog.message))

    def a_dialog_in_the_other_tab(request):
        other.evaluate("setTimeout(() => { window.answer = confirm('Leave this page?'); }, 0)")
        return click(hint(request, text="Show a notice"))
    outcome = harness.run(a_dialog_in_the_other_tab, reply(), tab=tab)
    assert outcome.kind == DONE
    assert harness.did()[0].endswith("; the page showed an alert: 'Your session ends in 5 minutes'; Stealthbox "
                                     "closed it")
    assert "Leave this page?" not in " ".join(harness.did()) and seen == ["Leave this page?"]
    assert url_of(harness.requests[1]).endswith("/dialogs/")
