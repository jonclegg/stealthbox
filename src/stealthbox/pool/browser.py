"""One browser in the box and the worker thread that drives it.

The worker is the only thread that touches the browser's Patchright objects (sync
Patchright belongs to the thread that started it). It takes work from its queue in order:
opening the box's browser, a help run, a chore (the smoke test), keeping the box's browser
awake, letting go of a help run's connection, and closing. Other threads only put work in
the queue and set a run's controls (stop, hold while the owner has the browser).

A bot's browser (its key is its id, `b_...`) is opened in the box on a display of its own
from a copy of the saved profile, gets the main browser's live cookies when it opens, and
copies the cookies it set back to the main browser every Config.cookie_save_seconds and
when it closes. The bot drives it; a help run works in its front page, as the bot left it,
following the windows that page opens, and connects only for the run (a question keeps the
connection, for the person who answers). The smoke test borrows a browser of its own under
a key no bot's browser can have.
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

from stealthbox.agent.loop import PAGE_HUNG, Job, first_line, work
from stealthbox.agent.notebook import Notebook
from stealthbox.agent.page import Watcher, deliver_events, page_url, target_id
from stealthbox.agent.types import ASK_CALLER, ASK_USER, CANCELLED, DONE, FAILED, Controls, Model, Outcome
from stealthbox.config import Config
from stealthbox.data import Data
from stealthbox.pool.box import Box, BoxError, Opened
from stealthbox.pool.surface import TabSurface
from stealthbox.tasks.log import BROWSER, BROWSER_CLOSED, BROWSER_ID, CALLER, ERROR, NO_PAGE, NOT_HANDED_OVER
from stealthbox.tasks.store import TaskStore

logger = logging.getLogger("stealthbox.pool")

INTERNAL_ERROR = "Stealthbox hit an internal error, so this stopped here. Its log has the details."
PAGE_LEFT = "Your page {target} is open at {url}, where Stealthbox left it: carry on in it."
PAGE_UNREACHED = "Stealthbox could not work in your browser: {why}. Nothing was done."
CONNECT_STALLED = ("it could not connect to your browser within {seconds:g} s. The usual cause is a JavaScript "
                   "dialog (alert, confirm, prompt or leave-page) open in one of its pages: it stops new CDP "
                   "connections, and only the client that saw it open can answer it, so answer or dismiss it from "
                   "your own CDP client, then ask again")
# A stop that lands as a run settles on a question for the owner: the question is never asked.
STOPPED_AS_IT_ASKED = "Stopped before it was done."
FILES_NOT_HANDED_OVER = ("This task's files could not be handed to the owner of the data folder, so on the computer "
                         "running Stealthbox only an administrator may be able to open them")
# A domain written in a message: labels, a dot, letters for the top level; with a scheme
# and path or without ("Open shop.example and ...", "https://www.shop.example/us/en/").
MESSAGE_DOMAIN = re.compile(r"(?<![@\w.-])(?:https?://)?((?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,24})\b",
                            re.IGNORECASE)
# Words with a dot in them that are files, not sites.
FILE_SUFFIXES = (".pdf", ".jpg", ".jpeg", ".png", ".gif", ".csv", ".txt", ".json", ".zip", ".srt", ".html",
                 ".py", ".md", ".doc", ".docx", ".xls", ".xlsx", ".mp4")

SurfaceFactory = Callable[[str, str, Page], TabSurface]     # the browser's key, its display, the page


@dataclass(frozen=True)
class Open:
    """Open the box's browser: on the egress `site` needs, or on `egress` when the box runs
    it from before the API started and it is taken up as it is."""

    site: str | None
    egress: str | None = None


@dataclass(frozen=True)
class RunMessage:
    task_id: str
    message: int                 # the message's seq in the task's log


@dataclass(frozen=True)
class Release:
    """The task no longer needs the connection its question kept (it was stopped or closed)."""

    task_id: str


@dataclass(frozen=True)
class Chore:
    """Work on the worker's thread with the browser itself (the smoke test). It must not raise.
    `unopened` is called instead, with why, when the browser could not be opened."""

    work: Callable[[BoxBrowser], None]
    unopened: Callable[[str], None]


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
    notebook: Notebook
    console_link: Callable[[str], str]      # the console, open at a browser


class PageUnreachable(Exception):
    """The bot's browser has no page a help run can work in, or could not be connected to."""


class Owner(Protocol):
    """The pool, as a browser sees it."""

    def watched(self, key: str) -> bool: ...

    def question_for_the_owner(self, key: str) -> None:
        """The browser's help run is about to ask what only the owner can do: the browser is
        handed over to the owner. BoxError when the box did not take the hold."""
        ...

    def take_back(self, key: str) -> None:
        """The browser is the bot's again. BoxError when the box did not let go of the hold."""
        ...

    def closed(self, browser: BoxBrowser) -> None:
        """The browser's worker has finished; its place is free."""
        ...


def site_in_message(message: str) -> str | None:
    """The first site a message names, for its run's `started` entry: the task shows its
    site from the start."""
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


def report(store: TaskStore, task_id: str, message: int, outcome: Outcome, console_link: str) -> None:
    """A run's outcome in the task's log: a question or a result. Every question is the
    caller's: one the owner must act on (the agent's "ask the user": a sign-in, a payment)
    carries `console_link`, the console at the caller's browser, which the run has handed over
    to the owner; the caller tells its person, and answers the question once they are done."""
    if outcome.kind in (ASK_USER, ASK_CALLER):
        url = console_link if outcome.kind == ASK_USER else None
        store.question(task_id, message, CALLER, outcome.text, url, outcome.cost_usd, outcome.site,
                       outcome.remembered)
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


class BoxBrowser:
    def __init__(self, key: str, services: Services, owner: Owner):
        self.key = key
        self.bots = BROWSER_ID.match(key) is not None   # a bot's browser; else one borrowed for a chore
        self.services = services
        self.owner = owner
        self.queue: queue.Queue = queue.Queue()
        self.closing = False                 # set by the pool when it has asked this browser to close
        self.working = False
        self.shutting_down = False           # the API is stopping: a run cut off is left for the restart to end
        self.controls: Controls | None = None
        self.settled = threading.Event()     # its opening has succeeded (box_browser) or failed (failure)
        self.failure: str | None = None
        self.box_browser: Opened | None = None
        self.playwright: Playwright | None = None
        self.connection: Browser | None = None
        self.surface: TabSurface | None = None
        self.cookies: dict[tuple, dict] = {}
        self.cookies_saved = time.monotonic()
        self.awake: bool | None = None       # what the box was last told
        # The task whose question keeps the connection, its watcher holding dialogs for the person.
        self.kept_for: str | None = None
        self.watcher = Watcher(None)
        self.cut = threading.Event()         # the run's connection was cut under a call stuck in the bot's page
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
        """The unix socket its screen is served on, once it is open."""
        opened = self.box_browser
        return opened.rfb_socket if opened is not None else None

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
                    self._idle_round()
                    continue
                if item == CLOSE:
                    self._drain()
                    return
                if isinstance(item, Open):
                    self._open(item)
                    if self.failure is not None:
                        self._drain()
                        return
                    continue
                if isinstance(item, RunMessage) and self.closing:
                    self._end_unrun(item)
                    continue
                if item == AWAKE:
                    self._keep_awake()
                    continue
                if isinstance(item, Release):
                    if self.kept_for == item.task_id:
                        self._let_go()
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

    def _drain(self) -> None:
        """The browser closes, or never opened: what is still queued is ended, never left
        unanswered. A run gets a failed result saying the browser is gone; a chore is told."""
        while True:
            try:
                item = self.queue.get_nowait()
            except queue.Empty:
                return
            if isinstance(item, RunMessage):
                self._end_unrun(item)
            elif isinstance(item, Chore):
                item.unopened(self.failure or "the browser closed before it began")

    def _end_unrun(self, item: RunMessage) -> None:
        """A run its browser closed before: failed, saying so. Not when Stealthbox is stopping:
        the next start ends it as interrupted, as any run cut off by a restart."""
        if self.shutting_down:
            return
        store = self.services.store
        if store.started(item.task_id, item.message, None):
            store.result(item.task_id, item.message, FAILED, BROWSER, BROWSER_CLOSED.format(browser=self.key), [],
                         0.0, None)

    def _do(self, item: object) -> None:
        if isinstance(item, RunMessage):
            self._run(item.task_id, item.message)
        elif isinstance(item, Chore):
            item.work(self)
        else:
            raise ValueError(f"a browser cannot do {item!r}")

    def _idle_round(self) -> None:
        """Between work: read what the driver holds, and copy the cookies back when due.

        Sync Patchright reads what its driver sends only during a call, and the driver keeps
        what this thread has not read: an idle browser held 2.6 GB of events after a night.
        The driver answers in order, so one round trip reads everything queued before it. A
        connection that ended (the browser quit, the control server restarted) is dropped;
        the next run connects again."""
        if self.connection is not None:
            try:
                deliver_events(self.connection)
            except PlaywrightError as error:
                logger.info("Browser %s's connection ended (%s); its next run connects again", self.key,
                            first_line(error))
                self._drop_connection()
        if self.box_browser is not None and \
                time.monotonic() - self.cookies_saved >= self.services.config.cookie_save_seconds:
            try:
                self.save_cookies()
            except BoxError as error:
                # Closing or restarting: the next round, or the close, copies them.
                logger.warning("Browser %s's cookies were not copied: %s", self.key, error)
                self.cookies_saved = time.monotonic()

    def _drop_connection(self) -> None:
        connection, self.connection = self.connection, None
        try:
            connection.close()
        except PlaywrightError:
            pass  # gone already: what dropping it means

    # Opening and connecting

    def _open(self, item: Open) -> None:
        """Open the box's browser. A new one gets the main browser's live cookies: its profile
        is a copy of the main browser's on disk, which Chrome writes on a timer, so a sign-in
        made a moment ago may not be in the copy yet. One taken up keeps the cookies it has."""
        box = self.services.box
        try:
            opened = box.open(self.key, item.site, item.egress)
            if item.egress is None:
                box.set_cookies(self.key, box.cookies(None))
            self.cookies = {cookie_key(cookie): cookie for cookie in box.cookies(self.key)}
        except BoxError as error:
            logger.warning("Browser %s could not be opened: %s", self.key, first_line(error))
            self.failure = first_line(error)
            self.settled.set()
            return
        self.cookies_saved = time.monotonic()
        self.box_browser = opened
        self.awake = None
        self._keep_awake()
        self.settled.set()

    def connect(self) -> BrowserContext:
        """The browser's context over Patchright, connecting first when needed: the first
        time, after the browser quit, after the control server restarted. The connect is
        bounded: Patchright's waits for ever while any page has a JavaScript dialog open."""
        if self.connection is not None:
            try:
                deliver_events(self.connection)
            except PlaywrightError:
                self._drop_connection()
        if self.connection is None:
            box = self.services.box
            if not self.bots:
                # The pages of a bot's browser are the bot's: none of those is closed, hung or not.
                hung = box.close_unresponsive_tabs(self.key)
                if hung:
                    logger.warning("Browser %s: closed %d tabs that did not answer before connecting", self.key,
                                   len(hung))
            seconds = self.services.config.connect_seconds
            try:
                self.connection = self.playwright.chromium.connect_over_cdp(box.cdp_url(self.key),
                                                                            timeout=seconds * 1000)
            except PlaywrightTimeout as error:
                # Its driver dies after a connect cut short ("session closed" under it): a new one.
                self._restart_driver()
                raise PageUnreachable(CONNECT_STALLED.format(seconds=seconds)) from error
            if not self.bots:
                self.watcher.watch(self.connection.contexts[0])
        return self.connection.contexts[0]

    def use(self, page: Page) -> TabSurface:
        """The surface the agent sees and touches, on `page` from now on."""
        if self.surface is None:
            self.surface = self.services.surfaces(self.key, self.box_browser.display, page)
        else:
            self.surface.use(page)
        return self.surface

    def _front_page(self, context: BrowserContext) -> tuple[Page, str]:
        """The bot's front page (the first page in its /json/list) and its target id.
        Patchright knows a page by its object and the box by its target id: the listing gives
        the page's address, so the page at that address is asked its id first, and the
        others only if that is not it (a page mid-navigation)."""
        listed = self.services.box.pages(self.key)
        if not listed:
            raise PageUnreachable(NO_PAGE)
        front = listed[0]
        pages = [page for page in context.pages if not page.is_closed()]
        for page in sorted(pages, key=lambda page: page.url != front["url"]):
            if target_id(page) == front["id"]:
                return page, front["id"]
        raise PageUnreachable(f"its front page {front['id']} was not found among its pages")

    def _keep_awake(self) -> None:
        """Hold the box's browser awake while it works or someone watches it; otherwise the
        box lets it rest, its front tabs frozen, once unused for a while."""
        wanted = self.working or self.owner.watched(self.key)
        if self.box_browser is None or wanted == self.awake:
            return
        try:
            self.services.box.awake(self.key, wanted)
        except BoxError as error:
            # Starting or closing: the next change, or the next connect, tells it.
            logger.warning("Could not tell the box browser %s is %s: %s", self.key, "busy" if wanted else "idle", error)
            self.awake = None
            return
        self.awake = wanted

    def save_cookies(self) -> None:
        """Copy the cookies this browser set or changed since the last copy to the main
        browser, so a sign-in made in one browser is in every browser opened after it. Ones
        it deleted stay. The main browser has them already."""
        box = self.services.box
        cookies = box.cookies(self.key)
        changed = [cookie for cookie in cookies if self.cookies.get(cookie_key(cookie)) != cookie]
        if changed:
            box.set_cookies(None, changed)
            logger.info("Browser %s: %d cookies copied to the main browser", self.key, len(changed))
        self.cookies = {cookie_key(cookie): cookie for cookie in cookies}
        self.cookies_saved = time.monotonic()

    def _shut(self) -> None:
        box = self.services.box
        if self.box_browser is not None:
            try:
                self.save_cookies()
            except BoxError as error:
                logger.warning("Browser %s's cookies were not copied before it closed: %s", self.key, error)
        if self.connection is not None and not self.cut.is_set():
            self._drop_connection()
        try:
            box.close(self.key)
        except BoxError as error:
            logger.warning("Browser %s was not closed in the box: %s", self.key, error)
        self.playwright.stop()
        self.owner.closed(self)

    # A help run

    def _run(self, task_id: str, message: int) -> None:
        services = self.services
        store = services.store
        controls = Controls()
        # Registered before the run is marked started: a stop that lands between the two is not lost.
        self.controls = controls
        try:
            text, sender = next((entry["text"], entry["from"]) for entry in store.entries(task_id)
                                if entry["seq"] == message)
            if not store.started(task_id, message, site_in_message(text)):
                return  # stopped before it started
            controls.paused = store.state(task_id).paused
            entries = store.entries(task_id)
            if self.kept_for not in (None, task_id):
                self._let_go()  # another task's question was withdrawn meanwhile
            hold = None
            try:
                context = self.connect()
                page, target = self._front_page(context)
                if self.watcher.callers_page != target:
                    # Its watcher watches the bot's page and the windows it opens, nothing else.
                    self.watcher = Watcher(target)
                self.watcher.watch(context)
                # Held from before the page can hang: the watchdog stops its script through it.
                hold = services.box.hold_tab(self.key, target)
            except (PageUnreachable, BoxError, PlaywrightError) as error:
                logger.warning("Task %s: %s", task_id, first_line(error))
                report(store, task_id, message, Outcome(kind=FAILED, why=BROWSER, text=PAGE_UNREACHED.format(
                    why=first_line(error))), services.console_link(self.key))
                if hold is not None:
                    hold.close()
                self._let_go()
                return
            self.kept_for = task_id
            job = Job(task_id=task_id, message=text, sender=sender, message_seq=message,
                      conversation=conversation(entries, message), remembered=store.remembered(task_id),
                      page=page, watcher=self.watcher, surface=self.use(page), model=services.model,
                      config=services.config, controls=controls, folder=services.data.task(task_id),
                      notebook=services.notebook, close_tab=self.close_tab,
                      # Each step is in the steps file already; the store wakes whoever waits on the task.
                      on_step=lambda step: store.step_recorded(task_id),
                      callers_page=target, stop_scripts=hold.stop_scripts, cut_off=self.cut_off)
            try:
                outcome = self.work_message(job)
            finally:
                hold.close()
            if self.shutting_down and outcome.kind == CANCELLED:
                return  # the API is stopping: at its next start the run reads as interrupted
            if outcome.kind == ASK_USER:
                outcome = self._hand_to_owner(task_id, outcome)
            outcome = self._hand_back(outcome, page, target)
            refused = services.data.hand_to_owner(PurePosixPath("tasks", task_id, "files"))
            if refused is not None:
                store.note(task_id, f"{FILES_NOT_HANDED_OVER}: {refused}.")
            report(store, task_id, message, outcome, services.console_link(self.key))
            if outcome.kind in (DONE, FAILED, CANCELLED) or self.cut.is_set():
                self._let_go()
            if self.cut.is_set():
                self._restart_driver()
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
                return Outcome(kind=FAILED, why=BROWSER, text=PAGE_HUNG.format(
                    seconds=self.services.config.watchdog_seconds))
            return Outcome(kind=FAILED, why=BROWSER, text=f"The browser stopped answering: {first_line(error)}")
        except Exception:
            if self.cut.is_set():
                # Patchright fails calls on a killed driver with a bare Exception ("Connection closed").
                logger.warning("Task %s: its connection was cut under a call stuck in the bot's page", job.task_id)
                return Outcome(kind=FAILED, why=BROWSER, text=PAGE_HUNG.format(
                    seconds=self.services.config.watchdog_seconds))
            # A bug in one run ends that run, not the worker: the task says so and the log has it.
            logger.exception("Task %s: the run failed inside Stealthbox", job.task_id)
            return Outcome(kind=FAILED, why=ERROR, text=INTERNAL_ERROR)
        finally:
            self.controls = previous

    def _hand_to_owner(self, task_id: str, outcome: Outcome) -> Outcome:
        """A run that ends in a question only the owner can act on hands the browser over to
        them before it asks, so the console takes their mouse and keyboard by the time the bot
        sends them the link. The bot's answer takes it back (the pool, as it queues the run).

        A stop that landed as the run settled ends it cancelled instead, as a stop does, and
        nothing is handed over: the stop came before the question, so nothing would take the
        browser back. One that lands during the hand-over takes it back again."""
        if self._stopped():
            return Outcome(kind=CANCELLED, text=STOPPED_AS_IT_ASKED, cost_usd=outcome.cost_usd, site=outcome.site,
                           remembered=outcome.remembered)
        try:
            self.owner.question_for_the_owner(self.key)
        except BoxError as error:
            logger.warning("Task %s: browser %s was not handed over: %s", task_id, self.key, first_line(error))
            return dataclasses.replace(outcome, kind=FAILED, why=BROWSER, text=NOT_HANDED_OVER.format(
                question=outcome.text, why=first_line(error)))
        if self._stopped():
            try:
                self.owner.take_back(self.key)
            except BoxError as error:
                logger.warning("Task %s: browser %s was not taken back after a stop: %s", task_id, self.key,
                               first_line(error))
            return Outcome(kind=CANCELLED, text=STOPPED_AS_IT_ASKED, cost_usd=outcome.cost_usd, site=outcome.site,
                           remembered=outcome.remembered)
        return outcome

    def _stopped(self) -> bool:
        controls = self.controls
        return controls is not None and controls.cancelled

    def _hand_back(self, outcome: Outcome, page: Page, target: str) -> Outcome:
        """A run that ends in a result says that the bot's page is open and where it was left,
        so the bot carries on in it. A question leaves the page with the task."""
        if outcome.kind not in (DONE, FAILED, CANCELLED) or self.cut.is_set():
            return outcome  # a cut connection can no longer read the page; the outcome says it is open
        try:
            if page.is_closed():
                return outcome
            left = PAGE_LEFT.format(target=target, url=page_url(page))
        except PlaywrightError as error:
            logger.info("Browser %s: the page's address was not read as the run ended: %s", self.key,
                        first_line(error))
            return outcome  # the page went as the run ended: the run's own words stand
        return dataclasses.replace(outcome, text=f"{outcome.text} {left}")

    def cut_off(self) -> None:
        """For the watchdog, on its own thread, when a call in the bot's page is still stuck
        after its script was stopped: the run's Patchright driver is killed, so the blocked
        call fails and the worker is free, as Stealthbox 1 killed its driver. The bot's page
        and its browser stay as they are. The worker starts a new driver after the run."""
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
        self.cut.clear()

    def _let_go(self) -> None:
        """A help run that stopped hands the bot's browser back whole: connected, its watcher
        would hold every dialog the bot meets afterwards, and Patchright would keep its pages.
        A question keeps it, for the person who answers in the console. Patchright's connect
        pointed every download of the browser at a folder of its own, which goes with the
        connection: the bot's downloads go back to Chrome's way (the run's own were saved)."""
        connected = self.connection is not None
        if self.cut.is_set():
            self.connection = None  # its driver is dead: there is nothing to close
        elif connected:
            self._drop_connection()
        if connected and self.bots:
            try:
                self.services.box.default_downloads(self.key)
            except BoxError as error:
                logger.warning("Browser %s's downloads were not set back to Chrome's way: %s", self.key, error)
        self.kept_for = None
        self.watcher = Watcher(None)
        self.surface = None

    def close_tab(self, target: str) -> None:
        """For the watchdog, on its own thread: a tab closed through the box, without
        Patchright, whose call on the tab has hung."""
        self.services.box.close_tab(self.key, target)
