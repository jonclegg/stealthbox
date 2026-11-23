"""When the outside world is not as expected, and when the command line is wrong."""

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from stealthbox.client import render
from stealthbox.client.api import Api
from stealthbox.client.result import ClientError


class OddServer:
    """A server that answers every request the same wrong way, which the real API never does: what the
    client does when something other than Stealthbox, or a broken one, is on the port."""

    def __init__(self, status: int, payload: bytes, silent: bool = False):
        # A silent server holds each request until it stops and never answers: answering a
        # client that gave up would write to a closed socket.
        released = self.released = threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *arguments):
                pass

            def do_GET(self):
                if silent:
                    released.wait()
                    return
                self.send_response(status)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True).start()

    def stop(self) -> None:
        self.released.set()
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def odd_server():
    servers = []

    def start(status: int, payload: bytes, silent: bool = False) -> OddServer:
        servers.append(OddServer(status, payload, silent))
        return servers[-1]
    yield start
    for server in servers:
        server.stop()


def environment_for(folder, port: int, token: str = "a-token") -> dict:
    folder.mkdir()
    (folder / "api-token").write_text(token + "\n")
    return {"STEALTHBOX_DATA": str(folder), "STEALTHBOX_API_PORT": str(port)}


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_the_api_is_not_reachable(run, data):
    environ = {"STEALTHBOX_DATA": str(data), "STEALTHBOX_API_PORT": str(free_port())}
    result = run("status", "--json", environ=environ)
    assert result.code == 1
    body = result.json
    assert body["ok"] is False and body["next"] == "stealthbox start"
    assert body["error"].startswith("the Stealthbox API at http://127.0.0.1:") and "is not reachable" in body["error"]
    text = run("status", environ=environ)
    assert (text.out, text.code) == ("", 1)
    assert text.err.endswith("Next: stealthbox start\n")


def test_the_token_file_is_missing(run, api, tmp_path):
    tmp_path = tmp_path / "empty"
    tmp_path.mkdir()
    environ = {"STEALTHBOX_DATA": str(tmp_path), "STEALTHBOX_API_PORT": str(api.port)}
    result = run("tasks", "--json", environ=environ)
    assert result.code == 1
    assert result.json == {"ok": False, "error": f"there is no API token at {tmp_path}/api-token",
                           "next": "stealthbox start"}
    assert api.requests == []


def test_the_token_file_is_empty(run, api, tmp_path):
    tmp_path = tmp_path / "empty"
    tmp_path.mkdir()
    (tmp_path / "api-token").write_text("\n")
    environ = {"STEALTHBOX_DATA": str(tmp_path), "STEALTHBOX_API_PORT": str(api.port)}
    assert run("tasks", "--json", environ=environ).code == 1


def test_a_401_passes_the_apis_error_through_and_never_prints_the_token(run, api, tmp_path):
    environ = environment_for(tmp_path / "other", api.port, "a-different-token")
    result = run("tasks", "--json", environ=environ)
    assert result.code == 1
    assert result.json == {"ok": False, "next": "stealthbox start",
                           "error": f"the Stealthbox API did not accept the token in {tmp_path}/other/api-token"}
    assert "a-different-token" not in result.out + result.err
    assert api.token not in result.out + result.err


def test_the_data_folder_is_not_set(run):
    result = run("status", "--json", environ={})
    assert result.code == 1
    assert "STEALTHBOX_DATA is not set" in result.json["error"]


def test_an_answer_that_is_not_json(run, odd_server, tmp_path):
    environ = environment_for(tmp_path / "odd", odd_server(200, b"<html>hello</html>").port)
    result = run("status", "--json", environ=environ)
    assert result.code == 1
    assert result.json["error"] == "the Stealthbox API answered with something that is not JSON"


def test_an_error_with_no_message(run, odd_server, tmp_path):
    environ = environment_for(tmp_path / "odd", odd_server(502, b"bad gateway").port)
    result = run("status", "--json", environ=environ)
    assert result.json == {"ok": False, "error": "the Stealthbox API answered HTTP 502 with no error message",
                           "next": None}


def test_an_answer_in_a_shape_the_client_does_not_know(run, odd_server, tmp_path):
    environ = environment_for(tmp_path / "odd", odd_server(200, json.dumps({"ready": True}).encode()).port)
    result = run("status", "--json", environ=environ)
    assert result.code == 1
    assert "missing 'model_key_set'" in result.json["error"]


def test_every_call_has_a_timeout(odd_server, tmp_path):
    server = odd_server(200, b"{}", silent=True)
    environment_for(tmp_path / "odd", server.port)
    client_api = Api(f"http://127.0.0.1:{server.port}", tmp_path / "odd" / "api-token", request_seconds=0.2)
    with pytest.raises(ClientError) as raised:
        client_api.get("/v1/status")
    assert raised.value.message.endswith("did not answer within 0.2 seconds")
    assert raised.value.next_step == "stealthbox status"


def test_a_proxy_in_the_environment_is_not_used(run, api, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    assert run("status", "--json").code == 0


# usage -------------------------------------------------------------------------------------------------

USAGE = ['stealthbox chat "<message>" [--task <id>] [--message-id <id>] [--tab <target id>] [--wait <seconds>] [--json]']


def test_usage_error_in_json_mode(run_process, api):
    result = run_process("chat", "--json")
    assert result.code == 2
    assert result.json == {
        "ok": False,
        "error": "wrong usage: the following arguments are required: message. Usage: " + USAGE[0],
        "next": "stealthbox chat --help"}
    assert result.err == ""


def test_usage_error_in_text_mode(run_process, api):
    result = run_process("chat")
    assert (result.code, result.out) == (2, "")
    assert result.err == ("Error: wrong usage: the following arguments are required: message. Usage: "
                          + USAGE[0] + "\nNext: stealthbox chat --help\n")


@pytest.mark.parametrize("arguments", [
    [], ["frobnicate"], ["chat", ""], ["chat", "hi", "--wait", "-5"], ["chat", "hi", "--wait", "soon"],
    ["chat", "hi", "--bogus"], ["wait"], ["task"], ["stop-task"], ["close", "a", "b"], ["login-link"],
    ["forget-login"], ["smoke"], ["smoke", "a.com", "--run", "x"], ["status", "extra"], ["help", "nothing"],
    ["key", "--wait", "5"],
])
def test_wrong_usage_exits_2_and_says_so_as_json(run, api, arguments):
    result = run(*arguments, "--json")
    assert result.code == 2
    body = result.json
    assert body["ok"] is False and body["error"].startswith("wrong usage:") and body["next"]
    assert api.requests == []


def test_abbreviated_flags_are_not_guessed(run, api):
    assert run("chat", "hi", "--wai", "5", "--json").code == 2


def test_a_bug_in_the_client_is_still_one_answer(run, api, monkeypatch):
    # First run in the image: a login's time the client could not format ended `stealthbox
    # logins --json` in a traceback, with nothing on stdout for the bot to read.
    def broken(seconds):
        raise TypeError("'str' object cannot be interpreted as an integer")
    monkeypatch.setattr(render, "clock", broken)
    api.logins.save("example.com", "amy@example.com", "never shown")
    result = run("logins", "--json")
    assert result.code == 1
    assert result.json["ok"] is False and result.json["error"].startswith("the stealthbox client hit a bug: TypeError")
    assert "Traceback" in result.err
    text = run("logins")
    assert text.code == 1 and text.out == "" and "Error: the stealthbox client hit a bug" in text.err
