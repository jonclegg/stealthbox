"""What is open, for the console: the main browser's tabs and the tasks with a browser of their
own; bringing a tab to the front; and the main browser's live view."""

from __future__ import annotations

import asyncio
import time

import aiohttp

from tests.api.test_task_routes import put
from tests.api.test_viewer import echo_server, gone_socket, sockets  # noqa: F401 (fixtures)

TABS = [{"id": "AAAA0001", "url": "https://chatgpt.com/", "title": "ChatGPT"},
        {"id": "BBBB0002", "url": "https://www.shop.example/search?q=coffee", "title": "Coffee makers"}]


async def test_the_listing_has_the_tabs_and_the_tasks_with_a_browser(api, bearer, device, pool):
    pool.listed_tabs = [dict(tab) for tab in TABS]
    await put(api, bearer)
    pool.browsers = ["task-one"]
    answer = await (await api.get("/v1/open", headers=device)).json()
    assert answer["tabs"] == TABS
    assert [task["id"] for task in answer["tasks"]] == ["task-one"]
    assert answer["tasks"][0].keys() == {"id", "site", "state", "message"}
    assert answer["version"]


async def test_a_closed_task_is_not_listed(api, bearer, device, pool):
    await put(api, bearer)
    pool.browsers = ["task-one"]
    pool.started("task-one")
    pool.finish("task-one", "The price is $5")
    assert (await api.post("/v1/tasks/task-one/close", headers=device)).status == 200
    assert (await (await api.get("/v1/open", headers=device)).json())["tasks"] == []


async def test_a_wait_ends_when_something_changes(api, device, pool, config):
    pool.listed_tabs = [dict(TABS[0])]
    first = await (await api.get("/v1/open", headers=device)).json()

    async def open_a_tab():
        await asyncio.sleep(0.1)
        pool.listed_tabs.append(dict(TABS[1]))

    started = time.monotonic()
    change = asyncio.ensure_future(open_a_tab())
    answer = await (await api.get(f"/v1/open?seen={first['version']}&wait=10", headers=device)).json()
    await change
    assert answer["tabs"] == TABS and answer["version"] != first["version"]
    # It answered on the change, not at the end of the wait (at most longest_wait_seconds).
    assert time.monotonic() - started < config.longest_wait_seconds


async def test_a_wait_with_nothing_changing_returns_the_same_version_at_its_end(api, device, pool, config):
    pool.listed_tabs = [dict(TABS[0])]
    first = await (await api.get("/v1/open", headers=device)).json()
    started = time.monotonic()
    answer = await (await api.get(f"/v1/open?seen={first['version']}&wait=10", headers=device)).json()
    assert answer["version"] == first["version"]
    assert time.monotonic() - started >= config.longest_wait_seconds - 0.05


async def test_the_box_not_answering_is_a_503_that_says_what_to_run(api, device, pool, monkeypatch):
    from stealthbox.pool.box import BoxError

    def unreachable():
        raise BoxError("connection refused")
    monkeypatch.setattr(pool, "open_tabs", unreachable)
    response = await api.get("/v1/open", headers=device)
    assert response.status == 503
    assert (await response.json())["next"] == "stealthbox status"


async def test_bringing_a_tab_to_the_front(api, device, pool):
    pool.listed_tabs = [dict(tab) for tab in TABS]
    response = await api.post("/v1/open/tabs/BBBB0002/front", headers=device)
    assert response.status == 200
    assert ("show_tab", "BBBB0002") in pool.calls
    missing = await api.post("/v1/open/tabs/CCCC0003/front", headers=device)
    assert missing.status == 404
    assert ("show_tab", "CCCC0003") not in pool.calls


async def test_the_main_view_bridges_to_the_main_browsers_screen(api, device, pool, echo_server):  # noqa: F811
    pool.main_socket = echo_server.path
    async with api.ws_connect("/viewer/main", headers=device, protocols=("binary",)) as socket:
        greeting = await socket.receive(timeout=2)
        assert greeting.type == aiohttp.WSMsgType.BINARY and greeting.data == b"RFB 003.008\n"
        await socket.send_bytes(b"hello")
        assert (await socket.receive(timeout=2)).data == b"hello"
    # The main browser is the box's: a view of it counts no watcher and opens nothing.
    assert not any(call[0] in ("viewer", "viewer_closed") for call in pool.calls)


async def test_the_main_view_probe_says_why_it_cannot_connect(api, device, pool, echo_server, sockets):  # noqa: F811
    pool.main_socket = None
    assert (await api.get("/viewer/main", headers=device)).status == 503
    pool.main_socket = await gone_socket(sockets)
    assert (await api.get("/viewer/main", headers=device)).status == 502
    pool.main_socket = echo_server.path
    answer = await api.get("/viewer/main", headers=device)
    assert answer.status == 200 and await answer.json() == {"browser_open": True}


async def test_a_tab_is_not_brought_forward_while_a_task_works_in_another(api, bearer, device, pool):
    """A task in a caller's tab types into the tab in front: fronting another would move its typing."""
    pool.listed_tabs = [dict(tab) for tab in TABS]
    pool.tabs.add("AAAA0001")
    response = await api.put("/v1/tasks/in-tab-one", headers=bearer, json={"message": "Get past the check", "tab": "AAAA0001"})
    assert response.status == 201
    refused = await api.post("/v1/open/tabs/BBBB0002/front", headers=device)
    assert refused.status == 409 and "in-tab-one" in (await refused.json())["error"]
    assert ("show_tab", "BBBB0002") not in pool.calls
    # Its own tab may come forward: that is where it works.
    assert (await api.post("/v1/open/tabs/AAAA0001/front", headers=device)).status == 200
