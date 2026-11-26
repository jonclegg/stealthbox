"""The real API application on a localhost port, in a thread, for the console's browser
tests: a real task store and data folder, the FakePool keeping bots' browsers and playing
the runs, a fake screen for every browser's live view, and small fakes where the API meets
the smoke test and OpenRouter. It can be stopped and started again on the same port and
data, as a restart (the browsers are the fake pool's, so a restart starts with none).

    server = ConsoleServer(tmp_path, screen.path)
    browser = server.open_browser("https://shop.example/", "Shop")     # as a bot's `stealthbox open`
    server.navigate(browser, "https://shop.example/cart", "Cart")     # its front page moved
    server.shot(browser, jpeg((20, 120, 200)))                        # what GET /v1/browsers/{id}/shot answers
    server.create("task-one", "Get past the check", browser=browser)  # a help run in it
    server.started("task-one")
    server.step("task-one", "Clicked Search", observation="The shop's front page")
    server.ask("task-one", "Sign in to the shop, please.", url=server.console_link(browser))   # handed over
    server.hand_over(browser)                                         # as a bot's `stealthbox hand-over`
    server.take_back(browser)                                         # as a bot's `stealthbox take-back`
    server.close_browser(browser)

Who has a browser is the bot's to change, never the console's: `hand_over` and `take_back`
call the API's routes with the API token, as the client does; a run that asks with a `url`
hands its browser over, and the answer to that question (`message`) takes it back.
`server.browser(id)` reads what the API answers for it.
"""

from __future__ import annotations

import asyncio
import gc
import io
import json
import socket
import threading
import time
import urllib.request
from pathlib import Path

from aiohttp import web
from PIL import Image

from stealthbox.api.app import create_app
from stealthbox.api.context import CONTEXT
from stealthbox.config import Config
from stealthbox.data import Data, append_private_line, write_private
from stealthbox.share import Share
from stealthbox.tasks.log import CALLER, DONE
from stealthbox.tasks.store import TaskStore
from tests.support.fake_pool import FakePool
from tests.support.fakes import fake_cloudflared

PASSWORD = "correct horse battery staple"
LONGEST_WAIT_SECONDS = 1.5


class FakeSmoke:
    def start(self, sites: list[str]) -> str:
        return "smoke-1"

    def get(self, smoke_id: str) -> dict | None:
        return None


def accept_key(key: str, timeout_seconds: float) -> None:
    """Stands in for asking OpenRouter: every key is good."""


def jpeg(colour: tuple[int, int, int] = (230, 230, 228), size: tuple[int, int] = (1280, 800),
         image: Image.Image | None = None) -> bytes:
    picture = image.convert("RGB") if image is not None else Image.new("RGB", size, colour)
    output = io.BytesIO()
    picture.save(output, "JPEG", quality=80)
    return output.getvalue()


class ConsoleServer:
    def __init__(self, folder: Path, screen_socket: str | None):
        self.folder = folder
        self.config = Config(data_dir=folder / "data", longest_wait_seconds=LONGEST_WAIT_SECONDS,
                             password_scrypt_n=2 ** 10)
        self.data = Data(self.config.data_dir)
        write_private(self.data.model_key, b"sk-or-v1-test\n")
        self.screen_socket = screen_socket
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
        self.pool.screen_socket = self.screen_socket
        self.app = create_app(self.config, self.data, self.store, self.pool,
                              Share(self.config, command=[str(fake_cloudflared(self.folder))]),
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

    # Bots' browsers

    def open_browser(self, url: str = "about:blank", title: str = "", opened: float | None = None) -> str:
        """A bot's browser, open on `url`; its id."""
        return self.pool.add_browser(url=url, title=title, opened=opened)

    def navigate(self, browser: str, url: str, title: str = "") -> None:
        """Its front page moved, as the pool sees at its next check: the change counter moves."""
        self.pool.navigate(browser, url, title)

    def shot(self, browser: str, image: bytes) -> None:
        """What GET /v1/browsers/{id}/shot answers for it from now on (a JPEG)."""
        self.pool.browsers[browser].shot = image

    def close_browser(self, browser: str) -> None:
        """Its bot closed it."""
        self.pool.close_browser(browser)

    def browser(self, browser: str) -> dict:
        """The browser as GET /v1/browsers/{id} answers it."""
        return self.pool.view(browser)

    def hand_over(self, browser: str) -> dict:
        """Its bot hands it to the owner (POST /v1/browsers/{id}/hand-over, the API token); the answer."""
        return self._as_the_bot(f"/v1/browsers/{browser}/hand-over")

    def take_back(self, browser: str) -> dict:
        """Its bot takes it back (POST /v1/browsers/{id}/take-back, the API token); the answer."""
        return self._as_the_bot(f"/v1/browsers/{browser}/take-back")

    def _as_the_bot(self, path: str) -> dict:
        request = urllib.request.Request(self.url + path, data=b"", method="POST",
                                         headers={"Authorization": f"Bearer {self.context.token.value}"})
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read())

    def console_link(self, browser: str) -> str:
        return self.context.share.console_link(browser)

    # Playing a run

    def create(self, task_id: str, text: str, sender: str = CALLER, browser: str | None = None) -> str:
        """A task helping in `browser` (a new one when not given); its browser."""
        browser = browser or self.open_browser()
        accepted = self.store.create(task_id, text, sender, browser=browser)
        self.pool.run(task_id, accepted.run)
        return browser

    def message(self, task_id: str, message_id: str, text: str, sender: str = CALLER, answers: int | None = None):
        accepted = self.store.message(task_id, message_id, text, sender, answers)
        self.pool.run(task_id, accepted.run)
        return accepted

    def started(self, task_id: str) -> int:
        return self.pool.started(task_id)

    def step(self, task_id: str, did: str, observation: str = "", reason: str = "", shot: bytes | None = None) -> dict:
        """One step of the run in progress, written as the agent writes it, with its screenshot."""
        folder = self.data.task(task_id)
        steps = folder / "steps.jsonl"
        number = (len(steps.read_text().splitlines()) if steps.exists() else 0) + 1
        shot_name = f"{number:05d}.jpg"
        (folder / "shots").mkdir(exist_ok=True)
        (folder / "shots" / shot_name).write_bytes(shot if shot is not None else jpeg())
        step = {"number": number, "time": time.time(), "url": "https://example.com/", "observation": observation,
                "action": "click", "did": did, "reason": reason, "model": "fake/model", "cost_usd": 0.001,
                "seconds": {"screenshot": 0.3, "model": 1.9}, "shot": shot_name,
                "message": self.store.state(task_id).running, "x": 10, "y": 20, "text": "", "thinking": ""}
        append_private_line(steps, json.dumps(step))
        # As the pool does once a step is on disk.
        self.store.step_recorded(task_id)
        return step

    def ask(self, task_id: str, text: str, url: str | None = None, site: str = "example.com") -> None:
        """The run asks its caller; with `url` (the console at its browser) the owner must act there."""
        self.pool.ask(task_id, text, url=url, site=site)

    def finish(self, task_id: str, text: str, outcome: str = DONE, why: str | None = None,
               files: dict[str, bytes] | None = None, site: str = "example.com") -> None:
        folder = self.data.folder("tasks", task_id, "files")
        for name, content in (files or {}).items():
            (folder / name).write_bytes(content)
        self.pool.finish(task_id, text, outcome=outcome, why=why, files=list(files or {}), site=site)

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
