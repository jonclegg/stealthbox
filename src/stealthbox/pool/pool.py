"""The pool: a browser in the box for each bot that asks for one, within the container's memory.

A bot opens a browser (`open`) and gets its id, `b_` and 22 random letters and digits, the
only handle: every later call names it. There is no fixed browser count limit: a new browser
opens whenever the container's total memory (RAM + swap), swap, pinned RAM and Linux PSI
memory pressure have room; there is no queue, so a bot told no (PoolFull) closes one of its
own or waits. A smoke test borrows a browser of its own under a key no bot's browser can
have, and waits for a place.

A browser closes when its bot closes it, when Stealthbox stops, or when nothing has used it
(no CDP command that wakes it, no input, as the box counts it) for
Config.browser_idle_seconds. One being watched in the console, held by the owner, or with a
help run working in it does not idle-close. Under memory or swap pressure, the browser
unused longest (past Config.browser_busy_grace_seconds) closes, one each check; only at the
emergency ceiling does an actively used browser close, so the container never hits the
kernel OOM killer or hangs.

A help run (a task's message) works in the bot's browser the task names; the store makes
sure one task at a time works or waits there. Taking a browser over in the console holds it
(the box refuses outside input) and pauses a help run working in it; handing it back
resumes it.

At each check the pool reads each open browser's front page, so the console's list follows
it; a browser opening, closing, taken over, handed back or moving to another address moves
the task store's change counter.

One lock guards the pool's own state. It is never held across a call to a browser or to
the box: the API calls in off its event loop and a worker calls back from its thread, and
neither may wait on the other's browser.
"""

from __future__ import annotations

import logging
import os
import secrets
import string
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from stealthbox.agent.loop import first_line
from stealthbox.config import Config
from stealthbox.memory import MemoryReading
from stealthbox.pool.box import Box, BoxError, Opened
from stealthbox.pool.browser import AWAKE, CLOSE, Chore, Open, Owner, Release, RunMessage
from stealthbox.pool.surface import display_shot, release_clipboard
from stealthbox.pool.types import NoSuchBrowser, PoolFull
from stealthbox.tasks.log import BROWSER, BROWSER_CLOSED, BROWSER_ID, FAILED
from stealthbox.tasks.store import Refused, TaskStore

logger = logging.getLogger("stealthbox.pool")

ID_CHARACTERS = string.ascii_letters + string.digits
ID_LENGTH = 22
# What a bot told no does: never another bot's browser, which it cannot tell from its own.
CLOSE_YOURS = "close a browser you opened yourself (stealthbox close <your browser's id>) or wait; there is no queue"
SHOT_WIDTH = 640
# Conservative commit fraction reserved per browser currently starting, so concurrent
# opens cannot all pass admission before their Chrome processes allocate memory.
STARTING_BROWSER_COMMIT = 0.10

class PoolBrowser(Protocol):
    """A browser as the pool holds it (browser.BoxBrowser)."""

    key: str
    closing: bool
    shutting_down: bool
    settled: threading.Event
    failure: str | None
    box_browser: Opened | None
    thread: threading.Thread

    @property
    def busy(self) -> bool: ...

    @property
    def screen_socket(self) -> str | None: ...

    def start(self) -> None: ...

    def put(self, item: object) -> None: ...

    def stop_run(self) -> None: ...

    def pause_run(self, paused: bool) -> None: ...


BrowserFactory = Callable[[str, Owner], PoolBrowser]     # key, owner


@dataclass
class Front:
    url: str = ""
    title: str = ""


def new_browser_id() -> str:
    return "b_" + "".join(secrets.choice(ID_CHARACTERS) for _ in range(ID_LENGTH))


def _refusal_reason(reading: MemoryReading, config: Config) -> str | None:
    """Why no new browser may open right now, or None when there is room."""
    if reading.commit > config.memory_no_new_browser:
        return f"memory is short ({reading.commit:.0%} of RAM and swap is in use)"
    if reading.swap > config.swap_no_new_browser:
        return f"swap is short ({reading.swap:.0%} of the swap limit is in use)"
    if reading.unswappable > config.unswappable_no_new_browser:
        return f"unswappable memory is short ({reading.unswappable:.0%} of RAM is pinned)"
    if reading.psi_some_60 > config.memory_pressure_no_new_browser:
        return f"memory is thrashing ({reading.psi_some_60:.0f}% pressure)"
    return None


def _soft_close_reason(reading: MemoryReading, config: Config) -> str | None:
    """Why an idle browser should close to relieve pressure, or None."""
    if reading.commit > config.memory_close_one:
        return f"memory is at {reading.commit:.0%} of RAM and swap"
    if reading.swap > config.swap_close_one:
        return f"swap is at {reading.swap:.0%} of the limit"
    if reading.psi_full_60 > config.memory_pressure_close_one:
        return f"memory is thrashing ({reading.psi_full_60:.0f}% full pressure)"
    return None


def _emergency_close_reason(reading: MemoryReading, config: Config) -> str | None:
    """Why even an actively used browser must close to prevent OOM or a hang, or None."""
    if reading.commit > config.memory_emergency:
        return f"memory reached emergency level ({reading.commit:.0%} of RAM and swap)"
    if reading.swap > config.swap_emergency:
        return f"swap reached emergency level ({reading.swap:.0%} of the limit)"
    if reading.psi_full_10 > config.memory_pressure_emergency:
        return f"memory thrashing reached emergency level ({reading.psi_full_10:.0f}% full pressure)"
    return None


class TaskPool:
    def __init__(self, config: Config, store: TaskStore, box: Box, browsers: BrowserFactory,
                 memory: Callable[[], MemoryReading] | None):
        self.config = config
        self.store = store
        self.box = box
        self.make_browser = browsers
        self.memory = memory
        self.lock = threading.Lock()
        self.browsers: dict[str, PoolBrowser] = {}
        self.waiting: list[tuple[str, Chore]] = []       # borrowed browsers' chores with no place yet, oldest first
        self.viewers: dict[str, int] = {}
        self.held: set[str] = set()
        self.fronts: dict[str, Front] = {}
        self.stopping = threading.Event()
        self.housekeeping = threading.Thread(target=self._keep_house, name="pool", daemon=True)
        if memory is None:
            logger.info("The container has no memory limit, so the memory guard is off")
        else:
            logger.info("The memory guard is on: no new browser above %.0f%% commit / %.0f%% swap, idle closed "
                        "above %.0f%% commit, emergency above %.0f%%",
                        config.memory_no_new_browser * 100, config.swap_no_new_browser * 100,
                        config.memory_close_one * 100, config.memory_emergency * 100)

    def start(self) -> None:
        self.housekeeping.start()

    # Bots' browsers: called off the API's event loop

    def open(self, site: str | None, egress: str | None = None) -> dict:
        """A new browser for a bot, on `egress`, else on the egress `site` needs; its view. Blocks while it opens.
        PoolFull when none may open now; BoxError when the box could not open it."""
        reading = self._memory_reading()
        with self.lock:
            reason = self._admission_refusal(reading)
            if reason is not None:
                logger.warning("Refused a new browser: %s", reason)
                raise PoolFull(f"{reason}: {CLOSE_YOURS}")
            key = new_browser_id()
            browser = self._add(key)
            browser.put(Open(site, egress))
        browser.settled.wait(self.config.browser_open_seconds)
        if browser.box_browser is None:
            with self.lock:
                self._close(browser, "it did not open")
            if browser.failure is not None:
                # Its worker closes it in the box and frees its place as it ends, at once: a bot
                # that tries again must not find the place taken. One the box is still starting
                # keeps its place until its worker has closed it there.
                browser.thread.join(self.config.box_call_seconds)
            # The box's status goes with it: a refusal of what was asked (400) is the bot's to change.
            raise BoxError(f"the browser could not be opened: {browser.failure or 'the box took too long'}",
                           browser.failure_status)
        logger.info("Opened browser %s (%d open)", key, len(self.browsers))
        self.store.note_change()
        return self.view(key)

    def proxies(self) -> list[dict]:
        return self.box.proxies()

    def view(self, key: str) -> dict:
        """The browser as the API gives it; NoSuchBrowser unless it is open."""
        helping = self.store.helping(key)
        with self.lock:
            browser = self._open_browser(key)
            front = self.fronts.get(key, Front())
            return {"id": key, "opened": browser.box_browser.opened, "url": front.url, "title": front.title,
                    "held": key in self.held, "helping": helping, "egress": browser.box_browser.egress}

    def views(self) -> list[dict]:
        """Every open bot's browser, newest first."""
        with self.lock:
            keys = [key for key, browser in self.browsers.items()
                    if BROWSER_ID.match(key) and not browser.closing and browser.box_browser is not None]
        views = []
        for key in keys:
            try:
                views.append(self.view(key))
            except NoSuchBrowser:
                continue  # it closed meanwhile
        return sorted(views, key=lambda view: -view["opened"])

    def close_browser(self, key: str) -> None:
        """Close a bot's browser, its cookies copied back first; a help run in it is stopped and
        runs queued in it end failed. Waits for it to close: BoxError when it is still closing
        after browser_open_seconds. NoSuchBrowser unless it is open."""
        with self.lock:
            browser = self._open_browser(key)
            self._close(browser, "its bot closed it")
        browser.stop_run()
        browser.thread.join(self.config.browser_open_seconds)
        if browser.thread.is_alive():
            raise BoxError(f"browser {key} is still closing; ask again in a moment")

    def take(self, key: str) -> None:
        """The owner takes the browser over in the console: the box refuses outside input, and
        a help run working in it holds after its current step."""
        self._hold(key, True)

    def give(self, key: str) -> None:
        """The owner hands the browser back: outside input is let in again, and a help run held
        by the takeover carries on."""
        self._hold(key, False)

    def go(self, key: str, url: str) -> None:
        """Send the browser's front page to `url`, for the owner who opened it in the console.
        Returns once the page is on its way; BoxError when the browser did not take the command."""
        with self.lock:
            self._open_browser(key)
        self.box.navigate(key, url)
        with self.lock:
            if key in self.browsers:
                # Shown at once; the next check reads the page's own address and title.
                self.fronts[key] = Front(url, "")
        self.store.note_change()

    def shot(self, key: str) -> bytes:
        """The browser's screen now, a JPEG at most SHOT_WIDTH wide, from its X display: a
        resting browser is not woken."""
        with self.lock:
            display = self._open_browser(key).box_browser.display
        return display_shot(display, SHOT_WIDTH)

    def release_clipboard(self, key: str) -> None:
        """The console is about to paste into the browser: its display's clipboard is left with
        no owner first, so the browser reads the pasted text rather than a copy it kept."""
        with self.lock:
            display = self._open_browser(key).box_browser.display
        release_clipboard(display)

    def viewer(self, key: str) -> str | None:
        """The unix socket the browser's screen is served on, counting a watcher until
        `viewer_closed`; None (and no watcher) unless the browser is open."""
        with self.lock:
            browser = self.browsers.get(key)
            if browser is None or browser.closing or browser.screen_socket is None:
                return None
            self.viewers[key] = self.viewers.get(key, 0) + 1
            browser.put(AWAKE)
            return browser.screen_socket

    def viewer_closed(self, key: str) -> None:
        with self.lock:
            self.viewers[key] = max(0, self.viewers.get(key, 0) - 1)
            browser = self.browsers.get(key)
            if browser is not None and not browser.closing:
                browser.put(AWAKE)

    def screen(self, key: str) -> str | None:
        """The unix socket of the browser's screen; None unless it is open. Counts no watcher."""
        with self.lock:
            browser = self.browsers.get(key)
            return None if browser is None or browser.closing else browser.screen_socket

    # Help runs: called off the API's event loop

    def run(self, task_id: str, message: int) -> None:
        """Queue a message's run in the browser its task names. A browser closed meanwhile ends
        the run at once, failed, saying so; one the owner holds starts it held."""
        state = self.store.state(task_id)
        with self.lock:
            held = state.browser in self.held
        if held and not state.paused:
            # Before the run is queued, so it starts held.
            self._pause_quietly(task_id)
        with self.lock:
            browser = self.browsers.get(state.browser)
            gone = browser is None or browser.closing
            if not gone:
                # Under the lock: a close puts CLOSE under it too, so a run is never queued after it.
                browser.put(RunMessage(task_id, message))
        if gone:
            if self.store.started(task_id, message, None):
                self.store.result(task_id, message, FAILED, BROWSER, BROWSER_CLOSED.format(browser=state.browser),
                                  [], 0.0, None)

    def stop(self, task_id: str) -> None:
        """The task store has ended the messages no run started; the run in progress ends here,
        and a question's connection is let go."""
        browser = self._task_browser(task_id)
        if browser is not None:
            browser.stop_run()
            browser.put(Release(task_id))

    def pause(self, task_id: str) -> None:
        browser = self._task_browser(task_id)
        if browser is not None:
            browser.pause_run(True)

    def resume(self, task_id: str) -> None:
        browser = self._task_browser(task_id)
        if browser is not None:
            browser.pause_run(False)

    def close(self, task_id: str) -> None:
        """A closed task lets go of the connection its question kept; the browser is its bot's."""
        browser = self._task_browser(task_id)
        if browser is not None:
            browser.put(Release(task_id))

    def status(self) -> dict:
        ready = self.box.ready()
        reading = self._memory_reading()
        with self.lock:
            return {"ready": ready, "browsers": len(self.browsers), "waiting": len(self.waiting),
                    "memory": round(reading.commit, 3) if reading is not None else 0.0}

    # Borrowed browsers

    def borrow(self, key: str, chore: Callable[[object], None], unopened: Callable[[str], None]) -> None:
        """Do `chore` in a browser of its own under `key`, which closes after it; it waits for
        a place. When the browser does not open, `unopened` is told why instead."""
        def then_close(browser) -> None:
            chore(browser)
            with self.lock:
                self._close(browser, "its chore is done")
        reading = self._memory_reading()
        with self.lock:
            self.waiting.append((key, Chore(then_close, unopened)))
            self._dispatch(reading)

    # What browsers ask (Owner)

    def watched(self, key: str) -> bool:
        with self.lock:
            return self.viewers.get(key, 0) > 0 or key in self.held

    def closed(self, browser: PoolBrowser) -> None:
        reading = self._memory_reading()
        with self.lock:
            if self.browsers.get(browser.key) is browser:
                del self.browsers[browser.key]
            self.viewers.pop(browser.key, None)
            self.held.discard(browser.key)
            self.fronts.pop(browser.key, None)
            self._dispatch(reading)
        if BROWSER_ID.match(browser.key) and browser.box_browser is not None:
            self.store.note_change()

    # Housekeeping

    def tick(self) -> None:
        """One check: each open browser's front page; idle browsers past their time close; the
        memory guard acts; borrowed browsers waiting get a place if there is one now; idle
        service workers stop."""
        reading = self._memory_reading()
        try:
            sessions = self.box.sessions()
        except BoxError as error:
            logger.info("The box's browsers were not read: %s", first_line(error))
            sessions = {}
        # Read before the lock: a browser a help run works or waits in is spared.
        helped = self.store.helped_browsers()
        with self.lock:
            open_browsers = [browser for browser in self.browsers.values()
                             if not browser.closing and browser.box_browser is not None]
        fronts = {}
        for browser in open_browsers:
            if not BROWSER_ID.match(browser.key):
                continue
            try:
                pages = self.box.pages(browser.key)
            except BoxError as error:
                # Starting, closing or restarting: the next check catches up.
                logger.info("The pages of %s were not read: %s", browser.key, first_line(error))
                continue
            fronts[browser.key] = Front(pages[0]["url"], pages[0]["title"]) if pages else Front()
        moved = False
        with self.lock:
            for key, front in fronts.items():
                if key in self.browsers and self.fronts.get(key) != front:
                    self.fronts[key] = front
                    moved = True
            closable = [browser for browser in open_browsers
                        if browser.key in sessions and self._closable(browser, helped)]
            for browser in closable:
                idle = sessions[browser.key]["idle_seconds"]
                if idle >= self.config.browser_idle_seconds:
                    self._close(browser, f"nothing used it for {idle:.0f} s")
            if reading is not None:
                self._guard_memory(reading, closable, sessions)
            self._dispatch(reading)
        if moved:
            self.store.note_change()
        for browser in open_browsers:
            try:
                stopped = self.box.close_idle_service_workers(browser.key)
            except BoxError as error:
                # Starting, closing or restarting: the next check catches up.
                logger.info("Idle service workers of %s not checked: %s", browser.key, first_line(error))
                continue
            if stopped:
                logger.info("Stopped %d idle service workers in %s", len(stopped), browser.key)

    def shutdown(self) -> None:
        """Close every browser, copying its cookies back. A run cut off is not reported: at
        the next start its task reads failed, interrupted, as after any restart."""
        self.stopping.set()
        with self.lock:
            self.waiting.clear()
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

    def take_up(self) -> None:
        """At the start: the bots' browsers the box still runs are taken up as they are (a
        restart of the API keeps every bot's browser); any other it runs (a smoke test's, cut
        off) is closed."""
        try:
            running = self.box.sessions()
        except BoxError as error:
            logger.warning("The box's browsers were not taken up: %s", first_line(error))
            return
        for key, session in running.items():
            if BROWSER_ID.match(key):
                logger.info("Taking up browser %s, which the box still runs", key)
                with self.lock:
                    self._add(key).put(Open(None, session["egress"], adopted=True))
                    if session["held"]:
                        self.held.add(key)       # the owner still has it in the console
                continue
            try:
                self.box.close(key)
                logger.info("Closed box browser %s, which nothing holds", key)
            except BoxError as error:
                logger.warning("Box browser %s, which nothing holds, was not closed: %s", key, first_line(error))

    def _keep_house(self) -> None:
        try:
            self.take_up()
            while not self.stopping.wait(self.config.pool_check_seconds):
                self.tick()
        except BaseException:
            logger.critical("The pool's housekeeping died; exiting so the supervisor starts the API again",
                            exc_info=True)
            os._exit(1)

    # Under the lock, or asking nothing of a browser

    def _memory_reading(self) -> MemoryReading | None:
        return self.memory() if self.memory is not None else None

    def _admission_refusal(self, reading: MemoryReading | None) -> str | None:
        """Why a new browser cannot be admitted right now, reserving commit headroom for
        browsers still starting so concurrent opens cannot stampede past the limit."""
        if reading is None:
            return None
        starting = sum(1 for browser in self.browsers.values()
                       if browser.box_browser is None and not browser.closing)
        if starting:
            adjusted = MemoryReading(
                commit=reading.commit + starting * STARTING_BROWSER_COMMIT,
                ram=reading.ram,
                swap=reading.swap,
                unswappable=reading.unswappable,
                psi_some_10=reading.psi_some_10,
                psi_some_60=reading.psi_some_60,
                psi_full_10=reading.psi_full_10,
                psi_full_60=reading.psi_full_60,
            )
            return _refusal_reason(adjusted, self.config)
        return _refusal_reason(reading, self.config)

    def _guard_memory(self, reading: MemoryReading, closable: list[PoolBrowser],
                      sessions: dict[str, dict]) -> None:
        """Close at most one browser under memory or swap pressure: idle browsers first
        (skipping ones used within `browser_busy_grace_seconds`), and actively used browsers
        only at the emergency ceiling. Skips soft eviction while another browser is already
        closing so swapped-out browsers are not closed in a cascade."""
        remaining = [browser for browser in closable if not browser.closing]
        if not remaining:
            return
        soft = _soft_close_reason(reading, self.config)
        emergency = _emergency_close_reason(reading, self.config)
        if soft is None and emergency is None:
            return
        if emergency is None and any(browser.closing for browser in self.browsers.values()):
            return
        idle_enough = [browser for browser in remaining
                       if sessions[browser.key]["idle_seconds"] >= self.config.browser_busy_grace_seconds]
        if idle_enough:
            victim = max(idle_enough, key=lambda browser: sessions[browser.key]["idle_seconds"])
            self._close(victim, emergency or soft)
            return
        if emergency is not None:
            victim = max(remaining, key=lambda browser: sessions[browser.key]["idle_seconds"])
            self._close(victim, emergency)

    def _hold(self, key: str, held: bool) -> None:
        with self.lock:
            browser = self._open_browser(key)
        self.box.held(key, held)
        with self.lock:
            if held:
                self.held.add(key)
            else:
                self.held.discard(key)
            browser.put(AWAKE)
        helping = self.store.helping(key)
        if helping is not None:
            if held:
                self._pause_quietly(helping)
            else:
                self.store.resume(helping)
            browser.pause_run(held)
        self.store.note_change()

    def _pause_quietly(self, task_id: str) -> None:
        """Mark the task's run taken over if it is still working: one that ended meanwhile has
        nothing to take over, which is no failure of the hold."""
        try:
            self.store.pause(task_id)
        except Refused:
            pass

    def _task_browser(self, task_id: str) -> PoolBrowser | None:
        key = self.store.state(task_id).browser
        with self.lock:
            browser = self.browsers.get(key)
        return None if browser is None or browser.closing else browser

    def _open_browser(self, key: str) -> PoolBrowser:
        browser = self.browsers.get(key) if BROWSER_ID.match(key) else None
        if browser is None or browser.closing or browser.box_browser is None:
            raise NoSuchBrowser(key)
        return browser

    def _add(self, key: str) -> PoolBrowser:
        browser = self.make_browser(key, self)
        self.browsers[key] = browser
        browser.start()
        return browser

    def _closable(self, browser: PoolBrowser, helped: set[str]) -> bool:
        """A bot's browser nobody needs open now: no help run works or waits in it (a question
        to the caller or the owner keeps it), nobody watches it and the owner does not hold it."""
        return (BROWSER_ID.match(browser.key) is not None and not browser.closing and not browser.busy
                and browser.key not in helped and not self.viewers.get(browser.key)
                and browser.key not in self.held)

    def _dispatch(self, reading: MemoryReading | None) -> None:
        """Give at most one waiting borrowed browser a place per check while memory has room."""
        if not self.waiting:
            return
        if self._admission_refusal(reading) is not None:
            return
        key, chore = self.waiting.pop(0)
        browser = self._add(key)
        browser.put(Open(None))
        browser.put(chore)
        logger.info("Opened a browser for %s (%d open)", key, len(self.browsers))

    def _close(self, browser: PoolBrowser, why: str) -> None:
        logger.info("Closing browser %s: %s", browser.key, why)
        browser.closing = True
        browser.put(CLOSE)
