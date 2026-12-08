"""Task browsers on their own displays, restarts, users and ports, as the box runs them."""

from __future__ import annotations

import os
import signal
import socket
import struct
import subprocess
import time
import urllib.error
from pathlib import Path

import pytest

from box_support import BOX, box_get, box_post, main_status, send_input

pytestmark = pytest.mark.box

TASK = "s_boxtest"


def wait_until(condition, seconds=60.0, step=0.5):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if condition():
                return
        except (OSError, KeyError, urllib.error.URLError):
            pass
        time.sleep(step)
    raise AssertionError("timed out")


def pids_of(module: str) -> list[int]:
    found = subprocess.run(["pgrep", "-f", "--", f"-m {module}"], capture_output=True, text=True).stdout.split()
    return [int(pid) for pid in found]


def rfb_greeting(path: str) -> bytes:
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(5)
        connection.connect(path)
        return connection.recv(12)


def paste_over_rfb(path: str, text: str) -> None:
    """What the console does on a paste, the moment its viewer has connected: the text to the
    remote clipboard (ClientCutText), then Ctrl+V."""
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(5)
        connection.connect(path)

        def receive(size: int) -> bytes:
            data = b""
            while len(data) < size:
                chunk = connection.recv(size - len(data))
                assert chunk, "x11vnc closed the connection"
                data += chunk
            return data

        receive(12)
        connection.sendall(b"RFB 003.008\n")
        receive(receive(1)[0])
        connection.sendall(b"\x01")  # no authentication
        assert receive(4) == b"\x00\x00\x00\x00"
        connection.sendall(b"\x01")  # shared
        receive(20)
        receive(struct.unpack(">I", receive(4))[0])
        data = text.encode("latin-1")
        connection.sendall(struct.pack(">B3xI", 6, len(data)) + data)
        for keysym, down in ((0xFFE3, 1), (0x76, 1), (0x76, 0), (0xFFE3, 0)):
            connection.sendall(struct.pack(">BBxxI", 4, down, keysym))
        time.sleep(1)


def listening() -> dict[int, set[str]]:
    """Each listening TCP port and the addresses it listens on."""
    found: dict[int, set[str]] = {}
    for path, width in (("/proc/net/tcp", 8), ("/proc/net/tcp6", 32)):
        for line in Path(path).read_text().splitlines()[1:]:
            fields = line.split()
            if fields[3] != "0A":
                continue
            address, port = fields[1].split(":")
            found.setdefault(int(port, 16), set()).add(address)
    return found


def test_a_session_browser_runs_on_its_own_display_with_its_own_rfb_server(playwright, site, box_config):
    opened = box_post(f"/sessions/{TASK}/open")
    try:
        number = int(opened["display"].lstrip(":"))
        assert number > 99 and opened["rfb_socket"] == str(box_config.screens_dir / str(number))
        assert rfb_greeting(opened["rfb_socket"]).startswith(b"RFB 003.")
        geometry = subprocess.run(["xdotool", "getdisplaygeometry"], env={**os.environ, "DISPLAY": opened["display"]},
                                  capture_output=True, text=True, check=True).stdout.split()
        assert tuple(int(value) for value in geometry) == box_config.display
        browser = playwright.chromium.connect_over_cdp(f"{BOX}/sessions/{TASK}")
        page = browser.contexts[0].new_page()
        page.goto(site)
        page.bring_to_front()
        box = page.locator("#target").bounding_box()
        send_input(page, [{"type": "click", "x": box["x"] + 20, "y": box["y"] + 20}], browser=TASK)
        page.wait_for_function("recorded.some((event) => event.type === 'click' && event.trusted)")
        # The same machine as the main browser: the copy of its profile, its seed.
        status = box_get("/")["processes"]
        assert status[TASK]["seed"] == status["main"]["seed"] and status[TASK]["display"] == opened["display"]
        browser.close()
    finally:
        closed = box_post(f"/sessions/{TASK}/close")
    assert closed == {"session": TASK, "terminated": True}
    with pytest.raises(OSError):
        rfb_greeting(opened["rfb_socket"])
    assert not (box_config.browsers_dir / TASK).exists()


def test_session_browsers_opened_one_after_another_each_open():
    """Each opens on a new display; one launched before that display's openbox had claimed it
    failed to set one desktop, and 12 of 20 opens failed so on a mac-linux-gpu host (2026-12-07)."""
    for _ in range(10):
        opened = box_post(f"/sessions/{TASK}/open")
        try:
            desktops = subprocess.run(["xdotool", "get_num_desktops"], env={**os.environ, "DISPLAY": opened["display"]},
                                      capture_output=True, text=True, check=True).stdout.strip()
            assert desktops == "1"
        finally:
            box_post(f"/sessions/{TASK}/close")


def test_a_paste_from_a_viewer_that_just_connected_reaches_the_page(playwright):
    """x11vnc used to own the clipboard only 8 to 45 seconds after its first viewer came."""
    opened = box_post(f"/sessions/{TASK}/open")
    browser = playwright.chromium.connect_over_cdp(f"{BOX}/sessions/{TASK}")
    try:
        page = browser.contexts[0].new_page()
        page.set_content("<textarea id=field style='width:400px;height:200px'></textarea>")
        page.bring_to_front()
        box = page.locator("#field").bounding_box()
        send_input(page, [{"type": "click", "x": box["x"] + 20, "y": box["y"] + 20}], browser=TASK)
        page.wait_for_function("document.activeElement.id === 'field'")
        paste_over_rfb(opened["rfb_socket"], "pasted from the console")
        page.wait_for_function("document.querySelector('#field').value === 'pasted from the console'",
                               timeout=5000)
    finally:
        browser.close()
        box_post(f"/sessions/{TASK}/close")


def test_the_main_browser_survives_a_control_server_restart(box_config):
    before = main_status()
    [server] = pids_of("stealthbox.box.server")
    os.kill(server, signal.SIGKILL)
    wait_until(lambda: pids_of("stealthbox.box.server") not in ([], [server]) and box_get("/ready")["ready"])
    after = main_status()
    assert (after["pid"], after["port"], after["seed"]) == (before["pid"], before["port"], before["seed"])


def test_the_api_starts_again_when_it_dies():
    [api] = pids_of("stealthbox.api")
    os.kill(api, signal.SIGKILL)
    wait_until(lambda: pids_of("stealthbox.api") not in ([], [api]), seconds=30)
    wait_until(lambda: box_get("/v1/health", "http://127.0.0.1:8423")["ok"], seconds=60)


def test_the_box_is_ready_and_says_so(box_config):
    assert (box_config.run_dir / "ready").exists()
    assert box_get("/ready")["ready"] is True


def test_ports_are_bound_as_documented(box_config):
    ports = listening()
    everywhere = {"00000000", "00000000000000000000000000000000"}
    loopback = {"0100007F", "00000000000000000000000001000000"}
    # The control server and the API: published by Docker on the host's 127.0.0.1.
    assert ports[9222] & everywhere and ports[box_config.api_port] & everywhere
    # No display's RFB server listens on TCP at all: a page could reach 127.0.0.1.
    assert not [port for port in ports if 5900 <= port < 6000], ports
    # Every browser's own CDP port: this container only.
    main = main_status()
    assert ports[main["port"]] <= loopback
    exposed = {port for port, addresses in ports.items() if addresses & everywhere}
    assert exposed <= {9222, box_config.api_port}, exposed


def as_browser_user(argv: list[str]) -> bytes:
    """A command run as the browser user and group, as a page in Chrome would. Root in the
    box has no CAP_SYS_PTRACE (Docker drops it), so it may not read another user's
    /proc/<pid>/environ or fd links ("Permission denied"); nor may a process with the
    browser's uid but root's groups, since the kernel compares the gids too."""
    return subprocess.run(argv, user="browser", group="browser", extra_groups=[], capture_output=True,
                          check=True).stdout


def test_the_screens_are_root_s_alone(box_config):
    """The RFB servers have no password: Chrome's user may not even reach their sockets."""
    folder = box_config.screens_dir
    assert folder.stat().st_mode & 0o777 == 0o700 and folder.stat().st_uid == 0
    main_screen = str(folder / "99")
    assert rfb_greeting(main_screen).startswith(b"RFB 003.")
    with pytest.raises(subprocess.CalledProcessError) as refused:
        as_browser_user(["python3", "-c", f"import socket; socket.socket(socket.AF_UNIX).connect({main_screen!r})"])
    assert b"Permission denied" in refused.value.stderr


def test_chrome_runs_as_the_browser_user_without_the_boxs_settings():
    pid = main_status()["pid"]
    status = Path(f"/proc/{pid}/status").read_text()
    assert next(line for line in status.splitlines() if line.startswith("Uid:")).split()[1] == "1500"
    environment = as_browser_user(["cat", f"/proc/{pid}/environ"]).split(b"\0")
    names = {entry.split(b"=", 1)[0].decode() for entry in environment if entry}
    assert not any(name.startswith(("STEALTHBOX_", "COMPOSE_")) or "TOKEN" in name or "KEY" in name for name in names)
    assert {"DISPLAY", "HOME"} <= names
    arguments = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    assert b"--fury-fp-fd=3" in arguments and b"--start-maximized" in arguments
    # The core reads descriptor 3 to its end and closes it, and the number is then reused
    # (seen: /opt/fury/icudtl.dat), so what it holds now says nothing. The launcher
    # unlinked the config before the core started: no copy is left on disk.
    assert not list(Path("/tmp").glob("fury-config-*")), "the persona config is on no disk"
    descriptors = as_browser_user(["find", f"/proc/{pid}/fd", "-type", "l", "-printf", "%l\n"]).decode()
    assert not [link for link in descriptors.splitlines() if "fury-config-" in link and not link.endswith("(deleted)")]


def test_the_main_browsers_window_is_maximized_on_one_desktop():
    environment = {**os.environ, "DISPLAY": ":99"}
    desktops = subprocess.run(["xdotool", "get_num_desktops"], env=environment, capture_output=True, text=True,
                              check=True).stdout.strip()
    assert desktops == "1"
