"""The browsers' DevTools protocol: a small client for the box's own commands, and the
front that callers reach Chrome through.

The front rewrites socket addresses in /json/version and /json/list to its own, wakes a
resting browser before a command that uses it, and shields outside CDP clients from two
bot-check triggers: `Runtime.enable` is answered locally so it never reaches Chrome, and
main-world `Runtime.evaluate` calls (those with no `contextId`) are routed into an
isolated world (`Page.createIsolatedWorld`) so page scripts cannot observe them.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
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
# The world outside CDP clients' main-world Runtime.evaluate calls are routed into.
CLIENT_ISOLATED_WORLD = "stealthbox-client"
# Proxy-originated CDP command ids sit well above normal client counters so they never collide.
INTERNAL_ID_START = 900_000_000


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


async def isolated_page_values(cdp: CdpSession) -> dict:
    """The page's innerWidth, innerHeight and navigator.platform (the persona's, which sets
    how a hand's input moves), read in a world of the box's own. The page's own world would let it see
    the read (a getter of its own on innerWidth) or change the value (window.innerWidth =
    0), so input would land where the page says."""
    frame_id = (await cdp.send("Page.getFrameTree"))["frameTree"]["frame"]["id"]
    context = await cdp.send("Page.createIsolatedWorld", {"frameId": frame_id, "worldName": ISOLATED_WORLD})
    async with asyncio.timeout(5):
        result = await cdp.send("Runtime.evaluate", {
            "expression": "({innerWidth, innerHeight, platform: navigator.platform})",
            "contextId": context["executionContextId"], "returnByValue": True,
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


def rewrite_socket_urls(data: dict | list, base: str) -> dict | list:
    """Chrome's /json answer with each webSocketDebuggerUrl under `base` (the box's own
    address and the browser's route) in place of Chrome's port."""
    for entry in data if isinstance(data, list) else [data]:
        if "webSocketDebuggerUrl" in entry:
            entry["webSocketDebuggerUrl"] = base + entry["webSocketDebuggerUrl"].split("/devtools/")[-1]
    return data


class _RuntimeGuard:
    """Shields Chrome from outside CDP clients' `Runtime.enable` and main-world `Runtime.evaluate`.

    `Runtime.enable` is answered directly to the client without reaching Chrome (clients that
    wait for `Runtime.executionContextCreated` events are not supported). Main-world
    `Runtime.evaluate` calls on a page target (no `contextId` or `uniqueContextId`) are
    routed into an isolated world created via `Page.createIsolatedWorld` so page scripts
    cannot observe the evaluation.
    """

    def __init__(
        self,
        client: web.WebSocketResponse,
        chrome: aiohttp.ClientWebSocketResponse,
        is_page_socket: bool,
        client_send_lock: asyncio.Lock,
    ):
        self.client = client
        self.chrome = chrome
        self.is_page_socket = is_page_socket
        self.client_send_lock = client_send_lock
        self.next_internal_id = INTERNAL_ID_START
        self.pending_internal: dict[int, asyncio.Future[dict]] = {}
        self.frame_ids: dict[str | None, str] = {}

    async def send_to_client(self, raw: str) -> None:
        async with self.client_send_lock:
            await self.client.send_str(raw)

    async def send_bytes_to_client(self, data: bytes) -> None:
        async with self.client_send_lock:
            await self.client.send_bytes(data)

    async def call_chrome(self, method: str, params: dict, session_id: str | None) -> tuple[str, dict | None]:
        self.next_internal_id += 1
        command_id = self.next_internal_id
        future: asyncio.Future[dict] = asyncio.get_running_loop().create_future()
        self.pending_internal[command_id] = future
        payload: dict = {"id": command_id, "method": method, "params": params}
        if session_id is not None:
            payload["sessionId"] = session_id
        try:
            await self.chrome.send_str(json.dumps(payload))
            reply = await asyncio.wait_for(future, timeout=5.0)
        except TimeoutError:
            return ("timeout", None)
        except (aiohttp.ClientError, OSError):
            return ("transport", None)
        finally:
            self.pending_internal.pop(command_id, None)
        if "error" in reply:
            return ("error", reply["error"])
        return ("ok", reply.get("result"))

    async def isolated_context(self, session_id: str | None) -> tuple[str, int | None]:
        frame_id = self.frame_ids.get(session_id)
        if frame_id is not None:
            status, world = await self.call_chrome(
                "Page.createIsolatedWorld", {"frameId": frame_id, "worldName": CLIENT_ISOLATED_WORLD}, session_id
            )
            if status == "ok" and world and "executionContextId" in world:
                return ("ok", world["executionContextId"])
            self.frame_ids.pop(session_id, None)
            if status in ("timeout", "transport"):
                return (status, None)
        status, tree = await self.call_chrome("Page.getFrameTree", {}, session_id)
        if status != "ok":
            return (status, None)
        frame_id = (tree or {}).get("frameTree", {}).get("frame", {}).get("id")
        if not frame_id:
            return ("error", None)
        self.frame_ids[session_id] = frame_id
        status, world = await self.call_chrome(
            "Page.createIsolatedWorld", {"frameId": frame_id, "worldName": CLIENT_ISOLATED_WORLD}, session_id
        )
        if status != "ok":
            return (status, None)
        return ("ok", (world or {}).get("executionContextId"))

    async def forward_client_text(self, raw: str) -> None:
        if "Runtime.enable" not in raw and "Runtime.evaluate" not in raw:
            await self.chrome.send_str(raw)
            return
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            await self.chrome.send_str(raw)
            return
        if not isinstance(parsed, dict):
            await self.chrome.send_str(raw)
            return
        method = parsed.get("method")
        session_id = parsed.get("sessionId")
        if method == "Runtime.enable":
            if "id" in parsed:
                reply: dict = {"id": parsed["id"], "result": {}}
                if session_id is not None:
                    reply["sessionId"] = session_id
                await self.send_to_client(json.dumps(reply))
            return
        if method == "Runtime.evaluate" and (session_id is not None or self.is_page_socket):
            params = parsed.get("params") or {}
            if isinstance(params, dict) and params.get("contextId") is None and params.get("uniqueContextId") is None:
                status, context_id = await self.isolated_context(session_id)
                if status == "ok" and context_id is not None:
                    parsed["params"] = {**params, "contextId": context_id}
                    await self.chrome.send_str(json.dumps(parsed))
                    return
                if status == "timeout" and "id" in parsed:
                    error_reply: dict = {
                        "id": parsed["id"],
                        "error": {"code": -32000, "message": "Timed out creating isolated world for Runtime.evaluate"},
                    }
                    if session_id is not None:
                        error_reply["sessionId"] = session_id
                    await self.send_to_client(json.dumps(error_reply))
                    return
                if status == "transport":
                    return
        await self.chrome.send_str(raw)

    def consume_internal_reply(self, raw: str) -> bool:
        if self.next_internal_id == INTERNAL_ID_START and "Target.detachedFromTarget" not in raw:
            return False
        if not self.pending_internal and "Target.detachedFromTarget" not in raw and '"id"' not in raw:
            return False
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return False
        if not isinstance(parsed, dict):
            return False
        if parsed.get("method") == "Target.detachedFromTarget":
            detached_session = (parsed.get("params") or {}).get("sessionId")
            if detached_session is not None:
                self.frame_ids.pop(detached_session, None)
            return False
        reply_id = parsed.get("id")
        if isinstance(reply_id, int) and INTERNAL_ID_START < reply_id <= self.next_internal_id:
            future = self.pending_internal.pop(reply_id, None)
            if future is not None and not future.done():
                future.set_result(parsed)
            return True
        return False


async def proxy_socket(client: web.WebSocketResponse, target_url: str, wake: Callable[[], Awaitable[None]]) -> None:
    """Carry frames both ways between a client and Chrome, waking a resting browser before a
    command that uses it, blocking `Runtime.enable`, and routing main-world `Runtime.evaluate`
    into an isolated world."""
    is_page_socket = "/devtools/page/" in target_url
    try:
        async with aiohttp.ClientSession() as http:
            async with http.ws_connect(target_url, max_msg_size=0) as chrome:
                guard = _RuntimeGuard(client, chrome, is_page_socket, asyncio.Lock())

                async def client_to_chrome() -> None:
                    async for message in client:
                        if message.type == aiohttp.WSMsgType.TEXT:
                            if WAKING_METHOD.search(message.data, 0, WAKING_METHOD_SPAN):
                                await wake()
                            await guard.forward_client_text(message.data)
                        elif message.type == aiohttp.WSMsgType.BINARY:
                            await chrome.send_bytes(message.data)
                        else:
                            return

                async def chrome_to_client() -> None:
                    async for message in chrome:
                        if message.type == aiohttp.WSMsgType.TEXT:
                            if guard.consume_internal_reply(message.data):
                                continue
                            await guard.send_to_client(message.data)
                        elif message.type == aiohttp.WSMsgType.BINARY:
                            await guard.send_bytes_to_client(message.data)
                        else:
                            return

                both = [asyncio.create_task(client_to_chrome()), asyncio.create_task(chrome_to_client())]
                done, pending = await asyncio.wait(both, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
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
