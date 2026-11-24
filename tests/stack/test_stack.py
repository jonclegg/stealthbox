"""The whole product, driven the way a bot drives it (conftest.py says how it is put together)."""

from __future__ import annotations

import asyncio
import concurrent.futures
import time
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


def housekeeping_ran(stack, task_id: str, times: int = 2) -> None:
    """Wait until the pool has checked the task's browser `times` more times (every 0.5 s
    here): a positive sign that a moment has passed in which anything due would have happened."""
    key = f"s_{task_id}"
    before = stack.box.json_reads.get(key, 0)
    until(lambda: stack.box.json_reads.get(key, 0) >= before + times, what="the pool's housekeeping")


def started_working(stack, words: str) -> str:
    """A task started with `chat` that does not wait; its id once its run has taken a step."""
    result = stack.client("chat", words, "--wait", "0")
    assert result.code == 0, result.out + result.err
    task_id = result.json["task"]["id"]
    until(lambda: steps(stack, task_id) >= 2, what=f"{words!r} taking steps")
    return task_id


def test_a_task_finishes_with_an_answer_and_a_saved_file(stack):
    result = stack.client("chat", f"download {nonce()}", "--wait", "60")
    assert result.code == 0, result.err + stack.logs()[-3000:]
    task = result.json["task"]
    assert task["state"] == "stopped" and task["result"]["outcome"] == "done"
    assert task["result"]["text"] == "The November report is saved as report.csv."
    assert task["result"]["files"] == ["downloads/report.csv"]
    saved = stack.data.task(task["id"]) / "files" / "downloads" / "report.csv"
    assert saved.read_text().startswith("date,total")
    assert stack.box.opened == [(f"s_{task['id']}", {})]
    # It worked while it ran, and was let rest once done: the pool's browser thread says so a moment
    # after the task's last answer, which a loaded Linux runner shows.
    awake = stack.box.browsers[f"s_{task['id']}"].awake
    until(lambda: awake[-2:] == [True, False], what="the box told to let the browser rest")
    # What the site it entered showed, for the box's egress table, with the API token.
    [report] = stack.box.reports
    assert (report["site"], report["egress"], report["observation"]["title"]) == ("localhost", "direct", "Reports")
    assert report["observation"]["final_url"].endswith("/download/") and report["observation"]["worked"] is False


def test_a_site_on_another_egress_moves_the_tasks_browser_there(stack):
    stack.box.egress_table["localhost"] = "proxy"
    task = stack.client("chat", f"download {nonce()}", "--wait", "60").json["task"]
    assert task["result"]["files"] == ["downloads/report.csv"], stack.logs()[-3000:]
    key = f"s_{task['id']}"
    assert stack.box.opened == [(key, {}), (key, {"site": "localhost"})]
    assert stack.box.browsers[key].egress == "proxy" and stack.box.closed == [key]
    did = [step["did"] for step in stack.http("GET", f"/v1/tasks/{task['id']}/steps")[1]["steps"]]
    assert any(line.startswith("[egress direct -> proxy: the test's table puts it on proxy] open ") for line in did)
    assert stack.box.reports[0]["egress"] == "proxy"


def test_a_task_that_needs_the_user_is_answered_from_the_console_and_carries_on(stack):
    result = stack.client("chat", f"needs-user {nonce()}", "--wait", "60")
    assert result.code == 0, result.err
    task = result.json["task"]
    assert task["state"] == "waiting" and task["waiting"]["for"] == "user"
    assert task["waiting"]["url"] == f"{stack.url}/console#{task['id']}"
    # What the console's "Done, carry on" sends, signed in as a device.
    status, answered = stack.http("POST", f"/v1/tasks/{task['id']}/messages",
                                  {"id": "done-carry-on", "text": "Done, carry on"}, headers=stack.device())
    assert status == 201, answered
    task = stack.wait_for(task["id"], lambda task: task["state"] == "stopped")
    assert task["result"]["outcome"] == "done" and task["result"]["text"] == "Signed in; carried on and finished."
    message = [entry for entry in task["entries"] if entry["kind"] == "message"][-1]
    question = [entry for entry in task["entries"] if entry["kind"] == "question"][-1]
    assert message["from"] == "user" and message["answers"] == question["seq"]


def test_a_dialog_while_the_task_waits_on_the_user_is_left_for_them(stack):
    """Between runs the task's browser is the person's: the worker's idle checks must not let
    the driver dismiss a dialog the page raises."""
    task = stack.client("chat", f"needs-user {nonce()}", "--wait", "60").json["task"]
    assert task["state"] == "waiting", stack.logs()[-3000:]
    chrome = f"http://127.0.0.1:{stack.box.browsers[f's_{task['id']}'].port}"
    with Person(chrome, "/signin/") as person:
        person.value("setTimeout(() => { window.answer = confirm('Pay $50?'); }, 100); 1")
        until(lambda: "A confirm dialog opened; it is left for the person" in stack.logs(),
              what="the task's browser seeing the dialog")
        assert "error" not in person.answer_dialog(accept=False), "the dialog was answered for the person"
        assert person.value("window.answer") is False


def test_a_dialog_left_open_while_the_task_waited_is_dismissed_when_it_carries_on(stack):
    """The agent never says OK to what the page asked the person: "Pay $480?" left open while
    the task waited is cancelled when the agent takes the browser back, and it is told."""
    task = stack.client("chat", f"needs-user {nonce()}", "--wait", "60").json["task"]
    assert task["state"] == "waiting", stack.logs()[-3000:]
    chrome = f"http://127.0.0.1:{stack.box.browsers[f's_{task['id']}'].port}"
    with Person(chrome, "/signin/") as person:
        person.value("setTimeout(() => { window.answer = confirm('Pay $480?'); }, 100); 1")
        until(lambda: "A confirm dialog opened; it is left for the person" in stack.logs(),
              what="the task's browser seeing the dialog")
        status, answered = stack.http("POST", f"/v1/tasks/{task['id']}/messages",
                                      {"id": "done-carry-on", "text": "Done, carry on"}, headers=stack.device())
        assert status == 201, answered
        task = stack.wait_for(task["id"], lambda task: task["state"] == "stopped")
        assert person.value("window.answer") is False
    assert "'Pay $480?', was dismissed" in task["result"]["text"], task["result"]["text"]


def test_a_question_for_the_caller_is_answered_with_chat_task(stack):
    result = stack.client("chat", f"needs-input {nonce()}", "--wait", "60")
    task = result.json["task"]
    assert task["state"] == "waiting" and task["waiting"] == {**task["waiting"], "for": "caller", "url": None}
    assert task["waiting"]["text"] == "Which size do you want?"
    answered = stack.client("chat", "Large", "--task", task["id"], "--wait", "60")
    assert answered.code == 0 and answered.json["task"]["result"]["text"] == "Ordered the Large kettle."


def test_what_the_model_remembered_is_there_for_the_next_message(stack):
    first = stack.client("chat", f"remember {nonce()}", "--wait", "60").json["task"]
    assert first["result"]["text"] == "Found the price."
    again = stack.client("chat", "What did it cost?", "--task", first["id"], "--wait", "60").json["task"]
    assert again["result"]["text"] == "Working memory: - The steel kettle costs $25"


def test_stop_ends_a_run_in_progress(stack):
    task_id = started_working(stack, f"clock {nonce()}")
    stopped = stack.client("stop-task", task_id)
    assert stopped.code == 0, stopped.out
    task = stack.wait_for(task_id, lambda task: task["state"] == "stopped", seconds=10)
    assert task["result"]["outcome"] == "cancelled" and task["result"]["text"] == "Stopped before it was done."
    assert f"s_{task_id}" in stack.box.open_keys(), "a stop ends the run, not the task's browser"


def test_taking_over_holds_the_agent_and_handing_back_makes_it_look_again(stack):
    task_id = started_working(stack, f"clock {nonce()}")
    status, task = stack.http("POST", f"/v1/tasks/{task_id}/pause", {})
    assert status == 200 and task["paused"]
    until(lambda: f"Task {task_id}: the user has taken over; holding" in stack.logs(), what="the agent holding")
    held = steps(stack, task_id)
    housekeeping_ran(stack, task_id)
    assert steps(stack, task_id) == held, "the agent took steps while the user had the browser"
    assert stack.task(task_id)["state"] == "working"
    status, task = stack.http("POST", f"/v1/tasks/{task_id}/resume", {})
    assert status == 200 and not task["paused"]
    task = stack.wait_for(task_id, lambda task: task["state"] == "stopped")
    assert task["result"]["text"] == "Looked again after the takeover, and finished."


def test_two_tasks_work_at_once_in_browsers_of_their_own(stack, tmp_path):
    flag = tmp_path / "release"
    first = started_working(stack, f"until {flag} {nonce()}")
    second = started_working(stack, f"until {flag} {nonce()}")
    assert sorted(stack.box.open_keys()) == sorted([f"s_{first}", f"s_{second}"])
    assert stack.task(first)["state"] == stack.task(second)["state"] == "working"
    flag.touch()
    for task_id in (first, second):
        assert stack.wait_for(task_id, lambda task: task["state"] == "stopped")["result"]["text"] == "Released."


def test_a_fourth_task_waits_for_a_browser_then_runs(stack, tmp_path):
    flags = [tmp_path / f"release-{number}" for number in range(3)]
    holding = [started_working(stack, f"until {flag} {nonce()}") for flag in flags]
    fourth = stack.client("chat", f"visit {nonce()}", "--wait", "0").json["task"]["id"]
    until(lambda: stack.http("GET", "/v1/status")[1]["browser"]["waiting"] == 1, what="the fourth task queued")
    housekeeping_ran(stack, holding[0])
    assert not stack.started(fourth) and stack.task(fourth)["state"] == "working"
    assert stack.http("GET", "/v1/status")[1]["browser"]["waiting"] == 1
    flags[0].touch()   # the first task finishes, so its browser is the one idle
    task = stack.wait_for(fourth, lambda task: task["state"] == "stopped")
    assert task["result"]["text"] == "Here is the shop."
    assert f"s_{holding[0]}" in stack.box.closed and stack.box.most_open == 3
    for flag in flags[1:]:
        flag.touch()


def test_an_idle_tasks_browser_closes_but_one_waiting_on_the_user_does_not(make_stack):
    stack = make_stack(idle_seconds=2)
    idle = stack.client("chat", f"visit {nonce()}", "--wait", "60").json["task"]
    waiting = stack.client("chat", f"needs-user {nonce()}", "--wait", "60").json["task"]
    assert idle["state"] == "stopped" and waiting["state"] == "waiting"
    until(lambda: f"s_{idle['id']}" in stack.box.closed, seconds=10, what="the idle browser closing")
    housekeeping_ran(stack, waiting["id"], times=3)
    assert f"s_{waiting['id']}" in stack.box.open_keys(), "a task waiting on the user keeps its browser"
    again = stack.client("chat", "Where are you?", "--task", idle["id"], "--wait", "60").json["task"]
    assert again["result"]["text"] == "Told it starts in a new tab."
    assert any(entry["kind"] == "note" and "starts in a new tab" in entry["text"] for entry in again["entries"])


def test_a_sign_in_made_in_one_task_is_there_in_the_next(stack):
    signed_in = stack.client("chat", f"sign-in {nonce()}", "--wait", "60").json["task"]
    assert signed_in["result"]["text"] == "Signed in as amy@example.com."
    other = stack.client("chat", f"who {nonce()}", "--wait", "60").json["task"]
    assert other["result"]["text"] == "Signed in as amy@example.com"
    assert len(stack.box.opened) == 2, "each task had a browser of its own"


def test_a_restart_ends_the_run_it_cut_off_keeps_an_open_question_and_carries_on(stack):
    asking = stack.client("chat", f"needs-user {nonce()}", "--wait", "60").json["task"]
    running = started_working(stack, f"clock {nonce()}")
    stack.kill_api()
    stack.start_api()
    task = stack.task(running)
    assert task["state"] == "stopped"
    assert (task["result"]["outcome"], task["result"]["why"]) == ("failed", "interrupted")
    assert stack.task(asking["id"])["waiting"]["text"] == asking["waiting"]["text"]
    carried = stack.client("chat", "Carry on", "--task", running, "--wait", "60").json["task"]
    assert carried["result"]["text"] == "Carried on from where it was."
    answered = stack.client("chat", "Done, carry on", "--task", asking["id"], "--wait", "60").json["task"]
    assert answered["result"]["text"] == "Signed in; carried on and finished."


def test_a_create_repeated_after_a_timeout_runs_the_task_once(stack):
    task_id = f"repeat-{nonce()}"
    body = {"message": f"visit {nonce()}"}
    assert stack.http("PUT", f"/v1/tasks/{task_id}", body)[0] == 201
    assert stack.http("PUT", f"/v1/tasks/{task_id}", body)[0] == 200
    task = stack.wait_for(task_id, lambda task: task["state"] == "stopped")
    assert [entry["kind"] for entry in task["entries"]] == ["created", "message", "started", "result"]
    assert [key for key, _ in stack.box.opened] == [f"s_{task_id}"]


def test_a_task_carries_on_after_the_control_server_restarts(stack):
    task = stack.client("chat", f"visit {nonce()}", "--wait", "60").json["task"]
    stack.box.restart()
    again = stack.client("chat", "And now?", "--task", task["id"], "--wait", "60").json["task"]
    assert again["result"]["outcome"] == "done", stack.logs()[-3000:]
    assert again["result"]["text"] == "Not told of a new tab.", "the browser and its tab were still there"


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


def test_status_says_ready_once_the_box_is(make_stack):
    stack = make_stack(box_ready=False)
    before = stack.client("status")
    assert before.code == 1 and before.json["ready"] is False
    stack.box.ready = True
    after = stack.client("status")
    assert after.code == 0, after.out
    assert after.json["ready"] and after.json["browser"] == {"ready": True, "browsers": 0, "waiting": 0,
                                                              "memory": 0.0}


def test_the_live_view_reaches_the_tasks_screen_on_its_unix_socket(stack):
    """The box serves each screen on a unix socket; the pool hands its path to the API, which
    bridges the console's WebSocket to it."""
    task = stack.client("chat", f"download {nonce()}", "--wait", "60").json["task"]
    device = stack.device()
    status, probe = stack.http("GET", f"/viewer/{task['id']}", headers=device)
    assert (status, probe) == (200, {"browser_open": True}), stack.logs()[-3000:]
    screen = stack.box.browsers[f"s_{task['id']}"].rfb_socket
    assert screen is not None and Path(screen).is_socket()

    async def view() -> tuple[bytes, bytes]:
        async with aiohttp.ClientSession() as http:
            async with http.ws_connect(f"{stack.url}/viewer/{task['id']}", headers=device,
                                       protocols=("binary",)) as socket:
                greeting = (await socket.receive(timeout=10)).data
                await socket.send_bytes(b"hello")
                return greeting, (await socket.receive(timeout=10)).data
    # On a thread of its own: Playwright's loop runs on this one.
    with concurrent.futures.ThreadPoolExecutor(1) as thread:
        assert thread.submit(asyncio.run, view()).result(30) == (b"RFB 003.008\n", b"hello")


def connected(stack, task_id: str) -> bool:
    """Whether the pool is connected to the task's browser, so the box keeps it."""
    browser = stack.box.browsers.get(f"s_{task_id}")
    return browser is not None and browser.running and browser.connections >= 1 and browser.unattended is None


def connected_and_open(stack, task_id: str, device: dict) -> bool:
    """Connected, and the pool done connecting: the box counts the socket as Patchright
    reaches it, the pool calls the browser open a moment later (2026-11-23)."""
    return connected(stack, task_id) and stack.http(
        "GET", f"/viewer/{task_id}", headers=device) == (200, {"browser_open": True})


def test_a_waiting_tasks_browser_is_connected_again_at_once_after_the_control_server_restarts(make_stack):
    """The box closes a task browser no client is connected to: the person finishing a
    sign-in must not lose it because the control server restarted."""
    # Connected again well before the box would close it as unattended: on a slow CI runner the
    # restart alone took most of 4 s (22.11.2026), and 12 s was missed (23.11.2026), so both
    # sides have room and the rule stands.
    stack = make_stack(unattended_seconds=30)
    task = stack.client("chat", f"needs-user {nonce()}", "--wait", "60").json["task"]
    assert task["state"] == "waiting" and connected(stack, task["id"])
    device = stack.device()
    stack.box.restart()
    until(lambda: connected_and_open(stack, task["id"], device), seconds=24,
          what="the waiting task's browser being connected again")
    answered = stack.client("chat", "Done, carry on", "--task", task["id"], "--wait", "60").json["task"]
    assert answered["result"]["text"] == "Signed in; carried on and finished."
    # Connected again to the same browser, never closed and opened anew.
    assert stack.box.closed == []


def test_a_waiting_tasks_browser_is_connected_again_after_a_slow_restart(make_stack):
    """The first try at connecting again comes while the control server is still down: it is
    tried again on the next idle round, not given up, or the box closes the browser the person
    is signing in in (tried once only, a CI runner lost it, 22.11.2026). A slow runner missed
    15 s by 18 ms (23.11.2026): the times are doubled, the wait still short of the close."""
    stack = make_stack(unattended_seconds=60)
    task = stack.client("chat", f"needs-user {nonce()}", "--wait", "60").json["task"]
    assert task["state"] == "waiting" and connected(stack, task["id"])
    # Down for longer than an idle round (browser_check_seconds), so a try lands while it is down.
    stack.box.restart(down_seconds=stack.config.browser_check_seconds + 2)
    until(lambda: connected(stack, task["id"]), seconds=30, what="the waiting task's browser being connected again")
    assert stack.box.closed == []


def test_a_waiting_tasks_browser_is_connected_again_when_the_api_starts_again(make_stack):
    stack = make_stack(unattended_seconds=10)
    task = stack.client("chat", f"needs-user {nonce()}", "--wait", "60").json["task"]
    stack.kill_api()
    stack.start_api()
    until(lambda: connected(stack, task["id"]), seconds=8, what="the waiting task's browser being taken up again")
    answered = stack.client("chat", "Done, carry on", "--task", task["id"], "--wait", "60").json["task"]
    assert answered["result"]["text"] == "Signed in; carried on and finished."
    assert f"s_{task['id']}" not in stack.box.closed
