"""The owner's proxy directory: what it lists, and what the box refuses to use."""

from __future__ import annotations

import http.server
import json
import threading

import pytest

from stealthbox.box.proxy_directory import DirectoryError, NamedProxy, ProxyDirectory, parse

TOKYO = {"name": "tokyo", "url": "socks5://relay.example:1080", "place": "Tokyo", "country": "JP"}


def test_a_listing_gives_each_proxys_name_address_and_where_it_leaves_from():
    listing = {"proxies": [TOKYO, {"name": "eu-west-1", "url": "http://relay.example:3128", "state": "idle"}]}
    assert parse(listing) == [NamedProxy("tokyo", "socks5://relay.example:1080", "Tokyo", "JP"),
                              NamedProxy("eu-west-1", "http://relay.example:3128", None, None)]
    assert parse({"proxies": []}) == []


@pytest.mark.parametrize("listing, message", [
    ([TOKYO], "proxies"),
    ({"proxies": "tokyo"}, "proxies"),
    ({"proxies": [{"name": "tokyo"}]}, "a name and a url"),
    ({"proxies": ["tokyo"]}, "a name and a url"),
    ({"proxies": [{**TOKYO, "name": "Tokyo 1"}]}, "cannot be named"),
    ({"proxies": [{**TOKYO, "name": "direct"}]}, "cannot be named"),
    ({"proxies": [{**TOKYO, "name": "proxy"}]}, "cannot be named"),
    ({"proxies": [TOKYO, TOKYO]}, "two proxies are named tokyo"),
    ({"proxies": [{**TOKYO, "url": "relay.example:1080"}]}, "url must be"),
    ({"proxies": [{**TOKYO, "url": "ftp://relay.example"}]}, "url must be"),
    ({"proxies": [{**TOKYO, "url": "http://user:pass@relay.example:8080"}]}, "no username and password"),
    ({"proxies": [{**TOKYO, "place": 7}]}, "place must be text"),
])
def test_a_listing_with_one_entry_the_box_cannot_use_is_refused_whole(listing, message):
    with pytest.raises(DirectoryError, match=message):
        parse(listing)


@pytest.fixture
def served():
    """A directory served on this computer: `answers` is what each GET gets next."""
    answers: list[bytes] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = answers.pop(0)
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *arguments):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/proxies", answers
    server.shutdown()
    server.server_close()


def test_the_directory_is_asked_each_time_so_a_new_proxy_is_there_without_a_restart(served):
    url, answers = served
    answers += [json.dumps({"proxies": []}).encode(), json.dumps({"proxies": [TOKYO]}).encode()]
    directory = ProxyDirectory(url)
    assert directory.proxies() == []
    assert [proxy.name for proxy in directory.proxies()] == ["tokyo"]


def test_an_answer_that_is_no_listing_names_the_directory(served):
    url, answers = served
    answers += [b"<html>not a listing</html>", json.dumps({"proxies": [{"name": "tokyo"}]}).encode()]
    with pytest.raises(DirectoryError, match="could not be asked"):
        ProxyDirectory(url).proxies()
    with pytest.raises(DirectoryError, match=f"the proxy directory at {url}: every proxy needs"):
        ProxyDirectory(url).proxies()


def test_a_directory_that_is_not_there_is_an_error_not_an_empty_list():
    with pytest.raises(DirectoryError, match="could not be asked"):
        ProxyDirectory("http://127.0.0.1:9/proxies", request_seconds=2).proxies()
