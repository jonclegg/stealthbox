"""What is open, for the console: the main browser's tabs (the browser callers drive over
CDP) and the tasks with a browser of their own. The console shows one of them live and the
person uses it directly."""

from __future__ import annotations

import asyncio
import hashlib
import json

from aiohttp import web

from stealthbox.api.context import Context
from stealthbox.api.http import ApiError, context_of, number_query, reply
from stealthbox.pool.box import BoxError
from stealthbox.tasks.log import WAITING, WORKING


def box_unreachable(error: BoxError) -> ApiError:
    return ApiError(503, f"the main browser could not be asked for its tabs: {error}", "stealthbox status")


def listing(context: Context) -> dict:
    """{"tabs", "tasks", "version"}: `version` changes whenever anything listed does, so a
    wait can end on a change without the console comparing lists."""
    try:
        tabs = context.pool.open_tabs()
    except BoxError as error:
        raise box_unreachable(error) from None
    tasks = []
    for task_id in context.pool.open_browsers():
        state = context.store.state(task_id)
        if not state.closed:
            tasks.append({"id": task_id, "site": state.site, "state": state.state, "message": state.message})
    body = {"tabs": tabs, "tasks": tasks}
    version = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]
    return {**body, "version": version}


async def get_open(request: web.Request) -> web.Response:
    """The listing; with `seen` (a version) and `wait`, held until it differs from that
    version or the wait is over. The box has no change feed for tabs, so the wait looks
    again every `open_check_seconds`."""
    context = context_of(request)
    seen = request.query.get("seen")
    seconds = min(number_query(request, "wait", 0), context.config.longest_wait_seconds)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    while True:
        # On the threads kept for waits: a slow box must not hold up sign-in or the status.
        current = await loop.run_in_executor(context.waiters, listing, context)
        left = deadline - loop.time()
        if current["version"] != seen or left <= 0:
            return reply(current)
        await asyncio.sleep(min(context.config.open_check_seconds, left))


async def show_tab(request: web.Request) -> web.Response:
    """Bring a tab of the main browser to the front, so the main browser's live view shows it."""
    context = context_of(request)
    tab = request.match_info["tab"]
    # A task in a caller's tab has the main browser: its input goes to the tab in front.
    for task_id, state, _ in await asyncio.to_thread(context.store.tasks):
        if state.tab is not None and state.state in (WORKING, WAITING) and state.tab != tab:
            raise ApiError(409, f"Stealthbox's task {task_id} is working in another tab of this browser; "
                                f"bringing this one to the front would move its typing here", None)
    try:
        tabs = await asyncio.to_thread(context.pool.open_tabs)
        if all(listed["id"] != tab for listed in tabs):
            raise ApiError(404, f"the main browser has no tab {tab} open", None)
        await asyncio.to_thread(context.pool.show_tab, tab)
    except BoxError as error:
        raise box_unreachable(error) from None
    return reply({"tab": tab})
