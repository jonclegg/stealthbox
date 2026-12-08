"""A browser's display: its X server, its window manager and its RFB server.

The main browser draws on :99; each session browser on a display of its own (:100, :101,
...), with its own pointer, keyboard and live view. Display :N's RFB server listens on a
unix socket, <run>/screens/N, and on no TCP port: it has no password, and a page in any
browser in the box could reach a port on 127.0.0.1 (the RFB library answers WebSocket
handshakes too) and watch or drive the display. The screens folder is root's alone, and
Chrome runs as the browser user. The API, root in the box, carries a socket to the console
over a WebSocket.

For the Linux and macOS personas on a host whose GPU the container was given, a headless
Weston renders on that GPU and a rootful Xwayland on it is the X server: X clients get
DRI3, so Chrome's ANGLE renders through Mesa on the real GPU as a Linux desktop's Chrome
does. Xvfb cannot hand out hardware GL (Mesa answers it with llvmpipe). xdotool,
openbox, the RFB server and screenshots work on the rootful Xwayland as on Xvfb.
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from stealthbox.box import processes
from stealthbox.box.processes import Process

MAIN_DISPLAY = 99
X_SOCKETS = Path("/tmp/.X11-unix")


class DisplayError(RuntimeError):
    """A display did not start."""


def rfb_socket(screens: Path, number: int) -> Path:
    """Where display :number's RFB server listens, in the screens folder."""
    return screens / str(number)


@dataclass
class Display:
    number: int
    rfb_socket: Path
    # Stopped in this order: the RFB server, the window manager, the X server(s).
    processes: list[Process] = field(default_factory=list)

    @property
    def name(self) -> str:
        return f":{self.number}"


def x_server_command(number: int, size: str) -> list[str]:
    """-noreset, for this X server and Xwayland: by default an X server resets when its last
    client disconnects, and refuses new clients for that moment. The check that the display
    answers was its first client, so it reset as openbox connected, and openbox exited
    ("Failed to open the display"): about one session browser in twenty failed to open
    (2026-12-07)."""
    return ["Xvfb", f":{number}", "-screen", "0", f"{size}x24", "-nolisten", "tcp", "-noreset"]


def xwayland_command(number: int, size: str) -> list[str]:
    """-ac: any local client, as Xvfb lets in. Rootful Xwayland otherwise admits only its
    own user, and refused the API ("Authorization required": no screenshots)."""
    return ["Xwayland", f":{number}", "-geometry", size, "-nolisten", "tcp", "-ac", "-noreset"]


def rfb_server_command(number: int, socket_path: Path) -> list[str]:
    """x11vnc on a unix socket only. `-rfbport 0` turns its IPv4 listener off and
    `-rfbportv6 0` its IPv6 one: the image's x11vnc listens on IPv6 as well by default, and
    on the linux host kind's IPv6 network it served the display with no password on
    [::]:5900 (`-noipv6` left that listener open)."""
    return ["x11vnc", "-display", f":{number}", "-forever", "-shared", "-nopw", "-unixsock", str(socket_path),
            "-rfbport", "0", "-rfbportv6", "0", "-quiet"]


def rfb_server_environment() -> dict[str, str]:
    """x11vnc makes the window that owns the clipboard only 8 to 45 seconds after its first
    viewer connects, in case a login screen would kill it. Until then a paste from the console
    "set" the clipboard with no owner, and x11vnc then believed it owned it, so Ctrl+V in the
    browser pasted nothing for as long as the viewer stayed. There is no login screen here."""
    return {**os.environ, "X11VNC_AVOID_WINDOWS": "never"}


def remove_stale_locks(number: int) -> None:
    """Left by an X server that was killed or a container that restarted (/tmp is not a
    tmpfs): the X server refuses to start over its lock, and every launch then died with
    "Missing X server"."""
    for stale in (Path(f"/tmp/.X{number}-lock"), X_SOCKETS / f"X{number}"):
        stale.unlink(missing_ok=True)


def start_gpu_x_server(number: int, size: str, seconds: float) -> list[Process]:
    """Headless Weston on the GPU and a rootful Xwayland on it; [Xwayland, Weston]."""
    runtime = Path(f"/tmp/xdg-{number}")
    runtime.mkdir(mode=0o700, exist_ok=True)
    socket = f"wayland-{number}"
    width, height = size.split("x")
    environment = {**os.environ, "XDG_RUNTIME_DIR": str(runtime)}
    weston = processes.start(["weston", "--backend=headless", "--renderer=gl", f"--width={width}",
                              f"--height={height}", f"--socket={socket}", "--idle-time=0"],
                             environment, log=Path(f"/tmp/weston-{number}.log"))
    deadline = time.monotonic() + seconds
    while not (runtime / socket).is_socket():
        if weston.poll() is not None or time.monotonic() > deadline:
            processes.stop(weston)
            raise DisplayError(f"weston for :{number} did not start (/tmp/weston-{number}.log)")
        time.sleep(0.2)
    xwayland = processes.start(xwayland_command(number, size), {**environment, "WAYLAND_DISPLAY": socket})
    return [xwayland, weston]


def answers(number: int) -> bool:
    return subprocess.run(["xdotool", "getdisplaygeometry"], env={**os.environ, "DISPLAY": f":{number}"},
                          capture_output=True).returncode == 0


def window_manager_answers(number: int) -> bool:
    """openbox has claimed display :number and says it supports EWMH desktops, which
    `xdotool get_num_desktops` checks before it reads them."""
    return subprocess.run(["xdotool", "get_num_desktops"], env={**os.environ, "DISPLAY": f":{number}"},
                          capture_output=True).returncode == 0


def start(number: int, size: str, on_gpu: bool, seconds: float, screens: Path) -> Display:
    """Start display :number and wait until it answers, then its window manager and wait
    until it has claimed the display, then its RFB server. Polled rather than slept:
    openbox started before X was ready failed to connect and never retried, and
    --start-maximized was then a silent no-op for the container's whole life."""
    remove_stale_locks(number)
    socket_path = rfb_socket(screens, number)
    # Left by an RFB server that was killed: x11vnc cannot listen over it.
    socket_path.unlink(missing_ok=True)
    x_servers = start_gpu_x_server(number, size, seconds) if on_gpu else [processes.start(x_server_command(number, size))]
    display = Display(number, socket_path, list(x_servers))
    deadline = time.monotonic() + seconds
    while not answers(number):
        if time.monotonic() > deadline or any(process.poll() is not None for process in x_servers):
            stop(display)
            raise DisplayError(f"X server :{number} did not start")
        time.sleep(0.2)
    environment = {**os.environ, "DISPLAY": display.name}
    # Window manager first: Chrome's --start-maximized is a no-op without one.
    window_manager_log = Path(f"/tmp/openbox-{number}.log")
    # This display's openbox only: an earlier one's lines would mislead.
    window_manager_log.unlink(missing_ok=True)
    window_manager = processes.start(["openbox"], environment, log=window_manager_log)
    display.processes.insert(0, window_manager)
    # Polled too: a browser launched before openbox had claimed the display could not set
    # one desktop ("Your windowmanager claims not to support _NET_NUMBER_OF_DESKTOPS"), and
    # 12 of 20 session browsers failed to open so on a mac-linux-gpu host (2026-12-07).
    deadline = time.monotonic() + seconds
    while not window_manager_answers(number):
        if time.monotonic() > deadline or window_manager.poll() is not None:
            stop(display)
            # Its own words, in the box's log: the next display of that number empties the file.
            said = window_manager_log.read_text(errors="replace").strip()[-500:] if window_manager_log.exists() else ""
            raise DisplayError(f"openbox on :{number} did not start: {said or 'it said nothing'}")
        time.sleep(0.05)
    rfb_server = processes.start(rfb_server_command(number, socket_path), rfb_server_environment())
    display.processes.insert(0, rfb_server)
    return display


def stop(display: Display) -> None:
    for process in display.processes:
        processes.stop(process)
    remove_stale_locks(display.number)
    display.rfb_socket.unlink(missing_ok=True)


def lowest_free(taken: set[int]) -> int:
    """The lowest display number above the main one that no browser has."""
    number = MAIN_DISPLAY + 1
    while number in taken:
        number += 1
    return number
