"""Fakes for the box's unit tests: a Chrome that answers /json and CDP sockets on a local
port, a process that runs until killed, and a launcher that starts fake Chromes."""

from __future__ import annotations

import asyncio
import itertools
import json
import subprocess
from pathlib import Path

from aiohttp import WSMsgType, web

from stealthbox.box.browsers import Browser
from stealthbox.box.displays import Display


class FakeProcess:
    _pids = itertools.count(40000)

    def __init__(self, args: list[str] | None = None):
        self.pid = next(self._pids)
        self.args = args or ["chrome"]
        self.returncode: int | None = None
        self.signals: list[str] = []

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.signals.append("terminate")
        self.returncode = -15

    def kill(self) -> None:
        self.signals.append("kill")
        self.returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        if self.returncode is None:
            raise subprocess.TimeoutExpired("fake", timeout)
        return self.returncode


class FakeChrome:
    """Chrome's DevTools endpoints, scripted. `answers` maps a method to its result (or a
    callable of the params); every message received is kept in `received`."""

    def __init__(self, pages: list[str] | None = None):
        self.pages = pages if pages is not None else ["AAAA1111"]
        self.answers: dict[str, object] = {}
        self.received: list[dict | bytes] = []
        self.closed_by_browser_close = asyncio.Event()
        self.silent = False
        self._released = asyncio.Event()
        self.on_close = lambda: None
        self.port = 0
        self._runner: web.AppRunner | None = None

    async def start(self) -> FakeChrome:
        app = web.Application()
        app.router.add_get("/json/version", self._version)
        app.router.add_get("/json/list", self._list)
        app.router.add_get("/devtools/{kind}/{id}", self._socket)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]
        return self

    async def stop(self) -> None:
        self._released.set()
        await self._runner.cleanup()

    def url(self, kind: str, target: str) -> str:
        return f"ws://127.0.0.1:{self.port}/devtools/{kind}/{target}"

    async def _version(self, request: web.Request) -> web.Response:
        if self.silent:
            await self._released.wait()
        return web.json_response({"Browser": "Chrome/156.0.8078.47",
                                  "webSocketDebuggerUrl": self.url("browser", "browser-guid")})

    async def _list(self, request: web.Request) -> web.Response:
        return web.json_response([{"id": page, "type": "page", "url": "about:blank",
                                   "webSocketDebuggerUrl": self.url("page", page)} for page in self.pages])

    async def _socket(self, request: web.Request) -> web.WebSocketResponse:
        socket = web.WebSocketResponse(max_msg_size=0)
        await socket.prepare(request)
        async for message in socket:
            if message.type == WSMsgType.BINARY:
                self.received.append(message.data)
                await socket.send_bytes(message.data)
                continue
            command = json.loads(message.data)
            self.received.append(command)
            if not isinstance(command, dict):
                continue
            if command.get("method") == "Browser.close":
                self.closed_by_browser_close.set()
                self.on_close()
                await socket.close()
                break
            answer = self.answers.get(command.get("method"), {})
            if callable(answer):
                answer = answer(command.get("params", {}))
            if isinstance(answer, Exception):
                await socket.send_str(json.dumps({"id": command["id"], "error": {"message": str(answer)}}))
            else:
                await socket.send_str(json.dumps({"id": command["id"], "result": answer}))
        return socket

    def methods(self) -> list[str]:
        return [message["method"] for message in self.received if isinstance(message, dict)]


class FakeLauncher:
    """Starts a FakeChrome for each browser; `launches` records what was asked."""

    def __init__(self, exit_ip: str = "198.51.100.14"):
        self.launches: list[dict] = []
        self.chromes: dict[str, FakeChrome] = {}
        self.exit_ip = exit_ip
        self.udp_answer = None
        self.closed = False
        self.started = False
        self.failure: Exception | None = None
        self.egress = None  # an Egress: the proxy is looked up at launch, as the real launcher does

    async def start(self) -> None:
        self.started = True

    async def close(self) -> None:
        self.closed = True
        for chrome in self.chromes.values():
            await chrome.stop()

    def on_gpu(self) -> bool:
        return False

    async def launch(self, key: str, seed: str, profile: Path, display: Display, egress: str) -> Browser:
        self.launches.append({"key": key, "seed": seed, "profile": profile, "display": display.number,
                              "egress": egress})
        if self.failure is not None:
            raise self.failure
        if self.egress is not None:
            await self.egress.proxy_url(egress)
        chrome = await FakeChrome().start()
        self.chromes[key] = chrome
        process = FakeProcess([f"--remote-debugging-port={chrome.port}", f"--user-data-dir={profile}"])
        chrome.on_close = lambda: setattr(process, "returncode", 0)
        return Browser(key, process, chrome.port, profile, display, seed, egress, self.exit_ip,
                       "America/New_York", "en-US")
