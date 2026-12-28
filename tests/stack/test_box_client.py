"""The box client's browser commands, through the control server to real Chromium: cookies
both ways, sending the front page to an address, closing a tab without Patchright, and the
checks that keep a browser healthy."""

from __future__ import annotations

import json
import time
import urllib.request

import pytest

from stealthbox.config import Config
from stealthbox.pool.box import Box
from tests.support.fake_box import FakeBox


@pytest.fixture
def box(tmp_path):
    (tmp_path / "api-token").write_text("the-api-token\n")     # the main browser answers only with it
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


BOTS = "b_" + "Kq7" * 7 + "Z"
COOKIE = {"name": "member", "value": "amy", "domain": "localhost", "path": "/", "secure": False, "httpOnly": False,
          "expires": 2_000_000_000, "session": False}


def test_cookies_go_from_a_bots_browser_to_the_main_one(box, client):
    client.open(BOTS, None)
    client.set_cookies(BOTS, [COOKIE])
    copied = [cookie for cookie in client.cookies(BOTS) if cookie["name"] == "member"]
    assert copied and copied[0]["value"] == "amy"
    client.set_cookies(None, copied)
    assert [cookie["value"] for cookie in client.cookies(None) if cookie["name"] == "member"] == ["amy"]


def test_the_front_page_is_sent_to_an_address(box, client, sites):
    client.open(BOTS, None)
    client.navigate(BOTS, sites.base + "/shop/")
    deadline = time.monotonic() + 20
    while tabs(box, BOTS)[0]["url"] != sites.base + "/shop/":
        assert time.monotonic() < deadline, f"the front page stayed at {tabs(box, BOTS)[0]['url']}"
        time.sleep(0.1)



def test_sending_the_front_page_returns_before_the_site_answers(box, client, sites):
    """The owner's new browser is handed over once its page is loading: a far proxy made
    the console wait a second more for the site's first answer."""
    client.open(BOTS, None)
    started = time.monotonic()
    client.navigate(BOTS, sites.base + "/never")
    assert time.monotonic() - started < 5
    deadline = time.monotonic() + 10
    while not tabs(box, BOTS)[0]["url"].endswith("/never"):
        assert time.monotonic() < deadline, f"the front page stayed at {tabs(box, BOTS)[0]['url']}"
        time.sleep(0.1)

def test_a_tab_is_closed_from_the_browsers_side(box, client):
    client.open(BOTS, None)
    [tab] = tabs(box, BOTS)
    urllib.request.urlopen(urllib.request.Request(
        f"http://127.0.0.1:{box.browsers[BOTS].port}/json/new?about:blank", method="PUT"), timeout=10).close()
    assert len(tabs(box, BOTS)) == 2
    client.close_tab(BOTS, tab["id"])
    assert [target["id"] for target in tabs(box, BOTS)] != [] and tab["id"] not in [
        target["id"] for target in tabs(box, BOTS)]


def test_a_healthy_browser_has_no_tab_to_close_and_no_idle_worker(box, client):
    client.open(BOTS, None)
    assert client.close_unresponsive_tabs(BOTS) == []
    assert client.close_idle_service_workers(BOTS) == []
    assert client.close(BOTS) is True and box.open_keys() == []
