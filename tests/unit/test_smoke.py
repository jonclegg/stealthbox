"""The smoke test's report: its shape while it runs and when it is done, the default sites, and
a site it could not visit reported as a result rather than an error."""

from __future__ import annotations

import stealthbox_botcheck as botcheck
from patchright.sync_api import Error as PlaywrightError

from stealthbox import data as data_module
from stealthbox.agent.types import SurfaceError
from stealthbox.box.browsers import SESSION_KEY
from stealthbox.config import Config
from stealthbox.data import Data
from stealthbox.pool.box import BoxError
from stealthbox.pool.browser import Services
from stealthbox.smoke import Smoke
from stealthbox.tasks.log import BROWSER_ID


class Pool:
    def __init__(self):
        self.borrowed: list[tuple[str, object]] = []

    def borrow(self, key, chore, unopened) -> None:
        self.borrowed.append((key, chore))
        self.unopened = unopened


class UnopenableBrowser:
    def connect(self):
        raise BoxError("the box did not answer POST /sessions/s_smoke-1/open: connection refused")


def smoke(tmp_path) -> tuple[Smoke, Pool]:
    data = Data(tmp_path / "data")
    services = Services(config=Config(data_dir=data.root), data=data, store=None, box=None, model=None,
                        surfaces=None, notebook=None, console_link=None)
    pool = Pool()
    return Smoke(services, pool), pool


def test_a_smoke_test_runs_in_a_browser_of_its_own_and_reports_each_site(tmp_path):
    runner, pool = smoke(tmp_path)
    smoke_id = runner.start(["shop.example", "news.example"])
    assert runner.get(smoke_id) == {"state": "running", "results": []}
    key, chore = pool.borrowed[0]
    assert key == f"s_smoke.{smoke_id}"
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


class BrowserThatDiesOnANewTab:
    """Connects, then its browser dies as the visit opens its tab, or as the screen is set."""

    def __init__(self, failure):
        self.failure = failure
        self.surface = self

    def connect(self):
        return self

    pages: list = []

    def new_page(self):
        raise self.failure

    def use(self, page):
        raise self.failure

    def screenshot(self):
        raise SurfaceError("the display is gone")


def test_a_browser_that_dies_during_a_visit_is_that_sites_failure_not_the_workers(tmp_path):
    runner, pool = smoke(tmp_path)
    smoke_id = runner.start(["shop.example"])
    pool.borrowed[0][1](BrowserThatDiesOnANewTab(PlaywrightError("Target page, context or browser has been closed")))
    assert runner.get(smoke_id) == {"state": "done", "results": [
        {"site": "shop.example", "reached": False, "screenshot": None,
         "error": "Target page, context or browser has been closed"}]}


def test_a_bug_in_a_visit_is_that_sites_failure_and_the_next_site_is_still_visited(tmp_path):
    runner, pool = smoke(tmp_path)
    smoke_id = runner.start(["shop.example", "news.example"])
    pool.borrowed[0][1](BrowserThatDiesOnANewTab(KeyError("width")))
    results = runner.get(smoke_id)["results"]
    assert [(result["site"], result["reached"]) for result in results] == [("shop.example", False),
                                                                         ("news.example", False)]
    assert results[0]["error"] == "Stealthbox hit an internal error on this site; its log has the details"


class Shot:
    jpeg = b"jpeg"


class BrowserWithAScreenButNoTab(BrowserThatDiesOnANewTab):
    def screenshot(self):
        return Shot()


def test_a_screenshot_is_handed_to_the_data_folders_owner_when_it_is_written(tmp_path, monkeypatch):
    runner, pool = smoke(tmp_path)
    given = []
    monkeypatch.setattr(data_module.os, "geteuid", lambda: 0)
    monkeypatch.setattr(data_module.os, "chown", lambda path, uid, gid, **options: given.append(str(path)))
    smoke_id = runner.start(["shop.example"])
    pool.borrowed[0][1](BrowserWithAScreenButNoTab(PlaywrightError("Target page, context or browser has been closed")))
    [result] = runner.get(smoke_id)["results"]
    assert result["screenshot"] == f"smoke/{smoke_id}/shop.example.jpg"
    assert given == [str(tmp_path / "data" / path) for path in ("smoke", f"smoke/{smoke_id}",
                                                                 f"smoke/{smoke_id}/shop.example.jpg")]


def test_an_unknown_smoke_test_is_none(tmp_path):
    assert smoke(tmp_path)[0].get("nothing") is None


def test_a_smoke_tests_browser_key_is_one_no_bots_browser_can_have_and_the_box_takes(tmp_path):
    runner, pool = smoke(tmp_path)
    runner.start(["shop.example"])
    key = pool.borrowed[0][0]
    assert SESSION_KEY.match(key), "the box opens it"
    assert not BROWSER_ID.match(key), "no bot's browser has this key"


def test_a_browser_that_never_opened_ends_the_smoke_test_with_each_site_saying_so(tmp_path):
    """It stayed "running" for ever: the chore never ran in a browser that did not open."""
    runner, pool = smoke(tmp_path)
    smoke_id = runner.start(["shop.example", "news.example"])
    pool.unopened("GeoIP resolution failed")
    assert runner.get(smoke_id) == {"state": "done", "results": [
        {"site": site, "reached": False, "screenshot": None,
         "error": "the browser could not be opened: GeoIP resolution failed"} for site in ("shop.example", "news.example")]}
