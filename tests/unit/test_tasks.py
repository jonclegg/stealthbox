"""Tasks: the log, the state folded from it, and the rules callers rely on."""

from __future__ import annotations

import json
import stat
import threading
import time

import pytest

from stealthbox.data import Data
from stealthbox.tasks.log import (
    CALLER, CANCELLED, DONE, FAILED, INTERRUPTED, STOPPED, USER, WAITING, WORKING, TaskLog, fold, view,
)
from stealthbox.tasks.store import NoSuchTask, Refused, TaskStore
from tests.support.fake_pool import browser_for


@pytest.fixture
def store(tmp_path):
    return TaskStore(Data(tmp_path))


def finish(store, task_id, message, text="Done."):
    store.started(task_id, message, None)
    store.result(task_id, message, DONE, None, text, [], 0.01, "example.com")


def ask(store, task_id, message, who=USER, text="Sign in, please."):
    store.started(task_id, message, None)
    store.question(task_id, message, who, text, "http://127.0.0.1:8423/console#" + task_id, 0.01, "example.com")


# Creating and repeating

def test_a_new_task_is_working_and_needs_a_run(store):
    accepted = store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    assert accepted.new and accepted.run == 2
    assert accepted.state.state == WORKING
    assert accepted.state.queued == (2,) and accepted.state.running is None
    assert accepted.state.message == "Find the price"


def test_the_same_create_again_runs_nothing_and_answers_the_same(store):
    first = store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    again = store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    assert not again.new and again.run is None
    assert again.state == first.state
    assert len(store.entries("task-one")) == 2


def test_the_same_id_with_another_message_is_refused(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    with pytest.raises(Refused, match="different message"):
        store.create("task-one", "Buy it", CALLER, browser=browser_for("task-one"))


@pytest.mark.parametrize("task_id", ["short", "has space", "x" * 65, "../../etc", "", "task-one\n"])
def test_a_bad_task_id_is_refused(store, task_id):
    """A trailing newline too: the file system takes it into the folder's name."""
    with pytest.raises(Refused, match="task id"):
        store.create(task_id, "Find the price", CALLER, browser=browser_for(task_id))


@pytest.mark.parametrize("message_id", ["message-1\n", "short"])
def test_a_bad_message_id_is_refused(store, message_id):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    with pytest.raises(Refused, match="message id"):
        store.message("task-one", message_id, "hello", CALLER)
    with pytest.raises(Refused, match="message id"):
        store.create("task-two", "Find the price", CALLER, message_id=message_id, browser=browser_for("task-two"))


@pytest.mark.parametrize("text", ["", "   ", None])
def test_a_message_needs_text(store, text):
    with pytest.raises(Refused, match="needs text"):
        store.create("task-one", text, CALLER, browser=browser_for("task-one"))


def test_a_task_nobody_made_is_not_found(store):
    with pytest.raises(NoSuchTask):
        store.state("task-none")
    with pytest.raises(NoSuchTask):
        store.message("task-none", "message-1", "hello", CALLER)


# A run's life

def test_a_run_that_finishes_stops_the_task_with_its_result(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    store.started("task-one", 2, None)
    assert store.state("task-one").running == 2
    store.result("task-one", 2, DONE, None, "It is $39.", ["prices.csv"], 0.012, "example.com")
    state = store.state("task-one")
    assert state.state == STOPPED and state.running is None
    assert state.result.outcome == DONE and state.result.text == "It is $39."
    assert state.result.files == ("prices.csv",) and state.result.cost_usd == 0.012
    assert state.site == "example.com"


def test_a_message_to_a_stopped_task_starts_a_new_run(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    finish(store, "task-one", 2)
    accepted = store.message("task-one", "message-2", "And the shipping?", CALLER)
    assert accepted.new and accepted.run == 5
    assert accepted.state.state == WORKING and accepted.state.result is None


def test_a_message_to_a_working_task_waits_its_turn(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    store.started("task-one", 2, None)
    accepted = store.message("task-one", "message-2", "In blue", CALLER)
    assert accepted.run == 4
    assert accepted.state.running == 2 and accepted.state.queued == (4,)
    store.result("task-one", 2, DONE, None, "Done.", [], 0.0, None)
    assert store.state("task-one").state == WORKING
    assert store.state("task-one").queued == (4,)


def test_the_same_message_again_runs_nothing(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    first = store.message("task-one", "message-2", "In blue", CALLER)
    again = store.message("task-one", "message-2", "In blue", CALLER)
    assert first.new and not again.new and again.run is None
    with pytest.raises(Refused, match="different text"):
        store.message("task-one", "message-2", "In red", CALLER)


# Questions and answers

def test_a_question_makes_the_task_wait_on_who_it_is_for(store):
    store.create("task-one", "Download my bill", CALLER, browser=browser_for("task-one"))
    ask(store, "task-one", 2)
    state = store.state("task-one")
    assert state.state == WAITING
    assert state.waiting.who == USER and state.waiting.text == "Sign in, please."
    assert state.waiting.url.endswith("#task-one") and state.waiting.seq == 4


def test_a_message_to_a_waiting_task_answers_its_question(store):
    store.create("task-one", "Download my bill", CALLER, browser=browser_for("task-one"))
    ask(store, "task-one", 2)
    accepted = store.message("task-one", "message-2", "Done, carry on", USER)
    assert accepted.run == 5 and accepted.state.state == WORKING
    assert store.entries("task-one")[-1]["answers"] == 4


def test_the_first_answer_wins_and_the_second_is_told_who_answered(store):
    store.create("task-one", "Download my bill", CALLER, browser=browser_for("task-one"))
    ask(store, "task-one", 2)
    store.message("task-one", "from-console", "Done, carry on", USER, answers=4)
    with pytest.raises(Refused, match="the user already answered"):
        store.message("task-one", "from-agent", "carry on", CALLER, answers=4)
    assert [entry["kind"] for entry in store.entries("task-one")].count("message") == 2


def test_answers_must_name_the_open_question(store):
    store.create("task-one", "Download my bill", CALLER, browser=browser_for("task-one"))
    ask(store, "task-one", 2)
    with pytest.raises(Refused, match="not the question"):
        store.message("task-one", "message-2", "carry on", CALLER, answers=3)
    store.message("task-one", "message-3", "carry on", CALLER)
    with pytest.raises(Refused, match="not a question"):
        store.message("task-one", "message-4", "carry on", CALLER, answers=99)


def test_two_answers_at_the_same_moment_run_once(store):
    store.create("task-one", "Download my bill", CALLER, browser=browser_for("task-one"))
    ask(store, "task-one", 2)
    outcomes = []
    barrier = threading.Barrier(8)

    def answer(number):
        barrier.wait()
        try:
            outcomes.append(store.message("task-one", f"answer-{number}", "carry on", CALLER, answers=4).run)
        except Refused:
            outcomes.append(None)

    threads = [threading.Thread(target=answer, args=(number,)) for number in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(outcome is not None for outcome in outcomes) == [False] * 7 + [True]


def test_a_question_for_the_caller(store):
    store.create("task-one", "Sign me in", CALLER, browser=browser_for("task-one"))
    ask(store, "task-one", 2, who=CALLER, text="What is the code they texted you?")
    assert store.state("task-one").waiting.who == CALLER
    assert view("task-one", store.state("task-one"), 0)["waiting"]["for"] == CALLER


# Stopping, taking over, closing

def test_stop_ends_messages_no_run_started(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    state = store.stop("task-one", CALLER)
    assert state.state == STOPPED and state.result.outcome == CANCELLED
    assert state.result.text == "Stopped before it started."


def test_stop_leaves_a_run_in_progress_for_the_pool_to_end(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    store.started("task-one", 2, None)
    store.message("task-one", "message-2", "In blue", CALLER)
    state = store.stop("task-one", USER)
    assert state.state == WORKING and state.running == 2 and state.queued == ()
    store.result("task-one", 2, CANCELLED, None, "Stopped.", [], 0.0, None)
    assert store.state("task-one").state == STOPPED


def test_stop_withdraws_a_question(store):
    store.create("task-one", "Download my bill", CALLER, browser=browser_for("task-one"))
    ask(store, "task-one", 2)
    state = store.stop("task-one", USER)
    assert state.state == STOPPED and state.waiting is None
    assert state.result.outcome == CANCELLED and state.result.text == "Stopped while it was waiting."


def test_stop_on_a_stopped_task_does_nothing(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    finish(store, "task-one", 2)
    before = store.entries("task-one")
    store.stop("task-one", CALLER)
    assert store.entries("task-one") == before


def test_pausing_holds_a_working_task_until_it_is_resumed(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    store.started("task-one", 2, None)
    assert store.pause("task-one").paused
    assert store.pause("task-one").paused
    assert [entry["kind"] for entry in store.entries("task-one")].count("paused") == 1
    assert not store.resume("task-one").paused


def test_nothing_to_pause_when_no_run_is_working(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    finish(store, "task-one", 2)
    with pytest.raises(Refused, match="^there is nothing running to pause$"):
        store.pause("task-one")


def test_a_run_that_ends_while_paused_is_not_paused_any_more(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    store.started("task-one", 2, None)
    store.pause("task-one")
    store.result("task-one", 2, DONE, None, "Done.", [], 0.0, None)
    store.message("task-one", "message-2", "Again", CALLER)
    assert not store.state("task-one").paused


def test_a_closed_task_leaves_the_list_and_takes_no_messages(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    store.create("task-two", "Find the hours", CALLER, browser=browser_for("task-two"))
    finish(store, "task-one", 2)
    store.close("task-one", USER)
    assert [task_id for task_id, _, _ in store.tasks()] == ["task-two"]
    with pytest.raises(Refused, match="closed"):
        store.message("task-one", "message-2", "Again", CALLER)


def test_closing_a_waiting_task_withdraws_its_question(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    store.started("task-one", 2, None)
    store.question("task-one", 2, USER, "Sign in, please", "http://127.0.0.1:8423/console#task-one", 0.01, None)
    assert store.state("task-one").state == WAITING
    state = store.close("task-one", CALLER)
    assert state.closed and state.state == STOPPED and state.waiting is None
    assert state.result.outcome == CANCELLED and state.result.text == "Closed while it was waiting."
    assert [entry["kind"] for entry in store.entries("task-one")][-2:] == ["result", "closed"]


def test_a_working_task_must_be_stopped_before_it_is_closed(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    with pytest.raises(Refused, match="stop the task"):
        store.close("task-one", USER)


def test_tasks_list_the_one_that_changed_last_first(tmp_path):
    now = [1000.0]
    store = TaskStore(Data(tmp_path), clock=lambda: now[0])
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    now[0] = 2000.0
    store.create("task-two", "Find the hours", CALLER, browser=browser_for("task-two"))
    assert [task_id for task_id, _, _ in store.tasks()] == ["task-two", "task-one"]
    now[0] = 3000.0
    store.started("task-one", 2, None)
    assert [task_id for task_id, _, _ in store.tasks()] == ["task-one", "task-two"]


# Restarts

def test_a_restart_ends_work_in_progress_as_failed_and_keeps_questions(tmp_path):
    before = TaskStore(Data(tmp_path))
    before.create("task-running", "Check out", CALLER, browser=browser_for("task-running"))
    before.started("task-running", 2, None)
    before.message("task-running", "message-2", "And a receipt", CALLER)
    before.create("task-queued", "Find the price", CALLER, browser=browser_for("task-queued"))
    before.create("task-waiting", "Download my bill", CALLER, browser=browser_for("task-waiting"))
    ask(before, "task-waiting", 2)
    before.create("task-done", "Find the hours", CALLER, browser=browser_for("task-done"))
    finish(before, "task-done", 2)

    after = TaskStore(Data(tmp_path))
    assert sorted(after.recover()) == ["task-queued", "task-running"]
    running = after.state("task-running")
    assert running.state == STOPPED and running.result.outcome == FAILED and running.result.why == INTERRUPTED
    assert "Nothing was retried" in running.result.text
    assert [entry["from"] for entry in after.entries("task-running")[-2:]] == ["system", "system"]
    assert after.state("task-queued").result.why == INTERRUPTED
    assert after.state("task-waiting").state == WAITING
    assert after.state("task-waiting").waiting.text == "Sign in, please."
    assert after.state("task-done").result.outcome == DONE
    assert TaskStore(Data(tmp_path)).recover() == []


def test_a_line_a_crash_cut_short_is_dropped_and_the_log_goes_on(tmp_path):
    store = TaskStore(Data(tmp_path))
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    path = tmp_path / "tasks" / "task-one" / "log.jsonl"
    with open(path, "a") as handle:
        handle.write('{"seq":3,"time":1.0,"kind":"sta')
    again = TaskStore(Data(tmp_path))
    again.recover()
    again.note("task-one", "The task's browser was closed.")
    entries = [json.loads(line) for line in path.read_text().splitlines()]
    assert [entry["seq"] for entry in entries] == [1, 2, 3, 4]
    assert entries[2]["kind"] == "result" and entries[3]["kind"] == "note"


def test_an_entry_is_on_disk_before_the_call_returns(tmp_path):
    store = TaskStore(Data(tmp_path))
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    path = tmp_path / "tasks" / "task-one" / "log.jsonl"
    assert len(path.read_text().splitlines()) == 2
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


# Waiting

def test_wait_answers_as_soon_as_an_entry_arrives(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    threading.Timer(0.1, lambda: store.started("task-one", 2, None)).start()
    began = time.monotonic()
    state = store.wait("task-one", after=2, seconds=5)
    assert state.running == 2 and time.monotonic() - began < 2


def test_wait_gives_up_when_the_time_is_up(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    began = time.monotonic()
    state = store.wait("task-one", after=2, seconds=0.2)
    assert state.seq == 2 and 0.15 < time.monotonic() - began < 2


def test_wait_does_not_wait_when_there_is_already_news(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    began = time.monotonic()
    store.wait("task-one", after=0, seconds=5)
    assert time.monotonic() - began < 1


def test_a_step_wakes_a_wait_for_steps_but_not_one_for_entries_alone(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    store.started("task-one", 2, None)
    threading.Timer(0.1, lambda: store.step_recorded("task-one")).start()
    began = time.monotonic()
    store.wait("task-one", after=3, seconds=5, steps_after=0)
    assert store.steps_of("task-one") == 1 and time.monotonic() - began < 2
    began = time.monotonic()
    store.wait("task-one", after=3, seconds=0.3)
    assert time.monotonic() - began >= 0.25
    # Steps are no task change: the list does not move for them.
    assert store.changes == 3


def test_the_steps_on_disk_are_counted_at_a_restart(tmp_path):
    before = TaskStore(Data(tmp_path))
    before.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    steps = tmp_path / "tasks" / "task-one" / "steps.jsonl"
    # Two whole steps, and a third the agent was still writing.
    steps.write_text('{"number": 1}\n{"number": 2}\n{"numb')
    after = TaskStore(Data(tmp_path))
    after.recover()
    assert after.steps_of("task-one") == 2 and after.tasks()[0][2] == 2


def test_a_tasks_site_is_known_when_its_run_starts_on_one(store):
    store.create("task-one", "Open shop.example and find boots", CALLER, browser=browser_for("task-one"))
    store.started("task-one", 2, "shop.example")
    assert store.entries("task-one")[-1]["site"] == "shop.example" and store.state("task-one").site == "shop.example"
    # Where the run ended wins.
    store.result("task-one", 2, DONE, None, "Done.", [], 0.0, "www.shop.example")
    assert store.state("task-one").site == "www.shop.example"
    store.message("task-one", "message-2", "And the socks", CALLER)
    store.started("task-one", 5, None)
    assert store.state("task-one").site == "www.shop.example"


def test_the_change_counter_moves_with_every_entry(store):
    assert store.wait_for_change(after=0, seconds=0.05) == 0
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    assert store.changes == 2
    threading.Timer(0.1, lambda: store.started("task-one", 2, None)).start()
    assert store.wait_for_change(after=2, seconds=5) == 3


# The log itself

def test_the_log_refuses_an_entry_from_the_wrong_sender(tmp_path):
    log = TaskLog(tmp_path / "log.jsonl")
    log.append("created", CALLER, 1.0)
    with pytest.raises(ValueError, match="cannot come from"):
        log.append("result", CALLER, 2.0, message=2, outcome=DONE, text="x")
    with pytest.raises(ValueError, match="cannot come from"):
        log.append("paused", CALLER, 2.0)


def test_fold_needs_the_created_entry_first():
    with pytest.raises(ValueError, match="created"):
        fold([])
    with pytest.raises(ValueError, match="created"):
        fold([{"seq": 1, "time": 1.0, "kind": "message", "from": CALLER, "id": "m", "text": "x"}])


def test_a_task_with_no_message_yet_is_stopped_without_a_result():
    state = fold([{"seq": 1, "time": 1.0, "kind": "created", "from": CALLER}])
    assert state.state == STOPPED and state.result is None and state.message is None


def test_the_view_is_the_documented_shape(store):
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    finish(store, "task-one", 2, "It is $39.")
    task = view("task-one", store.state("task-one"), 4, store.entries("task-one", after=3))
    assert set(task) == {"id", "state", "paused", "closed", "site", "message", "browser", "created", "updated", "seq",
                         "steps", "waiting", "result", "entries"}
    assert task["state"] == "stopped" and task["waiting"] is None and task["closed"] is False and task["steps"] == 4
    assert task["result"] == {"outcome": "done", "why": None, "text": "It is $39.", "files": [], "cost_usd": 0.01}
    assert [entry["kind"] for entry in task["entries"]] == ["result"]
    assert "entries" not in view("task-one", store.state("task-one"), 4)
    store.close("task-one", CALLER)
    assert view("task-one", store.state("task-one"), 4)["closed"] is True


def test_a_run_cannot_start_for_a_message_that_was_stopped_first(tmp_path):
    # Checked and written together: a stop landing between the pool's check and its start
    # would otherwise log a run for a message that already has its result.
    store = TaskStore(Data(tmp_path))
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    store.stop("task-one", CALLER)
    assert store.started("task-one", 2, None) is False
    assert [entry["kind"] for entry in store.entries("task-one")] == ["created", "message", "stop", "result"]
    store.message("task-one", "message-2", "Again", CALLER)
    assert store.started("task-one", 5, None) is True and store.started("task-one", 5, None) is False


def test_what_the_model_remembered_is_kept_with_each_question_and_result_and_read_back_once_each(tmp_path):
    store = TaskStore(Data(tmp_path))
    store.create("task-one", "Find the price", CALLER, browser=browser_for("task-one"))
    store.started("task-one", 2, None)
    store.question("task-one", 2, USER, "Sign in, please.", None, 0.0, None, remembered=["The kettle is $25"])
    store.message("task-one", "message-2", "Done", USER)
    store.started("task-one", 5, None)
    store.result("task-one", 5, DONE, None, "Bought.", [], 0.0, None,
                 remembered=["Cart has 2 items", "The kettle is $25"])
    assert store.entries("task-one")[3]["remembered"] == ["The kettle is $25"]
    assert store.remembered("task-one") == ["The kettle is $25", "Cart has 2 items"]
    assert TaskStore(Data(tmp_path)).recover() == [] and store.remembered("task-one")[0] == "The kettle is $25"


# A task in a bot's browser

def test_a_task_keeps_its_browser_in_its_created_entry_and_its_state(store):
    browser = browser_for("task-one")
    store.create("task-one", "Press and hold the button", CALLER, browser=browser)
    assert store.entries("task-one")[0]["browser"] == browser
    assert store.state("task-one").browser == browser and view("task-one", store.state("task-one"), 0)["browser"] == browser


@pytest.mark.parametrize("browser", ["b_short", "4F1C0A2B9D8E7F6A5B4C3D2E1F0A9B8C", "b_" + "a" * 21 + "-"])
def test_a_task_needs_a_browser_id(store, browser):
    with pytest.raises(Refused, match="a browser id is b_ and 22 letters and digits"):
        store.create("task-one", "Find the price", CALLER, browser=browser)


def test_one_help_run_at_a_time_works_or_waits_in_a_browser(store):
    browser = browser_for("shared")
    store.create("task-one", "Press and hold the button", CALLER, browser=browser)
    with pytest.raises(Refused, match=f"task task-one is already working in browser {browser}"):
        store.create("task-two", "Tick the box", CALLER, browser=browser)
    assert store.helping(browser) == "task-one"
    ask(store, "task-one", 2, who=CALLER)
    with pytest.raises(Refused, match="already working in browser"):
        store.create("task-two", "Tick the box", CALLER, browser=browser)
    store.message("task-one", "message-2", "The blue one", CALLER)
    finish(store, "task-one", 5)
    assert store.helping(browser) is None
    assert store.create("task-two", "Tick the box", CALLER, browser=browser).new
    with pytest.raises(Refused, match="task task-two is already working in browser"):
        store.message("task-one", "message-3", "Once more", CALLER)
    # Another bot's browser is no matter.
    assert store.create("task-three", "Find the price", CALLER, browser=browser_for("other")).new


def test_the_same_create_again_must_name_the_same_browser(store):
    store.create("task-one", "Press and hold the button", CALLER, browser=browser_for("one"))
    assert not store.create("task-one", "Press and hold the button", CALLER, browser=browser_for("one")).new
    with pytest.raises(Refused, match="already exists in browser"):
        store.create("task-one", "Press and hold the button", CALLER, browser=browser_for("two"))


def test_a_message_naming_a_browser_goes_only_to_the_task_in_that_browser(store):
    browser = browser_for("one")
    store.create("task-one", "Press and hold the button", CALLER, browser=browser)
    finish(store, "task-one", 2)
    assert store.message("task-one", "message-2", "Once more", CALLER, browser=browser).new
    finish(store, "task-one", 5)
    with pytest.raises(Refused, match=f"task task-one works in browser {browser}, not in {browser_for('two')}"):
        store.message("task-one", "message-3", "Again", CALLER, browser=browser_for("two"))


def test_a_closed_task_helps_in_no_browser(store):
    browser = browser_for("one")
    store.create("task-one", "Press and hold the button", CALLER, browser=browser)
    ask(store, "task-one", 2, who=CALLER)
    store.close("task-one", CALLER)
    assert store.helping(browser) is None


def test_anything_else_the_console_lists_moves_the_change_counter(store):
    before = store.changes
    store.note_change()
    assert store.wait_for_change(before, 0) == before + 1
