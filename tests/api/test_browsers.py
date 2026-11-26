"""Bots' browsers over HTTP, with the fake pool: open, list, read, close, hand over to the owner, take
back, a preview, and the change counter that follows them."""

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
                                  ("POST", f"/v1/browsers/{name}/hand-over", bearer),
                                  ("POST", f"/v1/browsers/{name}/take-back", bearer),
                                  ("GET", f"/v1/browsers/{name}/shot", device)):
        response = await api.request(method, path, headers=headers)
        assert response.status == 404, path
        assert await response.json() == {"error": f"no browser {name} is open", "next": "stealthbox browsers"}


async def test_a_bot_closes_its_browser(api, bearer, device, pool):
    browser = pool.add_browser()
    response = await api.post(f"/v1/browsers/{browser}/close", headers=bearer)
    assert response.status == 200 and await response.json() == {"closed": True}
    assert (await api.get(f"/v1/browsers/{browser}", headers=device)).status == 404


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


async def test_the_bot_hands_its_browser_over_and_takes_it_back(api, bearer, device, pool, store):
    """Handed over, a help run working in it is paused; taken back, it goes on. The hand-over
    answers the browser with the console link the bot sends its owner."""
    browser = pool.add_browser()
    await api.put("/v1/tasks/task-one", json={"message": "Tick the box", "browser": browser}, headers=bearer)
    pool.started("task-one")
    handed_over = await api.post(f"/v1/browsers/{browser}/hand-over", headers=bearer)
    view = await (await api.get(f"/v1/browsers/{browser}", headers=device)).json()
    assert handed_over.status == 200 and view["held"] is True
    assert await handed_over.json() == {**view, "console_url": f"http://127.0.0.1:8423/console#{browser}"}
    assert store.state("task-one").paused
    taken_back = await api.post(f"/v1/browsers/{browser}/take-back", headers=bearer)
    assert taken_back.status == 200 and await taken_back.json() == {**view, "held": False}
    assert not store.state("task-one").paused
    assert [entry["kind"] for entry in store.entries("task-one")][-2:] == ["paused", "resumed"]


async def test_handing_over_again_and_taking_back_what_is_not_handed_over_answer_the_same(api, bearer, pool):
    browser = pool.add_browser()
    untouched = await api.post(f"/v1/browsers/{browser}/take-back", headers=bearer)
    assert untouched.status == 200 and (await untouched.json())["held"] is False
    first = await (await api.post(f"/v1/browsers/{browser}/hand-over", headers=bearer)).json()
    again = await api.post(f"/v1/browsers/{browser}/hand-over", headers=bearer)
    assert again.status == 200 and await again.json() == first and first["held"] is True


async def test_the_hand_over_link_goes_through_the_share_while_shared(api, bearer, pool, password_set):
    browser = pool.add_browser()
    shared = (await (await api.post("/v1/share", headers=bearer)).json())["url"]
    handed_over = await (await api.post(f"/v1/browsers/{browser}/hand-over", headers=bearer)).json()
    assert handed_over["console_url"] == f"{shared}/console#{browser}"


@pytest.mark.parametrize("route", ["hand-over", "take-back"])
async def test_the_console_cannot_change_who_has_a_browser(api, device, pool, route):
    """The owner cannot take a browser its bot has not handed over, nor give one back."""
    browser = pool.add_browser()
    response = await api.post(f"/v1/browsers/{browser}/{route}", headers=device)
    assert response.status == 403 and pool.browsers[browser].held is False
    assert await response.json() == {"error": "this needs the API token; the console cannot do it", "next": None}
    for gone in ("take", "give"):
        assert (await api.post(f"/v1/browsers/{browser}/{gone}", headers=device)).status == 404


@pytest.mark.parametrize("route, call, error", [
    ("hand-over", "hand_over", "the box did not hand the browser over: the box did not answer"),
    ("take-back", "take_back", "the box did not take the browser back: the box did not answer")])
async def test_a_box_that_does_not_change_the_hold_is_502_and_says_what_to_run(api, bearer, pool, monkeypatch, route,
                                                                              call, error):
    browser = pool.add_browser()

    def fails(key):
        raise BoxError("the box did not answer")
    monkeypatch.setattr(pool, call, fails)
    response = await api.post(f"/v1/browsers/{browser}/{route}", headers=bearer)
    assert response.status == 502
    assert await response.json() == {"error": error, "next": f"stealthbox {route} {browser}"}


async def test_a_question_for_the_owner_hands_the_browser_over_and_its_answer_takes_it_back(api, bearer, device,
                                                                                           pool):
    """The bot runs no hand-over or take-back on this path: asking and answering do it."""
    browser = pool.add_browser()
    await api.put("/v1/tasks/task-one", json={"message": "Tick the box", "browser": browser}, headers=bearer)
    pool.started("task-one")
    pool.ask("task-one", "Sign in, please.", url=f"http://127.0.0.1:8423/console#{browser}")
    assert (await (await api.get(f"/v1/browsers/{browser}", headers=device)).json())["held"] is True
    answered = await api.post("/v1/tasks/task-one/messages", json={"id": "answer-1", "text": "done, carry on"},
                              headers=bearer)
    assert answered.status == 201 and (await answered.json())["paused"] is False
    assert (await (await api.get(f"/v1/browsers/{browser}", headers=device)).json())["held"] is False


async def test_a_task_says_whether_its_browser_is_handed_over_now(api, bearer, device, pool):
    """The question's `url` says the owner must act; only `browser_held` says the bot has not taken it back since."""
    browser = pool.add_browser()
    await api.put("/v1/tasks/task-one", json={"message": "Tick the box", "browser": browser}, headers=bearer)
    pool.started("task-one")
    pool.ask("task-one", "Sign in, please.", url=f"http://127.0.0.1:8423/console#{browser}")

    async def held() -> list[bool]:
        one = await (await api.get("/v1/tasks/task-one", headers=bearer)).json()
        listed = (await (await api.get("/v1/tasks", headers=device)).json())["tasks"]
        return [one["browser_held"], listed[0]["browser_held"]]
    assert await held() == [True, True]
    await api.post(f"/v1/browsers/{browser}/take-back", headers=bearer)
    assert await held() == [False, False]
    await api.post(f"/v1/browsers/{browser}/close", headers=bearer)
    assert await held() == [False, False]


@pytest.mark.parametrize("route", ["stop", "close"])
async def test_stopping_or_closing_a_task_that_waits_on_the_owner_ends_the_hand_over(api, bearer, device, pool,
                                                                                    route):
    """The answer that would have taken the browser back never comes."""
    browser = pool.add_browser()
    await api.put("/v1/tasks/task-one", json={"message": "Tick the box", "browser": browser}, headers=bearer)
    pool.started("task-one")
    pool.ask("task-one", "Sign in, please.", url=f"http://127.0.0.1:8423/console#{browser}")
    response = await api.post(f"/v1/tasks/task-one/{route}", headers=bearer)
    assert response.status == 200 and (await response.json())["result"]["outcome"] == "cancelled"
    assert (await (await api.get(f"/v1/browsers/{browser}", headers=device)).json())["held"] is False
    assert pool.calls[-2:] == [(route, "task-one"), ("take_back", browser)]


@pytest.mark.parametrize("route", ["stop", "close"])
async def test_stopping_or_closing_any_other_task_leaves_a_browser_its_bot_handed_over(api, bearer, device, pool,
                                                                                      route):
    """Only the hand-over a question made ends with the question; the bot's own is the bot's to end."""
    browser = pool.add_browser()
    await api.put("/v1/tasks/task-one", json={"message": "Tick the box", "browser": browser}, headers=bearer)
    pool.started("task-one")
    pool.ask("task-one", "Which size?")
    await api.post(f"/v1/browsers/{browser}/hand-over", headers=bearer)
    assert (await api.post(f"/v1/tasks/task-one/{route}", headers=bearer)).status == 200
    assert (await (await api.get(f"/v1/browsers/{browser}", headers=device)).json())["held"] is True
    assert ("take_back", browser) not in pool.calls


async def test_a_stop_whose_browser_the_box_will_not_give_back_is_502_and_says_what_to_run(api, bearer, pool,
                                                                                          monkeypatch):
    browser = pool.add_browser()
    await api.put("/v1/tasks/task-one", json={"message": "Tick the box", "browser": browser}, headers=bearer)
    pool.started("task-one")
    pool.ask("task-one", "Sign in, please.", url=f"http://127.0.0.1:8423/console#{browser}")

    def fails(key):
        raise BoxError("the box did not answer")
    monkeypatch.setattr(pool, "take_back", fails)
    response = await api.post("/v1/tasks/task-one/stop", headers=bearer)
    assert response.status == 502 and await response.json() == {
        "error": f"the task is stopped, but the box did not take browser {browser} back from the owner: the box did "
                 f"not answer", "next": f"stealthbox take-back {browser}"}


async def test_closing_a_task_whose_handed_over_browser_has_closed_is_no_failure(api, bearer, pool):
    browser = pool.add_browser()
    await api.put("/v1/tasks/task-one", json={"message": "Tick the box", "browser": browser}, headers=bearer)
    pool.started("task-one")
    pool.ask("task-one", "Sign in, please.", url=f"http://127.0.0.1:8423/console#{browser}")
    await api.post(f"/v1/browsers/{browser}/close", headers=bearer)
    response = await api.post("/v1/tasks/task-one/close", headers=bearer)
    assert response.status == 200 and (await response.json())["closed"] is True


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
    await api.post(f"/v1/browsers/{browser}/hand-over", headers=bearer)
    handed_over = await changes(api, device)
    assert handed_over > moved
    await api.post(f"/v1/browsers/{browser}/take-back", headers=bearer)
    taken_back = await changes(api, device)
    assert taken_back > handed_over
    await api.post(f"/v1/browsers/{browser}/close", headers=bearer)
    assert await changes(api, device) > taken_back


async def test_a_help_run_in_a_browser_held_by_the_owner_is_still_accepted(api, bearer, device, pool, store):
    """The bot may ask while the owner has its browser; the run starts held (the real pool
    pauses it) and carries on once the bot takes it back."""
    browser = pool.add_browser()
    await api.post(f"/v1/browsers/{browser}/hand-over", headers=bearer)
    response = await api.put("/v1/tasks/task-one", json={"message": "Tick the box", "browser": browser},
                             headers=bearer)
    assert response.status == 201 and pool.runs("task-one") == [2]
    assert store.entries("task-one")[0]["from"] == CALLER
