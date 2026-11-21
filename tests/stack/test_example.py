"""examples/drive_it_yourself.py, run as a bot runs it, against the box's control server
played locally (tests/support/fake_box.py) and a test site's front page."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

from tests.support.fake_box import FakeBox

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "drive_it_yourself.py"
# What drives a page through CDP's own input, which a site can tell from a hand's.
CDP_INPUT = {"mouse", "keyboard", "touchscreen", "fill", "press", "press_sequentially", "click", "dblclick", "tap",
             "type", "check", "uncheck", "select_option", "set_input_files", "dispatch_event", "hover", "drag_to"}


def test_the_example_searches_a_front_page_with_real_input_through_the_box(tmp_path, tls_sites):
    box = FakeBox(tmp_path / "box", tmp_path / "api-token",
                  chromium_arguments=("--ignore-certificate-errors", tls_sites.host_rules()))
    try:
        finished = subprocess.run([sys.executable, str(EXAMPLE), "shop.test", "blue kettle", "--box", box.url],
                                  capture_output=True, text=True, timeout=120)
        assert finished.returncode == 0, finished.stderr
        assert json.loads(finished.stdout) == {"url": "https://shop.test/", "title": "shop.test"}
        # One request to /input for the tab it opened: a click in the search box, the words, Enter.
        [sent] = box.inputs
        assert re.fullmatch(r"[0-9A-F]{32}", sent["target"])
        click, typed, enter = sent["actions"]
        assert click["type"] == "click" and 8 <= click["x"] <= 250 and click["y"] > 60
        assert typed == {"type": "type", "text": "blue kettle", "delay_ms": 110}
        assert enter == {"type": "key", "keys": "Return"}
        # It worked in the saved browser and left it open, with only its own tab closed.
        assert box.browsers["main"].running and box.opened == []
    finally:
        box.stop()


def test_the_example_never_uses_cdp_input():
    tree = ast.parse(EXAMPLE.read_text())
    used = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert not used & CDP_INPUT, used & CDP_INPUT
    assert "connect_over_cdp" in used and "contexts" in used
