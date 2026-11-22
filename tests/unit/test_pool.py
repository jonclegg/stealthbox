"""The pool's rules, with browsers that only record what they are asked and a box that answers
from memory: the cap and the waiting line, least-recently-used eviction, idle close and its
two exceptions, the memory guard, live views, and never a lock held across a browser or box call."""

from __future__ import annotations

import threading

import pytest

from stealthbox.config import Config
from stealthbox.data import Data
from stealthbox.pool.box import session_key
from stealthbox.pool.browser import AWAKE, CLOSE, OPEN, Chore, RunMessage
from stealthbox.pool.pool import TaskPool, cgroup_memory
from stealthbox.tasks.log import CALLER, DONE, USER
from stealthbox.tasks.store import TaskStore


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class LockProbe:
    """Takes the pool's lock from another thread, as a browser's worker or the event loop
    would while the pool waits on a browser or the box: it must never find it held."""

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
    def __init__(self, key, task_id, tab, owner, probe):
        self.key, self.task_id, self.tab, self.owner, self.probe = key, task_id, tab, owner, probe
        self.closing = False
        self.shutting_down = False
        self.working = False
        self.opened = threading.Event()
        self.opened.set()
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
        return "/run/stealthbox/screens/100"

    def start(self) -> None:
        self.started = True
        self.thread.start()

    def put(self, item) -> None:
        self.items.append(item)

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

    def ready(self) -> bool:
        self.probe("ready")
        return self.is_ready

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
        self.config = Config(data_dir=tmp_path / "data", **{"task_browsers": 2, "idle_seconds": 600, **limits})
        self.store = TaskStore(Data(self.config.data_dir))
        self.probe = LockProbe()
        self.box = FakeBox(self.probe)
        self.clock = Clock()
        self.made: list[FakeBrowser] = []
        self.pool = TaskPool(self.config, self.store, self.box, self.make, memory, self.clock)
        self.probe.pool = self.pool

    def make(self, key, task_id, tab, owner):
        browser = FakeBrowser(key, task_id, tab, owner, self.probe)
        self.made.append(browser)
        return browser

    def task(self, task_id: str, state: str = "working", tab: str | None = None) -> None:
        """A task with a message (in the caller's `tab` of the main browser, when given); its run
        started, and then stopped or waiting as asked."""
        self.store.create(task_id, f"Find {task_id}", CALLER, tab=tab)
        self.pool.run(task_id, 2)
        if state in ("working", "stopped", "waiting"):
            self.store.started(task_id, 2, None)
        if state == "stopped":
            self.store.result(task_id, 2, DONE, None, "Found.", [], 0.0, None)
        if state == "waiting":
            self.store.question(task_id, 2, USER, "Sign in, please.", None, 0.0, None)

    def browser(self, task_id: str) -> FakeBrowser:
        return self.pool.browsers[session_key(task_id)]

    def later(self, seconds: float) -> None:
        self.clock.now += seconds


@pytest.fixture
def world(tmp_path):
    made = World(tmp_path)
    yield made
    assert made.probe.held == [], "the pool held its lock across a call to a browser or the box"


def test_a_task_gets_a_browser_of_its_own_and_its_messages_queue_in_it(world):
    world.task("task-one")
    browser = world.browser("task-one")
    assert browser.started and browser.key == "s_task-one" and browser.task_id == "task-one"
    assert browser.items == [RunMessage(2)]
    world.store.result("task-one", 2, DONE, None, "Found.", [], 0.0, None)
    world.store.message("task-one", "message-2", "And the next one?", CALLER)
    world.pool.run("task-one", 4)
    assert browser.items == [RunMessage(2), RunMessage(4)] and len(world.made) == 1


def test_at_the_cap_a_task_waits_until_a_browser_closes(world):
    world.task("task-one")
    world.task("task-two")
    world.task("task-three", state="queued")
    assert set(world.pool.browsers) == {"s_task-one", "s_task-two"}
    assert world.pool.status()["waiting"] == 1 and world.pool.status()["browsers"] == 2
    world.pool.tick()
    assert not any(browser.closing for browser in world.made), "both tasks are working: neither is idle"
    world.store.result("task-one", 2, DONE, None, "Found.", [], 0.0, None)
    world.pool.tick()
    first = world.made[0]
    assert first.closing and first.items[-1] == CLOSE, "the idle task gives its browser up"
    assert "s_task-three" not in world.pool.browsers, "not until it has closed"
    first.finish_closing()
    assert world.browser("task-three").items == [RunMessage(2)]


def test_the_least_recently_used_idle_task_gives_its_browser_up(world):
    world.task("task-one", state="stopped")
    world.later(10)
    world.task("task-two", state="stopped")
    world.later(10)
    world.task("task-three", state="queued")
    one, two = world.made
    assert one.closing and not two.closing
    one.finish_closing()
    assert "s_task-three" in world.pool.browsers


def test_only_one_browser_closes_to_make_room(world):
    world.task("task-one", state="stopped")
    world.task("task-two", state="stopped")
    world.task("task-three", state="queued")
    world.task("task-four", state="queued")
    assert sum(browser.closing for browser in world.made) == 1, "one closing already frees a place"


def test_a_task_whose_last_browser_is_still_closing_gets_a_new_one_after(world):
    world.task("task-one", state="stopped")
    world.pool.close("task-one")
    old = world.browser("task-one")
    assert old.closing
    world.store.message("task-one", "message-2", "Again", CALLER)
    world.pool.run("task-one", 4)
    assert world.browser("task-one") is old and RunMessage(4) not in old.items
    old.finish_closing()
    assert world.browser("task-one") is not old and world.browser("task-one").items == [RunMessage(4)]


def test_an_idle_tasks_browser_closes_after_idle_seconds(world):
    world.task("task-one", state="stopped")
    world.later(599)
    world.pool.tick()
    assert not world.browser("task-one").closing
    world.later(1)
    world.pool.tick()
    assert world.browser("task-one").closing


def test_a_task_waiting_on_the_user_or_the_caller_keeps_its_browser(world):
    world.task("task-one", state="waiting")
    world.store.create("task-two", "Find two", CALLER)
    world.pool.run("task-two", 2)
    world.store.started("task-two", 2, None)
    world.store.question("task-two", 2, CALLER, "Which size?", None, 0.0, None)
    world.later(10_000)
    world.pool.tick()
    assert not any(browser.closing for browser in world.made)
    world.task("task-three", state="queued")
    assert not any(browser.closing for browser in world.made), "nor is it closed to make room"


def test_a_watched_task_keeps_its_browser_until_the_view_ends_and_its_idle_time_passes(world):
    world.task("task-one", state="stopped")
    assert world.pool.viewer("task-one") == "/run/stealthbox/screens/100"
    assert world.pool.watched("s_task-one") and world.browser("task-one").items[-1] == AWAKE
    world.later(10_000)
    world.pool.tick()
    assert not world.browser("task-one").closing
    world.pool.viewer_closed("task-one")
    assert not world.pool.watched("s_task-one") and world.browser("task-one").items[-1] == AWAKE
    world.later(599)
    world.pool.tick()
    assert not world.browser("task-one").closing, "idle counts from when the view ended"
    world.later(1)
    world.pool.tick()
    assert world.browser("task-one").closing


def test_a_connection_that_drops_as_a_view_opens_leaves_no_watcher(tmp_path, monkeypatch):
    """Open when the view looked, its connection gone when it read the screen's socket: the
    view is refused and the task is not counted as watched for ever."""
    world = World(tmp_path, browser_open_seconds=0.3)
    world.task("task-one", state="stopped")
    monkeypatch.setattr(FakeBrowser, "screen_socket", property(lambda self: None))
    assert world.pool.viewer("task-one") is None
    assert not world.pool.watched("s_task-one")


def test_a_view_waits_out_a_connection_that_comes_back(tmp_path, monkeypatch):
    world = World(tmp_path, browser_open_seconds=5)
    world.task("task-one", state="stopped")
    reads = []

    def socket(self):
        reads.append(1)
        return None if len(reads) == 1 else "/run/stealthbox/screens/100"
    monkeypatch.setattr(FakeBrowser, "screen_socket", property(socket))
    assert world.pool.viewer("task-one") == "/run/stealthbox/screens/100"
    assert world.pool.watched("s_task-one")
    world.pool.viewer_closed("task-one")
    assert not world.pool.watched("s_task-one")


def test_a_run_counts_as_use_until_it_ends(world):
    world.task("task-one")
    world.browser("task-one").working = True
    world.later(5000)
    world.pool.tick()
    world.browser("task-one").working = False
    world.store.result("task-one", 2, DONE, None, "Found.", [], 0.0, None)
    world.later(10)
    world.pool.tick()
    assert not world.browser("task-one").closing


def test_a_view_of_a_task_with_no_browser_opens_one(world):
    world.store.create("task-one", "Find one", CALLER)
    assert world.pool.viewer("task-one") == "/run/stealthbox/screens/100"
    assert world.browser("task-one").items[0] == OPEN


def test_a_closed_task_gets_no_browser_for_a_view(world):
    """A view asked for as the task closed must not open a browser for it."""
    world.task("task-one", "stopped")
    world.store.close("task-one", USER)
    world.pool.close("task-one")
    world.browser("task-one").finish_closing()
    assert world.pool.viewer("task-one") is None
    assert session_key("task-one") not in world.pool.browsers and not world.pool.watched(session_key("task-one"))


def test_a_view_with_no_room_for_a_browser_is_refused_at_once(world):
    world.task("task-one")
    world.task("task-two")
    world.store.create("task-three", "Find three", CALLER)
    assert world.pool.viewer("task-three") is None
    assert not world.pool.watched("s_task-three") and world.pool.status()["waiting"] == 0


def test_stop_ends_the_run_and_drops_messages_waiting_for_a_browser(world):
    world.task("task-one")
    world.task("task-two")
    world.task("task-three", state="queued")
    world.store.stop("task-three", CALLER)
    world.pool.stop("task-three")
    assert world.pool.waiting == [] and world.pool.pending == {}
    world.store.stop("task-one", CALLER)
    world.pool.stop("task-one")
    assert world.browser("task-one").stops == 1


def test_pause_and_resume_reach_the_run(world):
    world.task("task-one")
    world.pool.pause("task-one")
    world.pool.resume("task-one")
    assert world.browser("task-one").pauses == [True, False]


def test_closing_a_task_closes_its_browser(world):
    world.task("task-one", state="stopped")
    world.pool.close("task-one")
    assert world.browser("task-one").closing and world.browser("task-one").items[-1] == CLOSE


def test_a_borrowed_browser_does_its_chore_then_closes(world):
    done = []
    world.pool.borrow("s_smoke-1", lambda browser: done.append(browser.key))
    browser = world.pool.browsers["s_smoke-1"]
    chore = browser.items[0]
    assert isinstance(chore, Chore) and browser.task_id is None
    chore.work(browser)
    assert done == ["s_smoke-1"] and browser.closing and browser.items[-1] == CLOSE


def test_status_reports_the_box_the_browsers_and_the_waiting(tmp_path):
    world = World(tmp_path, memory=Memory(0.4234))
    world.task("task-one")
    world.box.is_ready = False
    assert world.pool.status() == {"ready": False, "browsers": 1, "waiting": 0, "memory": 0.423}
    assert world.probe.held == []


def test_service_workers_are_checked_in_each_open_browser(world):
    world.task("task-one")
    world.pool.tick()
    assert world.box.service_worker_checks == ["s_task-one"]


def test_shutdown_closes_every_browser_and_stops_their_runs(world):
    world.task("task-one")
    world.task("task-two", state="stopped")
    world.pool.shutdown()
    assert all(browser.closing and browser.shutting_down and browser.stops == 1 for browser in world.made)


# The memory guard

def test_no_new_browser_opens_above_the_no_new_browser_mark(tmp_path):
    memory = Memory(0.71)
    world = World(tmp_path, memory=memory)
    world.task("task-one", state="queued")
    assert world.pool.browsers == {} and world.pool.waiting == ["s_task-one"]
    memory.use = 0.69
    world.pool.tick()
    assert "s_task-one" in world.pool.browsers


def test_above_the_close_one_mark_one_idle_browser_closes_each_check(tmp_path):
    memory = Memory(0.1)
    world = World(tmp_path, memory=memory, task_browsers=3)
    world.task("task-one", state="stopped")
    world.later(1)
    world.task("task-two", state="stopped")
    world.task("task-three", state="waiting")
    memory.use = 0.86
    world.pool.tick()
    assert [browser.closing for browser in world.made] == [True, False, False]
    world.pool.tick()
    assert [browser.closing for browser in world.made] == [True, True, False], "never one waiting on the user"


def test_between_the_marks_an_idle_browser_closes_only_while_a_task_waits(tmp_path):
    memory = Memory(0.1)
    world = World(tmp_path, memory=memory, task_browsers=3)
    world.task("task-one", state="stopped")
    memory.use = 0.8
    world.pool.tick()
    assert not world.made[0].closing
    world.task("task-two", state="queued")
    world.pool.tick()
    assert world.made[0].closing


def test_the_memory_guard_reads_the_cgroup_and_is_off_without_a_limit(tmp_path):
    assert cgroup_memory(tmp_path / "none") is None, "no cgroup (not Linux): nothing to guard"
    (tmp_path / "memory.max").write_text("max\n")
    assert cgroup_memory(tmp_path) is None, "a container with no limit"
    (tmp_path / "memory.max").write_text("1000\n")
    (tmp_path / "memory.current").write_text("900\n")
    (tmp_path / "memory.swap.current").write_text("50\n")
    (tmp_path / "memory.stat").write_text("anon 500\ninactive_file 250\nactive_file 100\n")
    assert cgroup_memory(tmp_path)() == pytest.approx(0.7), "page cache nobody touched does not count; swap does"


def test_the_screen_of_an_open_browser_is_found_without_opening_or_watching(world):
    world.task("task-one")
    world.store.create("task-two", "Find two", CALLER)
    assert world.pool.screen("task-one") == "/run/stealthbox/screens/100" and world.pool.screen("task-two") is None
    assert len(world.pool.browsers) == 1 and not world.pool.watched("s_task-one")


def test_a_view_can_open_a_browser_while_there_is_a_place_to_take(world):
    world.task("task-one")
    world.store.create("task-three", "Find three", CALLER)
    assert world.pool.can_open("task-one") and world.pool.can_open("task-three")
    world.task("task-two")
    # At the cap with every browser busy: no place.
    assert not world.pool.can_open("task-three") and world.pool.can_open("task-one")
    world.store.result("task-two", 2, DONE, None, "Found.", [], 0.0, None)
    # An idle task's browser can be taken.
    assert world.pool.can_open("task-three")
    assert len(world.pool.browsers) == 2 and not any(browser.closing for browser in world.made)


def test_no_view_can_open_a_browser_above_the_no_new_browser_mark(tmp_path):
    world = World(tmp_path, memory=Memory(0.71))
    world.store.create("task-one", "Find one", CALLER)
    assert not world.pool.can_open("task-one")


# A task in the caller's own tab of the main browser

TAB = "4F1C0A2B9D8E7F6A5B4C3D2E1F0A9B8C"


def test_a_task_in_a_tab_works_in_the_main_browser_at_once_and_takes_no_place(world):
    world.task("task-one")
    world.task("task-two")
    world.task("task-three", tab=TAB)
    helper = world.browser("task-three")
    assert helper.tab == TAB and helper.items == [RunMessage(2)], "at the cap, and still not made to wait"
    assert world.made[0].tab is None and not any(browser.closing for browser in world.made)
    assert world.pool.status()["browsers"] == 2 and world.pool.status()["waiting"] == 0
    world.task("task-four", state="queued")
    assert "s_task-four" not in world.pool.browsers, "the helper took no task browser's place"
    world.store.create("task-five", "Find five", CALLER, tab="0123456789ABCDEF")
    assert world.pool.can_open("task-five")


def test_a_task_in_a_tab_opens_in_the_main_browser_above_the_no_new_browser_mark(tmp_path):
    world = World(tmp_path, memory=Memory(0.9))
    world.task("task-one", tab=TAB)
    assert world.browser("task-one").items == [RunMessage(2)] and world.pool.can_open("task-one")


def test_an_idle_task_in_a_tab_is_never_closed_to_make_room(world):
    world.task("task-one", state="stopped", tab=TAB)
    world.later(10)
    world.task("task-two", state="stopped")
    world.task("task-three")
    world.task("task-four", state="queued")
    helper, two, three = world.made
    assert two.closing and not helper.closing, "closing the main browser's helper frees no place"


def test_the_main_browsers_service_workers_are_not_the_pools_to_close(world):
    world.task("task-one")
    world.task("task-two", tab=TAB)
    world.pool.tick()
    assert world.box.service_worker_checks == ["s_task-one"]
