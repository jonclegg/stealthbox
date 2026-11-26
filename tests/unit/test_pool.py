"""The pool's rules, with browsers that only record what they are asked and a box that answers
from memory: a browser per bot and its id, the cap with no queue, idle close and its
exceptions, the memory guard, handing over and taking back, help runs in the browser a task names, live
views, the front page each check, and never a lock held across a browser or box call."""

from __future__ import annotations

import threading

import pytest

from stealthbox.config import Config
from stealthbox.data import Data
from stealthbox.pool.box import BoxError, Opened
from stealthbox.pool.browser import AWAKE, CLOSE, Chore, Open, Release, RunMessage
from stealthbox.pool.pool import TaskPool, cgroup_memory
from stealthbox.pool.types import NoSuchBrowser, PoolFull
from stealthbox.tasks.log import BROWSER, BROWSER_CLOSED, BROWSER_ID, CALLER, DONE, FAILED
from stealthbox.tasks.store import TaskStore


class LockProbe:
    """Takes the pool's lock from another thread, as a browser's worker or the API would while
    the pool waits on a browser or the box: it must never find it held."""

    def __init__(self):
        self.pool: TaskPool | None = None
        self.held: list[str] = []

    def __call__(self, what: str) -> None:
        free = []
        thread = threading.Thread(target=lambda: free.append(self.pool.lock.acquire(timeout=1) and
                                                              (self.pool.lock.release() or True)))
        thread.start()
        thread.join()
        if not free[0]:
            self.held.append(what)


class FakeBrowser:
    """Opens the moment it is asked (or fails, when the world says so)."""

    def __init__(self, key, owner, probe, fails: str | None, slow: bool = False):
        self.key, self.owner, self.probe, self.fails, self.slow = key, owner, probe, fails, slow
        self.closing = False
        self.shutting_down = False
        self.working = False
        self.settled = threading.Event()
        self.failure: str | None = None
        self.box_browser: Opened | None = None
        self.items: list = []
        self.started = False
        self.stops = 0
        self.pauses: list[bool] = []
        self.thread = threading.Thread(target=lambda: None)

    @property
    def busy(self) -> bool:
        return self.working

    @property
    def screen_socket(self):
        return "/run/stealthbox/screens/100" if self.box_browser is not None else None

    def start(self) -> None:
        self.started = True
        self.thread.start()

    def put(self, item) -> None:
        self.items.append(item)
        if isinstance(item, Open) and not self.slow:
            if self.fails is None:
                self.box_browser = Opened(display=":100", rfb_socket="/run/stealthbox/screens/100",
                                          egress=item.egress or "direct", opened=1_700_000_000.0)
            else:
                self.failure = self.fails
            self.settled.set()

    def stop_run(self) -> None:
        self.probe("stop_run")
        self.stops += 1

    def pause_run(self, paused: bool) -> None:
        self.probe("pause_run")
        self.pauses.append(paused)

    def finish_closing(self) -> None:
        assert CLOSE in self.items
        self.owner.closed(self)


class FakeBox:
    def __init__(self, probe):
        self.probe = probe
        self.is_ready = True
        self.service_worker_checks: list[str] = []
        self.running: dict[str, dict] = {}          # what GET / says the box runs
        self.pages_of: dict[str, list[dict]] = {}
        self.held_calls: list[tuple[str, bool]] = []
        self.refuses_hold: str | None = None        # set: the box refuses the held flag, saying this
        self.closed: list[str] = []

    def ready(self) -> bool:
        self.probe("ready")
        return self.is_ready

    def sessions(self) -> dict[str, dict]:
        self.probe("sessions")
        return self.running

    def pages(self, key: str) -> list[dict]:
        self.probe("pages")
        return self.pages_of.get(key, [])

    def held(self, key: str, held: bool) -> None:
        self.probe("held")
        if self.refuses_hold is not None:
            raise BoxError(self.refuses_hold)
        self.held_calls.append((key, held))

    def close(self, key: str) -> bool:
        self.probe("close")
        self.closed.append(key)
        return True

    def close_idle_service_workers(self, key: str) -> list[str]:
        self.probe("close_idle_service_workers")
        self.service_worker_checks.append(key)
        return []


class Memory:
    def __init__(self, use: float = 0.1):
        self.use = use

    def __call__(self) -> float:
        return self.use


class World:
    def __init__(self, tmp_path, memory=None, **limits):
        self.config = Config(data_dir=tmp_path / "data", **{"task_browsers": 2, "browser_idle_seconds": 600, **limits})
        self.store = TaskStore(Data(self.config.data_dir))
        self.probe = LockProbe()
        self.box = FakeBox(self.probe)
        self.made: list[FakeBrowser] = []
        self.fails: str | None = None
        self.slow = False                           # the box takes longer than browser_open_seconds
        self.pool = TaskPool(self.config, self.store, self.box, self.make, memory)
        self.probe.pool = self.pool

    def make(self, key, owner):
        browser = FakeBrowser(key, owner, self.probe, self.fails, self.slow)
        self.made.append(browser)
        return browser

    def open(self) -> FakeBrowser:
        """A bot's browser, open; the box counts it unused for a second."""
        key = self.pool.open(None)["id"]
        self.box.running[key] = {"egress": "direct", "opened": 1_700_000_000.0, "idle_seconds": 1, "held": False}
        return self.pool.browsers[key]

    def task(self, task_id: str, browser: FakeBrowser, state: str = "working") -> None:
        """A task helping in `browser`: its run queued, started, and then stopped or waiting as asked."""
        self.store.create(task_id, f"Find {task_id}", CALLER, browser=browser.key)
        self.pool.run(task_id, 2)
        if state in ("working", "stopped", "waiting"):
            self.store.started(task_id, 2, None)
        if state == "stopped":
            self.store.result(task_id, 2, DONE, None, "Found.", [], 0.0, None)
        if state == "waiting":
            self.store.question(task_id, 2, CALLER, "Which size?", None, 0.0, None)

    def asks_the_owner(self, task_id: str, browser: FakeBrowser) -> None:
        """The run in progress ends in a question only the owner can act on, as the browser's
        worker reports it: the browser handed over first, then the question."""
        running = self.store.state(task_id).running
        self.pool.question_for_the_owner(browser.key)
        self.store.question(task_id, running, CALLER, "Sign in, please.", "http://console#" + browser.key, 0.0, None)

    def answer(self, task_id: str, message_id: str, text: str = "done, carry on") -> int:
        """The bot's answer, as the API takes it: in the log, then its run handed to the pool."""
        accepted = self.store.message(task_id, message_id, text, CALLER)
        self.pool.run(task_id, accepted.run)
        return accepted.run

    def unused_for(self, browser: FakeBrowser, seconds: float) -> None:
        self.box.running[browser.key]["idle_seconds"] = seconds


@pytest.fixture
def world(tmp_path):
    made = World(tmp_path)
    yield made
    assert made.probe.held == [], "the pool held its lock across a call to a browser or the box"


# Opening

def test_a_bot_gets_a_browser_of_its_own_named_by_a_random_id(world):
    changes = world.store.changes
    first = world.pool.open("example.com")
    second = world.pool.open(None)
    assert BROWSER_ID.match(first["id"]) and BROWSER_ID.match(second["id"]) and first["id"] != second["id"]
    browser = world.pool.browsers[first["id"]]
    assert browser.started and browser.items == [Open("example.com")]
    assert first == {"id": first["id"], "opened": 1_700_000_000.0, "url": "", "title": "", "held": False,
                     "helping": None, "egress": "direct"}
    assert world.store.changes == changes + 2, "each browser opening moves the change counter"


def test_at_the_cap_a_bot_is_told_no_and_nothing_waits(world):
    world.open()
    world.open()
    with pytest.raises(PoolFull) as full:
        world.pool.open(None)
    assert str(full.value) == ("all 2 browsers are in use: close a browser you opened yourself (stealthbox close "
                               "<your browser's id>) or wait; there is no queue"), "never another bot's"
    assert len(world.made) == 2 and world.pool.status()["waiting"] == 0


def test_no_new_browser_opens_above_the_no_new_browser_mark(tmp_path):
    memory = Memory(0.71)
    world = World(tmp_path, memory=memory)
    with pytest.raises(PoolFull, match="memory is short"):
        world.pool.open(None)
    memory.use = 0.69
    assert world.pool.open(None)["id"] in world.pool.browsers


def test_a_browser_that_does_not_open_frees_its_place_once_its_worker_closed_it_and_says_why(world):
    """Its worker closes it in the box as it ends; only then is the place free (a KeyError
    freeing it twice was a 500 to the bot)."""
    world.fails = "the box refused POST /sessions/b_x/open (502): GeoIP"
    with pytest.raises(BoxError, match="the browser could not be opened: the box refused"):
        world.pool.open(None)
    [browser] = world.made
    assert browser.closing and browser.items[-1] == CLOSE
    browser.finish_closing()
    assert world.pool.browsers == {}


def test_a_browser_the_box_is_still_starting_keeps_its_place_until_it_is_closed_there(tmp_path):
    world = World(tmp_path, browser_open_seconds=0.05)
    world.slow = True
    with pytest.raises(BoxError, match="the box took too long"):
        world.pool.open(None)
    [browser] = world.made
    assert browser.closing and browser.key in world.pool.browsers, "the box may still be starting it"
    browser.finish_closing()
    assert world.pool.browsers == {}


def test_a_browser_that_is_not_open_is_no_such_browser(world):
    pool = world.pool
    for call in (pool.view, pool.hand_over, pool.take_back, pool.close_browser, pool.shot):
        with pytest.raises(NoSuchBrowser):
            call("b_" + "0" * 22)


# Help runs

def test_a_help_run_is_queued_in_the_browser_its_task_names(world):
    one, two = world.open(), world.open()
    world.task("task-one", two)
    assert two.items[-1] == RunMessage("task-one", 2) and RunMessage("task-one", 2) not in one.items
    assert world.pool.view(two.key)["helping"] == "task-one" and world.pool.view(one.key)["helping"] is None


def test_a_run_for_a_browser_that_closed_ends_failed_saying_so(world):
    browser = world.open()
    world.store.create("task-one", "Find it", CALLER, browser=browser.key)
    world.pool.close_browser(browser.key)
    browser.finish_closing()
    world.pool.run("task-one", 2)
    result = world.store.state("task-one").result
    assert (result.outcome, result.why) == (FAILED, BROWSER)
    assert result.text == BROWSER_CLOSED.format(browser=browser.key)


def test_stop_ends_the_run_and_lets_go_of_what_its_question_kept(world):
    browser = world.open()
    world.task("task-one", browser)
    world.pool.stop("task-one")
    assert browser.stops == 1 and browser.items[-1] == Release("task-one")


def test_a_closed_task_lets_go_of_what_its_question_kept_and_the_browser_stays(world):
    browser = world.open()
    world.task("task-one", browser, state="waiting")
    world.store.close("task-one", CALLER)
    world.pool.close("task-one")
    assert browser.items[-1] == Release("task-one") and not browser.closing


def test_pause_and_resume_reach_the_run(world):
    browser = world.open()
    world.task("task-one", browser)
    world.pool.pause("task-one")
    world.pool.resume("task-one")
    assert browser.pauses == [True, False]


# Handing over and taking back

def test_handing_over_holds_the_browser_in_the_box_and_pauses_its_help_run_until_taken_back(world):
    browser = world.open()
    world.task("task-one", browser)
    changes = world.store.changes
    world.pool.hand_over(browser.key)
    assert world.box.held_calls == [(browser.key, True)] and world.pool.view(browser.key)["held"]
    assert world.store.state("task-one").paused and browser.pauses == [True]
    assert world.pool.watched(browser.key), "held awake while the owner has it"
    world.pool.take_back(browser.key)
    assert world.box.held_calls[-1] == (browser.key, False) and not world.pool.view(browser.key)["held"]
    assert not world.store.state("task-one").paused and browser.pauses == [True, False]
    assert world.store.changes > changes + 1


def test_handing_over_twice_and_taking_back_what_is_not_handed_over_change_nothing(world):
    browser = world.open()
    world.task("task-one", browser)
    world.pool.take_back(browser.key)
    assert not world.pool.view(browser.key)["held"] and not world.store.state("task-one").paused
    world.pool.hand_over(browser.key)
    world.pool.hand_over(browser.key)
    assert world.pool.view(browser.key)["held"]
    assert [entry["kind"] for entry in world.store.entries("task-one")].count("paused") == 1
    world.pool.take_back(browser.key)
    world.pool.take_back(browser.key)
    assert not world.pool.view(browser.key)["held"]
    assert [entry["kind"] for entry in world.store.entries("task-one")].count("resumed") == 1


def test_handing_over_a_browser_whose_run_has_ended_or_asks_is_no_failure(world):
    """The run can end between the check and the pause: the hold stands, and the bot is
    not told 409."""
    browser = world.open()
    world.task("task-one", browser, state="waiting")
    world.pool.hand_over(browser.key)
    assert world.pool.view(browser.key)["held"] and not world.store.state("task-one").paused
    world.pool.take_back(browser.key)


def test_a_run_started_in_a_browser_the_owner_holds_starts_paused(world):
    browser = world.open()
    world.pool.hand_over(browser.key)
    world.store.create("task-one", "Find it", CALLER, browser=browser.key)
    world.pool.run("task-one", 2)
    assert world.store.state("task-one").paused and browser.items[-1] == RunMessage("task-one", 2)


def test_a_question_for_the_owner_hands_the_browser_over_and_pauses_nothing(world):
    browser = world.open()
    world.task("task-one", browser)
    changes = world.store.changes
    world.asks_the_owner("task-one", browser)
    assert world.box.held_calls == [(browser.key, True)] and world.pool.view(browser.key)["held"]
    assert world.pool.watched(browser.key), "held awake while the owner has it"
    kinds = [entry["kind"] for entry in world.store.entries("task-one")]
    assert kinds[-1] == "question" and "paused" not in kinds and browser.pauses == []
    assert world.store.changes > changes + 1


def test_the_answer_to_the_owners_question_takes_the_browser_back_before_its_run_is_queued(world):
    """Held, the box refuses the agent's input as it does the bot's, and the run would start
    paused with nobody to resume it."""
    browser = world.open()
    world.task("task-one", browser)
    world.asks_the_owner("task-one", browser)
    order = []
    world.box.held = lambda key, held: order.append(("held", held))
    browser.put = lambda item: order.append(item)
    answer = world.answer("task-one", "answer-1")
    assert [step for step in order if step != AWAKE] == [("held", False), RunMessage("task-one", answer)]
    assert not world.pool.view(browser.key)["held"] and not world.store.state("task-one").paused


def test_a_second_question_for_the_owner_hands_the_browser_over_again(world):
    browser = world.open()
    world.task("task-one", browser)
    world.asks_the_owner("task-one", browser)
    answer = world.answer("task-one", "answer-1")
    world.store.started("task-one", answer, None)
    world.asks_the_owner("task-one", browser)
    assert world.pool.view(browser.key)["held"]
    world.answer("task-one", "answer-2")
    assert not world.pool.view(browser.key)["held"]
    assert world.box.held_calls == [(browser.key, True), (browser.key, False)] * 2


def test_only_the_answer_to_the_owners_question_takes_the_browser_back(world):
    """A browser the bot handed over itself stays the owner's through an answer to a question
    of the bot's own, and through a new message: the bot takes it back."""
    browser = world.open()
    world.task("task-one", browser, state="waiting")
    world.pool.hand_over(browser.key)
    world.answer("task-one", "answer-1", "Medium")
    assert world.pool.view(browser.key)["held"] and world.store.state("task-one").paused
    world.pool.take_back(browser.key)
    assert not world.store.state("task-one").paused


def test_an_answer_whose_browser_the_box_will_not_give_back_ends_its_run_failed_saying_so(world):
    browser = world.open()
    world.task("task-one", browser)
    world.asks_the_owner("task-one", browser)
    world.box.refuses_hold = "the box did not answer"
    answer = world.answer("task-one", "answer-1")
    result = world.store.state("task-one").result
    assert (result.outcome, result.why) == (FAILED, BROWSER) and RunMessage("task-one", answer) not in browser.items
    assert result.text == (f"Stealthbox could not take your browser {browser.key} back from the owner: the box did "
                           f"not answer. Nothing was done. Run `stealthbox take-back {browser.key}`, then send the "
                           f"message again.")
    assert world.pool.view(browser.key)["held"], "still the owner's, as the box has it"


def test_the_answer_for_a_browser_closed_while_the_owner_had_it_ends_failed_saying_it_closed(world):
    browser = world.open()
    world.task("task-one", browser)
    world.asks_the_owner("task-one", browser)
    world.pool.close_browser(browser.key)
    browser.finish_closing()
    assert browser.key not in world.pool.held, "closing it ends the hold"
    held_calls = list(world.box.held_calls)
    world.answer("task-one", "answer-1")
    result = world.store.state("task-one").result
    assert (result.outcome, result.why, result.text) == (FAILED, BROWSER, BROWSER_CLOSED.format(browser=browser.key))
    assert world.box.held_calls == held_calls


def test_a_stop_right_after_a_restart_takes_back_a_browser_whose_worker_is_still_opening_it(tmp_path):
    """`take_up` restores the hold from the box at once; the browser's worker opens it later."""
    world = World(tmp_path)
    world.slow = True
    key = "b_" + "Held12" * 3 + "Zz99"
    world.box.running = {key: {"egress": "direct", "opened": 1_699_000_000.0, "idle_seconds": 3, "held": True}}
    world.pool.take_up()
    assert world.pool.browsers[key].box_browser is None and world.pool.holds(key)
    world.pool.take_back(key)
    assert world.box.held_calls == [(key, False)] and not world.pool.holds(key)
    with pytest.raises(NoSuchBrowser):
        world.pool.take_back("b_" + "0" * 22)
    assert world.probe.held == []


def test_a_question_asked_before_a_restart_is_still_answered_by_taking_the_browser_back(world):
    """The API's restart keeps the box's hold (`take_up`) and the question; which answer takes
    the browser back is read from the task's log, not remembered."""
    key = "b_" + "Held12" * 3 + "Zz99"
    world.box.running = {key: {"egress": "direct", "opened": 1_699_000_000.0, "idle_seconds": 3, "held": True}}
    world.store.create("task-one", "Find it", CALLER, browser=key)
    world.store.started("task-one", 2, None)
    world.store.question("task-one", 2, CALLER, "Sign in, please.", "http://console#" + key, 0.0, None)
    world.pool.take_up()
    assert world.pool.view(key)["held"]
    world.answer("task-one", "answer-1")
    assert world.box.held_calls == [(key, False)] and not world.pool.view(key)["held"]


# Closing

def test_a_bot_closes_its_browser_and_a_run_in_it_is_stopped(world):
    browser = world.open()
    world.task("task-one", browser)
    world.pool.close_browser(browser.key)
    assert browser.closing and browser.items[-1] == CLOSE and browser.stops == 1
    with pytest.raises(NoSuchBrowser):
        world.pool.view(browser.key)
    changes = world.store.changes
    browser.finish_closing()
    assert browser.key not in world.pool.browsers and world.store.changes == changes + 1


def test_an_unused_browser_closes_after_browser_idle_seconds(world):
    browser = world.open()
    world.unused_for(browser, 599)
    world.pool.tick()
    assert not browser.closing
    world.unused_for(browser, 600)
    world.pool.tick()
    assert browser.closing and browser.items[-1] == CLOSE


def test_a_browser_whose_help_run_waits_on_a_question_does_not_idle_close_or_close_for_memory(tmp_path):
    memory = Memory(0.1)
    world = World(tmp_path, memory=memory)
    asking = world.open()
    world.task("task-one", asking, state="waiting")
    world.unused_for(asking, 10_000)
    memory.use = 0.9
    world.pool.tick()
    assert not asking.closing, "the owner may be signing in, or the bot answering"
    world.store.close("task-one", CALLER)
    world.pool.tick()
    assert asking.closing


def test_a_watched_held_or_working_browser_does_not_idle_close(world):
    watched, held = world.open(), world.open()
    world.pool.viewer(watched.key)
    world.pool.hand_over(held.key)
    for browser in (watched, held):
        world.unused_for(browser, 10_000)
    world.pool.tick()
    assert not watched.closing and not held.closing
    world.pool.viewer_closed(watched.key)
    world.pool.take_back(held.key)
    held.working = True
    world.pool.tick()
    assert watched.closing and not held.closing


def test_above_the_close_one_mark_the_browser_unused_longest_closes_each_check(tmp_path):
    memory = Memory(0.1)
    world = World(tmp_path, memory=memory, task_browsers=3)
    recent, oldest, watched = world.open(), world.open(), world.open()
    world.unused_for(recent, 5)
    world.unused_for(oldest, 50)
    world.unused_for(watched, 500)
    world.pool.viewer(watched.key)
    memory.use = 0.86
    world.pool.tick()
    assert [recent.closing, oldest.closing, watched.closing] == [False, True, False]
    world.pool.tick()
    assert [recent.closing, oldest.closing, watched.closing] == [True, True, False], "never one being watched"


def test_the_memory_guard_reads_the_cgroup_and_is_off_without_a_limit(tmp_path):
    assert cgroup_memory(tmp_path / "none") is None, "no cgroup (not Linux): nothing to guard"
    (tmp_path / "memory.max").write_text("max\n")
    assert cgroup_memory(tmp_path) is None, "a container with no limit"
    (tmp_path / "memory.max").write_text("1000\n")
    (tmp_path / "memory.current").write_text("900\n")
    (tmp_path / "memory.swap.current").write_text("50\n")
    (tmp_path / "memory.stat").write_text("anon 500\ninactive_file 250\nactive_file 100\n")
    assert cgroup_memory(tmp_path)() == pytest.approx(0.7), "page cache nobody touched does not count; swap does"


# Watching

def test_a_live_view_counts_a_watcher_until_it_ends(world):
    browser = world.open()
    assert world.pool.viewer(browser.key) == "/run/stealthbox/screens/100"
    assert world.pool.watched(browser.key) and browser.items[-1] == AWAKE
    world.pool.viewer_closed(browser.key)
    assert not world.pool.watched(browser.key) and browser.items[-1] == AWAKE
    assert world.pool.viewer("b_" + "0" * 22) is None


def test_the_screen_of_an_open_browser_is_found_without_watching(world):
    browser = world.open()
    assert world.pool.screen(browser.key) == "/run/stealthbox/screens/100" and not world.pool.watched(browser.key)
    assert world.pool.screen("b_" + "0" * 22) is None


def test_each_check_reads_each_browsers_front_page_and_a_move_is_a_change(world):
    browser = world.open()
    world.box.pages_of[browser.key] = [{"id": "AAAA", "url": "https://example.com/", "title": "Example"},
                                       {"id": "BBBB", "url": "https://other.example/", "title": "Other"}]
    changes = world.store.changes
    world.pool.tick()
    view = world.pool.view(browser.key)
    assert (view["url"], view["title"]) == ("https://example.com/", "Example")
    assert world.store.changes == changes + 1
    world.pool.tick()
    assert world.store.changes == changes + 1, "an unmoved page is no change"
    world.box.pages_of[browser.key][0] = {"id": "AAAA", "url": "https://example.com/cart", "title": "Cart"}
    world.pool.tick()
    assert world.store.changes == changes + 2 and world.pool.view(browser.key)["title"] == "Cart"


def test_the_list_is_newest_first(world):
    first, second = world.open(), world.open()
    second.box_browser = Opened(":101", "/run/stealthbox/screens/101", "direct", 1_700_000_100.0)
    assert [view["id"] for view in world.pool.views()] == [second.key, first.key]


# Borrowed browsers, the box, and stopping

def test_a_borrowed_browser_does_its_chore_then_closes(world):
    done = []
    world.pool.borrow("s_smoke.1", lambda browser: done.append(browser.key), lambda why: None)
    browser = world.pool.browsers["s_smoke.1"]
    assert browser.items[0] == Open(None)
    chore = browser.items[1]
    assert isinstance(chore, Chore)
    chore.work(browser)
    assert done == ["s_smoke.1"] and browser.closing and browser.items[-1] == CLOSE
    assert world.pool.views() == [], "it is no bot's browser"


def test_a_borrowed_browser_waits_for_a_place(world):
    one, _ = world.open(), world.open()
    world.pool.borrow("s_smoke.1", lambda browser: None, lambda why: None)
    assert "s_smoke.1" not in world.pool.browsers and world.pool.status()["waiting"] == 1
    world.pool.close_browser(one.key)
    one.finish_closing()
    assert "s_smoke.1" in world.pool.browsers and world.pool.status()["waiting"] == 0


def test_at_the_start_the_bots_browsers_the_box_runs_are_taken_up_and_the_rest_closed(world):
    bots, held = "b_" + "Abc123" * 3 + "Zz99", "b_" + "Held12" * 3 + "Zz99"
    world.box.running = {bots: {"egress": "proxy", "opened": 1_699_000_000.0, "idle_seconds": 30, "held": False},
                         held: {"egress": "direct", "opened": 1_699_000_000.0, "idle_seconds": 3, "held": True},
                         "s_smoke.0a1b": {"egress": "direct", "opened": 1_699_000_000.0, "idle_seconds": 3,
                                          "held": False},
                         "s_task-one": {"egress": "direct", "opened": 1_699_000_000.0, "idle_seconds": 3,
                                        "held": False}}
    world.pool.take_up()
    assert set(world.pool.browsers) == {bots, held} and world.pool.browsers[bots].items == [Open(None, "proxy")]
    assert world.box.closed == ["s_smoke.0a1b", "s_task-one"]
    # A hand-over outlives the API's restart: still the owner's, still spared.
    assert world.pool.view(held)["held"] and not world.pool.view(bots)["held"]


def test_status_reports_the_box_the_browsers_and_the_waiting(tmp_path):
    world = World(tmp_path, memory=Memory(0.4234))
    world.open()
    world.box.is_ready = False
    assert world.pool.status() == {"ready": False, "browsers": 1, "waiting": 0, "memory": 0.423}
    assert world.probe.held == []


def test_service_workers_are_checked_in_each_open_browser(world):
    browser = world.open()
    world.pool.tick()
    assert world.box.service_worker_checks == [browser.key]


def test_shutdown_closes_every_browser_and_stops_their_runs(world):
    browser = world.open()
    world.task("task-one", browser)
    world.open()
    world.pool.shutdown()
    assert all(browser.closing and browser.shutting_down and browser.stops == 1 for browser in world.made)
