"""The client's tests talk to the real application (`create_app`) on a local port, in a background
thread. Only the parts the API meets but does not own are fakes: the pool that plays the runs,
the smoke test and the cloudflared program."""

import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass

import pytest
from aiohttp import web

from stealthbox import VERSION, client
from stealthbox.api.app import create_app
from stealthbox.api.auth import ConsolePassword
from stealthbox.config import Config
from stealthbox.data import Data, write_private
from stealthbox.share import Share
from stealthbox.tasks.store import TaskStore
from tests.support.fake_pool import FakePool, browser_for
from tests.support.fakes import FakeSmoke, fake_cloudflared
from tests.support.scripted_runs import ScriptedRuns

BASE_TIME = 1_700_000_000.0
CONSOLE_PASSWORD = "correct horse battery staple"
SHARE_ADDRESS = "https://example.trycloudflare.com"
HOST_DATA = "/Users/owner/.stealthbox2/data"


class StepClock:
    """Each entry in a task's log is ten seconds after the one before, so lists and times are stable."""

    def __init__(self):
        self.now = BASE_TIME

    def __call__(self) -> float:
        self.now += 10
        return self.now


class RealApi:
    def __init__(self, folder):
        folder.mkdir()
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        # A long wait ends at the API's own cap, so waits are short; the client still asks for up to 25 seconds.
        # The data folder as the launcher tells the box the host sees it: paths the client prints are there.
        self.config = Config(data_dir=folder / "data", host_data_dir=HOST_DATA, api_port=self.port,
                             longest_wait_seconds=0.4, password_scrypt_n=2 ** 10)
        self.data = Data(self.config.data_dir)
        self.store = TaskStore(self.data, clock=StepClock())
        self.pool = FakePool(self.store)
        self.share = Share(self.config, command=[str(fake_cloudflared(folder, (f"INF {SHARE_ADDRESS}",)))])
        self.smoke = FakeSmoke()
        self.runs = ScriptedRuns(self.pool, self.store, self.share.console_link)
        self.pool.on_run = self.runs
        self.requests: list[dict] = []
        self.before_request = None          # called with each request before the API sees it
        self.browsers_opened = 0
        self.set_model_key(True)
        self.set_console_password(True)
        app = create_app(self.config, self.data, self.store, self.pool, self.share, self.smoke,
                         validate_key=lambda key, timeout: None)
        app.middlewares.insert(0, self.record)
        self.token = self.data.api_token.read_text().strip()
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.runner = web.AppRunner(app)
        asyncio.run_coroutine_threadsafe(self.serve(), self.loop).result(timeout=10)

    @web.middleware
    async def record(self, request, handler):
        body = await request.read()
        entry = {"method": request.method, "path": request.path,
                 "query": dict(request.query), "body": json.loads(body) if body else None,
                 "authorization": request.headers.get("Authorization")}
        self.requests.append(entry)
        if self.before_request is not None:
            self.before_request(entry)
        return await handler(request)

    async def serve(self) -> None:
        await self.runner.setup()
        await web.SockSite(self.runner, self.listener).start()

    def stop(self) -> None:
        asyncio.run_coroutine_threadsafe(self.runner.cleanup(), self.loop).result(timeout=10)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=5)
        self.loop.close()
        self.runs.finished()

    # What the owner has done

    def set_model_key(self, present: bool) -> None:
        if present:
            write_private(self.data.model_key, b"sk-or-v1-test\n")
        else:
            self.data.model_key.unlink(missing_ok=True)

    def set_console_password(self, present: bool) -> None:
        if present:
            # What the console password page writes, without its scrypt cost.
            ConsolePassword(self.data, self.config, lambda: BASE_TIME).set(CONSOLE_PASSWORD)
        else:
            self.data.console_password.unlink(missing_ok=True)

    # Browsers and tasks as they were when the client arrived

    def browser(self) -> str:
        """A bot's browser, open, as `stealthbox open` leaves it: browser-1, browser-2, ... in turn."""
        self.browsers_opened += 1
        return self.pool.add_browser(key=browser_for(f"browser-{self.browsers_opened}"),
                                     opened=BASE_TIME + self.browsers_opened)

    def seed(self, task_id: str, *steps: tuple) -> None:
        """A task whose log already has these entries: (kind, sender, fields) for each, the first a message."""
        for index, (kind, sender, fields) in enumerate(steps):
            if kind == "message":
                if index == 0:
                    self.store.create(task_id, fields["text"], sender, browser=self.browser())
                else:
                    self.store.message(task_id, f"seeded-{index}", fields["text"], sender, fields.get("answers"))
            elif kind == "started":
                self.store.started(task_id, fields["message"], fields.get("site"))
            elif kind == "question":
                if fields["url"] is not None:
                    # As the pool does: a question only the owner can act on hands the browser over first.
                    self.pool.browsers[self.store.state(task_id).browser].held = True
                self.store.question(task_id, fields["message"], fields["for"], fields["text"], fields["url"],
                                    fields["cost_usd"], fields.get("site"))
            elif kind == "result":
                self.store.result(task_id, fields["message"], fields["outcome"], fields["why"], fields["text"],
                                  fields["files"], fields["cost_usd"], fields.get("site"))
            elif kind == "note":
                self.store.note(task_id, fields["text"])
            elif kind == "paused":
                self.store.pause(task_id)
            else:
                raise AssertionError(f"cannot seed a {kind} entry")

    # What the client asked

    def posted(self, path: str) -> list[dict]:
        return [request["body"] for request in self.requests if request["method"] == "POST" and request["path"] == path]

    @property
    def link_requests(self) -> list[dict]:
        return self.posted("/v1/links")

    @property
    def ready_status(self) -> dict:
        return {"ready": True, "browser": self.pool.status(), "model_key_set": True, "console_password_set": True,
                "share_url": None, "console_url": f"http://127.0.0.1:{self.port}/console", "version": VERSION}


@dataclass
class Run:
    code: int
    out: str
    err: str

    @property
    def json(self) -> dict:
        """The whole of stdout, strictly: exactly one JSON object and nothing else."""
        assert self.out.endswith("\n") and self.out.count("\n") == 1, f"stdout is not one line: {self.out!r}"
        value = json.loads(self.out)
        assert isinstance(value, dict)
        return value


@pytest.fixture
def api(tmp_path):
    real = RealApi(tmp_path / "box")
    yield real
    real.stop()


@pytest.fixture
def data(api):
    return api.config.data_dir


@pytest.fixture
def environment(api, data):
    return {"STEALTHBOX_DATA": str(data), "STEALTHBOX_API_PORT": str(api.port)}


@pytest.fixture
def run(environment, capsys):
    """The client run in this process: faster, and `monkeypatch` reaches it."""
    def invoke(*arguments: str, environ: dict | None = None) -> Run:
        code = client.main(list(arguments), environ if environ is not None else environment)
        captured = capsys.readouterr()
        return Run(code, captured.out, captured.err)
    return invoke


@pytest.fixture
def chat(run, api):
    """`stealthbox chat` as a bot runs it: a new task in a browser of its own, opened first (as
    `stealthbox open` does), unless the arguments name one; a message to a task the API has
    names none."""
    def invoke(*arguments: str, environ: dict | None = None) -> Run:
        arguments = list(arguments)
        task = arguments[arguments.index("--task") + 1] if "--task" in arguments else None
        if "--browser" not in arguments and task not in api.store.logs:
            arguments[:0] = ["--browser", api.browser()]
        return run("chat", *arguments, environ=environ)
    return invoke


@pytest.fixture
def run_process(environment):
    """The client as a real subprocess: what a bot's shell runs."""
    def invoke(*arguments: str, environ: dict | None = None) -> Run:
        process = subprocess.run([sys.executable, "-m", "stealthbox.cli", *arguments], capture_output=True,
                                 text=True, timeout=60, env={**os.environ, **(environ or environment)})
        return Run(process.returncode, process.stdout, process.stderr)
    return invoke


@pytest.fixture
def fixed_ids(monkeypatch):
    """uuid4 gives 00000000-0000-4000-8000-000000000001, ...2, and so on."""
    counter = iter(range(1, 1000))
    monkeypatch.setattr(uuid, "uuid4", lambda: uuid.UUID(int=next(counter) | (4 << 76) | (2 << 62), version=4))
