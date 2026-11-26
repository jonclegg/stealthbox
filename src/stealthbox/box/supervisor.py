"""The box's first process under tini: `python -m stealthbox.box.supervisor`.

In order: clear what a previous container left, check that a catalogue machine has the
display's size and the Windows TCP handshake's settings, set the container's clock, install the persona's fonts, prepare the profile,
fetch Widevine, start the main display (X server, window manager, RFB server), then the
control server and the API. It restarts the control server and the API whenever they
exit, writes <run>/ready once the main browser and the API answer, and stops the box
when the main display's processes die. SIGTERM stops everything, browsers first.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import aiohttp

from stealthbox.box import displays, processes
from stealthbox.box.browsers import RENDER_NODE, remove_tree
from stealthbox.box.chrome import BROWSER_HOME, BROWSER_USER, CORE
from stealthbox.box.persona import GPU, Catalogue, Host, PersonaError, choose_machine, detect_gpu, rendering_for
from stealthbox.config import BoxConfig

logger = logging.getLogger("stealthbox.box")

BOX_FILES = Path("/opt/stealthbox")
FONT_CONFIGS = BOX_FILES / "fonts"
WINDOWS_SYN = BOX_FILES / "windows-syn.nft"
# A Mac host's fonts, mounted read-only by box/compose.yml's mac host kinds.
MAC_FONTS = Path("/usr/local/share/fonts/host-system")
FONT_FILES = {".ttf", ".ttc", ".otf", ".dfont"}
WIDEVINE_HINT = "latest-component-updated-widevine-cdm"
WIDEVINE_LOG = Path("/tmp/widevine-fetch.log")


class SupervisorError(RuntimeError):
    """The box cannot start as it is set up; the message says what to change."""


def clear_previous_run(config: BoxConfig, x_root: Path = Path("/tmp")) -> None:
    """Nothing of a previous container's processes survives it, but /tmp and /run are
    not tmpfs: its record of browsers, task profile copies and X locks are still there,
    and an X server refuses to start over its lock."""
    remove_tree(config.run_dir)
    config.run_dir.mkdir(parents=True)
    # Only root may enter: the RFB sockets in it have no password, and Chrome runs as another user.
    config.screens_dir.mkdir(mode=0o700)
    config.screens_dir.chmod(0o700)
    remove_tree(config.browsers_dir)
    config.browsers_dir.mkdir(parents=True)
    for lock in [*x_root.glob(".X*-lock"), *(x_root / ".X11-unix").glob("X*")]:
        lock.unlink(missing_ok=True)


def check_persona(config: BoxConfig, catalogue: Catalogue | None = None) -> None:
    """A macOS or Windows persona is a catalogue machine whose screen is the display: a
    display none has stops the box here, not at every launch."""
    if config.persona == "linux":
        return
    try:
        choose_machine(catalogue or Catalogue.load(), config.persona, 0, config.display)
    except PersonaError as error:
        raise SupervisorError(str(error)) from error


def check_tcp_fingerprint(config: BoxConfig, sysctls: Path = Path("/proc/sys/net/ipv4"),
                          load: Callable[[Path], None] | None = None) -> None:
    """The Windows persona on a Linux host, TCP handshake included: the kernel's side comes
    from compose's sysctls, and nft puts the SYN's options in Windows' order. Without the
    sysctls the rule matches no SYN and every connection quietly stays Linux's, so a
    missing setting stops the box here."""
    if config.tcp_fingerprint != "windows":
        return
    ttl = (sysctls / "ip_default_ttl").read_text().strip()
    timestamps = (sysctls / "tcp_timestamps").read_text().strip()
    receive_buffer = (sysctls / "tcp_rmem").read_text().split()[2]
    if (ttl, timestamps, receive_buffer) != ("129", "0", "16000000"):
        raise SupervisorError("STEALTHBOX_TCP_FINGERPRINT=windows needs the windows host kind's sysctls in "
                              f"box/compose.yml (ip_default_ttl {ttl}, tcp_timestamps {timestamps}, "
                              f"tcp_rmem max {receive_buffer})")
    (load or load_nft)(WINDOWS_SYN)


def load_nft(path: Path) -> None:
    result = subprocess.run(["nft", "-f", str(path)], capture_output=True, text=True)
    if result.returncode != 0:
        raise SupervisorError(f"nft could not load {path} (does the box have NET_ADMIN?): {result.stderr.strip()}")


def set_timezone(timezone: str | None, zoneinfo: Path = Path("/usr/share/zoneinfo"), etc: Path = Path("/etc")) -> None:
    """The container's clock (logs, file times). The browser's timezone is its exit IP's."""
    if timezone is None:
        return
    zone = zoneinfo / timezone
    if not zone.exists():
        raise SupervisorError(f"the timezone {timezone} is not installed ({zone}); set TZ to one that is")
    localtime = etc / "localtime"
    localtime.unlink(missing_ok=True)
    localtime.symlink_to(zone)
    (etc / "timezone").write_text(timezone + "\n")


def install_fonts(persona: str, configs: Path = FONT_CONFIGS, etc_fonts: Path = Path("/etc/fonts"),
                  mac_fonts: Path = MAC_FONTS, browser_home: Path = Path(BROWSER_HOME),
                  run: Callable[[list[str]], None] | None = None) -> None:
    """The persona's fontconfig: Windows' core fonts from open stand-ins
    (windows-fonts.conf), a stock Ubuntu desktop's families and rendering
    (linux-fonts.conf and Ubuntu's CJK aliases), or a Mac's generic families from the
    Mac's own fonts (mac-fonts.conf)."""
    run = run or (lambda argv: subprocess.run(argv, check=True, capture_output=True))
    if persona == "windows":
        shutil.copyfile(configs / "windows-fonts.conf", etc_fonts / "local.conf")
    elif persona == "linux":
        shutil.copyfile(configs / "linux-fonts.conf", etc_fonts / "local.conf")
        shutil.copyfile(configs / "ubuntu-cjk-aliases.conf", etc_fonts / "conf.d" / "30-cjk-aliases.conf")
    else:
        if not any(path.suffix.lower() in FONT_FILES for path in mac_fonts.rglob("*") if path.is_file()):
            raise SupervisorError(f"the macOS persona needs a Mac's fonts in {mac_fonts}: on a Mac they are "
                                  "/System/Library/Fonts; elsewhere set STEALTHBOX_MAC_FONTS to a copy of them")
        shutil.copyfile(configs / "mac-fonts.conf", etc_fonts / "local.conf")
        # system-ui is Chrome's UI font on Linux, which it takes from GTK; Chrome runs as
        # the browser user, so its GTK reads that home.
        settings = browser_home / ".config" / "gtk-3.0"
        settings.mkdir(parents=True, exist_ok=True)
        (settings / "settings.ini").write_text("[Settings]\ngtk-font-name=.SF NS 13\n")
        run(["chown", "-R", f"{BROWSER_USER}:{BROWSER_USER}", str(browser_home / ".config")])
    run(["fc-cache", "-f"])


def prepare_profile(profile: Path) -> None:
    """The profile's folder, without the lock files a Chrome killed with the container
    left: they would tell the next Chrome the profile is in use."""
    profile.mkdir(parents=True, exist_ok=True)
    for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        (profile / name).unlink(missing_ok=True)


def fetch_widevine(profile: Path, seconds: float, core: str = CORE) -> bool:
    """Google Chrome ships with the Widevine CDM; the core downloads it as a component
    into the profile, and Linux Chrome loads a CDM only when it starts. A new box's
    browser started before the download, so its pages saw no Widevine (the detector's
    "no Widevine") until a restart. Fetch it once, before the first launch, in a
    throwaway profile, and move it into the profile; session browsers copy the profile and
    get it too. Whether the profile has it now; the box starts either way, and Chrome
    downloads it later for its next start."""
    hint = profile / "WidevineCdm" / WIDEVINE_HINT
    if hint.is_file():
        return True
    with tempfile.TemporaryDirectory() as scratch:
        scratch = Path(scratch)
        downloaded = scratch / "WidevineCdm" / WIDEVINE_HINT
        WIDEVINE_LOG.unlink(missing_ok=True)  # this fetch's output only
        fetcher = processes.start([core, "--headless=new", "--no-sandbox", "--no-first-run",
                                   f"--user-data-dir={scratch}", "--component-updater=fast-update",
                                   "about:blank"], log=WIDEVINE_LOG)
        try:
            deadline = time.monotonic() + seconds
            while not downloaded.is_file() and time.monotonic() < deadline and fetcher.poll() is None:
                time.sleep(0.5)
        finally:
            # All of it, not just the main process: its helpers still write to the scratch
            # profile as it ends, and deleting the profile under them failed.
            processes.stop_group(fetcher)
        if not downloaded.is_file():
            logger.warning("The Widevine CDM did not download in %d s (%s); "
                           "pages see none until it does", seconds, WIDEVINE_LOG)
            return False
        version = Path(json.loads(downloaded.read_text())["Path"]).name
        target = profile / "WidevineCdm" / version
        target.parent.mkdir(parents=True, exist_ok=True)
        remove_tree(target)
        shutil.move(str(scratch / "WidevineCdm" / version), target)
        hint.write_text(json.dumps({"Path": str(target)}, separators=(",", ":")))
    logger.info("Widevine CDM %s fetched into the profile", version)
    return True


@dataclass
class Service:
    """A process the supervisor keeps running."""
    name: str
    argv: list[str]
    process: asyncio.subprocess.Process | None = None
    starts: int = 0


async def answers(url: str, seconds: float) -> bool:
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=seconds)) as http:
            async with http.get(url) as answer:
                return answer.status == 200
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
        return False


class Supervisor:
    def __init__(self, config: BoxConfig, prepare: list[Callable[[], object]],
                 start_display: Callable[[], displays.Display], services: list[Service],
                 ready_checks: list[Callable[[], Awaitable[bool]]]):
        self.config = config
        self.prepare = prepare
        self.start_display = start_display
        self.services = services
        self.ready_checks = ready_checks
        self.display: displays.Display | None = None
        self.stopping = asyncio.Event()
        self.failure: str | None = None

    @classmethod
    def for_image(cls, config: BoxConfig) -> Supervisor:
        on_gpu = rendering_for(config.persona, Host(os.uname().machine, detect_gpu(RENDER_NODE), frozenset())) == GPU
        prepare = [
            lambda: clear_previous_run(config),
            lambda: check_persona(config),
            lambda: check_tcp_fingerprint(config),
            lambda: set_timezone(config.container_timezone),
            lambda: install_fonts(config.persona),
            lambda: prepare_profile(config.profile_dir),
            lambda: fetch_widevine(config.profile_dir, config.widevine_seconds),
        ]
        python = [sys.executable, "-X", "faulthandler", "-u", "-m"]
        services = [Service("control server", [*python, "stealthbox.box.server"]),
                    # The API once aborted in native code (heap corruption, cause not
                    # found) and the container stayed up with no API until someone
                    # restarted it; faulthandler prints every thread's stack when that happens.
                    Service("api", [*python, "stealthbox.api"])]
        ready = [lambda: answers(f"http://127.0.0.1:{config.port}/ready", config.ready_check_seconds),
                 lambda: answers(f"http://127.0.0.1:{config.api_port}/v1/health", config.ready_check_seconds)]
        return cls(config, prepare,
                   lambda: displays.start(displays.MAIN_DISPLAY, config.display_size, on_gpu,
                                          config.display_start_seconds, config.screens_dir),
                   services, ready)

    async def run(self) -> int:
        """Start the box, watch it, and stop it; the exit status."""
        loop = asyncio.get_running_loop()
        for number in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(number, self.stopping.set)
        try:
            for step in self.prepare:
                step()
            self.display = self.start_display()
            logger.info("Display %s is up", self.display.name)
        except (SupervisorError, displays.DisplayError) as error:
            logger.error("%s", error)
            if self.display is not None:
                displays.stop(self.display)
            return 1
        keepers = [asyncio.create_task(self.keep(service), name=service.name) for service in self.services]
        watchers = [asyncio.create_task(self.watch_display(), name="display"),
                    asyncio.create_task(self.announce_ready(), name="ready")]
        await self.stopping.wait()
        for watcher in watchers:
            watcher.cancel()
        await self.stop_services()
        for keeper in keepers:
            keeper.cancel()
        await asyncio.gather(*keepers, *watchers, return_exceptions=True)
        await asyncio.to_thread(displays.stop, self.display)
        if self.failure:
            logger.error("Stopped: %s", self.failure)
            return 1
        return 0

    async def keep(self, service: Service) -> None:
        """Run a service, and start it again whenever it exits."""
        while not self.stopping.is_set():
            service.process = await asyncio.create_subprocess_exec(*service.argv, start_new_session=True)
            service.starts += 1
            logger.info("Started the %s (pid %d)", service.name, service.process.pid)
            code = await service.process.wait()
            if self.stopping.is_set():
                return
            logger.error("The %s exited with status %s; starting it again", service.name, code)
            await asyncio.sleep(self.config.restart_delay_seconds)

    async def watch_display(self) -> None:
        """The main browser cannot run without its display: when a display process dies
        the box stops, and Docker starts it again."""
        while True:
            for process in self.display.processes:
                if process.poll() is not None:
                    self.failure = f"display process {process.args[0]} exited with status {process.returncode}"
                    self.stopping.set()
                    return
            await asyncio.sleep(1)

    async def announce_ready(self) -> None:
        """<run>/ready once every check answers: the main browser, then the API."""
        for check in self.ready_checks:
            while not await check():
                await asyncio.sleep(1)
        (self.config.run_dir / "ready").write_text(json.dumps({"ready": True, "time": time.time()}))
        logger.info("The box is ready")

    async def stop_services(self) -> None:
        """The API first, then the control server, which closes every browser so each
        writes its profile."""
        for service in reversed(self.services):
            process = service.process
            if process is None or process.returncode is not None:
                continue
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), self.config.stop_seconds)
            except asyncio.TimeoutError:
                logger.error("The %s did not stop in %d s; killing it", service.name, self.config.stop_seconds)
                process.kill()
                await process.wait()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s supervisor %(levelname)s %(message)s",
                        datefmt="%H:%M:%S")
    config = BoxConfig.from_environment()
    sys.exit(asyncio.run(Supervisor.for_image(config).run()))


if __name__ == "__main__":
    main()
