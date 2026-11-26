"""The whole product, driven the way a bot drives it (conftest.py says how it is put together):
a browser of the bot's own, opened, driven, helped in and closed."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

import aiohttp

from tests.stack.conftest import nonce
from tests.support.person import Person


def steps(stack, task_id: str) -> int:
    return len(stack.http("GET", f"/v1/tasks/{task_id}/steps")[1]["steps"])


def until(condition, seconds: float = 30, what: str = "the condition") -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, f"{what} did not come about in {seconds} s"
        time.sleep(0.1)


def housekeeping_ran(stack, key: str, times: int = 2) -> None:
    """Wait until the pool has read the browser's pages `times` more times (every 0.5 s here):
    a positive sign that a moment has passed in which anything due would have happened."""
    before = stack.box.json_reads.get(key, 0)
    until(lambda: stack.box.json_reads.get(key, 0) >= before + times, what="the pool's housekeeping")


def help_in(stack, browser: dict, words: str, *arguments: str, wait: str = "60"):
    """`stealthbox chat --browser`: a help run in the bot's browser."""
    return stack.client("chat", "--browser", browser["id"], words, *arguments, "--wait", wait)


def started_working(stack, browser: dict, words: str) -> str:
    """A help run that does not wait; its task id once its run has taken a step."""
    result = help_in(stack, browser, words, wait="0")
    assert result.code == 0, result.out + result.err
    task_id = result.json["task"]["id"]
    until(lambda: steps(stack, task_id) >= 2, what=f"{words!r} taking steps")
    return task_id


def box_input(stack, body: dict) -> tuple[int, dict]:
    request = urllib.request.Request(f"{stack.box.url}/input", method="POST", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            return answer.status, json.load(answer)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def first_page(stack, key: str) -> dict:
    with urllib.request.urlopen(f"{stack.box.url}/sessions/{key}/json/list", timeout=10) as listing:
        return [target for target in json.load(listing) if target["type"] == "page"][0]


# A browser of the bot's own

def test_a_bot_opens_a_browser_of_its_own_drives_it_and_closes_it(stack, sites, playwright):
    browser = stack.open()
    key = browser["id"]
    assert browser["cdp"] == f"{stack.box.url}/sessions/{key}" and browser["input"] == f"{stack.box.url}/input"
    assert stack.box.opened == [(key, {})] and stack.box.open_keys() == [key]
    driving = playwright.chromium.connect_over_cdp(browser["cdp"])
    try:
        page = driving.contexts[0].pages[0]
        page.goto(sites.base + "/shop/")
        # The pool reads its front page at each check: the console's list follows the bot.
        until(lambda: stack.browser(key)["url"] == sites.base + "/shop/", what="the front page being read")
        listed = stack.client("browsers").json["browsers"]
        assert [(item["id"], item["held"], item["helping"]) for item in listed] == [(key, False, None)]
        status, answer = box_input(stack, {"browser": key, "target": first_page(stack, key)["id"],
                                           "actions": [{"type": "move", "x": 10, "y": 10}]})
        assert status == 200 and answer["cursor"] == [0, 0]
    finally:
        driving.close()
    closed = stack.client("close", key)
    assert closed.code == 0 and closed.json == {"ok": True, "browser_id": key, "closed": True}
    assert stack.box.closed == [key] and stack.client("browsers").json["browsers"] == []


def test_the_main_browser_is_stealthboxs_own(stack):
    for path in ("/json/version", "/json/list"):
        try:
            urllib.request.urlopen(f"{stack.box.url}{path}", timeout=10)
            raise AssertionError(f"{path} answered without the API token")
        except urllib.error.HTTPError as error:
            assert error.code == 403 and "open a browser of your own" in json.load(error)["error"]


def test_two_bots_never_reach_each_others_pages(stack):
    """The X input of one bot never goes to another's page: the input names its browser."""
    mine, theirs = stack.open(), stack.open()
    their_page = first_page(stack, theirs["id"])["id"]
    status, refused = box_input(stack, {"browser": mine["id"], "target": their_page, "actions": []})
    assert status == 404 and f"has no page {their_page}" in refused["error"]
    assert stack.box.inputs == []


def test_at_the_cap_a_bot_is_told_to_close_one_of_its_own_or_wait(make_stack):
    stack = make_stack(task_browsers=2)
    stack.open()
    stack.open()
    refused = stack.client("open")
    assert refused.code == 1
    assert refused.json["error"] == ("all 2 browsers are in use: close a browser you opened yourself (stealthbox close "
                                     "<your browser's id>) or wait; there is no queue")
    assert refused.json["next"] == "stealthbox close <your browser's id>"


def test_an_unused_browser_closes_but_one_the_owner_has_does_not(make_stack):
    stack = make_stack(browser_idle_seconds=2)
    idle, held = stack.open(), stack.open()
    assert stack.client("hand-over", held["id"]).code == 0 and stack.box.browsers[held["id"]].held
    until(lambda: idle["id"] in stack.box.closed, seconds=15, what="the unused browser closing")
    housekeeping_ran(stack, held["id"], times=3)
    assert held["id"] in stack.box.open_keys(), "the owner has it"


def test_a_sign_in_made_in_one_browser_is_in_every_browser_opened_after_it(stack):
    first = stack.open()
    signed_in = help_in(stack, first, f"sign-in {nonce()}").json["task"]
    assert signed_in["result"]["text"].startswith("Signed in as amy@example.com."), stack.logs()[-3000:]
    assert stack.client("close", first["id"]).code == 0      # its cookies go back to the main browser first
    other = stack.open()
    who = help_in(stack, other, f"who {nonce()}").json["task"]
    assert who["result"]["text"].startswith("Signed in as amy@example.com"), who["result"]["text"]


# Help runs

def test_a_help_run_finishes_with_an_answer_and_a_saved_file(stack, sites):
    browser = stack.open()
    result = help_in(stack, browser, f"download {nonce()}")
    assert result.code == 0, result.err + stack.logs()[-3000:]
    task = result.json["task"]
    assert task["state"] == "stopped" and task["result"]["outcome"] == "done" and task["browser"] == browser["id"]
    page = first_page(stack, browser["id"])
    assert task["result"]["text"] == (f"The November report is saved as report.csv. Your page {page['id']} is open at "
                                      f"{sites.base}/download/, where Stealthbox left it: carry on in it.")
    assert task["result"]["files"] == ["downloads/report.csv"]
    saved = stack.data.task(task["id"]) / "files" / "downloads" / "report.csv"
    assert saved.read_text().startswith("date,total")
    # It worked while it ran, and was let rest once done.
    awake = stack.box.browsers[browser["id"]].awake
    until(lambda: awake[-2:] == [True, False], what="the box told to let the browser rest")
    assert stack.browser(browser["id"])["helping"] is None


def test_a_task_that_needs_the_owner_hands_the_browser_over_and_its_answer_takes_it_back(stack):
    """The bot runs no hand-over or take-back: asking hands the browser over, and "done, carry
    on" takes it back before the run goes on. A second question hands it over again."""
    browser = stack.open()
    result = help_in(stack, browser, f"needs-user {nonce()}")
    assert result.code == 0, result.err
    task = result.json["task"]
    assert task["state"] == "waiting" and task["waiting"]["for"] == "caller"
    assert task["waiting"]["url"] == f"{stack.url}/console#{browser['id']}"
    assert "which is handed over to them already" in result.json["next"]
    view = stack.browser(browser["id"])
    assert view["helping"] == task["id"] and view["held"] is True and stack.box.browsers[browser["id"]].held
    page = first_page(stack, browser["id"])["id"]
    status, refused = box_input(stack, {"browser": browser["id"], "target": page, "actions": []})
    assert status == 409 and f"stealthbox take-back {browser['id']}" in refused["error"]
    # The owner cannot change who has it: the console has no such route.
    device = stack.device()
    assert stack.http("POST", f"/v1/browsers/{browser['id']}/take-back", {}, headers=device)[0] == 403
    assert stack.http("POST", f"/v1/browsers/{browser['id']}/give", {}, headers=device)[0] == 404
    again = stack.client("chat", "Not yet, carry on", "--task", task["id"], "--wait", "60").json["task"]
    assert again["state"] == "waiting" and again["waiting"]["text"].startswith("Please finish signing in")
    assert stack.browser(browser["id"])["held"] is True and stack.box.browsers[browser["id"]].held
    answered = stack.client("chat", "Done, carry on", "--task", task["id"], "--wait", "60").json["task"]
    assert answered["result"]["text"].startswith("Signed in; carried on and finished."), answered["result"]
    message = [entry for entry in answered["entries"] if entry["kind"] == "message"][-1]
    question = [entry for entry in answered["entries"] if entry["kind"] == "question"][-1]
    assert message["from"] == "caller" and message["answers"] == question["seq"]
    assert not answered["paused"] and not any(entry["kind"] == "paused" for entry in answered["entries"])
    assert stack.browser(browser["id"])["held"] is False and not stack.box.browsers[browser["id"]].held
    assert box_input(stack, {"browser": browser["id"], "target": page, "actions": []})[0] == 200


def test_stopping_a_task_that_waits_on_the_owner_gives_the_browser_back_to_the_bot(stack):
    browser = stack.open()
    task = help_in(stack, browser, f"needs-user {nonce()}").json["task"]
    assert task["state"] == "waiting" and stack.browser(browser["id"])["held"] is True
    # Taken back meanwhile (as a 409 says to), the task's `next` says to hand it over again first.
    assert stack.client("take-back", browser["id"]).code == 0
    shown = stack.client("task", task["id"]).json
    assert shown["task"]["browser_held"] is False
    assert f"run `stealthbox hand-over {browser['id']}` first" in shown["next"]
    assert stack.client("hand-over", browser["id"]).code == 0
    assert stack.client("task", task["id"]).json["task"]["browser_held"] is True
    assert stack.client("stop-task", task["id"]).code == 0
    assert stack.browser(browser["id"])["held"] is False and not stack.box.browsers[browser["id"]].held
    page = first_page(stack, browser["id"])["id"]
    assert box_input(stack, {"browser": browser["id"], "target": page, "actions": []})[0] == 200


def test_a_bot_hands_its_browser_over_itself_and_takes_it_back(stack):
    """What a bot does when it meets a sign-in while it drives: no task, two commands."""
    browser = stack.open()
    page = first_page(stack, browser["id"])["id"]
    handed_over = stack.client("hand-over", browser["id"])
    assert handed_over.code == 0, handed_over.out + handed_over.err
    assert handed_over.json["console_url"] == f"{stack.url}/console#{browser['id']}"
    assert handed_over.json["browser"]["held"] is True and stack.box.browsers[browser["id"]].held
    assert f"stealthbox take-back {browser['id']}" in handed_over.json["next"]
    assert stack.client("hand-over", browser["id"]).json["browser"]["held"] is True, "handed over already: the same"
    assert box_input(stack, {"browser": browser["id"], "target": page, "actions": []})[0] == 409
    taken_back = stack.client("take-back", browser["id"])
    assert taken_back.code == 0 and taken_back.json["browser"]["held"] is False
    assert not stack.box.browsers[browser["id"]].held
    assert stack.client("take-back", browser["id"]).json["browser"]["held"] is False, "not handed over: the same"
    assert box_input(stack, {"browser": browser["id"], "target": page, "actions": []})[0] == 200


def test_a_dialog_while_the_task_waits_on_the_owner_is_left_for_them(stack):
    """Between runs the browser is the person's: the worker's idle checks must not let the
    driver dismiss a dialog the page raises."""
    browser = stack.open()
    task = help_in(stack, browser, f"needs-user {nonce()}").json["task"]
    assert task["state"] == "waiting", stack.logs()[-3000:]
    chrome = f"http://127.0.0.1:{stack.box.browsers[browser['id']].port}"
    with Person(chrome, "/signin/") as person:
        person.value("setTimeout(() => { window.answer = confirm('Pay $50?'); }, 100); 1")
        until(lambda: "A confirm dialog opened; it is left for the person" in stack.logs(),
              what="the browser seeing the dialog")
        assert "error" not in person.answer_dialog(accept=False), "the dialog was answered for the person"
        assert person.value("window.answer") is False


def test_a_dialog_left_open_while_the_task_waited_is_never_accepted_unasked(stack):
    """In the bot's page a dialog open when the agent takes it back may be what the bot is
    stuck on: it is put to the model, never accepted unasked."""
    browser = stack.open()
    task = help_in(stack, browser, f"needs-user {nonce()}").json["task"]
    assert task["state"] == "waiting", stack.logs()[-3000:]
    chrome = f"http://127.0.0.1:{stack.box.browsers[browser['id']].port}"
    with Person(chrome, "/signin/") as person:
        person.value("setTimeout(() => { window.answer = confirm('Pay $480?'); }, 100); 1")
        until(lambda: "A confirm dialog opened; it is left for the person" in stack.logs(),
              what="the browser seeing the dialog")
        answered = stack.client("chat", "Done, carry on", "--task", task["id"], "--wait", "60").json["task"]
        assert answered["result"]["text"].startswith("Signed in; carried on and finished."), stack.logs()[-3000:]
        assert person.value("window.answer") is False, "answered as the model said, Cancel"


def test_a_question_for_the_caller_is_answered_with_chat_task(stack):
    browser = stack.open()
    task = help_in(stack, browser, f"needs-input {nonce()}").json["task"]
    assert task["state"] == "waiting" and task["waiting"] == {**task["waiting"], "for": "caller", "url": None}
    assert task["waiting"]["text"] == "Which size do you want?"
    answered = stack.client("chat", "Large", "--task", task["id"], "--wait", "60")
    assert answered.code == 0 and answered.json["task"]["result"]["text"].startswith("Ordered the Large kettle.")


def test_what_the_model_remembered_is_there_for_the_next_message(stack):
    browser = stack.open()
    first = help_in(stack, browser, f"remember {nonce()}").json["task"]
    assert first["result"]["text"].startswith("Found the price.")
    again = stack.client("chat", "What did it cost?", "--task", first["id"], "--wait", "60").json["task"]
    assert again["result"]["text"].startswith("Working memory: - The steel kettle costs $25")


def test_stop_ends_a_run_in_progress_and_the_browser_stays_the_bots(stack):
    browser = stack.open()
    task_id = started_working(stack, browser, f"clock {nonce()}")
    stopped = stack.client("stop-task", task_id)
    assert stopped.code == 0, stopped.out
    task = stack.wait_for(task_id, lambda task: task["state"] == "stopped", seconds=10)
    assert task["result"]["outcome"] == "cancelled" and task["result"]["text"].startswith("Stopped before it was done.")
    assert browser["id"] in stack.box.open_keys(), "a stop ends the run, not the bot's browser"


def test_handing_the_browser_over_holds_the_agent_and_taking_it_back_makes_it_look_again(stack):
    browser = stack.open()
    task_id = started_working(stack, browser, f"clock {nonce()}")
    handed_over = stack.client("hand-over", browser["id"])
    assert handed_over.code == 0 and handed_over.json["browser"]["held"] and stack.task(task_id)["paused"]
    until(lambda: f"Task {task_id}: the user has taken over; holding" in stack.logs(), what="the agent holding")
    held = steps(stack, task_id)
    housekeeping_ran(stack, browser["id"])
    assert steps(stack, task_id) == held, "the agent took steps while the owner had the browser"
    waiting = stack.client("task", task_id).json["next"]
    assert f"run `stealthbox take-back {browser['id']}`" in waiting
    taken_back = stack.client("take-back", browser["id"])
    assert taken_back.code == 0 and not taken_back.json["browser"]["held"] and not stack.task(task_id)["paused"]
    assert f"task {task_id} is in it" in taken_back.json["next"]
    task = stack.wait_for(task_id, lambda task: task["state"] == "stopped")
    assert task["result"]["text"].startswith("Looked again after the owner had the browser, and finished.")


def test_two_bots_are_helped_at_once_in_browsers_of_their_own_and_one_run_works_in_a_browser(stack, tmp_path):
    flag = tmp_path / "release"
    one, two = stack.open(), stack.open()
    first = started_working(stack, one, f"until {flag} {nonce()}")
    second = started_working(stack, two, f"until {flag} {nonce()}")
    refused = help_in(stack, one, f"visit {nonce()}", wait="0")
    assert refused.code == 1 and f"task {first} is already working in browser {one['id']}" in refused.json["error"]
    flag.touch()
    for task_id in (first, second):
        text = stack.wait_for(task_id, lambda task: task["state"] == "stopped")["result"]["text"]
        assert text.startswith("Released.")


def test_a_restart_of_the_api_keeps_the_bots_browsers_ends_the_run_it_cut_off_and_keeps_a_question(stack):
    asking_in, running_in = stack.open(), stack.open()
    asking = help_in(stack, asking_in, f"needs-user {nonce()}").json["task"]
    running = started_working(stack, running_in, f"clock {nonce()}")
    stack.kill_api()
    stack.start_api()
    task = stack.task(running)
    assert task["state"] == "stopped"
    assert (task["result"]["outcome"], task["result"]["why"]) == ("failed", "interrupted")
    assert stack.task(asking["id"])["waiting"]["text"] == asking["waiting"]["text"]
    until(lambda: {item["id"] for item in stack.client("browsers").json["browsers"]} == {asking_in["id"],
                                                                                         running_in["id"]},
          what="the bots' browsers being taken up")
    assert stack.box.closed == [], "taken up as they are, not opened anew"
    # The box kept the question's hand-over and the log the question: the answer still takes the browser back.
    assert stack.browser(asking_in["id"])["held"] is True and stack.browser(running_in["id"])["held"] is False
    carried = stack.client("chat", "Carry on", "--task", running, "--wait", "60").json["task"]
    assert carried["result"]["text"].startswith("Carried on from where it was.")
    answered = stack.client("chat", "Done, carry on", "--task", asking["id"], "--wait", "60").json["task"]
    assert answered["result"]["text"].startswith("Signed in; carried on and finished.")
    assert stack.browser(asking_in["id"])["held"] is False and not stack.box.browsers[asking_in["id"]].held


def test_a_create_repeated_after_a_timeout_runs_the_task_once(stack):
    browser = stack.open()
    task_id = f"repeat-{nonce()}"
    body = {"message": f"visit {nonce()}", "browser": browser["id"]}
    assert stack.http("PUT", f"/v1/tasks/{task_id}", body)[0] == 201
    assert stack.http("PUT", f"/v1/tasks/{task_id}", body)[0] == 200
    task = stack.wait_for(task_id, lambda task: task["state"] == "stopped")
    assert [entry["kind"] for entry in task["entries"]] == ["created", "message", "started", "result"]


def test_a_task_carries_on_in_the_same_page_after_the_control_server_restarts(stack, sites):
    browser = stack.open()
    help_in(stack, browser, f"visit {nonce()}")
    task = stack.client("tasks").json["tasks"][0]
    stack.box.restart()
    again = stack.client("chat", "And now?", "--task", task["id"], "--wait", "60").json["task"]
    assert again["result"]["outcome"] == "done", stack.logs()[-3000:]
    assert again["result"]["text"].startswith(f"Starts on {sites.base}/shop/"), "the browser and its page were there"


def test_the_smoke_test_visits_each_site_and_screenshots_it(stack):
    result = stack.client("smoke", "shop.test", "access-denied.check.test", "--seconds", "90", seconds=120)
    assert result.code == 1, result.out + stack.logs()[-3000:]
    reached, blocked = result.json["results"]
    assert reached["reached"], reached
    assert reached["site"] == "shop.test" and reached["reached"] and reached["error"] is None
    assert Path(reached["screenshot"]).read_bytes()[:2] == b"\xff\xd8"
    assert blocked["site"] == "access-denied.check.test" and not blocked["reached"]
    assert blocked["error"] == "a bot check is still up (access_denied)" and Path(blocked["screenshot"]).exists()
    until(lambda: not stack.box.open_keys(), what="the smoke test's browser closing")
    assert stack.client("browsers").json["browsers"] == [], "it is no bot's browser"


def test_status_says_ready_once_the_box_is(make_stack):
    stack = make_stack(box_ready=False)
    before = stack.client("status")
    assert before.code == 1 and before.json["ready"] is False
    stack.box.ready = True
    after = stack.client("status")
    assert after.code == 0, after.out
    assert after.json["ready"] and after.json["browser"] == {"ready": True, "browsers": 0, "waiting": 0,
                                                              "memory": 0.0}


def test_the_live_view_reaches_the_browsers_screen_on_its_unix_socket(stack):
    """The box serves each screen on a unix socket; the pool hands its path to the API, which
    bridges the console's WebSocket to it."""
    browser = stack.open()
    device = stack.device()
    status, probe = stack.http("GET", f"/viewer/{browser['id']}", headers=device)
    assert (status, probe) == (200, {"browser_open": True}), stack.logs()[-3000:]
    screen = stack.box.browsers[browser["id"]].rfb_socket
    assert screen is not None and Path(screen).is_socket()

    async def view() -> tuple[bytes, bytes]:
        async with aiohttp.ClientSession() as http:
            async with http.ws_connect(f"{stack.url}/viewer/{browser['id']}", headers=device,
                                       protocols=("binary",)) as socket:
                greeting = (await socket.receive(timeout=10)).data
                await socket.send_bytes(b"hello")
                return greeting, (await socket.receive(timeout=10)).data
    # On a thread of its own: Playwright's loop runs on this one.
    with concurrent.futures.ThreadPoolExecutor(1) as thread:
        assert thread.submit(asyncio.run, view()).result(30) == (b"RFB 003.008\n", b"hello")
