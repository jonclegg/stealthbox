"""What the box tests share: the box's address, its HTTP routes, and the events page."""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path

from patchright.sync_api import Page

BOX = os.environ.get("STEALTHBOX_BOX_URL", "http://127.0.0.1:9222")
API = os.environ.get("STEALTHBOX_API_URL", "http://127.0.0.1:8423")
# The browser these tests drive, as a bot drives its own: a session browser under a bot's id.
BOTS = "b_" + "boxtest" * 3 + "x"
# The box's API token, in the data folder: listing, opening and closing browsers are the API's.
TOKEN_FILE = Path(os.environ.get("STEALTHBOX_DATA", "/data")) / "api-token"

# The page input lands on: it records every event with its time and whether it is trusted.
EVENTS_PAGE = """<!doctype html><html><head><title>events</title><style>
  body { margin: 0; font: 16px sans-serif; }
  #target { position: absolute; left: 200px; top: 150px; width: 160px; height: 60px; background: #8ab; }
  #field { position: absolute; left: 200px; top: 300px; width: 300px; font-size: 18px; }
  #tall { height: 6000px; }
</style></head><body>
<div id="target">target</div><input id="field" autocomplete="off"><div id="tall"></div>
<script>
  window.recorded = [];
  for (const type of ["mousedown", "mouseup", "click", "keydown", "keyup", "wheel", "mousemove"]) {
    addEventListener(type, (event) => recorded.push({
      type, trusted: event.isTrusted, time: event.timeStamp, target: event.target.id || event.target.tagName,
      key: event.key || null, code: event.code || null, deltaY: event.deltaY || null, wheelDeltaY: event.wheelDeltaY || null,
      x: event.clientX ?? null, y: event.clientY ?? null, screenY: event.screenY ?? null}), true);
  }
</script></body></html>"""


def authorisation() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN_FILE.read_text().strip()}"}


def box_get(path: str, base: str = BOX) -> dict:
    request = urllib.request.Request(f"{base}{path}", headers=authorisation() if path == "/" else {})
    with urllib.request.urlopen(request, timeout=30) as answer:
        return json.loads(answer.read())


def box_post(path: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(f"{BOX}{path}", data=json.dumps(body or {}).encode(), method="POST",
                                     headers={"Content-Type": "application/json",
                                              **(authorisation() if path.startswith("/sessions/") else {})})
    with urllib.request.urlopen(request, timeout=120) as answer:
        return json.loads(answer.read())


def in_page(page: Page, expression: str, argument=None):
    """Evaluate in the page's own world, which is what a website observes and where the
    events page keeps `recorded`. Patchright's evaluate runs in an isolated world unless
    told otherwise: the page's globals are not there (`recorded is not defined`)."""
    return page.evaluate(expression, argument, isolated_context=False)


def target_id(page: Page) -> str:
    session = page.context.new_cdp_session(page)
    try:
        return session.send("Target.getTargetInfo")["targetInfo"]["targetId"]
    finally:
        session.detach()


def send_input(page: Page, actions: list[dict], browser: str = BOTS) -> dict:
    return box_post("/input", {"browser": browser, "target": target_id(page), "actions": actions})


def main_status() -> dict:
    return box_get("/")["processes"]["main"]


def bots_status() -> dict:
    return box_get("/")["processes"][BOTS]
