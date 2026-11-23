"""One task's browser, its run worked by a stand-in for the agent: what the run is given (the
conversation, what was remembered, the note when its browser was closed), how each outcome
is logged, stop and take-over, and the worker that dies taking the process with it."""

from __future__ import annotations

import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from stealthbox import data as data_module
from stealthbox.agent.notebook import Notebook
from stealthbox.agent.types import ASK_CALLER, ASK_USER, CANCELLED, DONE, FAILED, Outcome
from stealthbox.config import Config
from stealthbox.data import Data
from stealthbox.logins import Logins
from stealthbox.pool import browser as browser_module
from stealthbox.pool.box import BoxError
from stealthbox.pool.browser import NEW_TAB, Services, TabUnreachable, TaskBrowser, report, site_in_message
from stealthbox.tasks.log import (
    BROWSER, CALLER, COST_CAP, ERROR, INTERRUPTED, MODEL, REPORTED, STEP_CAP, STUCK, USER,
)
from stealthbox.tasks.store import TaskStore

ROOT = Path(__file__).resolve().parents[2]
WHYS = (REPORTED, STUCK, STEP_CAP, COST_CAP, MODEL, BROWSER, INTERRUPTED, ERROR)


def console_link(task_id: str) -> str:
    return f"http://127.0.0.1:8423/console#{task_id}"


class Page:
    def __init__(self):
        self.closed = False

    def is_closed(self) -> bool:
        return self.closed


class Surface:
    def __init__(self):
        self.page = Page()

    def use(self, page) -> None:
        self.page = page


class Hold:
    def __init__(self):
        self.closed = False

    def stop_scripts(self):
        pass

    def close(self):
        self.closed = True


class Box:
    def __init__(self):
        self.holds = []
        self.listing: dict[str, str] = {}

    def cookies(self, key):
        return []

    def tabs(self):
        return self.listing

    def hold_tab(self, key, target):
        assert key is None, "the caller's tab is in the main browser"
        self.holds.append(Hold())
        return self.holds[-1]

    def set_cookies(self, key, cookies):
        raise AssertionError("no cookie changed")


class Owner:
    def watched(self, key):
        return False

    def keys(self):
        return set()

    def closed(self, browser):
        pass


@pytest.fixture
def store(tmp_path):
    return TaskStore(Data(tmp_path / "data"))


@pytest.fixture
def browser(tmp_path, store, monkeypatch):
    data = store.data
    services = Services(config=Config(data_dir=data.root), data=data, store=store, box=Box(), model=None,
                        surfaces=None, logins=Logins(data), notebook=Notebook(data), login_link=lambda site: "",
                        console_link=console_link)
    made = TaskBrowser("s_task-one", "task-one", None, services, Owner())
    made.surface = Surface()
    made.jobs = []
    monkeypatch.setattr(made, "connect", lambda site: made.surface.page)
    return made


def plays(monkeypatch, browser, *outcomes):
    """The agent's work, as a list of outcomes or functions of the job."""
    remaining = list(outcomes)

    def work(job):
        browser.jobs.append(job)
        outcome = remaining.pop(0)
        return outcome(job) if callable(outcome) else outcome
    monkeypatch.setattr(browser_module, "work", work)


def entries(store, kind):
    return [entry for entry in store.entries("task-one") if entry["kind"] == kind]


def test_a_run_is_given_the_message_who_sent_it_and_the_conversation_before_it(browser, store, monkeypatch):
    plays(monkeypatch, browser, Outcome(kind=ASK_CALLER, text="Which size?"), Outcome(kind=DONE, text="Ordered."))
    store.create("task-one", "Buy a kettle", CALLER)
    browser._run(2)
    store.message("task-one", "message-2", "Large", USER)
    browser._run(5)
    first, second = browser.jobs
    assert (first.message, first.sender, first.message_seq, first.conversation) == ("Buy a kettle", CALLER, 2, [
        store.entries("task-one")[0]])
    assert (second.message, second.sender) == ("Large", USER)
    assert [entry["kind"] for entry in second.conversation] == ["created", "message", "started", "question"]
    assert [entry["kind"] for entry in store.entries("task-one")][-2:] == ["started", "result"]


def test_a_run_starts_on_the_site_its_message_names_and_each_step_wakes_the_tasks_waiters(browser, store, monkeypatch):
    def two_steps(job):
        assert store.state("task-one").site == "shop.example"
        for _ in range(2):
            job.on_step(None)
        return Outcome(kind=DONE, text="Found them.")
    plays(monkeypatch, browser, two_steps)
    store.create("task-one", "Find boots on https://www.shop.example/women", CALLER)
    browser._run(2)
    assert entries(store, "started")[0]["site"] == "shop.example" and store.steps_of("task-one") == 2


def test_what_the_model_remembered_is_given_to_every_later_message(browser, store, monkeypatch):
    plays(monkeypatch, browser, Outcome(kind=DONE, text="Found it.", remembered=("The kettle is $25",)),
          Outcome(kind=ASK_USER, text="Sign in.", remembered=("Cart has 2 items", "The kettle is $25")),
          Outcome(kind=DONE, text="Bought."))
    store.create("task-one", "Find a kettle", CALLER)
    browser._run(2)
    store.message("task-one", "message-2", "Buy it", CALLER)
    browser._run(5)
    store.message("task-one", "message-3", "Done, carry on", USER)
    browser._run(8)
    assert [job.remembered for job in browser.jobs] == [
        [], ["The kettle is $25"], ["The kettle is $25", "Cart has 2 items"]]
    assert entries(store, "result")[0]["remembered"] == ["The kettle is $25"]


def test_a_run_in_a_browser_new_since_the_last_one_is_told_it_starts_in_a_new_tab(browser, store, monkeypatch):
    plays(monkeypatch, browser, Outcome(kind=DONE, text="One."), Outcome(kind=DONE, text="Two."),
          Outcome(kind=DONE, text="Three."))
    store.create("task-one", "Find a kettle", CALLER)
    browser.fresh = True
    browser._run(2)
    assert entries(store, "note") == [], "a task's first run has nothing to have lost"
    store.message("task-one", "message-2", "And a teapot", CALLER)
    browser.fresh = True   # its browser was closed under it, and this one is new
    browser._run(5)
    note = entries(store, "note")[0]
    assert note["text"] == NEW_TAB and note["seq"] > 5
    assert browser.jobs[1].conversation[-1] == note, "logged first, so the model is shown it"
    store.message("task-one", "message-3", "And a cup", CALLER)
    browser._run(9)
    assert len(entries(store, "note")) == 1, "the same browser the next time: no note"


@pytest.mark.parametrize("kind, who, url", [(ASK_USER, USER, console_link("task-one")), (ASK_CALLER, CALLER, None)])
def test_an_ask_becomes_a_question_for_its_person(store, kind, who, url):
    store.create("task-one", "Buy a kettle", CALLER)
    store.started("task-one", 2, None)
    report(store, "task-one", 2, Outcome(kind=kind, text="Over to you.", cost_usd=0.02, site="shop.example",
                                         remembered=("a fact",)), console_link)
    question = entries(store, "question")[0]
    assert {key: question[key] for key in ("message", "for", "text", "url", "cost_usd", "site", "remembered")} == {
        "message": 2, "for": who, "text": "Over to you.", "url": url, "cost_usd": 0.02, "site": "shop.example",
        "remembered": ["a fact"]}
    assert store.state("task-one").state == "waiting"


@pytest.mark.parametrize("kind, why, logged", [(DONE, None, None), (CANCELLED, None, None)]
                         + [(FAILED, why, why) for why in WHYS] + [(FAILED, None, ERROR)])
def test_every_other_outcome_becomes_a_result(store, kind, why, logged):
    store.create("task-one", "Buy a kettle", CALLER)
    store.started("task-one", 2, None)
    report(store, "task-one", 2, Outcome(kind=kind, text="Over.", why=why, files=("downloads/a.csv",),
                                         cost_usd=0.03, site="shop.example"), console_link)
    result = store.state("task-one").result
    assert (result.outcome, result.why, result.text, result.files, result.cost_usd) == (
        kind, logged, "Over.", ("downloads/a.csv",), 0.03)


def test_a_message_stopped_before_its_run_started_is_never_worked(browser, store, monkeypatch):
    plays(monkeypatch, browser)
    store.create("task-one", "Buy a kettle", CALLER)
    store.stop("task-one", CALLER)
    browser._run(2)
    assert browser.jobs == [] and entries(store, "started") == []
    assert store.state("task-one").result.outcome == CANCELLED


def test_stop_mid_run_ends_it_cancelled(browser, store, monkeypatch):
    def until_cancelled(job):
        while not job.controls.cancelled:
            time.sleep(0.01)
        return Outcome(kind=CANCELLED, text="Stopped before it was done.")
    plays(monkeypatch, browser, until_cancelled)
    store.create("task-one", "Buy a kettle", CALLER)
    run = threading.Thread(target=browser._run, args=(2,))
    run.start()
    while not browser.jobs:
        time.sleep(0.01)
    store.stop("task-one", CALLER)
    browser.stop_run()
    run.join(5)
    assert store.state("task-one").result.outcome == CANCELLED and browser.controls is None


def test_a_run_started_while_its_task_is_taken_over_starts_held_and_is_handed_back(browser, store, monkeypatch):
    seen = []

    def held(job):
        seen.append(job.controls.paused)
        browser.pause_run(False)
        seen.append(job.controls.paused)
        return Outcome(kind=DONE, text="Done.")
    plays(monkeypatch, browser, held)
    store.create("task-one", "Buy a kettle", CALLER)
    store.pause("task-one")
    browser._run(2)
    assert seen == [True, False]


def test_a_broken_browser_or_a_bug_ends_the_run_and_not_the_worker(browser, store, monkeypatch):
    from patchright.sync_api import Error as PlaywrightError

    def broken(job):
        raise PlaywrightError("Target page, context or browser has been closed")

    def bug(job):
        raise KeyError("observation")
    plays(monkeypatch, browser, broken, bug)
    store.create("task-one", "Buy a kettle", CALLER)
    browser._run(2)
    assert (store.state("task-one").result.why, store.state("task-one").result.text) == (
        BROWSER, "The browser stopped answering: Target page, context or browser has been closed")
    store.message("task-one", "message-2", "Again", CALLER)
    browser._run(5)
    result = store.state("task-one").result
    assert result.why == ERROR and "observation" not in result.text and "internal error" in result.text


def test_a_run_cut_off_by_a_clean_stop_is_left_for_the_restart_to_end(browser, store, monkeypatch):
    plays(monkeypatch, browser, Outcome(kind=CANCELLED, text="Stopped before it was done."))
    store.create("task-one", "Buy a kettle", CALLER)
    browser.shutting_down = True
    browser._run(2)
    assert entries(store, "result") == [] and store.state("task-one").running == 2


def test_the_site_a_message_names_opens_its_browser_on_that_sites_egress():
    assert site_in_message("Open shop.example and find boots") == "shop.example"
    assert site_in_message("Look at https://www.shop.example/us/en/ please") == "shop.example"
    assert site_in_message("Email amy@example.com the report.pdf") is None
    assert site_in_message("Find a kettle") is None


WORKER_THAT_DIES = textwrap.dedent("""
    import sys, time
    sys.path[:0] = [{closed!r}, {root!r}]
    from stealthbox.config import Config
    from stealthbox.data import Data
    from stealthbox.pool.browser import RunMessage, Services, TaskBrowser
    from stealthbox.tasks.store import TaskStore

    class FullDisk(TaskStore):
        def started(self, task_id, message, site):
            raise OSError(28, "No space left on device")

    class Owner:
        def watched(self, key): return False
        def keys(self): return set()
        def closed(self, browser): pass

    data = Data({data!r})
    store = FullDisk(data)
    store.create("task-one", "Buy a kettle", "caller")
    services = Services(config=Config(data_dir=data.root), data=data, store=store, box=None, model=None,
                        surfaces=None, logins=None, notebook=None, login_link=None, console_link=None)
    browser = TaskBrowser("s_task-one", "task-one", None, services, Owner())
    browser.start()
    browser.put(RunMessage(2))
    time.sleep(30)
    print("the process outlived its worker")
""")


def test_a_worker_that_dies_takes_the_whole_process_down(tmp_path):
    # A box once queued runs for a day and ran none: the API answered, its worker was gone.
    script = WORKER_THAT_DIES.format(closed=str(ROOT / "closed"), root=str(ROOT), data=str(tmp_path / "data"))
    process = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60)
    assert process.returncode == 1
    assert "worker died; exiting so the supervisor starts the API again" in process.stderr
    assert "No space left on device" in process.stderr and "outlived" not in process.stdout


HOUSEKEEPING_THAT_DIES = textwrap.dedent("""
    import sys, time
    sys.path[:0] = [{closed!r}, {root!r}]
    from stealthbox.config import Config
    from stealthbox.data import Data
    from stealthbox.pool.pool import TaskPool
    from stealthbox.tasks.store import TaskStore

    def memory():
        raise FileNotFoundError("/sys/fs/cgroup/memory.current")

    config = Config(data_dir=Data({data!r}).root, pool_check_seconds=0.05)
    pool = TaskPool(config, TaskStore(Data(config.data_dir)), None, None, memory)
    pool.start()
    time.sleep(30)
    print("the process outlived its housekeeping")
""")


def test_the_pools_housekeeping_dying_takes_the_whole_process_down(tmp_path):
    script = HOUSEKEEPING_THAT_DIES.format(closed=str(ROOT / "closed"), root=str(ROOT), data=str(tmp_path / "data"))
    process = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60)
    assert process.returncode == 1 and "housekeeping died" in process.stderr


def test_a_runs_files_are_handed_to_the_data_folders_owner_when_it_ends(browser, store, monkeypatch):
    """As root with a data folder the owner owns: what the run saved is theirs to open."""
    given = []
    monkeypatch.setattr(data_module.os, "geteuid", lambda: 0)
    monkeypatch.setattr(data_module.os, "chown", lambda path, uid, gid, **options: given.append(str(path)))

    def saves(job):
        (job.folder / "files" / "downloads").mkdir(parents=True)
        (job.folder / "files" / "downloads" / "report.csv").write_text("x\n")
        return Outcome(kind=DONE, text="Saved.", files=("downloads/report.csv",))
    plays(monkeypatch, browser, saves)
    store.create("task-one", "Get the report", CALLER)
    browser._run(2)
    assert str(store.data.task("task-one") / "files" / "downloads" / "report.csv") in given
    assert entries(store, "result")[0]["outcome"] == DONE and entries(store, "note") == []


def test_files_the_system_will_not_hand_over_are_a_note_and_the_run_ends_as_it_did(browser, store, monkeypatch):
    monkeypatch.setattr(data_module.os, "geteuid", lambda: 0)

    def refuse(path, uid, gid, **options):
        raise PermissionError(1, "Operation not permitted", str(path))
    monkeypatch.setattr(data_module.os, "chown", refuse)
    plays(monkeypatch, browser, Outcome(kind=DONE, text="Saved."))
    store.create("task-one", "Get the report", CALLER)
    browser._run(2)
    [note] = entries(store, "note")
    assert "could not be handed to the owner" in note["text"] and "Operation not permitted" in note["text"]
    assert entries(store, "result")[0]["outcome"] == DONE


# A task in the caller's own tab of the main browser

TAB = "4F1C0A2B9D8E7F6A5B4C3D2E1F0A9B8C"


@pytest.fixture
def helper(tmp_path, store, monkeypatch):
    data = store.data
    services = Services(config=Config(data_dir=data.root), data=data, store=store, box=Box(), model=None,
                        surfaces=None, logins=Logins(data), notebook=Notebook(data), login_link=lambda site: "",
                        console_link=console_link)
    made = TaskBrowser("s_task-one", "task-one", TAB, services, Owner())
    made.surface = Surface()
    made.jobs = []
    monkeypatch.setattr(made, "connect", lambda site: made.surface.page)
    monkeypatch.setattr(browser_module, "page_url", lambda page: "https://shop.example/checkout")
    return made


def test_a_run_in_a_tab_works_there_and_says_the_tab_is_left_open_where_it_stopped(helper, store, monkeypatch):
    plays(monkeypatch, helper, Outcome(kind=DONE, text="Held the button; the check passed."))
    store.create("task-one", "Press and hold the button", CALLER, tab=TAB)
    helper._run(2)
    [job] = helper.jobs
    assert job.tab == TAB and job.enter_site is None, "no other browser, so no other way out"
    assert helper.watcher.tab == TAB, "the caller's other tabs and their dialogs are its own"
    [hold] = helper.services.box.holds
    assert job.stop_scripts == hold.stop_scripts and hold.closed, "held on the tab for the run, then let go"
    assert store.state("task-one").result.text == (
        f"Held the button; the check passed. Your tab {TAB} is open at https://shop.example/checkout, where "
        f"Stealthbox left it: carry on in it.")


def test_a_question_from_a_run_in_a_tab_is_asked_as_it_is(helper, store, monkeypatch):
    plays(monkeypatch, helper, Outcome(kind=ASK_CALLER, text="Which colour?"))
    store.create("task-one", "Pick the colour", CALLER, tab=TAB)
    helper._run(2)
    assert store.state("task-one").waiting.text == "Which colour?"


def test_a_tab_closed_under_the_run_says_so_and_nothing_about_carrying_on_in_it(helper, store, monkeypatch):
    def closes(job):
        job.page.closed = True
        return Outcome(kind=FAILED, why=BROWSER, text="Your tab was closed while Stealthbox worked in it.")
    plays(monkeypatch, helper, closes)
    store.create("task-one", "Press and hold the button", CALLER, tab=TAB)
    helper._run(2)
    assert store.state("task-one").result.text == "Your tab was closed while Stealthbox worked in it."


def test_a_tab_gone_before_the_run_starts_ends_it_failed_saying_so(helper, store, monkeypatch):
    plays(monkeypatch, helper)

    def gone(site):
        raise TabUnreachable(f"the main browser has no tab {TAB} open any more")
    monkeypatch.setattr(helper, "connect", gone)
    store.create("task-one", "Press and hold the button", CALLER, tab=TAB)
    helper._run(2)
    result = store.state("task-one").result
    assert (result.outcome, result.why) == (FAILED, BROWSER) and helper.jobs == []
    assert result.text == (f"Stealthbox could not work in your tab: the main browser has no tab {TAB} open any "
                           f"more. Nothing was done.")


@pytest.mark.parametrize("outcome, let_go", [(Outcome(kind=DONE, text="Done."), True),
                                             (Outcome(kind=FAILED, why=STUCK, text="Stuck."), True),
                                             (Outcome(kind=ASK_USER, text="Sign in."), False)])
def test_a_run_in_a_tab_lets_go_of_the_main_browser_when_it_stops(helper, store, monkeypatch, outcome, let_go):
    """Connected, its watcher would hold the dialogs the caller meets after the help."""
    dropped = []
    helper.connection = object()
    monkeypatch.setattr(helper, "_drop_connection", lambda: dropped.append(True))
    plays(monkeypatch, helper, outcome)
    store.create("task-one", "Press and hold the button", CALLER, tab=TAB)
    helper._run(2)
    assert dropped == ([True] if let_go else [])


def test_the_callers_tab_is_found_from_one_listing_without_asking_each_of_the_callers_tabs(helper, monkeypatch):
    """Each page asked its target id is a CDP session on it: only the tab at the listed address is asked."""
    asked = []

    class Listed:
        def __init__(self, url, target):
            self.url, self.target = url, target

    pages = [Listed("https://mail.example/", "AAAA0000"), Listed("https://bank.example/", "BBBB0000"),
             Listed("https://shop.example/checkout", TAB)]
    monkeypatch.setattr(browser_module, "target_id", lambda page: asked.append(page.target) or page.target)
    helper.services.box.listing = {"AAAA0000": "https://mail.example/", "BBBB0000": "https://bank.example/",
                                   TAB: "https://shop.example/checkout"}
    assert helper._callers_tab(pages) is pages[2] and asked == [TAB]
    helper.services.box.listing = {}
    with pytest.raises(TabUnreachable, match=f"no tab {TAB} open any more"):
        helper._callers_tab(pages)


def test_a_tab_run_that_cannot_hold_its_tab_lets_go_of_the_main_browser(helper, store, monkeypatch):
    plays(monkeypatch, helper)
    let_go = []
    monkeypatch.setattr(helper, "_let_go_of_the_main_browser", lambda: let_go.append(True))

    def refused(key, target):
        raise BoxError("a browser command through the box failed: TimeoutError")
    monkeypatch.setattr(helper.services.box, "hold_tab", refused)
    store.create("task-one", "Press and hold the button", CALLER, tab=TAB)
    helper._run(2)
    result = store.state("task-one").result
    assert (result.outcome, result.why) == (FAILED, BROWSER) and let_go == [True]


def test_a_tab_gone_after_connecting_lets_go_of_the_main_browser(helper, store, monkeypatch):
    plays(monkeypatch, helper)
    let_go = []
    monkeypatch.setattr(helper, "_let_go_of_the_main_browser", lambda: let_go.append(True))

    def gone(site):
        raise TabUnreachable(f"the main browser has no tab {TAB} open any more")
    monkeypatch.setattr(helper, "connect", gone)
    store.create("task-one", "Press and hold the button", CALLER, tab=TAB)
    helper._run(2)
    assert let_go == [True]
