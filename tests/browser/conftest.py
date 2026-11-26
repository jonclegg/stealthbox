"""The loop on a real Chromium: Patchright's own, headless, reached over CDP as Stealthbox
reaches its browsers, against the local test sites, with a scripted model and the page's
own screenshot and input (tests/support).

    .venv/bin/python -m pytest -m browser tests/browser

Patchright's Chromium: .venv/bin/python -m patchright install chromium
"""

from __future__ import annotations

import socket
import subprocess
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

import pytest

from stealthbox.agent.loop import Job, work
from stealthbox.agent.notebook import Notebook
from stealthbox.agent.page import Watcher
from stealthbox.agent.types import Controls, Outcome, Step
from stealthbox.config import Config
from stealthbox.data import Data
from stealthbox.pool.box import Box, TabHold
from stealthbox.tasks.log import CALLER
from tests.support.page_surface import PageSurface
from tests.support.scripted_model import ScriptedModel, play
from tests.support.sites_server import Sites

HERE = Path(__file__).resolve().parent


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
def browser(playwright, tmp_path_factory):
    """A headless Chromium of its own, connected over CDP; its CDP address as `browser.cdp_url`."""
    executable = playwright.chromium.executable_path
    if not Path(executable).exists():
        pytest.fail("Patchright's Chromium is not installed: .venv/bin/python -m patchright install chromium")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    chrome = subprocess.Popen([
        executable, "--headless=new", f"--remote-debugging-port={port}",
        f"--user-data-dir={tmp_path_factory.mktemp('profile')}", "--no-first-run", "--use-mock-keychain",
        "--password-store=basic", "--no-sandbox", "--window-size=1280,800", "about:blank",
    ], stderr=subprocess.DEVNULL)
    cdp_url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                with urllib.request.urlopen(f"{cdp_url}/json/version", timeout=1):
                    break
            except OSError:
                time.sleep(0.1)
        connected = playwright.chromium.connect_over_cdp(cdp_url)
        connected.cdp_url = cdp_url
        yield connected
        connected.close()
    finally:
        chrome.kill()
        chrome.wait()


@pytest.fixture
def context(browser):
    context = browser.new_context(viewport={"width": 1280, "height": 720})
    yield context
    context.close()


@pytest.fixture
def page(context):
    return context.new_page()


def close_tab(cdp_url: str) -> Callable[[str], None]:
    """Closes a tab from outside Patchright, as the pool does."""
    def close(target: str) -> None:
        with urllib.request.urlopen(f"{cdp_url}/json/close/{target}", timeout=5) as answer:
            answer.read()
    return close


class Harness:
    """Builds a Job for a scripted model on the test page, runs it, and keeps what it made."""

    def __init__(self, page, browser, sites, tmp_path):
        self.page = page
        self.browser = browser
        self.sites = sites
        self.data = Data(tmp_path / "data")
        self.folder = self.data.task("task-one")
        self.notebook = Notebook(self.data)
        self.controls = Controls()
        # One across the runs of a test, as the pool keeps one across a task's runs.
        self.watcher = Watcher(None)
        self.steps: list[Step] = []
        self.surface = PageSurface(page)
        self.model: ScriptedModel | None = None
        # The box's browser commands, sent straight to this Chromium.
        self.box = Box(browser.cdp_url, self.data.root / "api-token", Config(data_dir=self.data.root))
        self.config = Config(data_dir=self.data.root, pause_scale=0, download_start_seconds=0.3, load_seconds=10,
                             search_url=f"{sites.base}/bing/", message_cost_limit_usd=1.0, allow_local_sites=True)

    def job(self, *answers, message="Find a kettle", sender=CALLER, conversation=(), remembered=(),
            cost_usd=0.001, script=None, on_step=None, callers_page=None, **config) -> Job:
        if config:
            self.config = Config(**{**self.config.__dict__, **config})
        self.model = ScriptedModel(script or play(*answers), cost_usd=cost_usd)

        def step(taken: Step) -> None:
            self.steps.append(taken)
            if on_step is not None:
                on_step(taken)
        return Job(task_id="task-one", message=message, sender=sender, message_seq=2,
                   conversation=list(conversation), remembered=list(remembered), page=self.page, watcher=self.watcher,
                   surface=self.surface, model=self.model, config=self.config, controls=self.controls,
                   folder=self.folder,
                   notebook=self.notebook, close_tab=close_tab(self.browser.cdp_url), on_step=step,
                   callers_page=callers_page,
                   stop_scripts=self.hold(callers_page).stop_scripts if callers_page is not None else None)

    def hold(self, target: str) -> TabHold:
        """A socket held on the page from the run's start, as the pool's box client holds one
        (Box.hold_tab), straight to this Chromium, which has no /sessions route."""
        address = f"{self.browser.cdp_url.replace('http', 'ws', 1)}/devtools/page/{target}"
        return TabHold(self.box, self.box._run(TabHold.open(address)))

    def run(self, *answers, **options) -> Outcome:
        return work(self.job(*answers, **options))

    def open(self, path: str):
        self.page.goto(self.sites.base + path)
        self.page.wait_for_load_state("load")
        return self.page

    @property
    def requests(self):
        return self.model.requests

    def did(self) -> list[str]:
        return [step.did for step in self.steps]


@pytest.fixture
def harness(page, browser, sites, tmp_path):
    return Harness(page, browser, sites, tmp_path)
