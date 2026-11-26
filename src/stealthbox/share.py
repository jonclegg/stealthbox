"""`stealthbox share`: a Cloudflare quick tunnel to the API, so the console opens from any device.

Starting it runs `cloudflared tunnel --url http://127.0.0.1:<port>` as a child process and
reads the address it prints. That address changes every start. Every link the API hands
out starts from `Share.base_url`, in this order: the owner's own address (STEALTHBOX_URL),
the share's address, else this computer.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence

from stealthbox.config import Config

# `api.trycloudflare.com` is the service cloudflared asks for a tunnel, and shows up in its
# error lines; it is not a tunnel's address.
ADDRESS = re.compile(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com")
INSTALL_DOCUMENT = "https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/"


class ShareFailed(Exception):
    def __init__(self, message: str, next_step: str | None):
        super().__init__(message)
        self.next_step = next_step


class Share:
    def __init__(self, config: Config, command: Sequence[str] = ("cloudflared",)):
        self.config = config
        self.command = tuple(command)
        self.process: asyncio.subprocess.Process | None = None
        self.address: str | None = None
        self.draining: asyncio.Task | None = None
        # One start or stop at a time: a second `stealthbox share` while the first waits on
        # cloudflared gets the first's address, not a second tunnel that unshare never stops.
        self.lock = asyncio.Lock()

    @property
    def url(self) -> str | None:
        """The tunnel's address while it is running."""
        if self.process is not None and self.process.returncode is None:
            return self.address
        return None

    def base_url(self) -> str:
        """Where a person opens links from: the owner's address, the share's, or this computer."""
        port = self.config.api_port if self.config.host_api_port is None else self.config.host_api_port
        return self.config.public_url or self.url or f"http://127.0.0.1:{port}"

    def console_link(self, browser: str) -> str:
        """The console, open at a bot's browser."""
        return f"{self.base_url()}/console#{browser}"

    async def start(self) -> str:
        """Start the tunnel, or return the one already running (or starting)."""
        async with self.lock:
            return await self._start()

    async def _start(self) -> str:
        if self.url is not None:
            return self.url
        try:
            process = await asyncio.create_subprocess_exec(
                *self.command, "tunnel", "--url", f"http://127.0.0.1:{self.config.api_port}",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        except FileNotFoundError as error:
            raise ShareFailed(f"{self.command[0]} is not installed: Stealthbox's image has it, and anywhere else it "
                              f"comes from {INSTALL_DOCUMENT}", None) from error
        try:
            address = await asyncio.wait_for(self._read_address(process), self.config.share_start_seconds)
        except asyncio.TimeoutError as error:
            await self._end(process)
            raise ShareFailed(f"cloudflared gave no address in {self.config.share_start_seconds:.0f} seconds; check "
                              f"that this computer can reach the internet",
                              "stealthbox share") from error
        except ShareFailed:
            await self._end(process)
            raise
        self.process, self.address = process, address
        # Its output goes on after the address; unread, the pipe would fill and stop it.
        self.draining = asyncio.create_task(self._drain(process))
        return address

    async def stop(self) -> bool:
        """Stop the tunnel, after a start in progress. True if one was running."""
        async with self.lock:
            process, self.process, self.address = self.process, None, None
            if process is None or process.returncode is not None:
                return False
            await self._end(process)
            return True

    async def _read_address(self, process: asyncio.subprocess.Process) -> str:
        assert process.stdout is not None
        while line := await process.stdout.readline():
            found = ADDRESS.search(line.decode(errors="replace"))
            if found:
                return found.group(0)
        raise ShareFailed(f"cloudflared stopped (exit code {await process.wait()}) before it gave an address",
                          "stealthbox share")

    async def _drain(self, process: asyncio.subprocess.Process) -> None:
        assert process.stdout is not None
        while await process.stdout.readline():
            pass

    async def _end(self, process: asyncio.subprocess.Process) -> None:
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), self.config.share_stop_seconds)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
