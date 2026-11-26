"""A bot's browser, its help runs worked by a stand-in for the agent: what the run is given (the
conversation, what was remembered, the bot's front page), how each outcome is logged, stop
and take-over, letting go of the browser, and the worker that dies taking the process with it."""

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
from stealthbox.pool import browser as browser_module
from stealthbox.pool.box import BoxError
from stealthbox.pool.browser import (
    CLOSE, BoxBrowser, Chore, Open, PageUnreachable, Release, RunMessage, Services, report, site_in_message,
)
from stealthbox.tasks.log import (
    BROWSER, BROWSER_CLOSED, CALLER, COST_CAP, ERROR, INTERRUPTED, MODEL, REPORTED, STEP_CAP, STUCK, USER,
)
from stealthbox.tasks.store import TaskStore

ROOT = Path(__file__).resolve().parents[2]
WHYS = (REPORTED, STUCK, STEP_CAP, COST_CAP, MODEL, BROWSER, INTERRUPTED, ERROR)
BOTS = "b_" + "Kq7" * 7 + "Z"
TARGET = "4F1C0A2B9D8E7F6A5B4C3D2E1F0A9B8C"


def console_link(browser: str) -> str:
    return f"http://127.0.0.1:8423/console#{browser}"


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


class Context:
    pages: list = []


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
        self.listing: list[dict] = []
        self.downloads_set_back: list[str] = []

    def default_downloads(self, key):
        self.downloads_set_back.append(key)

    def cookies(self, key):
        return []

    def pages(self, key):
        assert key == BOTS
        return self.listing

    def hold_tab(self, key, target):
        assert (key, target) == (BOTS, TARGET), "held on the bot's front page, in its browser"
        self.holds.append(Hold())
        return self.holds[-1]

    def set_cookies(self, key, cookies):
        raise AssertionError("no cookie changed")


class Owner:
    def __init__(self):
        self.handed_over: list[str] = []
        self.taken_back: list[str] = []
        self.refuses: str | None = None      # set: the box refuses the hand-over, saying this

    def watched(self, key):
        return False

    def question_for_the_owner(self, key):
        if self.refuses is not None:
            raise BoxError(self.refuses)
        self.handed_over.append(key)

    def take_back(self, key):
        self.taken_back.append(key)

    def closed(self, browser):
        pass


@pytest.fixture
def store(tmp_path):
    return TaskStore(Data(tmp_path / "data"))


@pytest.fixture
def browser(tmp_path, store, monkeypatch):
    data = store.data
    services = Services(config=Config(data_dir=data.root), data=data, store=store, box=Box(), model=None,
                        surfaces=None, notebook=Notebook(data),
                        console_link=console_link)
    made = BoxBrowser(BOTS, services, Owner())
    surface, page = Surface(), Page()
    made.jobs = []
    monkeypatch.setattr(made, "connect", lambda: Context())
    monkeypatch.setattr(made, "_front_page", lambda context: (page, TARGET))
    monkeypatch.setattr(made, "use", lambda page: surface)
    monkeypatch.setattr(browser_module, "page_url", lambda page: "https://shop.example/checkout")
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
    store.create("task-one", "Buy a kettle", CALLER, browser=BOTS)
    browser._run("task-one", 2)
    store.message("task-one", "message-2", "Large", USER)
    browser._run("task-one", 5)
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
    store.create("task-one", "Find boots on https://www.shop.example/women", CALLER, browser=BOTS)
    browser._run("task-one", 2)
    assert entries(store, "started")[0]["site"] == "shop.example" and store.steps_of("task-one") == 2


def test_what_the_model_remembered_is_given_to_every_later_message(browser, store, monkeypatch):
    plays(monkeypatch, browser, Outcome(kind=DONE, text="Found it.", remembered=("The kettle is $25",)),
          Outcome(kind=ASK_USER, text="Sign in.", remembered=("Cart has 2 items", "The kettle is $25")),
          Outcome(kind=DONE, text="Bought."))
    store.create("task-one", "Find a kettle", CALLER, browser=BOTS)
    browser._run("task-one", 2)
    store.message("task-one", "message-2", "Buy it", CALLER)
    browser._run("task-one", 5)
    store.message("task-one", "message-3", "Done, carry on", USER)
    browser._run("task-one", 8)
    assert [job.remembered for job in browser.jobs] == [
        [], ["The kettle is $25"], ["The kettle is $25", "Cart has 2 items"]]
    assert entries(store, "result")[0]["remembered"] == ["The kettle is $25"]


@pytest.mark.parametrize("kind, url", [(ASK_USER, console_link(BOTS)), (ASK_CALLER, None)])
def test_every_ask_is_a_question_for_the_caller_and_one_for_the_owner_links_to_the_console(store, kind, url):
    """The bot tells its person, who works in the browser in the console; the console asks nobody."""
    store.create("task-one", "Buy a kettle", CALLER, browser=BOTS)
    store.started("task-one", 2, None)
    report(store, "task-one", 2, Outcome(kind=kind, text="Over to you.", cost_usd=0.02, site="shop.example",
                                         remembered=("a fact",)), console_link(BOTS))
    question = entries(store, "question")[0]
    assert {key: question[key] for key in ("message", "for", "text", "url", "cost_usd", "site", "remembered")} == {
        "message": 2, "for": CALLER, "text": "Over to you.", "url": url, "cost_usd": 0.02, "site": "shop.example",
        "remembered": ["a fact"]}
    assert store.state("task-one").state == "waiting"


@pytest.mark.parametrize("kind, why, logged", [(DONE, None, None), (CANCELLED, None, None)]
                         + [(FAILED, why, why) for why in WHYS] + [(FAILED, None, ERROR)])
def test_every_other_outcome_becomes_a_result(store, kind, why, logged):
    store.create("task-one", "Buy a kettle", CALLER, browser=BOTS)
    store.started("task-one", 2, None)
    report(store, "task-one", 2, Outcome(kind=kind, text="Over.", why=why, files=("downloads/a.csv",),
                                         cost_usd=0.03, site="shop.example"), console_link(BOTS))
    result = store.state("task-one").result
    assert (result.outcome, result.why, result.text, result.files, result.cost_usd) == (
        kind, logged, "Over.", ("downloads/a.csv",), 0.03)


def test_a_message_stopped_before_its_run_started_is_never_worked(browser, store, monkeypatch):
    plays(monkeypatch, browser)
    store.create("task-one", "Buy a kettle", CALLER, browser=BOTS)
    store.stop("task-one", CALLER)
    browser._run("task-one", 2)
    assert browser.jobs == [] and entries(store, "started") == []
    assert store.state("task-one").result.outcome == CANCELLED


def test_stop_mid_run_ends_it_cancelled(browser, store, monkeypatch):
    def until_cancelled(job):
        while not job.controls.cancelled:
            time.sleep(0.01)
        return Outcome(kind=CANCELLED, text="Stopped before it was done.")
    plays(monkeypatch, browser, until_cancelled)
    store.create("task-one", "Buy a kettle", CALLER, browser=BOTS)
    run = threading.Thread(target=browser._run, args=("task-one", 2))
    run.start()
    while not browser.jobs:
        time.sleep(0.01)
    store.stop("task-one", CALLER)
    browser.stop_run()
    run.join(5)
    assert store.state("task-one").result.outcome == CANCELLED and browser.controls is None


def test_a_run_started_in_a_handed_over_browser_starts_held_until_it_is_taken_back(browser, store, monkeypatch):
    seen = []

    def held(job):
        seen.append(job.controls.paused)
        browser.pause_run(False)
        seen.append(job.controls.paused)
        return Outcome(kind=DONE, text="Done.")
    plays(monkeypatch, browser, held)
    store.create("task-one", "Buy a kettle", CALLER, browser=BOTS)
    store.pause("task-one")
    browser._run("task-one", 2)
    assert seen == [True, False]


def test_a_broken_browser_or_a_bug_ends_the_run_and_not_the_worker(browser, store, monkeypatch):
    from patchright.sync_api import Error as PlaywrightError

    def broken(job):
        raise PlaywrightError("Target page, context or browser has been closed")

    def bug(job):
        raise KeyError("observation")
    plays(monkeypatch, browser, broken, bug)
    store.create("task-one", "Buy a kettle", CALLER, browser=BOTS)
    browser._run("task-one", 2)
    result = store.state("task-one").result
    assert result.why == BROWSER
    assert result.text.startswith("The browser stopped answering: Target page, context or browser has been closed")
    store.message("task-one", "message-2", "Again", CALLER)
    browser._run("task-one", 5)
    result = store.state("task-one").result
    assert result.why == ERROR and "observation" not in result.text and "internal error" in result.text


def test_a_run_cut_off_by_a_clean_stop_is_left_for_the_restart_to_end(browser, store, monkeypatch):
    plays(monkeypatch, browser, Outcome(kind=CANCELLED, text="Stopped before it was done."))
    store.create("task-one", "Buy a kettle", CALLER, browser=BOTS)
    browser.shutting_down = True
    browser._run("task-one", 2)
    assert entries(store, "result") == [] and store.state("task-one").running == 2


def test_the_site_a_message_names_is_found_for_its_run():
    assert site_in_message("Open shop.example and find boots") == "shop.example"
    assert site_in_message("Look at https://www.shop.example/us/en/ please") == "shop.example"
    assert site_in_message("Email amy@example.com the report.pdf") is None
    assert site_in_message("Find a kettle") is None


WORKER_THAT_DIES = textwrap.dedent("""
    import sys, time
    sys.path[:0] = [{closed!r}, {root!r}]
    from stealthbox.config import Config
    from stealthbox.data import Data
    from stealthbox.pool.browser import BoxBrowser, Open, RunMessage, Services
    from stealthbox.tasks.store import TaskStore

    class FullDisk(TaskStore):
        def started(self, task_id, message, site):
            raise OSError(28, "No space left on device")

    class Owner:
        def watched(self, key): return False
        def question_for_the_owner(self, key): pass
        def take_back(self, key): pass
        def closed(self, browser): pass

    data = Data({data!r})
    store = FullDisk(data)
    store.create("task-one", "Buy a kettle", "caller", browser="b_" + "a" * 22)
    services = Services(config=Config(data_dir=data.root), data=data, store=store, box=None, model=None,
                        surfaces=None, notebook=None, console_link=None)
    browser = BoxBrowser("b_" + "a" * 22, services, Owner())
    browser.start()
    browser.put(RunMessage("task-one", 2))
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

    class Box:
        def sessions(self): return {{}}

    config = Config(data_dir=Data({data!r}).root, pool_check_seconds=0.05)
    pool = TaskPool(config, TaskStore(Data(config.data_dir)), Box(), None, memory)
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
    store.create("task-one", "Get the report", CALLER, browser=BOTS)
    browser._run("task-one", 2)
    assert str(store.data.task("task-one") / "files" / "downloads" / "report.csv") in given
    assert entries(store, "result")[0]["outcome"] == DONE and entries(store, "note") == []


def test_files_the_system_will_not_hand_over_are_a_note_and_the_run_ends_as_it_did(browser, store, monkeypatch):
    monkeypatch.setattr(data_module.os, "geteuid", lambda: 0)

    def refuse(path, uid, gid, **options):
        raise PermissionError(1, "Operation not permitted", str(path))
    monkeypatch.setattr(data_module.os, "chown", refuse)
    plays(monkeypatch, browser, Outcome(kind=DONE, text="Saved."))
    store.create("task-one", "Get the report", CALLER, browser=BOTS)
    browser._run("task-one", 2)
    [note] = entries(store, "note")
    assert "could not be handed to the owner" in note["text"] and "Operation not permitted" in note["text"]
    assert entries(store, "result")[0]["outcome"] == DONE


# The bot's front page

def test_a_help_run_works_in_the_bots_front_page_and_says_it_is_left_open_where_it_stopped(browser, store,
                                                                                         monkeypatch):
    plays(monkeypatch, browser, Outcome(kind=DONE, text="Held the button; the check passed."))
    store.create("task-one", "Press and hold the button", CALLER, browser=BOTS)
    browser._run("task-one", 2)
    [job] = browser.jobs
    assert job.callers_page == TARGET and not hasattr(job, "enter_site"), "no other browser, so no other way out"
    assert browser.watcher.callers_page is None, "let go after a result"
    [hold] = browser.services.box.holds
    assert job.stop_scripts == hold.stop_scripts and hold.closed, "held on the page for the run, then let go"
    assert store.state("task-one").result.text == (
        f"Held the button; the check passed. Your page {TARGET} is open at https://shop.example/checkout, where "
        f"Stealthbox left it: carry on in it.")


def test_a_question_keeps_the_watcher_on_the_bots_page_for_the_person(browser, store, monkeypatch):
    plays(monkeypatch, browser, Outcome(kind=ASK_CALLER, text="Which colour?"))
    store.create("task-one", "Pick the colour", CALLER, browser=BOTS)
    browser._run("task-one", 2)
    assert store.state("task-one").waiting.text == "Which colour?"
    assert browser.watcher.callers_page == TARGET and browser.kept_for == "task-one"


def test_a_page_closed_under_the_run_says_so_and_nothing_about_carrying_on_in_it(browser, store, monkeypatch):
    def closes(job):
        job.page.closed = True
        return Outcome(kind=FAILED, why=BROWSER, text="Your page was closed while Stealthbox worked in it.")
    plays(monkeypatch, browser, closes)
    store.create("task-one", "Press and hold the button", CALLER, browser=BOTS)
    browser._run("task-one", 2)
    assert store.state("task-one").result.text == "Your page was closed while Stealthbox worked in it."


def test_a_browser_with_no_page_ends_the_run_failed_saying_so(browser, store, monkeypatch):
    plays(monkeypatch, browser)

    def no_page(context):
        raise PageUnreachable("it has no page open")
    monkeypatch.setattr(browser, "_front_page", no_page)
    store.create("task-one", "Press and hold the button", CALLER, browser=BOTS)
    browser._run("task-one", 2)
    result = store.state("task-one").result
    assert (result.outcome, result.why) == (FAILED, BROWSER) and browser.jobs == []
    assert result.text == "Stealthbox could not work in your browser: it has no page open. Nothing was done."


def test_a_run_that_needs_the_owner_hands_the_browser_over_before_it_asks(browser, store, monkeypatch):
    """Asked first, a bot quick to answer would have its answer's take-back undone by the hand-over."""
    handed_over_at = []
    browser.owner.question_for_the_owner = lambda key: handed_over_at.append(
        (key, [entry["kind"] for entry in store.entries("task-one")][-1]))
    plays(monkeypatch, browser, Outcome(kind=ASK_USER, text="Sign in to the shop, please."))
    store.create("task-one", "Buy a kettle", CALLER, browser=BOTS)
    browser._run("task-one", 2)
    assert handed_over_at == [(BOTS, "started")]
    waiting = store.state("task-one").waiting
    assert (waiting.text, waiting.url) == ("Sign in to the shop, please.", console_link(BOTS))


@pytest.mark.parametrize("outcome", [Outcome(kind=ASK_CALLER, text="Which size?"), Outcome(kind=DONE, text="Done."),
                                     Outcome(kind=FAILED, why=STUCK, text="Stuck.")])
def test_a_question_of_the_bots_own_or_a_result_hands_nothing_over(browser, store, monkeypatch, outcome):
    plays(monkeypatch, browser, outcome)
    store.create("task-one", "Buy a kettle", CALLER, browser=BOTS)
    browser._run("task-one", 2)
    assert browser.owner.handed_over == []


def test_a_stop_that_lands_as_a_run_settles_on_the_owners_question_hands_nothing_over(browser, store, monkeypatch):
    """The stop came before the question, so nothing would ever take the browser back: the run
    ends cancelled, as a stop does."""
    def stopped_as_it_asked(job):
        store.stop("task-one", CALLER)
        job.controls.cancelled = True
        return Outcome(kind=ASK_USER, text="Sign in to the shop, please.", cost_usd=0.02)
    plays(monkeypatch, browser, stopped_as_it_asked)
    store.create("task-one", "Buy a kettle", CALLER, browser=BOTS)
    browser._run("task-one", 2)
    assert browser.owner.handed_over == [] and entries(store, "question") == []
    result = store.state("task-one").result
    assert (store.state("task-one").state, result.outcome, result.cost_usd) == ("stopped", CANCELLED, 0.02)
    assert browser.kept_for is None


def test_a_stop_that_lands_during_the_hand_over_takes_the_browser_back(browser, store, monkeypatch):
    def stops_as_it_hands_over(key):
        store.stop("task-one", CALLER)
        browser.stop_run()
        browser.owner.handed_over.append(key)
    browser.owner.question_for_the_owner = stops_as_it_hands_over
    plays(monkeypatch, browser, Outcome(kind=ASK_USER, text="Sign in to the shop, please."))
    store.create("task-one", "Buy a kettle", CALLER, browser=BOTS)
    browser._run("task-one", 2)
    assert browser.owner.handed_over == [BOTS] and browser.owner.taken_back == [BOTS]
    assert entries(store, "question") == [] and store.state("task-one").result.outcome == CANCELLED


def test_a_browser_the_box_will_not_hand_over_ends_the_run_failed_with_the_question(browser, store, monkeypatch):
    """A question whose link opens a browser the owner cannot work in would wait for ever."""
    browser.owner.refuses = "the box did not answer"
    plays(monkeypatch, browser, Outcome(kind=ASK_USER, text="Sign in to the shop, please.", cost_usd=0.02))
    store.create("task-one", "Buy a kettle", CALLER, browser=BOTS)
    browser._run("task-one", 2)
    result = store.state("task-one").result
    assert (result.outcome, result.why, result.cost_usd) == (FAILED, BROWSER, 0.02)
    assert result.text.startswith("This needs the owner in your browser (Sign in to the shop, please.), but "
                                  "Stealthbox could not hand the browser over to them: the box did not answer.")
    assert browser.kept_for is None, "nothing waits, so the bot's browser is let go"


@pytest.mark.parametrize("outcome, let_go", [(Outcome(kind=DONE, text="Done."), True),
                                             (Outcome(kind=FAILED, why=STUCK, text="Stuck."), True),
                                             (Outcome(kind=ASK_USER, text="Sign in."), False)])
def test_a_help_run_lets_go_of_the_bots_browser_when_it_stops(browser, store, monkeypatch, outcome, let_go):
    """Connected, its watcher would hold the dialogs the bot meets after the help."""
    dropped = []
    browser.connection = object()
    monkeypatch.setattr(browser, "_drop_connection", lambda: dropped.append(True))
    plays(monkeypatch, browser, outcome)
    store.create("task-one", "Press and hold the button", CALLER, browser=BOTS)
    browser._run("task-one", 2)
    assert dropped == ([True] if let_go else [])
    # Patchright's download folder goes with the connection: the bot's downloads go back to Chrome's way.
    assert browser.services.box.downloads_set_back == ([BOTS] if let_go else [])


def test_a_release_lets_go_only_of_the_connection_its_own_task_kept(browser, store, monkeypatch):
    dropped = []
    browser.connection = object()
    browser.kept_for = "task-one"
    monkeypatch.setattr(browser, "_drop_connection", lambda: dropped.append(True))
    browser.put(Release("task-two"))
    browser.put(Release("task-one"))
    browser.put(CLOSE)
    monkeypatch.setattr(browser, "_shut", lambda: None)
    monkeypatch.setattr(browser_module, "sync_playwright", lambda: type("Driver", (), {"start": lambda self: None})())
    browser._work()
    assert dropped == [True] and browser.kept_for is None


def worked_until_it_ends(browser, monkeypatch) -> None:
    """The worker's loop, on this thread, with no driver and no box to close."""
    monkeypatch.setattr(browser, "_shut", lambda: None)
    monkeypatch.setattr(browser_module, "sync_playwright", lambda: type("Driver", (), {"start": lambda self: None})())
    browser._work()


def test_a_run_queued_in_a_closing_browser_ends_failed_and_is_never_worked(browser, store, monkeypatch):
    plays(monkeypatch, browser)
    store.create("task-one", "Press and hold the button", CALLER, browser=BOTS)
    store.create("task-two", "Tick the box", CALLER, browser="b_" + "Zz9" * 7 + "Q")
    browser.closing = True
    browser.put(RunMessage("task-one", 2))
    browser.put(CLOSE)
    browser.put(RunMessage("task-two", 2))      # landed after the close: ended all the same
    worked_until_it_ends(browser, monkeypatch)
    assert browser.jobs == []
    for task_id in ("task-one", "task-two"):
        result = store.state(task_id).result
        assert (result.outcome, result.why, result.text) == (FAILED, BROWSER, BROWSER_CLOSED.format(browser=BOTS))


def test_a_browser_that_does_not_open_ends_what_waits_on_it(browser, store, monkeypatch):
    """A queued chore (the smoke test) is told, and a queued run ends failed: nothing waits for ever."""
    plays(monkeypatch, browser)
    told = []

    def fails(item):
        browser.failure = "GeoIP resolution failed"
    monkeypatch.setattr(browser, "_open", fails)
    store.create("task-one", "Tick the box", CALLER, browser=BOTS)
    browser.put(Open(None))
    browser.put(Chore(lambda made: pytest.fail("the chore ran"), told.append))
    browser.put(RunMessage("task-one", 2))
    worked_until_it_ends(browser, monkeypatch)
    assert told == ["GeoIP resolution failed"] and store.state("task-one").result.why == BROWSER


def test_runs_cut_off_by_a_clean_stop_are_left_for_the_restart(browser, store, monkeypatch):
    plays(monkeypatch, browser)
    store.create("task-one", "Tick the box", CALLER, browser=BOTS)
    browser.shutting_down = browser.closing = True
    browser.put(CLOSE)
    browser.put(RunMessage("task-one", 2))
    worked_until_it_ends(browser, monkeypatch)
    assert store.state("task-one").queued == (2,), "the next start ends it as interrupted"


def test_the_front_page_is_found_from_one_listing_without_asking_each_page(tmp_path, store, monkeypatch):
    """Each page asked its target id is a CDP session on it: only the page at the listed address is asked."""
    data = store.data
    services = Services(config=Config(data_dir=data.root), data=data, store=store, box=Box(), model=None,
                        surfaces=None, notebook=Notebook(data), console_link=console_link)
    made = BoxBrowser(BOTS, services, Owner())
    asked = []

    class Listed:
        def __init__(self, url, target):
            self.url, self.target = url, target

        def is_closed(self):
            return False

    class Pages:
        pages = [Listed("https://mail.example/", "AAAA0000"), Listed("https://bank.example/", "BBBB0000"),
                 Listed("https://shop.example/checkout", TARGET)]

    monkeypatch.setattr(browser_module, "target_id", lambda page: asked.append(page.target) or page.target)
    services.box.listing = [{"id": TARGET, "url": "https://shop.example/checkout", "title": "Checkout"},
                            {"id": "AAAA0000", "url": "https://mail.example/", "title": "Mail"}]
    assert made._front_page(Pages()) == (Pages.pages[2], TARGET) and asked == [TARGET]
    services.box.listing = []
    with pytest.raises(PageUnreachable, match="it has no page open"):
        made._front_page(Pages())


def test_a_run_that_cannot_hold_its_page_lets_go_of_the_bots_browser(browser, store, monkeypatch):
    plays(monkeypatch, browser)
    let_go = []
    monkeypatch.setattr(browser, "_let_go", lambda: let_go.append(True))

    def refused(key, target):
        raise BoxError("a browser command through the box failed: TimeoutError")
    monkeypatch.setattr(browser.services.box, "hold_tab", refused)
    store.create("task-one", "Press and hold the button", CALLER, browser=BOTS)
    browser._run("task-one", 2)
    result = store.state("task-one").result
    assert (result.outcome, result.why) == (FAILED, BROWSER) and let_go == [True]


# Cookies

class CookieBox(Box):
    def __init__(self, jar):
        super().__init__()
        self.jar = jar
        self.copied: list[list[dict]] = []

    def cookies(self, key):
        return list(self.jar)

    def set_cookies(self, key, cookies):
        assert key is None, "copied to the main browser"
        self.copied.append(cookies)


def test_cookies_are_copied_back_every_cookie_save_seconds_and_only_what_changed(store, monkeypatch):
    data = store.data
    session = {"name": "session", "value": "one", "domain": "shop.example", "path": "/"}
    box = CookieBox([session])
    services = Services(config=Config(data_dir=data.root, cookie_save_seconds=60), data=data, store=store, box=box,
                        model=None, surfaces=None, notebook=Notebook(data), console_link=console_link)
    made = BoxBrowser(BOTS, services, Owner())
    made.box_browser = object()
    made.cookies = {("session", "shop.example", "/"): session}
    clock = [1000.0]
    monkeypatch.setattr(browser_module.time, "monotonic", lambda: clock[0])
    made.cookies_saved = 1000.0
    box.jar = [{**session, "value": "two"}, {"name": "theme", "value": "dark", "domain": "shop.example", "path": "/"}]
    clock[0] = 1059.0
    made._idle_round()
    assert box.copied == []
    clock[0] = 1060.0
    made._idle_round()
    assert box.copied == [box.jar]
    clock[0] = 1200.0
    made._idle_round()
    assert len(box.copied) == 1, "nothing changed since"
