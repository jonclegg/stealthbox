"""The supervisor: what it prepares, the order it starts things in, what it restarts, when
the box is ready, and how it stops."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest

from stealthbox.box import displays, supervisor
from stealthbox.box.supervisor import Service, Supervisor, SupervisorError
from stealthbox.config import BoxConfig

FONT_CONFIGS = Path(__file__).resolve().parents[2] / "box" / "fonts"

SERVICE = """
import signal, sys, time
name, log, exit_code = sys.argv[1], sys.argv[2], int(sys.argv[3])
def stop(*_):
    with open(log, "a") as handle:
        handle.write(name + " stopped\\n")
    sys.exit(0)
signal.signal(signal.SIGTERM, stop)
with open(log, "a") as handle:
    handle.write(name + " started\\n")
if exit_code >= 0:
    sys.exit(exit_code)
while True:
    time.sleep(0.02)
"""


@pytest.fixture
def config(tmp_path):
    return BoxConfig(data_dir=tmp_path / "data", run_dir=tmp_path / "run", browsers_dir=tmp_path / "browsers",
                     profile_dir=tmp_path / "profile", restart_delay_seconds=0.05, stop_seconds=5)


def service(name, log, exit_code=-1):
    return Service(name, [sys.executable, "-c", SERVICE, name, str(log), str(exit_code)])


def lines(log: Path) -> list[str]:
    return log.read_text().splitlines() if log.exists() else []


async def until(condition, seconds=10.0):
    for _ in range(int(seconds / 0.02)):
        if condition():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("timed out")


class DisplayProcess:
    args = ["Xvfb", ":99"]

    def __init__(self):
        self.returncode = None

    def poll(self):
        return self.returncode


async def test_the_box_starts_in_order_restarts_the_api_and_stops_browsers_last(config, tmp_path, monkeypatch):
    log = tmp_path / "services.log"
    events = []
    spawned = []
    real_exec = asyncio.create_subprocess_exec

    async def spawn(*argv, **kwargs):
        spawned.append(argv[3])
        events.append(f"start {argv[3]}")
        return await real_exec(*argv, **kwargs)

    monkeypatch.setattr(supervisor.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(displays, "stop", lambda display: events.append("display stopped"))
    ready = {"control": False}

    async def control_ready():
        return ready["control"]

    async def api_health():
        return True

    def start_display():
        events.append("display")
        return displays.Display(99, config.screens_dir / "99", [DisplayProcess()])

    found = Supervisor(config, [lambda: events.append("clear"), lambda: events.append("tcp"),
                                lambda: events.append("timezone"), lambda: events.append("fonts"),
                                lambda: events.append("profile"), lambda: events.append("widevine")],
                       start_display, [service("control", log), service("api", log, exit_code=3)],
                       [control_ready, api_health])
    config.run_dir.mkdir(parents=True)
    running = asyncio.create_task(found.run())
    await until(lambda: found.services[1].starts >= 3)
    assert events[:9] == ["clear", "tcp", "timezone", "fonts", "profile", "widevine", "display", "start control",
                          "start api"]
    assert found.services[0].starts == 1, "the control server runs on while the API is restarted"
    assert not (config.run_dir / "ready").exists(), "not ready before the main browser answers"
    ready["control"] = True
    await until(lambda: (config.run_dir / "ready").exists())
    assert json.loads((config.run_dir / "ready").read_text())["ready"] is True
    found.stopping.set()
    assert await running == 0
    assert [line for line in lines(log) if line.endswith("stopped")] == ["control stopped"]
    assert events[-1] == "display stopped"


async def test_the_api_stops_before_the_control_server(config, tmp_path):
    log = tmp_path / "services.log"

    async def ready():
        return True

    found = Supervisor(config, [], lambda: displays.Display(99, config.screens_dir / "99", [DisplayProcess()]),
                       [service("control", log), service("api", log)], [ready])
    config.run_dir.mkdir(parents=True)
    running = asyncio.create_task(found.run())
    await until(lambda: lines(log).count("control started") == 1 and lines(log).count("api started") == 1)
    found.stopping.set()
    original_stop = displays.stop
    try:
        displays.stop = lambda display: None
        assert await running == 0
    finally:
        displays.stop = original_stop
    assert [line for line in lines(log) if line.endswith("stopped")] == ["api stopped", "control stopped"]


async def test_a_dead_display_stops_the_box(config, tmp_path, monkeypatch):
    log = tmp_path / "services.log"
    display_process = DisplayProcess()
    monkeypatch.setattr(displays, "stop", lambda display: None)

    async def ready():
        return False

    found = Supervisor(config, [], lambda: displays.Display(99, config.screens_dir / "99", [display_process]), [service("control", log)], [ready])
    running = asyncio.create_task(found.run())
    await until(lambda: "control started" in lines(log))
    display_process.returncode = 1
    assert await asyncio.wait_for(running, 10) == 1
    assert "control stopped" in lines(log)
    assert "Xvfb" in found.failure


async def test_a_box_that_cannot_be_prepared_starts_nothing(config, tmp_path):
    def wrong():
        raise SupervisorError("STEALTHBOX_TCP_FINGERPRINT=windows needs the sysctls")

    started = []
    found = Supervisor(config, [wrong], lambda: started.append("display"), [service("api", tmp_path / "log")], [])
    assert await found.run() == 1
    assert started == [] and not (tmp_path / "log").exists()


def test_a_previous_containers_leftovers_are_cleared(config, tmp_path):
    (config.run_dir).mkdir(parents=True)
    (config.run_dir / "browsers.json").write_text("[]")
    (config.run_dir / "ready").write_text("{}")
    (config.browsers_dir / "s_old" / "Default").mkdir(parents=True)
    x_root = tmp_path / "tmp"
    (x_root / ".X11-unix").mkdir(parents=True)
    for name in (".X99-lock", ".X100-lock", ".X11-unix/X99", ".X11-unix/X100"):
        (x_root / name).write_text("")
    supervisor.clear_previous_run(config, x_root)
    assert list(config.run_dir.iterdir()) == [config.screens_dir] and list(config.browsers_dir.iterdir()) == []
    # The displays' RFB sockets have no password: only root, not Chrome's user, may enter.
    assert list(config.screens_dir.iterdir()) == [] and config.screens_dir.stat().st_mode & 0o777 == 0o700
    assert sorted(path.name for path in x_root.rglob("*")) == [".X11-unix"]


def sysctls(tmp_path, ttl, timestamps, maximum):
    folder = tmp_path / "ipv4"
    folder.mkdir(exist_ok=True)
    (folder / "ip_default_ttl").write_text(f"{ttl}\n")
    (folder / "tcp_timestamps").write_text(f"{timestamps}\n")
    (folder / "tcp_rmem").write_text(f"4096\t131072\t{maximum}\n")
    return folder


def test_a_display_no_catalogue_machine_has_stops_the_box(tmp_path):
    supervisor.check_persona(BoxConfig(data_dir=tmp_path, persona="macos", display_size="2880x1800"))
    supervisor.check_persona(BoxConfig(data_dir=tmp_path, persona="linux", display_size="1280x800"))
    with pytest.raises(SupervisorError, match="STEALTHBOX_DISPLAY_SIZE"):
        supervisor.check_persona(BoxConfig(data_dir=tmp_path, persona="macos", display_size="1920x1080"))


def test_the_windows_handshake_needs_its_sysctls(tmp_path):
    loaded = []
    config = BoxConfig(data_dir=tmp_path, tcp_fingerprint="windows")
    supervisor.check_tcp_fingerprint(config, sysctls(tmp_path, 129, 0, 16000000), loaded.append)
    assert loaded == [supervisor.WINDOWS_SYN]
    with pytest.raises(SupervisorError, match="ip_default_ttl 64, tcp_timestamps 1, tcp_rmem max 6291456"):
        supervisor.check_tcp_fingerprint(config, sysctls(tmp_path, 64, 1, 6291456), loaded.append)
    supervisor.check_tcp_fingerprint(BoxConfig(data_dir=tmp_path), tmp_path / "absent", loaded.append)
    assert loaded == [supervisor.WINDOWS_SYN]


def test_the_container_clock_is_set_from_tz(tmp_path):
    zoneinfo, etc = tmp_path / "zoneinfo", tmp_path / "etc"
    (zoneinfo / "Europe").mkdir(parents=True)
    (zoneinfo / "Europe" / "Berlin").write_text("TZif")
    etc.mkdir()
    supervisor.set_timezone("Europe/Berlin", zoneinfo, etc)
    assert (etc / "localtime").resolve() == (zoneinfo / "Europe" / "Berlin").resolve()
    assert (etc / "timezone").read_text() == "Europe/Berlin\n"
    with pytest.raises(SupervisorError, match="Mars/Olympus"):
        supervisor.set_timezone("Mars/Olympus", zoneinfo, etc)
    supervisor.set_timezone(None, tmp_path / "none", tmp_path / "none")


@pytest.fixture
def font_folders(tmp_path):
    etc = tmp_path / "fonts"
    (etc / "conf.d").mkdir(parents=True)
    mac, home = tmp_path / "host-system", tmp_path / "home"
    mac.mkdir()
    home.mkdir()
    return etc, mac, home


@pytest.mark.parametrize("persona, installed", [
    ("windows", {"local.conf": "windows-fonts.conf"}),
    ("linux", {"local.conf": "linux-fonts.conf", "conf.d/30-cjk-aliases.conf": "ubuntu-cjk-aliases.conf"}),
])
def test_each_persona_gets_its_fontconfig(font_folders, persona, installed):
    etc, mac, home = font_folders
    ran = []
    supervisor.install_fonts(persona, FONT_CONFIGS, etc, mac, home, ran.append)
    for target, source in installed.items():
        assert (etc / target).read_bytes() == (FONT_CONFIGS / source).read_bytes()
    assert ran == [["fc-cache", "-f"]]


def test_the_macos_persona_needs_a_macs_fonts(font_folders):
    etc, mac, home = font_folders
    (mac / "README").write_text("not a font")
    with pytest.raises(SupervisorError, match="Mac's fonts"):
        supervisor.install_fonts("macos", FONT_CONFIGS, etc, mac, home, lambda argv: None)
    (mac / "Supplemental").mkdir()
    (mac / "Supplemental" / "Helvetica.ttc").write_text("font")
    ran = []
    supervisor.install_fonts("macos", FONT_CONFIGS, etc, mac, home, ran.append)
    assert (etc / "local.conf").read_bytes() == (FONT_CONFIGS / "mac-fonts.conf").read_bytes()
    assert (home / ".config" / "gtk-3.0" / "settings.ini").read_text() == "[Settings]\ngtk-font-name=.SF NS 13\n"
    assert ran == [["chown", "-R", "browser:browser", str(home / ".config")], ["fc-cache", "-f"]]


def test_the_profile_loses_a_dead_chromes_locks(tmp_path):
    profile = tmp_path / "profile"
    profile.mkdir()
    for name in ("SingletonLock", "SingletonSocket", "SingletonCookie", "Local State"):
        (profile / name).write_text("")
    supervisor.prepare_profile(profile)
    assert [path.name for path in profile.iterdir()] == ["Local State"]


FAKE_CORE = """#!{python}
import json, os, sys, time
profile = next(argument.split("=", 1)[1] for argument in sys.argv if argument.startswith("--user-data-dir="))
assert "--headless=new" in sys.argv and "--component-updater=fast-update" in sys.argv
version = os.path.join(profile, "WidevineCdm", "4.10.2830.0")
os.makedirs(os.path.join(version, "_platform_specific"))
open(os.path.join(version, "manifest.json"), "w").write("{{}}")
open(os.path.join(profile, "WidevineCdm", "latest-component-updated-widevine-cdm"), "w").write(
    json.dumps({{"Path": version}}))
time.sleep(60)
"""


def test_widevine_is_fetched_into_the_profile_before_the_first_launch(tmp_path):
    core = tmp_path / "chrome"
    core.write_text(FAKE_CORE.format(python=sys.executable))
    core.chmod(0o755)
    profile = tmp_path / "profile"
    profile.mkdir()
    assert supervisor.fetch_widevine(profile, 20, str(core))
    hint = profile / "WidevineCdm" / "latest-component-updated-widevine-cdm"
    assert hint.read_text() == f'{{"Path":"{profile / "WidevineCdm" / "4.10.2830.0"}"}}'
    assert (profile / "WidevineCdm" / "4.10.2830.0" / "manifest.json").exists()
    assert supervisor.fetch_widevine(profile, 20, "/no/core/needed")


# The core's helpers (zygotes, the network service) outlive its main process for a
# moment and write to the profile meanwhile: this one for a second after SIGTERM.
FAKE_CORE_WITH_HELPER = """#!{python}
import json, os, signal, sys, time
profile = next(argument.split("=", 1)[1] for argument in sys.argv if argument.startswith("--user-data-dir="))
if os.fork() == 0:
    stopping = []
    signal.signal(signal.SIGTERM, lambda *_: stopping.append(True))
    while not stopping:
        time.sleep(0.01)
    default = os.path.join(profile, "Default")
    for number in range(100):
        os.makedirs(default, exist_ok=True)
        open(os.path.join(default, f"file-{{number}}"), "w").write("x")
        time.sleep(0.01)
    open({finished!r}, "w").write("")
    os._exit(0)
version = os.path.join(profile, "WidevineCdm", "4.10.2830.0")
os.makedirs(os.path.join(version, "_platform_specific"))
open(os.path.join(version, "manifest.json"), "w").write("{{}}")
open(os.path.join(profile, "WidevineCdm", "latest-component-updated-widevine-cdm"), "w").write(
    json.dumps({{"Path": version}}))
time.sleep(60)
"""


def test_widevine_waits_for_the_cores_helpers_before_it_deletes_the_scratch_profile(tmp_path):
    finished = tmp_path / "helper-finished"
    core = tmp_path / "chrome"
    core.write_text(FAKE_CORE_WITH_HELPER.format(python=sys.executable, finished=str(finished)))
    core.chmod(0o755)
    profile = tmp_path / "profile"
    profile.mkdir()
    assert supervisor.fetch_widevine(profile, 20, str(core))
    assert finished.exists()
    assert (profile / "WidevineCdm" / "4.10.2830.0" / "manifest.json").exists()


def test_a_widevine_that_does_not_come_leaves_the_box_starting(tmp_path):
    core = tmp_path / "chrome"
    core.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(60)\n")
    core.chmod(0o755)
    profile = tmp_path / "profile"
    profile.mkdir()
    assert supervisor.fetch_widevine(profile, 0.5, str(core)) is False
    assert not (profile / "WidevineCdm").exists()


def test_the_image_supervisor_runs_the_control_server_and_the_api_under_faulthandler(tmp_path):
    found = Supervisor.for_image(BoxConfig(data_dir=tmp_path))
    assert [service.name for service in found.services] == ["control server", "api"]
    assert [service.argv[1:] for service in found.services] == [
        ["-X", "faulthandler", "-u", "-m", "stealthbox.box.server"], ["-X", "faulthandler", "-u", "-m", "stealthbox.api"]]
    assert len(found.prepare) == 7 and len(found.ready_checks) == 2


def test_the_launcher_child_is_importable_without_the_control_servers_dependencies():
    child = subprocess.run([sys.executable, "-X", "importtime", "-c", "import stealthbox.box.launcher"],
                           capture_output=True, text=True, check=True)
    imported = child.stderr
    for heavy in ("aiohttp", "geoip2", "httpx", "stealthbox_botcheck"):
        assert f" {heavy}" not in imported, f"the launcher imports {heavy}"
