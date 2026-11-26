"""A Pool for tests: it records what it is asked, keeps bots' browsers as plain records, and a
test plays the run it would have made.

    pool = FakePool(store)
    browser = pool.add_browser(url="https://example.com/", title="Example")   # as a bot's `stealthbox open`
    store.create("task-one", "Find the price", CALLER, browser=browser)
    pool.started("task-one")                     # the run for the task's newest queued message begins
    pool.ask("task-one", "Sign in, please", url="http://127.0.0.1:8423/console#" + browser)   # handed over
    pool.hand_over(browser); pool.take_back(browser)             # as a bot's `stealthbox hand-over`, `take-back`
    pool.finish("task-one", "The price is $5")
    pool.navigate(browser, "https://example.com/cart", "Cart")   # its front page moves, as a pool check sees it

A test that wants the runs played by themselves sets `on_run` (see `scripted_runs.py`).
`stop` does what the real pool does: a run in progress ends with a cancelled result.
`hand_over` and `take_back` hold the browser for the owner and pause or resume the help run
working in it; a run that asks with a `url` hands its browser over, and the run of the
answer to that question takes it back first, all as the real pool does. Every change to a
browser moves the store's change counter.
"""

from __future__ import annotations

import hashlib
import io
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from PIL import Image

from stealthbox.pool.types import NoSuchBrowser, PoolFull
from stealthbox.tasks.log import CALLER, CANCELLED, DONE, WORKING
from stealthbox.tasks.store import TaskStore


def jpeg(colour: tuple[int, int, int] = (230, 230, 228), size: tuple[int, int] = (640, 400)) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size, colour).save(output, "JPEG", quality=80)
    return output.getvalue()


def browser_id() -> str:
    """An id as the pool makes them: b_ and 22 letters and digits."""
    return "b_" + secrets.token_hex(11)


def browser_for(name: str) -> str:
    """A browser id of the pool's shape, the same for the same name: a test's task, its browser."""
    return "b_" + hashlib.sha256(name.encode()).hexdigest()[:22]


@dataclass
class FakeBrowser:
    id: str
    opened: float
    url: str = "about:blank"
    title: str = ""
    egress: str = "direct"
    held: bool = False
    shot: bytes = field(default_factory=jpeg)          # what GET /v1/browsers/{id}/shot answers
    watchers: int = 0


class FakePool:
    def __init__(self, store: TaskStore):
        self.store = store
        self.calls: list[tuple] = []            # ("run", task_id, message), ("stop", task_id), ("open", site), ...
        self.browsers: dict[str, FakeBrowser] = {}
        # The unix socket every browser's screen is served on (a fake RFB server); None: no screen.
        self.screen_socket: str | None = None
        self.full: str | None = None            # set: opening a browser is refused with this reason
        self.ready = True
        self.on_run: Callable[[str, int], None] | None = None   # plays a run itself, as `ScriptedRuns` does

    # Bots' browsers: what the API asks

    def open(self, site: str | None) -> dict:
        self.calls.append(("open", site))
        if self.full is not None:
            raise PoolFull(self.full)
        return self.view(self.add_browser())

    def view(self, key: str) -> dict:
        browser = self._browser(key)
        return {"id": browser.id, "opened": browser.opened, "url": browser.url, "title": browser.title,
                "held": browser.held, "helping": self.store.helping(key), "egress": browser.egress}

    def views(self) -> list[dict]:
        return sorted((self.view(key) for key in list(self.browsers)), key=lambda view: -view["opened"])

    def close_browser(self, key: str) -> None:
        self.calls.append(("close_browser", key))
        self._browser(key)
        del self.browsers[key]
        self.store.note_change()

    def hand_over(self, key: str) -> None:
        self.calls.append(("hand_over", key))
        self._hold(key, True)

    def take_back(self, key: str) -> None:
        self.calls.append(("take_back", key))
        self._hold(key, False)

    def holds(self, key: str) -> bool:
        browser = self.browsers.get(key)
        return browser is not None and browser.held

    def shot(self, key: str) -> bytes:
        return self._browser(key).shot

    def viewer(self, key: str) -> str | None:
        self.calls.append(("viewer", key))
        browser = self.browsers.get(key)
        if browser is None or self.screen_socket is None:
            return None
        browser.watchers += 1
        return self.screen_socket

    def viewer_closed(self, key: str) -> None:
        self.calls.append(("viewer_closed", key))
        browser = self.browsers.get(key)
        if browser is not None:
            browser.watchers -= 1

    def screen(self, key: str) -> str | None:
        return self.screen_socket if key in self.browsers else None

    # Help runs: what the API asks

    def run(self, task_id: str, message: int) -> None:
        self.calls.append(("run", task_id, message))
        entries = {entry["seq"]: entry for entry in self.store.entries(task_id)}
        question = entries.get(entries[message].get("answers"))
        browser = self.store.state(task_id).browser
        if question is not None and question["url"] is not None and browser in self.browsers:
            # The owner is done: the browser is the bot's again before the run goes on.
            self._hold(browser, False)
        if self.on_run is not None:
            self.on_run(task_id, message)

    def stop(self, task_id: str) -> None:
        self.calls.append(("stop", task_id))
        running = self.store.state(task_id).running
        if running is not None:
            self.store.result(task_id, running, CANCELLED, None, "Stopped.", [], 0.0, None)

    def pause(self, task_id: str) -> None:
        self.calls.append(("pause", task_id))

    def resume(self, task_id: str) -> None:
        self.calls.append(("resume", task_id))

    def close(self, task_id: str) -> None:
        self.calls.append(("close", task_id))

    def status(self) -> dict:
        return {"ready": self.ready, "browsers": len(self.browsers), "waiting": 0, "memory": 0.0}

    # What a test plays

    def add_browser(self, url: str = "about:blank", title: str = "", egress: str = "direct",
                    opened: float | None = None, key: str | None = None) -> str:
        """A bot's browser, open, as `stealthbox open` leaves it; its id."""
        key = key or browser_id()
        self.browsers[key] = FakeBrowser(key, opened if opened is not None else time.time(), url, title, egress)
        self.store.note_change()
        return key

    def navigate(self, key: str, url: str, title: str = "") -> None:
        """The browser's front page moved, as the real pool sees at its next check."""
        browser = self._browser(key)
        browser.url, browser.title = url, title
        self.store.note_change()

    def runs(self, task_id: str) -> list[int]:
        return [call[2] for call in self.calls if call[:2] == ("run", task_id)]

    def started(self, task_id: str, message: int | None = None, site: str | None = None) -> int:
        message = message if message is not None else self._oldest_unstarted(task_id)
        self.store.started(task_id, message, site)
        return message

    def ask(self, task_id: str, text: str, url: str | None = None, site: str | None = "example.com") -> None:
        """The run asks its caller; with `url` (the console at the browser) the owner must act
        there, and the browser is handed over to them first."""
        message = self._running(task_id)
        if url is not None:
            self._browser(self.store.state(task_id).browser).held = True
            self.store.note_change()
        self.store.question(task_id, message, CALLER, text, url, 0.01, site)

    def finish(self, task_id: str, text: str, outcome: str = DONE, why: str | None = None,
               files: list[str] | None = None, site: str | None = "example.com") -> None:
        message = self._running(task_id)
        self.store.result(task_id, message, outcome, why, text, files or [], 0.01, site)

    def _browser(self, key: str) -> FakeBrowser:
        if key not in self.browsers:
            raise NoSuchBrowser(key)
        return self.browsers[key]

    def _hold(self, key: str, held: bool) -> None:
        self._browser(key).held = held
        helping = self.store.helping(key)
        if helping is not None and self.store.state(helping).state == WORKING:
            (self.store.pause if held else self.store.resume)(helping)
        self.store.note_change()

    def _oldest_unstarted(self, task_id: str) -> int:
        queued = self.store.state(task_id).queued
        if not queued:
            raise AssertionError(f"task {task_id} has no message waiting for a run")
        return queued[0]

    def _running(self, task_id: str) -> int:
        running = self.store.state(task_id).running
        if running is None:
            raise AssertionError(f"task {task_id} has no run in progress: call started() first")
        return running
