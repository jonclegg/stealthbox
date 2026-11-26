"""The bot drives, Stealthbox gets it unstuck: a bot driving its own browser over CDP asks
with `stealthbox chat --browser`, and the run works in that browser's front page, where the
bot left it, and leaves it open where it stopped for the bot to carry on in."""

from __future__ import annotations

import json
import time
import urllib.request

import pytest

from tests.stack.conftest import nonce


def target_of(page) -> str:
    return page.context.new_cdp_session(page).send("Target.getTargetInfo")["targetInfo"]["targetId"]


@pytest.fixture
def driven(stack, sites, playwright):
    """A browser of the bot's, its front page driven to the dialogs page: (the browser, the page)."""
    browser = stack.open()
    connection = playwright.chromium.connect_over_cdp(browser["cdp"])
    page = connection.contexts[0].pages[0]
    page.goto(sites.base + "/dialogs/")
    page.target = target_of(page)
    yield browser, page
    connection.close()


def test_the_run_works_in_the_bots_front_page_and_leaves_it_open_where_it_stopped(stack, sites, driven):
    browser, page = driven
    result = stack.client("chat", "--browser", browser["id"], "--task", "help-one", "--message-id", "help-one-m1",
                          f"help {nonce()}", "--wait", "60")
    assert result.code == 0, result.out + result.err + stack.logs()[-3000:]
    task = result.json["task"]
    assert task["browser"] == browser["id"] and task["result"]["outcome"] == "done"
    assert task["result"]["text"] == (f"Showed the notice. Your page {page.target} is open at {sites.base}/dialogs/, "
                                      f"where Stealthbox left it: carry on in it.")
    assert result.json["next"].startswith(f"Your browser {browser['id']} is yours again")
    assert stack.box.opened == [(browser["id"], {})], "no other browser"
    assert not page.is_closed() and page.url == sites.base + "/dialogs/"
    assert page.inner_text("#result") == "Notice seen", "the click landed in the bot's own page"
    assert stack.box.browsers[browser["id"]].awake[-2:] == [True, False]


def test_a_page_closed_under_the_run_ends_it_saying_so(stack, driven, tmp_path):
    browser, page = driven
    release = tmp_path / "release"
    first = stack.client("chat", "--browser", browser["id"], "--task", "help-two",
                         f"help-until {release} {nonce()}", "--wait", "0")
    assert first.code == 0 and "send it no input" in first.json["next"], first.out
    stack.wait_for("help-two", lambda task: task["steps"] >= 1)
    page.close()
    task = stack.wait_for("help-two", lambda task: task["state"] == "stopped", seconds=30)
    assert (task["result"]["outcome"], task["result"]["why"]) == ("failed", "browser")
    assert task["result"]["text"].startswith("Your page was closed"), task["result"]["text"]
    assert browser["id"] in stack.box.open_keys(), "the bot's browser stays"


def test_the_help_lets_go_of_the_bots_browser_and_its_downloads(stack, sites, driven):
    """It leaves the bot's downloads as Chrome has them, and is gone from the browser once
    done, with the bot's other pages open beside it."""
    browser, page = driven
    others = [page.context.new_page() for _ in range(2)]
    for other in others:
        other.goto(sites.base + "/shop/")
    page.bring_to_front()
    box_browser = stack.box.browsers[browser["id"]]
    connected_before = box_browser.connections
    commands_before = len(box_browser.commands)
    result = stack.client("chat", "--browser", browser["id"], f"help {nonce()}", "--wait", "60")
    assert result.code == 0, result.out + stack.logs()[-3000:]
    helpers = box_browser.commands[commands_before:]
    downloads = [command["params"] for command in helpers if command["method"] == "Browser.setDownloadBehavior"]
    assert downloads and downloads[-1] == {"behavior": "default"}, downloads
    # The box counts a socket gone a moment after its client closed it.
    deadline = time.monotonic() + 10
    while box_browser.connections != connected_before:
        assert time.monotonic() < deadline, "still connected to the bot's browser after the help"
        time.sleep(0.05)


def test_a_dialog_already_open_in_the_bots_browser_ends_the_help_saying_so(make_stack, sites, playwright):
    """Patchright's connect waits for ever while any page has a JavaScript dialog open, and only
    the client that saw it open can answer it: the help says so, and the next one can run."""
    stack = make_stack(connect_seconds=5)
    browser = stack.open()
    connection = playwright.chromium.connect_over_cdp(browser["cdp"])
    try:
        page = connection.contexts[0].pages[0]
        page.goto(sites.base + "/dialogs/")
        dialogs = []
        page.on("dialog", lambda dialog: dialogs.append(dialog))    # held open, as a bot that has not answered it yet
        page.evaluate("setTimeout(() => { confirm('Delete this draft?'); }, 0)")
        page.wait_for_timeout(500)
        assert dialogs
        result = stack.client("chat", "--browser", browser["id"], "--task", "help-five", f"help {nonce()}",
                              "--wait", "60")
        task = result.json["task"]
        assert task["state"] == "stopped", result.out + stack.logs()[-4000:]
        assert (task["result"]["outcome"], task["result"]["why"]) == ("failed", "browser"), result.out
        assert "JavaScript dialog" in task["result"]["text"] and "Nothing was done" in task["result"]["text"]
        dialogs[0].dismiss()
        again = stack.client("chat", "--browser", browser["id"], f"help {nonce()}", "--wait", "60")
        assert again.code == 0 and again.json["task"]["result"]["outcome"] == "done", again.out + stack.logs()[-3000:]
    finally:
        connection.close()


def test_a_hang_stopping_the_script_cannot_free_ends_the_help_and_leaves_the_page_open(make_stack, sites, playwright):
    stack = make_stack(watchdog_seconds=2)
    browser = stack.open()
    connection = playwright.chromium.connect_over_cdp(browser["cdp"])
    try:
        page = connection.contexts[0].pages[0]
        page.goto(sites.base + "/stuck.html")
        target = target_of(page)
        result = stack.client("chat", "--browser", browser["id"], "--task", "help-six", f"help-stuck {nonce()}",
                              "--wait", "60")
        task = result.json["task"]
        assert task["state"] == "stopped", result.out + stack.logs()[-4000:]
        assert (task["result"]["outcome"], task["result"]["why"]) == ("failed", "browser"), result.out
        assert task["result"]["text"].startswith("Your page stopped answering"), task["result"]["text"]
        with urllib.request.urlopen(f"{stack.box.url}/sessions/{browser['id']}/json/list", timeout=10) as listing:
            assert target in [entry["id"] for entry in json.load(listing)], "the bot's page was closed"
        status, _ = stack.http("PUT", "/v1/tasks/help-seven", {"message": f"help {nonce()}",
                                                                "browser": browser["id"]})
        assert status == 201, "the browser was not freed"
    finally:
        connection.close()
