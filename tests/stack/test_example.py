"""examples/drive_it_yourself.py, run as a bot runs it, against the box's control server
played locally (tests/support/fake_box.py) and a test site's front page."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

from tests.support.fake_box import FakeBox

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "drive_it_yourself.py"
# What drives a page through CDP's own input, which a site can tell from a hand's.
CDP_INPUT = {"mouse", "keyboard", "touchscreen", "fill", "press", "press_sequentially", "click", "dblclick", "tap",
             "type", "check", "uncheck", "select_option", "set_input_files", "dispatch_event", "hover", "drag_to"}


def test_the_example_searches_a_front_page_with_real_input_through_the_box(tmp_path, tls_sites):
    (tmp_path / "api-token").write_text("the-api-token\n")
    box = FakeBox(tmp_path / "box", tmp_path / "api-token",
                  chromium_arguments=("--ignore-certificate-errors", tls_sites.host_rules()))
    try:
        # As `stealthbox open` leaves it: a browser of the bot's own, in the box.
        browser = "b_" + "Ex4mple" * 3 + "1"
        request = urllib.request.Request(f"{box.url}/sessions/{browser}/open", method="POST",
                                         headers={"Authorization": "Bearer the-api-token"})
        urllib.request.urlopen(request, timeout=60).close()
        finished = subprocess.run([sys.executable, str(EXAMPLE), browser, "shop.test", "blue kettle", "--box", box.url],
                                  capture_output=True, text=True, timeout=120)
        assert finished.returncode == 0, finished.stderr
        # The fake box records the input and does not type it, so the search never leaves the front page:
        # the example says so rather than reading the front page as the results.
        assert json.loads(finished.stdout) == {
            "url": "https://shop.test/", "title": "shop.test",
            "note": "the address did not change after the search; read the page for its results"}
        # Two requests to /input for the browser's own page, naming its browser: a click in the search box, then
        # (once the page has settled, so a re-rendered box keeps the words; Grok Bot on a shop, 2026-11-28) the
        # words and Enter.
        clicked, sent = box.inputs
        for request in (clicked, sent):
            assert request["browser"] == browser and re.fullmatch(r"[0-9A-F]{32}", request["target"])
        assert clicked["target"] == sent["target"]
        [click] = clicked["actions"]
        assert click["type"] == "click" and 8 <= click["x"] <= 250 and click["y"] > 60
        typed, enter = sent["actions"]
        assert typed == {"type": "type", "text": "blue kettle"}
        assert enter == {"type": "key", "keys": "Return"}
        # It worked in the bot's browser and left it open, in the page it opened with: no page of its own.
        assert box.browsers[browser].running and box.opened == [(browser, {})]
        # One page before, one page after: it opened none of its own (Grok Bot's report, 2026-11-26).
        with urllib.request.urlopen(f"{box.url}/sessions/{browser}/json/list", timeout=30) as answer:
            pages = [target for target in json.loads(answer.read()) if target["type"] == "page"]
        assert len(pages) == 1 and pages[0]["id"] == sent["target"]
    finally:
        box.stop()


def test_the_example_never_uses_cdp_input():
    tree = ast.parse(EXAMPLE.read_text())
    used = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert not used & CDP_INPUT, used & CDP_INPUT
    assert "connect_over_cdp" in used and "contexts" in used
