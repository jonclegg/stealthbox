"""The pool: a browser in the box for each task, within the limits.

A task in the caller's own tab of the main browser (its `tab`) works there: its browser is
the main browser, which the box keeps running, so it takes no place, waits for none and
opens whatever the memory.

At most Config.task_browsers browsers at once. A task with work and no browser waits;
when the cap is reached the least recently used idle task gives its browser up, and a
waiting task gets one when a browser closes. A task is idle when it is stopped (not
working, not waiting on anyone) and nobody watches it: a task waiting on the user or the
caller, or one being watched, keeps its browser, whatever the time. Idle tasks give their
browsers up after Config.idle_seconds.

The memory guard reads the container's cgroup: above Config.memory_no_new_browser no new
browser opens, and above Config.memory_close_one (or above the first while a task waits)
one idle browser closes at each check. Tabs that CDP clients left open once filled a
laptop's memory and swap, the kernel killed processes host-wide, and Chrome hung for three
hours.

One lock guards the pool's own state. It is never held across a call to a browser or to
the box: the API calls in on its event loop and a worker calls back from its thread, and
neither may wait on the other's browser.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from stealthbox.config import Config
from stealthbox.pool.box import Box, BoxError, session_key
from stealthbox.agent.loop import first_line
from stealthbox.pool.browser import AWAKE, CLOSE, OPEN, Chore, Owner, RunMessage
from stealthbox.tasks.log import STOPPED, WAITING
from stealthbox.tasks.store import TaskStore

logger = logging.getLogger("stealthbox.pool")

CGROUP = Path("/sys/fs/cgroup")
VIEWER_POLL_SECONDS = 0.1


class PoolBrowser(Protocol):
    """A browser as the pool holds it (browser.TaskBrowser)."""

    key: str
    task_id: str | None
    tab: str | None
    closing: bool
    shutting_down: bool
    opened: threading.Event
    thread: threading.Thread

    @property
    def busy(self) -> bool: ...

    @property
    def screen_socket(self) -> str | None: ...

    def start(self) -> None: ...

    def put(self, item: object) -> None: ...

    def stop_run(self) -> None: ...

    def pause_run(self, paused: bool) -> None: ...


BrowserFactory = Callable[[str, "str | None", "str | None", Owner], PoolBrowser]   # key, task, tab, owner


def cgroup_memory(cgroup: Path = CGROUP) -> Callable[[], float] | None:
    """A reading of the fraction of the container's memory limit in use, or None when the
    container has no limit (or there is no cgroup, off Linux): then there is nothing to guard.

    In use is what the kernel cannot simply drop (everything but page cache nobody touched
    lately, inactive_file) and what it swapped out, so above 1 the container swaps."""
    limit_file = cgroup / "memory.max"
    if not limit_file.exists() or limit_file.read_text().strip() == "max":
        return None
    limit = int(limit_file.read_text())

    def use() -> float:
        current = int((cgroup / "memory.current").read_text())
        swapped = int((cgroup / "memory.swap.current").read_text())
        stat = dict(line.split() for line in (cgroup / "memory.stat").read_text().splitlines())
        return (current - int(stat["inactive_file"]) + swapped) / limit
    return use


class TaskPool:
    def __init__(self, config: Config, store: TaskStore, box: Box, browsers: BrowserFactory,
                 memory: Callable[[], float] | None, clock: Callable[[], float] = time.monotonic):
        self.config = config
        self.store = store
        self.box = box
        self.make_browser = browsers
        self.memory = memory
        self.clock = clock
        self.lock = threading.Lock()
        self.browsers: dict[str, PoolBrowser] = {}
        self.waiting: list[str] = []                     # keys with work and no browser, oldest first
        self.pending: dict[str, list[object]] = {}       # their work
        self.tasks: dict[str, str | None] = {}           # each key's task (None: a borrowed browser)
        self.last_used: dict[str, float] = {}
        self.viewers: dict[str, int] = {}
        self.stopping = threading.Event()
        self.housekeeping = threading.Thread(target=self._keep_house, name="pool", daemon=True)
        if memory is None:
            logger.info("The container has no memory limit, so the memory guard is off")
        else:
            logger.info("The memory guard is on: no new browser above %.0f%% of the limit, one idle browser "
                        "closed above %.0f%%", config.memory_no_new_browser * 100, config.memory_close_one * 100)

    def start(self) -> None:
        self.housekeeping.start()

    # The Pool protocol: called on the API's event loop, so none of these waits on a browser

    def run(self, task_id: str, message: int) -> None:
        use = self._memory_use()
        with self.lock:
            self._queue(session_key(task_id), task_id, RunMessage(message))
            self._dispatch(use)

    def stop(self, task_id: str) -> None:
        key = session_key(task_id)
        with self.lock:
            # The task store has ended the messages no run started; the run in progress ends here.
            self._drop_pending(key, lambda item: isinstance(item, RunMessage))
            browser = self.browsers.get(key)
        if browser is not None:
            browser.stop_run()

    def pause(self, task_id: str) -> None:
        with self.lock:
            browser = self.browsers.get(session_key(task_id))
        if browser is not None:
            browser.pause_run(True)

    def resume(self, task_id: str) -> None:
        with self.lock:
            browser = self.browsers.get(session_key(task_id))
        if browser is not None:
            browser.pause_run(False)

    def close(self, task_id: str) -> None:
        key = session_key(task_id)
        with self.lock:
            self._drop_pending(key, lambda item: True)
            browser = self.browsers.get(key)
            if browser is not None and not browser.closing:
                self._close(browser, "its task was closed")

    def viewer(self, task_id: str) -> str | None:
        """The unix socket the task's screen is served on; the browser is opened first if the task has
        none, unless the task is closed. Counts a watcher until `viewer_closed` when it returns a
        socket, and none when it returns None. Blocks while the browser opens: the API calls it
        off its event loop."""
        key = session_key(task_id)
        use = self._memory_use()
        with self.lock:
            if self.store.state(task_id).closed:
                return None  # it gave its browser up
            self.viewers[key] = self.viewers.get(key, 0) + 1
            self.last_used[key] = self.clock()
            browser = self.browsers.get(key)
            if browser is None or browser.closing:
                if OPEN not in self.pending.get(key, []):
                    self._queue(key, task_id, OPEN)
                self._dispatch(use)
                if key not in self.browsers and not any(item.closing for item in self.browsers.values()):
                    # No room, and none being made: say so now rather than after a long wait.
                    self._drop_pending(key, lambda item: item == OPEN)
                    self._unwatch(key)
                    return None
            else:
                # Connected again first if its connection has gone; held awake while watched.
                browser.put(OPEN)
        deadline = time.monotonic() + self.config.browser_open_seconds
        while time.monotonic() < deadline:
            with self.lock:
                browser = self.browsers.get(key)
            # Read once: its connection can drop between two reads, and a view answered with
            # no socket must not stay counted as a watcher.
            screen = browser.screen_socket if browser is not None and not browser.closing else None
            if screen is not None:
                browser.put(AWAKE)
                return screen
            time.sleep(VIEWER_POLL_SECONDS)
        with self.lock:
            self._unwatch(key)
        return None

    def viewer_closed(self, task_id: str) -> None:
        """A live view of the task ended."""
        key = session_key(task_id)
        with self.lock:
            self._unwatch(key)

    def screen(self, task_id: str) -> str | None:
        """The unix socket the task's open browser's screen is served on; None while it has no
        browser open. Opens nothing and counts no watcher."""
        with self.lock:
            browser = self.browsers.get(session_key(task_id))
        if browser is None or browser.closing or not browser.opened.is_set():
            return None
        return browser.screen_socket

    def can_open(self, task_id: str) -> bool:
        """Whether a live view could have a browser for the task now: it has one, or there is
        a place (free, being freed, or an idle task's to take) and the memory to spare."""
        key = session_key(task_id)
        use = self._memory_use()
        with self.lock:
            browser = self.browsers.get(key)
            if browser is not None and not browser.closing or self.store.state(task_id).tab is not None:
                return True
            if use is not None and use > self.config.memory_no_new_browser:
                return False
            return (len(self._own_browsers()) < self.config.task_browsers
                    or any(item.closing for item in self.browsers.values())
                    or self._least_recently_used_idle() is not None)

    def tab_open(self, tab: str) -> bool:
        """Whether the main browser has the tab open. Asks the box, never under the lock."""
        return tab in self.box.tabs()

    def open_tabs(self) -> list[dict]:
        """The main browser's open tabs. Asks the box, never under the lock."""
        return self.box.open_tabs()

    def show_tab(self, tab: str) -> None:
        self.box.show_tab(tab)

    def main_screen(self) -> str:
        return self.box.main_browser().rfb_socket

    def open_browsers(self) -> list[str]:
        """Tasks whose own browser is open (a smoke test's is no task's; a task in the
        caller's tab has none of its own)."""
        with self.lock:
            return [browser.task_id for browser in self._own_browsers()
                    if browser.task_id is not None and not browser.closing and browser.opened.is_set()]

    def status(self) -> dict:
        ready = self.box.ready()
        use = self._memory_use()
        with self.lock:
            return {"ready": ready, "browsers": len(self._own_browsers()), "waiting": len(self.waiting),
                    "memory": round(use, 3) if use is not None else 0.0}

    # Borrowed browsers

    def borrow(self, key: str, chore: Callable[[object], None]) -> None:
        """Do `chore` in a browser of its own under `key`, which closes after it."""
        def then_close(browser) -> None:
            chore(browser)
            with self.lock:
                self._close(browser, "its chore is done")
        use = self._memory_use()
        with self.lock:
            self._queue(key, None, Chore(then_close))
            self._dispatch(use)

    # What browsers ask (Owner)

    def watched(self, key: str) -> bool:
        with self.lock:
            return self.viewers.get(key, 0) > 0

    def keys(self) -> set[str]:
        with self.lock:
            return set(self.browsers)

    def closed(self, browser: PoolBrowser) -> None:
        use = self._memory_use()
        with self.lock:
            if self.browsers.get(browser.key) is browser:
                del self.browsers[browser.key]
            self._dispatch(use)

    # Housekeeping

    def tick(self) -> None:
        """One check: idle browsers past their time close, the memory guard acts, waiting
        tasks get a browser if there is room now, and idle service workers stop."""
        use = self._memory_use()
        with self.lock:
            now = self.clock()
            for browser in self.browsers.values():
                if browser.busy:
                    self.last_used[browser.key] = now  # a task's time idle counts from its run's end
            for browser in self._idle():
                if now - self.last_used.get(browser.key, now) >= self.config.idle_seconds:
                    self._close(browser, f"its task was idle for {self.config.idle_seconds:.0f} s")
            if use is not None and (use > self.config.memory_close_one
                                    or (use > self.config.memory_no_new_browser and self.waiting)):
                browser = self._least_recently_used_idle()
                if browser is not None:
                    self._close(browser, f"memory is at {use:.0%} of the limit")
            self._dispatch(use)
            # The main browser's service workers are the box's and its callers' business.
            open_browsers = [browser.key for browser in self.browsers.values()
                             if browser.tab is None and not browser.closing and browser.opened.is_set()]
        for key in open_browsers:
            try:
                stopped = self.box.close_idle_service_workers(key)
            except BoxError as error:
                # Starting, closing or restarting: the next check catches up.
                logger.info("Idle service workers of %s not checked: %s", key, first_line(error))
                continue
            if stopped:
                logger.info("Stopped %d idle service workers in %s", len(stopped), key)

    def shutdown(self) -> None:
        """Close every browser, copying its cookies back. A run cut off is not reported: at
        the next start its task reads failed, interrupted, as after any restart."""
        self.stopping.set()
        with self.lock:
            self.waiting.clear()
            self.pending.clear()
            browsers = list(self.browsers.values())
            for browser in browsers:
                browser.shutting_down = True
                if not browser.closing:
                    self._close(browser, "Stealthbox is stopping")
        for browser in browsers:
            browser.stop_run()
        deadline = time.monotonic() + self.config.browser_open_seconds
        for browser in browsers:
            browser.thread.join(max(0.0, deadline - time.monotonic()))

    def take_up_waiting(self) -> None:
        """At the start: the browsers of the tasks waiting on someone that the box still runs
        are connected again, or the box would close them with no client while the person is
        finishing a sign-in in one."""
        try:
            running = self.box.sessions()
        except BoxError as error:
            logger.warning("The browsers of waiting tasks were not taken up: %s", first_line(error))
            return
        use = self._memory_use()
        with self.lock:
            for task_id, state, _steps in self.store.tasks():
                key = session_key(task_id)
                if state.state == WAITING and key in running:
                    logger.info("Taking up the browser of %s, which waits on the %s", task_id, state.waiting.who)
                    self._queue(key, task_id, OPEN)
            self._dispatch(use)

    def _keep_house(self) -> None:
        try:
            self.take_up_waiting()
            while not self.stopping.wait(self.config.pool_check_seconds):
                self.tick()
        except BaseException:
            logger.critical("The pool's housekeeping died; exiting so the supervisor starts the API again",
                            exc_info=True)
            os._exit(1)

    # Under the lock

    def _memory_use(self) -> float | None:
        return self.memory() if self.memory is not None else None

    def _queue(self, key: str, task_id: str | None, item: object) -> None:
        self.last_used[key] = self.clock()
        browser = self.browsers.get(key)
        if browser is not None and not browser.closing:
            browser.put(item)
            return
        self.tasks[key] = task_id
        self.pending.setdefault(key, []).append(item)
        if key not in self.waiting:
            self.waiting.append(key)

    def _drop_pending(self, key: str, dropped: Callable[[object], bool]) -> None:
        kept = [item for item in self.pending.get(key, []) if not dropped(item)]
        if kept:
            self.pending[key] = kept
            return
        self.pending.pop(key, None)
        if key in self.waiting:
            self.waiting.remove(key)

    def _unwatch(self, key: str) -> None:
        self.viewers[key] = max(0, self.viewers.get(key, 0) - 1)
        self.last_used[key] = self.clock()
        browser = self.browsers.get(key)
        if browser is not None and not browser.closing:
            browser.put(AWAKE)

    def _dispatch(self, use: float | None) -> None:
        """Give waiting tasks a browser, oldest first, while there is room and memory. A task in
        the caller's tab needs neither, and never waits behind one that does."""
        room = True
        for key in list(self.waiting):
            if key in self.browsers:
                continue  # its last browser is still closing; it gets a new one once that is done
            task_id = self.tasks[key]
            tab = self.store.state(task_id).tab if task_id is not None else None
            if tab is None:
                if not room:
                    continue
                if len(self._own_browsers()) >= self.config.task_browsers:
                    room = False
                    # One closing already frees a place; closing another would leave one spare.
                    if not any(browser.closing for browser in self._own_browsers()):
                        idle = self._least_recently_used_idle()
                        if idle is not None:
                            self._close(idle, "a waiting task needs its place")
                    continue
                if use is not None and use > self.config.memory_no_new_browser:
                    room = False
                    continue
            self.waiting.remove(key)
            browser = self.make_browser(key, task_id, tab, self)
            self.browsers[key] = browser
            browser.start()
            for item in self.pending.pop(key):
                browser.put(item)
            if tab is None:
                logger.info("Opened a browser for %s (%d of %d)", key, len(self._own_browsers()),
                            self.config.task_browsers)
            else:
                logger.info("Working for %s in tab %s of the main browser", key, tab)

    def _own_browsers(self) -> list[PoolBrowser]:
        """The browsers that take a place: every one but a task's in the caller's tab."""
        return [browser for browser in self.browsers.values() if browser.tab is None]

    def _idle(self) -> list[PoolBrowser]:
        """Browsers whose task is stopped, with no work queued, that nobody watches. A task
        waiting on the user or the caller keeps its browser: the person finishing a sign-in
        is working in it."""
        return [browser for browser in self.browsers.values()
                if browser.task_id is not None and not browser.closing and not browser.busy
                and not self.viewers.get(browser.key) and self.store.state(browser.task_id).state == STOPPED]

    def _least_recently_used_idle(self) -> PoolBrowser | None:
        """The idle browser to close for a place or for memory: never the main browser's."""
        return min((browser for browser in self._idle() if browser.tab is None),
                   key=lambda browser: self.last_used.get(browser.key, 0.0), default=None)

    def _close(self, browser: PoolBrowser, why: str) -> None:
        logger.info("Closing the browser of %s: %s", browser.key, why)
        browser.closing = True
        browser.put(CLOSE)
