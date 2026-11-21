"""The browsers' DevTools protocol: a small client for the box's own commands, and the
front that callers reach Chrome through.

The front is not a filter: it blocks and rewrites no CDP method. It rewrites the
socket addresses in /json/version and /json/list to its own, proxies each WebSocket
frame for frame, and wakes a resting browser before a command that uses it. What makes
CDP less visible to a page is in Chrome (patches 0300, 0302, 0303) and in the client
(Patchright, which never sends Runtime.enable).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager

import aiohttp
from aiohttp import web

logger = logging.getLogger("stealthbox.box")

# A client command that uses the browser, rather than reads its tabs or drains a
# connection's queue, wakes it before the command reaches Chrome. Frozen pages still
# answer most commands, but not Page.captureScreenshot. Not DOM.*: Patchright's driver
# queries each new frame's document itself (DOM.getDocument, querySelectorAll), and ad
# frames loading kept a browser nobody used awake.
WAKING_METHOD = re.compile(
    r'"method"\s*:\s*"(Input\.|Emulation\.|Runtime\.(evaluate|callFunctionOn)'
    r'|Page\.(navigate|reload|captureScreenshot|bringToFront|printToPDF|handleJavaScriptDialog)'
    r'|Target\.(createTarget|activateTarget)|Browser\.setWindowBounds)'
)
# Where to look for the method in a message: Playwright and the API put it near the start.
WAKING_METHOD_SPAN = 300
# The world the box reads page values in, which the page's own scripts cannot see.
ISOLATED_WORLD = "stealthbox-input"


class CdpError(RuntimeError):
    """Chrome answered a command with an error."""


class CdpSession:
    """One WebSocket to Chrome: send a command, await its result."""

    def __init__(self, socket: aiohttp.ClientWebSocketResponse):
        self._socket = socket
        self._next_id = 0

    async def send(self, method: str, params: dict | None = None) -> dict:
        self._next_id += 1
        message_id = self._next_id
        await self._socket.send_str(json.dumps({"id": message_id, "method": method, "params": params or {}}))
        while True:
            message = await self._socket.receive()
            if message.type != aiohttp.WSMsgType.TEXT:
                raise CdpError(f"{method}: the socket closed ({message.type.name})")
            reply = json.loads(message.data)
            if reply.get("id") != message_id:
                continue
            if "error" in reply:
                raise CdpError(f"{method}: {reply['error'].get('message')}")
            return reply.get("result", {})


@asynccontextmanager
async def session(url: str, timeout: float = 10.0) -> AsyncIterator[CdpSession]:
    async with aiohttp.ClientSession() as http:
        async with asyncio.timeout(timeout):
            socket = await http.ws_connect(url, max_msg_size=0)
        async with socket:
            yield CdpSession(socket)


async def fetch_json(port: int, endpoint: str, timeout: float = 5.0) -> dict | list:
    """Chrome's /json/<endpoint>."""
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as http:
        async with http.get(f"http://127.0.0.1:{port}/json/{endpoint}") as answer:
            answer.raise_for_status()
            return await answer.json(content_type=None)


async def browser_session_url(port: int) -> str:
    return (await fetch_json(port, "version"))["webSocketDebuggerUrl"]


def page_url(port: int, target: str) -> str:
    return f"ws://127.0.0.1:{port}/devtools/page/{target}"


async def isolated_inner_width(cdp: CdpSession) -> float:
    """The page's innerWidth, read in a world of the box's own. The page's own world
    would let it see the read (a getter of its own on innerWidth) or change the value
    (window.innerWidth = 0), so input would land where the page says."""
    frame_id = (await cdp.send("Page.getFrameTree"))["frameTree"]["frame"]["id"]
    context = await cdp.send("Page.createIsolatedWorld", {"frameId": frame_id, "worldName": ISOLATED_WORLD})
    async with asyncio.timeout(5):
        result = await cdp.send("Runtime.evaluate", {
            "expression": "innerWidth", "contextId": context["executionContextId"], "returnByValue": True,
        })
    return result["result"]["value"]


async def focus_first_tab(port: int) -> None:
    """Give the first tab Chrome's keyboard focus, as a click in it would. A fresh Chrome
    keeps focus in the New Tab page's address bar, and a page navigated there over CDP
    ran its first scripts with document.hasFocus() false (measured on a datacenter box;
    the detector's `page focus`), where a page someone opened by typing its address and
    pressing Enter has the focus."""
    targets = await fetch_json(port, "list")
    page = next((target for target in targets if target["type"] == "page"), None)
    if page is None:
        raise CdpError("Chrome has no tab to focus")
    async with session(page["webSocketDebuggerUrl"]) as cdp:
        await cdp.send("Page.bringToFront")


async def request_close(port: int) -> None:
    """Browser.close: Chrome writes its cookies and the rest of the profile, then exits.
    Chrome may drop the socket before it answers; the exit is the answer."""
    url = await browser_session_url(port)
    async with aiohttp.ClientSession() as http:
        async with asyncio.timeout(3):
            socket = await http.ws_connect(url, max_msg_size=0)
        async with socket:
            await socket.send_str(json.dumps({"id": 1, "method": "Browser.close"}))


async def freeze_front_tabs(port: int) -> list[str]:
    """Freeze the tab in front of each of a browser's windows; returns their target ids.

    Chrome lists a window's tabs most recently active first, so the first of each
    window's is its front one. The tabs behind are hidden already; setting one of them
    active again later would tell its page it is visible.
    """
    url = await browser_session_url(port)
    pages = [target["id"] for target in await fetch_json(port, "list") if target["type"] == "page"]
    front: dict[int, str] = {}
    async with session(url) as cdp:
        for target in pages:
            try:
                async with asyncio.timeout(10):
                    window = await cdp.send("Browser.getWindowForTarget", {"targetId": target})
            except CdpError:
                continue  # closed since the list was read
            front.setdefault(window["windowId"], target)
    return await set_lifecycle_state(port, list(front.values()), "frozen")


async def set_lifecycle_state(port: int, targets: list[str], state: str) -> list[str]:
    """Freeze tabs or make them active again; returns the ones it set. A tab it cannot set
    is left out: one that closed meanwhile, or one that does not answer (waking runs in
    front of a client's command, and must not take the client's connection down)."""
    done = []
    for target in targets:
        try:
            async with session(page_url(port, target)) as cdp:
                async with asyncio.timeout(10):
                    await cdp.send("Page.setWebLifecycleState", {"state": state})
        except (aiohttp.ClientError, OSError, CdpError, TimeoutError) as error:
            logger.warning("Could not set tab %s %s on port %d: %s", target, state, port, error)
            continue
        done.append(target)
    return done


def ws_scheme(headers: Mapping[str, str], scheme: str) -> str:
    """wss when the client came in over HTTPS (a TLS-terminating proxy in front)."""
    proto = headers.get("X-Forwarded-Proto", scheme).split(",", 1)[0].strip().lower()
    return "wss" if proto == "https" else "ws"


def external_host(headers: Mapping[str, str], port: int) -> str:
    """The host the client reached the box at, for the socket addresses it is given."""
    forwarded = headers.get("X-Forwarded-Host", "").split(",", 1)[0].strip()
    return forwarded or headers.get("Host") or f"localhost:{port}"


def rewrite_socket_urls(data: dict | list, base: str) -> dict | list:
    """Chrome's /json answer with each webSocketDebuggerUrl under `base` (the box's own
    address and the browser's route) in place of Chrome's port."""
    for entry in data if isinstance(data, list) else [data]:
        if "webSocketDebuggerUrl" in entry:
            entry["webSocketDebuggerUrl"] = base + entry["webSocketDebuggerUrl"].split("/devtools/")[-1]
    return data


async def proxy_socket(client: web.WebSocketResponse, target_url: str, wake: Callable[[], Awaitable[None]]) -> None:
    """Carry frames both ways between a client and Chrome, as they are. `wake` is awaited
    before a command that uses the browser (WAKING_METHOD) reaches it."""
    try:
        async with aiohttp.ClientSession() as http:
            async with http.ws_connect(target_url, max_msg_size=0) as chrome:

                async def client_to_chrome() -> None:
                    async for message in client:
                        if message.type == aiohttp.WSMsgType.TEXT:
                            if WAKING_METHOD.search(message.data, 0, WAKING_METHOD_SPAN):
                                await wake()
                            await chrome.send_str(message.data)
                        elif message.type == aiohttp.WSMsgType.BINARY:
                            await chrome.send_bytes(message.data)
                        else:
                            return

                async def chrome_to_client() -> None:
                    async for message in chrome:
                        if message.type == aiohttp.WSMsgType.TEXT:
                            await client.send_str(message.data)
                        elif message.type == aiohttp.WSMsgType.BINARY:
                            await client.send_bytes(message.data)
                        else:
                            return

                both = [asyncio.create_task(client_to_chrome()), asyncio.create_task(chrome_to_client())]
                done, pending = await asyncio.wait(both, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                for task in done:
                    if task.exception() is not None and not isinstance(task.exception(), (aiohttp.ClientError,
                                                                                         ConnectionError)):
                        raise task.exception()
    except (aiohttp.ClientError, OSError) as error:
        logger.warning("CDP socket %s: %s", target_url, error)
    finally:
        # Chrome's end went away (it quit with its last tab, or crashed): end the
        # client's too, or it goes on believing it is connected to a browser.
        await client.close()
