"""The box client's HTTP calls against a stand-in control server: what each sends, what it
reads back, and that every failure is a BoxError saying which route, never a secret."""

from __future__ import annotations

import http.server
import json
import threading

import pytest

from stealthbox.config import Config, ConfigError
from stealthbox.pool.box import Box, BoxError, Opened


class ControlServer(http.server.ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.requests: list[dict] = []
        self.answers: dict[str, tuple[int, dict]] = {}
        threading.Thread(target=self.serve_forever, daemon=True).start()


class Handler(http.server.BaseHTTPRequestHandler):
    server: ControlServer

    def log_message(self, *arguments) -> None:
        pass

    def answer(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length)) if length else None
        self.server.requests.append({"method": self.command, "path": self.path, "body": body,
                                     "authorization": self.headers.get("Authorization")})
        status, payload = self.server.answers.get(self.path.split("?")[0], (404, {"error": "no such route"}))
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = answer


@pytest.fixture
def server():
    made = ControlServer()
    yield made
    made.shutdown()


@pytest.fixture
def box(server, tmp_path):
    token = tmp_path / "api-token"
    token.write_text("the-api-token\n")
    config = Config(data_dir=tmp_path, box_call_seconds=5, browser_open_seconds=5, box_ready_seconds=1)
    return Box(f"http://127.0.0.1:{server.server_address[1]}", token, config)


BOTS = "b_" + "Kq7" * 7 + "Z"


def test_a_bots_browser_is_opened_for_the_site_it_names(server, box):
    server.answers[f"/sessions/{BOTS}/open"] = (200, {"session": BOTS, "display": ":100",
                                                      "rfb_socket": "/run/stealthbox/screens/100",
                                                      "egress": "proxy", "opened": 1_700_000_000.0})
    assert box.open(BOTS, "bootshop.com") == Opened(display=":100", rfb_socket="/run/stealthbox/screens/100",
                                               egress="proxy", opened=1_700_000_000.0)
    box.open(BOTS, None)
    box.open(BOTS, None, "proxy")
    assert [request["body"] for request in server.requests] == [{"site": "bootshop.com"}, {}, {"egress": "proxy"}]
    assert box.cdp_url(BOTS) == f"{box.url}/sessions/{BOTS}"


def test_a_refusal_says_which_route_and_carries_its_status(server, box):
    server.answers[f"/sessions/{BOTS}/open"] = (503, {"error": "3 session browsers are open"})
    with pytest.raises(BoxError) as refused:
        box.open(BOTS, None)
    assert refused.value.status == 503 and f"POST /sessions/{BOTS}/open (503)" in str(refused.value)


def test_a_box_that_does_not_answer_is_a_box_error_and_not_ready(tmp_path):
    (tmp_path / "api-token").write_text("the-api-token\n")
    box = Box("http://127.0.0.1:9", tmp_path / "api-token",
              Config(data_dir=tmp_path, box_call_seconds=1, browser_open_seconds=1, box_ready_seconds=1))
    with pytest.raises(BoxError) as unreached:
        box.close(BOTS)
    assert unreached.value.status is None and f"did not answer POST /sessions/{BOTS}/close" in str(unreached.value)
    assert box.ready() is False


def test_ready_is_the_boxs_own_answer(server, box):
    assert box.ready() is False
    server.answers["/ready"] = (200, {"ready": True})
    assert box.ready() is True


def test_what_only_the_api_may_ask_carries_the_api_token_and_no_error_shows_it(server, box):
    """Listing, opening, closing, holding and keeping awake are the API's; readiness, a
    browser's pages and input are anyone's on this computer."""
    server.answers[f"/sessions/{BOTS}/held"] = (200, {"held": True})
    box.held(BOTS, True)
    server.answers[f"/sessions/{BOTS}/awake"] = (200, {"awake": True})
    box.awake(BOTS, True)
    server.answers[f"/sessions/{BOTS}/open"] = (200, {"display": ":100", "rfb_socket": "/s", "egress": "direct",
                                                      "opened": 1.0})
    box.open(BOTS, None)
    server.answers[f"/sessions/{BOTS}/close"] = (200, {"terminated": True})
    box.close(BOTS)
    server.answers["/"] = (200, {"processes": {}})
    box.sessions()
    assert all(request["authorization"] == "Bearer the-api-token" for request in server.requests)
    assert [request["body"] for request in server.requests][:2] == [{"held": True}, {"awake": True}]
    server.requests.clear()
    box.ready()
    server.answers[f"/sessions/{BOTS}/json/list"] = (200, [])
    box.pages(BOTS)
    server.answers["/input"] = (200, {"cursor": [0, 0]})
    box.input(BOTS, "ABCDEF0123", [])
    assert [request["authorization"] for request in server.requests] == [None, None, None]
    server.answers[f"/sessions/{BOTS}/held"] = (403, {"error": "this route takes the box's API token"})
    with pytest.raises(BoxError) as refused:
        box.held(BOTS, False)
    assert "the-api-token" not in str(refused.value)


def test_input_names_the_browser_and_answers_the_real_cursor(server, box):
    server.answers["/input"] = (200, {"ok": True, "cursor": [412.0, 300.5]})
    assert box.input(BOTS, "ABCDEF0123", [{"type": "click", "x": 412, "y": 300}]) == [412.0, 300.5]
    assert server.requests[0]["body"] == {"browser": BOTS, "target": "ABCDEF0123",
                                          "actions": [{"type": "click", "x": 412, "y": 300}]}


def test_the_sessions_the_box_has_and_a_browsers_pages(server, box):
    server.answers["/"] = (200, {"processes": {
        "main": {"egress": "direct", "opened": 1.0, "idle_seconds": 5},
        BOTS: {"egress": "proxy", "opened": 1_700_000_000.0, "idle_seconds": 42, "held": False}}})
    assert box.sessions() == {BOTS: {"egress": "proxy", "opened": 1_700_000_000.0, "idle_seconds": 42, "held": False}}
    server.answers[f"/sessions/{BOTS}/json/list"] = (200, [
        {"id": "ABCDEF0123", "type": "page", "url": "https://a.example/", "title": "A"},
        {"id": "0123ABCDEF", "type": "iframe", "url": "https://b.example/", "title": ""},
        {"id": "FEDCBA9876", "type": "page", "url": "about:blank", "title": ""}])
    assert [page["id"] for page in box.pages(BOTS)] == ["ABCDEF0123", "FEDCBA9876"], "pages only, front first"


def test_the_tab_check_before_a_connect_outlasts_its_own_waits(tmp_path):
    """It waits on an unborn tab, each tab's answer and the closing: a wait around it no
    longer than those cut it off with a BoxError on a slow browser."""
    config = Config(data_dir=tmp_path)
    assert config.tabs_check_seconds > config.unborn_tab_seconds + config.tab_answer_seconds + config.closing_tabs_seconds
    with pytest.raises(ConfigError, match="tab check"):
        Config(data_dir=tmp_path, tabs_check_seconds=config.box_call_seconds / 2).check()


def test_the_proxies_a_bot_may_name_come_from_the_box(server, box):
    listed = [{"egress": "proxy", "place": None, "country": None}, {"egress": "tokyo", "place": "Tokyo", "country": "JP"}]
    server.answers["/proxies"] = (200, {"proxies": listed})
    assert box.proxies() == listed
    server.answers["/proxies"] = (502, {"error": "the proxy directory at http://relay/proxies could not be asked"})
    with pytest.raises(BoxError, match="could not be asked") as failed:
        box.proxies()
    assert failed.value.status == 502
