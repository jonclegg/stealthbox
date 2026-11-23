"""chat, wait and task: every state a task can be in, in text and JSON, with the sentence the bot is told."""

import time

from types import SimpleNamespace

import pytest

from stealthbox.client import commands
from stealthbox.tasks.log import USER

TASK_ID = "00000000-0000-4000-8000-000000000001"
LOCAL_NOTE = ("The link opens only on the computer running Stealthbox; if the owner is elsewhere run "
              "`stealthbox share` first and do what its `next` says, then `stealthbox task {id}` for a link that "
              "works anywhere.")


def test_done_json(run, api, fixed_ids):
    result = run("chat", "finish", "--json")
    assert (result.code, result.err) == (0, "")
    body = result.json
    assert body["ok"] is True
    assert body["task"]["id"] == TASK_ID
    assert (body["task"]["state"], body["task"]["result"]["outcome"]) == ("stopped", "done")
    assert body["task"]["result"]["text"] == "The answer is 42."
    assert body["task"]["result"]["files"] == ["report.txt"]
    assert body["task"]["files_folder"] == f"/Users/owner/.stealthbox2/data/tasks/{TASK_ID}/files"
    assert body["next"] == (
        "The answer is in task.result.text. The saved files are listed in task.result.files, in the folder "
        "task.files_folder on this computer. To follow up run "
        f"`stealthbox chat --task {TASK_ID} --message-id <new-message-id> \"<message>\"`; when you are finished run "
        f"`stealthbox close {TASK_ID}`.")


def test_the_whole_conversation_is_in_the_task(run, api):
    entries = run("chat", "finish", "--json").json["task"]["entries"]
    assert [entry["kind"] for entry in entries] == ["created", "message", "started", "result"]


def test_a_task_is_started_with_a_put_and_the_token(run, api, fixed_ids):
    run("chat", "finish", "--json")
    first = api.requests[0]
    assert (first["method"], first["path"], first["body"]) == ("PUT", f"/v1/tasks/{TASK_ID}", {"message": "finish"})
    assert all(request["authorization"] == f"Bearer {api.token}" for request in api.requests)


def test_done_text(run, api, fixed_ids):
    result = run("chat", "finish")
    assert (result.code, result.err) == (0, "")
    assert result.out.startswith(f"Task {TASK_ID}\nState: stopped (done)\n")
    assert (f"Answer:\n  The answer is 42.\nFiles, in /Users/owner/.stealthbox2/data/tasks/{TASK_ID}/files:\n"
            f"  report.txt\n") in result.out
    assert api.token not in result.out + result.err


PASSWORD_NOTE = (" The console cannot be opened without the console password, even on this computer: if "
                 "`stealthbox status` shows `console_password_set` false, run `stealthbox password` and have the "
                 "owner choose one first.")


def test_waiting_for_the_user_with_a_local_link(run, api, fixed_ids):
    body = run("chat", "ask user", "--json").json
    assert body["ok"] is True
    assert body["task"]["state"] == "waiting"
    assert body["task"]["waiting"]["for"] == "user"
    assert body["next"] == (
        "Send the owner task.waiting.text and task.waiting.url in the same message, now: the link opens the task's "
        f"browser in the console, where they do it; when they tell you it is done, send `stealthbox chat --task {TASK_ID} "
        f"--message-id <new-message-id> \"<Done, carry on>\"` and then run `stealthbox wait {TASK_ID}`."
        + PASSWORD_NOTE + " " + LOCAL_NOTE.format(id=TASK_ID))


def test_waiting_for_the_user_with_a_link_that_works_anywhere(run, api, fixed_ids):
    """Asked while the console was this computer's only, the link is the share's once it is shared."""
    run("chat", "ask user", "--json")
    run("share")
    body = run("task", TASK_ID, "--json").json
    assert body["task"]["waiting"]["url"] == f"https://example.trycloudflare.com/console#{TASK_ID}"
    assert body["next"] == (
        "Send the owner task.waiting.text and task.waiting.url in the same message, now: the link opens the task's "
        f"browser in the console, where they do it; when they tell you it is done, send `stealthbox chat --task {TASK_ID} "
        f"--message-id <new-message-id> \"<Done, carry on>\"` and then run `stealthbox wait {TASK_ID}`." + PASSWORD_NOTE)


def test_waiting_for_the_user_with_no_link(run, api, fixed_ids):
    body = run("chat", "ask user nolink", "--json").json
    assert body["next"] == (
        f"Send the owner task.waiting.text now; when they tell you it is done, send `stealthbox chat --task {TASK_ID} "
        f"--message-id <new-message-id> \"<Done, carry on>\"` and then run `stealthbox wait {TASK_ID}`." + PASSWORD_NOTE)


def test_a_question_about_saving_a_login_says_how_to_get_a_fresh_link(run, api, fixed_ids):
    """The link in the question lasts 15 minutes and the question stays open as long as it takes."""
    body = run("chat", "ask user login", "--json").json
    assert body["task"]["site"] == "shop.example.com"
    assert ("then run `stealthbox wait " + TASK_ID + "`. The save-login link in the text expires after 15 minutes: "
            "if it has, run `stealthbox login-link shop.example.com` for a new one and send that.") in body["next"]
    plain = run("chat", "ask user", "--json").json
    assert "login-link" not in plain["next"]


def test_waiting_for_the_caller_then_the_answer(run, api, fixed_ids):
    body = run("chat", "ask caller", "--json").json
    assert body["task"]["waiting"]["for"] == "caller"
    assert body["next"] == (
        "Ask the owner the question in task.waiting.text and send their answer with "
        f"`stealthbox chat --task {TASK_ID} --message-id <new-message-id> \"<answer>\"`.")
    question_seq = body["task"]["waiting"]["seq"]
    answered = run("chat", "--task", TASK_ID, "finish: size 9", "--json").json
    assert answered["task"]["state"] == "stopped"
    posted = [request for request in api.requests if request["path"].endswith("/messages")][0]
    assert posted["body"]["answers"] == question_seq
    assert posted["body"]["text"] == "finish: size 9"
    assert posted["body"]["id"] not in ("first", TASK_ID)


def test_a_message_to_a_stopped_task_has_no_answers_field(run, api, fixed_ids):
    run("chat", "finish", "--json")
    run("chat", "--task", TASK_ID, "finish again", "--json")
    posted = [request for request in api.requests if request["path"].endswith("/messages")][0]
    assert "answers" not in posted["body"]


def test_every_message_gets_a_fresh_id(run, api, fixed_ids):
    run("chat", "ask caller", "--json")
    # Not the first message's text: that again, with no --message-id, is the create repeated.
    run("chat", "--task", TASK_ID, "ask caller again", "--json")
    run("chat", "--task", TASK_ID, "finish", "--json")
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
def test_a_failed_task_exits_1_with_advice_for_its_reason(run, api, fixed_ids, why):
    result = run("chat", f"fail {why}", "--json")
    body = result.json
    assert (result.code, body["ok"]) == (1, False)
    assert body["error"] == f"the task failed ({why}): It did not work."
    assert FAILURES[why] in body["next"]
    assert body["task"]["result"]["why"] == why
    assert result.err == ""


@pytest.mark.parametrize("words", ["finish", "ask caller", "cancel", "fail model", "fail browser", "fail interrupted",
                                   "fail error"])
def test_every_chat_next_tells_a_bot_to_run_names_its_message(run, api, words):
    """A shell may stop the command a bot runs next: with the message's id it is safe to run twice."""
    sentence = run("chat", words, "--json").json["next"]
    commands = [span for span in sentence.split("`") if span.startswith("stealthbox chat")]
    assert commands and all("--message-id <new-message-id>" in command for command in commands), sentence


def test_a_failed_task_in_text_mode(run, api, fixed_ids):
    result = run("chat", "fail model")
    assert result.code == 1
    assert "State: stopped (failed, model)" in result.out
    assert "Next: The model could not be reached" in result.out


def test_a_cancelled_task_exits_0(run, api, fixed_ids):
    result = run("chat", "cancel", "--json")
    assert result.code == 0
    assert result.json["task"]["result"]["outcome"] == "cancelled"
    assert "nothing more will happen" in result.json["next"]


def test_still_working_when_the_time_is_up(run, api, fixed_ids):
    started = time.monotonic()
    result = run("chat", "work", "--wait", "1", "--json")
    assert time.monotonic() - started < 5
    assert result.code == 0
    body = result.json
    assert body["task"]["state"] == "working"
    assert body["next"] == f"The task is still working: run `stealthbox wait {TASK_ID}` to keep waiting."
    polls = [request for request in api.requests if request["method"] == "GET"]
    assert all(int(poll["query"]["wait"]) <= 1 for poll in polls)


def test_wait_zero_returns_at_once(run, api, fixed_ids):
    result = run("chat", "finish", "--wait", "0", "--json")
    assert result.json["task"]["state"] == "working"
    gets = [request for request in api.requests if request["method"] == "GET"]
    assert [get["query"]["wait"] for get in gets] == ["0"]


def test_a_long_wait_polls_in_slices_of_at_most_25_seconds(run, api, fixed_ids, monkeypatch):
    moments = iter([0.0, 0.0, 30.0, 99.5, 101.0])
    monkeypatch.setattr(commands, "time", SimpleNamespace(monotonic=lambda: next(moments)))
    api.wait_scale = 0.01
    result = run("chat", "work", "--wait", "100", "--json")
    assert result.json["task"]["state"] == "working"
    waits = [int(request["query"]["wait"]) for request in api.requests if request["method"] == "GET"][1:]
    assert waits == [25, 25, 1]


def test_wait_continues_a_task(run, api, fixed_ids):
    run("chat", "finish", "--wait", "0", "--json")
    result = run("wait", TASK_ID, "--seconds", "5", "--json")
    assert result.json["task"]["state"] == "stopped"
    assert result.code == 0


def test_wait_on_a_working_task_says_to_wait_again(run, api):
    api.seed("workingtask", ("message", "caller", {"id": "m1", "text": "work"}))
    result = run("wait", "workingtask", "--seconds", "0", "--json")
    assert result.json["next"] == "The task is still working: run `stealthbox wait workingtask` to keep waiting."


def test_a_paused_task_says_the_owner_has_the_browser(run, api):
    api.seed("pausedtask", ("message", "caller", {"id": "m1", "text": "work"}), ("paused", "user", {}))
    body = run("task", "pausedtask", "--json").json
    assert body["task"]["paused"] is True
    assert body["next"].startswith("The task is paused and carries on once it is resumed")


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


def test_a_repeated_answer_gets_a_409_and_the_apis_words(run, api):
    waiting_task_the_owner_answers_first(api, "answered")
    result = run("chat", "--task", "answered", "size 10", "--json")
    assert result.code == 1
    assert result.json == {"ok": False, "error": "the user already answered that question", "next": None}
    waiting_task_the_owner_answers_first(api, "answeredagain")
    text = run("chat", "--task", "answeredagain", "size 10")
    assert text.out == "" and text.err == "Error: the user already answered that question\n"


# Safe to run again: a bot's shell may kill the command and run it once more

def first_message_ids(api, task_id: str) -> list[tuple[str, str]]:
    return [(entry["id"], entry["text"]) for entry in api.store.entries(task_id) if entry["kind"] == "message"]


def test_the_same_command_with_both_ids_run_three_times_starts_one_run(run, api):
    for _ in range(3):
        result = run("chat", "--task", "my-errand-1", "--message-id", "goal-1", "finish", "--json")
        assert result.code == 0 and result.json["task"]["id"] == "my-errand-1", result.json
    assert first_message_ids(api, "my-errand-1") == [("goal-1", "finish")]
    assert api.pool.runs("my-errand-1") == [2]


def test_a_follow_up_named_with_a_message_id_is_sent_once_however_often_it_is_run(run, api):
    run("chat", "--task", "my-errand-2", "finish", "--json")
    for _ in range(3):
        result = run("chat", "--task", "my-errand-2", "--message-id", "follow-up-1", "finish again", "--json")
        assert result.code == 0, result.json
    assert first_message_ids(api, "my-errand-2") == [("my-errand-2", "finish"), ("follow-up-1", "finish again")]
    assert api.pool.runs("my-errand-2") == [2, 5]


def test_the_create_run_again_while_its_message_works_or_waits_starts_nothing(run, api):
    """A shell that cut the command off: the same goal again is that create, still at work."""
    for words in ("work", "ask caller"):
        task_id = f"errand-{words.replace(' ', '-')}"
        run("chat", "--task", task_id, words, "--wait", "0.5", "--json")
        again = run("chat", "--task", task_id, words, "--wait", "0", "--json")
        assert again.code == 0, again.json
        assert first_message_ids(api, task_id) == [(task_id, words)]
        assert api.pool.runs(task_id) == [2]


def test_the_message_sent_again_after_a_failed_run_runs_again(run, api):
    """What `next` says after a failure: send the message again with chat --task."""
    failed = run("chat", "--task", "errand-fails", "fail browser", "--json")
    assert failed.code == 1 and "chat --task errand-fails" in failed.json["next"]
    again = run("chat", "--task", "errand-fails", "fail browser", "--json")
    assert again.code == 1 and again.json["task"]["result"]["why"] == "browser"
    assert [text for _, text in first_message_ids(api, "errand-fails")] == ["fail browser", "fail browser"]
    assert len(api.pool.runs("errand-fails")) == 2


def test_a_first_message_whose_question_was_answered_sent_again_is_a_new_message(run, api):
    run("chat", "--task", "errand-asks", "ask caller", "--json")
    run("chat", "--task", "errand-asks", "finish: size 9", "--json")
    run("chat", "--task", "errand-asks", "ask caller", "--wait", "0.5", "--json")
    assert [text for _, text in first_message_ids(api, "errand-asks")] == ["ask caller", "finish: size 9",
                                                                          "ask caller"]
    assert len(api.pool.runs("errand-asks")) == 3


def test_json_mode_is_one_object_in_a_real_process(run_process, api):
    result = run_process("chat", "ask user", "--json")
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

def test_chat_without_a_model_key_exits_4_and_says_to_run_key(run, api, fixed_ids):
    api.set_model_key(False)
    result = run("chat", "finish", "--json")
    assert result.code == 4
    assert result.json == {"ok": False, "error": "the model key is not set", "next": "stealthbox key"}
    assert api.store.tasks() == []
    text = run("chat", "finish")
    assert (text.code, text.out) == (4, "")
    assert text.err == "Error: the model key is not set\nNext: stealthbox key\n"


def test_a_message_to_a_task_without_a_model_key_exits_4(run, api, fixed_ids):
    run("chat", "finish", "--json")
    api.set_model_key(False)
    result = run("chat", "--task", TASK_ID, "finish again", "--json")
    assert result.code == 4
    assert result.json == {"ok": False, "error": "the model key is not set", "next": "stealthbox key"}
    assert [entry["kind"] for entry in api.store.entries(TASK_ID)] == ["created", "message", "started", "result"]


# Getting a bot that drives the main browser unstuck, in its own tab

TAB = "4F1C0A2B9D8E7F6A5B4C3D2E1F0A9B8C"


def test_chat_tab_starts_the_task_in_the_callers_tab_and_says_to_carry_on_in_it(run, api):
    api.pool.tabs.add(TAB)
    body = run("chat", "--tab", TAB, "--task", "help-one", "--message-id", "help-one-m1", "finish", "--json").json
    assert api.requests[1]["body"] == {"message": "finish", "message_id": "help-one-m1", "tab": TAB}
    assert body["task"]["tab"] == TAB
    assert body["next"] == (
        f"Your tab {TAB} is yours again: carry on in it from where task.result.text says it was left. The answer is "
        f"in task.result.text. The saved files are listed in task.result.files, in the folder task.files_folder on "
        f"this computer. To follow up run `stealthbox chat --task help-one --message-id <new-message-id> "
        f"\"<message>\"`; when you are finished run `stealthbox close help-one`.")


def test_while_a_task_works_or_waits_in_the_callers_tab_the_caller_is_told_to_leave_it_alone(run, api):
    api.pool.tabs.add(TAB)
    working = run("chat", "--tab", TAB, "--task", "help-one", "work", "--wait", "0", "--json").json
    assert working["next"] == (f"Do not touch your tab {TAB} until the task stops, and send no input to any tab of "
                               f"the main browser meanwhile: Stealthbox's agent is working in it, and input goes to "
                               f"whichever tab is in front. The task is still working: run `stealthbox wait help-one` "
                               f"to keep waiting.")
    asked = run("chat", "--tab", TAB, "--task", "help-two", "ask caller", "--json")
    assert asked.json["ok"] is False and "task help-one is already working in tab" in asked.json["error"]


def test_a_follow_up_with_tab_names_the_tab_so_the_api_can_refuse_another(run, api):
    api.pool.tabs.add(TAB)
    run("chat", "--tab", TAB, "--task", "help-one", "finish", "--json")
    run("chat", "--tab", TAB, "--task", "help-one", "--message-id", "help-one-m2", "finish again", "--json")
    [follow_up] = [request for request in api.requests if request["method"] == "POST"]
    assert follow_up["body"] == {"id": "help-one-m2", "text": "finish again", "tab": TAB}


def test_a_tab_the_main_browser_does_not_have_is_a_failure_that_says_so(run, api):
    result = run("chat", "--tab", TAB, "finish", "--json")
    assert result.code == 1 and result.json["error"].startswith(f"the main browser has no tab {TAB} open")


def test_chat_naming_another_tab_than_the_tasks_is_refused_not_ignored(run, api):
    api.pool.tabs.add(TAB)
    run("chat", "--tab", TAB, "--task", "help-one", "work", "--wait", "0", "--json")
    result = run("chat", "--tab", "0123456789ABCDEF", "--task", "help-one", "work", "--wait", "0", "--json")
    assert result.code == 1
    assert result.json["error"] == f"task help-one works in tab {TAB}, not in tab 0123456789ABCDEF"
