"""What the handlers hold: the services the API is built from."""

from __future__ import annotations

import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import urlsplit

from aiohttp import web

from stealthbox.api.auth import COOKIE_NAME, ApiToken, ConsolePassword, Devices, hostname_of
from stealthbox.api.links import Links
from stealthbox.box.guards import host_is_loopback
from stealthbox.api.protocols import Smoke
from stealthbox.config import Config
from stealthbox.data import Data
from stealthbox.logins import Logins
from stealthbox.pool.types import Pool
from stealthbox.share import Share
from stealthbox.tasks.store import TaskStore


# C:\Users\... or C:/Users/...: the box's computer is Windows.
WINDOWS_PATH = re.compile(r"^[A-Za-z]:[\\/]")


@dataclass
class Context:
    config: Config
    data: Data
    store: TaskStore
    pool: Pool
    share: Share
    logins: Logins
    smoke: Smoke
    token: ApiToken
    password: ConsolePassword
    devices: Devices
    links: Links
    validate_key: Callable[[str, float], None]
    waiters: ThreadPoolExecutor          # requests that wait on a task: one thread each, kept off the event loop
    opens: ThreadPoolExecutor            # live views waiting for their browser to open

    def on_host(self, relative: PurePosixPath) -> str:
        """Where a path inside the data folder is on the computer the caller runs on, which
        may be Windows."""
        host = self.config.host_data_dir
        if host is None:
            return str(self.data.root.joinpath(*relative.parts))
        kind = PureWindowsPath if WINDOWS_PATH.match(host) else PurePosixPath
        return str(kind(host, *relative.parts))

    def handed_out(self, relative: PurePosixPath) -> str:
        """A path in the data folder the caller is told to open: the owner's, named as the
        caller's computer names it."""
        self.data.hand_to_owner(relative)
        return self.on_host(relative)

    def files_folder(self, task_id: str) -> str:
        """Where a task's saved files are, on the caller's computer."""
        return self.handed_out(PurePosixPath("tasks", task_id, "files"))

    def device_of(self, request: web.Request) -> dict | None:
        return self.devices.find(request.cookies.get(COOKIE_NAME), request.headers.get("Host"))

    def sign_in_device(self, request: web.Request, response: web.StreamResponse) -> None:
        """Give this browser a new device cookie."""
        token = self.devices.sign_in(request.headers.get("Host", ""), request.headers.get("User-Agent"))
        # Lax, not Strict: a link opened from Messages is a cross-site navigation, and Strict
        # would leave the cookie off it.
        response.set_cookie(COOKIE_NAME, token, max_age=self.config.device_days * 24 * 3600, path="/",
                            httponly=True, samesite="Lax", secure=self._reached_over_https(request))

    def set_password(self, password: str) -> None:
        """A new console password voids every link and signs every device out."""
        self.password.set(password)
        self.links.void()
        self.devices.sign_out_everyone()

    def key_page_hosts(self) -> set[str]:
        """The names the key page may be reached through besides this computer: the ones its
        link was made with. Another website that points its own name at this computer must
        not be able to swap in a key of its own."""
        addresses = [self.config.public_url, self.share.url]
        return {hostname_of(urlsplit(address).netloc) for address in addresses if address}

    def may_open_key_page(self, host_header: str | None) -> bool:
        return host_is_loopback(host_header) or hostname_of(host_header) in self.key_page_hosts()

    def _reached_over_https(self, request: web.Request) -> bool:
        host = request.headers.get("Host", "")
        public = self.config.public_url
        return (request.headers.get("X-Forwarded-Proto") == "https"
                or hostname_of(host).endswith(".trycloudflare.com")
                or (public is not None and public.startswith("https://") and urlsplit(public).netloc == host))


CONTEXT = web.AppKey("context", Context)
