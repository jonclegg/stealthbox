"""The smoke test's report: its shape while it runs and when it is done, the default sites, and
a site it could not visit reported as a result rather than an error."""

from __future__ import annotations

import stealthbox_botcheck as botcheck

from stealthbox.config import Config
from stealthbox.data import Data
from stealthbox.pool.box import BoxError
from stealthbox.pool.browser import Services
from stealthbox.smoke import Smoke


class Pool:
    def __init__(self):
        self.borrowed: list[tuple[str, object]] = []

    def borrow(self, key, chore) -> None:
        self.borrowed.append((key, chore))


class UnopenableBrowser:
    def connect(self, site):
        raise BoxError("the box did not answer POST /sessions/s_smoke-1/open: connection refused")


def smoke(tmp_path) -> tuple[Smoke, Pool]:
    data = Data(tmp_path / "data")
    services = Services(config=Config(data_dir=data.root), data=data, store=None, box=None, model=None,
                        surfaces=None, logins=None, notebook=None, login_link=None, console_link=None)
    pool = Pool()
    return Smoke(services, pool), pool


def test_a_smoke_test_runs_in_a_browser_of_its_own_and_reports_each_site(tmp_path):
    runner, pool = smoke(tmp_path)
    smoke_id = runner.start(["shop.example", "news.example"])
    assert runner.get(smoke_id) == {"state": "running", "results": []}
    key, chore = pool.borrowed[0]
    assert key == f"s_smoke-{smoke_id}"
    chore(UnopenableBrowser())
    assert runner.get(smoke_id) == {"state": "done", "results": [
        {"site": site, "reached": False, "screenshot": None,
         "error": "the browser could not be opened: the box did not answer POST /sessions/s_smoke-1/open: "
                  "connection refused"} for site in ("shop.example", "news.example")]}


def test_no_sites_means_the_bot_check_modules_own(tmp_path, monkeypatch):
    runner, pool = smoke(tmp_path)
    monkeypatch.setattr(botcheck, "smoke_sites", lambda: ["one.example", "two.example"])
    smoke_id = runner.start([])
    pool.borrowed[0][1](UnopenableBrowser())
    assert [result["site"] for result in runner.get(smoke_id)["results"]] == ["one.example", "two.example"]


def test_an_unknown_smoke_test_is_none(tmp_path):
    assert smoke(tmp_path)[0].get("nothing") is None
