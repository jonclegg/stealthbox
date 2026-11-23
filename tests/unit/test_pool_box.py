"""The box client's HTTP calls against a stand-in control server: what each sends, what it
reads back, and that every failure is a BoxError saying which route, never a secret."""

from __future__ import annotations

import http.server
import json
import threading

import pytest

from stealthbox.config import Config, ConfigError
from stealthbox.pool.box import Box, BoxError, Opened, session_key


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


def test_a_tasks_browser_is_opened_for_the_site_its_message_names(server, box):
    server.answers["/sessions/s_task-one/open"] = (200, {"session": "s_task-one", "display": ":100",
                                                         "rfb_socket": "/run/stealthbox/screens/100",
                                                         "egress": "proxy"})
    assert box.open(session_key("task-one"), "shop.example") == Opened(display=":100", rfb_socket="/run/stealthbox/screens/100",
                                                                  egress="proxy")
    box.open("s_task-one", None)
    assert [request["body"] for request in server.requests] == [{"site": "shop.example"}, {}]
    assert box.cdp_url("s_task-one") == f"{box.url}/sessions/s_task-one"


def test_a_refusal_says_which_route_and_carries_its_status(server, box):
    server.answers["/sessions/s_task-one/open"] = (503, {"error": "3 task browsers are open"})
    with pytest.raises(BoxError) as refused:
        box.open("s_task-one", None)
    assert refused.value.status == 503 and "POST /sessions/s_task-one/open (503)" in str(refused.value)


def test_a_box_that_does_not_answer_is_a_box_error_and_not_ready(tmp_path):
    box = Box("http://127.0.0.1:9", tmp_path / "api-token",
              Config(data_dir=tmp_path, box_call_seconds=1, browser_open_seconds=1, box_ready_seconds=1))
    with pytest.raises(BoxError) as unreached:
        box.close("s_task-one")
    assert unreached.value.status is None and "did not answer POST /sessions/s_task-one/close" in str(unreached.value)
    assert box.ready() is False


def test_ready_is_the_boxs_own_answer(server, box):
    assert box.ready() is False
    server.answers["/ready"] = (200, {"ready": True})
    assert box.ready() is True


def test_the_egress_report_alone_carries_the_api_token_and_no_error_shows_it(server, box):
    server.answers["/egress"] = (200, {"site": "shop.example", "egress": "direct", "reason": "loaded"})
    assert box.egress("shop.example")["egress"] == "direct"
    server.answers["/egress/report"] = (401, {"error": "the egress report takes the box's API token"})
    with pytest.raises(BoxError) as refused:
        box.report_egress("shop.example", "direct", {"title": "a shop"})
    assert [request["authorization"] for request in server.requests] == [None, "Bearer the-api-token"]
    assert server.requests[1]["body"] == {"site": "shop.example", "egress": "direct", "observation": {"title": "a shop"}}
    assert "the-api-token" not in str(refused.value)


def test_input_goes_to_the_tab_and_answers_the_real_cursor(server, box):
    server.answers["/input"] = (200, {"ok": True, "cursor": [412.0, 300.5]})
    assert box.input("ABCDEF0123", [{"type": "click", "x": 412, "y": 300}]) == [412.0, 300.5]
    assert server.requests[0]["body"] == {"target": "ABCDEF0123", "actions": [{"type": "click", "x": 412, "y": 300}]}


def test_awake_and_the_sessions_the_box_has(server, box):
    server.answers["/sessions/s_task-one/awake"] = (200, {"awake": True})
    server.answers["/"] = (200, {"processes": {"main": {"egress": "direct"}, "s_task-one": {"egress": "proxy"},
                                               "s_task-two": {"egress": "direct"}}})
    box.awake("s_task-one", True)
    assert server.requests[0]["body"] == {"awake": True}
    assert box.sessions() == {"s_task-one": "proxy", "s_task-two": "direct"}


def test_the_main_browser_its_tabs_and_holding_it_awake(server, box):
    """A task in the caller's tab works in the main browser: on its display, through its own CDP."""
    server.answers["/"] = (200, {"processes": {"main": {"egress": "direct", "display": ":99",
                                                        "rfb_socket": "/run/stealthbox/screens/99"}}})
    assert box.main_browser() == Opened(display=":99", rfb_socket="/run/stealthbox/screens/99", egress="direct")
    server.answers["/json/list"] = (200, [{"id": "ABCDEF0123", "type": "page", "url": "https://a.example/", "title": "A"},
                                          {"id": "0123ABCDEF", "type": "iframe", "url": "https://b.example/", "title": ""},
                                          {"id": "FEDCBA9876", "type": "page", "url": "about:blank", "title": ""}])
    assert box.tabs() == {"ABCDEF0123": "https://a.example/", "FEDCBA9876": "about:blank"}
    # The console's list: pages only, in the browser's order, with their titles.
    assert box.open_tabs() == [{"id": "ABCDEF0123", "url": "https://a.example/", "title": "A"},
                               {"id": "FEDCBA9876", "url": "about:blank", "title": ""}]
    server.answers["/awake"] = (200, {"awake": False})
    box.awake(None, False)
    assert server.requests[-1]["path"] == "/awake" and server.requests[-1]["body"] == {"awake": False}
    assert box.cdp_url(None) == box.url
    server.answers["/"] = (200, {"processes": {}})
    with pytest.raises(BoxError, match="the main browser is not running"):
        box.main_browser()


def test_the_tab_check_before_a_connect_outlasts_its_own_waits(tmp_path):
    """It waits on an unborn tab, each tab's answer and the closing: a wait around it no
    longer than those cut it off with a BoxError on a slow browser."""
    config = Config(data_dir=tmp_path)
    assert config.tabs_check_seconds > config.unborn_tab_seconds + config.tab_answer_seconds + config.closing_tabs_seconds
    with pytest.raises(ConfigError, match="tab check"):
        Config(data_dir=tmp_path, tabs_check_seconds=config.box_call_seconds / 2).check()
