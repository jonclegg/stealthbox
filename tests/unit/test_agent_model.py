"""The OpenRouter client, against a fake OpenRouter on this machine; and reading answers."""

from __future__ import annotations

import http.server
import json
import threading
import time

import pytest

from stealthbox.agent.model import ASK_AGAIN, KEY_REFUSED, NO_CREDITS, NO_KEY, OpenRouter, parse_answer
from stealthbox.agent.types import ModelAccountError, ModelError, ModelRequest
from stealthbox.config import Config

ANSWER = '{"action": "wait"}'


def choice(content=ANSWER, finish_reason="stop", reasoning="looked", cost=0.002):
    return 200, {"choices": [{"message": {"content": content, "reasoning": reasoning}, "finish_reason": finish_reason}],
                 "usage": {"cost": cost}}


class FakeOpenRouter(http.server.ThreadingHTTPServer):
    """Answers each POST with the next of `answers`: (status, body) where a body that is not
    bytes is sent as JSON; a number is seconds to wait before answering nothing."""

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.answers: list = []
        self.received: list[dict] = []
        self.headers_seen: list[dict] = []
        threading.Thread(target=self.serve_forever, args=(0.05,), daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_address[1]}/api/v1/chat/completions"


class Handler(http.server.BaseHTTPRequestHandler):
    server: FakeOpenRouter

    def log_message(self, *_args):
        pass

    def do_POST(self):  # noqa: N802 - http.server's name
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.received.append(body)
        self.server.headers_seen.append(dict(self.headers))
        answer = self.server.answers.pop(0)
        if isinstance(answer, (int, float)):
            time.sleep(answer)
            return
        status, payload = answer
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def fake():
    server = FakeOpenRouter()
    yield server
    server.shutdown()


@pytest.fixture
def key(tmp_path):
    path = tmp_path / "model-key"
    path.write_text("sk-or-test-123\n")
    return path


def client(fake, key, tmp_path, **settings):
    return OpenRouter(Config(data_dir=tmp_path, model_api_url=fake.url, **settings), key)


def request(**more):
    return ModelRequest(model="deepseek/deepseek-v4.1-flash", text="What now?", image_jpeg=b"\xff\xd8jpeg",
                        max_tokens=8000, **more)


def test_an_answer_with_its_cost_and_reasoning(fake, key, tmp_path):
    fake.answers = [choice()]
    answer = client(fake, key, tmp_path).complete(request())
    assert (answer.content, answer.cost_usd, answer.reasoning) == (ANSWER, 0.002, "looked")
    [body] = fake.received
    assert body["model"] == "deepseek/deepseek-v4.1-flash" and body["max_tokens"] == 8000
    assert body["temperature"] == 0.1 and body["reasoning"] == {"effort": "low"}
    assert body["provider"] == {"sort": "latency"} and body["response_format"] == {"type": "json_object"}
    [message] = body["messages"]
    assert message["content"][0] == {"type": "text", "text": "What now?"}
    assert message["content"][1]["image_url"]["url"] == "data:image/jpeg;base64,/9hqcGVn"
    assert fake.headers_seen[0]["Authorization"] == "Bearer sk-or-test-123"
    assert fake.headers_seen[0]["X-Title"] == "Stealthbox"


def test_a_request_without_an_image_sends_text_alone(fake, key, tmp_path):
    fake.answers = [choice()]
    client(fake, key, tmp_path).complete(ModelRequest(model="m", text="Lessons?", image_jpeg=None))
    assert fake.received[0]["messages"] == [{"role": "user", "content": [{"type": "text", "text": "Lessons?"}]}]


def test_a_request_with_a_challenge_closeup_appends_the_zoomed_image_and_ruler_note(fake, key, tmp_path):
    fake.answers = [choice()]
    client(fake, key, tmp_path).complete(
        request(closeup_jpeg=b"\xff\xd8crop", closeup_box=(400, 200, 760, 520))
    )
    content = fake.received[0]["messages"][0]["content"]
    assert len(content) == 4
    assert content[0] == {"type": "text", "text": "What now?"}
    assert content[1]["image_url"]["url"] == "data:image/jpeg;base64,/9hqcGVn"
    assert content[2]["type"] == "text"
    assert "x=400..760, y=200..520" in content[2]["text"]
    assert content[3]["image_url"]["url"] == "data:image/jpeg;base64,/9hjcm9w"


def test_a_rejected_answer_goes_back_as_the_models_turn_with_the_ask_to_answer_again(fake, key, tmp_path):
    fake.answers = [choice()]
    client(fake, key, tmp_path).complete(request(rejected='<invoke name="click"/>' + "x" * 3000))
    messages = fake.received[0]["messages"]
    assert messages[1] == {"role": "assistant", "content": ('<invoke name="click"/>' + "x" * 3000)[:2000]}
    assert messages[2] == {"role": "user", "content": ASK_AGAIN}


def test_an_answer_cut_off_by_its_budget_is_asked_for_once_more_without_reasoning(fake, key, tmp_path):
    fake.answers = [choice(content="", finish_reason="length", cost=0.01), choice(cost=0.02)]
    answer = client(fake, key, tmp_path).complete(request())
    assert answer.content == ANSWER and answer.cost_usd == pytest.approx(0.03)
    assert [body["max_tokens"] for body in fake.received] == [8000, 8000]
    assert [body["reasoning"] for body in fake.received] == [{"effort": "low"}, {"effort": "none"}]


def test_only_once(fake, key, tmp_path):
    fake.answers = [choice(content="", finish_reason="length"), choice(content="", finish_reason="length")]
    with pytest.raises(ModelError, match="no answer"):
        client(fake, key, tmp_path).complete(request())
    assert len(fake.received) == 2


def test_an_empty_answer_for_another_reason_is_an_error(fake, key, tmp_path):
    fake.answers = [choice(content=None, finish_reason="stop")]
    with pytest.raises(ModelError, match="finish_reason stop"):
        client(fake, key, tmp_path).complete(request())


def test_no_credits_says_where_to_add_them(fake, key, tmp_path):
    fake.answers = [(402, {"error": {"message": "Insufficient credits"}})]
    with pytest.raises(ModelAccountError) as raised:
        client(fake, key, tmp_path).complete(request())
    assert str(raised.value) == NO_CREDITS and "openrouter.ai/settings/credits" in NO_CREDITS


def test_a_refused_key_says_how_to_replace_it(fake, key, tmp_path):
    fake.answers = [(401, {"error": {"message": "No auth credentials found"}})]
    with pytest.raises(ModelAccountError) as raised:
        client(fake, key, tmp_path).complete(request())
    assert str(raised.value) == KEY_REFUSED and "sk-or-test-123" not in str(raised.value)


def test_no_key_is_an_account_error(fake, tmp_path):
    with pytest.raises(ModelAccountError, match="stealthbox key"):
        client(fake, tmp_path / "missing", tmp_path).complete(request())
    (tmp_path / "empty").write_text("\n")
    with pytest.raises(ModelAccountError) as raised:
        client(fake, tmp_path / "empty", tmp_path).complete(request())
    assert str(raised.value) == NO_KEY


def test_a_key_set_mid_run_is_used_from_the_next_call(fake, key, tmp_path):
    fake.answers = [choice(), choice()]
    model = client(fake, key, tmp_path)
    model.complete(request())
    key.write_text("sk-or-new")
    model.complete(request())
    assert [headers["Authorization"] for headers in fake.headers_seen] == ["Bearer sk-or-test-123", "Bearer sk-or-new"]


def test_other_http_errors_are_worth_another_try(fake, key, tmp_path):
    fake.answers = [(503, {"error": {"message": "overloaded"}})]
    with pytest.raises(ModelError) as raised:
        client(fake, key, tmp_path).complete(request())
    assert not isinstance(raised.value, ModelAccountError)
    assert str(raised.value).startswith("OpenRouter 503: ") and "overloaded" in str(raised.value)


def test_a_200_with_no_choices_is_an_error_not_a_crash(fake, key, tmp_path):
    fake.answers = [(200, {"error": {"message": "Provider returned error", "code": 502}})]
    with pytest.raises(ModelError, match="no choices.*Provider returned error"):
        client(fake, key, tmp_path).complete(request())


@pytest.mark.parametrize("body", [b"<html>Bad gateway</html>", b"\xff\xfe not text", b"[1, 2]",
                                  json.dumps({"choices": [{"text": "old shape"}]}).encode()])
def test_a_body_that_is_not_an_answer_is_an_error_not_a_crash(fake, key, tmp_path, body):
    fake.answers = [(200, body)]
    with pytest.raises(ModelError):
        client(fake, key, tmp_path).complete(request())


def test_a_model_that_does_not_answer_in_time_is_an_error(fake, key, tmp_path):
    fake.answers = [1.0]
    started = time.monotonic()
    with pytest.raises(ModelError, match="did not answer"):
        client(fake, key, tmp_path, model_timeout_seconds=0.2).complete(request())
    assert time.monotonic() - started < 0.9


def test_nothing_listening_is_an_error(key, tmp_path):
    model = OpenRouter(Config(data_dir=tmp_path, model_api_url="http://127.0.0.1:9/nothing"), key)
    with pytest.raises(ModelError, match="did not answer"):
        model.complete(request())


@pytest.mark.parametrize(("raw", "parsed"), [
    ('{"action": "wait"}', {"action": "wait"}),
    ('```json\n{"action": "wait", "text": "{x}"}\n```', {"action": "wait", "text": "{x}"}),
    ('Thinking first. {"action": "click", "x": 1} Done.', {"action": "click", "x": 1}),
    ('<invoke name="click"><parameter name="x">10</parameter></invoke>', None),
    ("I will click the button.", None),
    ('{"action": "wait"', None),
    ("[1, 2]", None),
    ('{"a": 1} and {"b": 2}', None),
    ("", None),
])
def test_reading_the_json_object_out_of_an_answer(raw, parsed):
    assert parse_answer(raw) == parsed
