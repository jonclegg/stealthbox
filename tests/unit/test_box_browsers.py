"""The browser pool: seeds, profile copies, displays, hangs, resting, and taking browsers
up again after the control server restarts."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from stealthbox.box import browsers as browsers_module, cdp, displays, processes, resting
from stealthbox.box.browsers import (
    MAIN, PROFILE_COPY_SKIPS, SEED, SESSION_KEY, Browser, BrowserError, Browsers, connected_unix_sockets, copy_profile, persistent_seed,
)
from stealthbox.box.displays import Display
from stealthbox.box.egress import Egress
from stealthbox.config import BoxConfig
from stealthbox.memory import MemoryReading
from tests.support.box.fakes import FakeChrome, FakeLauncher, FakeProcess

SCREENS = Path("/run/stealthbox/screens")


@pytest.fixture
def config(tmp_path):
    return BoxConfig(data_dir=tmp_path, run_dir=tmp_path / "run", browsers_dir=tmp_path / "browsers",
                     profile_dir=tmp_path / "profile", rest_seconds=300, hung_seconds=120, ready_browser=False)


def pool(config, launcher=None):
    egress = Egress(config.data_dir / "egress-table.json", None, lambda proxy: "203.0.113.10")
    return Browsers(config, launcher or FakeLauncher(), egress)


def browser(key="main", port=5100, display=99, idle=0.0, process=None):
    found = Browser(key, process or FakeProcess(), port, Path("/tmp/x"), Display(display, SCREENS / str(display)), "12345", "direct",
                    "203.0.113.10", "America/New_York", "en-US")
    found.last_active = time.monotonic() - idle
    return found


class TestSeeds:
    def test_the_main_browsers_seed_is_made_once_and_kept_in_its_profile(self, tmp_path):
        first = persistent_seed(tmp_path)
        assert persistent_seed(tmp_path) == first and 10000 <= int(first) <= 99999
        assert (tmp_path / ".stealthbox-seed").read_text().strip() == first

    def test_a_seed_file_already_there_wins(self, tmp_path):
        (tmp_path / ".stealthbox-seed").write_text("56492\n")
        assert persistent_seed(tmp_path) == "56492"

    def test_a_bad_seed_file_fails(self, tmp_path):
        (tmp_path / ".stealthbox-seed").write_text("../evil\n")
        with pytest.raises(RuntimeError):
            persistent_seed(tmp_path)

    async def test_the_configured_seed_wins_and_session_browsers_take_the_main_one(self, config, monkeypatch):
        monkeypatch.setattr(displays, "start", lambda number, size, gpu, seconds, screens: Display(number, screens / str(number)))
        found = pool(BoxConfig(**{**config.__dict__, "fingerprint_seed": "my-seed_01"}))
        await found.main()
        await found.open_session("s_one", "direct")
        assert [launch["seed"] for launch in found.launcher.launches] == ["my-seed_01", "my-seed_01"]
        assert not (config.profile_dir / ".stealthbox-seed").exists()
        await found.shutdown()


def test_the_profile_copy_leaves_out_caches_open_tabs_and_locks(tmp_path):
    source = tmp_path / "main"
    for name in ["Default/Cookies", "Default/Local Storage/leveldb/000003.log", "Default/Cache/Cache_Data/index",
                 "Default/Code Cache/js/index", "Default/Sessions/Session_1", "SingletonLock",
                 "Default/Service Worker/CacheStorage/x", "Default/Service Worker/Database/y", ".stealthbox-seed",
                 "GPUPersistentCache/data", "GrShaderCache/a", "ShaderCache/b", "DawnWebGPUCache/c",
                 "DawnGraphiteCache/d", "BrowserMetrics-spare.pma", "component_crx_cache/e", "Default/GPUCache/f",
                 "WidevineCdm/4.10.2830.0/manifest.json", "WidevineCdm/latest-component-updated-widevine-cdm"]:
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_text("x")
    copy = tmp_path / "browsers" / "s_copy"
    copy.mkdir(parents=True)
    (copy / "stale").write_text("from an earlier task")
    copy_profile(source, copy)
    kept = {str(path.relative_to(copy)) for path in copy.rglob("*") if path.is_file()}
    assert kept == {"Default/Cookies", "Default/Local Storage/leveldb/000003.log", "Default/Service Worker/Database/y",
                    ".stealthbox-seed", "WidevineCdm/4.10.2830.0/manifest.json",
                    "WidevineCdm/latest-component-updated-widevine-cdm"}
    assert PROFILE_COPY_SKIPS is browsers_module.PROFILE_COPY_SKIPS


def test_a_profile_file_the_main_browser_removes_during_the_copy_is_left_out(tmp_path, monkeypatch):
    source = tmp_path / "profile"
    (source / "Default").mkdir(parents=True)
    (source / "Default" / "Preferences").write_text("{}")
    temporary = source / "Default" / ".org.chromium.Chromium.BookmarkMergedSurfaceOrdering.xF6kFI"
    temporary.write_text("being saved")
    real_copy = browsers_module.shutil.copy2

    def copy_after_chrome_renamed_it(from_path, to_path, **options):
        # Chrome renames its temporary file away between the listing and the copy.
        temporary.unlink(missing_ok=True)
        return real_copy(from_path, to_path, **options)

    monkeypatch.setattr(browsers_module.shutil, "copy2", copy_after_chrome_renamed_it)
    copy = tmp_path / "browsers" / "s_copy"
    copy_profile(source, copy)
    assert {str(path.relative_to(copy)) for path in copy.rglob("*") if path.is_file()} == {"Default/Preferences"}


def test_a_profile_file_that_is_there_but_cannot_be_copied_still_fails_the_copy(tmp_path, monkeypatch):
    source = tmp_path / "profile"
    source.mkdir()
    (source / "Preferences").write_text("{}")

    def missing_destination(from_path, to_path, **options):
        raise FileNotFoundError(to_path)

    monkeypatch.setattr(browsers_module.shutil, "copy2", missing_destination)
    with pytest.raises(browsers_module.shutil.Error):
        copy_profile(source, tmp_path / "browsers" / "s_copy")


def test_displays_are_the_lowest_free_numbers_above_the_main_one():
    taken = set()
    for expected in (100, 101, 102):
        number = displays.lowest_free(taken)
        assert number == expected
        taken.add(number)
    taken.discard(101)
    assert displays.lowest_free(taken) == 101


def test_each_display_serves_its_screen_on_a_unix_socket_of_its_own_and_no_port():
    """A page in a browser in the box could reach a port on 127.0.0.1; it cannot enter
    root's screens folder."""
    assert displays.rfb_socket(SCREENS, 101) == SCREENS / "101"
    assert displays.rfb_server_command(101, SCREENS / "101") == [
        "x11vnc", "-display", ":101", "-forever", "-shared", "-nopw", "-unixsock", str(SCREENS / "101"),
        "-rfbport", "0", "-rfbportv6", "0", "-quiet"]
    assert displays.x_server_command(100, "2880x1800") == ["Xvfb", ":100", "-screen", "0", "2880x1800x24",
                                                           "-nolisten", "tcp", "-noreset"]


def test_an_x_server_does_not_reset_when_its_last_client_leaves():
    """The check that a display answers was its first client: the X server reset as it left,
    and openbox, connecting then, exited with "Failed to open the display" (2026-12-07)."""
    assert "-noreset" in displays.x_server_command(100, "2880x1800")
    assert displays.xwayland_command(100, "2880x1800") == ["Xwayland", ":100", "-geometry", "2880x1800",
                                                           "-nolisten", "tcp", "-ac", "-noreset"]


def test_the_rfb_server_owns_the_clipboard_from_its_first_viewer():
    assert displays.rfb_server_environment()["X11VNC_AVOID_WINDOWS"] == "never"


def test_stale_x_locks_are_removed(tmp_path, monkeypatch):
    lock, sockets = tmp_path / ".X100-lock", tmp_path / ".X11-unix"
    sockets.mkdir()
    lock.write_text("")
    (sockets / "X100").write_text("")
    monkeypatch.setattr(displays, "X_SOCKETS", sockets)
    monkeypatch.setattr(displays, "Path", lambda path: tmp_path / Path(path).name if path.startswith("/tmp/") else Path(path))
    displays.remove_stale_locks(100)
    assert not lock.exists() and not (sockets / "X100").exists()


class TestDisplayStart:
    """A display is handed to its browser only once openbox has claimed it: launched before
    that, the browser could not set one desktop and its open failed (2026-12-07)."""

    @pytest.fixture
    def started(self, monkeypatch, tmp_path):
        started: list[FakeProcess] = []

        def start(args, environment=None, log=None):
            started.append(FakeProcess(args))
            if log is not None:
                log.write_text("")
            return started[-1]

        monkeypatch.setattr(displays.processes, "start", start)
        monkeypatch.setattr(displays.processes, "stop", lambda process: process.terminate())
        monkeypatch.setattr(displays, "remove_stale_locks", lambda number: None)
        monkeypatch.setattr(displays, "answers", lambda number: True)
        monkeypatch.setattr(displays, "Path", lambda path: tmp_path / Path(path).name)
        return started

    def test_the_display_waits_for_openbox_to_claim_it(self, started, monkeypatch, tmp_path):
        claims = iter([False, False, True])
        monkeypatch.setattr(displays, "window_manager_answers", lambda number: next(claims))
        display = displays.start(100, "1440x900", False, 5.0, tmp_path)
        assert next(claims, "asked no more") == "asked no more"
        assert [process.args[0] for process in display.processes] == ["x11vnc", "openbox", "Xvfb"]

    def test_an_openbox_that_never_claims_the_display_fails_it_and_stops_it(self, started, monkeypatch, tmp_path):
        monkeypatch.setattr(displays, "window_manager_answers", lambda number: False)
        with pytest.raises(displays.DisplayError, match="openbox on :100 did not start: it said nothing"):
            displays.start(100, "1440x900", False, 0.2, tmp_path)
        assert [process.args[0] for process in started] == ["Xvfb", "openbox"]
        assert all(process.signals == ["terminate"] for process in started)

    def test_an_openbox_that_exits_fails_the_display_at_once_with_its_words(self, started, monkeypatch, tmp_path):
        """Its words go into the error, so into the box's log: the next display :100 empties
        its log file, and the reason for a failure seen there had gone."""
        def exited(number):
            (tmp_path / "openbox-100.log").write_text("Openbox-Message: Failed to open the display\n")
            started[-1].returncode = 1
            return False

        monkeypatch.setattr(displays, "window_manager_answers", exited)
        began = time.monotonic()
        with pytest.raises(displays.DisplayError, match="openbox on :100 did not start: Openbox-Message: Failed to open"):
            displays.start(100, "1440x900", False, 30.0, tmp_path)
        assert time.monotonic() - began < 1


class TestHangWatch:
    async def test_a_silent_browser_is_killed_once_hung_long_enough(self, config):
        silent = await FakeChrome().start()
        alive = await FakeChrome().start()
        silent.silent = True
        found = pool(BoxConfig(**{**config.__dict__, "hang_check_timeout_seconds": 0.2, "hung_seconds": 60}))
        hung, fine = browser(port=silent.port), browser("s_one", alive.port, 100)
        found.browsers.update({MAIN: hung, "s_one": fine})
        unanswered = {99: 0.0}
        await found.check_for_hangs(unanswered)
        assert hung.process.signals == [] and set(unanswered) == {hung.process.pid}
        found.config = BoxConfig(**{**found.config.__dict__, "hung_seconds": 0})
        await found.check_for_hangs(unanswered)
        assert hung.process.signals == ["kill"] and fine.process.signals == [] and unanswered == {}
        await silent.stop()
        await alive.stop()


class TestKeepUp:
    async def test_a_main_browser_that_died_is_started_again(self, config):
        found = pool(BoxConfig(**{**config.__dict__, "rest_check_seconds": 0.01}))
        keeper = asyncio.create_task(found.keep_up())
        await asyncio.sleep(0.1)
        first = found.running(MAIN)
        first.process.kill()
        await asyncio.sleep(0.2)
        assert found.running(MAIN) is not None and found.running(MAIN) is not first
        keeper.cancel()
        await found.shutdown()

    async def test_a_dead_session_browser_gives_back_its_display(self, config, monkeypatch):
        stopped = []
        monkeypatch.setattr(displays, "start", lambda number, size, gpu, seconds, screens: Display(number, screens / str(number)))
        monkeypatch.setattr(displays, "stop", lambda display: stopped.append(display.number))
        found = pool(BoxConfig(**{**config.__dict__, "rest_check_seconds": 0.01}))
        task = await found.open_session("s_one", "direct")
        task.process.kill()
        keeper = asyncio.create_task(found.keep_up())
        await asyncio.sleep(0.1)
        keeper.cancel()
        assert "s_one" not in found.browsers and stopped == [100]
        assert not (config.browsers_dir / "s_one").exists()
        await found.shutdown()


class TestSpareProfile:
    """An open takes a profile copy made ahead of time instead of waiting for one."""

    async def test_an_open_takes_the_spare_and_a_new_one_is_made(self, config, monkeypatch):
        monkeypatch.setattr(displays, "start", lambda number, size, gpu, seconds, screens: Display(number, screens / str(number)))
        monkeypatch.setattr(displays, "stop", lambda display: None)
        found = pool(BoxConfig(**{**config.__dict__, "rest_check_seconds": 0.01}))
        keeper = asyncio.create_task(found.keep_up())
        await wait_for(lambda: found._spare_ready)
        spare = config.browsers_dir / ".spare"
        (spare / "made-ahead").write_text("")
        copies = []
        monkeypatch.setattr(browsers_module, "copy_profile",
                            lambda source, destination: copies.append(destination) or destination.mkdir(parents=True))
        await found.open_session("s_one", "direct")
        # The open copied nothing itself; the only copy is the next spare's.
        assert (config.browsers_dir / "s_one" / "made-ahead").exists()
        await wait_for(lambda: found._spare_ready)
        assert copies == [config.browsers_dir / ".spare-making"] and spare.exists()
        assert not (config.browsers_dir / ".spare-making").exists()
        keeper.cancel()
        await found.shutdown()

    async def test_an_open_waits_for_the_spare_being_made_instead_of_copying_beside_it(self, config, monkeypatch):
        monkeypatch.setattr(displays, "start", lambda number, size, gpu, seconds, screens: Display(number, screens / str(number)))
        monkeypatch.setattr(displays, "stop", lambda display: None)
        copies = []

        def slow_copy(source, destination):
            copies.append(destination)
            time.sleep(0.2)
            destination.mkdir(parents=True)

        monkeypatch.setattr(browsers_module, "copy_profile", slow_copy)
        found = pool(config)
        await found.main()
        found.keep_a_spare()
        await found.open_session("s_one", "direct")
        assert copies == [config.browsers_dir / ".spare-making"]
        assert (config.browsers_dir / "s_one").exists() and not found._spare_ready
        await found.shutdown()

    async def test_without_a_spare_an_open_copies_the_profile(self, config, monkeypatch):
        monkeypatch.setattr(displays, "start", lambda number, size, gpu, seconds, screens: Display(number, screens / str(number)))
        monkeypatch.setattr(displays, "stop", lambda display: None)
        found = pool(config)
        (config.profile_dir / "Default").mkdir(parents=True)
        (config.profile_dir / "Default" / "Cookies").write_text("main")
        await found.open_session("s_one", "direct")
        assert (config.browsers_dir / "s_one" / "Default" / "Cookies").read_text() == "main"
        assert not (config.browsers_dir / ".spare").exists()
        await found.shutdown()

    async def test_a_failed_spare_copy_is_cleaned_up_and_tried_again(self, config, monkeypatch):
        attempts = []

        def failing(source, destination):
            attempts.append(destination)
            destination.mkdir(parents=True)
            raise OSError("disk full")

        monkeypatch.setattr(browsers_module, "copy_profile", failing)
        found = pool(BoxConfig(**{**config.__dict__, "rest_check_seconds": 0.01}))
        keeper = asyncio.create_task(found.keep_up())
        await wait_for(lambda: len(attempts) >= 2)
        keeper.cancel()
        await found.shutdown()
        assert not found._spare_ready and not (config.browsers_dir / ".spare-making").exists()


async def wait_for(condition, seconds=2.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "the condition did not hold in time"
        await asyncio.sleep(0.01)


class TestResting:
    @pytest.mark.parametrize("method", ["Input.dispatchMouseEvent", "Page.navigate", "Page.captureScreenshot",
                                        "Runtime.callFunctionOn", "Runtime.evaluate", "Target.activateTarget",
                                        "Emulation.setDeviceMetricsOverride", "Target.createTarget",
                                        "Browser.setWindowBounds", "Page.bringToFront", "Page.reload"])
    def test_commands_that_use_the_browser_wake_it(self, method):
        message = json.dumps({"id": 7, "method": method, "params": {"x": 1}, "sessionId": "AB"})
        assert cdp.WAKING_METHOD.search(message, 0, cdp.WAKING_METHOD_SPAN)

    @pytest.mark.parametrize("method", ["Target.getTargets", "Target.attachToBrowserTarget", "Target.detachFromTarget",
                                        "Target.closeTarget", "Storage.getCookies", "Page.setWebLifecycleState",
                                        "Runtime.runIfWaitingForDebugger", "Page.enable", "DOM.getDocument",
                                        "DOM.querySelectorAll"])
    def test_reading_tabs_and_draining_a_connection_do_not(self, method):
        assert not cdp.WAKING_METHOD.search(json.dumps({"id": 7, "method": method, "params": {}}), 0,
                                            cdp.WAKING_METHOD_SPAN)

    def test_a_method_far_into_a_message_is_not_looked_for(self):
        message = json.dumps({"id": 7, "params": {"padding": "x" * 400}, "method": "Input.dispatchKeyEvent"})
        assert not cdp.WAKING_METHOD.search(message, 0, cdp.WAKING_METHOD_SPAN)

    async def test_a_browser_unused_for_rest_seconds_rests_unless_kept_awake(self, config, monkeypatch):
        found = pool(config)
        idle, recent, held = browser(idle=301), browser("s_recent", 5101, 100, idle=1), browser("s_held", 5102, 101, 301)
        held.kept_awake = True
        found.browsers.update({MAIN: idle, "s_recent": recent, "s_held": held})
        frozen = []

        async def freeze(port):
            frozen.append(port)
            return [f"tab-{port}"]

        monkeypatch.setattr(cdp, "freeze_front_tabs", freeze)
        monkeypatch.setattr(resting, "watched_screens", lambda: set())
        await resting.rest_idle_browsers(found)
        assert frozen == [5100] and idle.frozen == ["tab-5100"] and not recent.frozen and not held.frozen
        await resting.rest_idle_browsers(found)
        assert frozen == [5100], "resting already: not frozen twice"

    async def test_a_client_command_wakes_a_resting_browser(self, monkeypatch):
        resting_browser = browser(idle=301)
        resting_browser.frozen = ["tab-a", "tab-b"]
        states = []

        async def set_state(port, targets, state):
            states.append((port, targets, state))
            return targets

        async def show(found, seconds):
            assert seconds == 7.0
            states.append("shown")

        monkeypatch.setattr(cdp, "set_lifecycle_state", set_state)
        monkeypatch.setattr(resting, "show_windows", show)
        await resting.wake(resting_browser, 7.0)
        await resting.wake(resting_browser, 7.0)
        # Made active, then its windows shown again: active alone leaves the page hidden.
        assert states == [(5100, ["tab-a", "tab-b"], "active"), "shown"]
        assert resting_browser.frozen == [] and time.monotonic() - resting_browser.last_active < 1

    async def test_a_command_during_a_rest_waits_for_it_and_undoes_it(self, config, monkeypatch):
        found = pool(config)
        idle = browser(idle=301)
        found.browsers[MAIN] = idle
        events = []

        async def freeze(port):
            events.append("freezing")
            await asyncio.sleep(0.05)
            events.append("frozen")
            return ["tab-a"]

        async def set_state(port, targets, state):
            events.append(state)
            return targets

        async def show(found, seconds):
            pass

        monkeypatch.setattr(cdp, "freeze_front_tabs", freeze)
        monkeypatch.setattr(cdp, "set_lifecycle_state", set_state)
        monkeypatch.setattr(resting, "show_windows", show)
        monkeypatch.setattr(resting, "watched_screens", lambda: set())
        rest = asyncio.create_task(resting.rest_idle_browsers(found))
        while "freezing" not in events:
            await asyncio.sleep(0)
        await resting.wake(idle, 7.0)
        await rest
        assert events == ["freezing", "frozen", "active"] and idle.frozen == []

    async def test_waking_survives_a_tab_that_does_not_answer(self):
        assert await cdp.set_lifecycle_state(1, ["tab-a"], "active") == []

    async def test_someone_watching_a_display_wakes_its_browser(self, config, monkeypatch):
        found = pool(config)
        main, task = browser(idle=301), browser("s_one", 5101, 100, idle=301)
        main.frozen = ["tab-a"]
        found.browsers.update({MAIN: main, "s_one": task})
        woken, frozen = [], []

        async def set_state(port, targets, state):
            woken.append(port)
            return targets

        async def freeze(port):
            frozen.append(port)
            return ["tab-s"]

        async def show(found, seconds):
            pass

        monkeypatch.setattr(cdp, "set_lifecycle_state", set_state)
        monkeypatch.setattr(cdp, "freeze_front_tabs", freeze)
        monkeypatch.setattr(resting, "show_windows", show)
        # The main display's RFB server has a viewer; the task's has none.
        monkeypatch.setattr(resting, "watched_screens", lambda: {str(SCREENS / "99"), "/tmp/.X11-unix/X99"})
        await resting.rest_idle_browsers(found)
        assert woken == [5100] and main.frozen == [] and frozen == [5101]

    async def test_waking_restores_the_windows_the_active_one_last(self, monkeypatch):
        found = browser(display=100)
        scripts = []

        async def xdotool(argv, display):
            assert display == ":100"
            return {"search": "11\n22\n33\n", "getactivewindow": "22\n"}[argv[0]]

        async def script(steps, display, seconds):
            assert seconds == 7.0
            scripts.append(steps)

        monkeypatch.setattr(resting.native_input, "run_xdotool", xdotool)
        monkeypatch.setattr(resting.native_input, "run_script", script)
        await resting.show_windows(found, 7.0)
        assert [argv for _, argv in scripts[0] if argv] == [
            ["windowminimize", "11"], ["windowminimize", "22"], ["windowminimize", "33"],
            ["windowactivate", "11"], ["windowactivate", "33"], ["windowactivate", "22"]]


def test_a_watched_screen_is_a_unix_socket_with_a_connection():
    header = "Num       RefCount Protocol Flags    Type St Inode Path\n"
    listening = "0000000000000000: 00000002 00000000 00010000 0001 01 41001 /run/stealthbox/screens/100\n"
    accepted = "0000000000000000: 00000003 00000000 00000000 0001 03 41002 /run/stealthbox/screens/100\n"
    client = "0000000000000000: 00000003 00000000 00000000 0001 03 41003\n"
    other = "0000000000000000: 00000002 00000000 00010000 0001 01 41004 /run/stealthbox/screens/101\n"
    assert connected_unix_sockets(header + listening + client + other) == set()
    assert connected_unix_sockets(header + listening + accepted + client + other) == {"/run/stealthbox/screens/100"}


class TestTakingBrowsersUp:
    """The control server can restart while its browsers keep running: the record in the
    run folder lets the new one take them up."""

    async def test_running_browsers_are_taken_up_and_dead_ones_cleared(self, config, monkeypatch):
        monkeypatch.setattr(displays, "start", lambda number, size, gpu, seconds, screens:
                            Display(number, screens / str(number),
                                    [FakeProcess(["Xvfb", f":{number}"]), FakeProcess(["openbox"])]))
        before = pool(config)
        main = await before.main()
        task = await before.open_session("s_one", "direct")
        gone = await before.open_session("s_two", "direct")
        record = json.loads(before.record_path.read_text())
        assert [entry["key"] for entry in record] == [MAIN, "s_one", "s_two"]
        assert record[1]["display_processes"] == [{"pid": process.pid, "args": process.args}
                                                  for process in task.display.processes]
        gone.process.kill()
        # The dead browser's X server and window manager still run.
        living = {main.process.pid: main.process.args, task.process.pid: task.process.args,
                  **{process.pid: process.args for process in task.display.processes + gone.display.processes}}
        monkeypatch.setattr(processes, "command_line", lambda pid: living.get(pid))
        stopped = []
        monkeypatch.setattr(processes, "stop", lambda process, seconds=5.0: stopped.append(process.pid))
        monkeypatch.setattr(displays, "remove_stale_locks", lambda number: stopped.append(f":{number}"))

        after = pool(config, before.launcher)
        await after.adopt()
        assert set(after.browsers) == {MAIN, "s_one"}
        assert after.browsers[MAIN].port == main.port and after.browsers["s_one"].display.number == 100
        assert after.browsers[MAIN].process.pid == main.process.pid
        # The dead one's display processes are stopped and its profile copy deleted.
        assert set(stopped) == {process.pid for process in gone.display.processes} | {":101"}
        assert not (config.browsers_dir / "s_two").exists()
        assert displays.lowest_free(after._displays) == 101
        # Taken up with when it opened: the API's list keeps a browser's age across a restart.
        assert after.browsers["s_one"].opened == task.opened

    async def test_a_pid_now_held_by_another_process_is_not_taken_up(self, config, monkeypatch):
        before = pool(config)
        main = await before.main()
        monkeypatch.setattr(processes, "command_line", lambda pid: ["/usr/bin/sleep", "100"])
        monkeypatch.setattr(processes, "stop", lambda process, seconds=5.0: None)
        after = pool(config)
        await after.adopt()
        assert after.browsers == {}
        assert json.loads(after.record_path.read_text()) == []
        assert main.process.poll() is None

    def test_an_adopted_process_is_watched_through_proc(self, monkeypatch):
        alive = {"value": ["Xvfb", ":100", "-nolisten", "tcp"]}
        monkeypatch.setattr(processes, "command_line", lambda pid: alive["value"])
        process = processes.AdoptedProcess.find(77, ["Xvfb", ":100"])
        assert process is not None and process.poll() is None
        assert processes.AdoptedProcess.find(77, ["Xvfb", ":101"]) is None
        alive["value"] = None
        assert process.poll() == -1


async def test_shutdown_closes_session_browsers_then_the_main_one(config, monkeypatch):
    monkeypatch.setattr(displays, "start", lambda number, size, gpu, seconds, screens: Display(number, screens / str(number)))
    monkeypatch.setattr(displays, "stop", lambda display: None)
    found = pool(config)
    order = []
    original = found._close_browser

    async def close(item):
        order.append(item.key)
        await original(item)

    found._close_browser = close
    await found.main()
    await found.open_session("s_one", "direct")
    await found.open_session("s_two", "direct")
    await found.shutdown()
    assert order[-1] == MAIN and set(order[:2]) == {"s_one", "s_two"}
    assert found.launcher.closed and json.loads(found.record_path.read_text()) == []
    assert all(chrome.closed_by_browser_close.is_set() for chrome in found.launcher.chromes.values())


async def test_a_browser_that_will_not_close_is_terminated(config):
    found = pool(config)
    stubborn = browser(port=1)
    found.browsers["s_one"] = stubborn
    found.browsers["s_one"].key = "s_one"
    await found._close_browser(stubborn)
    assert stubborn.process.signals == ["terminate"]


def test_the_connection_count_never_goes_below_zero(config):
    found = pool(config)
    item = browser("s_one", display=100)
    found.disconnect(item)
    assert item.connections == 0
    found.connect(item)
    found.connect(item)
    found.disconnect(item)
    assert item.connections == 1


@pytest.mark.parametrize("pattern, value", [(SESSION_KEY, "s_smoke.one\n"), (SESSION_KEY, "b_" + "a" * 22 + "\n"),
                                            (SEED, "my-seed\n")])
def test_a_trailing_newline_is_no_key_or_seed(pattern, value):
    """`$` matches before a final newline, which then goes into a folder's name."""
    assert not pattern.match(value) and pattern.match(value.rstrip("\n"))


def test_a_session_key_is_a_bots_browser_id_or_a_smoke_tests_key():
    assert SESSION_KEY.match("b_" + "A1" * 11) and SESSION_KEY.match("s_smoke.0123abcd")
    assert not SESSION_KEY.match("b_short") and not SESSION_KEY.match("main") and not SESSION_KEY.match("b_" + "a" * 23)


async def test_resting_tightens_under_ram_or_psi_pressure(config, monkeypatch):
    found = pool(config)
    assert resting.effective_rest_seconds(found, None) == 300.0
    assert resting.effective_rest_seconds(found, MemoryReading(commit=0.50, ram=0.50)) == 300.0
    assert resting.effective_rest_seconds(found, MemoryReading(commit=0.50, ram=0.85)) == 30.0
    assert resting.effective_rest_seconds(found, MemoryReading(commit=0.50, ram=0.50, psi_some_10=12.0)) == 30.0

    # End-to-end: a browser idle for 45 s does not freeze normally, but freezes under RAM pressure.
    monkeypatch.setattr(resting, "watched_screens", lambda: set())
    frozen_calls = []

    async def fake_freeze(port):
        frozen_calls.append(port)
        return ["T1"]

    monkeypatch.setattr(cdp, "freeze_front_tabs", fake_freeze)
    item = browser("s_idle", port=5105, display=100, idle=45.0)
    found.browsers["s_idle"] = item
    await resting.rest_idle_browsers(found, memory=lambda: MemoryReading(commit=0.40, ram=0.50))
    assert frozen_calls == [] and item.frozen == []
    await resting.rest_idle_browsers(found, memory=lambda: MemoryReading(commit=0.40, ram=0.85))
    assert frozen_calls == [5105] and item.frozen == ["T1"]


def test_port_allocation_wraps_around_over_many_opens(config, monkeypatch):
    class FakeSocket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def bind(self, address):
            return None

    monkeypatch.setattr(browsers_module.socket, "socket", lambda *args: FakeSocket())
    egress = Egress(config.data_dir / "egress-table.json", None, lambda proxy: "203.0.113.10")
    launcher = browsers_module.Launcher(config, None, egress, None, None)
    last_port = browsers_module.BASE_CDP_PORT + browsers_module.CDP_PORT_COUNT - 1
    launcher._next_port = last_port
    assert launcher.allocate_port() == last_port
    assert launcher.allocate_port() == browsers_module.BASE_CDP_PORT


class TestReadyBrowser:
    """A browser started ahead of time is handed to the next open on its egress."""

    @pytest.fixture
    def found(self, config, monkeypatch):
        monkeypatch.setattr(displays, "start", lambda number, size, gpu, seconds, screens: Display(number, screens / str(number)))
        monkeypatch.setattr(displays, "stop", lambda display: None)
        return pool(BoxConfig(**{**config.__dict__, "rest_check_seconds": 0.01, "ready_browser": True}))

    @staticmethod
    def readies(found):
        return [browser for key, browser in found.browsers.items() if key.startswith("w_") and browser.running]

    async def test_an_open_gets_the_ready_browser_and_another_is_started(self, found):
        keeper = asyncio.create_task(found.keep_up())
        await wait_for(lambda: len(self.readies(found)) == 1)
        ready = self.readies(found)[0]
        assert ready.egress == "direct" and ready.kept_awake
        assert set(found.status()["processes"]) == {MAIN} and (await found.ready())["session_browsers"] == 0
        opened = await found.open_session("b_" + "a" * 22, "direct")
        assert not self.is_new_launch(found, "b_" + "a" * 22)
        assert opened is ready and opened.key == "b_" + "a" * 22 and not opened.kept_awake
        assert set(found.status()["processes"]) == {MAIN, "b_" + "a" * 22}
        assert [record["key"] for record in json.loads(found.record_path.read_text())].count("b_" + "a" * 22) == 1
        await wait_for(lambda: len(self.readies(found)) == 1)
        assert self.readies(found)[0] is not ready
        keeper.cancel()
        await found.shutdown()

    async def test_an_open_on_another_egress_gets_a_ready_browser_of_its_own_beside_the_default(self, found):
        found.egress.proxy = "socks5://203.0.113.5:1080"
        keeper = asyncio.create_task(found.keep_up())
        await wait_for(lambda: [browser.egress for browser in self.readies(found)] == ["direct"])
        opened = await found.open_session("b_" + "b" * 22, "proxy")
        assert opened.egress == "proxy" and self.is_new_launch(found, "b_" + "b" * 22)
        await wait_for(lambda: sorted(browser.egress for browser in self.readies(found)) == ["direct", "proxy"])
        await found.open_session("b_" + "c" * 22, "proxy")
        assert not self.is_new_launch(found, "b_" + "c" * 22)
        await wait_for(lambda: sorted(browser.egress for browser in self.readies(found)) == ["direct", "proxy"])
        # A third egress takes the other place: the proxy's ready browser closes.
        await found.open_session("b_" + "d" * 22, "japan")
        await wait_for(lambda: sorted(browser.egress for browser in self.readies(found)) == ["direct", "japan"])
        keeper.cancel()
        await found.shutdown()

    @staticmethod
    def is_new_launch(found, key):
        return any(launch["key"] == key for launch in found.launcher.launches)

    async def test_under_memory_pressure_the_ready_browser_closes_and_no_spare_is_made(self, found, monkeypatch):
        monkeypatch.setattr(browsers_module, "CALM_SECONDS", 0.2)
        reading = {"psi": 0.0}
        found.memory = lambda: MemoryReading(commit=0.3, ram=0.3, psi_some_10=reading["psi"])
        keeper = asyncio.create_task(found.keep_up())
        await wait_for(lambda: len(self.readies(found)) == 1 and found._spare_ready)
        found._spare_ready = False
        reading["psi"] = 40.0
        await wait_for(lambda: self.readies(found) == [])
        await asyncio.sleep(0.1)
        assert not found._spare_ready and (found._spare_making is None or found._spare_making.done())
        reading["psi"] = 0.0
        await wait_for(lambda: len(self.readies(found)) == 1 and found._spare_ready)
        keeper.cancel()
        await found.shutdown()

    async def test_a_ready_browser_and_the_spare_are_made_again_when_old(self, found, monkeypatch):
        keeper = asyncio.create_task(found.keep_up())
        await wait_for(lambda: len(self.readies(found)) == 1 and found._spare_ready)
        first, copied = self.readies(found)[0], found._spare_made
        monkeypatch.setattr(browsers_module, "MADE_AHEAD_SECONDS", 0.0)
        await wait_for(lambda: first.key not in found.browsers and found._spare_made != copied)
        keeper.cancel()
        await found.shutdown()

    async def test_near_the_pressure_line_what_is_ready_stays_and_nothing_more_is_made(self, found):
        reading = {"ram": 0.3}
        found.memory = lambda: MemoryReading(commit=0.3, ram=reading["ram"])
        keeper = asyncio.create_task(found.keep_up())
        await wait_for(lambda: len(self.readies(found)) == 1)
        ready = self.readies(found)[0]
        reading["ram"] = 0.75
        await found.open_session("b_" + "e" * 22, "direct")
        await asyncio.sleep(0.2)
        assert self.readies(found) == [] and ready.key == "b_" + "e" * 22
        keeper.cancel()
        await found.shutdown()

    async def test_turned_off_a_ready_browser_left_running_is_closed(self, found):
        keeper = asyncio.create_task(found.keep_up())
        await wait_for(lambda: len(self.readies(found)) == 1)
        found.config = BoxConfig(**{**found.config.__dict__, "ready_browser": False})
        await wait_for(lambda: self.readies(found) == [])
        keeper.cancel()
        await found.shutdown()

    async def test_a_ready_browser_that_cannot_start_is_tried_again_a_minute_later(self, found):
        await found.main()
        found.launcher.failure = BrowserError("Chrome failed to start", 502)
        found.keep_a_ready_browser()
        await found._ready_making
        launches = len(found.launcher.launches)
        found.keep_a_ready_browser()
        assert found._ready_making.done() and len(found.launcher.launches) == launches
        assert found._ready_retry_after > time.monotonic() + 50
        await found.shutdown()
