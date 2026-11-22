"""The control server's routes, black-box over HTTP, with fake Chromes and fake displays."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace

import aiohttp
import pytest

from stealthbox.box import displays, input as native_input, resting
from stealthbox.box.browsers import MAIN, Browsers
from stealthbox.box.egress import Egress
from stealthbox.box.server import make_app
from stealthbox.config import BoxConfig
from tests.support.box.fakes import FakeLauncher, FakeProcess

DIRECT_IP, PROXY_IP = "203.0.113.10", "198.51.100.14"


@pytest.fixture
def box_config(tmp_path):
    (tmp_path / "data").mkdir()
    return BoxConfig(data_dir=tmp_path / "data", run_dir=tmp_path / "run", browsers_dir=tmp_path / "browsers",
                     profile_dir=tmp_path / "profile", rest_seconds=0, unattended_seconds=0,
                     rest_check_seconds=0.01, hang_check_seconds=3600)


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
    assert (await answer.json()) == {"ready": True, "browser": "answering", "task_browsers": 0}
    box.browsers.browsers[MAIN].process.kill()
    answer = await box.client.get("/ready")
    assert answer.status == 503 and (await answer.json())["ready"] is False


@pytest.mark.parametrize("path", ["/json/version", "/json/version/"])
async def test_json_version_points_the_socket_at_the_box(box, path):
    answer = await box.client.get(path)
    host = f"127.0.0.1:{box.client.port}"
    assert (await answer.json())["webSocketDebuggerUrl"] == f"ws://{host}/devtools/browser/browser-guid"


@pytest.mark.parametrize("path", ["/json/list", "/json/list/", "/json", "/json/"])
async def test_json_list_points_every_socket_at_the_box(box, path):
    answer = await box.client.get(path)
    assert [entry["webSocketDebuggerUrl"] for entry in await answer.json()] == [
        f"ws://127.0.0.1:{box.client.port}/devtools/page/AAAA1111"]


async def test_forwarded_headers_never_name_the_socket_address(box):
    """The control server is never forwarded: the address is the loopback one the client used."""
    answer = await box.client.get("/json/version", headers={"X-Forwarded-Host": "cdp.example.com, internal:9222",
                                                            "X-Forwarded-Proto": "https, http"})
    assert (await answer.json())["webSocketDebuggerUrl"] == \
        f"ws://127.0.0.1:{box.client.port}/devtools/browser/browser-guid"


@pytest.mark.parametrize("host", ["attacker.example:9222", "attacker.example", "127.0.0.1.attacker.example:9222",
                                  "stealthbox2:9222", "10.0.0.5:9222", "", "user@127.0.0.1:9222"])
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
    answer = await box.client.get("/json/version", headers={"Host": host.format(port=box.client.port)})
    assert answer.status == 200


TAILNET = "100.102.112.109"


@pytest.fixture
async def tailnet_box(aiohttp_client, box_config, fake_displays):
    return await make_box(aiohttp_client, replace(box_config, tailnet_address=TAILNET))


async def test_the_tailnet_address_is_refused_when_it_is_not_set(box):
    answer = await box.client.get("/json/version", headers={"Host": f"{TAILNET}:9222"})
    assert answer.status == 403


async def test_the_tailnet_address_is_answered_when_it_is_set(tailnet_box):
    answer = await tailnet_box.client.get("/json/version", headers={"Host": f"{TAILNET}:9222"})
    # The socket address is the one the caller used, so a bot on another computer reaches it.
    assert (await answer.json())["webSocketDebuggerUrl"] == f"ws://{TAILNET}:9222/devtools/browser/browser-guid"
    answer = await tailnet_box.client.get("/json/list", headers={"Host": f"{TAILNET}:9222"})
    assert [entry["webSocketDebuggerUrl"] for entry in await answer.json()] == [
        f"ws://{TAILNET}:9222/devtools/page/AAAA1111"]
    # This computer's own names still work.
    assert (await tailnet_box.client.get("/json/version")).status == 200


@pytest.mark.parametrize("host", ["100.102.112.110:9222", f"{TAILNET}.attacker.example:9222", "attacker.example:9222",
                                  f"{TAILNET}.:9222"])
async def test_with_a_tailnet_address_every_other_name_is_still_refused(tailnet_box, host):
    answer = await tailnet_box.client.get("/json/list", headers={"Host": host})
    assert answer.status == 403 and (await answer.json()) == {"error": "this server answers only to this computer's name"}


async def test_a_socket_on_the_tailnet_address_needs_no_origin_or_its_very_own(tailnet_box):
    for headers in ({"Host": f"{TAILNET}:9222"}, {"Host": f"{TAILNET}:9222", "Origin": f"http://{TAILNET}:9222"}):
        async with tailnet_box.client.ws_connect("/devtools/page/AAAA1111", headers=headers) as socket:
            await socket.send_str(json.dumps({"id": 1, "method": "Page.enable"}))
            assert json.loads((await socket.receive()).data)["id"] == 1
    for origin in ("http://attacker.example", "http://127.0.0.1:9222", f"http://{TAILNET}:9333"):
        with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
            await tailnet_box.client.ws_connect("/devtools/page/AAAA1111",
                                                headers={"Host": f"{TAILNET}:9222", "Origin": origin})
        assert refused.value.status == 403


async def test_a_cross_site_post_to_the_tailnet_address_never_reaches_a_route(tailnet_box):
    for origin in ("https://attacker.example", "null", "http://127.0.0.1:9222"):
        answer = await tailnet_box.client.post("/sessions/s_one/open",
                                               headers={"Host": f"{TAILNET}:9222", "Origin": origin})
        assert answer.status == 403 and (await answer.json()) == {"error": "untrusted origin"}
    assert [launch["key"] for launch in tailnet_box.launcher.launches] == [MAIN]


async def test_the_main_browser_takes_no_parameters(box):
    answer = await box.client.get("/json/version?fingerprint=12345")
    assert answer.status == 400 and "fingerprint" in (await answer.json())["error"]


async def test_cdp_frames_pass_through_unchanged(box):
    async with box.client.ws_connect("/devtools/page/AAAA1111") as socket:
        command = '{"id": 7, "method": "Target.getTargets",   "params": {}}'
        await socket.send_str(command)
        assert json.loads((await socket.receive()).data) == {"id": 7, "result": {}}
        await socket.send_bytes(b"\x00\x01binary")
        assert (await socket.receive()).data == b"\x00\x01binary"
    assert box.main_chrome.received[0] == json.loads(command)
    assert box.main_chrome.received[1] == b"\x00\x01binary"


async def test_a_command_that_uses_the_browser_wakes_it_first(box, monkeypatch):
    woken = []

    async def wake(browser):
        woken.append(browser.key)

    monkeypatch.setattr(resting, "wake", wake)
    async with box.client.ws_connect("/devtools/page/AAAA1111") as socket:
        await socket.send_str(json.dumps({"id": 1, "method": "DOM.getDocument"}))
        await socket.receive()
        assert woken == []
        await socket.send_str(json.dumps({"id": 2, "method": "Input.dispatchMouseEvent", "params": {}}))
        await socket.receive()
        assert woken == [MAIN]


async def test_the_client_socket_ends_when_chromes_does(box):
    async with box.client.ws_connect("/devtools/browser/browser-guid") as socket:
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
        async with box.client.ws_connect("/devtools/page/AAAA1111", headers={"Origin": origin}) as socket:
            await socket.send_str(json.dumps({"id": 1, "method": "Page.enable"}))
            assert json.loads((await socket.receive()).data)["id"] == 1


async def test_a_cross_site_post_never_reaches_a_route(box):
    answer = await box.client.post("/sessions/s_one/open", headers={"Origin": "https://attacker.example"})
    assert answer.status == 403 and (await answer.json()) == {"error": "untrusted origin"}
    answer = await box.client.post("/sessions/s_one/open", headers={"Origin": "null"})
    assert answer.status == 403
    assert [launch["key"] for launch in box.launcher.launches] == [MAIN]


async def test_a_task_browser_opens_on_its_own_display(box, fake_displays):
    answer = await box.client.post("/sessions/s_task-one/open")
    assert answer.status == 200
    assert await answer.json() == {"session": "s_task-one", "display": ":100",
                                   "rfb_socket": str(box.browsers.config.screens_dir / "100"), "egress": "direct",
                                   "exit_ip": PROXY_IP, "timezone": "America/New_York"}
    main, task = box.launcher.launches
    assert task == {"key": "s_task-one", "seed": main["seed"], "profile": box.browsers.config.browsers_dir / "s_task-one",
                    "display": 100, "egress": "direct"}
    assert fake_displays.started == [100]
    again = await box.client.post("/sessions/s_task-one/open", json={})
    assert (await again.json())["display"] == ":100" and len(box.launcher.launches) == 2


async def test_task_browsers_opening_together_take_different_displays(box, fake_displays):
    answers = await asyncio.gather(*(box.client.post(f"/sessions/s_{name}/open") for name in ("a", "b", "c")))
    assert sorted([(await answer.json())["display"] for answer in answers]) == [":100", ":101", ":102"]


async def test_a_task_browsers_json_routes_its_sockets_through_its_route(box):
    await box.client.post("/sessions/s_one/open")
    answer = await box.client.get("/sessions/s_one/json/version")
    assert (await answer.json())["webSocketDebuggerUrl"] == (
        f"ws://127.0.0.1:{box.client.port}/sessions/s_one/devtools/browser/browser-guid")
    async with box.client.ws_connect("/sessions/s_one/devtools/page/AAAA1111") as socket:
        await socket.send_str(json.dumps({"id": 3, "method": "Page.enable"}))
        assert json.loads((await socket.receive()).data) == {"id": 3, "result": {}}
    assert box.launcher.chromes["s_one"].methods() == ["Page.enable"]


async def test_a_task_browser_that_is_not_open_is_not_found(box):
    answer = await box.client.get("/sessions/s_gone/json/list")
    assert answer.status == 404 and "POST /sessions/s_gone/open" in (await answer.json())["error"]


async def test_closing_a_task_browser_gives_back_its_display_and_profile_copy(box, fake_displays):
    await box.client.post("/sessions/s_one/open")
    copy = box.browsers.config.browsers_dir / "s_one"
    assert copy.exists()
    answer = await box.client.post("/sessions/s_one/close")
    assert await answer.json() == {"session": "s_one", "terminated": True}
    assert fake_displays.stopped == [100] and not copy.exists()
    assert box.launcher.chromes["s_one"].closed_by_browser_close.is_set()
    again = await box.client.post("/sessions/s_one/close")
    assert await again.json() == {"session": "s_one", "terminated": False}
    reopened = await box.client.post("/sessions/s_two/open")
    assert (await reopened.json())["display"] == ":100"


@pytest.mark.parametrize("key", ["12345", "main", "s_../x", "s_", "__default__"])
async def test_only_task_keys_open_and_close(box, key):
    assert (await box.client.post(f"/sessions/{key}/close")).status in (400, 404)
    assert (await box.client.post(f"/sessions/{key}/open")).status in (400, 404)


async def test_the_task_browser_limit_is_kept(aiohttp_client, box_config, fake_displays):
    config = BoxConfig(**{**box_config.__dict__, "task_browsers": 1})
    box = await make_box(aiohttp_client, config)
    assert (await box.client.post("/sessions/s_one/open")).status == 200
    full = await box.client.post("/sessions/s_two/open")
    assert full.status == 503 and "close one" in (await full.json())["error"]


async def test_the_task_browser_limit_is_kept_when_two_open_at_once(aiohttp_client, box_config, fake_displays):
    config = BoxConfig(**{**box_config.__dict__, "task_browsers": 1})
    box = await make_box(aiohttp_client, config)
    answers = await asyncio.gather(*(box.client.post(f"/sessions/s_{name}/open") for name in ("one", "two")))
    assert sorted(answer.status for answer in answers) == [200, 503]
    assert len([key for key in box.browsers.browsers if key != MAIN]) == 1


async def test_a_task_browser_keeps_its_egress(aiohttp_client, box_config, fake_displays):
    box = await make_box(aiohttp_client, box_config, proxy="http://user:pass@proxy.example:8080")
    assert box.launcher.launches[0]["egress"] == "proxy"
    assert (await (await box.client.post("/sessions/s_one/open", json={"egress": "direct"})).json())["egress"] == "direct"
    conflict = await box.client.post("/sessions/s_one/open", json={"egress": "proxy"})
    assert conflict.status == 409 and "runs on direct" in (await conflict.json())["error"]
    both = await box.client.post("/sessions/s_two/open", json={"egress": "direct", "site": "shop.example"})
    assert both.status == 400


async def test_a_site_picks_the_tables_egress(aiohttp_client, box_config, fake_displays):
    box = await make_box(aiohttp_client, box_config, proxy="http://user:pass@proxy.example:8080")
    a shop = await box.client.post("/sessions/s_one/open", json={"site": "www.shop.example"})
    a shop = await box.client.post("/sessions/s_two/open", json={"site": "shop.example"})
    assert (await a shop.json())["egress"] == "proxy" and (await a shop.json())["egress"] == "direct"


async def test_the_proxy_egress_needs_a_proxy(box):
    answer = await box.client.post("/sessions/s_one/open", json={"egress": "proxy"})
    assert answer.status == 400 and "no proxy" in (await answer.json())["error"]


async def test_a_task_browser_nobody_uses_closes(aiohttp_client, box_config, fake_displays):
    config = BoxConfig(**{**box_config.__dict__, "unattended_seconds": 0.05})
    box = await make_box(aiohttp_client, config)
    await box.client.post("/sessions/s_one/open")
    async with box.client.ws_connect("/sessions/s_one/devtools/page/AAAA1111"):
        await asyncio.sleep(0.1)
        assert box.browsers.running("s_one") is not None
    await asyncio.sleep(0.2)
    assert box.browsers.running("s_one") is None and fake_displays.stopped == [100]


async def test_awake_holds_a_browser_and_lets_it_go(box):
    assert (await box.client.post("/awake", data="{}")).status == 415
    assert (await box.client.post("/awake", json={"awake": "yes"})).status == 400
    assert await (await box.client.post("/awake", json={"awake": True})).json() == {"awake": True}
    assert box.browsers.browsers[MAIN].kept_awake is True
    await box.client.post("/awake", json={"awake": False})
    assert box.browsers.browsers[MAIN].kept_awake is False
    assert (await box.client.post("/sessions/s_none/awake", json={"awake": True})).status == 404


async def test_the_status_names_each_browser(box):
    status = await (await box.client.get("/")).json()
    assert status["active"] == 1 and status["max_processes"] == 4
    main = status["processes"][MAIN]
    assert main["display"] == ":99" and main["egress"] == "direct"
    assert main["rfb_socket"] == str(box.browsers.config.screens_dir / "99")
    assert set(main) == {"pid", "port", "seed", "connections", "idle_cleanup_pending", "timezone", "locale", "egress",
                         "exit_ip", "geoip", "display", "rfb_socket", "resting", "kept_awake", "idle_seconds"}


def page_answers(chrome, bounds, metrics, inner_width):
    chrome.answers.update({
        "Browser.getWindowForTarget": {"windowId": 1, "bounds": bounds},
        "Page.getLayoutMetrics": metrics,
        "Page.getFrameTree": {"frameTree": {"frame": {"id": "FRAME"}}},
        "Page.createIsolatedWorld": {"executionContextId": 9},
        "Runtime.evaluate": lambda params: {"result": {"value": inner_width}} if params.get("contextId") == 9
        else RuntimeError("read in the page's own world"),
    })


MAXIMIZED = {"left": 0, "top": 0, "width": 1920, "height": 1080, "windowState": "maximized"}
FLAT = {"visualViewport": {"clientWidth": 1920, "clientHeight": 907, "scale": 1, "zoom": 1},
        "cssVisualViewport": {"clientWidth": 1920}}


@pytest.fixture
def xdotool(monkeypatch):
    sent = SimpleNamespace(scripts=[], displays=[])

    async def run_script(steps, display):
        sent.scripts.append(steps)
        sent.displays.append(display)

    async def run_xdotool(argv, display):
        assert argv == ["getmouselocation", "--shell"]
        return "X=105\nY=183\nSCREEN=0\nWINDOW=1\n"

    monkeypatch.setattr(native_input, "run_script", run_script)
    monkeypatch.setattr(native_input, "run_xdotool", run_xdotool)
    return sent


async def test_input_lands_on_the_tabs_display_and_answers_the_real_cursor(box, xdotool):
    page_answers(box.main_chrome, MAXIMIZED, FLAT, 1920)
    answer = await box.client.post("/input", json={"target": "AAAA1111", "actions": [
        {"type": "click", "x": 5, "y": 6}, {"type": "path", "points": [[10, 20, 0], [15, 22, 16]]}]})
    assert await answer.json() == {"ok": True, "origin": [0, 173], "zoom": 1.0, "actions": 2, "cursor": [105.0, 10.0]}
    commands = [argv for _, argv in xdotool.scripts[0]]
    assert commands == [["mousemove", "5", "179"], ["mousedown", "1"], ["mouseup", "1"],
                        ["mousemove", "10", "193"], ["mousemove", "15", "195"]]
    assert xdotool.displays == [":99"]
    # The tab is brought to the front before anything is measured.
    assert box.main_chrome.methods()[0] == "Page.bringToFront"


async def test_no_actions_just_reads_the_cursor(box, xdotool):
    page_answers(box.main_chrome, MAXIMIZED, FLAT, 1920)
    answer = await (await box.client.post("/input", json={"target": "AAAA1111", "actions": []})).json()
    assert answer["cursor"] == [105.0, 10.0] and xdotool.scripts == [[]]


async def test_input_to_a_task_browser_goes_to_its_display(box, xdotool):
    await box.client.post("/sessions/s_one/open")
    box.launcher.chromes["s_one"].pages = ["BBBB2222"]
    page_answers(box.launcher.chromes["s_one"], MAXIMIZED, FLAT, 1920)
    answer = await box.client.post("/input", json={"target": "BBBB2222", "actions": [{"type": "move", "x": 1, "y": 1}]})
    assert answer.status == 200 and xdotool.displays == [":100"]


async def test_input_refuses_a_pinch_zoomed_page_and_a_pane_beside_it(box, xdotool):
    page_answers(box.main_chrome, MAXIMIZED, {**FLAT, "visualViewport": {**FLAT["visualViewport"], "scale": 1.5}}, 1920)
    pinched = await box.client.post("/input", json={"target": "AAAA1111", "actions": []})
    assert pinched.status == 409 and "pinch" in (await pinched.json())["error"]
    page_answers(box.main_chrome, MAXIMIZED, FLAT, 1520)
    docked = await box.client.post("/input", json={"target": "AAAA1111", "actions": []})
    assert docked.status == 409 and "wider than the page" in (await docked.json())["error"]
    assert xdotool.scripts == []


@pytest.mark.parametrize("body, status", [
    ({"target": "not-a-tab", "actions": []}, 400),
    ({"target": "AAAA1111", "actions": [{"type": "teleport"}]}, 400),
    ({"target": "AAAA1111", "actions": {"type": "move"}}, 400),
    ({"target": "CCCC3333", "actions": []}, 404),
])
async def test_input_refuses_what_it_cannot_send(box, xdotool, body, status):
    answer = await box.client.post("/input", json=body)
    assert answer.status == status and "error" in await answer.json()


async def test_input_needs_json(box):
    assert (await box.client.post("/input", data="target=AAAA1111")).status == 415


async def test_egress_without_a_site_is_the_table_and_the_exit_ips(aiohttp_client, box_config, fake_displays):
    box = await make_box(aiohttp_client, box_config, proxy="http://proxy.example:8080")
    table = await (await box.client.get("/egress")).json()
    assert table["exit_ips"] == {"direct": DIRECT_IP, "proxy": PROXY_IP}
    choice = await (await box.client.get("/egress?site=www.shop.example")).json()
    assert (choice["site"], choice["egress"], choice["exit_ip"]) == ("shop.example", "proxy", PROXY_IP)


BANNED = "https://geo.vendor-captcha.com/captcha/?initialCid=x&cid=y&t=bv&referer=https%3A%2F%2Fwww.shop.example"


@pytest.mark.parametrize("token_file, authorization", [("box-token", None), ("box-token", "Bearer guess"),
                                                       (None, "Bearer ")])
async def test_an_egress_report_needs_the_api_token(box, token_file, authorization):
    if token_file:
        (box.browsers.config.data_dir / "api-token").write_text(token_file + "\n")
    headers = {"Authorization": authorization} if authorization else {}
    answer = await box.client.post("/egress/report", json={"site": "shop.example", "egress": "direct",
                                                           "observation": {"title": "", "text": ""}}, headers=headers)
    assert answer.status == 401


async def test_a_settled_report_moves_the_site_and_drops_the_vendors_cookies(aiohttp_client, box_config,
                                                                             fake_displays):
    box = await make_box(aiohttp_client, box_config, proxy="http://proxy.example:8080")
    (box_config.data_dir / "api-token").write_text("box-token\n")
    box.main_chrome.answers["Storage.getCookies"] = {"cookies": [
        {"name": "a vendor", "value": "v", "domain": ".shop.example", "path": "/", "secure": True, "httpOnly": False},
        {"name": "session", "value": "s", "domain": "www.shop.example", "path": "/"},
        {"name": "a vendor", "value": "w", "domain": ".other.com", "path": "/"}]}
    answer = await box.client.post("/egress/report", headers={"Authorization": "Bearer box-token"}, json={
        "site": "shop.example", "egress": "direct", "observation": {"title": "shop.example", "text": "", "frames": [BANNED]}})
    result = await answer.json()
    assert answer.status == 200 and result["verdict"]["ban"] is True
    # A named ban on direct moves a a vendor site to the proxy at once.
    assert (result["egress"], result["moved"], result["cookies_dropped"]) == ("proxy", True, ["a vendor"])
    set_cookies = next(message for message in box.main_chrome.received
                       if isinstance(message, dict) and message["method"] == "Storage.setCookies")
    assert set_cookies["params"]["cookies"] == [{"name": "a vendor", "value": "v", "domain": ".shop.example", "path": "/",
                                                 "secure": True, "httpOnly": False, "expires": 1}]


async def test_a_report_it_cannot_read_is_refused(box):
    (box.browsers.config.data_dir / "api-token").write_text("box-token")
    answer = await box.client.post("/egress/report", headers={"Authorization": "Bearer box-token"},
                                   json={"site": "shop.example"})
    assert answer.status == 400 and "bad report" in (await answer.json())["error"]


async def test_a_main_browser_that_fails_to_start_answers_why(aiohttp_client, box_config, fake_displays):
    from stealthbox.box.browsers import BrowserError

    launcher = FakeLauncher()
    launcher.failure = BrowserError("GeoIP resolution failed: no echo service gave the exit IP", 502)
    egress = Egress(box_config.egress_table_path, None, lambda through: DIRECT_IP)
    client = await aiohttp_client(make_app(Browsers(box_config, launcher, egress), egress,
                                           box_config.data_dir / "api-token"))
    answer = await client.get("/json/version")
    assert answer.status == 502 and "GeoIP" in (await answer.json())["error"]
    assert (await client.get("/ready")).status == 503
