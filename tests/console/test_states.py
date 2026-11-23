"""Every state's label, colour, group, banner and line, in the list and on the task; the
links in a banner; a failure's reason in plain words."""

from __future__ import annotations

import time

import pytest
from patchright.sync_api import expect

from stealthbox.tasks.log import CALLER, FAILED, USER
from tests.support.console_server import LONGEST_WAIT_SECONDS

pytestmark = pytest.mark.browser

REASONS = {
    "reported": "Stealthbox said it could not do it.",
    "stuck": "Too many steps in a row changed nothing on the page.",
    "step_cap": "It took the most steps one message gets.",
    "cost_cap": "It spent the most money one message may spend.",
    "model": "The model could not be reached, or the key is wrong or out of credit.",
    "browser": "The browser stopped answering.",
    "interrupted": "Stealthbox restarted while it was working.",
    "error": "Something went wrong inside Stealthbox.",
}

# task id: (label, tone, group, banner title or None, the line under the title)
STATES = {
    "task-needs": ("Needs you", "needs", "Needs you", "Stealthbox needs you", "Waiting for you."),
    "task-working": ("Working", "active", "Working", None, 'Step 1: click (10,20) "Search"'),
    "task-paused": ("Paused", "active", "Working", "You have the browser", "Paused. You have the browser."),
    "task-agent": ("Waiting for the agent that asked", "neutral", "Working",
                   "Stealthbox asked the agent that started this task", "Waiting for the agent that asked."),
    "task-finished": ("Finished", "ok", "Earlier", None, "Finished."),
    "task-stopped": ("Stopped", "neutral", "Earlier", None, "Stopped."),
    "task-failed": ("Failed", "bad", "Earlier", None, "Failed: The browser stopped answering."),
}


def make_every_state(server):
    for task_id in STATES:
        server.create(task_id, f"The goal of {task_id}")
        server.started(task_id)
    server.step("task-working", 'click (10,20) "Search"', "The front page", "Search for it.")
    server.ask("task-needs", USER, "Sign in at https://example.com/login (or with https://example.com/sso), then "
                                   "press Done, carry on.")
    server.store.pause("task-paused")
    server.ask("task-agent", CALLER, "Which size: 10 or 12 cups?", site="shop.example")
    server.finish("task-finished", "Found it: $39.")
    server.store.stop("task-stopped", USER)
    server.pool.stop("task-stopped")
    server.finish("task-failed", "The page never loaded.", outcome=FAILED, why="browser")


def test_every_state_has_one_label_colour_group_and_banner(console, server):
    make_every_state(server)
    page = console.sign_in()
    for task_id, (label, tone, group, _, _) in STATES.items():
        row = page.locator(f'.row[href="#{task_id}"]')
        expect(row.locator(".pill")).to_have_text(label)
        expect(row.locator(".pill")).to_have_class(f"pill tone-{tone}" + (" moving" if label == "Working" else ""))
        expect(page.locator(".group", has=row).locator("h2")).to_have_text(group)
    groups = page.locator(".group:not([hidden]) h2")
    expect(groups).to_have_text(["Needs you", "Working", "Earlier"])
    console.assert_fits()

    colours = set()
    for task_id, (label, tone, _, banner, line) in STATES.items():
        console.open_task(task_id)
        expect(page.locator("#task-state")).to_have_text(label)
        expect(page.locator("#task-now")).to_have_text(line)
        if banner is None:
            expect(page.locator("#banner")).to_be_hidden()
        else:
            expect(page.locator("#banner-title")).to_have_text(banner)
            expect(page.locator("#banner")).to_have_class(f"banner tone-{tone}")
        colours.add(page.locator("#task-state").evaluate("node => getComputedStyle(node).color"))
        console.assert_fits()
    assert len(colours) == 5, colours


def test_a_banner_link_is_a_real_link_and_a_dead_one_is_called_out(console, server):
    server.create("task-links", "Pay my water bill")
    server.started("task-links")
    server.ask("task-links", USER, "Pay at https://pay.example.com/bill?id=7. Or sign in to example.com at "
                                   "http://127.0.0.1:8423/link/abc, then press Done, carry on.")
    page = console.sign_in("task-links")
    links = page.locator("#banner-text a")
    expect(links).to_have_count(2)
    expect(links.nth(0)).to_have_attribute("href", "https://pay.example.com/bill?id=7")
    expect(links.nth(1)).to_have_attribute("href", "http://127.0.0.1:8423/link/abc")
    expect(links.nth(0)).to_have_attribute("rel", "noopener")
    # The trailing full stop and comma stay text.
    expect(page.locator("#banner-text")).to_contain_text("bill?id=7. Or")
    # The console here is on 127.0.0.1 too, so the link works from here and nothing is said.
    expect(page.locator("#banner-warning")).to_be_hidden()
    console.show_conversation()
    expect(page.locator("#thread .said.asking a")).to_have_count(2)


def test_a_link_to_this_computer_is_called_out_when_the_console_is_elsewhere(elsewhere, server):
    """Opened by another name (as through a share), a link to 127.0.0.1 would be dead there."""
    server.create("task-dead-link", "Save my login")
    server.started("task-dead-link")
    server.ask("task-dead-link", USER, "Save your login at http://127.0.0.1:8423/link/abc, then press Done, carry on.")
    page = elsewhere.sign_in("task-dead-link")
    expect(page.locator("#banner-warning")).to_have_text(
        "That link opens only on the computer running Stealthbox. Run stealthbox share there for links that work "
        "on other devices.")
    elsewhere.assert_fits()


# The words are the same at every size: the desktop checks each one (the phone checks one, above).
@pytest.mark.parametrize("size", ["desktop"])
@pytest.mark.parametrize("why", list(REASONS))
def test_a_failure_says_why_in_plain_words(console, server, why):
    server.create("task-fail", "Order more coffee filters")
    server.started("task-fail")
    server.finish("task-fail", "It did not work out.", outcome=FAILED, why=why)
    page = console.sign_in("task-fail")
    expect(page.locator("#task-state")).to_have_text("Failed")
    expect(page.locator("#task-now")).to_have_text(f"Failed: {REASONS[why]}")
    console.show_conversation()
    expect(page.locator("#thread .said .meta").last).to_contain_text(f"Failed: {REASONS[why]}")


def test_the_now_line_follows_the_run(console, server):
    server.create("task-now", "Find the cheapest flight")
    page = console.sign_in("task-now")
    expect(page.locator("#task-now")).to_have_text("Waiting to start.")
    server.started("task-now")
    expect(page.locator("#task-now")).to_have_text("Starting.")
    # A step ends the long poll that is waiting: the line does not lag by the poll's wait.
    page.wait_for_event("request", lambda request: "/v1/tasks/task-now?" in request.url and "wait=25" in request.url)
    page.wait_for_timeout(100)
    written = time.monotonic()
    server.step("task-now", 'type "LIS"', "The flight search form", "The destination goes here.")
    expect(page.locator("#task-now")).to_have_text('Step 1: type "LIS"')
    assert time.monotonic() - written < LONGEST_WAIT_SECONDS / 2
    server.finish("task-now", "The cheapest is $412 on May 6.", files={"flights.csv": b"date,price\n2027-05-06,412\n"})
    expect(page.locator("#task-now")).to_have_text("Finished.")
    expect(page.locator("#task-cost")).to_have_text("Cost $0.0100")
