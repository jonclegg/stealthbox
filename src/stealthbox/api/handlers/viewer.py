"""A bot's browser live: a WebSocket bridged to the RFB server showing it. Asked without the
upgrade, the same address says whether a view would work, keeping no connection: a web
browser's WebSocket cannot read the status that refused it."""

from __future__ import annotations

import asyncio
import logging

from aiohttp import WSMsgType, web

from stealthbox.api.context import Context
from stealthbox.api.handlers.browsers import browser_id
from stealthbox.api.http import ApiError, context_of, reply
from stealthbox.agent.types import SurfaceError
from stealthbox.pool.types import NoSuchBrowser

logger = logging.getLogger("stealthbox.api")

READ_BYTES = 65536
# RFB's ClientCutText: the console sends it, in a frame of its own, only to paste.
CLIENT_CUT_TEXT = 6
# For x11vnc to see that it no longer owns the clipboard before the paste's text reaches it:
# still believing it did, it would not take the clipboard again, and Chrome would not hear.
RELEASED_SETTLE_SECONDS = 0.15


def no_screen() -> ApiError:
    return ApiError(502, "the browser's screen did not answer", None)


async def view_browser(request: web.Request) -> web.StreamResponse:
    context = context_of(request)
    key = browser_id(request)
    # noVNC asks for the `binary` subprotocol, and a browser drops a connection whose server
    # does not pick one of those it offered.
    socket = web.WebSocketResponse(protocols=("binary",))
    if not socket.can_prepare(request).ok:
        return await probe(context, key)
    screen = await asyncio.to_thread(context.pool.viewer, key)
    if screen is None:
        raise NoSuchBrowser(key)  # no watcher was counted
    # Watched until this ends, whichever way it ends: a watched browser stays open and awake.
    try:
        try:
            reader, writer = await asyncio.open_unix_connection(screen)
        except OSError as error:
            raise no_screen() from error
        try:
            await socket.prepare(request)
            pumps = [asyncio.ensure_future(pump)
                     for pump in (browser_to_screen(context, key, socket, writer), screen_to_browser(socket, reader))]
            try:
                await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for pump in pumps:
                    pump.cancel()
                await socket.close()
        finally:
            writer.close()
        return socket
    finally:
        context.pool.viewer_closed(key)


async def probe(context: Context, key: str) -> web.Response:
    """200 when a view would work now, 404 when the browser is not open, 502 when its screen
    does not answer. Keeps no connection."""
    screen = await asyncio.to_thread(context.pool.screen, key)
    if screen is None:
        raise NoSuchBrowser(key)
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


async def browser_to_screen(context: Context, key: str, socket: web.WebSocketResponse,
                            writer: asyncio.StreamWriter) -> None:
    try:
        async for message in socket:
            if message.type != WSMsgType.BINARY:
                break
            if message.data[:1] == bytes([CLIENT_CUT_TEXT]):
                # A paste: x11vnc keeps owning the clipboard from one paste to the next, and
                # Chrome then pastes the text it kept from the first. With no owner, x11vnc
                # takes it again for this text, and Chrome is told.
                try:
                    await asyncio.to_thread(context.pool.release_clipboard, key)
                except (SurfaceError, NoSuchBrowser) as error:
                    # The paste still goes, as before this fix; the live view must not end over it.
                    logger.warning("the clipboard of %s was not released before a paste: %s", key, error)
                else:
                    await asyncio.sleep(RELEASED_SETTLE_SECONDS)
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
