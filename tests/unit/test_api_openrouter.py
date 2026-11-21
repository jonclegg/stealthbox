"""The key check the API makes before saving a pasted key, against a stand-in for OpenRouter."""

from __future__ import annotations

import http.server
import socket
import threading
import time

import pytest

from stealthbox.api import openrouter
from stealthbox.api.openrouter import KeyRejected, check_key


class Answers(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_arguments) -> None:
        pass

    def do_GET(self) -> None:  # noqa: N802 - http.server's name
        self.server.seen.append(self.headers.get("Authorization"))
        if self.server.status == "silent":
            time.sleep(2)
            return
        self.send_response(self.server.status)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")


@pytest.fixture
def openrouter_stand_in(monkeypatch):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Answers)
    server.daemon_threads = True
    server.status, server.seen = 200, []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(openrouter, "KEY_URL", f"http://127.0.0.1:{server.server_address[1]}/api/v1/key")
    yield server
    server.shutdown()


def test_a_key_openrouter_knows_passes_and_is_sent_as_the_bearer(openrouter_stand_in):
    check_key("sk-or-v1-good", 5)
    assert openrouter_stand_in.seen == ["Bearer sk-or-v1-good"]


@pytest.mark.parametrize("status, said", [(401, "OpenRouter does not recognise that key."),
                                          (503, "OpenRouter answered 503; try again in a moment.")])
def test_a_refusal_says_what_to_tell_the_person(openrouter_stand_in, status, said):
    openrouter_stand_in.status = status
    with pytest.raises(KeyRejected) as rejected:
        check_key("sk-or-v1-bad", 5)
    assert str(rejected.value) == said and "sk-or" not in str(rejected.value)


def test_openrouter_out_of_reach_or_too_slow_is_a_rejection_not_a_crash(openrouter_stand_in, monkeypatch):
    openrouter_stand_in.status = "silent"
    with pytest.raises(KeyRejected, match="Could not reach OpenRouter"):
        check_key("sk-or-v1-good", 0.3)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed = probe.getsockname()[1]
    monkeypatch.setattr(openrouter, "KEY_URL", f"http://127.0.0.1:{closed}/api/v1/key")
    with pytest.raises(KeyRejected, match="Could not reach OpenRouter"):
        check_key("sk-or-v1-good", 1)
