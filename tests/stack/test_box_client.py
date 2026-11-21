"""The box client's browser commands, through the control server to real Chromium: cookies
both ways, closing a tab without Patchright, and the checks that keep a browser healthy."""

from __future__ import annotations

import json
import urllib.request

import pytest

from stealthbox.config import Config
from stealthbox.pool.box import Box
from tests.support.fake_box import FakeBox


@pytest.fixture
def box(tmp_path):
    fake = FakeBox(tmp_path / "box", tmp_path / "api-token")
    yield fake
    fake.stop()


@pytest.fixture
def client(box, tmp_path):
    return Box(box.url, tmp_path / "api-token",
               Config(data_dir=tmp_path, box_call_seconds=20, browser_open_seconds=30, box_ready_seconds=2))


def tabs(box: FakeBox, key: str) -> list[dict]:
    with urllib.request.urlopen(f"{box.url}/sessions/{key}/json/list", timeout=10) as answer:
        return [target for target in json.load(answer) if target["type"] == "page"]


COOKIE = {"name": "member", "value": "amy", "domain": "localhost", "path": "/", "secure": False, "httpOnly": False,
          "expires": 2_000_000_000, "session": False}


def test_cookies_go_from_a_task_browser_to_the_main_one(box, client):
    client.open("s_task-one", None)
    client.set_cookies("s_task-one", [COOKIE])
    copied = [cookie for cookie in client.cookies("s_task-one") if cookie["name"] == "member"]
    assert copied and copied[0]["value"] == "amy"
    client.set_cookies(None, copied)
    assert [cookie["value"] for cookie in client.cookies(None) if cookie["name"] == "member"] == ["amy"]


def test_a_tab_is_closed_from_the_browsers_side(box, client):
    client.open("s_task-one", None)
    [tab] = tabs(box, "s_task-one")
    urllib.request.urlopen(urllib.request.Request(
        f"http://127.0.0.1:{box.browsers['s_task-one'].port}/json/new?about:blank", method="PUT"), timeout=10).close()
    assert len(tabs(box, "s_task-one")) == 2
    client.close_tab("s_task-one", tab["id"])
    assert [target["id"] for target in tabs(box, "s_task-one")] != [] and tab["id"] not in [
        target["id"] for target in tabs(box, "s_task-one")]


def test_a_healthy_browser_has_no_tab_to_close_and_no_idle_worker(box, client):
    client.open("s_task-one", None)
    assert client.close_unresponsive_tabs("s_task-one") == []
    assert client.close_idle_service_workers("s_task-one") == []
    assert client.close("s_task-one") is True and box.open_keys() == []
