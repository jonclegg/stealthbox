"""chat, wait and task: every state a task can be in, in text and JSON, with the sentence the bot is told."""

import time

from types import SimpleNamespace

import pytest

from stealthbox.client import commands
from stealthbox.tasks.log import BROWSER_CLOSED, NOT_HANDED_OVER, NOT_TAKEN_BACK, USER, TaskLog
from tests.support.fake_pool import browser_for

TASK_ID = "00000000-0000-4000-8000-000000000001"
BROWSER = browser_for("browser-1")          # the first browser a test opens (`api.browser()`, `chat`)
HANDED_BACK = (f"Your browser {BROWSER} is yours again: carry on in it from where task.result.text says its page "
               f"was left. ")
LEAVE_IT = (f"Do not drive your browser {BROWSER} until the task stops, and send it no input: Stealthbox's agent "
            f"is working in its front page. ")
LOCAL_NOTE = ("The link opens only on the computer running Stealthbox; if the owner is elsewhere run "
              "`stealthbox share` first and do what its `next` says, then `stealthbox task {id}` for a link that "
              "works anywhere.")


def test_done_json(chat, run, api, fixed_ids):
    result = chat("finish", "--json")
    assert (result.code, result.err) == (0, "")
    body = result.json
    assert body["ok"] is True
    assert body["task"]["id"] == TASK_ID
    assert (body["task"]["state"], body["task"]["result"]["outcome"]) == ("stopped", "done")
    assert body["task"]["result"]["text"] == "The answer is 42."
    assert body["task"]["result"]["files"] == ["report.txt"]
    assert body["task"]["files_folder"] == f"/Users/owner/.stealthbox2/data/tasks/{TASK_ID}/files"
    assert body["task"]["browser"] == BROWSER
    assert body["next"] == HANDED_BACK + (
        "The answer is in task.result.text. The saved files are listed in task.result.files, in the folder "
        "task.files_folder on this computer. To follow up run "
        f"`stealthbox chat --task {TASK_ID} --message-id <new-message-id> \"<message>\"`; when you are finished run "
        f"`stealthbox close-task {TASK_ID}`.")


def test_the_whole_conversation_is_in_the_task(chat, run, api):
    entries = chat("finish", "--json").json["task"]["entries"]
    assert [entry["kind"] for entry in entries] == ["created", "message", "started", "result"]


def test_a_task_is_started_with_a_put_and_the_token(chat, run, api, fixed_ids):
    chat("finish", "--json")
    first = api.requests[0]
    assert (first["method"], first["path"], first["body"]) == ("PUT", f"/v1/tasks/{TASK_ID}",
                                                               {"message": "finish", "browser": BROWSER})
    assert all(request["authorization"] == f"Bearer {api.token}" for request in api.requests)


def test_done_text(chat, run, api, fixed_ids):
    result = chat("finish")
    assert (result.code, result.err) == (0, "")
    assert result.out.startswith(f"Task {TASK_ID}\nState: stopped (done)\n")
    assert (f"Answer:\n  The answer is 42.\nFiles, in /Users/owner/.stealthbox2/data/tasks/{TASK_ID}/files:\n"
            f"  report.txt\n") in result.out
    assert api.token not in result.out + result.err


PASSWORD_NOTE = (" The console cannot be opened without the console password, even on this computer: if "
                 "`stealthbox status` shows `console_password_set` false, run `stealthbox password` and have the "
                 "owner choose one first.")


OWNER_IN_THE_CONSOLE = (
    "The owner must do this in your browser, which is handed over to them already: send them task.waiting.text and "
    "task.waiting.url in the same message, now; the link opens the console at your browser, where they have its "
    "mouse and keyboard. When they tell you it is done, answer with "
    f"`stealthbox chat --task {TASK_ID} --message-id <new-message-id> \"<done, carry on>\"`, which takes the "
    "browser back.")


def test_waiting_for_the_owner_with_a_local_link(chat, run, api, fixed_ids):
    body = chat("ask user", "--json").json
    assert body["ok"] is True
    assert body["task"]["state"] == "waiting"
    assert body["task"]["waiting"]["for"] == "caller"
    assert body["task"]["waiting"]["url"] == f"http://127.0.0.1:{api.port}/console#{BROWSER}"
    assert body["next"] == LEAVE_IT + OWNER_IN_THE_CONSOLE + PASSWORD_NOTE + " " + LOCAL_NOTE.format(id=TASK_ID)


def test_waiting_for_the_owner_with_a_link_that_works_anywhere(chat, run, api, fixed_ids):
    """Asked while the console was this computer's only, the link is the share's once it is shared."""
    chat("ask user", "--json")
    run("share")
    body = run("task", TASK_ID, "--json").json
    assert body["task"]["waiting"]["url"] == f"https://example.trycloudflare.com/console#{BROWSER}"
    assert body["next"] == LEAVE_IT + OWNER_IN_THE_CONSOLE + PASSWORD_NOTE


def test_a_question_for_the_owner_hands_the_browser_over_and_done_carry_on_takes_it_back(chat, run, api, fixed_ids):
    """The bot runs no hand-over or take-back on this path."""
    chat("ask user", "--json")
    [listed] = run("browsers", "--json").json["browsers"]
    assert (listed["id"], listed["held"], listed["helping"]) == (BROWSER, True, TASK_ID)
    answered = chat("--task", TASK_ID, "--message-id", "owner-is-done", "finish: done, carry on", "--json").json
    assert answered["task"]["state"] == "stopped" and answered["task"]["result"]["outcome"] == "done"
    assert run("browsers", "--json").json["browsers"][0]["held"] is False
    assert not any(request["path"].endswith(("/hand-over", "/take-back")) for request in api.requests)


def test_waiting_for_the_caller_then_the_answer(chat, run, api, fixed_ids):
    body = chat("ask caller", "--json").json
    assert body["task"]["waiting"]["for"] == "caller"
    assert body["next"] == LEAVE_IT + (
        "Ask the owner the question in task.waiting.text and send their answer with "
        f"`stealthbox chat --task {TASK_ID} --message-id <new-message-id> \"<answer>\"`.")
    question_seq = body["task"]["waiting"]["seq"]
    answered = chat("--task", TASK_ID, "finish: size 9", "--json").json
    assert answered["task"]["state"] == "stopped"
    posted = [request for request in api.requests if request["path"].endswith("/messages")][0]
    assert posted["body"]["answers"] == question_seq
    assert posted["body"]["text"] == "finish: size 9"
    assert posted["body"]["id"] not in ("first", TASK_ID)


def test_a_message_to_a_stopped_task_has_no_answers_field(chat, run, api, fixed_ids):
    chat("finish", "--json")
    chat("--task", TASK_ID, "finish again", "--json")
    posted = [request for request in api.requests if request["path"].endswith("/messages")][0]
    assert "answers" not in posted["body"]


def test_every_message_gets_a_fresh_id(chat, run, api, fixed_ids):
    chat("ask caller", "--json")
    # Not the first message's text: that again, with no --message-id, is the create repeated.
    chat("--task", TASK_ID, "ask caller again", "--json")
    chat("--task", TASK_ID, "finish", "--json")
    ids = [request["body"]["id"] for request in api.requests if request["path"].endswith("/messages")]
    assert len(ids) == 2 and len(set(ids)) == 2


FAILURES = {
    "reported": "tell the owner task.result.text, and do not send the same request again",
    "stuck": "reword the request once with more detail, do not loop",
    "step_cap": "reword it once as a smaller goal, do not loop",
    "cost_cap": "reword it once as a smaller goal, do not loop",
    "model": "run `stealthbox key`, give the owner the link it prints, then send the message again with "
             f"`stealthbox chat --task {TASK_ID} --message-id <new-message-id> \"<message>\"`",
    "browser": f"send the message again once with `stealthbox chat --task {TASK_ID} --message-id <new-message-id> "
               "\"<message>\"`",
    "interrupted": f"A restart cut the run off: send the message again with `stealthbox chat --task {TASK_ID} "
                   "--message-id <new-message-id> \"<message>\"`.",
    "error": "Stealthbox hit a bug",
}


@pytest.mark.parametrize("why", FAILURES)
def test_a_failed_task_exits_1_with_advice_for_its_reason(chat, run, api, fixed_ids, why):
    result = chat(f"fail {why}", "--json")
    body = result.json
    assert (result.code, body["ok"]) == (1, False)
    assert body["error"] == f"the task failed ({why}): It did not work."
    assert FAILURES[why] in body["next"]
    assert body["task"]["result"]["why"] == why
    assert result.err == ""


@pytest.mark.parametrize("words", ["finish", "ask caller", "cancel", "fail model", "fail browser", "fail interrupted",
                                   "fail error"])
def test_every_chat_next_tells_a_bot_to_run_names_its_message(chat, run, api, words):
    """A shell may stop the command a bot runs next: with the message's id it is safe to run twice."""
    sentence = chat(words, "--json").json["next"]
    commands = [span for span in sentence.split("`") if span.startswith("stealthbox chat")]
    assert commands and all("--message-id <new-message-id>" in command for command in commands), sentence


def test_a_failed_task_in_text_mode(chat, run, api, fixed_ids):
    result = chat("fail model")
    assert result.code == 1
    assert "State: stopped (failed, model)" in result.out
    assert f"Next: Stealthbox has stopped working in your browser {BROWSER}" not in result.out
    assert "The model could not be reached" in result.out


def test_a_cancelled_task_exits_0(chat, run, api, fixed_ids):
    result = chat("cancel", "--json")
    assert result.code == 0
    assert result.json["task"]["result"]["outcome"] == "cancelled"
    assert "nothing more will happen" in result.json["next"]


def test_still_working_when_the_time_is_up(chat, run, api, fixed_ids):
    started = time.monotonic()
    result = chat("work", "--wait", "1", "--json")
    assert time.monotonic() - started < 5
    assert result.code == 0
    body = result.json
    assert body["task"]["state"] == "working"
    assert body["next"] == LEAVE_IT + f"The task is still working: run `stealthbox wait {TASK_ID}` to keep waiting."
    polls = [request for request in api.requests if request["method"] == "GET"]
    assert all(int(poll["query"]["wait"]) <= 1 for poll in polls)


def test_wait_zero_returns_at_once(chat, run, api, fixed_ids):
    result = chat("finish", "--wait", "0", "--json")
    assert result.json["task"]["state"] == "working"
    gets = [request for request in api.requests if request["method"] == "GET"]
    assert [get["query"]["wait"] for get in gets] == ["0"]


def test_a_long_wait_polls_in_slices_of_at_most_25_seconds(chat, run, api, fixed_ids, monkeypatch):
    moments = iter([0.0, 0.0, 30.0, 99.5, 101.0])
    monkeypatch.setattr(commands, "time", SimpleNamespace(monotonic=lambda: next(moments)))
    api.wait_scale = 0.01
    result = chat("work", "--wait", "100", "--json")
    assert result.json["task"]["state"] == "working"
    waits = [int(request["query"]["wait"]) for request in api.requests if request["method"] == "GET"][1:]
    assert waits == [25, 25, 1]


def test_wait_continues_a_task(chat, run, api, fixed_ids):
    chat("finish", "--wait", "0", "--json")
    result = run("wait", TASK_ID, "--seconds", "5", "--json")
    assert result.json["task"]["state"] == "stopped"
    assert result.code == 0


def test_wait_on_a_working_task_says_to_wait_again(run, api):
    api.seed("workingtask", ("message", "caller", {"id": "m1", "text": "work"}))
    result = run("wait", "workingtask", "--seconds", "0", "--json")
    assert result.json["next"] == LEAVE_IT + "The task is still working: run `stealthbox wait workingtask` to keep waiting."


def test_a_question_for_the_owner_after_the_bot_took_the_browser_back_says_to_hand_it_over_first(chat, run, api,
                                                                                                 fixed_ids):
    """Sent the link alone, the owner would get a console that only watches."""
    chat("ask user", "--json")
    run("share")
    assert run("take-back", BROWSER, "--json").code == 0
    body = run("task", TASK_ID, "--json").json
    assert body["task"]["browser_held"] is False
    assert body["next"] == LEAVE_IT + (
        f"The owner must do this in your browser, which you have taken back since, so the console shows it view only: "
        f"run `stealthbox hand-over {BROWSER}` first, then send the owner task.waiting.text and task.waiting.url in "
        f"the same message, now; the link opens the console at your browser, where they then have its mouse and "
        f"keyboard. When they tell you it is done, answer with `stealthbox chat --task {TASK_ID} --message-id "
        f"<new-message-id> \"<done, carry on>\"`, which takes the browser back.") + PASSWORD_NOTE
    assert run("hand-over", BROWSER, "--json").code == 0
    assert run("task", TASK_ID, "--json").json["next"] == LEAVE_IT + OWNER_IN_THE_CONSOLE + PASSWORD_NOTE


def test_a_task_paused_through_the_api_is_not_blamed_on_a_hand_over(run, api):
    """Told to take the browser back, the bot would resume a run someone paused on purpose."""
    api.seed("pausedtask", ("message", "caller", {"id": "m1", "text": "work"}),
             ("started", "stealthbox", {"message": 2}), ("paused", "user", {}))
    body = run("task", "pausedtask", "--json").json
    assert body["task"]["paused"] is True and body["task"]["browser_held"] is False
    assert body["next"] == LEAVE_IT.replace(BROWSER, body["task"]["browser"]) + (
        "The task is paused (POST /v1/tasks/pausedtask/pause): Stealthbox's agent holds until whoever paused it "
        "resumes it (POST /v1/tasks/pausedtask/resume). If you did not pause it, tell the owner; run `stealthbox wait "
        "pausedtask` to keep waiting.")
    assert "take-back" not in body["next"]


@pytest.mark.parametrize("text, expected", [
    (NOT_TAKEN_BACK.format(browser="{browser}", why="the box did not answer"),
     "Stealthbox could not take your browser {browser} back from the owner, so nothing was done: run `stealthbox "
     "take-back {browser}`, then send the message again with `stealthbox chat --task failedtask --message-id "
     "<new-message-id> \"<message>\"`."),
    (NOT_HANDED_OVER.format(question="Sign in to the shop.", why="the box did not answer"),
     "Stealthbox could not hand your browser {browser} over to the owner, so the step for them in task.result.text "
     "was not asked: run `stealthbox hand-over {browser}` and do what its `next` says; once the owner is done and you "
     "have taken the browser back, send the message again with `stealthbox chat --task failedtask --message-id "
     "<new-message-id> \"<message>\"`."),
])
def test_a_run_the_box_would_not_hand_over_or_give_back_says_which_command_mends_it(run, api, text, expected):
    api.seed("failedtask", ("message", "caller", {"id": "m1", "text": "hi"}), ("started", "stealthbox", {"message": 2}))
    browser = api.store.state("failedtask").browser
    api.store.result("failedtask", 2, "failed", "browser", text.replace("{browser}", browser), [], 0.0, None)
    result = run("task", "failedtask", "--json")
    assert result.code == 1 and result.json["next"] == expected.format(browser=browser)


def test_a_task_held_by_a_hand_over_says_to_take_the_browser_back(run, api):
    api.seed("heldtask", ("message", "caller", {"id": "m1", "text": "work"}),
             ("started", "stealthbox", {"message": 2}))
    browser = api.store.state("heldtask").browser
    assert run("hand-over", browser, "--json").code == 0
    result = run("task", "heldtask", "--json")
    assert result.json["task"]["paused"] is True
    assert result.json["next"] == LEAVE_IT.replace(BROWSER, browser) + (
        f"The browser is handed over to the owner, so the task is held: once the owner is done run `stealthbox "
        f"take-back {browser}`, and the task carries on; then run `stealthbox wait heldtask`.")
    text = run("task", "heldtask").out
    assert "State: working (the owner has the browser)" in text
    assert "  the browser was handed over to the owner\n" in text
    taken_back = run("take-back", browser, "--json").json
    assert taken_back["next"] == (f"Your browser {browser} is no longer the owner's, and task heldtask is in it: run "
                                  f"`stealthbox task heldtask` and do what its `next` says.")
    assert run("task", "heldtask", "--json").json["task"]["paused"] is False
    assert "  the browser was taken back from the owner\n" in run("task", "heldtask").out


def test_task_shows_a_task(run, api):
    api.seed("donetask", ("message", "caller", {"id": "m1", "text": "hi"}),
             ("result", "stealthbox", {"message": 2, "outcome": "done", "why": None, "text": "ok", "files": [],
                                       "cost_usd": 0.5}))
    result = run("task", "donetask", "--json")
    assert result.code == 0 and result.json["task"]["id"] == "donetask"
    assert api.requests[-1]["path"] == "/v1/tasks/donetask"


def test_an_unknown_task_passes_the_api_error_through(run, api):
    result = run("task", "nosuchtask", "--json")
    assert result.code == 1
    assert result.json == {"ok": False, "error": "no task nosuchtask", "next": "stealthbox tasks"}


def waiting_task_the_owner_answers_first(api, task_id):
    """A task waiting on the caller, whose question the owner answers after the client has read it."""
    api.seed(task_id, ("message", "caller", {"id": "m1", "text": "ask caller"}),
             ("question", "stealthbox", {"message": 2, "for": "caller", "text": "Size?", "url": None,
                                         "cost_usd": 0}))

    def answer(request):
        if request["method"] == "POST" and request["path"].endswith("/messages"):
            api.before_request = None
            api.store.message(task_id, "owner-answer", "size 9", USER, 3)

    api.before_request = answer


def test_a_repeated_answer_gets_a_409_and_the_apis_words(chat, run, api):
    waiting_task_the_owner_answers_first(api, "answered")
    result = chat("--task", "answered", "size 10", "--json")
    assert result.code == 1
    assert result.json == {"ok": False, "error": "the user already answered that question", "next": None}
    waiting_task_the_owner_answers_first(api, "answeredagain")
    text = chat("--task", "answeredagain", "size 10")
    assert text.out == "" and text.err == "Error: the user already answered that question\n"


# Safe to run again: a bot's shell may kill the command and run it once more

def first_message_ids(api, task_id: str) -> list[tuple[str, str]]:
    return [(entry["id"], entry["text"]) for entry in api.store.entries(task_id) if entry["kind"] == "message"]


def test_the_same_command_with_both_ids_run_three_times_starts_one_run(chat, run, api):
    for _ in range(3):
        result = chat("--task", "my-errand-1", "--message-id", "goal-1", "finish", "--json")
        assert result.code == 0 and result.json["task"]["id"] == "my-errand-1", result.json
    assert first_message_ids(api, "my-errand-1") == [("goal-1", "finish")]
    assert api.pool.runs("my-errand-1") == [2]


def test_a_follow_up_named_with_a_message_id_is_sent_once_however_often_it_is_run(chat, run, api):
    chat("--task", "my-errand-2", "finish", "--json")
    for _ in range(3):
        result = chat("--task", "my-errand-2", "--message-id", "follow-up-1", "finish again", "--json")
        assert result.code == 0, result.json
    assert first_message_ids(api, "my-errand-2") == [("my-errand-2", "finish"), ("follow-up-1", "finish again")]
    assert api.pool.runs("my-errand-2") == [2, 5]


def test_the_create_run_again_while_its_message_works_or_waits_starts_nothing(chat, run, api):
    """A shell that cut the command off: the same goal again is that create, still at work."""
    for words in ("work", "ask caller"):
        task_id = f"errand-{words.replace(' ', '-')}"
        chat("--task", task_id, words, "--wait", "0.5", "--json")
        again = chat("--task", task_id, words, "--wait", "0", "--json")
        assert again.code == 0, again.json
        assert first_message_ids(api, task_id) == [(task_id, words)]
        assert api.pool.runs(task_id) == [2]


def test_the_message_sent_again_after_a_failed_run_runs_again(chat, run, api):
    """What `next` says after a failure: send the message again with chat --task."""
    failed = chat("--task", "errand-fails", "fail browser", "--json")
    assert failed.code == 1 and "chat --task errand-fails" in failed.json["next"]
    again = chat("--task", "errand-fails", "fail browser", "--json")
    assert again.code == 1 and again.json["task"]["result"]["why"] == "browser"
    assert [text for _, text in first_message_ids(api, "errand-fails")] == ["fail browser", "fail browser"]
    assert len(api.pool.runs("errand-fails")) == 2


def test_a_first_message_whose_question_was_answered_sent_again_is_a_new_message(chat, run, api):
    chat("--task", "errand-asks", "ask caller", "--json")
    chat("--task", "errand-asks", "finish: size 9", "--json")
    chat("--task", "errand-asks", "ask caller", "--wait", "0.5", "--json")
    assert [text for _, text in first_message_ids(api, "errand-asks")] == ["ask caller", "finish: size 9",
                                                                          "ask caller"]
    assert len(api.pool.runs("errand-asks")) == 3


def test_json_mode_is_one_object_in_a_real_process(run_process, api):
    result = run_process("chat", "--browser", api.browser(), "ask user", "--json")
    assert result.code == 0
    assert result.err == ""
    assert result.json["task"]["state"] == "waiting"


def test_an_unknown_failure_reason_is_refused(run, api):
    api.seed("oddtask", ("message", "caller", {"id": "m1", "text": "hi"}),
             ("result", "stealthbox", {"message": 2, "outcome": "failed", "why": "gremlins", "text": "x",
                                       "files": [], "cost_usd": 0}))
    result = run("task", "oddtask", "--json")
    assert result.code == 1
    assert "failure reason this client does not know: gremlins" in result.json["error"]


# The owner has not set the model key

def test_chat_without_a_model_key_exits_4_and_says_to_run_key(chat, run, api, fixed_ids):
    api.set_model_key(False)
    result = chat("finish", "--json")
    assert result.code == 4
    assert result.json == {"ok": False, "error": "the model key is not set", "next": "stealthbox key"}
    assert api.store.tasks() == []
    text = chat("finish")
    assert (text.code, text.out) == (4, "")
    assert text.err == "Error: the model key is not set\nNext: stealthbox key\n"


def test_a_message_to_a_task_without_a_model_key_exits_4(chat, run, api, fixed_ids):
    chat("finish", "--json")
    api.set_model_key(False)
    result = chat("--task", TASK_ID, "finish again", "--json")
    assert result.code == 4
    assert result.json == {"ok": False, "error": "the model key is not set", "next": "stealthbox key"}
    assert [entry["kind"] for entry in api.store.entries(TASK_ID)] == ["created", "message", "started", "result"]


# Getting a bot unstuck in its own browser

def test_a_new_task_needs_a_browser_of_the_bots(run, api):
    result = run("chat", "finish", "--json")
    assert result.code == 2 and api.requests == []
    assert "open one with `stealthbox open` and name it with --browser <id>" in result.json["error"]


def test_chat_starts_the_task_in_the_bots_browser_and_says_to_carry_on_in_it(chat, run, api):
    body = chat("--task", "help-one", "--message-id", "help-one-m1", "finish", "--json").json
    assert api.requests[1]["body"] == {"message": "finish", "message_id": "help-one-m1", "browser": BROWSER}
    assert body["task"]["browser"] == BROWSER
    assert body["next"] == HANDED_BACK + (
        "The answer is in task.result.text. The saved files are listed in task.result.files, in the folder "
        "task.files_folder on this computer. To follow up run `stealthbox chat --task help-one --message-id "
        "<new-message-id> \"<message>\"`; when you are finished run `stealthbox close-task help-one`.")


def test_while_a_task_works_in_a_browser_another_is_refused_there(chat, run, api):
    working = chat("--task", "help-one", "work", "--wait", "0", "--json").json
    assert working["next"] == LEAVE_IT + "The task is still working: run `stealthbox wait help-one` to keep waiting."
    asked = chat("--browser", BROWSER, "--task", "help-two", "ask caller", "--json")
    assert asked.json["ok"] is False and f"task help-one is already working in browser {BROWSER}" in asked.json["error"]


def test_a_follow_up_with_browser_names_it_so_the_api_can_refuse_another(chat, run, api):
    chat("--task", "help-one", "finish", "--json")
    chat("--browser", BROWSER, "--task", "help-one", "--message-id", "help-one-m2", "finish again", "--json")
    [follow_up] = [request for request in api.requests if request["method"] == "POST"]
    assert follow_up["body"] == {"id": "help-one-m2", "text": "finish again", "browser": BROWSER}


def test_a_browser_that_is_not_open_is_a_failure_that_says_so(run, api):
    result = run("chat", "--browser", browser_for("gone"), "finish", "--json")
    assert result.code == 1 and result.json["error"] == (f"no browser {browser_for('gone')} is open; open one with "
                                                         f"stealthbox open")
    assert result.json["next"] == "stealthbox open"


def test_chat_naming_another_browser_than_the_tasks_is_refused_not_ignored(chat, run, api):
    chat("--task", "help-one", "work", "--wait", "0", "--json")
    other = api.browser()
    result = chat("--browser", other, "--task", "help-one", "work", "--wait", "0", "--json")
    assert result.code == 1
    assert result.json["error"] == f"task help-one works in browser {BROWSER}, not in {other}"


# When the task's browser is gone

def test_a_run_whose_browser_closed_says_to_open_another_and_start_a_new_task(run, api):
    """Sending it again could never work: a task stays in the browser it started in."""
    api.seed("gonetask", ("message", "caller", {"id": "m1", "text": "finish"}),
             ("started", "stealthbox", {"message": 2}),
             ("result", "stealthbox", {"message": 2, "outcome": "failed", "why": "browser", "files": [],
                                       "cost_usd": 0, "text": BROWSER_CLOSED.format(browser=BROWSER)}))
    body = run("task", "gonetask", "--json").json
    assert body["next"] == (
        f"Your browser {BROWSER} is gone, and a task stays in the browser it started in: open a browser with "
        f"`stealthbox open` and start a new task in it with `stealthbox chat --browser <id> --task <new-task-id> "
        f"--message-id <new-message-id> \"<message>\"`.")


def test_a_run_in_a_browser_with_no_page_says_to_open_one_and_send_again(run, api):
    api.seed("nopage", ("message", "caller", {"id": "m1", "text": "finish"}),
             ("started", "stealthbox", {"message": 2}),
             ("result", "stealthbox", {"message": 2, "outcome": "failed", "why": "browser", "files": [],
                                       "cost_usd": 0,
                                       "text": "Stealthbox could not work in your browser: it has no page open. "
                                               "Nothing was done."}))
    assert run("task", "nopage", "--json").json["next"] == (
        f"Your browser {BROWSER} has no page open: open one in it and bring it to the front, then send the message "
        f"again with `stealthbox chat --task nopage --message-id <new-message-id> \"<message>\"`.")


def test_a_task_from_before_browsers_per_bot_waiting_for_the_owner_says_it_cannot_go_on(run, api):
    """Its log names no browser and its question is for the user: read, never a crash."""
    log = TaskLog(api.data.task("oldtask") / "log.jsonl")
    log.append("created", "caller", 1_700_000_000.0)
    log.append("message", "caller", 1_700_000_001.0, id="oldtask", text="Buy it", answers=None)
    log.append("started", "stealthbox", 1_700_000_002.0, message=2, site=None)
    log.append("question", "stealthbox", 1_700_000_003.0, message=2, **{"for": "user"}, text="Sign in.",
               url="http://127.0.0.1:8423/console#oldtask", cost_usd=0.0, site=None, remembered=[])
    api.store.logs["oldtask"], api.store.steps["oldtask"] = log, 0
    result = run("task", "oldtask", "--json")
    assert result.code == 0, result.out
    assert result.json["task"]["waiting"]["url"] == "http://127.0.0.1:8423/console#oldtask", "never #None"
    assert result.json["next"] == (
        "Task oldtask is from before browsers per bot and cannot go on: close it with `stealthbox close-task "
        "oldtask`, open a browser with `stealthbox open`, and start a new task in it with `stealthbox chat "
        "--browser <id> --task <new-task-id> --message-id <new-message-id> \"<message>\"`.")
    assert "Question for the owner:" in run("task", "oldtask").out
