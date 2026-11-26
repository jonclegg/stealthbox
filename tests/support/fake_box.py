"""The box's control server for tests: a real aiohttp server with the box's routes, whose
browsers are local headless Chromium processes (Patchright's), each with its own
remote-debugging port. The pool and the bots connect to it exactly as in the box:
`POST /sessions/<key>/open`, then CDP through `/sessions/<key>/devtools/...`; the main
browser's own CDP answers only with the API token.

    box = FakeBox(tmp_path, token_file)       # starts the main browser; ready once it answers
    box.url                                   # http://127.0.0.1:<port>
    box.restart()                             # the control server restarts; the browsers stay
    box.stop()

What it does not do: displays, real input (`/input` checks the page is the named browser's,
refuses one the owner holds, is recorded and answers the cursor at 0, 0) and resting. A
browser's `idle_seconds` counts from the last command that wakes it (the box's own list) or
input. The screen it serves for a live view, on a unix socket as the box's are, is a
stand-in that greets with RFB's version line and echoes what it is sent.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import shutil
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import aiohttp
from aiohttp import web

from stealthbox.box import cdp
from stealthbox.box.browsers import PROFILE_COPY_SKIPS, SESSION_KEY
from tests.support.fake_rfb import socket_folder

CHROMIUM_START_SECONDS = 20.0
CLOSE_SECONDS = 5.0
RESTART_SOCKETS_SECONDS = 5.0
_executable: str | None = None


def chromium() -> str:
    """Patchright's Chromium, asked of Patchright in a process of its own (its sync API must
    not start inside a test's thread that may run one already)."""
    global _executable
    if _executable is None:
        _executable = subprocess.run(
            [sys.executable, "-c", "from patchright.sync_api import sync_playwright\n"
                                   "with sync_playwright() as p: print(p.chromium.executable_path)"],
            capture_output=True, text=True, check=True).stdout.strip()
    return _executable


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@dataclass
class FakeBrowser:
    key: str
    process: subprocess.Popen
    port: int
    profile: Path
    egress: str
    display: str
    screen: asyncio.base_events.Server | None = None
    rfb_socket: str | None = None
    connections: int = 0
    opened: float = field(default_factory=time.time)
    last_active: float = field(default_factory=time.monotonic)
    held: bool = False
    awake: list[bool] = field(default_factory=list)
    commands: list[dict] = field(default_factory=list)   # every CDP command a client sent it, in order

    @property
    def running(self) -> bool:
        return self.process.poll() is None


class FakeBox:
    def __init__(self, folder: Path, token_file: Path, task_browsers: int = 3, ready: bool = True,
                 chromium_arguments: tuple[str, ...] = ()):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.token_file = Path(token_file)
        self.task_browsers = task_browsers
        self.chromium_arguments = chromium_arguments
        self.ready = ready                       # a test makes a box that is still starting
        self.browsers: dict[str, FakeBrowser] = {}
        self.egress_table: dict[str, str] = {}   # site -> egress; others are "direct"
        self.opened: list[tuple[str, dict]] = []  # (key, body) of each open
        self.closed: list[str] = []
        self.inputs: list[dict] = []
        self.most_open = 0                       # the most session browsers open at once
        self.json_reads: dict[str, int] = {}     # GET /sessions/<key>/json/...: each connect and pool check
        self.screens = socket_folder()           # the screens' unix sockets
        self.port = free_port()
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="fake-box", daemon=True)
        self.thread.start()
        self.runner: web.AppRunner | None = None
        self._call(self._launch("main", self.folder / "main", "direct"))
        self._call(self._serve())

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def open_keys(self) -> list[str]:
        return [key for key, browser in self.browsers.items() if key != "main" and browser.running]

    def restart(self, down_seconds: float = 0.0) -> None:
        """The control server stops and starts again on its port, after `down_seconds` with
        nothing listening (a slow restart): every CDP socket through it ends, and the browsers
        stay up."""
        self._call(self.runner.cleanup())
        self._call(self._sockets_ended())
        time.sleep(down_seconds)
        self._call(self._serve())

    def stop(self) -> None:
        self._call(self.runner.cleanup())
        for key in list(self.browsers):
            self._call(self._discard(key))
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)
        shutil.rmtree(self.screens)

    # Underneath, on the box's own loop

    async def _sockets_ended(self) -> None:
        """Until every CDP socket through the old server has ended, as a real control server's
        do when its process exits: cleanup cancels their handlers, which count the socket
        gone a moment later. Before, a test saw the old socket counted and took it for the
        pool's new one (2026-11-23)."""
        deadline = time.monotonic() + RESTART_SOCKETS_SECONDS
        while any(browser.connections for browser in self.browsers.values()):
            if time.monotonic() > deadline:
                raise AssertionError(f"CDP sockets still open {RESTART_SOCKETS_SECONDS} s after the restart")
            await asyncio.sleep(0.01)

    def _call(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(60)

    async def _serve(self) -> None:
        app = web.Application()
        app.router.add_get("/", self.status)
        app.router.add_get("/ready", self.handle_ready)
        for slash in ("", "/"):   # Patchright asks for /json/version/
            app.router.add_get("/json/{endpoint:version|list}" + slash, self.main_json)
            app.router.add_get("/sessions/{key}/json/{endpoint:version|list}" + slash, self.task_json)
        app.router.add_get("/devtools/{path:.+}", self.main_devtools)
        app.router.add_post("/input", self.handle_input)
        app.router.add_post("/sessions/{key}/open", self.handle_open)
        app.router.add_post("/sessions/{key}/close", self.handle_close)
        app.router.add_post("/sessions/{key}/awake", self.handle_awake)
        app.router.add_post("/sessions/{key}/held", self.handle_held)
        app.router.add_get("/sessions/{key}/devtools/{path:.+}", self.task_devtools)
        self.runner = web.AppRunner(app, shutdown_timeout=1)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", self.port, reuse_address=True)
        for _ in range(50):
            try:
                await site.start()
                return
            except OSError:
                await asyncio.sleep(0.1)   # the old listener is still letting go of the port
        await site.start()

    async def _launch(self, key: str, profile: Path, egress: str) -> FakeBrowser:
        port = free_port()
        process = subprocess.Popen([
            chromium(), "--headless=new", f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
            "--no-first-run", "--use-mock-keychain", "--password-store=basic", "--no-sandbox",
            "--window-size=1280,800", *self.chromium_arguments, "about:blank",
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + CHROMIUM_START_SECONDS
        while True:
            try:
                await cdp.fetch_json(port, "version", timeout=1)
                break
            except (OSError, asyncio.TimeoutError, Exception):
                if time.monotonic() > deadline or process.poll() is not None:
                    process.kill()
                    raise web.HTTPServiceUnavailable(text=json.dumps({"error": f"{key} did not start"}))
                await asyncio.sleep(0.1)
        browser = FakeBrowser(key=key, process=process, port=port, profile=profile, egress=egress,
                              display=f":{100 + len(self.browsers)}")
        browser.rfb_socket = str(self.screens / f"{len(self.browsers)}-{port}")
        browser.screen = await asyncio.start_unix_server(self._screen, browser.rfb_socket)
        self.browsers[key] = browser
        return browser

    async def _screen(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(b"RFB 003.008\n")
        with contextlib.suppress(ConnectionError):
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        writer.close()

    async def _discard(self, key: str) -> None:
        browser = self.browsers.pop(key)
        if browser.running:
            # As the box does: Browser.close, so Chrome writes its profile, then the process.
            with contextlib.suppress(Exception):
                await cdp.request_close(browser.port)
            with contextlib.suppress(subprocess.TimeoutExpired):
                await asyncio.to_thread(browser.process.wait, CLOSE_SECONDS)
            if browser.running:
                browser.process.kill()
                await asyncio.to_thread(browser.process.wait)
        if browser.screen is not None:
            browser.screen.close()
        if key != "main":
            await asyncio.to_thread(shutil.rmtree, browser.profile, True)
            self.closed.append(key)

    def _running(self, key: str) -> FakeBrowser:
        browser = self.browsers.get(key)
        if browser is None or not browser.running:
            raise web.HTTPNotFound(text=json.dumps({"error": f"no session browser {key}"}),
                                   content_type="application/json")
        return browser

    # Routes

    def _has_token(self, request: web.Request) -> bool:
        """As the box's own check: no token file yet (the API has not started) lets nothing in."""
        if not self.token_file.exists():
            return False
        token = self.token_file.read_text().strip()
        return hmac.compare_digest(request.headers.get("Authorization", ""), f"Bearer {token}")

    def _refuse_without_token(self, request: web.Request) -> None:
        if not self._has_token(request):
            raise web.HTTPForbidden(text=json.dumps({"error": "the main browser is Stealthbox's own; open a browser of "
                                                              "your own with stealthbox open"}),
                                    content_type="application/json")

    def _api_only(self, request: web.Request) -> None:
        """As the box: listing, opening, closing and holding awake are the API's (the token)."""
        if not self._has_token(request):
            raise web.HTTPForbidden(text=json.dumps({"error": "this route takes the box's API token as a bearer "
                                                              "token"}), content_type="application/json")

    async def status(self, request: web.Request) -> web.Response:
        self._api_only(request)
        return web.json_response({"status": "ok", "processes": {
            key: {"port": browser.port, "display": browser.display, "rfb_socket": browser.rfb_socket,
                  "connections": browser.connections, "egress": browser.egress, "opened": browser.opened,
                  "held": browser.held, "idle_seconds": round(time.monotonic() - browser.last_active)}
            for key, browser in self.browsers.items() if browser.running}})

    async def handle_ready(self, request: web.Request) -> web.Response:
        main = self.browsers.get("main")
        ready = self.ready and main is not None and main.running
        return web.json_response({"ready": ready}, status=200 if ready else 503)

    async def _json(self, request: web.Request, browser: FakeBrowser, prefix: str) -> web.Response:
        data = await cdp.fetch_json(browser.port, request.match_info["endpoint"])
        return web.json_response(cdp.rewrite_socket_urls(data, f"ws://{request.host}/{prefix}devtools/"))

    async def main_json(self, request: web.Request) -> web.Response:
        self._refuse_without_token(request)
        return await self._json(request, self._running("main"), "")

    async def task_json(self, request: web.Request) -> web.Response:
        key = request.match_info["key"]
        self.json_reads[key] = self.json_reads.get(key, 0) + 1
        return await self._json(request, self._running(key), f"sessions/{key}/")

    async def _devtools(self, request: web.Request, browser: FakeBrowser) -> web.WebSocketResponse:
        client = web.WebSocketResponse(max_msg_size=0)
        await client.prepare(request)
        browser.connections += 1
        try:
            await self._proxy(client, f"ws://127.0.0.1:{browser.port}/devtools/{request.match_info['path']}",
                              browser)
        finally:
            browser.connections -= 1
        return client

    async def _proxy(self, client: web.WebSocketResponse, target_url: str, browser: FakeBrowser) -> None:
        """The box's CDP proxy, keeping each command a client sends (its method and params);
        one that wakes the browser counts it used."""
        commands = browser.commands
        async with aiohttp.ClientSession() as http:
            async with http.ws_connect(target_url, max_msg_size=0) as chrome:

                async def client_to_chrome() -> None:
                    async for message in client:
                        if message.type != aiohttp.WSMsgType.TEXT:
                            return
                        command = json.loads(message.data)
                        commands.append({"method": command.get("method"), "params": command.get("params", {})})
                        if cdp.WAKING_METHOD.search(message.data, 0, cdp.WAKING_METHOD_SPAN):
                            browser.last_active = time.monotonic()
                        await chrome.send_str(message.data)

                async def chrome_to_client() -> None:
                    async for message in chrome:
                        if message.type != aiohttp.WSMsgType.TEXT:
                            return
                        await client.send_str(message.data)
                both = [asyncio.create_task(client_to_chrome()), asyncio.create_task(chrome_to_client())]
                await asyncio.wait(both, return_when=asyncio.FIRST_COMPLETED)
                for task in both:
                    task.cancel()
        await client.close()

    async def main_devtools(self, request: web.Request) -> web.StreamResponse:
        self._refuse_without_token(request)
        return await self._devtools(request, self._running("main"))

    async def task_devtools(self, request: web.Request) -> web.StreamResponse:
        return await self._devtools(request, self._running(request.match_info["key"]))

    async def handle_open(self, request: web.Request) -> web.Response:
        self._api_only(request)
        key = request.match_info["key"]
        if not SESSION_KEY.match(key):
            return web.json_response({"error": "Invalid session key"}, status=400)
        body = await request.json() if request.can_read_body else {}
        self.opened.append((key, body))
        egress = body.get("egress") or self.egress_table.get(body.get("site"), "direct")
        browser = self.browsers.get(key)
        if browser is not None and browser.running:
            if browser.egress != egress:
                return web.json_response({"error": f"Session {key} runs on {browser.egress}, not {egress}"},
                                         status=409)
        else:
            if browser is not None:
                await self._discard(key)
            if len(self.open_keys()) >= self.task_browsers:
                return web.json_response({"error": "the most session browsers are open"}, status=503)
            profile = self.folder / "sessions" / key
            await asyncio.to_thread(copy_live_profile, self.browsers["main"].profile, profile)
            browser = await self._launch(key, profile, egress)
            self.most_open = max(self.most_open, len(self.open_keys()))
        return web.json_response({"session": key, "display": browser.display, "rfb_socket": browser.rfb_socket,
                                  "egress": browser.egress, "exit_ip": "192.0.2.1", "timezone": "UTC",
                                  "opened": browser.opened})

    async def handle_close(self, request: web.Request) -> web.Response:
        self._api_only(request)
        key = request.match_info["key"]
        if key not in self.browsers:
            return web.json_response({"session": key, "terminated": False})
        await self._discard(key)
        return web.json_response({"session": key, "terminated": True})

    async def handle_awake(self, request: web.Request) -> web.Response:
        self._api_only(request)
        awake = (await request.json())["awake"]
        self._running(request.match_info["key"]).awake.append(awake)
        return web.json_response({"awake": awake})

    async def handle_held(self, request: web.Request) -> web.Response:
        if not self._has_token(request):
            return web.json_response({"error": "this route takes the box's API token as a bearer token"}, status=403)
        held = (await request.json())["held"]
        self._running(request.match_info["key"]).held = held
        return web.json_response({"held": held})

    async def handle_input(self, request: web.Request) -> web.Response:
        body = await request.json()
        key = body.get("browser")
        if not isinstance(key, str):
            return web.json_response({"error": "browser is required"}, status=400)
        browser = self._running(key)
        pages = await cdp.fetch_json(browser.port, "list")
        if not any(page["id"] == body.get("target") and page["type"] == "page" for page in pages):
            return web.json_response({"error": f"browser {key} has no page {body.get('target')}"}, status=404)
        if browser.held:
            return web.json_response({"error": f"the owner has this browser: you handed it over (take it back "
                                               f"with `stealthbox take-back {key}`), or a question is waiting on "
                                               f"the owner (answer it once they are done)"}, status=409)
        browser.last_active = time.monotonic()
        self.inputs.append(body)
        return web.json_response({"ok": True, "origin": [0, 0], "zoom": 1.0, "actions": len(body["actions"]),
                                  "cursor": [0, 0]})


def copy_live_profile(source: Path, destination: Path) -> None:
    """A copy of a running browser's profile, as the box takes one: files Chrome replaces while
    the copy is made are tried again."""
    for attempt in range(5):
        shutil.rmtree(destination, ignore_errors=True)
        try:
            shutil.copytree(source, destination, symlinks=True, ignore=PROFILE_COPY_SKIPS)
            return
        except shutil.Error:
            time.sleep(0.1)
    shutil.copytree(source, destination, symlinks=True, ignore=PROFILE_COPY_SKIPS, dirs_exist_ok=True)
