"""Bots' browsers over HTTP, with the fake pool: open, list, read, close, take over, hand back,
a preview, and the change counter that follows them."""

from __future__ import annotations

from dataclasses import replace

import pytest
from aiohttp.test_utils import TestServer

from stealthbox.api.app import create_app
from stealthbox.pool.box import BoxError
from stealthbox.tasks.log import BROWSER_ID, CALLER
from tests.support.fake_pool import jpeg


async def changes(api, device) -> int:
    return (await (await api.get("/v1/changes", headers=device)).json())["changes"]


async def test_a_bot_opens_a_browser_and_is_told_where_to_reach_it(api, bearer, pool):
    response = await api.post("/v1/browsers", json={"site": "Example.com"}, headers=bearer)
    assert response.status == 201
    browser = await response.json()
    assert BROWSER_ID.match(browser["id"]) and pool.calls == [("open", "example.com")]
    assert browser == {"id": browser["id"], "opened": pool.browsers[browser["id"]].opened, "url": "about:blank",
                       "title": "", "held": False, "helping": None, "egress": "direct",
                       "cdp": f"http://127.0.0.1:9222/sessions/{browser['id']}", "input": "http://127.0.0.1:9222/input"}


async def test_the_cdp_address_is_on_the_port_the_host_publishes(config, data, store, pool, share, smoke, key_checks,
                                                                 clock, aiohttp_client):
    moved = replace(config, host_cdp_port=9333)
    api = await aiohttp_client(TestServer(create_app(moved, data, store, pool, share, smoke, validate_key=key_checks,
                                                     clock=clock)))
    bearer = {"Authorization": f"Bearer {data.api_token.read_text().strip()}"}
    browser = await (await api.post("/v1/browsers", headers=bearer)).json()
    assert browser["cdp"] == f"http://127.0.0.1:9333/sessions/{browser['id']}"
    assert browser["input"] == "http://127.0.0.1:9333/input"


async def test_a_body_is_optional_and_a_site_must_be_one(api, bearer, pool):
    assert (await api.post("/v1/browsers", headers=bearer)).status == 201
    assert pool.calls == [("open", None)]
    assert (await api.post("/v1/browsers", json={"site": "not a site"}, headers=bearer)).status == 400


async def test_a_bot_may_name_the_way_out_but_not_with_a_site(api, bearer, pool):
    assert (await api.post("/v1/browsers", json={"egress": "proxy"}, headers=bearer)).status == 201
    assert pool.calls == [("open", None, "proxy")]
    # A proxy the owner's directory lists is named the same way; the box says whether there is one.
    assert (await api.post("/v1/browsers", json={"egress": "eu-west-1"}, headers=bearer)).status == 201
    assert pool.calls[-1] == ("open", None, "eu-west-1")
    for not_a_name in ("Tor Exit", "", 7, "../proxy"):
        refused = await api.post("/v1/browsers", json={"egress": not_a_name}, headers=bearer)
        assert refused.status == 400 and (await refused.json())["next"] == "stealthbox proxies"
    both = {"egress": "proxy", "site": "example.com"}
    assert (await api.post("/v1/browsers", json=both, headers=bearer)).status == 400


async def test_a_way_out_the_box_refuses_is_the_callers_400_not_a_box_fault(api, bearer, pool, monkeypatch):
    def refused(site, egress=None):
        raise BoxError("egress=proxy, but no proxy is configured", status=400)
    monkeypatch.setattr(pool, "open", refused)
    response = await api.post("/v1/browsers", json={"egress": "proxy"}, headers=bearer)
    assert response.status == 400 and "no proxy is configured" in (await response.json())["error"]
    assert (await response.json())["next"] == "stealthbox proxies"


async def test_the_proxies_are_listed_for_a_bot_and_for_the_console(api, bearer, device, pool, monkeypatch):
    assert await (await api.get("/v1/proxies", headers=bearer)).json() == {"proxies": []}
    pool.listed_proxies = [{"egress": "proxy", "place": None, "country": None},
                           {"egress": "tokyo", "place": "Tokyo", "country": "JP"}]
    assert await (await api.get("/v1/proxies", headers=bearer)).json() == {"proxies": pool.listed_proxies}
    assert await (await api.get("/v1/proxies", headers=device)).json() == {"proxies": pool.listed_proxies}

    def unreachable():
        raise BoxError("the proxy directory at http://relay/proxies could not be asked", status=502)
    monkeypatch.setattr(pool, "proxies", unreachable)
    failed = await api.get("/v1/proxies", headers=bearer)
    assert failed.status == 502 and "could not be asked" in (await failed.json())["error"]


async def test_when_none_may_open_it_is_503_and_says_what_to_run(api, bearer, pool):
    pool.full = "all 3 browsers are in use: close a browser you opened yourself"
    response = await api.post("/v1/browsers", headers=bearer)
    assert response.status == 503
    assert await response.json() == {"error": "all 3 browsers are in use: close a browser you opened yourself",
                                     "next": "stealthbox close <your browser's id>"}


async def test_a_browser_still_closing_after_the_wait_is_not_said_closed(api, bearer, pool, monkeypatch):
    browser = pool.add_browser()

    def still_closing(key):
        raise BoxError(f"browser {key} is still closing; ask again in a moment")
    monkeypatch.setattr(pool, "close_browser", still_closing)
    response = await api.post(f"/v1/browsers/{browser}/close", headers=bearer)
    assert response.status == 504
    assert await response.json() == {"error": f"browser {browser} is still closing; ask again in a moment",
                                     "next": f"stealthbox close {browser}"}


async def test_the_list_is_newest_first_and_one_reads_alone(api, device, pool):
    older = pool.add_browser(url="https://example.com/", title="Example", opened=1_700_000_000.0)
    newer = pool.add_browser(opened=1_700_000_100.0)
    listed = (await (await api.get("/v1/browsers", headers=device)).json())["browsers"]
    assert [browser["id"] for browser in listed] == [newer, older]
    one = await (await api.get(f"/v1/browsers/{older}", headers=device)).json()
    assert one == {"id": older, "opened": 1_700_000_000.0, "url": "https://example.com/", "title": "Example",
                   "held": False, "helping": None, "egress": "direct"}


@pytest.mark.parametrize("name", ["b_" + "0" * 22, "nothing-here", "b_short"])
async def test_a_browser_that_is_not_open_is_a_json_404(api, bearer, device, name):
    for method, path, headers in (("GET", f"/v1/browsers/{name}", device), ("POST", f"/v1/browsers/{name}/close", bearer),
                                  ("POST", f"/v1/browsers/{name}/take", device),
                                  ("POST", f"/v1/browsers/{name}/give", device),
                                  ("GET", f"/v1/browsers/{name}/shot", device)):
        response = await api.request(method, path, headers=headers)
        assert response.status == 404, path
        assert await response.json() == {"error": f"no browser {name} is open", "next": "stealthbox browsers"}


async def test_a_bot_closes_its_browser(api, bearer, device, pool):
    browser = pool.add_browser()
    response = await api.post(f"/v1/browsers/{browser}/close", headers=bearer)
    assert response.status == 200 and await response.json() == {"closed": True}
    assert (await api.get(f"/v1/browsers/{browser}", headers=device)).status == 404


async def test_the_owner_closes_in_the_console_only_a_browser_they_have_taken_over(api, device, pool):
    browser = pool.add_browser()
    refused = await api.post(f"/v1/browsers/{browser}/close", headers=device)
    assert refused.status == 409
    assert await refused.json() == {"error": "take the browser over before closing it", "next": None}
    assert browser in pool.browsers
    await api.post(f"/v1/browsers/{browser}/take", headers=device)
    closed = await api.post(f"/v1/browsers/{browser}/close", headers=device)
    assert closed.status == 200 and browser not in pool.browsers


async def test_the_owner_opens_a_browser_in_the_console_taken_over_and_at_google(api, device, pool):
    before = await changes(api, device)
    response = await api.post("/v1/console/browsers", headers=device)
    assert response.status == 201
    browser = await response.json()
    key = browser["id"]
    assert pool.calls == [("open", None), ("take", key), ("go", key, "https://www.google.com/")]
    # No CDP address: that is a bot's, and only the token gets one.
    assert browser == {"id": key, "opened": pool.browsers[key].opened, "url": "https://www.google.com/", "title": "",
                       "held": True, "helping": None, "egress": "direct"}
    assert await changes(api, device) > before


@pytest.mark.parametrize("typed, address", [
    ("example.com", "https://example.com"),
    ("  Example.com/sign-in?next=/a  ", "https://Example.com/sign-in?next=/a"),
    ("http://example.com/", "http://example.com/"),
    ("HTTPS://example.com/", "HTTPS://example.com/"),
    ("localhost:8000/x.html", "https://localhost:8000/x.html"),
    ("", "https://www.google.com/"),
    ("   ", "https://www.google.com/"),
    ("weather", "https://www.google.com/search?q=weather"),
    ("coffee makers under $50", "https://www.google.com/search?q=coffee+makers+under+%2450"),
    ("javascript:alert(1)", "https://www.google.com/search?q=javascript%3Aalert%281%29"),
    ("javascript:alert(document.domain)", "https://www.google.com/search?q=javascript%3Aalert%28document.domain%29"),
    ("localhost:8000", "https://localhost:8000"),
    ("web.archive.org/web/https://example.com/", "https://web.archive.org/web/https://example.com/"),
    ("example.com/go?to=http://other.example/", "https://example.com/go?to=http://other.example/"),
])
async def test_what_the_owner_types_is_an_address_or_a_search(api, device, pool, typed, address):
    response = await api.post("/v1/console/browsers", json={"address": typed}, headers=device)
    assert response.status == 201 and pool.calls[-1][2] == address


@pytest.mark.parametrize("typed", ["file:///etc/passwd", "chrome://settings", "https://", "https://example.com:port/", 7, "x" * 2001])
async def test_an_address_that_is_not_the_webs_opens_no_browser(api, device, pool, typed):
    response = await api.post("/v1/console/browsers", json={"address": typed}, headers=device)
    assert response.status == 400 and pool.calls == []


async def test_the_owner_names_the_way_out_for_their_browser(api, device, pool, monkeypatch):
    response = await api.post("/v1/console/browsers", json={"egress": "ap-southeast-1"}, headers=device)
    assert response.status == 201 and pool.calls[0] == ("open", None, "ap-southeast-1")
    assert (await api.post("/v1/console/browsers", json={"egress": "Not A Name"}, headers=device)).status == 400
    pool.full = "memory is short"
    full = await api.post("/v1/console/browsers", headers=device)
    assert full.status == 503 and await full.json() == {"error": "memory is short", "next": None}


async def test_a_browser_that_opened_but_did_not_go_to_the_address_says_so_and_stays_the_owners(api, device, pool,
                                                                                                monkeypatch):
    def stuck(key, url):
        raise BoxError("a browser command through the box failed: TimeoutError")
    monkeypatch.setattr(pool, "go", stuck)
    response = await api.post("/v1/console/browsers", json={"address": "example.com"}, headers=device)
    assert response.status == 502
    assert "opened but did not go to https://example.com" in (await response.json())["error"]
    [browser] = (await (await api.get("/v1/browsers", headers=device)).json())["browsers"]
    assert browser["held"], "open and the owner's, to use or close"


async def test_a_browser_shows_the_task_helping_in_it(api, bearer, device, pool, store):
    browser = pool.add_browser()
    await api.put("/v1/tasks/task-one", json={"message": "Tick the box", "browser": browser}, headers=bearer)
    assert (await (await api.get(f"/v1/browsers/{browser}", headers=device)).json())["helping"] == "task-one"
    pool.started("task-one")
    pool.ask("task-one", "Which size?")
    assert (await (await api.get(f"/v1/browsers/{browser}", headers=device)).json())["helping"] == "task-one"
    await api.post("/v1/tasks/task-one/messages", json={"id": "answer-1", "text": "Medium"}, headers=bearer)
    pool.started("task-one")
    pool.finish("task-one", "Ticked.")
    assert (await (await api.get(f"/v1/browsers/{browser}", headers=device)).json())["helping"] is None


async def test_taking_over_holds_the_browser_and_pauses_its_help_run_until_handed_back(api, bearer, device, pool,
                                                                                      store):
    browser = pool.add_browser()
    await api.put("/v1/tasks/task-one", json={"message": "Tick the box", "browser": browser}, headers=bearer)
    pool.started("task-one")
    taken = await api.post(f"/v1/browsers/{browser}/take", headers=device)
    assert taken.status == 200 and (await taken.json())["held"] is True
    assert store.state("task-one").paused
    given = await api.post(f"/v1/browsers/{browser}/give", headers=device)
    assert given.status == 200 and (await given.json())["held"] is False
    assert not store.state("task-one").paused
    assert [entry["kind"] for entry in store.entries("task-one")][-2:] == ["paused", "resumed"]


async def test_the_shot_is_the_screen_as_a_jpeg(api, device, pool):
    browser = pool.add_browser()
    pool.browsers[browser].shot = jpeg((10, 120, 200))
    response = await api.get(f"/v1/browsers/{browser}/shot", headers=device)
    assert response.status == 200 and response.content_type == "image/jpeg"
    assert await response.read() == pool.browsers[browser].shot


async def test_the_change_counter_follows_the_browsers(api, bearer, device, pool):
    before = await changes(api, device)
    browser = (await (await api.post("/v1/browsers", headers=bearer)).json())["id"]
    opened = await changes(api, device)
    assert opened > before
    pool.navigate(browser, "https://example.com/cart", "Cart")
    moved = await changes(api, device)
    assert moved > opened
    await api.post(f"/v1/browsers/{browser}/take", headers=device)
    taken = await changes(api, device)
    assert taken > moved
    await api.post(f"/v1/browsers/{browser}/give", headers=device)
    given = await changes(api, device)
    assert given > taken
    await api.post(f"/v1/browsers/{browser}/close", headers=bearer)
    assert await changes(api, device) > given


async def test_a_help_run_in_a_browser_held_by_the_owner_is_still_accepted(api, bearer, device, pool, store):
    """The bot may ask while the owner holds its browser; the run starts held (the real pool
    pauses it) and carries on once handed back."""
    browser = pool.add_browser()
    await api.post(f"/v1/browsers/{browser}/take", headers=device)
    response = await api.put("/v1/tasks/task-one", json={"message": "Tick the box", "browser": browser},
                             headers=bearer)
    assert response.status == 201 and pool.runs("task-one") == [2]
    assert store.entries("task-one")[0]["from"] == CALLER
