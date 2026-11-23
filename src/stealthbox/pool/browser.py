"""One browser in the box and the worker thread that drives it.

The worker is the only thread that touches the browser's Patchright objects (sync
Patchright belongs to the thread that started it). It takes work from its queue in order:
a message's run, a chore (the smoke test, opening the browser for a live view), keeping
the box's browser awake, and closing. Other threads only put work in the queue and set a
run's controls (stop, take over).

The browser is a task's own, opened in the box on a display of its own from a copy of the
main profile; or, for a task in the caller's own tab (`tab`), the main browser itself, which
the caller drives: then the runs work in that one tab, on the main browser's display, and
nothing here opens, closes or copies the main browser or takes another of its tabs.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import queue
import re
import signal
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Protocol

from patchright.sync_api import Browser, BrowserContext, Page, Playwright, sync_playwright
from patchright.sync_api import Error as PlaywrightError
from patchright.sync_api import TimeoutError as PlaywrightTimeout

from stealthbox.agent.loop import TAB_HUNG, Job, first_line, work
from stealthbox.agent.notebook import Notebook
from stealthbox.agent.page import Watcher, deliver_events, page_url, site_of, target_id
from stealthbox.agent.types import ASK_CALLER, ASK_USER, CANCELLED, DONE, FAILED, Controls, Model, Outcome
from stealthbox.config import Config
from stealthbox.data import Data
from stealthbox.logins import Logins
from stealthbox.pool.box import Box, BoxError, Opened
from stealthbox.pool.surface import TabSurface
from stealthbox.tasks.log import BROWSER, CALLER, ERROR, USER, WAITING
from stealthbox.tasks.store import TaskStore

logger = logging.getLogger("stealthbox.pool")

BLANK = ("", "about:blank")
NEW_TAB = ("This task's browser was closed since its last message (it sat idle, or Stealthbox restarted), so "
           "this message starts in a new tab: the pages open before are gone. Sign-ins made then are kept.")
INTERNAL_ERROR = "Stealthbox hit an internal error, so this stopped here. Its log has the details."
TAB_LEFT = "Your tab {tab} is open at {url}, where Stealthbox left it: carry on in it."
TAB_UNREACHED = "Stealthbox could not work in your tab: {why}. Nothing was done."
CONNECT_STALLED = ("it could not connect to the main browser within {seconds:g} s. The usual cause is a JavaScript "
                   "dialog (alert, confirm, prompt or leave-page) open in one of its tabs: it stops new CDP "
                   "connections, and only the client that saw it open can answer it, so answer or dismiss it from "
                   "your own CDP client, then ask again")
FILES_NOT_HANDED_OVER = ("This task's files could not be handed to the owner of the data folder, so on the computer "
                         "running Stealthbox only an administrator may be able to open them")
OBSERVED_TEXT_CHARACTERS = 5000
# A domain written in a message: labels, a dot, letters for the top level; with a scheme
# and path or without ("Open shop.example and ...", "https://www.shop.example/us/en/").
MESSAGE_DOMAIN = re.compile(r"(?<![@\w.-])(?:https?://)?((?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,24})\b",
                            re.IGNORECASE)
# Words with a dot in them that are files, not sites.
FILE_SUFFIXES = (".pdf", ".jpg", ".jpeg", ".png", ".gif", ".csv", ".txt", ".json", ".zip", ".srt", ".html",
                 ".py", ".md", ".doc", ".docx", ".xls", ".xlsx", ".mp4")

SurfaceFactory = Callable[[Callable[[], str], Page], TabSurface]


@dataclass(frozen=True)
class RunMessage:
    message: int                 # the message's seq in the task's log


@dataclass(frozen=True)
class Chore:
    """Work on the worker's thread with the browser itself (the smoke test). It must not raise."""

    work: Callable[[TaskBrowser], None]


OPEN = "open"                    # open and connect, for a live view of a task with no browser yet
AWAKE = "awake"                  # tell the box again whether to hold the browser awake
CLOSE = "close"


@dataclass(frozen=True)
class Services:
    """What every browser's work needs, shared by all of them."""

    config: Config
    data: Data
    store: TaskStore
    box: Box
    model: Model
    surfaces: SurfaceFactory
    logins: Logins
    notebook: Notebook
    login_link: Callable[[str], str]        # a one-time link where the user saves a site's login
    console_link: Callable[[str], str]      # the console, open at a task


class TabUnreachable(Exception):
    """The caller's tab a task works in cannot be worked in: it is not open in the main
    browser, or the main browser could not be connected to."""


class Owner(Protocol):
    """The pool, as a browser sees it."""

    def watched(self, key: str) -> bool: ...

    def keys(self) -> set[str]:
        """The box keys of every browser the pool holds."""
        ...

    def closed(self, browser: TaskBrowser) -> None:
        """The browser's worker has finished; its place is free."""
        ...


def site_in_message(message: str) -> str | None:
    """The first site a message names, so a new browser opens on that site's way out (its
    egress) from the start: a run asked to open shop.example would otherwise start on the box's
    egress and reopen on another at its first step."""
    for match in MESSAGE_DOMAIN.finditer(message or ""):
        domain = match.group(1).lower()
        if not domain.endswith(FILE_SUFFIXES):
            return domain.removeprefix("www.")
    return None


def driver_process_id(playwright: Playwright) -> int:
    """The process id of a sync Patchright's driver (node): Patchright has no public way to
    end a connection from another thread, and killing its driver fails every call blocked on it."""
    return playwright._impl_obj._connection._transport._proc.pid


def cookie_key(cookie: dict) -> tuple[str, str, str]:
    return cookie["name"], cookie["domain"], cookie["path"]


def report(store: TaskStore, task_id: str, message: int, outcome: Outcome, console_link: Callable[[str], str]) -> None:
    """A run's outcome in the task's log: a question for the user (with the console link
    where they act), a question for the caller, or a result."""
    if outcome.kind in (ASK_USER, ASK_CALLER):
        who, url = (USER, console_link(task_id)) if outcome.kind == ASK_USER else (CALLER, None)
        store.question(task_id, message, who, outcome.text, url, outcome.cost_usd, outcome.site, outcome.remembered)
        return
    if outcome.kind not in (DONE, FAILED, CANCELLED):
        raise ValueError(f"not an outcome: {outcome.kind}")
    why = (outcome.why or ERROR) if outcome.kind == FAILED else None
    store.result(task_id, message, outcome.kind, why, outcome.text, list(outcome.files), outcome.cost_usd,
                 outcome.site, outcome.remembered)


def conversation(entries: list[dict], message: int) -> list[dict]:
    """What the model is shown as said before a message: the entries before it, and the
    notes logged for its run."""
    return [entry for entry in entries if entry["seq"] < message or entry["kind"] == "note"]


class TaskBrowser:
    def __init__(self, key: str, task_id: str | None, tab: str | None, services: Services, owner: Owner):
        self.key = key
        self.task_id = task_id               # None for a browser borrowed for a chore
        self.tab = tab                       # the caller's tab of the main browser the task works in
        # The box's name for the browser this one works in: None is the main browser.
        self.box_key = key if tab is None else None
        self.services = services
        self.owner = owner
        self.queue: queue.Queue = queue.Queue()
        self.closing = False                 # set by the pool when it has asked this browser to close
        self.working = False
        self.shutting_down = False           # the API is stopping: a run cut off is left for the restart to end
        self.controls: Controls | None = None
        self.opened = threading.Event()      # set while the browser is open and connected
        self.box_browser: Opened | None = None
        self.playwright: Playwright | None = None
        self.connection: Browser | None = None
        # Its connection ended while someone needed the browser kept: connected again on every
        # idle round until it is, not only once.
        self.lost = False
        self.page: Page | None = None
        self.surface: TabSurface | None = None
        self.fresh = False                   # the box's browser is new since the last run: no page of before
        self.cookies: dict[tuple, dict] = {}
        self.awake: bool | None = None       # what the box was last told
        self.entered: tuple[str, float] | None = None   # the site the run's last `open` entered, and when
        # Across runs, so a dialog the page raises while the task waits on someone is held for them.
        self.watcher = Watcher(tab)
        self.cut = threading.Event()         # the run's connection was cut under a call stuck in the caller's tab
        self.thread = threading.Thread(target=self._main, name=f"browser-{key}", daemon=True)

    # What other threads do

    def start(self) -> None:
        self.thread.start()

    def put(self, item: object) -> None:
        self.queue.put(item)

    @property
    def busy(self) -> bool:
        return self.working or not self.queue.empty()

    @property
    def screen_socket(self) -> str | None:
        """The unix socket its screen is served on, while it is open and connected; nothing of
        a browser whose connection has gone, which the box may have closed since."""
        opened = self.box_browser
        return opened.rfb_socket if opened is not None and self.opened.is_set() else None

    def stop_run(self) -> None:
        controls = self.controls
        if controls is not None:
            controls.cancelled = True

    def pause_run(self, paused: bool) -> None:
        controls = self.controls
        if controls is not None:
            controls.paused = paused

    # The worker

    def _main(self) -> None:
        """If the worker dies, nothing else would ever run this browser's queue while the
        API still answered and the box stayed healthy (2026-11-14: a box queued runs for a
        day and ran none). So the whole process exits instead, and the supervisor starts
        it again; the task logs say what was cut off."""
        try:
            self._work()
        except BaseException:
            logger.critical("Browser %s's worker died; exiting so the supervisor starts the API again", self.key,
                            exc_info=True)
            os._exit(1)

    def _work(self) -> None:
        self.playwright = sync_playwright().start()
        try:
            while True:
                try:
                    item = self.queue.get(timeout=self.services.config.browser_check_seconds)
                except queue.Empty:
                    self._take_queued_events()
                    continue
                if item == CLOSE:
                    return
                if item == AWAKE:
                    self._keep_awake()
                    continue
                self.working = True
                self._keep_awake()
                try:
                    self._do(item)
                finally:
                    self.working = False
                    self._keep_awake()
        finally:
            self._shut()

    def _do(self, item: object) -> None:
        if isinstance(item, RunMessage):
            self._run(item.message)
        elif isinstance(item, Chore):
            item.work(self)
        elif item == OPEN:
            try:
                self.connect(None)
            except (BoxError, PlaywrightError, TabUnreachable) as error:
                logger.warning("Browser %s could not be opened for a live view: %s", self.key, first_line(error))
        else:
            raise ValueError(f"a browser cannot do {item!r}")

    def _take_queued_events(self) -> None:
        """Sync Patchright reads what its driver sends only during a call, and the driver keeps
        what this thread has not read: an idle browser held 2.6 GB of events after a night.
        The driver answers in order, so one round trip reads everything queued before it. A
        browser that quit (its last tab closed) or a control server that restarted shows here,
        and the next run connects again."""
        if self.connection is None:
            if self.lost:
                self._connect_again()
            return
        try:
            deliver_events(self.connection)
        except PlaywrightError as error:
            self._drop_connection()
            if not self._kept_for_someone():
                logger.info("Browser %s's connection ended (%s); its next run connects again", self.key,
                            first_line(error))
                return
            # The box closes a task browser no client is connected to: the person finishing a
            # sign-in in it, or watching it, must not lose it.
            logger.info("Browser %s's connection ended (%s); connecting again now", self.key, first_line(error))
            self.lost = True
            self._connect_again()

    def _connect_again(self) -> None:
        """One try at connecting a lost browser again. A control server still starting refuses
        it, so a failed try is tried again on the next idle round: tried once only, a slow
        restart left the browser unconnected until the box closed it (a CI runner, 22.11.2026)."""
        if not self._kept_for_someone():
            self.lost = False          # nobody needs it kept now; the next run connects
            return
        try:
            self.connect(None)
        except (BoxError, PlaywrightError, TabUnreachable) as again:
            logger.warning("Browser %s could not be connected again yet: %s", self.key, first_line(again))

    def _kept_for_someone(self) -> bool:
        """Whether its task waits on the user or the caller, or someone watches it."""
        return self.owner.watched(self.key) or (
            self.task_id is not None and self.services.store.state(self.task_id).state == WAITING)

    def _drop_connection(self) -> None:
        connection, self.connection = self.connection, None
        self.opened.clear()
        try:
            connection.close()
        except PlaywrightError:
            pass  # gone already: what dropping it means

    # Opening and connecting

    def connect(self, site: str | None) -> Page:
        """The page to work in, opening the box's browser and connecting first when needed:
        the first time, after its Chrome quit, after the control server restarted. A new
        browser opens on the egress of `site`. In the main browser, the page is the caller's
        tab, or TabUnreachable."""
        if self.connection is not None:
            try:
                deliver_events(self.connection)
            except PlaywrightError:
                self._drop_connection()
        if self.connection is None:
            self._open(site)
        context = self.connection.contexts[0]
        if self.page is None or self.page.is_closed():
            pages = [page for page in context.pages if not page.is_closed()]
            if self.tab is not None:
                self.page = self._callers_tab(pages)
            else:
                self.page = next((page for page in pages if page.url not in BLANK), pages[0] if pages else None)
                if self.page is None:
                    self.page = context.new_page()
            self.surface.use(self.page)
        return self.page

    def _callers_tab(self, pages: list[Page]) -> Page:
        """The caller's tab among the main browser's pages. Patchright knows a page by its
        object and the box by its target id: one listing gives the tab's address, so the page
        at that address is asked its id first, and the caller's other tabs only if that is
        not it (a page mid-navigation)."""
        address = self.services.box.tabs().get(self.tab)
        if address is None:
            raise TabUnreachable(f"the main browser has no tab {self.tab} open any more")
        for page in sorted(pages, key=lambda page: page.url != address):
            if target_id(page) == self.tab:
                return page
        raise TabUnreachable(f"the main browser's tab {self.tab} was not found among its pages")

    def _open(self, site: str | None) -> None:
        box = self.services.box
        if self.tab is None:
            opened = self._open_in_box(site)
            hung = box.close_unresponsive_tabs(self.key)
            if hung:
                logger.warning("Browser %s: closed %d tabs that did not answer before connecting", self.key, len(hung))
        else:
            # The caller's tabs are the caller's: none is closed here, hung or not.
            opened = box.main_browser()
        # The box closes a task browser no client is connected to after a while: this
        # connection is kept for as long as the browser is.
        if self.tab is None:
            self.connection = self.playwright.chromium.connect_over_cdp(box.cdp_url(self.box_key))
        else:
            seconds = self.services.config.main_connect_seconds
            try:
                self.connection = self.playwright.chromium.connect_over_cdp(box.cdp_url(None),
                                                                            timeout=seconds * 1000)
            except PlaywrightTimeout as error:
                # Its driver dies after a connect cut short ("session closed" under it): a new one.
                self._restart_driver()
                raise TabUnreachable(CONNECT_STALLED.format(seconds=seconds)) from error
        self.lost = False
        context: BrowserContext = self.connection.contexts[0]
        self.watcher.watch(context)
        if self.tab is not None:
            # Patchright's connect points every download of the browser at a folder of its own,
            # which goes when the connection does: the caller's downloads go back to Chrome's way.
            session = self.connection.new_browser_cdp_session()
            session.send("Browser.setDownloadBehavior", {"behavior": "default"})
            session.detach()
        else:
            fresh = all(page.url in BLANK for page in context.pages)
            if fresh:
                # Its profile is a copy of the main browser's, which Chrome writes to disk on a
                # timer: a sign-in another task made a moment ago may not be in the copy yet.
                box.set_cookies(self.key, box.cookies(None))
            self.cookies = {cookie_key(cookie): cookie for cookie in box.cookies(self.key)}
            self.fresh = self.fresh or fresh
        self.box_browser = opened
        self.page = None
        if self.surface is None:
            self.surface = self.services.surfaces(lambda: self.box_browser.display,
                                                  context.pages[0] if context.pages else context.new_page())
        self.awake = None
        self._keep_awake()
        self.opened.set()

    def _open_in_box(self, site: str | None) -> Opened:
        box = self.services.box
        # Connecting again to a browser this one opened: on the egress it was opened on.
        egress = self.box_browser.egress if self.box_browser is not None else None
        if egress is None and site is None:
            # One the box runs from before the API started (a task waiting on someone, taken
            # up again, or a live view): on the egress it runs on, so its pages stay.
            egress = box.sessions().get(self.key)
        try:
            return box.open(self.key, site, egress)
        except BoxError as error:
            if error.status == 409:
                # A browser of this task's from before a restart, on another egress than the
                # message's site needs: a fresh one on the right egress replaces it.
                logger.info("Browser %s runs on another egress; opening it again: %s", self.key, error)
                box.close(self.key)
                return box.open(self.key, site)
            if error.status != 503:
                raise
            # The box is at its cap with browsers the pool does not hold: a run cut off by a
            # restart left them. The pool, not the box, decides what goes.
            orphans = set(box.sessions()) - self.owner.keys()
            if not orphans:
                raise
            for orphan in orphans:
                logger.info("Closing box browser %s, which no task holds, to open %s", orphan, self.key)
                box.close(orphan)
            return box.open(self.key, site)

    def _keep_awake(self) -> None:
        """Hold the box's browser awake while it works or someone watches it; otherwise the
        box lets it rest, its front tabs frozen, once unused for a while."""
        wanted = self.working or self.owner.watched(self.key)
        if self.box_browser is None or wanted == self.awake:
            return
        try:
            self.services.box.awake(self.box_key, wanted)
        except BoxError as error:
            # Starting or closing: the next change, or the next connect, tells it.
            logger.warning("Could not tell the box browser %s is %s: %s", self.key, "busy" if wanted else "idle", error)
            self.awake = None
            return
        self.awake = wanted

    def save_cookies(self) -> None:
        """Copy the cookies this browser set or changed since the last copy to the main
        browser, so a sign-in made in one task is there for the next. Ones it deleted stay.
        The main browser has them already."""
        if self.tab is not None:
            return
        box = self.services.box
        cookies = box.cookies(self.key)
        changed = [cookie for cookie in cookies if self.cookies.get(cookie_key(cookie)) != cookie]
        if changed:
            box.set_cookies(None, changed)
            logger.info("Browser %s: %d cookies copied to the main browser", self.key, len(changed))
        self.cookies = {cookie_key(cookie): cookie for cookie in cookies}

    def _shut(self) -> None:
        box = self.services.box
        if self.connection is not None:
            try:
                self.save_cookies()
            except BoxError as error:
                logger.warning("Browser %s's cookies were not copied before it closed: %s", self.key, error)
            self._drop_connection()
        if self.tab is None:
            try:
                box.close(self.key)
            except BoxError as error:
                # The box closes a browser nobody is connected to after its unattended time.
                logger.warning("Browser %s was not closed in the box: %s", self.key, error)
        self.playwright.stop()
        self.owner.closed(self)

    # A message's run

    def _run(self, message: int) -> None:
        services, task_id = self.services, self.task_id
        store = services.store
        controls = Controls()
        # Registered before the run is marked started: a stop that lands between the two is not lost.
        self.controls = controls
        try:
            text, sender = next((entry["text"], entry["from"]) for entry in store.entries(task_id)
                                if entry["seq"] == message)
            site = site_in_message(text)
            if not store.started(task_id, message, site):
                return  # stopped before it started
            controls.paused = store.state(task_id).paused
            entries = store.entries(task_id)
            hold = None
            try:
                page = self.connect(site)
                if self.tab is not None:
                    # Held from before the tab can hang: the watchdog stops its script through it.
                    hold = services.box.hold_tab(self.box_key, self.tab)
            except TabUnreachable as error:
                logger.warning("Task %s: %s", task_id, error)
                report(store, task_id, message, Outcome(kind=FAILED, why=BROWSER, text=TAB_UNREACHED.format(
                    why=error)), services.console_link)
                self._let_go_of_the_main_browser()
                return
            except (BoxError, PlaywrightError) as error:
                logger.warning("Task %s: the browser could not be opened: %s", task_id, first_line(error))
                report(store, task_id, message, Outcome(kind=FAILED, why=BROWSER, text=(
                    f"The browser could not be opened: {first_line(error)}")), services.console_link)
                if self.tab is not None:
                    self._let_go_of_the_main_browser()
                return
            ran_before = any(entry["kind"] == "started" and entry["message"] < message for entry in entries)
            if self.fresh and ran_before:
                # Logged first, so the conversation the model is shown has it.
                store.note(task_id, NEW_TAB)
                entries = store.entries(task_id)
            self.fresh = False
            self.entered = None
            job = Job(task_id=task_id, message=text, sender=sender, message_seq=message,
                      conversation=conversation(entries, message), remembered=store.remembered(task_id),
                      page=page, watcher=self.watcher, surface=self.surface, model=services.model,
                      config=services.config,
                      controls=controls, folder=services.data.task(task_id), logins=services.logins,
                      login_link=services.login_link, notebook=services.notebook, close_tab=self.close_tab,
                      # Each step is in the steps file already; the store wakes whoever waits on the task.
                      on_step=lambda step: store.step_recorded(task_id),
                      # The main browser never moves to another way out under its caller.
                      enter_site=self.enter_site if self.tab is None else None, tab=self.tab,
                      stop_scripts=hold.stop_scripts if hold is not None else None,
                      cut_off=self.cut_off if self.tab is not None else None)
            try:
                outcome = self.work_message(job)
            finally:
                if hold is not None:
                    hold.close()
            if self.shutting_down and outcome.kind == CANCELLED:
                return  # the API is stopping: at its next start the run reads as interrupted
            outcome = self._hand_back(outcome, page)
            refused = services.data.hand_to_owner(PurePosixPath("tasks", task_id, "files"))
            if refused is not None:
                store.note(task_id, f"{FILES_NOT_HANDED_OVER}: {refused}.")
            report(store, task_id, message, outcome, services.console_link)
            if self.tab is None:
                self.page = self.surface.page  # a task's next run starts where this one ended
            elif outcome.kind in (DONE, FAILED, CANCELLED) or self.cut.is_set():
                self._let_go_of_the_main_browser()
            if self.cut.is_set():
                self._restart_driver()
            self._report_egress(outcome)
            try:
                self.save_cookies()
            except BoxError as error:
                # The run is over; the next copy carries these too.
                logger.warning("Task %s's cookies were not copied: %s", task_id, error)
        finally:
            self.controls = None

    def work_message(self, job: Job) -> Outcome:
        """The agent's work on one message, on this thread. A broken browser or a bug ends it
        as a failure the task can show, not the worker. While it works, its controls are the
        browser's, so dialogs are the agent's to answer unless the user takes over."""
        previous, self.controls = self.controls, job.controls
        try:
            return work(job)
        except PlaywrightError as error:
            logger.warning("Task %s: the browser stopped answering: %s", job.task_id, first_line(error))
            if self.cut.is_set():
                return Outcome(kind=FAILED, why=BROWSER, text=TAB_HUNG.format(
                    seconds=self.services.config.watchdog_seconds))
            return Outcome(kind=FAILED, why=BROWSER, text=f"The browser stopped answering: {first_line(error)}")
        except Exception:
            if self.cut.is_set():
                # Patchright fails calls on a killed driver with a bare Exception ("Connection closed").
                logger.warning("Task %s: its connection was cut under a call stuck in the caller's tab", job.task_id)
                return Outcome(kind=FAILED, why=BROWSER, text=TAB_HUNG.format(
                    seconds=self.services.config.watchdog_seconds))
            # A bug in one run ends that run, not the worker: the task says so and the log has it.
            logger.exception("Task %s: the run failed inside Stealthbox", job.task_id)
            return Outcome(kind=FAILED, why=ERROR, text=INTERNAL_ERROR)
        finally:
            self.controls = previous

    def _hand_back(self, outcome: Outcome, page: Page) -> Outcome:
        """A run in the caller's tab (`page`) says, as it ends, that the tab is open and where
        it was left, so the caller carries on in it. A question leaves the tab with the task."""
        if self.tab is None or outcome.kind not in (DONE, FAILED, CANCELLED) or self.cut.is_set():
            return outcome  # a cut connection can no longer read the tab; the outcome says it is open
        try:
            if page.is_closed():
                return outcome
            left = TAB_LEFT.format(tab=self.tab, url=page_url(page))
        except PlaywrightError as error:
            logger.info("Task %s: the tab's address was not read as the run ended: %s", self.task_id,
                        first_line(error))
            return outcome  # the tab went as the run ended: the run's own words stand
        return dataclasses.replace(outcome, text=f"{outcome.text} {left}")

    def cut_off(self) -> None:
        """For the watchdog, on its own thread, when a call in the caller's tab is still stuck
        after its script was stopped: the run's Patchright driver is killed, so the blocked
        call fails and the worker is free, as Stealthbox 1 killed its driver. The caller's tab
        and the main browser stay as they are. The worker starts a new driver after the run."""
        self.cut.set()
        os.kill(driver_process_id(self.playwright), signal.SIGKILL)

    def _restart_driver(self) -> None:
        """A new Patchright driver on this thread, for one that was killed or died."""
        try:
            self.playwright.stop()
        except PlaywrightError as error:
            logger.info("Browser %s's old driver did not stop cleanly: %s", self.key, first_line(error))
        self.playwright = sync_playwright().start()
        self.connection = None
        self.opened.clear()
        self.page = None
        self.cut.clear()

    def _let_go_of_the_main_browser(self) -> None:
        """A help run that stopped hands the main browser back whole: connected, its watcher
        would hold every dialog the caller meets afterwards, and Patchright would keep its
        pages. A question keeps it, for the person who answers in the console."""
        if self.cut.is_set():
            self.connection = None  # its driver is dead: there is nothing to close
            self.opened.clear()
        elif self.connection is not None:
            self._drop_connection()
        self.page = None
        self.watcher = Watcher(self.tab)

    def close_tab(self, target: str) -> None:
        """For the watchdog, on its own thread: a tab closed through the box, without
        Patchright, whose call on the tab has hung. The key is the browser's for its whole
        life, so it reaches the browser in use after an egress switch too."""
        self.services.box.close_tab(self.box_key, target)

    def enter_site(self, site: str, page: Page) -> tuple[Page, str]:
        """Before `open` enters a site: the page to enter it from, and a note for the step.
        When the box's egress table puts the site on another egress than this browser's, the
        browser opens again there first, so the site and its bot-check vendor see the one IP
        the browser's timezone and WebRTC were set from."""
        box = self.services.box
        self.entered = (site, time.time())
        choice = box.egress(site)
        before = self.box_browser.egress
        if choice["egress"] == before:
            return page, f"[egress {before}] "
        logger.info("Browser %s moves from %s to %s for %s (%s)", self.key, before, choice["egress"], site,
                    choice["reason"])
        self.save_cookies()
        self._drop_connection()
        box.close(self.key)
        self.page = None
        self.box_browser = None
        self._open(choice["site"])
        self.fresh = False  # a move within the run, which the step's note tells the model
        page = self.connect(None)
        page.bring_to_front()
        return page, f"[egress {before} -> {self.box_browser.egress}: {choice['reason']}] "

    def _report_egress(self, outcome: Outcome) -> None:
        """What the page of the site the run entered shows, to the box's egress table, which
        moves the site to the other egress when a block settles it. Only while the run's page
        is still on that site, and not past a dialog left for the person: it blocks every
        script in its page."""
        if self.entered is None or self.page is None or self.page.is_closed() or self.watcher.held:
            return
        site, since = self.entered
        try:
            final = site_of(page_url(self.page))
            if final != site and not final.endswith("." + site):
                return
            observation = {
                "title": self.page.title(),
                "text": self.page.evaluate(f"() => document.body ? document.body.innerText.slice(0, "
                                           f"{OBSERVED_TEXT_CHARACTERS}) : ''"),
                # Nothing runs inside the frames: a challenge frame notices code evaluated in it.
                "frames": [frame.url for frame in self.page.frames if frame.url not in BLANK],
                "final_url": page_url(self.page),
                "waited": round(time.time() - since, 1),
                # A checkbox challenge seen on the site this run was worked: the agent clicks them.
                "worked": final in outcome.checked_sites or site in outcome.checked_sites,
            }
            self.services.box.report_egress(site, self.box_browser.egress, observation)
        except (PlaywrightError, BoxError) as error:
            # The run's result stands; the table just learns nothing from it.
            logger.warning("The egress report for %s failed: %s", site, first_line(error))
