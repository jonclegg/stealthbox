"""Tests that run inside the built image, against the running box:

    docker cp tests/box stealthbox2:/tmp/box-tests
    docker exec stealthbox2 pip install pytest
    docker exec stealthbox2 python3 -m pytest -p no:cacheprovider -m box /tmp/box-tests

Each drives the real browsers through the control server on 127.0.0.1:9222, as the API
and outside CDP clients do, and serves its own pages from a local port.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from box_support import BOX, EVENTS_PAGE, box_get
from patchright.sync_api import Browser, Page, sync_playwright

from stealthbox.config import BoxConfig


def pytest_configure(config):
    config.addinivalue_line("markers", "box: runs inside the built image")


@pytest.fixture(scope="session")
def box_config() -> BoxConfig:
    return BoxConfig.from_environment()


@pytest.fixture(scope="session", autouse=True)
def ready() -> None:
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        try:
            if box_get("/ready")["ready"]:
                return
        except OSError:
            pass
        time.sleep(2)
    raise AssertionError("the box did not become ready in 300 s")


@pytest.fixture(scope="session")
def site() -> Iterator[str]:
    class Pages(BaseHTTPRequestHandler):
        def do_GET(self):
            body = EVENTS_PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Pages)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()


@pytest.fixture(scope="session")
def playwright():
    with sync_playwright() as driver:
        yield driver


@pytest.fixture
def main_browser(playwright) -> Iterator[Browser]:
    browser = playwright.chromium.connect_over_cdp(BOX)
    yield browser
    browser.close()


@pytest.fixture
def page(main_browser, site) -> Iterator[Page]:
    context = main_browser.contexts[0]
    page = context.new_page()
    page.goto(site)
    page.bring_to_front()
    yield page
    page.close()
