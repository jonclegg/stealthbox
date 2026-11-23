"""Fixtures for the API tests: a real app on a real store with the real saved logins and the
real share, and fakes only where the API meets what needs a browser or the outside world (the
pool, the smoke test, OpenRouter, cloudflared)."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest
from aiohttp.test_utils import TestClient, TestServer

from stealthbox.api.app import create_app
from stealthbox.api.context import CONTEXT
from stealthbox.api.openrouter import KeyRejected
from stealthbox.config import Config
from stealthbox.data import Data, write_private
from stealthbox.logins import Logins
from stealthbox.share import Share
from stealthbox.tasks.store import TaskStore
from tests.support.fake_pool import FakePool
from tests.support.fakes import FakeSmoke, fake_cloudflared

PASSWORD = "correct horse battery staple"


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class KeyChecks:
    """Stands in for OpenRouter: records the keys it was asked about, refuses `bad-key`."""
    asked: list[str] = field(default_factory=list)

    def __call__(self, key: str, timeout_seconds: float) -> None:
        self.asked.append(key)
        if key == "bad-key":
            raise KeyRejected("OpenRouter does not recognise that key.")


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def config(tmp_path):
    return Config(data_dir=tmp_path / "data", longest_wait_seconds=0.4, password_scrypt_n=2 ** 10,
                  screen_answer_seconds=0.3, open_check_seconds=0.05, agents_document=tmp_path / "AGENTS.md")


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
def logins(data, clock):
    return Logins(data, clock=clock)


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
def agents_document(config):
    config.agents_document.write_text("# Stealthbox for bots\n")
    return config.agents_document


@pytest.fixture
async def api(config, data, store, pool, share, logins, smoke, key_checks, agents_document, clock, aiohttp_client):
    # The model key is what the owner sets up first; tests that need it missing delete the file.
    write_private(data.model_key, b"sk-or-v1-test\n")
    app = create_app(config, data, store, pool, share, logins, smoke, validate_key=key_checks,
                     clock=clock)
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
