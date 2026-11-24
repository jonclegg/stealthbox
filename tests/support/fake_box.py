"""The box's control server for tests: a real aiohttp server with the box's routes, whose
browsers are local headless Chromium processes (Patchright's), each with its own
remote-debugging port. The pool connects to it exactly as it connects in the box:
`POST /sessions/<key>/open`, then CDP through `/sessions/<key>/devtools/...`.

    box = FakeBox(tmp_path, token_file)       # starts the main browser; ready once it answers
    box.url                                   # http://127.0.0.1:<port>
    box.restart()                             # the control server restarts; the browsers stay
    box.stop()

What it does not do: displays, real input (`/input` is recorded and answers the cursor at
0, 0) and resting. The screen it serves for a live view, on a unix socket as the box's are,
is a stand-in that greets with RFB's version line and echoes what it is sent.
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
from stealthbox.box.browsers import PROFILE_COPY_SKIPS, TASK_KEY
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
    unattended: asyncio.Task | None = None
    awake: list[bool] = field(default_factory=list)
    commands: list[dict] = field(default_factory=list)   # every CDP command a client sent it, in order

    @property
    def running(self) -> bool:
        return self.process.poll() is None


class FakeBox:
    def __init__(self, folder: Path, token_file: Path, task_browsers: int = 3, ready: bool = True,
                 chromium_arguments: tuple[str, ...] = (), unattended_seconds: float = 0.0):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.token_file = Path(token_file)
        self.task_browsers = task_browsers
        self.chromium_arguments = chromium_arguments
        self.unattended_seconds = unattended_seconds
        self.ready = ready                       # a test makes a box that is still starting
        self.browsers: dict[str, FakeBrowser] = {}
        self.egress_table: dict[str, str] = {}   # site -> egress; others are "direct"
        self.opened: list[tuple[str, dict]] = []  # (key, body) of each open
        self.closed: list[str] = []
        self.inputs: list[dict] = []
        self.reports: list[dict] = []
        self.most_open = 0                       # the most task browsers open at once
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
        app.router.add_post("/awake", self.handle_awake)
        app.router.add_post("/sessions/{key}/open", self.handle_open)
        app.router.add_post("/sessions/{key}/close", self.handle_close)
        app.router.add_post("/sessions/{key}/awake", self.handle_awake)
        app.router.add_get("/sessions/{key}/devtools/{path:.+}", self.task_devtools)
        app.router.add_get("/egress", self.handle_egress)
        app.router.add_post("/egress/report", self.handle_report)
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
        if browser.unattended is not None:
            browser.unattended.cancel()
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

    async def status(self, request: web.Request) -> web.Response:
        return web.json_response({"status": "ok", "processes": {
            key: {"port": browser.port, "display": browser.display, "rfb_socket": browser.rfb_socket,
                  "connections": browser.connections, "egress": browser.egress} for key, browser in self.browsers.items() if browser.running}})

    async def handle_ready(self, request: web.Request) -> web.Response:
        main = self.browsers.get("main")
        ready = self.ready and main is not None and main.running
        return web.json_response({"ready": ready}, status=200 if ready else 503)

    async def _json(self, request: web.Request, browser: FakeBrowser, prefix: str) -> web.Response:
        data = await cdp.fetch_json(browser.port, request.match_info["endpoint"])
        return web.json_response(cdp.rewrite_socket_urls(data, f"ws://{request.host}/{prefix}devtools/"))

    async def main_json(self, request: web.Request) -> web.Response:
        return await self._json(request, self._running("main"), "")

    async def task_json(self, request: web.Request) -> web.Response:
        key = request.match_info["key"]
        self.json_reads[key] = self.json_reads.get(key, 0) + 1
        return await self._json(request, self._running(key), f"sessions/{key}/")

    async def _devtools(self, request: web.Request, browser: FakeBrowser) -> web.WebSocketResponse:
        client = web.WebSocketResponse(max_msg_size=0)
        await client.prepare(request)
        if browser.unattended is not None:
            browser.unattended.cancel()
            browser.unattended = None
        browser.connections += 1
        try:
            await self._proxy(client, f"ws://127.0.0.1:{browser.port}/devtools/{request.match_info['path']}",
                              browser.commands)
        finally:
            browser.connections -= 1
            if browser.key != "main" and not browser.connections and self.unattended_seconds:
                browser.unattended = asyncio.get_running_loop().create_task(self._close_unattended(browser))
        return client

    async def _proxy(self, client: web.WebSocketResponse, target_url: str, commands: list[dict]) -> None:
        """The box's CDP proxy, keeping each command a client sends (its method and params)."""
        async with aiohttp.ClientSession() as http:
            async with http.ws_connect(target_url, max_msg_size=0) as chrome:

                async def client_to_chrome() -> None:
                    async for message in client:
                        if message.type != aiohttp.WSMsgType.TEXT:
                            return
                        command = json.loads(message.data)
                        commands.append({"method": command.get("method"), "params": command.get("params", {})})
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

    async def _close_unattended(self, browser: FakeBrowser) -> None:
        await asyncio.sleep(self.unattended_seconds)
        if self.browsers.get(browser.key) is browser and not browser.connections:
            await self._discard(browser.key)

    async def main_devtools(self, request: web.Request) -> web.StreamResponse:
        return await self._devtools(request, self._running("main"))

    async def task_devtools(self, request: web.Request) -> web.StreamResponse:
        return await self._devtools(request, self._running(request.match_info["key"]))

    async def handle_open(self, request: web.Request) -> web.Response:
        key = request.match_info["key"]
        if not TASK_KEY.match(key):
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
                return web.json_response({"error": "the most task browsers are open"}, status=503)
            profile = self.folder / "sessions" / key
            await asyncio.to_thread(copy_live_profile, self.browsers["main"].profile, profile)
            browser = await self._launch(key, profile, egress)
            self.most_open = max(self.most_open, len(self.open_keys()))
        return web.json_response({"session": key, "display": browser.display, "rfb_socket": browser.rfb_socket,
                                  "egress": browser.egress, "exit_ip": "192.0.2.1", "timezone": "UTC"})

    async def handle_close(self, request: web.Request) -> web.Response:
        key = request.match_info["key"]
        if key not in self.browsers:
            return web.json_response({"session": key, "terminated": False})
        await self._discard(key)
        return web.json_response({"session": key, "terminated": True})

    async def handle_awake(self, request: web.Request) -> web.Response:
        awake = (await request.json())["awake"]
        self._running(request.match_info.get("key", "main")).awake.append(awake)
        return web.json_response({"awake": awake})

    async def handle_input(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.inputs.append(body)
        return web.json_response({"ok": True, "origin": [0, 0], "zoom": 1.0, "actions": len(body["actions"]),
                                  "cursor": [0, 0]})

    async def handle_egress(self, request: web.Request) -> web.Response:
        site = request.query["site"]
        egress = self.egress_table.get(site, "direct")
        return web.json_response({"site": site, "egress": egress, "reason": f"the test's table puts it on {egress}"})

    async def handle_report(self, request: web.Request) -> web.Response:
        token = self.token_file.read_text().strip()
        if not hmac.compare_digest(request.headers.get("Authorization", ""), f"Bearer {token}"):
            return web.json_response({"error": "the egress report takes the box's API token"}, status=401)
        report = await request.json()
        self.reports.append(report)
        return web.json_response({"verdict": {"outcome": "loaded"}, "site": report["site"],
                                  "egress": report["egress"], "reason": "test", "moved": False, "verify": None,
                                  "drop_cookies": [], "cookies_dropped": None})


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
