"""Two bots at once, each in a browser of its own opened through the API, as `stealthbox
open` opens it: their typing at the same moment lands only in their own pages, one bot
cannot send input to the other's page, and the main browser is not theirs to drive."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest
from box_support import API, BOX, box_post, in_page, target_id

from stealthbox.data import Data

pytestmark = pytest.mark.box

FIELD_PAGE = """<!doctype html><html><head><title>field</title></head><body style="margin:0">
<input id="field" autocomplete="off" style="position:absolute;left:100px;top:100px;width:400px;font-size:20px">
</body></html>"""


def api(method: str, path: str, token: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(f"{API}{path}", method=method, data=json.dumps(body or {}).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(request, timeout=180) as answer:
        return json.loads(answer.read())


def refused(path: str, body: dict | None = None, method: str = "POST") -> tuple[int, str]:
    request = urllib.request.Request(f"{BOX}{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(request, timeout=30)
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())["error"]
    raise AssertionError(f"{path} was not refused")


@pytest.fixture
def token(box_config) -> str:
    return Data(box_config.data_dir).api_token.read_text().strip()


def test_two_bots_typing_at_once_each_reach_only_their_own_page(playwright, token, site):
    first = api("POST", "/v1/browsers", token)
    second = api("POST", "/v1/browsers", token)
    try:
        assert first["id"] != second["id"]
        pages = []
        for opened in (first, second):
            # The bot's CDP is the box's, by its id (the answer's address is the host's published port).
            browser = playwright.chromium.connect_over_cdp(f"{BOX}/sessions/{opened['id']}")
            page = browser.contexts[0].pages[0] if browser.contexts[0].pages else browser.contexts[0].new_page()
            page.route("**/field", lambda route: route.fulfill(content_type="text/html", body=FIELD_PAGE))
            page.goto(f"{site}/field")
            pages.append((opened["id"], page, target_id(page)))

        texts = {first["id"]: "first bot types this", second["id"]: "second bot types that"}

        def bot(key: str, target: str) -> None:
            box_post("/input", {"browser": key, "target": target, "actions": [
                {"type": "click", "x": 300, "y": 112}, {"type": "type", "text": texts[key]}]})

        threads = [threading.Thread(target=bot, args=(key, target)) for key, _page, target in pages]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120)
        for key, page, _target in pages:
            assert in_page(page, "document.getElementById('field').value") == texts[key]

        # One bot naming its browser and the other's page is refused, and nothing is typed.
        status, _ = refused("/input", {"browser": first["id"], "target": pages[1][2],
                                        "actions": [{"type": "type", "text": "x"}]})
        assert status == 404
        assert in_page(pages[1][1], "document.getElementById('field').value") == texts[second["id"]]
        # No browser named: refused, with what to do.
        status, why = refused("/input", {"target": pages[0][2], "actions": []})
        assert status == 400 and "browser" in why
        # The main browser is Stealthbox's own.
        status, why = refused("/json/list", method="GET")
        assert status == 403 and "stealthbox open" in why
    finally:
        for opened in (first, second):
            api("POST", f"/v1/browsers/{opened['id']}/close", token)
