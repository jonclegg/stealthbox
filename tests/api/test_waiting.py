"""Long waits, the change counter, and what a restart leaves visible."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest
from aiohttp.test_utils import TestServer

from stealthbox.api.app import create_app
from stealthbox.api.context import CONTEXT
from stealthbox.tasks.log import CALLER
from stealthbox.tasks.store import TaskStore
from tests.api.conftest import PASSWORD
from tests.api.test_task_routes import opened
from tests.support.fake_pool import browser_for


async def start_task(api, bearer, pool, task_id="task-one"):
    await api.put(f"/v1/tasks/{task_id}", json={"message": "Find the price", "browser": opened(api, task_id)},
                  headers=bearer)


async def timed(call):
    started = time.monotonic()
    response = await call
    return response, time.monotonic() - started


async def test_a_wait_returns_at_once_when_there_is_already_news(api, bearer, device, pool):
    await start_task(api, bearer, pool)
    _, seconds = await timed(api.get("/v1/tasks/task-one?after=1&wait=25", headers=device))
    assert seconds < 0.2


async def test_a_wait_returns_early_when_news_arrives(api, bearer, device, pool):
    await start_task(api, bearer, pool)
    waiting = asyncio.create_task(timed(api.get("/v1/tasks/task-one?after=2&wait=25", headers=device)))
    await asyncio.sleep(0.1)
    pool.started("task-one")
    response, seconds = await waiting
    body = await response.json()
    assert [entry["kind"] for entry in body["entries"]] == ["started"]
    assert body["seq"] == 3 and 0.05 < seconds < 0.3


async def test_a_wait_for_steps_returns_as_soon_as_a_step_is_on_disk(api, bearer, device, pool, store):
    """The console's line of what the run is doing now follows each step, not each entry."""
    await start_task(api, bearer, pool)
    pool.started("task-one")
    waiting = asyncio.create_task(timed(api.get("/v1/tasks/task-one?after=3&steps_after=0&wait=25", headers=device)))
    await asyncio.sleep(0.1)
    store.step_recorded("task-one")
    response, seconds = await waiting
    body = await response.json()
    assert body["entries"] == [] and body["seq"] == 3 and body["steps"] == 1 and 0.05 < seconds < 0.3
    # Without steps_after a step is no news.
    _, seconds = await timed(api.get("/v1/tasks/task-one?after=3&wait=25", headers=device))
    assert seconds >= 0.3


async def test_steps_after_must_be_a_whole_number(api, bearer, device, pool):
    await start_task(api, bearer, pool)
    response = await api.get("/v1/tasks/task-one?steps_after=two", headers=device)
    assert response.status == 400 and (await response.json())["error"] == "steps_after must be a number"


async def test_a_wait_with_no_news_ends_at_the_cap_not_at_what_was_asked(api, bearer, device, pool, config):
    await start_task(api, bearer, pool)
    response, seconds = await timed(api.get("/v1/tasks/task-one?after=2&wait=1000", headers=device))
    body = await response.json()
    assert body["entries"] == [] and body["seq"] == 2
    assert config.longest_wait_seconds - 0.05 <= seconds < config.longest_wait_seconds + 0.4


async def test_no_wait_asked_means_no_waiting(api, bearer, device, pool):
    await start_task(api, bearer, pool)
    _, seconds = await timed(api.get("/v1/tasks/task-one?after=2", headers=device))
    assert seconds < 0.2


async def test_the_event_loop_is_free_while_requests_wait(api, bearer, device, pool):
    await start_task(api, bearer, pool)
    waiting = asyncio.create_task(api.get("/v1/tasks/task-one?after=2&wait=25", headers=device))
    await asyncio.sleep(0.05)
    _, seconds = await timed(api.get("/v1/health"))
    assert seconds < 0.1
    await waiting


async def test_many_requests_can_wait_at_once_and_all_hear_the_news(api, bearer, device, pool):
    await start_task(api, bearer, pool)
    waiters = [asyncio.create_task(timed(api.get("/v1/tasks/task-one?after=2&wait=25", headers=device)))
               for _ in range(60)]
    await asyncio.sleep(0.15)
    pool.started("task-one")
    for response, seconds in await asyncio.gather(*waiters):
        assert [entry["kind"] for entry in (await response.json())["entries"]] == ["started"]
        assert seconds < 0.35


async def test_a_wait_on_a_task_that_does_not_exist_is_404_at_once(api, device):
    response, seconds = await timed(api.get("/v1/tasks/nothing-here?after=0&wait=25", headers=device))
    assert response.status == 404 and seconds < 0.2


async def test_bad_after_and_wait_are_400(api, bearer, device, pool):
    await start_task(api, bearer, pool)
    for query in ("after=abc", "after=-1", "wait=soon", "wait=-2", "wait=nan", "after=1.5"):
        response = await api.get(f"/v1/tasks/task-one?{query}", headers=device)
        assert response.status == 400, query


# The change counter

async def test_changes_returns_the_counter_and_moves_with_every_task_change(api, bearer, device, pool):
    first = (await (await api.get("/v1/changes", headers=device)).json())["changes"]
    await start_task(api, bearer, pool)
    second = (await (await api.get("/v1/changes", headers=device)).json())["changes"]
    assert second > first


async def test_changes_waits_for_the_next_change(api, bearer, device, pool):
    await start_task(api, bearer, pool)
    now = (await (await api.get("/v1/changes", headers=device)).json())["changes"]
    waiting = asyncio.create_task(timed(api.get(f"/v1/changes?after={now}&wait=25", headers=device)))
    await asyncio.sleep(0.1)
    pool.started("task-one")
    response, seconds = await waiting
    assert (await response.json())["changes"] == now + 1 and seconds < 0.3


async def test_changes_with_nothing_new_returns_the_same_counter_at_the_cap(api, bearer, device, pool, config):
    await start_task(api, bearer, pool)
    now = (await (await api.get("/v1/changes", headers=device)).json())["changes"]
    response, seconds = await timed(api.get(f"/v1/changes?after={now}&wait=25", headers=device))
    assert (await response.json())["changes"] == now
    assert config.longest_wait_seconds - 0.05 <= seconds < config.longest_wait_seconds + 0.4


# Restarts

async def test_a_restart_ends_the_run_it_cut_off_and_keeps_open_questions(
        config, data, store, pool, share, smoke, key_checks, agents_document, clock, aiohttp_client):
    first = TaskStore(data, clock=clock)
    first.create("task-run", "Working when it stopped", "caller", browser=browser_for("task-run"))
    first.started("task-run", 2, None)
    first.create("task-ask", "Needs the user", "caller", browser=browser_for("task-ask"))
    first.started("task-ask", 2, None)
    first.question("task-ask", 2, CALLER, "Sign in, please.", "http://127.0.0.1:8423/console#task-ask", 0.0, None)
    first.create("task-queued", "Never started", "caller", browser=browser_for("task-queued"))

    restarted = TaskStore(data, clock=clock)
    assert sorted(restarted.recover()) == ["task-queued", "task-run"]
    app = create_app(config, data, restarted, pool, share, smoke, validate_key=key_checks,
                     clock=clock)
    api = await aiohttp_client(TestServer(app))
    headers = {"Authorization": f"Bearer {data.api_token.read_text().strip()}"}

    for task_id in ("task-run", "task-queued"):
        task = await (await api.get(f"/v1/tasks/{task_id}", headers=headers)).json()
        assert task["state"] == "stopped"
        assert task["result"]["outcome"] == "failed" and task["result"]["why"] == "interrupted"
        assert task["entries"][-1]["from"] == "system"
    asking = await (await api.get("/v1/tasks/task-ask", headers=headers)).json()
    assert asking["state"] == "waiting" and asking["waiting"]["text"] == "Sign in, please."
    assert [task["id"] for task in (await (await api.get("/v1/tasks", headers=headers)).json())["tasks"]]
    assert pool.calls == []        # nothing restarts by itself


# Nothing that can block runs on the event loop

def hold_the_store(store, seconds: float) -> threading.Thread:
    """Holds the store's lock, as a pool worker writing an entry does while the disk syncs."""
    taken = threading.Event()

    def hold():
        with store.changed:
            taken.set()
            time.sleep(seconds)
    thread = threading.Thread(target=hold)
    thread.start()
    taken.wait()
    return thread


@pytest.mark.parametrize("request_made", [
    lambda api, bearer, device: api.put("/v1/tasks/task-two", json={"message": "Find the hours",
                                                                     "browser": opened(api, "task-two")}, headers=bearer),
    lambda api, bearer, device: api.get("/v1/tasks/task-one", headers=device),
    lambda api, bearer, device: api.get("/v1/tasks", headers=device),
    lambda api, bearer, device: api.post("/v1/tasks/task-one/stop", headers=device),
    lambda api, bearer, device: api.get("/v1/browsers", headers=device),
])
async def test_the_event_loop_is_free_while_the_task_store_is_busy(api, bearer, device, pool, store, request_made):
    await start_task(api, bearer, pool)
    opened(api, "task-two")       # here: opening a fake browser takes the store's lock
    holder = hold_the_store(store, 0.6)
    started = time.monotonic()
    slow = asyncio.create_task(request_made(api, bearer, device))
    await asyncio.sleep(0.1)   # its handler is running: blocked on the loop, this sleep ends late
    await api.get("/v1/health")
    assert time.monotonic() - started < 0.4, "the event loop waited on the store"
    await slow
    holder.join()


async def test_the_event_loop_is_free_while_a_password_is_hashed(api, bearer, device, monkeypatch):
    context = api.app[CONTEXT]
    real = context.password.set

    def slow_set(password):
        time.sleep(0.6)
        real(password)

    monkeypatch.setattr(context.password, "set", slow_set)
    started = time.monotonic()
    changing = asyncio.create_task(api.post("/v1/password", headers=device, json={
        "current": PASSWORD, "password": "another long passphrase", "again": "another long passphrase"}))
    await asyncio.sleep(0.2)   # the current password is checked first, off the loop already
    await api.get("/v1/health")
    assert time.monotonic() - started < 0.6, "the event loop waited on the hash"
    assert (await changing).status == 200


async def test_browsers_opening_never_hold_up_sign_in(api, bearer, device, pool, monkeypatch):
    """Opening a browser can take minutes; signing in, the status and the key check share the
    default threads and must not queue behind browsers opening."""
    release = threading.Event()
    real = pool.open

    def opening(site):
        release.wait(10)
        return real(site)

    monkeypatch.setattr(pool, "open", opening)
    opens = [asyncio.create_task(api.post("/v1/browsers", headers=bearer)) for _ in range(40)]
    await asyncio.sleep(0.3)
    response, seconds = await timed(api.post("/console/sign-in", data={"password": PASSWORD}, allow_redirects=False))
    release.set()
    assert response.status == 303 and seconds < 1.0
    await asyncio.gather(*opens, return_exceptions=True)
