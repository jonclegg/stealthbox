"""The whole product on this machine, driven the way a bot drives it: the `stealthbox` client
as a subprocess, the real API in a subprocess of its own (tests/stack/serve.py: the product's
assembly with a scripted model and the page's own screen), the real pool and agent loop,
the box's control server played by tests/support/fake_box.py with local headless Chromium,
and the local test sites.

    .venv/bin/python -m pytest -m browser tests/stack
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path

import pytest

from stealthbox.api.auth import ConsolePassword
from stealthbox.config import Config
from stealthbox.data import Data, write_private
from tests.support.fake_box import FakeBox, free_port
from tests.support.sites_server import Sites

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CONSOLE_PASSWORD = "correct horse battery staple"
API_START_SECONDS = 30.0


def pytest_collection_modifyitems(items):
    for item in items:
        if Path(str(item.fspath)).resolve().is_relative_to(HERE):
            item.add_marker(pytest.mark.browser)


@pytest.fixture(scope="session")
def sites():
    server = Sites()
    yield server
    server.stop()


@pytest.fixture(scope="session")
def tls_sites():
    server = Sites(tls=True)
    yield server
    server.stop()


@dataclass
class Run:
    code: int
    out: str
    err: str

    @property
    def json(self) -> dict:
        return json.loads(self.out)


class Stack:
    def __init__(self, folder: Path, sites: Sites, tls_sites: Sites, task_browsers: int = 3,
                 browser_idle_seconds: float = 1800.0, step_seconds: float = 0.2, box_ready: bool = True,
                 watchdog_seconds: float = 120.0, connect_seconds: float = 20.0):
        self.folder = folder
        self.config = Config(data_dir=folder / "data", password_scrypt_n=2 ** 10)
        self.data = Data(self.config.data_dir)
        write_private(self.data.model_key, b"sk-or-v1-test\n")
        ConsolePassword(self.data, self.config, time.time).set(CONSOLE_PASSWORD)
        self.box = FakeBox(folder / "box", self.data.api_token, task_browsers=task_browsers, ready=box_ready,
                           chromium_arguments=("--ignore-certificate-errors", tls_sites.host_rules()))
        self.port = free_port()
        self.environment = {
            **os.environ, "STEALTHBOX_DATA": str(self.data.root), "STEALTHBOX_API_HOST": "127.0.0.1",
            "STEALTHBOX_API_PORT": str(self.port), "STEALTHBOX_BOX_URL": self.box.url,
            "STEALTHBOX_HOST_CDP_PORT": str(self.box.port),
            "STEALTHBOX_TASK_BROWSERS": str(task_browsers),
            "STEALTHBOX_BROWSER_IDLE_SECONDS": str(browser_idle_seconds),
            "STEALTHBOX_STUCK_STEPS": "100", "STEALTHBOX_ALLOW_LOCAL_SITES": "1", "STACK_SITES": sites.base,
            "STACK_STEP_SECONDS": str(step_seconds), "STACK_CHECK_SECONDS": "0.5",
            "STACK_WATCHDOG_SECONDS": str(watchdog_seconds), "STACK_CONNECT_SECONDS": str(connect_seconds),
        }
        self.process: subprocess.Popen | None = None
        self.starts = 0
        self.start_api()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def log(self) -> Path:
        return self.folder / f"api-{self.starts}.log"

    def start_api(self) -> None:
        self.starts += 1
        self.process = subprocess.Popen([sys.executable, "-m", "tests.stack.serve"], cwd=ROOT, env=self.environment,
                                        stdout=open(self.log, "w"), stderr=subprocess.STDOUT)
        deadline = time.monotonic() + API_START_SECONDS
        while time.monotonic() < deadline:
            assert self.process.poll() is None, f"the API exited:\n{self.log.read_text()}"
            try:
                urllib.request.urlopen(f"{self.url}/v1/health", timeout=1).close()
                return
            except OSError:
                time.sleep(0.1)
        raise AssertionError(f"the API did not start:\n{self.log.read_text()}")

    def kill_api(self) -> None:
        self.process.kill()
        self.process.wait()

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
            try:
                self.process.wait(60)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.box.stop()

    def logs(self) -> str:
        return "\n".join((self.folder / f"api-{start}.log").read_text() for start in range(1, self.starts + 1))

    # Talking to it

    def client(self, *arguments: str, seconds: float = 120) -> Run:
        """The client, as a bot's shell runs it."""
        process = subprocess.run([sys.executable, "-m", "stealthbox.cli", *arguments, "--json"], capture_output=True,
                                 text=True, timeout=seconds, cwd=ROOT,
                                 env={**os.environ, "STEALTHBOX_DATA": str(self.data.root),
                                      "STEALTHBOX_API_PORT": str(self.port)})
        return Run(process.returncode, process.stdout, process.stderr)

    def http(self, method: str, path: str, body: dict | None = None, headers: dict | None = None,
             form: dict | None = None) -> tuple[int, dict]:
        """A request with the API token, unless `headers` brings its own credential."""
        given = headers if headers is not None else {"Authorization": f"Bearer {self.token}"}
        data = None
        if body is not None:
            data, given = json.dumps(body).encode(), {**given, "Content-Type": "application/json"}
        if form is not None:
            data = urllib.parse.urlencode(form).encode()
            given = {**given, "Content-Type": "application/x-www-form-urlencoded"}
        request = urllib.request.Request(f"{self.url}{path}", data=data, headers=given, method=method)
        try:
            with urllib.request.urlopen(request, timeout=60) as answer:
                return answer.status, json.loads(answer.read() or b"{}")
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b"{}")

    @property
    def token(self) -> str:
        return self.data.api_token.read_text().strip()

    def device(self) -> dict:
        """A console device's credential: the cookie a sign-in with the console password gives."""
        opener = urllib.request.build_opener(NoRedirect)
        request = urllib.request.Request(f"{self.url}/console/sign-in", method="POST",
                                         data=urllib.parse.urlencode({"password": CONSOLE_PASSWORD}).encode())
        try:
            opener.open(request, timeout=30)
        except urllib.error.HTTPError as error:
            assert error.code == 303, error.code
            cookie = error.headers["Set-Cookie"].split(";")[0]
            return {"Cookie": cookie}
        raise AssertionError("the sign-in did not answer with its redirect")

    def task(self, task_id: str) -> dict:
        status, task = self.http("GET", f"/v1/tasks/{task_id}?after=0")
        assert status == 200, task
        return task

    def wait_for(self, task_id: str, done, seconds: float = 60) -> dict:
        """The task once `done(task)` holds."""
        deadline = time.monotonic() + seconds
        task = self.task(task_id)
        while not done(task):
            assert time.monotonic() < deadline, f"gave up waiting on {task_id}: {task}\n{self.logs()[-4000:]}"
            status, task = self.http("GET", f"/v1/tasks/{task_id}?after={task['seq']}&wait=1")
            task = self.task(task_id)
        return task

    def started(self, task_id: str) -> bool:
        return any(entry["kind"] == "started" for entry in self.task(task_id)["entries"])

    def open(self, *arguments: str) -> dict:
        """A browser of the bot's own, opened as a bot opens one (`stealthbox open`)."""
        result = self.client("open", *arguments)
        assert result.code == 0, result.out + result.err + self.logs()[-3000:]
        return result.json["browser"]

    def browser(self, browser_id: str) -> dict:
        status, browser = self.http("GET", f"/v1/browsers/{browser_id}")
        assert status == 200, browser
        return browser


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *arguments):
        return None


def nonce() -> str:
    return uuid.uuid4().hex[:8]


@pytest.fixture
def make_stack(tmp_path, sites, tls_sites):
    stacks = []

    def make(**options) -> Stack:
        stack = Stack(tmp_path / f"stack-{len(stacks)}", sites, tls_sites, **options)
        stacks.append(stack)
        return stack
    yield make
    for stack in stacks:
        stack.stop()


@pytest.fixture
def stack(make_stack):
    return make_stack()
