"""A help run in the caller's own page, in the caller's browser: the caller drove it there and
is stuck. The run works in that page and the windows it opens, never another of the caller's
pages, never a new one; the caller's other pages and their dialogs stay the caller's; a page
closed under it ends the run, saying so."""

from __future__ import annotations

from stealthbox.agent.loop import IN_CALLERS_PAGE, PAGE_CLOSED, PAGE_HUNG
from stealthbox.agent.prompt import DIALOG_QUESTION
from stealthbox.agent.page import Watcher, target_id
from stealthbox.agent.types import DONE, FAILED
from stealthbox.tasks.log import BROWSER
from tests.support.scripted_model import click, hint, reply, url_of


def in_the_callers_tab(harness):
    """The harness's page as the caller's page: the watcher a help run in it has, and its id."""
    tab = target_id(harness.page)
    harness.watcher = Watcher(tab)
    # Watching from the connect on, as the pool's browser does: a dialog nobody listens for is dismissed.
    harness.watcher.watch(harness.page.context)
    return tab


def test_the_model_is_told_it_works_in_the_callers_tab(harness):
    harness.open("/shop/")
    tab = in_the_callers_tab(harness)
    outcome = harness.run(reply("Done."), callers_page=tab)
    assert outcome.kind == DONE and IN_CALLERS_PAGE in harness.requests[0].text


def test_the_callers_tab_closed_mid_run_ends_it_and_no_other_tab_is_taken(harness, context, sites):
    other = context.new_page()
    other.goto(sites.base + "/shop/cart.html")
    harness.open("/shop/")
    tab = in_the_callers_tab(harness)

    def close_it(request):
        harness.page.close()
        return {"action": "wait"}
    outcome = harness.run(close_it, callers_page=tab)
    assert (outcome.kind, outcome.why, outcome.text) == (FAILED, BROWSER, PAGE_CLOSED)
    assert len(harness.requests) == 1 and [page.url for page in context.pages] == [sites.base + "/shop/cart.html"]


def test_a_window_the_callers_tab_opens_is_followed_and_left_when_it_closes(harness, sites):
    page = harness.open("/newtab/")
    tab = in_the_callers_tab(harness)

    def until_it_opens(request):
        page.wait_for_event("popup", timeout=5000)
        return {"action": "wait"}
    outcome = harness.run(lambda request: click(hint(request, text="Open the player")), until_it_opens,
                          lambda request: click(hint(request, text="Close the player")), reply(), callers_page=tab)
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
    outcome = harness.run(a_dialog_in_the_other_tab, reply(), callers_page=tab)
    assert outcome.kind == DONE
    assert harness.did()[0].endswith("; the page showed an alert: 'Your session ends in 5 minutes'; Stealthbox "
                                     "closed it")
    assert "Leave this page?" not in " ".join(harness.did()) and seen == ["Leave this page?"]
    assert url_of(harness.requests[1]).endswith("/dialogs/")


def test_a_hung_page_in_the_callers_tab_ends_the_run_and_the_tab_stays_open(harness):
    harness.open("/hang.html")
    tab = in_the_callers_tab(harness)
    outcome = harness.run(lambda request: click(hint(request, text="Load more")), {"action": "wait"}, reply(),
                          callers_page=tab, watchdog_seconds=2)
    assert (outcome.kind, outcome.why) == (FAILED, BROWSER)
    assert outcome.text == PAGE_HUNG.format(seconds=2)
    assert not harness.page.is_closed() and harness.page.evaluate("1 + 1") == 2, "stopped, not closed"


def test_a_dialog_open_in_the_callers_tab_is_shown_to_the_model_and_answered_as_it_says(harness):
    """It may be the very thing the caller is stuck on: never dismissed unasked."""
    page = harness.open("/dialogs/")
    tab = in_the_callers_tab(harness)
    page.evaluate("setTimeout(() => { document.getElementById('result').textContent = "
                  "confirm('Delete this draft?') ? 'Draft deleted' : 'Draft kept'; }, 0)")
    page.wait_for_timeout(300)   # the dialog opens, and the watcher holds it for whoever acts next
    asked = []

    def answer(request):
        asked.append(request.text)
        return {"answer": "ok", "reason": "the caller wants the draft deleted"}
    outcome = harness.run(answer, reply("Deleted the draft."), callers_page=tab,
                          message="Answer the dialog so the draft is deleted")
    assert outcome.kind == DONE, outcome
    assert DIALOG_QUESTION in asked[0] and "confirm" in asked[0] and "Delete this draft?" in asked[0]
    assert page.inner_text("#result") == "Draft deleted"
    assert "you answered it OK" in harness.requests[-1].text
