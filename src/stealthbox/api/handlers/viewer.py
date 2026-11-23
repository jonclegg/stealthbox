"""A live browser, a task's or the main one: a WebSocket bridged to the RFB server showing it. Asked without
the upgrade, the same address says whether a view would work, opening nothing: a browser's
WebSocket cannot read the status that refused it."""

from __future__ import annotations

import asyncio

from aiohttp import WSMsgType, web

from stealthbox.api.context import Context
from stealthbox.api.http import ApiError, context_of, reply
from stealthbox.pool.box import BoxError
from stealthbox.tasks.store import Refused

READ_BYTES = 65536


def no_browser() -> ApiError:
    return ApiError(503, "no browser can be opened for this task right now", None)


def no_screen() -> ApiError:
    return ApiError(502, "the browser's screen did not answer", None)


async def view_task(request: web.Request) -> web.StreamResponse:
    context = context_of(request)
    task_id = request.match_info["id"]
    if (await asyncio.to_thread(context.store.state, task_id)).closed:
        # It gave its browser up: a view would open one nobody's task needs.
        raise Refused(f"task {task_id} is closed")
    # noVNC asks for the `binary` subprotocol, and a browser drops a connection whose server
    # does not pick one of those it offered.
    socket = web.WebSocketResponse(protocols=("binary",))
    if not socket.can_prepare(request).ok:
        return await probe(context, task_id)
    # Opening a browser can take minutes: on threads of their own, so views never hold up
    # the default ones (sign-in, the status, the key check).
    screen = await asyncio.get_running_loop().run_in_executor(context.opens, context.pool.viewer, task_id)
    if screen is None:
        raise no_browser()  # no watcher was counted
    # Watched until this ends, whichever way it ends: a watched task keeps its browser.
    try:
        return await bridge(request, socket, screen)
    finally:
        context.pool.viewer_closed(task_id)


async def view_main(request: web.Request) -> web.StreamResponse:
    """The main browser's live view: the tab in front of its display. The box keeps the main
    browser running, so nothing opens and no watcher is counted."""
    context = context_of(request)
    socket = web.WebSocketResponse(protocols=("binary",))
    try:
        screen = await asyncio.to_thread(context.pool.main_screen)
    except BoxError as error:
        raise ApiError(503, f"the main browser is not running: {error}", "stealthbox status") from None
    if not socket.can_prepare(request).ok:
        return await greeted(context, screen)
    return await bridge(request, socket, screen)


async def bridge(request: web.Request, socket: web.WebSocketResponse, screen: str) -> web.WebSocketResponse:
    """Carry the console's WebSocket to the RFB server on `screen` until either side ends."""
    try:
        reader, writer = await asyncio.open_unix_connection(screen)
    except OSError as error:
        raise no_screen() from error
    try:
        await socket.prepare(request)
        pumps = [asyncio.ensure_future(pump)
                 for pump in (browser_to_screen(socket, writer), screen_to_browser(socket, reader))]
        try:
            await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for pump in pumps:
                pump.cancel()
            await socket.close()
    finally:
        writer.close()
    return socket


async def probe(context: Context, task_id: str) -> web.Response:
    """200 when a view would work now, 503 when no browser can be opened for the task, 502
    when its screen does not answer. Opens no browser and keeps no connection."""
    screen = await asyncio.to_thread(context.pool.screen, task_id)
    if screen is None:
        if not await asyncio.to_thread(context.pool.can_open, task_id):
            raise no_browser()
        return reply({"browser_open": False})
    return await greeted(context, screen)


async def greeted(context: Context, screen: str) -> web.Response:
    """200 `{"browser_open": true}` when the RFB server on `screen` greets, 502 otherwise."""
    try:
        reader, writer = await asyncio.open_unix_connection(screen)
    except OSError as error:
        raise no_screen() from error
    try:
        # An RFB server greets first ("RFB 003.008\n"). Read, the greeting leaves nothing
        # unread, so closing ends the connection cleanly rather than resetting it.
        greeting = await asyncio.wait_for(reader.readline(), context.config.screen_answer_seconds)
        writer.close()
        await writer.wait_closed()
    except (OSError, asyncio.TimeoutError) as error:
        writer.close()
        raise no_screen() from error
    if not greeting.startswith(b"RFB "):
        raise no_screen()
    return reply({"browser_open": True})


async def browser_to_screen(socket: web.WebSocketResponse, writer: asyncio.StreamWriter) -> None:
    try:
        async for message in socket:
            if message.type != WSMsgType.BINARY:
                break
            writer.write(message.data)
            await writer.drain()
    except ConnectionError:
        return


async def screen_to_browser(socket: web.WebSocketResponse, reader: asyncio.StreamReader) -> None:
    try:
        while data := await reader.read(READ_BYTES):
            await socket.send_bytes(data)
    except ConnectionError:
        return
