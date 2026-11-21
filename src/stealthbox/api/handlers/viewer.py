"""The task's live browser: a WebSocket bridged to the RFB server showing it."""

from __future__ import annotations

import asyncio

from aiohttp import WSMsgType, web

from stealthbox.api.http import ApiError, context_of

READ_BYTES = 65536


async def view_task(request: web.Request) -> web.StreamResponse:
    context = context_of(request)
    task_id = request.match_info["id"]
    context.store.state(task_id)
    address = await asyncio.get_running_loop().run_in_executor(None, context.pool.viewer, task_id)
    if address is None:
        raise ApiError(503, "no browser can be opened for this task right now", "Try again in a moment")
    # Watched until this ends: a watched task keeps its browser.
    try:
        try:
            reader, writer = await asyncio.open_connection(*address)
        except OSError as error:
            raise ApiError(502, "the browser's screen did not answer", "Try again in a moment") from error
        # noVNC asks for the `binary` subprotocol, and a browser drops a connection whose server
        # does not pick one of those it offered.
        socket = web.WebSocketResponse(protocols=("binary",))
        await socket.prepare(request)
        pumps = [asyncio.ensure_future(pump)
                 for pump in (browser_to_screen(socket, writer), screen_to_browser(socket, reader))]
        try:
            await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for pump in pumps:
                pump.cancel()
            writer.close()
            await socket.close()
        return socket
    finally:
        context.pool.viewer_closed(task_id)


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
