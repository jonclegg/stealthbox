"""Starting a core: the plan the control server prepares, and the launcher that hands the
core its config on descriptor 3 and drops to the browser user."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from stealthbox.box import browsers as browsers_module, chrome, launcher
from stealthbox.box.browsers import BrowserError, Launcher
from stealthbox.box.displays import Display
from stealthbox.box.egress import Egress
from stealthbox.box.geoip import GeoError, Place
from stealthbox.box.persona import Catalogue, Host
from stealthbox.config import BoxConfig
from tests.support.box.fakes import FakeChrome


def test_the_config_is_on_descriptor_3_and_nowhere_on_disk():
    child = subprocess.run([sys.executable, "-c", (
        "import os, json\n"
        "from stealthbox.box.launcher import hand_over\n"
        "hand_over({'schema_version': 1, 'locale': {'timezone': 'Europe/Berlin'}})\n"
        "assert os.get_inheritable(3)\n"
        "print(os.read(3, 10000).decode())\n"
        "print(sorted(name for name in os.listdir('/tmp') if name.startswith('fury-config-')))\n")],
        capture_output=True, text=True, check=True)
    config, leftovers = child.stdout.splitlines()
    assert json.loads(config) == {"schema_version": 1, "locale": {"timezone": "Europe/Berlin"}}
    assert leftovers == "[]"


def test_the_core_runs_as_the_browser_user_with_only_the_plans_environment(monkeypatch, tmp_path):
    calls = []
    user = SimpleNamespace(pw_uid=1500, pw_gid=1500, pw_dir="/home/browser")
    monkeypatch.setattr(launcher.pwd, "getpwnam", lambda name: user if name == "browser" else None)
    monkeypatch.setattr(launcher, "hand_over", lambda config: calls.append(("hand_over", config)))
    monkeypatch.setattr(launcher.glob, "glob", lambda pattern: ["/dev/dri/card0", "/dev/dri/renderD128"])
    monkeypatch.setattr(launcher.os, "stat", lambda path: SimpleNamespace(st_gid={"/dev/dri/card0": 44}.get(path, 993)))
    monkeypatch.setattr(launcher.os, "chown", lambda path, uid, gid, **kwargs: calls.append(("chown", Path(path).name, uid, gid)))
    monkeypatch.setattr(launcher.os, "open", lambda path, flags: 99)
    monkeypatch.setattr(launcher.os, "dup2", lambda source, target: calls.append(("dup2", source, target)))
    monkeypatch.setattr(launcher.os, "close", lambda descriptor: None)
    monkeypatch.setattr(launcher.os, "setgroups", lambda groups: calls.append(("setgroups", groups)))
    monkeypatch.setattr(launcher.os, "setgid", lambda gid: calls.append(("setgid", gid)))
    monkeypatch.setattr(launcher.os, "setuid", lambda uid: calls.append(("setuid", uid)))
    monkeypatch.setattr(launcher.os, "execve", lambda path, argv, environment: calls.append(("execve", path, argv,
                                                                                             environment)))
    (tmp_path / "Default").mkdir()
    (tmp_path / "Default" / "Preferences").write_text("{}")
    plan = {"core": "/opt/fury/chrome", "arguments": ["--fury-fp-fd=3", "--no-sandbox"], "config": {"a": 1},
            "environment": {"PATH": "/usr/bin", "HOME": "/home/browser"}, "profile": str(tmp_path), "group": 42000}

    launcher.run(plan)

    names = [call[0] for call in calls]
    assert names.index("chown") < names.index("setuid")
    assert {call[1] for call in calls if call[0] == "chown"} == {tmp_path.name, "Default", "Preferences"}
    assert ("hand_over", {"a": 1}) in calls
    assert ("dup2", 99, 0) in calls
    assert ("setgroups", [44, 993, 1500]) in calls
    assert calls[-3:] == [("setgid", 42000), ("setuid", 1500),
                          ("execve", "/opt/fury/chrome", ["/opt/fury/chrome", "--fury-fp-fd=3", "--no-sandbox"],
                           {"PATH": "/usr/bin", "HOME": "/home/browser"})]
    plan["group"] = None
    calls.clear()
    launcher.run(plan)
    assert ("setgid", 1500) in calls


class Pipe(io.BytesIO):
    def close(self):
        self.written = self.getvalue()
        super().close()


class LaunchedProcess:
    pid = 4242
    args = ["python", "-m", "stealthbox.box.launcher"]

    def __init__(self):
        self.stdin = Pipe()
        self.returncode = None

    def poll(self):
        return self.returncode


@pytest.fixture
async def launch_setup(tmp_path, monkeypatch):
    chrome = await FakeChrome().start()
    config = BoxConfig(data_dir=tmp_path, persona="windows", display_size="1920x1080")
    place = Place("Europe/Berlin", "de-DE", "81.2.69.142", {"latitude": 52.5, "longitude": 13.4, "accuracy": 20000.0})
    geo = SimpleNamespace(place=lambda proxy: place)
    egress = Egress(tmp_path / "egress-table.json", None, lambda proxy: "81.2.69.142")
    found = Launcher(config, geo, egress, Host("x86_64", None, frozenset({"Liberation Sans"})), Catalogue.load())
    started = []

    def start(argv, environment=None, log=None, stdin=None):
        process = LaunchedProcess()
        started.append((argv, process))
        return process

    async def reserve_desktop(desktop, display):
        started.append(("desktop", desktop, display))

    monkeypatch.setattr(browsers_module.processes, "start", start)
    monkeypatch.setattr(found, "reserve_desktop", reserve_desktop)
    monkeypatch.setattr(found, "allocate_port", lambda: chrome.port)
    monkeypatch.setenv("STEALTHBOX_PROXY", "http://user:secret@proxy:1")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-secret")
    yield SimpleNamespace(launcher=found, chrome=chrome, started=started, geo=geo, profile=tmp_path / "profile")
    await chrome.stop()


async def test_a_launch_hands_the_launcher_the_whole_plan(launch_setup):
    setup = launch_setup
    browser = await setup.launcher.launch("main", "12345", setup.profile, Display(99, Path("/run/stealthbox/screens/99")), "direct")
    desktop, (argv, process) = setup.started
    assert desktop[0] == "desktop" and desktop[1]["availHeight"] == 1032 and desktop[2] == ":99"
    assert argv[1:] == ["-m", "stealthbox.box.launcher"]
    plan = json.loads(process.stdin.written)
    assert plan["core"] == "/opt/fury/chrome" and plan["group"] is None and plan["profile"] == str(setup.profile)
    assert plan["config"]["locale"] == {"timezone": "Europe/Berlin", "locale": "de-DE"}
    assert plan["config"]["geolocation"] == {"latitude": 52.5, "longitude": 13.4, "accuracy": 20000.0}
    assert "--lang=de-DE" in plan["arguments"] and f"--remote-debugging-port={setup.chrome.port}" in plan["arguments"]
    assert not any(name.startswith("STEALTHBOX_") or "KEY" in name for name in plan["environment"])
    assert plan["environment"]["DISPLAY"] == ":99"
    preferences = json.loads((setup.profile / "Default" / "Preferences").read_text())
    assert preferences["credentials_enable_service"] is False
    # The first tab is given the focus once Chrome answers.
    assert setup.chrome.methods() == ["Page.bringToFront"]
    assert (browser.key, browser.seed, browser.exit_ip, browser.timezone, browser.locale) == (
        "main", "12345", "81.2.69.142", "Europe/Berlin", "de-DE")
    assert setup.launcher.egress.exit_ips == {"direct": "81.2.69.142"}


async def test_a_browser_that_cannot_be_placed_does_not_start(launch_setup):
    def fail(proxy):
        raise GeoError("no echo service gave the exit IP")

    launch_setup.geo.place = fail
    with pytest.raises(BrowserError) as refused:
        await launch_setup.launcher.launch("main", "1", launch_setup.profile, Display(99, Path("/run/stealthbox/screens/99")), "direct")
    assert refused.value.status == 502 and "GeoIP resolution failed" in str(refused.value)
    assert launch_setup.started == []


async def test_a_core_that_exits_at_once_is_a_failed_start(launch_setup, monkeypatch):
    def start(argv, environment=None, log=None, stdin=None):
        process = LaunchedProcess()
        process.returncode = 1
        return process

    stopped = []
    monkeypatch.setattr(browsers_module.processes, "start", start)
    monkeypatch.setattr(browsers_module.processes, "stop", stopped.append)
    await launch_setup.chrome.stop()
    with pytest.raises(BrowserError, match="Chrome failed to start"):
        await launch_setup.launcher.launch("main", "1", launch_setup.profile, Display(99, Path("/run/stealthbox/screens/99")), "direct")
    assert len(stopped) == 1


async def test_a_core_whose_first_tab_cannot_be_focused_is_stopped(launch_setup, monkeypatch):
    stopped = []
    monkeypatch.setattr(browsers_module.processes, "stop", stopped.append)
    launch_setup.chrome.pages = []
    with pytest.raises(BrowserError, match="no tab to focus"):
        await launch_setup.launcher.launch("main", "1", launch_setup.profile, Display(99, Path("/run/stealthbox/screens/99")), "direct")
    assert len(stopped) == 1, "no Chrome is left running that nothing knows of"


async def test_a_proxy_with_a_login_goes_through_the_local_relay(tmp_path):
    config = BoxConfig(data_dir=tmp_path, proxy="http://user:pass@127.0.0.1:1", proxy_relay_port=0)
    found = Launcher(config, None, None, Host("x86_64", None, frozenset()), Catalogue.load())
    await found.start()
    try:
        assert found.proxy_server(config.proxy).startswith("http://127.0.0.1:")
        assert found.proxy_server(config.proxy) != config.proxy
    finally:
        await found.close()


async def test_a_proxy_without_a_login_goes_to_chrome_itself(tmp_path):
    config = BoxConfig(data_dir=tmp_path, proxy="socks5://203.0.113.5:1080")
    found = Launcher(config, None, None, Host("x86_64", None, frozenset()), Catalogue.load())
    await found.start()
    assert found.relay is None and found.proxy_server(config.proxy) == "socks5://203.0.113.5:1080"


def test_ports_are_taken_upward_from_5100_skipping_busy_ones(tmp_path):
    import socket

    found = Launcher(BoxConfig(data_dir=tmp_path), None, None, Host("x86_64", None, frozenset()), Catalogue.load())
    with socket.socket() as busy:
        try:
            busy.bind(("127.0.0.1", browsers_module.BASE_CDP_PORT))
        except OSError:
            pass  # something here already holds it, which is as good
        assert found.allocate_port() > browsers_module.BASE_CDP_PORT


def test_openbox_configs_written_at_once_from_threads_are_each_whole(tmp_path):
    """Task browsers opening together each write the one rc.xml, from threads of one process."""
    path = tmp_path / "openbox" / "rc.xml"
    contents = [f"<config>{number}</config>" * 2000 for number in range(8)]
    failures = []

    def write(content):
        try:
            for _ in range(20):
                chrome.write_atomically(path, content)
        except OSError as error:
            failures.append(error)
    threads = [threading.Thread(target=write, args=(content,)) for content in contents]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert failures == [] and path.read_text() in contents
    assert [file.name for file in path.parent.iterdir()] == ["rc.xml"]


class Reconfigure:
    async def wait(self):
        return 0


@pytest.fixture
def desktop_setup(tmp_path, monkeypatch):
    config = BoxConfig(data_dir=tmp_path, persona="windows", display_size="1920x1080", openbox_reconfigure_seconds=0.5)
    found = Launcher(config, SimpleNamespace(), Egress(tmp_path / "egress-table.json", None, lambda proxy: "81.2.69.142"),
                     Host("x86_64", None, frozenset({"Liberation Sans"})), Catalogue.load())
    monkeypatch.setattr(browsers_module, "OPENBOX_SYSTEM_CONFIG", SimpleNamespace(read_text=lambda: "<openbox_config/>"))
    monkeypatch.setattr(browsers_module, "OPENBOX_CONFIG", tmp_path / "rc.xml")
    monkeypatch.setattr(browsers_module.chrome, "openbox_config", lambda system, desktop: system)

    async def reconfigure(*argv, env=None):
        return Reconfigure()

    monkeypatch.setattr(browsers_module.asyncio, "create_subprocess_exec", reconfigure)
    return found


RELOADING = RuntimeError("xdotool set_num_desktops 1 failed: Your windowmanager claims not to support "
                         "_NET_NUMBER_OF_DESKTOPS, so the attempt to change the number of desktops was aborted.")


async def test_one_desktop_waits_for_openbox_to_finish_reloading(desktop_setup, monkeypatch):
    calls = []

    async def run_xdotool(argv, display):
        calls.append(argv)
        if len(calls) < 3:
            raise RELOADING
        return ""

    monkeypatch.setattr(browsers_module.native_input, "run_xdotool", run_xdotool)
    await desktop_setup.reserve_desktop({}, ":100")
    assert calls == [["set_num_desktops", "1"]] * 3


async def test_an_openbox_that_never_takes_one_desktop_fails_the_open(desktop_setup, monkeypatch):
    async def run_xdotool(argv, display):
        raise RELOADING

    monkeypatch.setattr(browsers_module.native_input, "run_xdotool", run_xdotool)
    with pytest.raises(BrowserError, match="did not take one desktop") as raised:
        await desktop_setup.reserve_desktop({}, ":100")
    assert raised.value.status == 500


async def test_another_xdotool_failure_is_not_waited_out(desktop_setup, monkeypatch):
    calls = []

    async def run_xdotool(argv, display):
        calls.append(argv)
        raise RuntimeError("xdotool set_num_desktops 1 failed: Can't open display")

    monkeypatch.setattr(browsers_module.native_input, "run_xdotool", run_xdotool)
    with pytest.raises(BrowserError):
        await desktop_setup.reserve_desktop({}, ":100")
    assert len(calls) == 1
