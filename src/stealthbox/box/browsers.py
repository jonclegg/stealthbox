"""The box's browsers: the main browser on the saved profile, and the session browsers.

The main browser starts with the control server and is kept running. Its seed is kept
in its profile, so whoever keeps the profile keeps the machine: a fresh seed on every
launch would present a returning profile's cookies from a different device. Only
Stealthbox itself reaches it (with the API token): it is the home of the saved profile.

A session browser (POST /sessions/<key>/open) is a bot's own browser (its key is the
browser's id, `b_...`) or the smoke test's (`s_smoke.<id>`). It runs on a display of its
own, from a copy of the main profile with the main browser's seed: the same machine,
signed in where the main browser is. The copy is deleted when it closes. Each browser has
one egress for its life. The API decides when one closes; the box closes none by itself.

Browsers run in sessions of their own and outlive the control server; the record in
the run folder lets a restarted control server take them up again.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import aiohttp

from stealthbox.box import cdp, chrome, displays, input as native_input, processes
from stealthbox.box.displays import Display
from stealthbox.box.egress import PROXY, Egress
from stealthbox.box.geoip import GeoError, GeoIP
from stealthbox.box.persona import GPU, Catalogue, Host, PersonaError, Request, assemble, rendering_for
from stealthbox.box.processes import AdoptedProcess, Process
from stealthbox.box.proxy_relay import ProxyRelay
from stealthbox.box.udp_answer import UdpAnswer
from stealthbox.config import BoxConfig, proxy_needs_relay
from stealthbox.memory import MemoryReading

logger = logging.getLogger("stealthbox.box")

MAIN = "main"
# A bot's browser is its id, b_ and 22 letters and digits; a smoke test's is s_smoke.<id>.
# \Z, not $: $ matches before a final newline, which would go into a folder's name.
SESSION_KEY = re.compile(r"\A(?:b_[A-Za-z0-9]{22}|s_[A-Za-z0-9_.-]{1,120})\Z")
SEED = re.compile(r"\A[A-Za-z0-9_-]{1,128}\Z")
SEED_FILE = ".stealthbox-seed"
BASE_CDP_PORT = 5100
CDP_PORT_COUNT = 1000
RECORD = "browsers.json"
# The spare profile copy, in the browsers folder beside the session browsers' copies.
SPARE = ".spare"
SPARE_MAKING = ".spare-making"
# Browsers started ahead of time, handed to the next open on their egress: Chrome took 3 to
# 7 s to start on the Dell. One on the default egress, and one on the last other egress an
# open asked for (the owner switching to their Sweden proxy and back). Its key never matches SESSION_KEY, so no route reaches it, and
# it is left out of the status the API reads (the API closes box browsers no bot holds).
READY_PREFIX = "w_"
READY_RETRY_SECONDS = 60.0
# The spare copy and the ready browsers give way to the browsers in use: while memory is
# tight they are not made (ready browsers close), and only after this long without pressure
# again. On the Dell, with four browsers open, two ready ones and a copy filling the page
# cache in the container's 6 GB, the API refused a fifth browser (25% memory pressure).
CALM_SECONDS = 60.0
# Below the pressure line by this much RAM before they come back: their own memory pushed
# it over again, and they would close and start again every minute.
CALM_RAM_MARGIN = 0.15
# A spare copy or ready browser older than this is made again: a new browser gets the main
# browser's live cookies, but not its site data (local storage, IndexedDB) nor the cookies
# it has dropped since, and a ready browser keeps the exit IP and timezone it started on.
MADE_AHEAD_SECONDS = 1800.0
# Left out of a session browser's profile copy: caches the browser rebuilds, the open tabs
# (a session browser starts with a blank tab, not the main browser's), and the lock files
# that would tell Chrome the profile is in use.
PROFILE_COPY_SKIPS = shutil.ignore_patterns(
    "Cache", "Code Cache", "GPUCache", "CacheStorage", "Sessions", "component_crx_cache",
    "GrShaderCache", "GPUPersistentCache", "ShaderCache", "DawnWebGPUCache", "DawnGraphiteCache",
    "BrowserMetrics*", "Singleton*",
)
OPENBOX_SYSTEM_CONFIG = Path("/etc/xdg/openbox/rc.xml")
OPENBOX_CONFIG = Path("/root/.config/openbox/rc.xml")
RENDER_NODE = Path("/dev/dri/renderD128")
IMAGE_FONTS = Path("/usr/share/fonts")


class BrowserError(Exception):
    """A request the browsers cannot serve, with the HTTP status that says why."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


@dataclass
class Browser:
    key: str
    process: Process
    port: int
    profile: Path
    display: Display
    seed: str
    egress: str
    exit_ip: str
    timezone: str
    locale: str
    opened: float = field(default_factory=time.time)    # when it started, wall clock
    connections: int = 0
    last_used: float = field(default_factory=time.monotonic)
    # When a client last used it (a waking command, input), for resting.
    last_active: float = field(default_factory=time.monotonic)
    # Held awake by the API: it is working in it, or someone watches it.
    kept_awake: bool = False
    # The tabs frozen while it rests; empty while it is awake.
    frozen: list[str] = field(default_factory=list)
    rest_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # The owner has it in the console: input from outside (POST /input) is refused.
    held: bool = False

    @property
    def running(self) -> bool:
        return self.process.poll() is None

    @property
    def is_session(self) -> bool:
        return self.key != MAIN

    def markers(self) -> list[str]:
        """What the core's command line holds, to know it again after a restart."""
        return [f"--remote-debugging-port={self.port}", f"--user-data-dir={self.profile}"]

    def record(self) -> dict:
        return {
            "key": self.key, "pid": self.process.pid, "port": self.port, "profile": str(self.profile),
            "display": self.display.number, "seed": self.seed, "egress": self.egress, "exit_ip": self.exit_ip,
            "timezone": self.timezone, "locale": self.locale, "opened": self.opened,
            "display_processes": [{"pid": process.pid, "args": list(process.args)}
                                  for process in self.display.processes] if self.is_session else [],
        }

    def status(self) -> dict:
        return {
            "pid": self.process.pid, "port": self.port, "seed": self.seed, "connections": self.connections,
            "opened": self.opened, "held": self.held, "timezone": self.timezone, "locale": self.locale,
            "egress": self.egress, "exit_ip": self.exit_ip, "geoip": True, "display": self.display.name,
            "rfb_socket": str(self.display.rfb_socket), "resting": bool(self.frozen), "kept_awake": self.kept_awake,
            "idle_seconds": round(time.monotonic() - self.last_active),
        }


def persistent_seed(profile: Path) -> str:
    """The main browser's seed from its profile, made once."""
    path = profile / SEED_FILE
    if path.exists():
        seed = path.read_text().strip()
        if not SEED.match(seed):
            raise RuntimeError(f"invalid seed in {path}: {seed!r}")
        return seed
    seed = str(random.randint(10000, 99999))
    path.write_text(seed + "\n")
    logger.info("The main browser gets the seed %s (%s)", seed, path)
    return seed


def remove_tree(path: Path) -> None:
    """Delete a folder that may be gone already; any other failure (a permission, a busy
    file) is raised, never lost: a profile copy left behind fills the disk unseen."""
    if path.exists():
        shutil.rmtree(path)


def copy_profile(source: Path, destination: Path) -> None:
    remove_tree(destination)
    shutil.copytree(source, destination, symlinks=True, ignore=PROFILE_COPY_SKIPS, copy_function=copy_unless_gone)


def copy_unless_gone(source: str, destination: str) -> None:
    """The main browser keeps writing its profile while it is copied: it saves a file to a
    temporary name and renames it (.org.chromium.Chromium.*), so a file listed a moment ago
    may be gone. Such a file is not part of the profile and is left out; any other failure
    to copy is raised."""
    try:
        shutil.copy2(source, destination, follow_symlinks=False)
    except FileNotFoundError:
        if os.path.lexists(source):
            raise


UNIX_SOCKETS = Path("/proc/net/unix")
UNIX_CONNECTED = "03"


def connected_unix_sockets(table: str) -> set[str]:
    """The paths of unix sockets with a connection, from /proc/net/unix: an RFB server
    someone watches. A connection the server accepted carries its listener's path; the
    listener itself is unconnected (01)."""
    found = set()
    for line in table.splitlines()[1:]:
        fields = line.split()
        # Num RefCount Protocol Flags Type St Inode Path
        if len(fields) == 8 and fields[5] == UNIX_CONNECTED:
            found.add(fields[7])
    return found


def watched_screens() -> set[str]:
    return connected_unix_sockets(UNIX_SOCKETS.read_text())


async def cdp_answers(port: int, timeout: float) -> bool:
    try:
        await cdp.fetch_json(port, "version", timeout=timeout)
        return True
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
        return False


def hand_plan(process: subprocess.Popen, plan: dict) -> None:
    """The launcher reads its plan to the end, then the pipe closes."""
    process.stdin.write(json.dumps(plan).encode())
    process.stdin.close()


class Launcher:
    """Starts a browser's core for the persona, from the control server, as root."""

    def __init__(self, config: BoxConfig, geoip: GeoIP, egress: Egress, host: Host, catalogue: Catalogue):
        self.config = config
        self.geoip = geoip
        self.egress = egress
        self.host = host
        self.catalogue = catalogue
        self.relay: ProxyRelay | None = None
        self.udp_answer: UdpAnswer | None = None
        self._next_port = BASE_CDP_PORT

    async def start(self) -> None:
        """The proxy's relay (when it needs a login) and WebRTC answer, on fixed ports, so
        browsers an earlier control server started keep working."""
        proxy = self.config.proxy
        if proxy is None:
            return
        if proxy_needs_relay(proxy):
            self.relay = ProxyRelay(proxy)
            await self.relay.start(self.config.proxy_relay_port)
        if self.config.udp_answer:
            self.udp_answer = UdpAnswer(self.proxy_server(proxy))
            await self.udp_answer.start()

    async def close(self) -> None:
        if self.relay is not None:
            await self.relay.close()
        if self.udp_answer is not None:
            self.udp_answer.close()

    def proxy_server(self, proxy: str) -> str:
        """--proxy-server for a proxy: the local relay when it is the box's own and needs a
        login, which Chrome cannot send itself; else the proxy itself."""
        return self.relay.url if self.relay is not None and proxy == self.config.proxy else proxy

    def on_gpu(self) -> bool:
        return rendering_for(self.config.persona, self.host) == GPU

    def allocate_port(self) -> int:
        for _ in range(CDP_PORT_COUNT):
            port = self._next_port
            self._next_port = BASE_CDP_PORT + ((port - BASE_CDP_PORT + 1) % CDP_PORT_COUNT)
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                try:
                    probe.bind(("127.0.0.1", port))
                    return port
                except OSError:
                    continue
        raise BrowserError("no free port for Chrome's CDP", 503)

    async def launch(self, key: str, seed: str, profile: Path, display: Display, egress: str) -> Browser:
        started = time.monotonic()
        proxy = await self.egress.proxy_url(egress)
        try:
            place = await asyncio.to_thread(self.geoip.place, proxy)
        except GeoError as error:
            raise BrowserError(f"GeoIP resolution failed: {error}", 502) from error
        group = None
        # The WebRTC answer is set up for the box's own proxy: a named proxy's browser keeps
        # its UDP to the proxy, and gathers no WebRTC candidates.
        if egress == PROXY and self.udp_answer is not None:
            try:
                group = self.udp_answer.answer_with(place.exit_ip)
            except RuntimeError as error:
                raise BrowserError(f"WebRTC cannot be answered: {error}", 502) from error
        try:
            persona = assemble(Request(self.config.persona, seed, self.config.display, place.timezone, place.locale,
                                       place.geolocation, proxied=proxy is not None,
                                       udp_answered=group is not None), self.host, self.catalogue)
            chrome.check_rendering(persona)
        except (PersonaError, RuntimeError) as error:
            raise BrowserError(str(error), 500) from error
        launch = chrome.Launch(profile, self.allocate_port(), display.name, place.locale,
                               self.proxy_server(proxy) if proxy else None)
        await asyncio.to_thread(chrome.prepare_profile, profile, self.config.persona, persona)
        await self.reserve_desktop(persona.desktop, display.name)
        arguments = chrome.arguments(persona, self.config.persona, launch)
        plan = {"core": chrome.CORE, "arguments": arguments, "config": persona.config,
                "environment": chrome.environment(os.environ, launch, persona), "profile": str(profile),
                "group": group}
        logger.info("Launching %s: persona %s (%s), seed %s, port %d, %s via %s, %s, %s (%.1f s to find)", key,
                    persona.name, persona.rendering, seed, launch.port, egress, place.exit_ip, place.timezone,
                    place.locale, time.monotonic() - started)
        process = processes.start([sys.executable, "-m", "stealthbox.box.launcher"], stdin=subprocess.PIPE)
        try:
            await asyncio.to_thread(hand_plan, process, plan)
            if not await self.wait_for_cdp(process, launch.port):
                raise BrowserError("Chrome failed to start", 502)
            await cdp.focus_first_tab(launch.port)
        except (cdp.CdpError, aiohttp.ClientError, OSError, asyncio.TimeoutError) as error:
            await asyncio.to_thread(processes.stop, process)
            raise BrowserError(f"Chrome started but its first tab did not take the focus: {error}", 502) from error
        except BaseException:
            await asyncio.to_thread(processes.stop, process)
            raise
        self.egress.note_exit_ip(egress, place.exit_ip)
        return Browser(key, process, launch.port, profile, display, seed, egress, place.exit_ip, place.timezone,
                       place.locale)

    async def reserve_desktop(self, desktop: dict, display: str) -> None:
        """openbox's margins are the persona's menu bar and Dock (taskbar, panel), so the
        maximized window fills the persona's available area."""
        config = chrome.openbox_config(OPENBOX_SYSTEM_CONFIG.read_text(), desktop)
        await asyncio.to_thread(chrome.write_atomically, OPENBOX_CONFIG, config)
        # The openbox of this browser's display.
        reconfigure = await asyncio.create_subprocess_exec("openbox", "--reconfigure",
                                                           env={**os.environ, "DISPLAY": display})
        if await reconfigure.wait() != 0:
            raise BrowserError(f"openbox on {display} did not take its new desktop", 500)
        # The desktop count in rc.xml is read only when openbox starts; set it now.
        await native_input.run_xdotool(["set_num_desktops", "1"], display)

    async def wait_for_cdp(self, process: Process, port: int) -> bool:
        deadline = time.monotonic() + self.config.browser_start_seconds
        delay = 0.1
        while time.monotonic() < deadline:
            if process.poll() is not None:
                return False
            if await cdp_answers(port, 1.0):
                return True
            await asyncio.sleep(delay)
            delay = min(delay * 2, 1.0)
        return False



class Browsers:
    def __init__(self, config: BoxConfig, launcher: Launcher, egress: Egress,
                 memory: Callable[[], MemoryReading] | None = None):
        self.config = config
        self.memory = memory
        self._tight_until = 0.0
        self.launcher = launcher
        self.egress = egress
        self.browsers: dict[str, Browser] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        # Display numbers of session browsers, taken from the moment one is chosen: two
        # browsers opening at once both chose :100 while neither had started yet.
        self._displays: set[int] = set()
        # A copy of the main profile made ahead of time, so an open need not wait for one:
        # copying a 900 MB profile took 10 s of a 25 s open on the Dell. An opened browser
        # gets the main browser's live cookies (pool/browser.py); the rest of the copy is at
        # most MADE_AHEAD_SECONDS old.
        self._spare_ready = False
        self._spare_made = 0.0
        self._spare_making: asyncio.Task | None = None
        # The last egress other than the default an open asked for: a ready browser waits on it too.
        self._other_egress: str | None = None
        self._ready_making: asyncio.Task | None = None
        self._ready_making_egress: str | None = None
        self._ready_retry_after = 0.0

    def _lock(self, key: str) -> asyncio.Lock:
        return self._locks.setdefault(key, asyncio.Lock())

    @property
    def record_path(self) -> Path:
        return self.config.run_dir / RECORD

    def running(self, key: str) -> Browser | None:
        browser = self.browsers.get(key)
        return browser if browser is not None and browser.running else None

    # The main browser

    async def main(self) -> Browser:
        """The main browser, started if it is not running."""
        async with self._lock(MAIN):
            browser = self.browsers.get(MAIN)
            if browser is not None and browser.running:
                return browser
            if browser is not None:
                await self._discard(MAIN)
            profile = self.config.profile_dir
            profile.mkdir(parents=True, exist_ok=True)
            seed = self.config.fingerprint_seed or persistent_seed(profile)
            main_display = Display(displays.MAIN_DISPLAY,
                                   displays.rfb_socket(self.config.screens_dir, displays.MAIN_DISPLAY))
            browser = await self.launcher.launch(MAIN, seed, profile, main_display, self.egress.default())
            self.browsers[MAIN] = browser
            self.save()
            return browser

    async def ready(self) -> dict:
        """Whether the main browser is running and answers."""
        browser = self.running(MAIN)
        answering = browser is not None and await cdp_answers(browser.port, 5.0)
        return {"ready": answering, "browser": "answering" if answering else "running" if browser else "starting",
                "session_browsers": sum(1 for key, item in self.browsers.items()
                                        if item.is_session and item.running and not self.is_ready_browser(key))}

    # Session browsers

    async def open_session(self, key: str, egress: str) -> Browser:
        """A session's browser, started if it is not running, on this egress."""
        if not SESSION_KEY.match(key):
            raise BrowserError("Invalid session key", 400)
        # The copy is taken from the main profile, so it has to exist, seed included.
        main = await self.main()
        async with self._lock(key):
            browser = self.browsers.get(key)
            if browser is not None and browser.running:
                if browser.egress != egress:
                    raise BrowserError(f"Session {key} runs on {browser.egress}, not {egress}; "
                                       f"close it to start it on {egress}", 409)
                browser.last_used = time.monotonic()
                return browser
            if browser is not None:
                await self._discard(key)
            if egress != self.egress.default():
                self._other_egress = egress
            ready = await self._take_ready(key, egress)
            if ready is not None:
                return ready
            return await self._start_session(key, main, egress)

    async def _start_session(self, key: str, main: Browser, egress: str) -> Browser:
        """A new session browser: a copy of the main profile, a display of its own, the launch."""
        profile = self.config.browsers_dir / key
        started = time.monotonic()
        took_spare = await self._take_spare(profile)
        if not took_spare:
            await asyncio.to_thread(copy_profile, main.profile, profile)
        copied = time.monotonic()
        number = displays.lowest_free(self._displays)
        self._displays.add(number)
        try:
            display = await asyncio.to_thread(displays.start, number, self.config.display_size,
                                              self.launcher.on_gpu(), self.config.display_start_seconds,
                                              self.config.screens_dir)
        except BaseException:
            self._displays.discard(number)
            await asyncio.to_thread(remove_tree, profile)
            raise
        displayed = time.monotonic()
        try:
            # Launched as the main browser was, so both present the same machine.
            browser = await self.launcher.launch(key, main.seed, profile, display, egress)
        except BaseException:
            await asyncio.to_thread(displays.stop, display)
            self._displays.discard(number)
            await asyncio.to_thread(remove_tree, profile)
            raise
        self.browsers[key] = browser
        self.save()
        logger.info("Opened %s in %.1f s: profile %.1f s (%s), display %.1f s, launch %.1f s", key,
                    time.monotonic() - started, copied - started, "the spare" if took_spare else "copied",
                    displayed - copied, time.monotonic() - displayed)
        return browser

    async def _take_spare(self, profile: Path) -> bool:
        """Move the spare profile copy to `profile`, when one is ready or being made: a
        copy of its own beside the spare being made took 18 s on the Dell, the two copies
        slowing each other, where the spare was at most a copy away."""
        if self._spare_making is not None and not self._spare_making.done():
            # Its failure is its own (logged): the open copies the profile itself.
            await asyncio.wait([self._spare_making])
        if not self._spare_ready:
            return False
        await asyncio.to_thread(remove_tree, profile)
        # Checked again, and taken with no await between: another open may have taken it,
        # and keep_a_spare makes the next one as soon as the flag is down.
        if not self._spare_ready:
            return False
        self._spare_ready = False
        # A rename within one folder: no wait worth a thread.
        os.rename(self.config.browsers_dir / SPARE, profile)
        return True

    def memory_is_calm(self) -> bool | None:
        """True: no memory pressure now (as resting reads it: RAM or PSI) nor for CALM_SECONDS,
        and RAM CALM_RAM_MARGIN below it, so more may be made. False: tight, what was made
        ahead gives way. None: neither; what is made stays, nothing more is made."""
        reading = self.memory() if self.memory is not None else None
        if reading is not None and (reading.ram > self.config.rest_ram_pressure
                                    or reading.psi_some_10 > self.config.rest_psi_pressure):
            self._tight_until = time.monotonic() + CALM_SECONDS
        calm = time.monotonic() >= self._tight_until
        if calm and reading is not None and reading.ram > self.config.rest_ram_pressure - CALM_RAM_MARGIN:
            # Not tight, but too close to make more: what is ready stays.
            return None
        return calm

    def keep_a_spare(self) -> None:
        """Start making the spare profile copy, unless one is ready (and not too old) or
        being made."""
        if self.memory_is_calm() is not True:
            return
        if self._spare_making is not None and not self._spare_making.done():
            return
        if self._spare_ready and time.monotonic() - self._spare_made < MADE_AHEAD_SECONDS:
            return
        # Down before the copy starts: an open must not take the spare while it is replaced.
        self._spare_ready = False
        main = self.running(MAIN)
        if main is not None:
            self._spare_making = asyncio.create_task(self._make_spare(main.profile), name="spare-profile")

    async def _make_spare(self, source: Path) -> None:
        making = self.config.browsers_dir / SPARE_MAKING
        spare = self.config.browsers_dir / SPARE
        try:
            await asyncio.to_thread(copy_profile, source, making)
            await asyncio.to_thread(remove_tree, spare)
            await asyncio.to_thread(os.rename, making, spare)
            self._spare_made = time.monotonic()
        except OSError as error:
            # A background task's failure has no caller to reach: logged, and the next
            # keep_up pass tries again. Opens copy the profile themselves meanwhile.
            logger.warning("The spare profile copy failed: %s", error)
            await asyncio.to_thread(remove_tree, making)
            return
        self._spare_ready = True

    # The ready browser

    def is_ready_browser(self, key: str) -> bool:
        return key.startswith(READY_PREFIX)

    async def _take_ready(self, key: str, egress: str) -> Browser | None:
        """The ready browser on `egress`, now under `key`; None when there is none. One being
        started on it is waited for: it is closer than a launch of its own."""
        making = self._ready_making
        if making is not None and not making.done() and self._ready_making_egress == egress:
            # Its failure is its own (logged): the open launches a browser itself.
            await asyncio.wait([making])
        # Found and moved with no await between: another open may take it too.
        for ready_key, browser in list(self.browsers.items()):
            if self.is_ready_browser(ready_key) and browser.running and browser.egress == egress:
                del self.browsers[ready_key]
                browser.key = key
                browser.opened = time.time()
                browser.last_used = browser.last_active = time.monotonic()
                browser.kept_awake = False
                self.browsers[key] = browser
                self.save()
                logger.info("Opened %s: the ready browser %s, started ahead on %s", key, ready_key, egress)
                return browser
        return None

    def keep_a_ready_browser(self) -> None:
        """Start the next ready browser missing (on the default egress, then on the last other
        one asked for), one at a time. One on an egress no longer wanted, one too old, and all
        of them while memory is tight or the setting is off, are closed."""
        if self._ready_making is not None and not self._ready_making.done():
            return
        calm = self.memory_is_calm()
        wanted = [self.egress.default()] + [self._other_egress] * (self._other_egress is not None)
        if not self.config.ready_browser or calm is False or self.running(MAIN) is None:
            wanted = []
        readies = [browser for key, browser in self.browsers.items() if self.is_ready_browser(key)]
        stale = [browser.key for browser in readies
                 if browser.egress not in wanted or time.time() - browser.opened >= MADE_AHEAD_SECONDS]
        missing = [egress for egress in wanted
                   if not any(browser.running and browser.egress == egress and browser.key not in stale
                              for browser in readies)]
        if calm is not True or time.monotonic() < self._ready_retry_after:
            missing = []
        if not stale and not missing:
            return
        self._ready_making_egress = missing[0] if missing else None
        self._ready_making = asyncio.create_task(self._make_ready(self._ready_making_egress, stale),
                                                 name="ready-browser")

    async def _make_ready(self, egress: str | None, stale: list[str]) -> None:
        for key in stale:
            async with self._lock(key):
                if key in self.browsers:
                    # Shielded: cancelled at shutdown half way, the browser would be out of
                    # the list with its Chrome and display still running.
                    await asyncio.shield(self._discard(key))
        if egress is None:
            return
        key = READY_PREFIX + secrets.token_hex(8)
        try:
            async with self._lock(key):
                browser = await self._start_session(key, self.browsers[MAIN], egress)
        except Exception as error:
            # A background task's failure has no caller to reach: logged, tried again a
            # minute later (the other egress dropped). Opens launch browsers themselves meanwhile.
            logger.warning("The ready browser on %s did not start: %s", egress, error)
            if egress == self._other_egress:
                self._other_egress = None
            self._ready_retry_after = time.monotonic() + READY_RETRY_SECONDS
            return
        # Never rested: it is there to be handed over at once.
        browser.kept_awake = True

    async def close(self, key: str) -> bool:
        """Close a session's browser and delete its profile copy; whether one was open."""
        if not SESSION_KEY.match(key):
            raise BrowserError("Invalid session key", 400)
        async with self._lock(key):
            if key not in self.browsers:
                return False
            await self._discard(key)
            return True

    def session(self, key: str) -> Browser:
        """The session browser a /sessions/<key>/... request names; 404 unless it is open."""
        browser = self.running(key) if SESSION_KEY.match(key) else None
        if browser is None:
            raise BrowserError(f"no session browser {key}; POST /sessions/{key}/open", 404)
        return browser

    async def _discard(self, key: str) -> None:
        """Close a browser (if it runs) and give back what it held."""
        browser = self.browsers.pop(key)
        if browser.running:
            await self._close_browser(browser)
        if browser.is_session:
            await asyncio.to_thread(remove_tree, browser.profile)
            await asyncio.to_thread(displays.stop, browser.display)
            self._displays.discard(browser.display.number)
        self.save()

    async def _close_browser(self, browser: Browser) -> None:
        """Close Chrome the way closing its window does, so it writes its cookies and the
        rest of the profile first; terminate it only if that fails. Ended by SIGTERM, it
        lost the cookies of its last half minute or so (Chrome writes them to disk on a
        timer): a site signed in to just before a stop was signed out after."""
        try:
            await cdp.request_close(browser.port)
            await asyncio.to_thread(browser.process.wait, self.config.browser_close_seconds)
            return
        except (aiohttp.ClientError, OSError, KeyError, asyncio.TimeoutError, subprocess.TimeoutExpired) as error:
            logger.warning("Browser %s did not close cleanly (%s); terminating it", browser.key, error)
        await asyncio.to_thread(processes.stop, browser.process)

    # Clients

    def connect(self, browser: Browser) -> None:
        browser.connections += 1
        browser.last_used = time.monotonic()

    def disconnect(self, browser: Browser) -> None:
        browser.connections = max(0, browser.connections - 1)
        browser.last_used = time.monotonic()

    async def page_of(self, key: str, target: str) -> Browser:
        """The session browser `key`, when `target` is one of its pages; 404 otherwise."""
        browser = self.session(key)
        try:
            targets = await cdp.fetch_json(browser.port, "list")
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as error:
            if not browser.running or self.browsers.get(key) is not browser:
                raise BrowserError(f"no session browser {key}; POST /sessions/{key}/open", 404) from error
            raise BrowserError(f"browser {key} did not answer: {error}", 502) from error
        if not any(entry.get("id") == target and entry.get("type") == "page" for entry in targets):
            raise BrowserError(f"browser {key} has no page {target}; its pages are in /sessions/{key}/json/list", 404)
        browser.last_used = time.monotonic()
        return browser

    # Watching

    async def keep_up(self) -> None:
        """Keep the main browser running, and give back what dead session browsers held."""
        while True:
            for key, browser in list(self.browsers.items()):
                if browser.is_session and not browser.running and not self._lock(key).locked():
                    logger.warning("Session browser %s exited", key)
                    async with self._lock(key):
                        if self.browsers.get(key) is browser:
                            await self._discard(key)
            if self.running(MAIN) is None and not self._lock(MAIN).locked():
                try:
                    await self.main()
                except BrowserError as error:
                    logger.error("The main browser did not start: %s; trying again", error)
            self.keep_a_spare()
            self.keep_a_ready_browser()
            await asyncio.sleep(self.config.rest_check_seconds)

    async def watch_for_hangs(self) -> None:
        """Kill a Chrome that has answered nothing for hung_seconds, so it starts again
        (the main browser keeps its profile). Chrome stopped answering under memory
        pressure and stayed that way for three hours, every client getting 502, until
        someone restarted the container."""
        unanswered: dict[int, float] = {}
        while True:
            await asyncio.sleep(self.config.hang_check_seconds)
            await self.check_for_hangs(unanswered)

    async def check_for_hangs(self, unanswered: dict[int, float]) -> None:
        """One pass. `unanswered` maps a Chrome's pid to when it first did not answer."""
        running = {browser.process.pid: browser for browser in list(self.browsers.values()) if browser.running}
        for pid in set(unanswered) - set(running):
            del unanswered[pid]
        for pid, browser in running.items():
            if await cdp_answers(browser.port, self.config.hang_check_timeout_seconds):
                unanswered.pop(pid, None)
                continue
            since = unanswered.setdefault(pid, time.monotonic())
            if time.monotonic() - since >= self.config.hung_seconds:
                logger.error("Browser %s (pid %d) has answered nothing for %d s; killing it",
                             browser.key, pid, self.config.hung_seconds)
                browser.process.kill()
                del unanswered[pid]

    # The record, for a restarted control server

    def save(self) -> None:
        self.config.run_dir.mkdir(parents=True, exist_ok=True)
        records = [browser.record() for browser in self.browsers.values() if browser.running]
        chrome.write_atomically(self.record_path, json.dumps(records))

    async def adopt(self) -> None:
        """Take up the browsers an earlier control server left running; stop what is left
        of the rest."""
        if not self.record_path.exists():
            return
        for record in json.loads(self.record_path.read_text()):
            profile = Path(record["profile"])
            markers = [f"--remote-debugging-port={record['port']}", f"--user-data-dir={profile}"]
            core = AdoptedProcess.find(record["pid"], markers)
            display_processes = [AdoptedProcess.find(item["pid"], item["args"]) for item in record["display_processes"]]
            whole = core is not None and all(process is not None for process in display_processes)
            if not whole:
                logger.warning("Browser %s did not survive the control server's restart", record["key"])
                for process in [core, *display_processes]:
                    if process is not None:
                        await asyncio.to_thread(processes.stop, process)
                if record["key"] != MAIN:
                    await asyncio.to_thread(remove_tree, profile)
                    displays.remove_stale_locks(record["display"])
                    displays.rfb_socket(self.config.screens_dir, record["display"]).unlink(missing_ok=True)
                continue
            display = Display(record["display"], displays.rfb_socket(self.config.screens_dir, record["display"]),
                              display_processes)
            browser = Browser(record["key"], core, record["port"], profile, display, record["seed"],
                              record["egress"], record["exit_ip"], record["timezone"], record["locale"],
                              record["opened"])
            browser.kept_awake = self.is_ready_browser(browser.key)
            self.browsers[browser.key] = browser
            if browser.is_session:
                self._displays.add(display.number)
            if browser.egress == "proxy" and self.launcher.udp_answer is not None:
                self.launcher.udp_answer.answer_with(browser.exit_ip)
            self.egress.note_exit_ip(browser.egress, browser.exit_ip)
            logger.info("Took up browser %s (pid %d, port %d)", browser.key, core.pid, browser.port)
        self.save()

    async def shutdown(self) -> None:
        """Close every browser: session browsers together, then the main one, which holds the
        profile that outlives this: one after another, several browsers could outlast
        the container's stop grace."""
        made_ahead = [task for task in (self._spare_making, self._ready_making) if task is not None]
        for task in made_ahead:
            task.cancel()
        await asyncio.gather(*made_ahead, return_exceptions=True)
        tasks = [key for key in self.browsers if key != MAIN]
        await asyncio.gather(*(self._discard(key) for key in tasks))
        if MAIN in self.browsers:
            await self._discard(MAIN)
        await self.launcher.close()

    def status(self) -> dict:
        browsers = {key: browser.status() for key, browser in self.browsers.items()
                    if browser.running and not self.is_ready_browser(key)}
        return {"status": "ok", "active": len(browsers),
                "rest_seconds": self.config.rest_seconds,
                "processes": browsers}
