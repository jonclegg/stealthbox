"""The pool's rules, with browsers that only record what they are asked and a box that answers
from memory: a browser per bot and its id, swap-aware admission with no fixed count cap,
idle close and its exceptions, the memory guard, taking over, help runs in the browser a
task names, live views, the front page each check, and never a lock held across a browser
or box call."""

from __future__ import annotations

import errno
import re
import threading
from pathlib import Path

import pytest

from stealthbox.config import Config
from stealthbox.data import Data
from stealthbox.memory import MemoryReading, cgroup_memory, parse_pressure
from stealthbox.pool.box import BoxError, Opened
from stealthbox.pool.browser import AWAKE, CLOSE, Chore, Open, Release, RunMessage
from stealthbox.pool.pool import TaskPool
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
        self.failure_status: int | None = None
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
                status = re.search(r"\((\d{3})\)", self.fails)
                self.failure_status = int(status.group(1)) if status else None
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
        self.navigations: list[tuple[str, str]] = []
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
        self.held_calls.append((key, held))

    def navigate(self, key: str, url: str) -> None:
        self.probe("navigate")
        self.navigations.append((key, url))

    def close(self, key: str) -> bool:
        self.probe("close")
        self.closed.append(key)
        return True

    def close_idle_service_workers(self, key: str) -> list[str]:
        self.probe("close_idle_service_workers")
        self.service_worker_checks.append(key)
        return []


class Memory:
    def __init__(self, commit: float = 0.1, ram: float = 0.1, swap: float = 0.0,
                 unswappable: float = 0.0, psi_some_10: float = 0.0, psi_some_60: float = 0.0,
                 psi_full_10: float = 0.0, psi_full_60: float = 0.0):
        self.reading = MemoryReading(commit=commit, ram=ram, swap=swap, unswappable=unswappable,
                                     psi_some_10=psi_some_10, psi_some_60=psi_some_60,
                                     psi_full_10=psi_full_10, psi_full_60=psi_full_60)

    def __call__(self) -> MemoryReading:
        return self.reading


class World:
    def __init__(self, tmp_path, memory=None, **limits):
        self.config = Config(data_dir=tmp_path / "data", **{"browser_idle_seconds": 600, **limits})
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
            self.store.question(task_id, 2, CALLER, "Sign in, please.", "http://console", 0.0, None)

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


def test_there_is_no_fixed_browser_count_limit(world):
    opened = [world.open() for _ in range(6)]
    assert len(opened) == 6 and len(world.pool.browsers) == 6


def test_no_new_browser_opens_when_memory_swap_pinned_or_pressure_is_short(tmp_path):
    memory = Memory(commit=0.76)
    world = World(tmp_path, memory=memory)
    with pytest.raises(PoolFull, match="memory is short"):
        world.pool.open(None)
    memory.reading = MemoryReading(commit=0.40, ram=0.40, swap=0.81)
    with pytest.raises(PoolFull, match="swap is short"):
        world.pool.open(None)
    memory.reading = MemoryReading(commit=0.40, ram=0.40, unswappable=0.71)
    with pytest.raises(PoolFull, match="unswappable memory is short"):
        world.pool.open(None)
    memory.reading = MemoryReading(commit=0.40, ram=0.40, psi_some_60=16.0)
    with pytest.raises(PoolFull, match="memory is thrashing"):
        world.pool.open(None)
    memory.reading = MemoryReading(commit=0.74, ram=0.95, swap=0.75, unswappable=0.50, psi_some_60=2.0)
    assert world.pool.open(None)["id"] in world.pool.browsers, "high RAM with free swap and low PSI still opens"


def test_a_browser_that_does_not_open_frees_its_place_once_its_worker_closed_it_and_says_why(world):
    """Its worker closes it in the box as it ends; only then is the place free (a KeyError
    freeing it twice was a 500 to the bot)."""
    world.fails = "the box refused POST /sessions/b_x/open (502): GeoIP"
    with pytest.raises(BoxError, match="the browser could not be opened: the box refused") as refused:
        world.pool.open(None)
    assert refused.value.status == 502, "the box's status goes with it"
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
    for call in (world.pool.view, world.pool.take, world.pool.give, world.pool.close_browser, world.pool.shot):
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


# Taking over

def test_taking_over_holds_the_browser_in_the_box_and_pauses_its_help_run_until_handed_back(world):
    browser = world.open()
    world.task("task-one", browser)
    changes = world.store.changes
    world.pool.take(browser.key)
    assert world.box.held_calls == [(browser.key, True)] and world.pool.view(browser.key)["held"]
    assert world.store.state("task-one").paused and browser.pauses == [True]
    assert world.pool.watched(browser.key), "held awake while the owner has it"
    world.pool.give(browser.key)
    assert world.box.held_calls[-1] == (browser.key, False) and not world.pool.view(browser.key)["held"]
    assert not world.store.state("task-one").paused and browser.pauses == [True, False]
    assert world.store.changes > changes + 1


def test_the_owner_sends_a_browser_to_an_address_and_it_shows_at_once(world):
    browser = world.open()
    changes = world.store.changes
    world.pool.go(browser.key, "https://www.google.com/")
    assert world.box.navigations == [(browser.key, "https://www.google.com/")]
    assert world.pool.view(browser.key)["url"] == "https://www.google.com/" and world.store.changes == changes + 1
    with pytest.raises(NoSuchBrowser):
        world.pool.go("b_" + "0" * 22, "https://www.google.com/")


def test_taking_over_a_browser_whose_run_has_ended_or_asks_is_no_failure(world):
    """The run can end between the check and the pause: the hold stands, and the owner is
    not told 409."""
    browser = world.open()
    world.task("task-one", browser, state="waiting")
    world.pool.take(browser.key)
    assert world.pool.view(browser.key)["held"] and not world.store.state("task-one").paused
    world.pool.give(browser.key)


def test_a_run_started_in_a_browser_the_owner_holds_starts_paused(world):
    browser = world.open()
    world.pool.take(browser.key)
    world.store.create("task-one", "Find it", CALLER, browser=browser.key)
    world.pool.run("task-one", 2)
    assert world.store.state("task-one").paused and browser.items[-1] == RunMessage("task-one", 2)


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
    memory.reading = MemoryReading(commit=0.95, ram=0.95)
    world.pool.tick()
    assert not asking.closing, "the owner may be signing in, or the bot answering"
    world.store.close("task-one", CALLER)
    world.pool.tick()
    assert asking.closing


def test_a_watched_held_or_working_browser_does_not_idle_close(world):
    watched, held = world.open(), world.open()
    world.pool.viewer(watched.key)
    world.pool.take(held.key)
    for browser in (watched, held):
        world.unused_for(browser, 10_000)
    world.pool.tick()
    assert not watched.closing and not held.closing
    world.pool.viewer_closed(watched.key)
    world.pool.give(held.key)
    held.working = True
    world.pool.tick()
    assert watched.closing and not held.closing


def test_soft_memory_close_spares_busy_browsers_and_closes_idle_ones_longest_unused_first(tmp_path):
    memory = Memory(0.1)
    world = World(tmp_path, memory=memory)
    busy, idle_a, idle_b, watched = world.open(), world.open(), world.open(), world.open()
    world.unused_for(busy, 10)
    world.unused_for(idle_a, 90)
    world.unused_for(idle_b, 200)
    world.unused_for(watched, 500)
    world.pool.viewer(watched.key)
    memory.reading = MemoryReading(commit=0.86, ram=0.95)
    world.pool.tick()
    assert [busy.closing, idle_a.closing, idle_b.closing, watched.closing] == [False, False, True, False]
    # While idle_b is still closing, soft close does not cascade onto idle_a.
    world.pool.tick()
    assert [busy.closing, idle_a.closing, idle_b.closing, watched.closing] == [False, False, True, False]
    idle_b.finish_closing()
    world.pool.tick()
    assert [busy.closing, idle_a.closing, watched.closing] == [False, True, False]
    idle_a.finish_closing()
    world.pool.tick()
    assert [busy.closing, watched.closing] == [False, False], \
        "soft close spares a busy browser used within browser_busy_grace_seconds"


def test_soft_close_also_triggers_on_swap_or_psi_full_60(tmp_path):
    memory = Memory(0.1)
    world = World(tmp_path, memory=memory)
    idle_a, idle_b = world.open(), world.open()
    world.unused_for(idle_a, 120)
    world.unused_for(idle_b, 120)
    memory.reading = MemoryReading(commit=0.50, ram=0.60, swap=0.91)
    world.pool.tick()
    closed = [b for b in (idle_a, idle_b) if b.closing]
    assert len(closed) == 1
    closed[0].finish_closing()
    other = idle_b if closed[0] is idle_a else idle_a
    memory.reading = MemoryReading(commit=0.50, ram=0.60, psi_full_60=16.0)
    world.pool.tick()
    assert other.closing


def test_emergency_memory_close_prefers_idle_then_closes_busy_on_commit_swap_or_psi(tmp_path):
    memory = Memory(0.1)
    world = World(tmp_path, memory=memory)
    busy, idle = world.open(), world.open()
    world.unused_for(busy, 2)
    world.unused_for(idle, 120)
    memory.reading = MemoryReading(commit=0.93, ram=0.98)
    world.pool.tick()
    assert idle.closing and not busy.closing
    idle.finish_closing()
    world.pool.tick()
    assert busy.closing
    busy.finish_closing()

    # Emergency also fires on swap and sustained full PSI thrashing.
    memory.reading = MemoryReading(commit=0.10, ram=0.10)
    busy_two = world.open()
    world.unused_for(busy_two, 1)
    memory.reading = MemoryReading(commit=0.50, ram=0.95, swap=0.96)
    world.pool.tick()
    assert busy_two.closing
    busy_two.finish_closing()

    memory.reading = MemoryReading(commit=0.10, ram=0.10)
    busy_three = world.open()
    world.unused_for(busy_three, 1)
    memory.reading = MemoryReading(commit=0.50, ram=0.95, psi_full_10=45.0)
    world.pool.tick()
    assert busy_three.closing


def test_concurrent_starting_browsers_reserve_commit_headroom(tmp_path):
    memory = Memory(commit=0.68)
    world = World(tmp_path, memory=memory, browser_open_seconds=0.05)
    world.slow = True
    started = []
    # Seed a starting browser (box_browser is None, not closing).
    in_flight = world.pool._add("b_" + "a" * 22)
    assert in_flight.box_browser is None
    with pytest.raises(PoolFull, match="memory is short"):
        world.pool.open(None)
    assert started == []


def test_the_memory_guard_reads_the_cgroup_and_is_off_without_a_limit(tmp_path):
    assert cgroup_memory(tmp_path / "none") is None, "no cgroup (not Linux): nothing to guard"
    (tmp_path / "memory.max").write_text("max\n")
    assert cgroup_memory(tmp_path) is None, "a container with no limit"
    assert memory_reading(tmp_path, 8000, anon=2000, active_file=3000, inactive_file=2000).commit == 0.25, \
        "page cache does not count"
    assert memory_reading(tmp_path, 8000, anon=2000, shmem=4000, active_file=1000).commit == 0.75, \
        "Chrome's /dev/shm can be swapped, not dropped"
    # With an 8000 swap limit (16000 total): (8000 anon + 1200 kernel - 400 slab - 1000 swapcached + 5000 swapped) / 16000 = 0.80.
    reading = memory_reading(tmp_path, 8000, swap_limit=8000, anon=8000, swapcached=1000, swapped=5000,
                             unevictable=1600, kernel=1200, slab_reclaimable=400,
                             pressure="some avg10=1.50 avg60=3.25 avg300=0.00 total=99\n"
                                      "full avg10=0.50 avg60=0.75 avg300=0.00 total=10\n")
    assert reading.commit == pytest.approx(0.80)
    assert reading.swap == pytest.approx(5000 / 8000)
    assert reading.unswappable == pytest.approx((1600 + 1200 - 400) / 8000)
    assert (reading.psi_some_10, reading.psi_some_60, reading.psi_full_10, reading.psi_full_60) == (1.5, 3.25, 0.5, 0.75)


def test_parse_pressure_handles_missing_or_partial_lines():
    assert parse_pressure("") == (0.0, 0.0, 0.0, 0.0)
    assert parse_pressure("some avg10=12.5 avg60=4.0 avg300=1.0 total=50\n") == (12.5, 4.0, 0.0, 0.0)


MB = 1024 * 1024
GB = 1024 * MB


def memory_reading(tmp_path, limit, swap_limit=0, anon=0, shmem=0, active_file=0, inactive_file=0,
                   kernel=0, slab_reclaimable=0, swapcached=0, swapped=0, unevictable=0, pressure=None,
                   meminfo=None):
    """The guard's reading of a cgroup whose memory.current is the sum of its parts, as the
    kernel counts it: shmem is file memory, off the file lists; reclaimable slab is kernel memory."""
    (tmp_path / "memory.max").write_text(f"{limit}\n")
    swap_max_file = tmp_path / "memory.swap.max"
    if swap_limit is None:
        swap_max_file.unlink(missing_ok=True)
    else:
        swap_max_file.write_text(f"{swap_limit}\n")
    (tmp_path / "memory.current").write_text(f"{anon + shmem + active_file + inactive_file + kernel}\n")
    swap_cur_file = tmp_path / "memory.swap.current"
    if swapped is None:
        swap_cur_file.unlink(missing_ok=True)
    else:
        swap_cur_file.write_text(f"{swapped}\n")
    (tmp_path / "memory.stat").write_text(
        f"anon {anon}\nfile {shmem + active_file + inactive_file}\nkernel {kernel}\nshmem {shmem}\n"
        f"swapcached {swapcached}\ninactive_file {inactive_file}\nactive_file {active_file}\n"
        f"slab_reclaimable {slab_reclaimable}\nslab_unreclaimable 0\nunevictable {unevictable}\n")
    pressure_file = tmp_path / "memory.pressure"
    if pressure is None:
        pressure_file.unlink(missing_ok=True)
    else:
        pressure_file.write_text(pressure)
    meminfo_path = tmp_path / "meminfo"
    if meminfo is None:
        meminfo_path.unlink(missing_ok=True)
    else:
        meminfo_path.write_text(meminfo)
    return cgroup_memory(tmp_path, meminfo=meminfo_path)()


def test_swap_limit_is_capped_by_host_swap_total_and_handles_max_or_missing(tmp_path):
    # 0-swap host: Docker's 8 GB swap_limit is capped to 0, so 5.5 GB RAM / 6 GB RAM = 91.7%.
    zero_swap = memory_reading(tmp_path, limit=6 * GB, swap_limit=8 * GB, anon=5500 * MB,
                               meminfo="MemTotal: 16000000 kB\nSwapTotal: 0 kB\n")
    assert zero_swap.commit == pytest.approx(5500 / 6144, rel=1e-2)
    assert zero_swap.swap == 0.0

    # 2 GB host swap caps an 8 GB container swap limit to 2 GB (8 GB total).
    small_swap = memory_reading(tmp_path, limit=6 * GB, swap_limit=8 * GB, anon=4 * GB, swapped=1 * GB,
                                meminfo="SwapTotal: 2097152 kB\n")
    assert small_swap.commit == pytest.approx(5 / 8, rel=1e-2)
    assert small_swap.swap == pytest.approx(0.5, rel=1e-2)

    # memory.swap.max == "max" uses host SwapTotal.
    max_swap = memory_reading(tmp_path, limit=6 * GB, swap_limit="max", anon=3 * GB, swapped=2 * GB,
                              meminfo="SwapTotal: 4194304 kB\n")
    assert max_swap.commit == pytest.approx(5 / 10, rel=1e-2)
    assert max_swap.swap == pytest.approx(0.5, rel=1e-2)

    # Missing swap files fall back cleanly to RAM limit.
    no_swap_files = memory_reading(tmp_path, limit=6 * GB, swap_limit=None, swapped=None, anon=3 * GB)
    assert no_swap_files.commit == pytest.approx(0.5) and no_swap_files.swap == 0.0


def test_memory_pressure_eopnotsupp_disables_psi_cleanly(tmp_path, monkeypatch):
    memory_reading(tmp_path, limit=6 * GB, swap_limit=8 * GB, anon=2 * GB,
                   pressure="some avg10=1.0 avg60=2.0 avg300=0.0 total=1\n")
    pressure_path = tmp_path / "memory.pressure"
    real_read_text = Path.read_text

    def fail_pressure(self, *args, **kwargs):
        if self == pressure_path:
            raise OSError(errno.EOPNOTSUPP, "Operation not supported")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", fail_pressure)
    reader = cgroup_memory(tmp_path, meminfo=tmp_path / "missing-meminfo")
    reading = reader()
    assert reading.commit == pytest.approx(2 / 14, rel=1e-2)
    assert (reading.psi_some_10, reading.psi_some_60, reading.psi_full_10, reading.psi_full_60) == (0.0, 0.0, 0.0, 0.0)


def test_a_laptop_on_dec_2_reads_well_under_the_close_one_mark(tmp_path):
    """The guard closed a browser on a chat site five times at these numbers: 6 GB limit, 8 GB swap,
    265 MB anon, 1.6 GB of page cache, 860 MB of old swap."""
    laptop = dict(limit=6 * GB, swap_limit=8 * GB, anon=265 * MB, active_file=1600 * MB, kernel=100 * MB,
                  slab_reclaimable=50 * MB, swapped=860 * MB)
    assert memory_reading(tmp_path, **laptop).commit < 0.15
    laptop["active_file"] = 6 * GB - 265 * MB - 100 * MB
    assert memory_reading(tmp_path, **laptop).commit < 0.15, "page cache filling the cgroup changes nothing"


def test_resting_browsers_in_swap_leave_room_for_active_browsers(tmp_path):
    """6 GB RAM + 8 GB swap: 3 GB active in RAM + 4 GB resting in swap = 50% of total capacity,
    well under the 75% no-new-browser mark when PSI is low."""
    reading = memory_reading(tmp_path, limit=6 * GB, swap_limit=8 * GB, anon=3000 * MB, swapped=4000 * MB,
                             kernel=200 * MB, slab_reclaimable=50 * MB)
    config = Config(data_dir=tmp_path)
    assert reading.commit == pytest.approx(7150 / (14 * 1024), rel=1e-2)
    assert reading.commit < config.memory_no_new_browser


def test_ram_plus_swap_near_total_limit_reads_above_the_close_one_mark(tmp_path):
    reading = memory_reading(tmp_path, limit=6 * GB, swap_limit=8 * GB, anon=5400 * MB, swapped=7000 * MB,
                             active_file=300 * MB, kernel=100 * MB, slab_reclaimable=50 * MB)
    assert reading.commit > Config(data_dir=tmp_path).memory_close_one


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


def test_a_borrowed_browser_waits_for_memory_room_and_dispatches_one_per_check(tmp_path):
    memory = Memory(commit=0.80)
    world = World(tmp_path, memory=memory)
    world.pool.borrow("s_smoke.1", lambda browser: None, lambda why: None)
    world.pool.borrow("s_smoke.2", lambda browser: None, lambda why: None)
    assert "s_smoke.1" not in world.pool.browsers and world.pool.status()["waiting"] == 2
    memory.reading = MemoryReading(commit=0.40, ram=0.40)
    world.pool.tick()
    assert "s_smoke.1" in world.pool.browsers and "s_smoke.2" not in world.pool.browsers
    assert world.pool.status()["waiting"] == 1
    world.pool.tick()
    assert "s_smoke.2" in world.pool.browsers and world.pool.status()["waiting"] == 0


def test_at_the_start_the_bots_browsers_the_box_runs_are_taken_up_and_the_rest_closed(world):
    bots, held = "b_" + "Abc123" * 3 + "Zz99", "b_" + "Held12" * 3 + "Zz99"
    world.box.running = {bots: {"egress": "proxy", "opened": 1_699_000_000.0, "idle_seconds": 30, "held": False},
                         held: {"egress": "direct", "opened": 1_699_000_000.0, "idle_seconds": 3, "held": True},
                         "s_smoke.0a1b": {"egress": "direct", "opened": 1_699_000_000.0, "idle_seconds": 3,
                                          "held": False},
                         "s_task-one": {"egress": "direct", "opened": 1_699_000_000.0, "idle_seconds": 3,
                                        "held": False}}
    world.pool.take_up()
    assert set(world.pool.browsers) == {bots, held} and world.pool.browsers[bots].items == [Open(None, "proxy", adopted=True)]
    assert world.box.closed == ["s_smoke.0a1b", "s_task-one"]
    # The owner's hold outlives the API's restart: still held, still spared.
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
