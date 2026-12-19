"""Bots' browsers: open, list, read, close, take over and hand back, and a preview of the screen.

Every pool call runs off the event loop: opening one takes seconds to minutes, closing
waits for its cookies to be copied back, and the rest asks the box."""

from __future__ import annotations

import asyncio

from aiohttp import web

from stealthbox.agent.types import SurfaceError
from stealthbox.api.context import Context
from stealthbox.api.http import ApiError, checked_site, context_of, read_object, reply
from stealthbox.pool.box import BoxError
from stealthbox.pool.types import NoSuchBrowser, PoolFull
from stealthbox.tasks.log import BROWSER_ID

# The ways out a bot may name: this computer's own IP, or the proxy STEALTHBOX_PROXY sets.
EGRESSES = ("direct", "proxy")


def browser_id(request: web.Request) -> str:
    key = request.match_info["id"]
    if not BROWSER_ID.match(key):
        raise NoSuchBrowser(key)
    return key


def with_addresses(context: Context, view: dict) -> dict:
    """The opened browser with where its bot reaches it: its CDP, and the box's input route."""
    base = f"http://127.0.0.1:{context.config.host_cdp_port}"
    return {**view, "cdp": f"{base}/sessions/{view['id']}", "input": f"{base}/input"}


async def open_browser(request: web.Request) -> web.Response:
    context = context_of(request)
    body = await read_object(request) if request.can_read_body else {}
    site = checked_site(body["site"]) if body.get("site") is not None else None
    egress = body.get("egress")
    if egress is not None and egress not in EGRESSES:
        raise ApiError(400, f"egress must be one of {', '.join(EGRESSES)}", None)
    if egress is not None and site is not None:
        raise ApiError(400, "pass egress or site, not both", None)
    try:
        view = await asyncio.get_running_loop().run_in_executor(context.opens, context.pool.open, site, egress)
    except PoolFull as error:
        raise ApiError(503, str(error), "stealthbox close <your browser's id>") from None
    except BoxError as error:
        if error.status == 400:
            # The box refused what was asked (the proxy, when none is set): the caller's to change.
            raise ApiError(400, str(error), None) from None
        raise ApiError(502, str(error), "stealthbox status") from None
    return reply(with_addresses(context, view), 201)


async def list_browsers(request: web.Request) -> web.Response:
    context = context_of(request)
    return reply({"browsers": await asyncio.to_thread(context.pool.views)})


async def get_browser(request: web.Request) -> web.Response:
    context = context_of(request)
    return reply(await asyncio.to_thread(context.pool.view, browser_id(request)))


async def close_browser(request: web.Request) -> web.Response:
    context = context_of(request)
    key = browser_id(request)
    try:
        await asyncio.to_thread(context.pool.close_browser, key)
    except BoxError as error:
        raise ApiError(504, str(error), f"stealthbox close {key}") from None
    return reply({"closed": True})


async def take_browser(request: web.Request) -> web.Response:
    context = context_of(request)
    key = browser_id(request)
    try:
        await asyncio.to_thread(context.pool.take, key)
    except BoxError as error:
        raise ApiError(502, f"the box did not take the browser over: {error}", None) from None
    return reply(await asyncio.to_thread(context.pool.view, key))


async def give_browser(request: web.Request) -> web.Response:
    context = context_of(request)
    key = browser_id(request)
    try:
        await asyncio.to_thread(context.pool.give, key)
    except BoxError as error:
        raise ApiError(502, f"the box did not take the browser back: {error}", None) from None
    return reply(await asyncio.to_thread(context.pool.view, key))


async def browser_shot(request: web.Request) -> web.Response:
    context = context_of(request)
    try:
        jpeg = await asyncio.to_thread(context.pool.shot, browser_id(request))
    except SurfaceError as error:
        raise ApiError(502, str(error), None) from None
    return web.Response(body=jpeg, content_type="image/jpeg")
