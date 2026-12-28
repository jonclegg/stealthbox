"""The control server's routes, black-box over HTTP, with fake Chromes and fake displays."""

from __future__ import annotations

import asyncio
import json
import statistics
from types import SimpleNamespace

import aiohttp
import pytest

from stealthbox.box import displays, input as native_input, resting
from stealthbox.box.browsers import MAIN, Browsers
from stealthbox.box.egress import Egress
from stealthbox.box.proxy_directory import DirectoryError, NamedProxy
from stealthbox.box.server import make_app
from stealthbox.config import BoxConfig
from tests.support.box.fakes import FakeLauncher, FakeProcess
from tests.support.egress_sites import DIRECT_SITE, PROXY_SITE

DIRECT_IP, PROXY_IP = "203.0.113.10", "198.51.100.14"
# The API token, which the main browser's routes and the held flag take.
AUTH = {"Authorization": "Bearer box-token"}


@pytest.fixture
def box_config(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "api-token").write_text("box-token\n")
    return BoxConfig(data_dir=tmp_path / "data", run_dir=tmp_path / "run", browsers_dir=tmp_path / "browsers",
                     profile_dir=tmp_path / "profile", rest_seconds=0,
                     rest_check_seconds=0.01, hang_check_seconds=3600, input_grace_seconds=4.0,
                     ready_browser=False)


@pytest.fixture
def fake_displays(monkeypatch):
    seen = SimpleNamespace(started=[], stopped=[])

    def start(number, size, on_gpu, seconds, screens):
        seen.started.append(number)
        return displays.Display(number, displays.rfb_socket(screens, number), [FakeProcess(["Xvfb", f":{number}"])])

    monkeypatch.setattr(displays, "start", start)
    monkeypatch.setattr(displays, "stop", lambda display: seen.stopped.append(display.number))
    return seen


async def make_box(aiohttp_client, config, proxy=None):
    launcher = FakeLauncher()
    egress = Egress(config.egress_table_path, proxy, lambda through: PROXY_IP if through else DIRECT_IP)
    launcher.egress = egress
    browsers = Browsers(config, launcher, egress)
    client = await aiohttp_client(make_app(browsers, egress, config.data_dir / "api-token"))
    for _ in range(200):
        if browsers.running(MAIN):
            break
        await asyncio.sleep(0.01)
    return SimpleNamespace(client=client, browsers=browsers, launcher=launcher, egress=egress,
                           main_chrome=launcher.chromes[MAIN])


@pytest.fixture
async def box(aiohttp_client, box_config, fake_displays):
    return await make_box(aiohttp_client, box_config)


async def test_the_main_browser_starts_with_the_server_not_on_a_first_request(box):
    assert [launch["key"] for launch in box.launcher.launches] == [MAIN]
    assert box.launcher.launches[0]["display"] == 99
    assert box.launcher.launches[0]["egress"] == "direct"


async def test_ready_once_the_main_browser_answers(box):
    answer = await box.client.get("/ready")
    assert answer.status == 200
    assert (await answer.json()) == {"ready": True, "browser": "answering", "session_browsers": 0}
    box.browsers.browsers[MAIN].process.kill()
    answer = await box.client.get("/ready")
    assert answer.status == 503 and (await answer.json())["ready"] is False


@pytest.mark.parametrize("path", ["/json/version", "/json/version/"])
async def test_json_version_points_the_socket_at_the_box(box, path):
    answer = await box.client.get(path, headers=AUTH)
    host = f"127.0.0.1:{box.client.port}"
    assert (await answer.json())["webSocketDebuggerUrl"] == f"ws://{host}/devtools/browser/browser-guid"


@pytest.mark.parametrize("path", ["/json/list", "/json/list/", "/json", "/json/"])
async def test_json_list_points_every_socket_at_the_box(box, path):
    answer = await box.client.get(path, headers=AUTH)
    assert [entry["webSocketDebuggerUrl"] for entry in await answer.json()] == [
        f"ws://127.0.0.1:{box.client.port}/devtools/page/AAAA1111"]


async def test_forwarded_headers_never_name_the_socket_address(box):
    """The control server is never forwarded: the address is the loopback one the client used."""
    answer = await box.client.get("/json/version", headers={"X-Forwarded-Host": "cdp.example.com, internal:9222",
                                                            "X-Forwarded-Proto": "https, http", **AUTH})
    assert (await answer.json())["webSocketDebuggerUrl"] == \
        f"ws://127.0.0.1:{box.client.port}/devtools/browser/browser-guid"


@pytest.mark.parametrize("host", ["attacker.example:9222", "attacker.example", "127.0.0.1.attacker.example:9222",
                                  "stealthbox:9222", "10.0.0.5:9222", "", "user@127.0.0.1:9222"])
@pytest.mark.parametrize("path", ["/", "/json/list", "/json/version", "/json", "/egress", "/ready"])
async def test_a_request_for_any_name_but_this_computer_is_refused(box, host, path):
    """A page whose name is rebound to 127.0.0.1 is same-origin with itself: only the Host
    header tells it apart, as Chrome's own CDP server tells it apart."""
    answer = await box.client.get(path, headers={"Host": host})
    assert answer.status == 403 and (await answer.json()) == {"error": "this server answers only to this computer's name"}


async def test_a_socket_for_another_name_is_refused(box):
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await box.client.ws_connect("/devtools/page/AAAA1111", headers={"Host": "attacker.example:9222"})
    assert refused.value.status == 403 and box.browsers.browsers[MAIN].connections == 0


@pytest.mark.parametrize("host", ["localhost:{port}", "127.0.0.1:{port}", "[::1]:{port}", "LOCALHOST.:{port}"])
async def test_this_computers_names_are_answered(box, host):
    answer = await box.client.get("/json/version", headers={"Host": host.format(port=box.client.port), **AUTH})
    assert answer.status == 200


@pytest.mark.parametrize("authorization", [None, "Bearer guess", "Bearer "])
@pytest.mark.parametrize("path", ["/json/list", "/json/version", "/json"])
async def test_the_main_browser_answers_only_stealthbox(box, path, authorization):
    """The main browser is the saved profile's home: a bot drives a browser of its own."""
    answer = await box.client.get(path, headers={"Authorization": authorization} if authorization else {})
    assert answer.status == 403 and (await answer.json()) == {
        "error": "the main browser is Stealthbox's own; open a browser of your own with stealthbox open"}


async def test_the_main_browsers_sockets_answer_only_stealthbox(box):
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await box.client.ws_connect("/devtools/page/AAAA1111")
    assert refused.value.status == 403 and box.browsers.browsers[MAIN].connections == 0
    async with box.client.ws_connect("/devtools/page/AAAA1111", headers=AUTH) as socket:
        await socket.send_str(json.dumps({"id": 1, "method": "Page.enable"}))
        assert json.loads((await socket.receive()).data)["id"] == 1


async def test_the_main_browser_takes_no_parameters(box):
    answer = await box.client.get("/json/version?fingerprint=12345", headers=AUTH)
    assert answer.status == 400 and "fingerprint" in (await answer.json())["error"]


async def test_cdp_frames_pass_through_unchanged(box):
    async with box.client.ws_connect("/devtools/page/AAAA1111", headers=AUTH) as socket:
        command = '{"id": 7, "method": "Target.getTargets",   "params": {}}'
        await socket.send_str(command)
        assert json.loads((await socket.receive()).data) == {"id": 7, "result": {}}
        await socket.send_bytes(b"\x00\x01binary")
        assert (await socket.receive()).data == b"\x00\x01binary"
    assert box.main_chrome.received[0] == json.loads(command)
    assert box.main_chrome.received[1] == b"\x00\x01binary"


async def test_a_command_that_uses_the_browser_wakes_it_first(box, monkeypatch):
    woken = []

    async def wake(browser, xdotool_seconds):
        # The box's own configured limit, not the class default.
        assert xdotool_seconds == box.browsers.config.input_grace_seconds
        woken.append(browser.key)

    monkeypatch.setattr(resting, "wake", wake)
    async with box.client.ws_connect("/devtools/page/AAAA1111", headers=AUTH) as socket:
        await socket.send_str(json.dumps({"id": 1, "method": "DOM.getDocument"}))
        await socket.receive()
        assert woken == []
        await socket.send_str(json.dumps({"id": 2, "method": "Input.dispatchMouseEvent", "params": {}}))
        await socket.receive()
        assert woken == [MAIN]


async def test_the_client_socket_ends_when_chromes_does(box):
    async with box.client.ws_connect("/devtools/browser/browser-guid", headers=AUTH) as socket:
        await socket.send_str(json.dumps({"id": 1, "method": "Browser.close"}))
        message = await socket.receive()
        assert message.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED)


async def test_a_socket_from_a_foreign_page_is_refused(box):
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await box.client.ws_connect("/devtools/page/AAAA1111", headers={"Origin": "http://attacker.example"})
    assert refused.value.status == 403
    assert box.browsers.browsers[MAIN].connections == 0


async def test_devtools_and_the_same_loopback_origin_may_open_a_socket(box):
    for origin in ("devtools://devtools", f"http://127.0.0.1:{box.client.port}"):
        async with box.client.ws_connect("/devtools/page/AAAA1111", headers={"Origin": origin, **AUTH}) as socket:
            await socket.send_str(json.dumps({"id": 1, "method": "Page.enable"}))
            assert json.loads((await socket.receive()).data)["id"] == 1


async def test_a_cross_site_post_never_reaches_a_route(box):
    answer = await box.client.post("/sessions/s_one/open", headers={"Origin": "https://attacker.example"})
    assert answer.status == 403 and (await answer.json()) == {"error": "untrusted origin"}
    answer = await box.client.post("/sessions/s_one/open", headers={"Origin": "null"})
    assert answer.status == 403
    assert [launch["key"] for launch in box.launcher.launches] == [MAIN]


BOTS = "b_" + "Ab3" * 7 + "x"


async def test_a_session_browser_opens_on_its_own_display(box, fake_displays):
    answer = await box.client.post(f"/sessions/{BOTS}/open", headers=AUTH)
    assert answer.status == 200
    opened = await answer.json()
    assert opened == {"session": BOTS, "display": ":100",
                      "rfb_socket": str(box.browsers.config.screens_dir / "100"), "egress": "direct",
                      "exit_ip": PROXY_IP, "timezone": "America/New_York",
                      "opened": box.browsers.browsers[BOTS].opened}
    main, session = box.launcher.launches
    assert session == {"key": BOTS, "seed": main["seed"], "profile": box.browsers.config.browsers_dir / BOTS,
                       "display": 100, "egress": "direct"}
    assert fake_displays.started == [100]
    again = await box.client.post(f"/sessions/{BOTS}/open", json={}, headers=AUTH)
    assert (await again.json())["display"] == ":100" and len(box.launcher.launches) == 2


async def test_session_browsers_opening_together_take_different_displays(box, fake_displays):
    answers = await asyncio.gather(*(box.client.post(f"/sessions/s_{name}/open", headers=AUTH) for name in ("a", "b", "c")))
    assert sorted([(await answer.json())["display"] for answer in answers]) == [":100", ":101", ":102"]


async def test_a_session_browsers_json_routes_its_sockets_through_its_route(box):
    await box.client.post("/sessions/s_one/open", headers=AUTH)
    answer = await box.client.get("/sessions/s_one/json/version")
    assert (await answer.json())["webSocketDebuggerUrl"] == (
        f"ws://127.0.0.1:{box.client.port}/sessions/s_one/devtools/browser/browser-guid")
    async with box.client.ws_connect("/sessions/s_one/devtools/page/AAAA1111") as socket:
        await socket.send_str(json.dumps({"id": 3, "method": "Page.enable"}))
        assert json.loads((await socket.receive()).data) == {"id": 3, "result": {}}
    assert box.launcher.chromes["s_one"].methods() == ["Page.enable"]


async def test_a_session_browser_that_is_not_open_is_not_found(box):
    answer = await box.client.get("/sessions/s_gone/json/list")
    assert answer.status == 404 and "POST /sessions/s_gone/open" in (await answer.json())["error"]


async def test_closing_a_session_browser_gives_back_its_display_and_profile_copy(box, fake_displays):
    await box.client.post("/sessions/s_one/open", headers=AUTH)
    copy = box.browsers.config.browsers_dir / "s_one"
    assert copy.exists()
    answer = await box.client.post("/sessions/s_one/close", headers=AUTH)
    assert await answer.json() == {"session": "s_one", "terminated": True}
    assert fake_displays.stopped == [100] and not copy.exists()
    assert box.launcher.chromes["s_one"].closed_by_browser_close.is_set()
    again = await box.client.post("/sessions/s_one/close", headers=AUTH)
    assert await again.json() == {"session": "s_one", "terminated": False}
    reopened = await box.client.post("/sessions/s_two/open", headers=AUTH)
    assert (await reopened.json())["display"] == ":100"


@pytest.mark.parametrize("key", ["12345", "main", "s_../x", "s_", "__default__", "b_short", "b_" + "a" * 23])
async def test_only_session_keys_open_and_close(box, key):
    assert (await box.client.post(f"/sessions/{key}/close", headers=AUTH)).status in (400, 404)
    assert (await box.client.post(f"/sessions/{key}/open", headers=AUTH)).status in (400, 404)


async def test_many_session_browsers_can_open_with_no_fixed_count_cap(box, fake_displays):
    answers = await asyncio.gather(*(box.client.post(f"/sessions/s_many_{i}/open", headers=AUTH) for i in range(6)))
    assert all(answer.status == 200 for answer in answers)
    assert len([key for key in box.browsers.browsers if key != MAIN]) == 6


async def test_a_session_browser_keeps_its_egress(aiohttp_client, box_config, fake_displays):
    box = await make_box(aiohttp_client, box_config, proxy="http://user:pass@proxy.example:8080")
    assert box.launcher.launches[0]["egress"] == "proxy"
    assert (await (await box.client.post("/sessions/s_one/open", json={"egress": "direct"}, headers=AUTH)).json())["egress"] == "direct"
    conflict = await box.client.post("/sessions/s_one/open", json={"egress": "proxy"}, headers=AUTH)
    assert conflict.status == 409 and "runs on direct" in (await conflict.json())["error"]
    both = await box.client.post("/sessions/s_two/open", json={"egress": "direct", "site": DIRECT_SITE}, headers=AUTH)
    assert both.status == 400


async def test_a_site_picks_the_tables_egress(aiohttp_client, box_config, fake_displays):
    box = await make_box(aiohttp_client, box_config, proxy="http://user:pass@proxy.example:8080")
    proxied = await box.client.post("/sessions/s_one/open", json={"site": f"www.{PROXY_SITE}"}, headers=AUTH)
    direct = await box.client.post("/sessions/s_two/open", json={"site": DIRECT_SITE}, headers=AUTH)
    assert (await proxied.json())["egress"] == "proxy" and (await direct.json())["egress"] == "direct"


async def test_the_proxy_egress_needs_a_proxy(box):
    answer = await box.client.post("/sessions/s_one/open", json={"egress": "proxy"}, headers=AUTH)
    assert answer.status == 400 and "no proxy" in (await answer.json())["error"]


async def test_the_box_closes_no_session_browser_by_itself(box, fake_displays):
    """A bot connects and leaves as it likes; the API decides when its browser closes."""
    await box.client.post("/sessions/s_one/open", headers=AUTH)
    async with box.client.ws_connect("/sessions/s_one/devtools/page/AAAA1111"):
        pass
    await asyncio.sleep(0.1)
    assert box.browsers.running("s_one") is not None and fake_displays.stopped == []


async def test_awake_holds_a_session_browser_and_lets_it_go(box):
    await box.client.post("/sessions/s_one/open", headers=AUTH)
    assert (await box.client.post("/sessions/s_one/awake", data="{}", headers=AUTH)).status == 415
    assert (await box.client.post("/sessions/s_one/awake", json={"awake": "yes"}, headers=AUTH)).status == 400
    assert await (await box.client.post("/sessions/s_one/awake", json={"awake": True}, headers=AUTH)).json() == {"awake": True}
    assert box.browsers.browsers["s_one"].kept_awake is True
    await box.client.post("/sessions/s_one/awake", json={"awake": False}, headers=AUTH)
    assert box.browsers.browsers["s_one"].kept_awake is False
    assert (await box.client.post("/sessions/s_none/awake", json={"awake": True}, headers=AUTH)).status == 404
    # Nothing holds the main browser awake: nobody works in it.
    assert (await box.client.post("/awake", json={"awake": True})).status in (404, 405)


async def test_the_held_flag_takes_the_api_token(box):
    await box.client.post("/sessions/s_one/open", headers=AUTH)
    refused = await box.client.post("/sessions/s_one/held", json={"held": True})
    assert refused.status == 403 and box.browsers.browsers["s_one"].held is False
    answer = await box.client.post("/sessions/s_one/held", json={"held": True}, headers=AUTH)
    assert await answer.json() == {"held": True} and box.browsers.browsers["s_one"].held is True
    assert (await box.client.post("/sessions/s_one/held", json={"held": "yes"}, headers=AUTH)).status == 400
    assert (await box.client.post("/sessions/s_none/held", json={"held": True}, headers=AUTH)).status == 404


async def test_the_status_names_each_browser(box):
    status = await (await box.client.get("/", headers=AUTH)).json()
    assert status["active"] == 1 and "max_processes" not in status
    main = status["processes"][MAIN]
    assert main["display"] == ":99" and main["egress"] == "direct"
    assert main["rfb_socket"] == str(box.browsers.config.screens_dir / "99")
    assert set(main) == {"pid", "port", "seed", "connections", "opened", "held", "timezone", "locale", "egress",
                         "exit_ip", "geoip", "display", "rfb_socket", "resting", "kept_awake", "idle_seconds"}


def page_answers(chrome, bounds, metrics, inner_width, platform="Win32"):
    chrome.answers.update({
        "Browser.getWindowForTarget": {"windowId": 1, "bounds": bounds},
        "Page.getLayoutMetrics": metrics,
        "Page.getFrameTree": {"frameTree": {"frame": {"id": "FRAME"}}},
        "Page.createIsolatedWorld": {"executionContextId": 9},
        "Runtime.evaluate": lambda params: {"result": {"value": {
            "innerWidth": inner_width, "innerHeight": 907, "platform": platform}}}
        if params.get("contextId") == 9 else RuntimeError("read in the page's own world"),
    })


MAXIMIZED = {"left": 0, "top": 0, "width": 1920, "height": 1080, "windowState": "maximized"}
FLAT = {"visualViewport": {"clientWidth": 1920, "clientHeight": 907, "scale": 1, "zoom": 1},
        "cssVisualViewport": {"clientWidth": 1920}}


@pytest.fixture
async def session(box):
    """A session browser, s_one, open with one page, AAAA1111; and its fake Chrome."""
    await box.client.post("/sessions/s_one/open", headers=AUTH)
    return box, box.launcher.chromes["s_one"]


@pytest.fixture
def xdotool(monkeypatch):
    sent = SimpleNamespace(scripts=[], displays=[])

    async def run_script(steps, display, seconds):
        sent.scripts.append(steps)
        sent.displays.append(display)

    async def run_xdotool(argv, display):
        assert argv == ["getmouselocation", "--shell"]
        return "X=105\nY=183\nSCREEN=0\nWINDOW=1\n"

    monkeypatch.setattr(native_input, "run_script", run_script)
    monkeypatch.setattr(native_input, "run_xdotool", run_xdotool)
    return sent


async def test_input_lands_on_the_pages_display_and_answers_the_real_cursor(session, xdotool):
    box, chrome = session
    page_answers(chrome, MAXIMIZED, FLAT, 1920)
    answer = await box.client.post("/input", json={"browser": "s_one", "target": "AAAA1111", "actions": [
        {"type": "click", "x": 505, "y": 306}, {"type": "path", "points": [[10, 20, 0], [15, 22, 16]]}]})
    assert await answer.json() == {"ok": True, "origin": [0, 173], "zoom": 1.0, "actions": 2, "cursor": [105.0, 10.0]}
    commands = [argv for _, argv in xdotool.scripts[0] if argv]
    # The click reaches from where the pointer really is (105, 10) along a hand's path,
    # then presses; the path after it is sent exactly as given.
    reach = commands[:-4]
    assert len(reach) > 10 and all(argv[0] == "mousemove" for argv in reach)
    assert abs(int(reach[0][1]) - 105) < 30 and abs(int(reach[0][2]) - 183) < 30
    assert reach[-1] == ["mousemove", "505", "479"]
    assert commands[-4:] == [["mousedown", "1"], ["mouseup", "1"], ["mousemove", "10", "193"], ["mousemove", "15", "195"]]
    assert xdotool.displays == [":100"]
    # The page is brought to the front before anything is measured.
    assert chrome.methods()[0] == "Page.bringToFront"


async def test_a_reach_moves_at_the_personas_mouse_rate(session, xdotool):
    box, chrome = session
    page_answers(chrome, MAXIMIZED, FLAT, 1920, platform="MacIntel")
    await box.client.post("/input", json={"browser": "s_one", "target": "AAAA1111", "actions": [{"type": "move", "x": 700, "y": 500}]})
    gaps = [delay for delay, argv in xdotool.scripts[0] if argv[0] == "mousemove"]
    assert statistics.median(gaps) == pytest.approx(0.0167, abs=0.0003)


@pytest.mark.parametrize("action, reason", [
    ({"type": "hold", "x": 10, "y": 10, "ms": 3_600_000}, "hold"),
    ({"type": "click", "x": 50_000, "y": 10}, "viewport"),
    ({"type": "sleep", "ms": 3_600_000}, "seconds"),
    ({"type": "wheel", "clicks": 10 ** 9}, "notches"),
    ({"type": "wheel", "clicks": "3"}, "clicks"),
])
async def test_input_beyond_the_limits_is_refused_before_anything_is_sent(session, xdotool, monkeypatch, action,
                                                                         reason):
    box, chrome = session
    page_answers(chrome, MAXIMIZED, FLAT, 1920)
    monkeypatch.setattr(native_input, "wheel_notches", lambda *_: pytest.fail("steps were built"))
    answer = await box.client.post("/input", json={"browser": "s_one", "target": "AAAA1111", "actions": [action]})
    assert answer.status == 400 and reason in (await answer.json())["error"]
    assert xdotool.scripts == []


async def test_no_actions_just_reads_the_cursor(session, xdotool):
    box, chrome = session
    page_answers(chrome, MAXIMIZED, FLAT, 1920)
    answer = await (await box.client.post("/input", json={"browser": "s_one", "target": "AAAA1111",
                                                           "actions": []})).json()
    assert answer["cursor"] == [105.0, 10.0] and xdotool.scripts == [[]]


async def test_input_goes_only_to_a_page_of_the_browser_it_names(session, xdotool):
    """Two bots on one box never type into each other's pages: the input names the browser,
    and a page of another browser (or of the main one) is not its."""
    box, chrome = session
    await box.client.post("/sessions/s_two/open", headers=AUTH)
    box.launcher.chromes["s_two"].pages = ["BBBB2222"]
    page_answers(box.launcher.chromes["s_two"], MAXIMIZED, FLAT, 1920)
    move = [{"type": "move", "x": 1, "y": 1}]
    answer = await box.client.post("/input", json={"browser": "s_two", "target": "BBBB2222", "actions": move})
    assert answer.status == 200 and xdotool.displays == [":101"]
    for browser, target in (("s_one", "BBBB2222"), ("s_two", "AAAA1111")):
        refused = await box.client.post("/input", json={"browser": browser, "target": target, "actions": move})
        assert refused.status == 404 and f"has no page {target}" in (await refused.json())["error"]
    assert xdotool.displays == [":101"]


async def test_input_needs_a_browser_and_none_is_the_main_one(session, xdotool):
    box, chrome = session
    missing = await box.client.post("/input", json={"target": "AAAA1111", "actions": []})
    assert missing.status == 400 and "browser is required" in (await missing.json())["error"]
    main = await box.client.post("/input", json={"browser": "main", "target": "AAAA1111", "actions": []})
    assert main.status == 404 and xdotool.scripts == []


async def test_input_to_a_browser_the_owner_holds_is_refused(session, xdotool):
    box, chrome = session
    page_answers(chrome, MAXIMIZED, FLAT, 1920)
    await box.client.post("/sessions/s_one/held", json={"held": True}, headers=AUTH)
    refused = await box.client.post("/input", json={"browser": "s_one", "target": "AAAA1111", "actions": []})
    assert refused.status == 409 and (await refused.json()) == {
        "error": "the owner has this browser in the console; wait until GET /v1/browsers/s_one says held false"}
    assert xdotool.scripts == []
    await box.client.post("/sessions/s_one/held", json={"held": False}, headers=AUTH)
    assert (await box.client.post("/input", json={"browser": "s_one", "target": "AAAA1111",
                                                  "actions": []})).status == 200


async def test_input_refuses_a_pinch_zoomed_page_and_a_pane_beside_it(session, xdotool):
    box, chrome = session
    page_answers(chrome, MAXIMIZED, {**FLAT, "visualViewport": {**FLAT["visualViewport"], "scale": 1.5}}, 1920)
    pinched = await box.client.post("/input", json={"browser": "s_one", "target": "AAAA1111", "actions": []})
    assert pinched.status == 409 and "pinch" in (await pinched.json())["error"]
    page_answers(chrome, MAXIMIZED, FLAT, 1520)
    docked = await box.client.post("/input", json={"browser": "s_one", "target": "AAAA1111", "actions": []})
    assert docked.status == 409 and "wider than the page" in (await docked.json())["error"]
    assert xdotool.scripts == []


@pytest.mark.parametrize("body, status", [
    ({"target": "not-a-tab", "actions": []}, 400),
    ({"target": "AAAA1111", "actions": [{"type": "teleport"}]}, 400),
    ({"target": "AAAA1111", "actions": {"type": "move"}}, 400),
    ({"target": "AAAA1111", "actions": [{"type": "move", "x": 1}]}, 400),
    ({"target": "CCCC3333", "actions": []}, 404),
])
async def test_input_refuses_what_it_cannot_send(session, xdotool, body, status):
    box, chrome = session
    answer = await box.client.post("/input", json={"browser": "s_one", **body})
    assert answer.status == status and "error" in await answer.json()


async def test_input_needs_json(box):
    assert (await box.client.post("/input", data="target=AAAA1111")).status == 415


async def test_egress_without_a_site_is_the_table_and_the_exit_ips(aiohttp_client, box_config, fake_displays):
    box = await make_box(aiohttp_client, box_config, proxy="http://proxy.example:8080")
    table = await (await box.client.get("/egress")).json()
    assert table["exit_ips"] == {"direct": DIRECT_IP, "proxy": PROXY_IP}
    choice = await (await box.client.get(f"/egress?site=www.{PROXY_SITE}")).json()
    assert (choice["site"], choice["egress"], choice["exit_ip"]) == (PROXY_SITE, "proxy", PROXY_IP)


@pytest.mark.parametrize("token_file, authorization", [("box-token", None), ("box-token", "Bearer guess"),
                                                       (None, "Bearer ")])
async def test_an_egress_report_needs_the_api_token(box, token_file, authorization):
    if token_file:
        (box.browsers.config.data_dir / "api-token").write_text(token_file + "\n")
    headers = {"Authorization": authorization} if authorization else {}
    answer = await box.client.post("/egress/report", json={"site": DIRECT_SITE, "egress": "direct",
                                                           "observation": {"title": "", "text": ""}}, headers=headers)
    assert answer.status == 401


async def test_a_report_it_cannot_read_is_refused(box):
    (box.browsers.config.data_dir / "api-token").write_text("box-token")
    answer = await box.client.post("/egress/report", headers={"Authorization": "Bearer box-token"},
                                   json={"site": DIRECT_SITE})
    assert answer.status == 400 and "bad report" in (await answer.json())["error"]


async def test_a_main_browser_that_fails_to_start_answers_why(aiohttp_client, box_config, fake_displays):
    from stealthbox.box.browsers import BrowserError

    launcher = FakeLauncher()
    launcher.failure = BrowserError("GeoIP resolution failed: no echo service gave the exit IP", 502)
    egress = Egress(box_config.egress_table_path, None, lambda through: DIRECT_IP)
    client = await aiohttp_client(make_app(Browsers(box_config, launcher, egress), egress,
                                           box_config.data_dir / "api-token"))
    answer = await client.get("/json/version", headers=AUTH)
    assert answer.status == 502 and "GeoIP" in (await answer.json())["error"]
    assert (await client.get("/ready")).status == 503


async def test_only_the_api_lists_opens_closes_and_holds_browsers_awake(box):
    """GET / names every bot's browser: a bot reaches its own by its id, never the list."""
    refused = "this route takes the box's API token as a bearer token"
    for method, path in (("GET", "/"), ("POST", "/sessions/s_one/open"), ("POST", "/sessions/s_one/close")):
        answer = await box.client.request(method, path)
        assert answer.status == 403 and (await answer.json()) == {"error": refused}, path
    assert [launch["key"] for launch in box.launcher.launches] == [MAIN]
    await box.client.post("/sessions/s_one/open", headers=AUTH)
    awake = await box.client.post("/sessions/s_one/awake", json={"awake": True})
    assert awake.status == 403 and box.browsers.browsers["s_one"].kept_awake is False
    # The bot's own CDP and readiness take no token.
    assert (await box.client.get("/ready")).status == 200
    assert (await box.client.get("/sessions/s_one/json/list")).status == 200


async def test_cdp_proxy_blocks_runtime_enable_without_reaching_chrome(box):
    async with box.client.ws_connect("/devtools/browser/browser-guid", headers=AUTH) as socket:
        await socket.send_json({"id": 1, "method": "Runtime.enable"})
        assert await socket.receive_json() == {"id": 1, "result": {}}
        await socket.send_json({"id": 2, "method": "Runtime.enable", "sessionId": "session-1"})
        assert await socket.receive_json() == {"id": 2, "result": {}, "sessionId": "session-1"}
        await socket.send_json({"id": 3, "method": "Page.enable", "sessionId": "session-1"})
        assert (await socket.receive_json())["id"] == 3
    assert "Runtime.enable" not in box.main_chrome.methods()
    assert box.main_chrome.methods() == ["Page.enable"]


async def test_cdp_proxy_routes_main_world_runtime_evaluate_into_isolated_world(box):
    box.main_chrome.answers["Page.getFrameTree"] = {"frameTree": {"frame": {"id": "frame-root"}}}
    box.main_chrome.answers["Page.createIsolatedWorld"] = {"executionContextId": 42}
    box.main_chrome.answers["Runtime.evaluate"] = lambda params: {"result": {"value": params.get("contextId")}}

    async with box.client.ws_connect("/devtools/browser/browser-guid", headers=AUTH) as socket:
        # Session-scoped Runtime.evaluate without contextId gets routed into isolated world 42.
        await socket.send_json(
            {"id": 10, "method": "Runtime.evaluate", "params": {"expression": "1+1"}, "sessionId": "session-1"}
        )
        assert await socket.receive_json() == {"id": 10, "result": {"result": {"value": 42}}}
        # Second call reuses cached frameId without calling Page.getFrameTree again.
        await socket.send_json(
            {"id": 11, "method": "Runtime.evaluate", "params": {"expression": "2+2"}, "sessionId": "session-1"}
        )
        assert await socket.receive_json() == {"id": 11, "result": {"result": {"value": 42}}}
        # Explicit contextId passes through untouched.
        await socket.send_json(
            {
                "id": 12,
                "method": "Runtime.evaluate",
                "params": {"expression": "3+3", "contextId": 99},
                "sessionId": "session-1",
            }
        )
        assert await socket.receive_json() == {"id": 12, "result": {"result": {"value": 99}}}

    assert box.main_chrome.methods().count("Page.getFrameTree") == 1
    assert box.main_chrome.methods().count("Page.createIsolatedWorld") == 2
    evaluates = [
        message for message in box.main_chrome.received
        if isinstance(message, dict) and message.get("method") == "Runtime.evaluate"
    ]
    assert [message["params"].get("contextId") for message in evaluates] == [42, 42, 99]


async def test_cdp_proxy_handles_non_dict_json_and_unique_context_id_passthrough(box):
    box.main_chrome.answers["Runtime.evaluate"] = lambda params: {"result": {"value": params.get("uniqueContextId")}}

    async with box.client.ws_connect("/devtools/browser/browser-guid", headers=AUTH) as socket:
        await socket.send_str('["Runtime.enable"]')
        await socket.send_json(
            {
                "id": 20,
                "method": "Runtime.evaluate",
                "params": {"expression": "1+1", "uniqueContextId": "ctx-unique"},
                "sessionId": "session-1",
            }
        )
        assert await socket.receive_json() == {"id": 20, "result": {"result": {"value": "ctx-unique"}}}
    assert "Page.getFrameTree" not in box.main_chrome.methods()


async def test_cdp_proxy_isolates_page_socket_and_falls_back_on_non_page_targets(box):
    box.main_chrome.answers["Page.getFrameTree"] = {"frameTree": {"frame": {"id": "frame-page"}}}
    box.main_chrome.answers["Page.createIsolatedWorld"] = {"executionContextId": 77}
    box.main_chrome.answers["Runtime.evaluate"] = lambda params: {"result": {"value": params.get("contextId")}}

    async with box.client.ws_connect("/devtools/page/AAAA1111", headers=AUTH) as socket:
        await socket.send_json({"id": 1, "method": "Runtime.evaluate", "params": {"expression": "document.title"}})
        assert await socket.receive_json() == {"id": 1, "result": {"result": {"value": 77}}}

    # If Page.getFrameTree errors (e.g., a worker session), fall back to forwarding unchanged.
    box.main_chrome.answers["Page.getFrameTree"] = RuntimeError("not a page")
    async with box.client.ws_connect("/devtools/browser/browser-guid", headers=AUTH) as socket:
        await socket.send_json(
            {"id": 2, "method": "Runtime.evaluate", "params": {"expression": "self.name"}, "sessionId": "worker-1"}
        )
        assert await socket.receive_json() == {"id": 2, "result": {"result": {"value": None}}}


async def test_input_returns_404_when_browser_closes_mid_request_and_502_while_running(session, monkeypatch):
    box, chrome = session
    page_answers(chrome, MAXIMIZED, FLAT, 1920)
    browser = box.browsers.browsers["s_one"]

    # Failure while browser is still registered and running -> 502.
    async def fail_live(argv, display):
        raise RuntimeError("xdotool failed temporarily")

    monkeypatch.setattr(native_input, "run_xdotool", fail_live)
    live_fail = await box.client.post("/input", json={"browser": "s_one", "target": "AAAA1111", "actions": []})
    assert live_fail.status == 502 and "failed" in (await live_fail.json())["error"]

    # Graceful close pops browser from Browsers.browsers before process exits -> 404.
    async def fail_after_graceful_pop(argv, display):
        box.browsers.browsers.pop("s_one", None)
        raise RuntimeError("xdotool failed: display closed")

    monkeypatch.setattr(native_input, "run_xdotool", fail_after_graceful_pop)
    closed_fail = await box.client.post("/input", json={"browser": "s_one", "target": "AAAA1111", "actions": []})
    assert closed_fail.status == 404 and "closed during input" in (await closed_fail.json())["error"]
    assert browser.running


async def test_the_box_lists_the_proxies_a_bot_may_name(aiohttp_client, box_config, fake_displays):
    box = await make_box(aiohttp_client, box_config, proxy="http://proxy.example:8080")
    assert await (await box.client.get("/proxies")).json() == {
        "proxies": [{"egress": "proxy", "place": None, "country": None}]}
    box.egress.directory = SimpleNamespace(proxies=lambda: [NamedProxy("tokyo", "socks5://relay.example:1080",
                                                                       "Tokyo", "JP")])
    assert (await (await box.client.get("/proxies")).json())["proxies"][1] == {
        "egress": "tokyo", "place": "Tokyo", "country": "JP"}


async def test_a_session_browser_opens_on_a_named_proxy_and_an_unknown_name_is_refused(aiohttp_client, box_config,
                                                                                    fake_displays):
    box = await make_box(aiohttp_client, box_config)
    box.egress.directory = SimpleNamespace(proxies=lambda: [NamedProxy("tokyo", "socks5://relay.example:1080",
                                                                       "Tokyo", "JP")])
    opened = await box.client.post("/sessions/s_one/open", json={"egress": "tokyo"}, headers=AUTH)
    assert opened.status == 200 and (await opened.json())["egress"] == "tokyo"
    assert box.launcher.launches[-1]["egress"] == "tokyo"
    refused = await box.client.post("/sessions/s_two/open", json={"egress": "osaka"}, headers=AUTH)
    assert refused.status == 400 and "stealthbox proxies" in (await refused.json())["error"]
    # Taken up again (the API after a restart) while the directory is down: the running browser is found.
    box.egress.directory = SimpleNamespace(proxies=lambda: (_ for _ in ()).throw(DirectoryError("down")))
    again = await box.client.post("/sessions/s_one/open", json={"egress": "tokyo"}, headers=AUTH)
    assert again.status == 200 and (await again.json())["egress"] == "tokyo"
    assert not box.browsers.running("s_two"), "a refused launch leaves nothing behind"
