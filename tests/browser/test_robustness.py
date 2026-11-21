"""What real browsing throws at a run: tabs that close or open, dialogs, downloads, pages
that never load or stop answering, a screen that cannot be read."""

from __future__ import annotations

import threading
import time

from stealthbox.agent.loop import work
from stealthbox.agent.types import ASK_USER, CANCELLED, DONE, FAILED, SurfaceError
from stealthbox.tasks.log import BROWSER
from tests.support.person import Person
from tests.support.scripted_model import click, hint, reply, url_of


def test_a_tab_closed_mid_run_is_replaced_by_the_sites_other_tab(harness, context, sites):
    other = context.new_page()
    other.goto(sites.base + "/shop/cart.html")
    harness.open("/shop/")

    def close_it(request):
        harness.page.close()
        return {"action": "wait"}
    outcome = harness.run(close_it, reply())
    assert outcome.kind == DONE
    assert url_of(harness.requests[1]).endswith("/shop/cart.html")
    assert harness.did()[1].startswith(f"(the tab was closed; now on {sites.base}/shop/cart.html)")


def test_a_tab_closed_with_no_other_is_replaced_by_a_new_one(harness):
    harness.open("/shop/")

    def close_it(request):
        harness.page.close()
        return {"action": "click", "x": 10, "y": 10}
    outcome = harness.run(close_it, reply())
    assert outcome.kind == DONE
    assert harness.did()[0].startswith("action failed:")
    assert url_of(harness.requests[1]) == "about:blank"


def test_a_link_that_opens_a_new_tab_is_followed(harness):
    harness.open("/newtab/")
    outcome = harness.run(lambda request: click(hint(request, text="Open the course")), reply())
    assert outcome.kind == DONE
    assert harness.did()[0].endswith("opened a new tab")
    assert url_of(harness.requests[1]).endswith("/newtab/opened.html")


def test_a_window_opened_later_is_followed_and_left_when_it_closes(harness, sites):
    page = harness.open("/newtab/")

    def until_it_opens(request):
        page.wait_for_event("popup", timeout=5000)
        return {"action": "wait"}
    outcome = harness.run(lambda request: click(hint(request, text="Open the player")), until_it_opens,
                          lambda request: click(hint(request, text="Close the player")), reply())
    assert outcome.kind == DONE
    assert harness.did()[2] == (f"(followed the window the page opened: {sites.base}/newtab/player.html) "
                                f"click (88,100) closed the window")
    assert harness.did()[3] == f"(the window closed; back on {sites.base}/newtab/) reply (done)"


def test_alerts_confirms_and_prompts_are_answered_and_told(harness):
    page = harness.open("/dialogs/")
    outcome = harness.run(lambda request: click(hint(request, text="Show a notice")),
                          lambda request: click(hint(request, text="Delete the draft")),
                          lambda request: click(hint(request, text="Name the list")), reply())
    assert outcome.kind == DONE
    assert harness.did()[0].endswith("; the page showed an alert: 'Your session ends in 5 minutes'; Stealthbox closed it")
    assert harness.did()[1].endswith("; the page asked 'Delete this draft?' in a confirm dialog; Stealthbox answered OK")
    assert harness.did()[2].endswith("; the page asked 'Name for the list?' in a prompt dialog; Stealthbox answered "
                                     "with its suggested text 'Groceries'")
    assert page.inner_text("#result") == "List named Groceries"
    assert "the page asked 'Delete this draft?'" in harness.requests[2].text


def test_a_dialog_that_opens_while_the_user_has_taken_over_is_theirs_to_answer(harness):
    """The person in the console answers it; the agent, given the browser back, does not."""
    page = harness.open("/dialogs/")
    answered = []

    def take_over_as_it_clicks(request):
        harness.controls.paused = True

        def answer():
            # The click comes some time after the model's answer (a second on a slow Linux runner), so the
            # person answers once the dialog is there, never on a clock.
            deadline = time.monotonic() + 20
            while not person.dialog_open() and time.monotonic() < deadline:
                time.sleep(0.05)
            answered.append(person.answer_dialog(accept=False))
            harness.controls.paused = False
        threading.Thread(target=answer).start()
        return click(hint(request, text="Delete the draft"))
    with Person(harness.browser.cdp_url, "/dialogs/") as person:
        outcome = harness.run(take_over_as_it_clicks, reply())
    assert outcome.kind == DONE
    assert answered and "error" not in answered[0], "the dialog was answered before the person could"
    assert page.inner_text("#result") == "Draft kept"
    assert "Stealthbox answered OK" not in " ".join(harness.did())


PAY = "setTimeout(() => { window.answer = confirm('Pay $480?'); }, 50); 1"
DISMISSED = "'Pay $480?', was dismissed"


def test_a_confirm_opened_during_a_takeover_is_dismissed_at_hand_back_and_told(harness):
    """It opened while the person had the browser: the agent never says OK to it."""
    harness.open("/dialogs/")
    seen = {}

    def take_over(request):
        harness.controls.paused = True

        def person_acts():
            person.value(PAY)
            time.sleep(1.5)
            seen["open while paused"] = person.dialog_open()
            harness.controls.paused = False
        threading.Thread(target=person_acts).start()
        return {"action": "wait"}

    def look(request):
        seen["prompt"] = request.text
        return reply()
    with Person(harness.browser.cdp_url, "/dialogs/") as person:
        outcome = harness.run(take_over, look)
        assert person.value("window.answer") is False
    assert outcome.kind == DONE
    assert seen["open while paused"], "the dialog was answered while the person had the browser"
    assert DISMISSED in seen["prompt"]
    assert "answered OK" not in " ".join(harness.did())


def test_a_confirm_opened_while_the_task_waits_on_the_user_is_dismissed_when_the_next_run_starts(harness):
    harness.open("/dialogs/")
    outcome = harness.run(reply("Please pay in the console.", "needs_user"))
    assert outcome.kind == ASK_USER
    with Person(harness.browser.cdp_url, "/dialogs/") as person:
        person.value(PAY)
        time.sleep(0.3)
        # What the pool's worker does while its browser is idle: a round trip, which hands
        # it the dialog's event.
        harness.browser.new_browser_cdp_session().detach()
        assert person.dialog_open(), "the dialog was answered while the task waited on the user"
        seen = []
        outcome = harness.run(lambda request: seen.append(request.text) or reply(), message="Done, carry on")
        assert person.value("window.answer") is False
    assert outcome.kind == DONE
    assert DISMISSED in seen[0]


def test_a_run_cancelled_during_a_takeover_leaves_its_dialog_to_the_person(harness):
    harness.open("/dialogs/")
    seen = {}

    def take_over(request):
        harness.controls.paused = True

        def person_acts():
            person.value(PAY)
            time.sleep(1.0)
            harness.controls.cancelled = True
        threading.Thread(target=person_acts).start()
        return {"action": "wait"}
    with Person(harness.browser.cdp_url, "/dialogs/") as person:
        outcome = harness.run(take_over)
        assert outcome.kind == CANCELLED
        assert person.dialog_open(), "the cancelled run answered the person's dialog"
        harness.controls.paused = harness.controls.cancelled = False
        harness.run(lambda request: seen.setdefault("prompt", request.text) and reply())
        assert person.value("window.answer") is False
    assert DISMISSED in seen["prompt"]


def test_a_dialog_answered_after_a_runs_last_step_is_not_news_to_the_next_run(harness):
    page = harness.open("/dialogs/")

    def late_alert(step):
        if step.action == "reply":
            page.evaluate("() => { setTimeout(() => alert('Late notice'), 0); }")
            page.wait_for_timeout(300)
    harness.run(reply(), on_step=late_alert)
    harness.steps.clear()
    harness.run({"action": "wait"}, reply())
    assert "Late notice" not in " ".join(harness.did())
    assert "Late notice" not in harness.requests[-1].text


def test_leaving_a_page_with_unsaved_changes_is_answered_and_told(harness, sites):
    page = harness.open("/dialogs/")
    outcome = harness.run(lambda request: {"action": "type", "text": "a note", **{key: hint(request, label="A draft")[key]
                                                                                for key in "xy"}},
                          lambda request: click(hint(request, text="Go to the shop")), reply())
    assert outcome.kind == DONE
    assert "the page asked whether to leave it (changes may not be saved); Stealthbox left it" in harness.did()[1]
    assert page.url == f"{sites.base}/shop/"


def test_a_download_is_saved_to_the_files_folder_and_told(harness):
    harness.open("/download/")
    outcome = harness.run(lambda request: click(hint(request, text="Download the November report")), reply(),
                          download_start_seconds=1.0)
    assert harness.did()[0].endswith("; downloaded report.csv (25 bytes)")
    assert outcome.files == ("downloads/report.csv",)
    assert (harness.folder / "files" / "downloads" / "report.csv").read_text() == "date,total\n2026-11-20,42\n"


def test_a_page_that_never_loads_is_stopped_and_the_run_goes_on(harness, sites):
    harness.open("/shop/")
    outcome = harness.run({"action": "goto", "text": f"{sites.base}/never"}, reply(), load_seconds=1)
    assert outcome.kind == DONE
    assert harness.did() == [f"goto {sites.base}/never: the page did not load in 1 s, so Stealthbox stopped "
                             f"loading it", "reply (done)"]
    assert url_of(harness.requests[1]).endswith("/shop/")


def test_a_tab_whose_page_stops_answering_is_closed_and_replaced(harness):
    harness.open("/hang.html")
    outcome = harness.run(lambda request: click(hint(request, text="Load more")), {"action": "wait"}, reply(),
                          watchdog_seconds=2)
    assert outcome.kind == DONE
    assert any("the tab stopped answering for 2 s, so Stealthbox closed it" in did for did in harness.did())


def test_a_browser_that_is_gone_ends_the_run(harness, context):
    harness.open("/shop/")

    def close_the_browser(request):
        context.close()
        return {"action": "wait"}
    outcome = harness.run(close_the_browser)
    assert (outcome.kind, outcome.why) == (FAILED, BROWSER)
    assert outcome.text.startswith("The browser stopped answering: ")


class BlindSurface:
    """A screen that cannot be read."""

    def __init__(self, surface):
        self.surface = surface
        self.tries = 0

    def use(self, page):
        self.surface.use(page)

    def screenshot(self):
        self.tries += 1
        raise SurfaceError("the window is off the screen")

    def send(self, actions):
        return self.surface.send(actions)

    def cursor(self):
        return self.surface.cursor()


def test_a_screen_that_cannot_be_read_ends_the_run_after_its_retries(harness):
    harness.open("/shop/")
    job = harness.job(reply())
    job.surface = BlindSurface(harness.surface)
    outcome = work(job)
    assert (outcome.kind, outcome.why) == (FAILED, BROWSER)
    assert outcome.text == "I could not take a screenshot of the page."
    assert job.surface.tries == 1 + harness.config.screenshot_tries and harness.requests == []
