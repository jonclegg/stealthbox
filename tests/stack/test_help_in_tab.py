"""The bot drives, Stealthbox gets it unstuck: a bot driving the main browser over CDP hands
its tab to Stealthbox's agent with `stealthbox chat --tab`, and the run works in that very
tab of the main browser, opens no browser of its own, and leaves the tab open where it
stopped for the bot to carry on in."""

from __future__ import annotations

import asyncio
import concurrent.futures

import json
import urllib.request

import aiohttp
import pytest

from tests.stack.conftest import nonce


def target_of(page) -> str:
    return page.context.new_cdp_session(page).send("Target.getTargetInfo")["targetInfo"]["targetId"]


@pytest.fixture
def caller(stack, playwright):
    """The test as the calling bot: connected to the main browser over CDP."""
    browser = playwright.chromium.connect_over_cdp(stack.box.url)
    yield browser
    browser.close()


@pytest.fixture
def callers_tab(caller, sites):
    """A tab of the main browser that the calling bot opened and drove to a page; with its
    target id as `tab.target`."""
    page = caller.contexts[0].new_page()
    page.goto(sites.base + "/dialogs/")
    page.target = target_of(page)
    return page


def test_the_run_works_in_the_callers_tab_and_leaves_it_open_where_it_stopped(stack, sites, callers_tab):
    result = stack.client("chat", "--tab", callers_tab.target, "--task", "help-one", "--message-id", "help-one-m1",
                          f"help {nonce()}", "--wait", "60")
    assert result.code == 0, result.out + result.err + stack.logs()[-3000:]
    task = result.json["task"]
    assert task["tab"] == callers_tab.target and task["result"]["outcome"] == "done"
    assert task["result"]["text"] == (f"Showed the notice. Your tab {callers_tab.target} is open at "
                                      f"{sites.base}/dialogs/, where Stealthbox left it: carry on in it.")
    assert result.json["next"].startswith(f"Your tab {callers_tab.target} is yours again")
    assert stack.box.opened == [] and stack.box.open_keys() == [], "no browser of its own"
    assert not callers_tab.is_closed() and callers_tab.url == sites.base + "/dialogs/"
    assert callers_tab.inner_text("#result") == "Notice seen", "the click landed in the caller's own tab"
    assert stack.box.browsers["main"].awake[-2:] == [True, False]


def test_one_run_per_tab_and_a_closed_tab_ends_the_run_saying_so(stack, callers_tab, tmp_path):
    release = tmp_path / "release"
    first = stack.client("chat", "--tab", callers_tab.target, "--task", "help-two",
                         f"help-until {release} {nonce()}", "--wait", "0")
    assert first.code == 0 and "send no input to any tab of the main browser" in first.json["next"], first.out
    second = stack.client("chat", "--tab", callers_tab.target, f"help {nonce()}", "--wait", "0")
    assert second.code == 1 and "task help-two is already working in tab" in second.json["error"], second.out
    stack.wait_for("help-two", lambda task: task["steps"] >= 1)

    device = stack.device()
    status, probe = stack.http("GET", "/viewer/help-two", headers=device)
    assert (status, probe) == (200, {"browser_open": True}), stack.logs()[-3000:]

    async def view() -> bytes:
        async with aiohttp.ClientSession() as http:
            async with http.ws_connect(f"{stack.url}/viewer/help-two", headers=device,
                                       protocols=("binary",)) as socket:
                return (await socket.receive(timeout=10)).data
    with concurrent.futures.ThreadPoolExecutor(1) as thread:
        assert thread.submit(asyncio.run, view()).result(30) == b"RFB 003.008\n", "the main browser's screen"

    callers_tab.close()
    task = stack.wait_for("help-two", lambda task: task["state"] == "stopped", seconds=30)
    assert (task["result"]["outcome"], task["result"]["why"]) == ("failed", "browser")
    assert task["result"]["text"].startswith("Your tab was closed"), task["result"]["text"]
    assert stack.box.opened == [] and stack.box.browsers["main"].running


def test_the_help_touches_only_the_callers_tab_and_lets_go_of_the_main_browser(stack, sites, caller, callers_tab):
    """It leaves the caller's downloads as Chrome has them, and is gone from the main browser
    once done, with the caller's other tabs open beside it."""
    others = [caller.contexts[0].new_page() for _ in range(3)]
    for page in others:
        page.goto(sites.base + "/shop/")
    main = stack.box.browsers["main"]
    connected_before = main.connections
    commands_before = len(main.commands)
    result = stack.client("chat", "--tab", callers_tab.target, f"help {nonce()}", "--wait", "60")
    assert result.code == 0, result.out + stack.logs()[-3000:]
    helpers = main.commands[commands_before:]
    downloads = [command["params"] for command in helpers if command["method"] == "Browser.setDownloadBehavior"]
    assert downloads and downloads[-1] == {"behavior": "default"}, downloads
    assert main.connections == connected_before, "still connected to the main browser after the help"


def test_one_task_in_a_tab_works_in_the_main_browser_at_a_time(stack, sites, caller, callers_tab, tmp_path):
    other = caller.contexts[0].new_page()
    other.goto(sites.base + "/dialogs/")
    release = tmp_path / "release"
    first = stack.client("chat", "--tab", callers_tab.target, "--task", "help-three",
                         f"help-until {release} {nonce()}", "--wait", "0")
    assert first.code == 0 and "send no input to any tab of the main browser" in first.json["next"], first.out
    second = stack.client("chat", "--tab", target_of(other), f"help {nonce()}", "--wait", "0")
    assert second.code == 1, second.out
    assert second.json["error"].startswith(f"task help-three is working in the main browser, in tab "
                                           f"{callers_tab.target}"), second.json["error"]
    release.touch()
    stack.wait_for("help-three", lambda task: task["state"] == "stopped")
    third = stack.client("chat", "--tab", target_of(other), f"help {nonce()}", "--wait", "60")
    assert third.code == 0, third.out


def test_a_dialog_already_open_in_the_main_browser_ends_the_help_saying_so_and_frees_the_slot(make_stack, sites,
                                                                                               playwright):
    """Patchright's connect waits for ever while any tab has a JavaScript dialog open, and only
    the client that saw it open can answer it: the help says so, and the next one can run."""
    stack = make_stack(connect_seconds=5)
    caller = playwright.chromium.connect_over_cdp(stack.box.url)
    try:
        page = caller.contexts[0].new_page()
        page.goto(sites.base + "/dialogs/")
        tab = target_of(page)
        dialogs = []
        page.on("dialog", lambda dialog: dialogs.append(dialog))    # held open, as a bot that has not answered it yet
        page.evaluate("setTimeout(() => { confirm('Delete this draft?'); }, 0)")
        page.wait_for_timeout(500)
        assert dialogs
        result = stack.client("chat", "--tab", tab, "--task", "help-five", f"help {nonce()}",
                              "--wait", "60")
        task = result.json["task"]
        assert task["state"] == "stopped", result.out + stack.logs()[-4000:]
        assert (task["result"]["outcome"], task["result"]["why"]) == ("failed", "browser"), result.out
        assert "JavaScript dialog" in task["result"]["text"] and "Nothing was done" in task["result"]["text"]
        dialogs[0].dismiss()
        again = stack.client("chat", "--tab", tab, f"help {nonce()}", "--wait", "60")
        assert again.code == 0 and again.json["task"]["result"]["outcome"] == "done", again.out + stack.logs()[-3000:]
    finally:
        caller.close()


def test_a_hang_stopping_the_script_cannot_free_ends_the_help_and_leaves_the_tab_open(make_stack, sites, playwright):
    stack = make_stack(watchdog_seconds=2)
    caller = playwright.chromium.connect_over_cdp(stack.box.url)
    try:
        page = caller.contexts[0].new_page()
        page.goto(sites.base + "/stuck.html")
        tab = target_of(page)
        result = stack.client("chat", "--tab", tab, "--task", "help-six", f"help-stuck {nonce()}",
                              "--wait", "60")
        task = result.json["task"]
        assert task["state"] == "stopped", result.out + stack.logs()[-4000:]
        assert (task["result"]["outcome"], task["result"]["why"]) == ("failed", "browser"), result.out
        assert task["result"]["text"].startswith("The page in your tab stopped answering"), task["result"]["text"]
        with urllib.request.urlopen(f"{stack.box.url}/json/list", timeout=10) as listing:
            assert tab in [target["id"] for target in json.load(listing)], "the caller's tab was closed"
        other = caller.contexts[0].new_page()
        other.goto(sites.base + "/dialogs/")
        status, _ = stack.http("PUT", "/v1/tasks/help-seven", {"message": f"help {nonce()}", "tab": target_of(other)})
        assert status == 201, "the slot was not freed"
    finally:
        caller.close()
