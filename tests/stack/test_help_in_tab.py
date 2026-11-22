"""The bot drives, Stealthbox gets it unstuck: a bot driving the main browser over CDP hands
its tab to Stealthbox's agent with `stealthbox chat --tab`, and the run works in that very
tab of the main browser, opens no browser of its own, and leaves the tab open where it
stopped for the bot to carry on in."""

from __future__ import annotations

import asyncio
import concurrent.futures

import aiohttp
import pytest

from tests.stack.conftest import nonce


@pytest.fixture
def callers_tab(stack, sites, playwright):
    """A tab of the main browser that the test, as the calling bot, opened and drove to a page;
    with its target id as `tab.target`."""
    browser = playwright.chromium.connect_over_cdp(stack.box.url)
    page = browser.contexts[0].new_page()
    page.goto(sites.base + "/dialogs/")
    page.target = page.context.new_cdp_session(page).send("Target.getTargetInfo")["targetInfo"]["targetId"]
    yield page
    browser.close()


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
    assert first.code == 0 and "Do not touch your tab" in first.json["next"], first.out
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
