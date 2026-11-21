"""Fixtures for the API tests: a real app on a real store, with fakes where the API meets
other parts (the pool, saved logins, the smoke test, OpenRouter, cloudflared)."""

from __future__ import annotations

import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from stealthbox.api.app import create_app
from stealthbox.api.context import CONTEXT
from stealthbox.api.openrouter import KeyRejected
from stealthbox.config import Config
from stealthbox.data import Data, write_private
from stealthbox.share import Share
from stealthbox.tasks.store import TaskStore
from tests.support.fake_pool import FakePool

PASSWORD = "correct horse battery staple"
SHARE_ADDRESS = "https://fake-name-here.trycloudflare.com"


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeLogins:
    def __init__(self):
        self.saved: dict[str, dict] = {}

    def save(self, site: str, username: str, password: str) -> None:
        self.saved[site] = {"site": site, "username": username, "password": password, "when": 1_700_000_000.0}

    def list(self) -> list[dict]:
        return [{"site": entry["site"], "username": entry["username"], "when": entry["when"]}
                for entry in self.saved.values()]

    def forget(self, site: str) -> bool:
        return self.saved.pop(site, None) is not None


SMOKE_RESULT = {"site": "example.com", "reached": True, "screenshot": "/data/smoke/smoke-1/example.com.jpg",
                "error": None}


class FakeSmoke:
    def __init__(self):
        self.started: list[list[str]] = []

    def start(self, sites: list[str]) -> str:
        self.started.append(sites)
        return f"smoke-{len(self.started)}"

    def get(self, smoke_id: str) -> dict | None:
        return {"state": "done", "results": [SMOKE_RESULT]} if smoke_id == "smoke-1" else None


@dataclass
class KeyChecks:
    """Stands in for OpenRouter: records the keys it was asked about, refuses `bad-key`."""
    asked: list[str] = field(default_factory=list)

    def __call__(self, key: str, timeout_seconds: float) -> None:
        self.asked.append(key)
        if key == "bad-key":
            raise KeyRejected("OpenRouter does not recognise that key.")


CLOUDFLARED_OUTPUT = ("INF Requesting new quick Tunnel", f"INF |  {SHARE_ADDRESS}  |")


def fake_cloudflared(folder: Path, lines: tuple[str, ...] = CLOUDFLARED_OUTPUT) -> Path:
    """A script that prints what cloudflared prints (to stderr, as it does), then runs until stopped."""
    script = folder / "cloudflared"
    script.write_text(f"""#!{sys.executable}
import sys, time
# Written first: a test reads it as soon as the address is out.
open(__file__ + ".arguments", "a").write(" ".join(sys.argv[1:]) + "\\n")
for line in {list(lines)!r}:
    print(line, file=sys.stderr, flush=True)
time.sleep(60)
""")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def config(tmp_path):
    return Config(data_dir=tmp_path / "data", longest_wait_seconds=0.4, password_scrypt_n=2 ** 10)


@pytest.fixture
def data(config):
    return Data(config.data_dir)


@pytest.fixture
def store(data, clock):
    return TaskStore(data, clock=clock)


@pytest.fixture
def pool(store):
    return FakePool(store)


@pytest.fixture
def logins():
    return FakeLogins()


@pytest.fixture
def smoke():
    return FakeSmoke()


@pytest.fixture
def key_checks():
    return KeyChecks()


@pytest.fixture
def share(config, tmp_path):
    return Share(config, command=[str(fake_cloudflared(tmp_path))])


@pytest.fixture
def agents_document(tmp_path):
    path = tmp_path / "AGENTS.md"
    path.write_text("# Stealthbox for bots\n")
    return path


@pytest.fixture
async def api(config, data, store, pool, share, logins, smoke, key_checks, agents_document, clock, aiohttp_client):
    # The model key is what the owner sets up first; tests that need it missing delete the file.
    write_private(data.model_key, b"sk-or-v1-test\n")
    app = create_app(config, data, store, pool, share, logins, smoke, validate_key=key_checks,
                     agents_document=agents_document, clock=clock)
    client: TestClient = await aiohttp_client(TestServer(app))
    client.token = (data.api_token.read_text().strip())
    return client


@pytest.fixture
def bearer(api):
    return {"Authorization": f"Bearer {api.token}"}


@pytest.fixture
def password_set(api):
    """The owner has chosen a console password (needed before the console can be shared)."""
    api.app[CONTEXT].password.set(PASSWORD)


@pytest.fixture
async def device(api):
    """The headers of a signed-in console browser."""
    return await sign_in(api)


async def sign_in(api, password: str = PASSWORD, host: str | None = None, user_agent: str | None = None) -> dict:
    """Set the console password if there is none, sign in, and return the browser's headers."""
    context = api.app[CONTEXT]
    if not context.password.is_set():
        context.password.set(password)
    headers = {}
    if host:
        headers["Host"] = host
    if user_agent:
        headers["User-Agent"] = user_agent
    response = await api.post("/console/sign-in", data={"password": password}, headers=headers,
                              allow_redirects=False)
    assert response.status == 303, await response.text()
    # The test client's own cookie jar would send the cookie on every later request; tests pass it explicitly.
    api.session.cookie_jar.clear()
    return {**headers, "Cookie": f"stealthbox_console={response.cookies['stealthbox_console'].value}"}
