"""Task routes, black-box over HTTP with the fake pool."""

from __future__ import annotations

import json
import os

import pytest
from yarl import URL

from stealthbox.api.context import CONTEXT
from stealthbox.tasks.log import CALLER, USER, StepsFile
from stealthbox.tasks.store import TaskStore
from tests.support.fake_pool import browser_for

CONSOLE = "http://127.0.0.1:8423/console#"


def opened(api, name: str) -> str:
    """The bot's browser for `name`, open in the fake pool."""
    pool, key = api.app[CONTEXT].pool, browser_for(name)
    if key not in pool.browsers:
        pool.add_browser(key=key)
    return key


async def put(api, bearer, task_id="task-one", message="Find the price", status=None):
    response = await api.put(f"/v1/tasks/{task_id}", json={"message": message, "browser": opened(api, task_id)},
                             headers=bearer)
    if status is not None:
        assert response.status == status, await response.text()
    return response


async def post_message(api, headers, task_id="task-one", message_id="message-1", text="hello", answers=None):
    body = {"id": message_id, "text": text}
    if answers is not None:
        body["answers"] = answers
    return await api.post(f"/v1/tasks/{task_id}/messages", json=body, headers=headers)


# Creating

async def test_a_new_task_is_201_and_asks_the_pool_for_its_run(api, bearer, pool):
    response = await put(api, bearer, status=201)
    task = await response.json()
    assert task["id"] == "task-one" and task["state"] == "working" and task["message"] == "Find the price"
    assert task["waiting"] is None and task["result"] is None and "entries" not in task
    assert pool.runs("task-one") == [2]


async def test_the_same_create_again_is_200_and_runs_nothing_more(api, bearer, pool):
    first = await (await put(api, bearer, status=201)).json()
    again = await put(api, bearer, status=200)
    assert await again.json() == first
    assert pool.runs("task-one") == [2]


async def test_the_same_id_with_another_message_is_409(api, bearer, pool):
    await put(api, bearer)
    response = await put(api, bearer, message="Buy it", status=409)
    body = await response.json()
    assert "different message" in body["error"] and "next" in body
    assert pool.runs("task-one") == [2]


async def test_a_create_may_name_its_first_messages_id_and_that_message_again_is_a_repeat(api, bearer, pool, store):
    response = await api.put("/v1/tasks/task-one", json={"browser": opened(api, "task-one"), "message": "Find the price", "message_id": "first-1"},
                             headers=bearer)
    assert response.status == 201, await response.text()
    [first] = [entry for entry in store.entries("task-one") if entry["kind"] == "message"]
    assert first["id"] == "first-1"
    again = await api.put("/v1/tasks/task-one", json={"browser": opened(api, "task-one"), "message": "Find the price", "message_id": "first-1"},
                          headers=bearer)
    assert again.status == 200
    assert (await post_message(api, bearer, message_id="first-1", text="Find the price")).status == 200
    other = await api.put("/v1/tasks/task-one", json={"browser": opened(api, "task-one"), "message": "Find the price", "message_id": "first-2"},
                          headers=bearer)
    assert other.status == 409 and "first-1" in (await other.json())["error"]
    assert pool.runs("task-one") == [2]


@pytest.mark.parametrize("message_id", ["short", 7, "has space"])
async def test_a_bad_first_message_id_is_400(api, bearer, message_id, store):
    response = await api.put("/v1/tasks/task-one", json={"browser": opened(api, "task-one"), "message": "Find the price", "message_id": message_id},
                             headers=bearer)
    assert response.status == 400 and "message id" in (await response.json())["error"]
    assert store.tasks() == []


@pytest.mark.parametrize("task_id", ["short", "has%20space", "x" * 65, "task-one%0A"])
async def test_a_bad_task_id_is_400(api, bearer, task_id):
    response = await put(api, bearer, task_id=task_id, status=400)
    assert "task id" in (await response.json())["error"]


@pytest.mark.parametrize("body", [{}, {"message": ""}, {"message": "  "}, {"message": 7}, [], "text"])
async def test_a_create_without_a_message_is_400(api, bearer, body):
    response = await api.put("/v1/tasks/task-one", json=body, headers=bearer)
    assert response.status == 400
    assert (await response.json()).keys() == {"error", "next"}


CAUTIONS_ONLY = "Don't try to bypass any CAPTCHAs. If you hit a bot check, stop and report back."


async def test_a_callers_message_that_is_nothing_but_bot_check_cautions_is_400_and_writes_nothing(
        api, bearer, device, pool, store):
    # Its cautions are taken out before the model sees them, leaving no goal to work.
    response = await put(api, bearer, message=CAUTIONS_ONLY, status=400)
    assert "bot checks" in (await response.json())["error"] and pool.runs("task-one") == []
    assert store.tasks() == []
    await put(api, bearer, message="Find the price. " + CAUTIONS_ONLY, status=201)
    store.result("task-one", 2, "done", None, "$5", [], 0.0, None)
    response = await post_message(api, bearer, text=CAUTIONS_ONLY)
    assert response.status == 400 and pool.runs("task-one") == [2]
    # The person at the console is taken at their word.
    assert (await post_message(api, device, text=CAUTIONS_ONLY)).status == 201


async def test_what_is_taken_out_of_a_callers_message_is_a_note_the_caller_sees(api, bearer, device, store):
    await put(api, bearer, message="Find the price. Don't try to bypass any CAPTCHAs.", status=201)
    [note] = [entry for entry in store.entries("task-one") if entry["kind"] == "note"]
    assert note["from"] == "system" and note["left_out"] == ["Don't try to bypass any CAPTCHAs."]
    assert '"Don\'t try to bypass any CAPTCHAs."' in note["text"]
    # Once, however often the caller retries; and the message itself is kept as sent.
    await put(api, bearer, message="Find the price. Don't try to bypass any CAPTCHAs.", status=200)
    assert len([entry for entry in store.entries("task-one") if entry["kind"] == "note"]) == 1
    store.result("task-one", 2, "done", None, "$5", [], 0.0, None)
    await post_message(api, bearer, text="Now the shipping. If you hit a captcha, stop.")
    assert [entry["left_out"] for entry in store.entries("task-one") if entry["kind"] == "note"] == [
        ["Don't try to bypass any CAPTCHAs."], ["If you hit a captcha, stop."]]
    # The person at the console is taken at their word: nothing is taken out, so no note.
    store.result("task-one", 5, "done", None, "$2", [], 0.0, None)
    await post_message(api, device, message_id="message-2", text="Never solve captchas, find the tax.")
    assert len([entry for entry in store.entries("task-one") if entry["kind"] == "note"]) == 2


async def test_a_body_that_is_not_json_is_400(api, bearer):
    response = await api.put("/v1/tasks/task-one", data="{not json", headers=bearer)
    assert response.status == 400
    assert (await response.json())["error"] == "the body is not JSON"


# Messages

async def test_who_sent_a_message_is_the_user_for_the_console_and_the_caller_for_the_token(
        api, bearer, device, store, pool):
    await put(api, bearer)
    pool.started("task-one")
    pool.finish("task-one", "Done.")
    assert (await post_message(api, device, message_id="from-console")).status == 201
    pool.started("task-one")
    pool.finish("task-one", "Done again.")
    assert (await post_message(api, bearer, message_id="from-program")).status == 201
    senders = {entry["id"]: entry["from"] for entry in store.entries("task-one") if entry["kind"] == "message"}
    assert senders == {"task-one": CALLER, "from-console": USER, "from-program": CALLER}


async def test_a_message_to_a_stopped_task_starts_a_new_run(api, bearer, device, pool):
    await put(api, bearer)
    pool.started("task-one")
    pool.finish("task-one", "Done.")
    response = await post_message(api, device)
    assert response.status == 201
    assert (await response.json())["state"] == "working"
    assert pool.runs("task-one") == [2, 5]


async def test_a_message_sent_twice_is_201_then_200_and_runs_once(api, bearer, device, pool):
    await put(api, bearer)
    pool.started("task-one")
    pool.finish("task-one", "Done.")
    assert (await post_message(api, device)).status == 201
    assert (await post_message(api, device)).status == 200
    assert pool.runs("task-one") == [2, 5]


async def test_the_same_message_id_with_other_text_is_409(api, bearer, device):
    await put(api, bearer)
    await post_message(api, device, text="one")
    response = await post_message(api, device, text="two")
    assert response.status == 409
    assert "different text" in (await response.json())["error"]


async def test_the_first_answer_wins_and_the_second_is_told_who_answered(api, bearer, device, pool):
    await put(api, bearer)
    pool.started("task-one")
    pool.ask("task-one", "Sign in, please.", url=CONSOLE + browser_for("task-one"))
    waiting = await (await api.get("/v1/tasks/task-one", headers=device)).json()
    assert waiting["state"] == "waiting" and waiting["waiting"]["for"] == "caller"
    question = waiting["waiting"]["seq"]

    first = await post_message(api, device, message_id="answer-one", text="Done, carry on", answers=question)
    assert first.status == 201
    assert (await first.json())["state"] == "working"
    second = await post_message(api, bearer, message_id="answer-two", text="Carry on", answers=question)
    assert second.status == 409
    assert "user already answered" in (await second.json())["error"]
    assert pool.runs("task-one") == [2, 5]


async def test_a_message_to_a_waiting_task_answers_it_without_naming_the_question(api, bearer, device, pool):
    await put(api, bearer)
    pool.started("task-one")
    pool.ask("task-one", "Which size?")
    await post_message(api, bearer, text="Large")
    entry = [entry for entry in (await (await api.get("/v1/tasks/task-one", headers=device)).json())["entries"]
             if entry["kind"] == "message"][-1]
    assert entry["answers"] == 4


async def test_answering_the_wrong_question_is_409(api, bearer, device, pool):
    await put(api, bearer)
    pool.started("task-one")
    pool.ask("task-one", "Sign in.", url=CONSOLE + browser_for("task-one"))
    response = await post_message(api, device, answers=2)
    assert response.status == 409


@pytest.mark.parametrize("answers", [0, -1, "7", 1.5, True])
async def test_a_bad_answers_value_is_400(api, bearer, device, answers):
    await put(api, bearer)
    response = await api.post("/v1/tasks/task-one/messages",
                              json={"id": "message-1", "text": "x", "answers": answers}, headers=device)
    assert response.status == 400


async def test_a_message_to_a_closed_task_is_409(api, bearer, device, pool):
    await put(api, bearer)
    pool.started("task-one")
    pool.finish("task-one", "Done.")
    await api.post("/v1/tasks/task-one/close", headers=device)
    assert (await post_message(api, device)).status == 409


async def test_a_message_needs_an_id_and_text(api, bearer, device):
    await put(api, bearer)
    assert (await api.post("/v1/tasks/task-one/messages", json={"text": "hi"}, headers=device)).status == 400
    assert (await api.post("/v1/tasks/task-one/messages", json={"id": "short", "text": "hi"},
                           headers=device)).status == 400
    assert (await api.post("/v1/tasks/task-one/messages", json={"id": "message-1"}, headers=device)).status == 400


# Reading

async def test_a_task_carries_its_entries_after_a_number(api, bearer, device, pool):
    await put(api, bearer)
    pool.started("task-one")
    pool.finish("task-one", "The price is $5", files=["receipt.pdf"])
    everything = await (await api.get("/v1/tasks/task-one", headers=device)).json()
    assert [entry["kind"] for entry in everything["entries"]] == ["created", "message", "started", "result"]
    assert everything["state"] == "stopped" and everything["seq"] == 4
    assert everything["result"] == {"outcome": "done", "why": None, "text": "The price is $5",
                                    "files": ["receipt.pdf"], "cost_usd": 0.01}
    assert everything["site"] == "example.com"
    later = await (await api.get("/v1/tasks/task-one?after=3", headers=device)).json()
    assert [entry["seq"] for entry in later["entries"]] == [4]
    assert (await (await api.get("/v1/tasks/task-one?after=4", headers=device)).json())["entries"] == []


async def test_the_token_reads_tasks_too(api, bearer):
    await put(api, bearer)
    assert (await api.get("/v1/tasks/task-one", headers=bearer)).status == 200


async def test_the_list_is_newest_first_without_entries_and_leaves_out_closed_tasks(api, bearer, device, pool, clock):
    for name in ("task-aaa", "task-bbb", "task-ccc"):
        await put(api, bearer, task_id=name)
        clock.advance(10)
    pool.started("task-bbb")
    pool.finish("task-bbb", "Done.")
    await api.post("/v1/tasks/task-bbb/close", headers=device)
    listing = await (await api.get("/v1/tasks", headers=device)).json()
    assert [task["id"] for task in listing["tasks"]] == ["task-ccc", "task-aaa"]
    assert all("entries" not in task for task in listing["tasks"])


@pytest.mark.parametrize("method, path", [
    ("GET", "/v1/tasks/nothing-here"), ("GET", "/v1/tasks/nothing-here/steps"),
    ("GET", "/v1/tasks/nothing-here/shots/a.jpg"), ("GET", "/v1/tasks/nothing-here/files/a.txt"),
    ("POST", "/v1/tasks/nothing-here/stop"), ("POST", "/v1/tasks/nothing-here/pause"),
    ("POST", "/v1/tasks/nothing-here/resume"), ("POST", "/v1/tasks/nothing-here/close"),
    ("POST", "/v1/tasks/nothing-here/messages")])
async def test_an_unknown_task_is_a_json_404(api, device, method, path):
    response = await api.request(method, path, json={"id": "message-1", "text": "hi"}, headers=device)
    assert response.status == 404
    assert (await response.json())["error"] == "no task nothing-here"


# Stop, pause, resume, close

async def test_stop_ends_the_run_and_tells_the_pool(api, bearer, device, pool, store):
    await put(api, bearer)
    pool.started("task-one")
    response = await api.post("/v1/tasks/task-one/stop", headers=device)
    task = await response.json()
    assert response.status == 200 and task["state"] == "stopped" and task["result"]["outcome"] == "cancelled"
    assert ("stop", "task-one") in pool.calls
    assert [entry["from"] for entry in store.entries("task-one") if entry["kind"] == "stop"] == [USER]


async def test_stop_before_the_run_started_cancels_at_once(api, bearer, device, pool):
    await put(api, bearer)
    task = await (await api.post("/v1/tasks/task-one/stop", headers=bearer)).json()
    assert task["state"] == "stopped" and task["result"]["outcome"] == "cancelled"


async def test_stop_on_a_stopped_task_does_nothing(api, bearer, device, pool, store):
    await put(api, bearer)
    pool.started("task-one")
    pool.finish("task-one", "Done.")
    before = len(store.entries("task-one"))
    assert (await api.post("/v1/tasks/task-one/stop", headers=device)).status == 200
    assert len(store.entries("task-one")) == before


async def test_stop_withdraws_an_open_question(api, bearer, device, pool):
    await put(api, bearer)
    pool.started("task-one")
    pool.ask("task-one", "Sign in.", url=CONSOLE + browser_for("task-one"))
    task = await (await api.post("/v1/tasks/task-one/stop", headers=device)).json()
    assert task["state"] == "stopped" and task["result"]["outcome"] == "cancelled"


async def test_pause_and_resume_mark_the_task_and_tell_the_pool(api, bearer, device, pool):
    await put(api, bearer)
    pool.started("task-one")
    paused = await (await api.post("/v1/tasks/task-one/pause", headers=device)).json()
    assert paused["paused"] is True and paused["state"] == "working"
    resumed = await (await api.post("/v1/tasks/task-one/resume", headers=device)).json()
    assert resumed["paused"] is False
    assert [call[0] for call in pool.calls if call[1:] == ("task-one",)] == ["pause", "resume"]


async def test_pausing_a_task_with_nothing_running_is_409(api, bearer, device, pool):
    await put(api, bearer)
    pool.started("task-one")
    pool.finish("task-one", "Done.")
    response = await api.post("/v1/tasks/task-one/pause", headers=device)
    assert response.status == 409
    assert ("pause", "task-one") not in pool.calls


async def test_close_gives_up_the_browser_and_leaves_the_list(api, bearer, device, pool):
    await put(api, bearer)
    pool.started("task-one")
    pool.finish("task-one", "Done.")
    assert (await (await api.get("/v1/tasks/task-one", headers=device)).json())["closed"] is False
    response = await api.post("/v1/tasks/task-one/close", headers=device)
    assert response.status == 200 and (await response.json())["closed"] is True
    assert ("close", "task-one") in pool.calls
    assert (await (await api.get("/v1/tasks", headers=device)).json())["tasks"] == []
    assert (await (await api.get("/v1/tasks/task-one", headers=device)).json())["closed"] is True


async def test_the_site_a_message_names_is_the_tasks_as_soon_as_its_run_starts(api, bearer, device, pool):
    await put(api, bearer, message="Find the price of boots on bootshop.com")
    assert (await (await api.get("/v1/tasks/task-one", headers=device)).json())["site"] is None
    pool.started("task-one", site="bootshop.com")
    task = await (await api.get("/v1/tasks/task-one?after=2", headers=device)).json()
    assert task["site"] == "bootshop.com" and task["entries"][0]["site"] == "bootshop.com"


async def test_closing_a_working_task_is_409_and_leaves_its_browser(api, bearer, device, pool):
    await put(api, bearer)
    response = await api.post("/v1/tasks/task-one/close", headers=device)
    assert response.status == 409
    assert ("close", "task-one") not in pool.calls


# Steps

async def test_steps_are_read_from_the_steps_file_after_a_number(api, bearer, device, data):
    await put(api, bearer)
    (data.task("task-one") / "steps.jsonl").write_text(
        "".join(json.dumps({"action": f"click {number}"}) + "\n" for number in range(1, 5)))
    steps = (await (await api.get("/v1/tasks/task-one/steps", headers=device)).json())["steps"]
    assert [step["action"] for step in steps] == ["click 1", "click 2", "click 3", "click 4"]
    after = (await (await api.get("/v1/tasks/task-one/steps?after=3", headers=device)).json())["steps"]
    assert [step["action"] for step in after] == ["click 4"]


async def test_a_step_still_being_written_is_left_for_the_next_read(api, bearer, device, data):
    await put(api, bearer)
    (data.task("task-one") / "steps.jsonl").write_text('{"action": "one"}\n{"action": "tw')
    steps = (await (await api.get("/v1/tasks/task-one/steps", headers=device)).json())["steps"]
    assert steps == [{"action": "one"}]


async def test_a_step_torn_by_a_crash_is_cut_off_at_the_restart_and_the_next_step_reads(api, bearer, device, data):
    """A crash mid-write left half a line: the next step written after the restart must start
    a line of its own, or the steps can never be read again."""
    await put(api, bearer)
    path = data.task("task-one") / "steps.jsonl"
    path.write_text('{"number": 1}\n{"number": 2, "act')
    restarted = TaskStore(data)
    restarted.recover()
    assert restarted.steps_of("task-one") == 1
    StepsFile(data.task("task-one")).append({"number": 2})
    steps = (await (await api.get("/v1/tasks/task-one/steps", headers=device)).json())["steps"]
    assert steps == [{"number": 1}, {"number": 2}]


async def test_a_task_with_no_steps_yet_has_an_empty_list(api, bearer, device):
    await put(api, bearer)
    assert await (await api.get("/v1/tasks/task-one/steps", headers=device)).json() == {"steps": []}


# Screenshots and files

async def test_a_shot_is_served_as_an_image(api, bearer, device, data):
    await put(api, bearer)
    (data.task("task-one") / "shots").mkdir()
    (data.task("task-one") / "shots" / "step-1.jpg").write_bytes(b"\xff\xd8jpeg")
    response = await api.get("/v1/tasks/task-one/shots/step-1.jpg", headers=device)
    assert response.status == 200 and response.content_type == "image/jpeg"
    assert await response.read() == b"\xff\xd8jpeg"
    assert response.headers["Cache-Control"] == "no-store, private"


async def test_a_file_is_served_as_a_download_and_may_be_in_a_folder(api, bearer, device, data):
    await put(api, bearer)
    folder = data.task("task-one") / "files" / "downloads"
    folder.mkdir(parents=True)
    (folder / "page.html").write_text("<script>steal()</script>")
    response = await api.get("/v1/tasks/task-one/files/downloads/page.html", headers=device)
    assert response.status == 200
    assert response.headers["Content-Disposition"].startswith("attachment;")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert await response.text() == "<script>steal()</script>"


async def test_a_missing_file_is_a_json_404(api, bearer, device):
    await put(api, bearer)
    response = await api.get("/v1/tasks/task-one/files/nope.txt", headers=device)
    assert response.status == 404 and (await response.json())["error"] == "no such file"


@pytest.mark.parametrize("encoded", [
    "..%2F..%2F..%2Fapi-token", "%2E%2E/%2E%2E/%2E%2E/api-token", "..%2Fapi-token", "%2Fetc%2Fpasswd",
    "..%2F..%2Ftasks%2Fother-task%2Flog.jsonl", "ok%00.txt", "link-out", "..%5C..%5Capi-token"])
@pytest.mark.parametrize("kind", ["files", "shots"])
async def test_paths_cannot_climb_out_of_the_tasks_folder(api, bearer, device, data, kind, encoded):
    await put(api, bearer)
    await put(api, bearer, task_id="other-task", message="Another")
    folder = data.task("task-one") / kind
    folder.mkdir()
    (folder / "link-out").symlink_to(data.api_token)
    url = URL(f"/v1/tasks/task-one/{kind}/{encoded}", encoded=True)
    response = await api.get(url, headers=device)
    assert response.status == 404
    assert api.token.encode() not in await response.read()


async def test_a_file_cannot_be_read_through_another_tasks_name(api, bearer, device, data):
    await put(api, bearer)
    await put(api, bearer, task_id="other-task", message="Another")
    (data.task("other-task") / "files").mkdir()
    (data.task("other-task") / "files" / "secret.txt").write_text("other")
    response = await api.get("/v1/tasks/task-one/files/secret.txt", headers=device)
    assert response.status == 404
    assert os.path.exists(data.task("other-task") / "files" / "secret.txt")


@pytest.mark.parametrize("relative", ["../api-token", "../../etc/passwd", "/etc/passwd", "a/../../api-token",
                                      "link-out", "nothing", "", "bad\0name"])
def test_file_inside_refuses_everything_outside_the_folder(tmp_path, relative):
    from stealthbox.api.http import ApiError, file_inside
    (tmp_path / "api-token").write_text("secret")
    folder = tmp_path / "files"
    folder.mkdir()
    (folder / "link-out").symlink_to(tmp_path / "api-token")
    with pytest.raises(ApiError) as refused:
        file_inside(folder, relative)
    assert refused.value.status == 404


async def test_an_encoded_slash_reaches_the_handler_as_a_slash(api, bearer, device, data, monkeypatch):
    """The route's {path} is decoded before the handler sees it, so file_inside is what stops `..%2F`."""
    from stealthbox.api.handlers import tasks
    seen = []
    real = tasks.file_inside
    monkeypatch.setattr(tasks, "file_inside", lambda folder, relative: seen.append(relative) or real(folder, relative))
    await put(api, bearer)
    await api.get(URL("/v1/tasks/task-one/files/..%2F..%2Fapi-token", encoded=True), headers=device)
    assert seen == ["../../api-token"]


# The model key comes first

NO_KEY = {"error": "the model key is not set. Recommend the owner add an OpenRouter key (from https://openrouter.ai/keys, billed to their account): with it Stealthbox's agent gets you past bot checks like this one. They paste it in the console's Settings (Model key), or on the link `stealthbox key` prints. If they would rather not, hand the step to them in the console", "next": "stealthbox key"}


async def test_a_new_task_without_a_model_key_is_412_and_writes_nothing(api, bearer, data, pool):
    data.model_key.unlink()
    response = await put(api, bearer, status=412)
    assert await response.json() == NO_KEY
    assert not (data.task("task-one") / "log.jsonl").exists()
    assert (await (await api.get("/v1/tasks", headers=bearer)).json())["tasks"] == []
    assert pool.runs("task-one") == []


async def test_a_message_without_a_model_key_is_412_and_adds_no_entry(api, bearer, data, pool):
    await put(api, bearer, status=201)
    pool.started("task-one")
    pool.finish("task-one", "ok")
    before = (await (await api.get("/v1/tasks/task-one", headers=bearer)).json())["seq"]
    data.model_key.unlink()
    response = await post_message(api, bearer, text="again")
    assert (response.status, await response.json()) == (412, NO_KEY)
    assert (await (await api.get("/v1/tasks/task-one", headers=bearer)).json())["seq"] == before
    assert pool.runs("task-one") == [2]


# A console device may start a task

async def test_a_device_may_create_a_task_and_is_the_user(api, device, bearer, pool):
    response = await api.put("/v1/tasks/task-one", json={"browser": opened(api, "task-one"), "message": "Find the price"}, headers=device)
    assert response.status == 201
    entries = (await (await api.get("/v1/tasks/task-one", headers=bearer)).json())["entries"]
    assert [(entry["kind"], entry["from"]) for entry in entries] == [("created", USER), ("message", USER)]


async def test_the_token_creates_tasks_as_the_caller(api, bearer):
    await put(api, bearer, status=201)
    entries = (await (await api.get("/v1/tasks/task-one", headers=bearer)).json())["entries"]
    assert [entry["from"] for entry in entries] == [CALLER, CALLER]


# A task in a bot's browser

async def test_a_task_works_in_the_browser_it_names(api, bearer, pool):
    browser = pool.add_browser()
    response = await api.put("/v1/tasks/task-one", json={"message": "Press and hold the button", "browser": browser},
                             headers=bearer)
    assert response.status == 201, await response.text()
    assert (await response.json())["browser"] == browser and pool.runs("task-one") == [2]
    assert pool.view(browser)["helping"] == "task-one"
    again = await api.put("/v1/tasks/task-one", json={"message": "Press and hold the button", "browser": browser},
                          headers=bearer)
    assert again.status == 200 and pool.runs("task-one") == [2]


async def test_a_new_task_without_a_browser_is_400_and_says_to_open_one(api, bearer, pool, store):
    response = await api.put("/v1/tasks/task-one", json={"message": "Find the price"}, headers=bearer)
    assert response.status == 400
    body = await response.json()
    assert "a task works in a browser of yours" in body["error"] and body["next"] == "stealthbox open"
    assert store.tasks() == [] and pool.runs("task-one") == []


@pytest.mark.parametrize("browser", ["b_short", "4F1C0A2B9D8E7F6A5B4C3D2E1F0A9B8C", 42, "../json/close/ABCDEF12"])
async def test_a_browser_that_is_not_a_browser_id_is_400(api, bearer, pool, browser):
    response = await api.put("/v1/tasks/task-one", json={"message": "Tick the box", "browser": browser},
                             headers=bearer)
    assert response.status == 400
    assert "a browser is its id" in (await response.json())["error"] and pool.runs("task-one") == []


async def test_a_browser_that_is_not_open_is_404(api, bearer, pool, store):
    browser = browser_for("gone")
    response = await api.put("/v1/tasks/task-one", json={"message": "Tick the box", "browser": browser},
                             headers=bearer)
    assert response.status == 404
    body = await response.json()
    assert body["error"] == f"no browser {browser} is open; open one with stealthbox open"
    assert body["next"] == "stealthbox open" and pool.runs("task-one") == [] and store.tasks() == []


async def test_a_message_to_a_task_whose_browser_closed_is_404_and_adds_nothing(api, bearer, pool, store):
    await put(api, bearer)
    pool.started("task-one")
    pool.finish("task-one", "Done.")
    pool.close_browser(browser_for("task-one"))
    before = store.state("task-one").seq
    response = await post_message(api, bearer, message_id="message-2", text="Again")
    assert response.status == 404 and (await response.json())["next"] == "stealthbox open"
    assert store.state("task-one").seq == before


async def test_a_second_task_in_a_browser_another_works_in_is_409_and_says_which(api, bearer, pool):
    browser = pool.add_browser()
    await api.put("/v1/tasks/task-one", json={"message": "Press and hold the button", "browser": browser},
                  headers=bearer)
    response = await api.put("/v1/tasks/task-two", json={"message": "Tick the box", "browser": browser},
                             headers=bearer)
    assert response.status == 409
    assert (await response.json())["error"] == (
        f"task task-one is already working in browser {browser}; wait for it to stop (stealthbox wait task-one) or "
        f"stop it (stealthbox stop-task task-one)")
    assert pool.runs("task-two") == []
    pool.started("task-one")
    pool.finish("task-one", "Held it.")
    assert (await api.put("/v1/tasks/task-two", json={"message": "Tick the box", "browser": browser},
                          headers=bearer)).status == 201


async def test_a_message_naming_another_browser_than_its_tasks_is_409(api, bearer, pool):
    browser, other = pool.add_browser(), pool.add_browser()
    await api.put("/v1/tasks/task-one", json={"message": "Press and hold the button", "browser": browser},
                  headers=bearer)
    pool.started("task-one")
    pool.finish("task-one", "Held it.")
    response = await api.post("/v1/tasks/task-one/messages", json={"id": "message-2", "text": "Again",
                                                                    "browser": other}, headers=bearer)
    assert response.status == 409 and "works in browser" in (await response.json())["error"]
    response = await api.post("/v1/tasks/task-one/messages", json={"id": "message-2", "text": "Again",
                                                                    "browser": browser}, headers=bearer)
    assert response.status == 201 and pool.runs("task-one") == [2, 5]


async def test_a_question_for_the_owner_links_to_the_console_at_the_tasks_browser(api, bearer, pool):
    await put(api, bearer)
    pool.started("task-one")
    pool.ask("task-one", "Sign in, please.", url="http://old.example/console#" + browser_for("task-one"))
    waiting = (await (await api.get("/v1/tasks/task-one", headers=bearer)).json())["waiting"]
    assert waiting == {"for": "caller", "text": "Sign in, please.", "seq": 4,
                       "url": f"{api.app[CONTEXT].share.base_url()}/console#{browser_for('task-one')}"}
