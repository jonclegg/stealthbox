"""The real API application on a localhost port, in a thread, for the console's browser
tests: a real task store and data folder, the FakePool playing the runs, a fake screen for
the live view, and small fakes where the API meets saved logins, the smoke test and
OpenRouter. It can be stopped and started again on the same port and data, as a restart.

    server = ConsoleServer(tmp_path, screen.path)
    server.tabs(tab("a1b2c3d4", "https://example.com/", "Example"))   # the main browser's tabs, front first
    server.create("task-one", "Find a coffee maker under $50", tab="a1b2c3d4")
    server.browsers("task-two")                                        # tasks with a browser of their own
"""

from __future__ import annotations

import asyncio
import gc
import socket
import threading
import time
from pathlib import Path

from aiohttp import web

from stealthbox.api.app import create_app
from stealthbox.api.context import CONTEXT
from stealthbox.config import Config
from stealthbox.data import Data, write_private
from stealthbox.logins import Logins
from stealthbox.share import Share
from stealthbox.tasks.log import CALLER
from stealthbox.tasks.store import TaskStore
from tests.support.fake_pool import FakePool
from tests.support.fakes import fake_cloudflared

PASSWORD = "correct horse battery staple"
LONGEST_WAIT_SECONDS = 1.5
FRONT_TAB, SECOND_TAB = "a1b2c3d4", "e5f6a7b8"


def tab(tab_id: str, url: str, title: str = "") -> dict:
    return {"id": tab_id, "url": url, "title": title}


class FakeSmoke:
    def start(self, sites: list[str]) -> str:
        return "smoke-1"

    def get(self, smoke_id: str) -> dict | None:
        return None


def accept_key(key: str, timeout_seconds: float) -> None:
    """Stands in for asking OpenRouter: every key is good."""


class ConsoleServer:
    def __init__(self, folder: Path, screen_socket: str | None):
        self.folder = folder
        self.config = Config(data_dir=folder / "data", longest_wait_seconds=LONGEST_WAIT_SECONDS,
                             password_scrypt_n=2 ** 10)
        self.data = Data(self.config.data_dir)
        write_private(self.data.model_key, b"sk-or-v1-test\n")
        self.screen_socket = screen_socket
        self.logins = Logins(self.data)
        # What the main browser has open, and the tasks with a browser of their own; they
        # survive a restart() (the browser does not stop with the API).
        self.tab_list = [tab(FRONT_TAB, "https://www.example.com/shop", "Example shop"),
                         tab(SECOND_TAB, "https://news.example.org/today", "Today's news")]
        self.browser_tasks: list[str] = []
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.loop: asyncio.AbstractEventLoop | None = None
        self.start()
        self.context.password.set(PASSWORD)

    # Running

    def start(self) -> None:
        """Start, as the box does: read every task back first."""
        self.store = TaskStore(self.data)
        self.store.recover()
        self.pool = FakePool(self.store)
        self.pool.viewer_socket = self.screen_socket
        self.pool.main_socket = self.screen_socket
        self.pool.listed_tabs = [dict(listed) for listed in self.tab_list]
        self.pool.browsers = list(self.browser_tasks)
        self.app = create_app(self.config, self.data, self.store, self.pool,
                              Share(self.config, command=[str(fake_cloudflared(self.folder))]), self.logins,
                              FakeSmoke(), validate_key=accept_key)
        ready = threading.Event()
        self.thread = threading.Thread(target=self._serve, args=(ready,), daemon=True)
        self.thread.start()
        if not ready.wait(10):
            raise RuntimeError("the API did not start")

    def _serve(self, ready: threading.Event) -> None:
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        # A short shutdown: a stop is a crash for the requests still waiting.
        self.runner = web.AppRunner(self.app, shutdown_timeout=0.2)
        self.loop.run_until_complete(self.runner.setup())
        self.loop.run_until_complete(web.TCPSite(self.runner, "127.0.0.1", self.port, reuse_address=True).start())
        ready.set()
        self.loop.run_forever()

    def stop(self) -> None:
        asyncio.run_coroutine_threadsafe(self._shut(), self.loop).result(10)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(10)
        self.loop.close()

    async def _shut(self) -> None:
        # No new connections, then every open one drops at once, as when the process ends.
        for site in list(self.runner.sites):
            await site.stop()
        # A connection the browser opened just as the listener closed is still accepted, by a
        # callback already queued; it is let in now, so it is dropped with the others.
        await asyncio.sleep(0.1)
        for connection in list(self.runner.server.connections):
            connection.force_close()
        # Requests still waiting end now, as they would when the process ends.
        others = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
        for task in others:
            task.cancel()
        await asyncio.gather(*others, return_exceptions=True)
        # The dropped connections finish closing, and one the browser dropped that nothing holds
        # is freed, while their server can still hear them go: a connection freed after the
        # server closed makes asyncio raise in its __del__.
        await asyncio.sleep(0.1)
        gc.collect()
        await self.runner.cleanup()

    def share(self) -> str:
        """Start the share, as `stealthbox share` does; its address."""
        return asyncio.run_coroutine_threadsafe(self.context.share.start(), self.loop).result(10)

    def restart(self) -> None:
        self.stop()
        self.start()

    @property
    def context(self):
        return self.app[CONTEXT]

    # Playing a run

    def tabs(self, *listed: dict) -> None:
        """The main browser's tabs, front first."""
        self.tab_list = [dict(each) for each in listed]
        self.pool.listed_tabs = [dict(each) for each in listed]

    def browsers(self, *task_ids: str) -> None:
        """The tasks that have a browser of their own open."""
        self.browser_tasks = list(task_ids)
        self.pool.browsers = list(task_ids)

    def create(self, task_id: str, text: str, sender: str = CALLER, tab: str | None = None) -> None:
        accepted = self.store.create(task_id, text, sender, tab=tab)
        self.pool.run(task_id, accepted.run)

    def started(self, task_id: str, site: str | None = None) -> int:
        return self.pool.started(task_id, site=site)

    def finish(self, task_id: str, text: str, site: str = "example.com") -> None:
        self.pool.finish(task_id, text, site=site)

    def entries(self, task_id: str) -> list[dict]:
        return self.store.entries(task_id)

    def wait_for(self, check, seconds: float = 5.0):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            value = check()
            if value:
                return value
            time.sleep(0.05)
        raise AssertionError("the API never got to the expected state")
