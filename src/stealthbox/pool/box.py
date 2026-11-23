"""A client for the box's control server (stealthbox.box.server): a task's browser opened,
closed and held awake, its egress, input, readiness, the main browser and its tabs, and the
few browser commands the pool sends beside Patchright (cookies, closing a tab, idle service
workers). A key names a task's browser; None names the main browser.

Every call has a timeout and fails as BoxError, saying what failed; nothing secret is in it.
Calls block: the pool makes them from its worker and housekeeping threads, never on the
API's event loop and never under its lock.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import aiohttp

from stealthbox.config import Config

DETAIL_CHARACTERS = 300
# Fields of a cookie (CDP Network.Cookie) that Storage.setCookies takes back.
COOKIE_FIELDS = ("name", "value", "domain", "path", "secure", "httpOnly", "sameSite", "expires", "priority",
                 "sourceScheme", "sourcePort", "partitionKey")


class BoxError(Exception):
    """The control server could not be reached, or refused (`status`, None when unreached)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Opened:
    display: str                 # the X display the browser draws on
    rfb_socket: str              # the unix socket its screen is served on (RFB), in the box
    egress: str                  # which way its traffic leaves, for its whole life


def session_key(task_id: str) -> str:
    """A task's browser, as the box names it."""
    return f"s_{task_id}"


class Box:
    def __init__(self, url: str, token_path: Path, config: Config):
        self.url = url.rstrip("/")
        self.token_path = Path(token_path)
        self.config = config
        self.call_seconds = config.box_call_seconds
        self.open_seconds = config.browser_open_seconds
        self.ready_seconds = config.box_ready_seconds
        # Browser commands run on a loop of their own: the threads that ask (a browser's
        # worker, its watchdog) cannot run one, and a worker's sync Patchright has its own.
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, name="box-commands", daemon=True).start()

    def cdp_url(self, key: str | None) -> str:
        """The address Patchright connects to a browser at: a task's, or the main one (None)."""
        return f"{self.url}/sessions/{key}" if key else self.url

    # The control server's routes

    def ready(self) -> bool:
        """Whether the box's main browser answers."""
        try:
            self._request("GET", "/ready", None, self.ready_seconds)
        except BoxError:
            return False
        return True

    def open(self, key: str, site: str | None, egress: str | None = None) -> Opened:
        """Open a task's browser, or find it running: a new one on `egress`, else on the egress
        `site` needs, else on the box's default. A running one on another egress is refused (409)."""
        body = {"egress": egress} if egress else {"site": site} if site else {}
        answer = self._request("POST", f"/sessions/{key}/open", body, self.open_seconds)
        return Opened(display=answer["display"], rfb_socket=answer["rfb_socket"], egress=answer["egress"])

    def close(self, key: str) -> bool:
        return self._request("POST", f"/sessions/{key}/close", {}, self.open_seconds)["terminated"]

    def awake(self, key: str | None, awake: bool) -> None:
        self._request("POST", f"/sessions/{key}/awake" if key else "/awake", {"awake": awake}, self.call_seconds)

    def main_browser(self) -> Opened:
        """The main browser, which the box keeps running: its display, its screen and its egress."""
        main = self._request("GET", "/", None, self.call_seconds)["processes"].get("main")
        if main is None:
            raise BoxError("the main browser is not running")
        return Opened(display=main["display"], rfb_socket=main["rfb_socket"], egress=main["egress"])

    def tabs(self) -> dict[str, str]:
        """The main browser's open tabs: each one's target id and address, from one listing."""
        return {tab["id"]: tab["url"] for tab in self.open_tabs()}

    def open_tabs(self) -> list[dict]:
        """The main browser's open tabs in the browser's own order, from one listing: each
        one's target id, address and title. Attaches to none of them."""
        targets = self._request("GET", "/json/list", None, self.call_seconds)
        return [{"id": target["id"], "url": target["url"], "title": target["title"]}
                for target in targets if target["type"] == "page"]

    def show_tab(self, target: str) -> None:
        """Bring a tab of the main browser to the front, so the main display shows it. A
        browser command: it attaches to no page."""
        self._run(self._commands(None, [("Target.activateTarget", {"targetId": target})]))

    def sessions(self) -> dict[str, str]:
        """The task browsers the box has running: each key's egress."""
        processes = self._request("GET", "/", None, self.call_seconds)["processes"]
        return {key: browser["egress"] for key, browser in processes.items() if key != "main"}

    def egress(self, site: str) -> dict:
        """{"site", "egress", "reason", ...}: the way out the site's table entry names."""
        return self._request("GET", f"/egress?site={urllib.parse.quote(site)}", None, self.call_seconds)

    def report_egress(self, site: str, egress: str, observation: dict) -> dict:
        body = {"site": site, "egress": egress, "observation": observation}
        return self._request("POST", "/egress/report", body, self.call_seconds, authorised=True)

    def input(self, target: str, actions: list[dict]) -> list[float]:
        """Deliver native input to a tab; the real pointer afterwards, in viewport CSS pixels."""
        return self._request("POST", "/input", {"target": target, "actions": actions}, self.open_seconds)["cursor"]

    # Browser commands beside Patchright, on a socket of their own

    def cookies(self, key: str | None) -> list[dict]:
        """Every cookie a browser holds: a task's, or the main browser's (None)."""
        return self._run(self._commands(key, [("Storage.getCookies", {})]))[0]["cookies"]

    def set_cookies(self, key: str | None, cookies: list[dict]) -> None:
        """Add or replace cookies in a browser. A session cookie (no expiry) stays one."""
        params = []
        for cookie in cookies:
            param = {field: cookie[field] for field in COOKIE_FIELDS if field in cookie}
            if cookie.get("session"):
                param.pop("expires", None)
            params.append(param)
        self._run(self._commands(key, [("Storage.setCookies", {"cookies": params})]))

    def close_tab(self, key: str, target: str) -> None:
        """Close a tab from the browser's side, which works when its renderer is hung and
        Patchright's own call on it is stuck."""
        self._run(self._commands(key, [("Target.closeTarget", {"targetId": target})]))

    def hold_tab(self, key: str | None, target: str) -> TabHold:
        """A CDP socket of its own on a tab, opened before the tab can hang, to stop the script
        it runs later (`TabHold.stop_scripts`): for the caller's own tab, which is never
        closed. Chrome answers Runtime.terminateExecution on a session attached before the
        renderer hung, but attaching a new one to a hung renderer never completes (22.11.2026)."""
        prefix = f"/sessions/{key}" if key else ""
        address = f"{self.url.replace('http', 'ws', 1)}{prefix}/devtools/page/{target}"
        return TabHold(self, self._run(TabHold.open(address)))

    def close_idle_service_workers(self, key: str) -> list[str]:
        """Stop the sites' service workers no open tab or frame of their site uses; their URLs.

        Chrome stops an idle service worker after about 30 seconds, but not while a debugger
        is attached, and Patchright attaches to every one: each site visited left its worker
        and a renderer running. After a 274-site smoke test a browser held 106 of them and
        about 10 GB, filled swap and stopped answering. The registration stays; the site
        starts its worker again on the next visit."""
        return self._run(self._close_idle_service_workers(key))

    def close_unresponsive_tabs(self, key: str) -> list[str]:
        """Close each tab that would stall Patchright's connect; their URLs.

        Patchright's connect sets up every page and waits on each: a tab whose renderer does
        not answer stalled every new connection for the rest of a site-test shard, and so did
        a tab left half-created, with no URL at all."""
        return self._run(self._close_unresponsive_tabs(key), self.config.tabs_check_seconds)

    # Underneath

    def _request(self, method: str, path: str, body: dict | None, seconds: float, authorised: bool = False) -> dict:
        headers = {"Content-Type": "application/json"} if body is not None else {}
        if authorised:
            headers["Authorization"] = f"Bearer {self.token_path.read_text().strip()}"
        request = urllib.request.Request(f"{self.url}{path}", method=method, headers=headers,
                                         data=json.dumps(body).encode() if body is not None else None)
        route = path.split("?")[0]
        try:
            with urllib.request.urlopen(request, timeout=seconds) as answer:
                return json.loads(answer.read() or b"{}")
        except urllib.error.HTTPError as error:
            detail = error.read().decode(errors="replace")[:DETAIL_CHARACTERS]
            raise BoxError(f"the box refused {method} {route} ({error.code}): {detail}", error.code) from None
        except (urllib.error.URLError, OSError) as error:
            raise BoxError(f"the box did not answer {method} {route}: {error}") from None

    def _run(self, coroutine, seconds: float | None = None):
        try:
            return asyncio.run_coroutine_threadsafe(asyncio.wait_for(coroutine, seconds or self.call_seconds),
                                                    self.loop).result()
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError, concurrent.futures.TimeoutError,
                CommandFailed) as error:
            raise BoxError(f"a browser command through the box failed: {str(error) or type(error).__name__}") from None

    async def _socket_url(self, http: aiohttp.ClientSession, key: str | None) -> str:
        prefix = f"/sessions/{key}" if key else ""
        async with http.get(f"{self.url}{prefix}/json/version") as answer:
            if answer.status != 200:
                raise CommandFailed(f"{prefix or 'the main browser'}/json/version answered {answer.status}")
            return (await answer.json(content_type=None))["webSocketDebuggerUrl"]

    async def _commands(self, key: str | None, commands: list[tuple[str, dict]]) -> list[dict]:
        async with aiohttp.ClientSession() as http:
            async with http.ws_connect(await self._socket_url(http, key), max_msg_size=0) as socket:
                browser = BrowserSocket(socket)
                return [await browser.send(method, params) for method, params in commands]

    async def _close_idle_service_workers(self, key: str) -> list[str]:
        async with aiohttp.ClientSession() as http:
            async with http.ws_connect(await self._socket_url(http, key), max_msg_size=0) as socket:
                browser = BrowserSocket(socket)
                targets = (await browser.send("Target.getTargets"))["targetInfos"]
                in_use = {origin(target["url"]) for target in targets if target["type"] in ("page", "iframe")}
                closed = []
                for target in targets:
                    if (target["type"] == "service_worker" and target["url"].startswith(("https://", "http://"))
                            and origin(target["url"]) not in in_use):
                        try:
                            await browser.send("Target.closeTarget", {"targetId": target["targetId"]})
                        except CommandFailed:
                            continue  # it stopped by itself between the list and the close
                        closed.append(target["url"])
                return closed

    async def _close_unresponsive_tabs(self, key: str) -> list[str]:
        async with aiohttp.ClientSession() as http:
            async with http.ws_connect(await self._socket_url(http, key), max_msg_size=0) as socket:
                browser = BrowserSocket(socket)

                def pages(targets: list[dict]) -> list[dict]:
                    return [target for target in targets if target["type"] == "page"]

                targets = pages((await browser.send("Target.getTargets"))["targetInfos"])
                unborn = {target["targetId"] for target in targets if not target["url"]}
                if unborn:
                    # A tab being created has no address for a moment.
                    await asyncio.sleep(self.config.unborn_tab_seconds)
                    targets = pages((await browser.send("Target.getTargets"))["targetInfos"])
                    unborn &= {target["targetId"] for target in targets if not target["url"]}
                closing = [target for target in targets if target["targetId"] in unborn]
                for target in targets:
                    if target["targetId"] in unborn:
                        continue
                    try:
                        session = (await browser.send("Target.attachToTarget",
                                                      {"targetId": target["targetId"], "flatten": True}))["sessionId"]
                    except CommandFailed:
                        continue  # closed between the list and the attach
                    try:
                        # One whose renderer does not answer in time would stall Patchright's connect.
                        async with asyncio.timeout(self.config.tab_answer_seconds):
                            await browser.send("Network.setCacheDisabled", {"cacheDisabled": False}, session)
                    except TimeoutError:
                        closing.append(target)
                        continue
                    await browser.send("Target.detachFromTarget", {"sessionId": session})
                for target in closing:
                    await browser.send("Target.closeTarget", {"targetId": target["targetId"]})
                # A connect that starts while a closed tab is still going crashes Patchright's
                # driver ("Network.setCacheDisabled: session closed").
                going = {target["targetId"] for target in closing}
                async with asyncio.timeout(self.config.closing_tabs_seconds):
                    while going:
                        await asyncio.sleep(0.25)
                        going &= {target["targetId"] for target in (await browser.send("Target.getTargets"))["targetInfos"]}
                return [target["url"] for target in closing]


class TabHold:
    """A tab's own CDP socket, held from the box client's loop."""

    def __init__(self, box: Box, connected: tuple[aiohttp.ClientSession, aiohttp.ClientWebSocketResponse]):
        self.box = box
        self.http, self.socket = connected
        self.commands = BrowserSocket(self.socket)

    @staticmethod
    async def open(address: str) -> tuple[aiohttp.ClientSession, aiohttp.ClientWebSocketResponse]:
        http = aiohttp.ClientSession()
        try:
            return http, await http.ws_connect(address, max_msg_size=0)
        except BaseException:
            await http.close()
            raise

    def stop_scripts(self) -> None:
        """Stop the script the tab is running; a Patchright call that hung behind it returns.
        The page sees only its script end."""
        self.box._run(self.commands.send("Runtime.terminateExecution"), self.box.config.tab_answer_seconds)

    def close(self) -> None:
        self.box._run(self._close())

    async def _close(self) -> None:
        await self.socket.close()
        await self.http.close()


class CommandFailed(Exception):
    """Chrome answered a command with an error, or the socket closed."""


class BrowserSocket:
    """One browser-level CDP socket: commands, each answered by its id; flattened sessions
    by their id. Events are read past."""

    def __init__(self, socket: aiohttp.ClientWebSocketResponse):
        self.socket = socket
        self.next_id = 0

    async def send(self, method: str, params: dict | None = None, session: str | None = None) -> dict:
        self.next_id += 1
        message: dict = {"id": self.next_id, "method": method, "params": params or {}}
        if session is not None:
            message["sessionId"] = session
        await self.socket.send_str(json.dumps(message))
        while True:
            received = await self.socket.receive()
            if received.type != aiohttp.WSMsgType.TEXT:
                raise CommandFailed(f"{method}: the socket closed")
            answer = json.loads(received.data)
            if answer.get("id") != self.next_id:
                continue
            if "error" in answer:
                raise CommandFailed(f"{method}: {answer['error'].get('message')}")
            return answer.get("result", {})


def origin(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    return f"{parsed.scheme}://{parsed.netloc}"
