"""When the outside world is not as expected, and when the command line is wrong."""

import socket

import pytest

from stealthbox.client.api import Api
from stealthbox.client.result import ClientError
from tests.support.fake_api import TOKEN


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


def test_a_401_passes_the_apis_error_through_and_never_prints_the_token(run, api):
    api.token = "a-different-token"
    result = run("tasks", "--json")
    assert result.code == 1
    assert result.json == {"ok": False, "error": "the API token is wrong", "next": "stealthbox start"}
    assert TOKEN not in result.out + result.err


def test_the_data_folder_is_not_set(run):
    result = run("status", "--json", environ={})
    assert result.code == 1
    assert "STEALTHBOX_DATA is not set" in result.json["error"]


def test_an_answer_that_is_not_json(run, api):
    api.break_with = (200, b"<html>hello</html>")
    result = run("status", "--json")
    assert result.code == 1
    assert result.json["error"] == "the Stealthbox API answered with something that is not JSON"


def test_an_error_with_no_message(run, api):
    api.break_with = (502, b"bad gateway")
    result = run("status", "--json")
    assert result.json == {"ok": False, "error": "the Stealthbox API answered HTTP 502 with no error message",
                           "next": None}


def test_an_answer_in_a_shape_the_client_does_not_know(run, api):
    api.status = {"ready": True}
    result = run("status", "--json")
    assert result.code == 1
    assert "missing 'model_key'" in result.json["error"]


def test_every_call_has_a_timeout(api, data):
    api.delay_seconds = 1.0
    client_api = Api(f"http://127.0.0.1:{api.port}", data / "api-token", request_seconds=0.2)
    with pytest.raises(ClientError) as raised:
        client_api.get("/v1/status")
    assert raised.value.message.endswith("did not answer within 0.2 seconds")
    assert raised.value.next_step == "stealthbox status"


def test_a_proxy_in_the_environment_is_not_used(run, api, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    assert run("status", "--json").code == 0


# usage -------------------------------------------------------------------------------------------------

USAGE = ['stealthbox chat "<message>" [--task <id>] [--wait <seconds>] [--json]']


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
    ["key", "--wait", "-1"],
])
def test_wrong_usage_exits_2_and_says_so_as_json(run, api, arguments):
    result = run(*arguments, "--json")
    assert result.code == 2
    body = result.json
    assert body["ok"] is False and body["error"].startswith("wrong usage:") and body["next"]
    assert api.requests == []


def test_abbreviated_flags_are_not_guessed(run, api):
    assert run("chat", "hi", "--wai", "5", "--json").code == 2
