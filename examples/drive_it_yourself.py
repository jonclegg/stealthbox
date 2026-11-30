"""Drive a Stealthbox browser of your own: open a site at its front page and search it.

Open the browser first with `stealthbox open --json` and give this its `browser.id`. It is
yours alone, with a copy of the owner's saved profile (its cookies and sign-ins), reached
over CDP on this computer at /sessions/<id>. Three rules keep it looking like a person's:

  - Patchright 1.63.0 with Stealthbox's seven driver fixes, never stock Playwright or
    Puppeteer (they send Runtime.enable, which sites detect).
  - Mouse and keyboard go to the box's POST /input, naming your browser, which sends them
    as real X11 events on its own screen and moves as a hand does: a click at a point reaches it from where the pointer is,
    along a curved path, and presses after a moment; typing keeps a typist's pace. Never
    page.mouse, page.keyboard, fill, press or click: those are CDP's input, which a site
    can tell from a hand's.
  - A site is entered at its front page and searched with its own search box, as a person
    who typed its address would.

Once, in a Python environment of its own (on Debian or Ubuntu, `sudo apt-get install -y
python3-venv` first if the first line fails):

    python3 -m venv ~/.stealthbox2/driver
    ~/.stealthbox2/driver/bin/pip install patchright==1.63.0
    ~/.stealthbox2/driver/bin/python ~/.stealthbox2/app/src/stealthbox/box/patchright_fixes.py

Then:

    stealthbox open --json      # its browser.id
    ~/.stealthbox2/driver/bin/python ~/.stealthbox2/app/examples/drive_it_yourself.py <browser id> example.com "blue shoes"
    stealthbox close <browser id>
"""

from __future__ import annotations

import argparse
import json
import random
import urllib.request

from patchright.sync_api import Page, sync_playwright
from patchright.sync_api import TimeoutError as PlaywrightTimeoutError

BOX = "http://127.0.0.1:9222"          # CDP and /input; STEALTHBOX_CDP_PORT in box/.env moves it
LOAD_SECONDS = 45
SEARCH_SECONDS = 15                   # for a search to start loading its results


def target_id(page: Page) -> str:
    """The page's CDP target id, which /input sends the events to."""
    session = page.context.new_cdp_session(page)
    try:
        return session.send("Target.getTargetInfo")["targetInfo"]["targetId"]
    finally:
        session.detach()


def send_input(box: str, browser: str, page: Page, actions: list[dict]) -> dict:
    """Real mouse and keyboard events for a page of your browser, moved as a hand moves.
    Points are the page's CSS pixels; the answer's `cursor` is where the pointer really is
    now. The answer comes once the hand is done: a reach is a few hundred ms, a hold its ms.
    While the owner has your browser in the console it is refused (409)."""
    body = {"browser": browser, "target": target_id(page), "actions": actions}
    request = urllib.request.Request(f"{box}/input", method="POST", headers={"Content-Type": "application/json"},
                                     data=json.dumps(body).encode())
    with urllib.request.urlopen(request, timeout=120) as answer:
        return json.loads(answer.read())


def a_point_inside(page: Page, selector: str) -> tuple[float, float]:
    """Somewhere in the element, not its exact centre, as a hand lands."""
    box = page.locator(selector).first.bounding_box()
    if box is None:
        raise SystemExit(f"nothing on the page matches {selector}")
    return (box["x"] + box["width"] * random.uniform(0.3, 0.7), box["y"] + box["height"] * random.uniform(0.35, 0.65))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("browser", help="your browser's id, from `stealthbox open --json`")
    parser.add_argument("site", help="the site, such as example.com")
    parser.add_argument("words", help="what to search the site for")
    parser.add_argument("--box", default=BOX, help=f"where the box's CDP is (default {BOX})")
    arguments = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(f"{arguments.box}/sessions/{arguments.browser}")
        profile = browser.contexts[0]           # a copy of the saved profile: the owner's cookies and sign-ins
        # The page your browser opened with: work in it rather than opening one of your own.
        # The owner sees, and Stealthbox's agent helps in, whichever page is in front.
        page = profile.pages[0]
        page.goto(f"https://{arguments.site}/", wait_until="domcontentloaded", timeout=LOAD_SECONDS * 1000)
        # Some sites' search boxes are textareas (Google's), not inputs.
        x, y = a_point_inside(page, "input[type=search], input[name=q], textarea[name=q], "
                                    "textarea[aria-label*=search i], [role=searchbox]")
        # Click first and let the page settle before typing: on a page still loading, a box can
        # re-render under the click and drop what was typed into it.
        send_input(arguments.box, arguments.browser, page, [{"type": "click", "x": x, "y": y}])
        page.wait_for_load_state("load", timeout=LOAD_SECONDS * 1000)
        front_page = page.url
        send_input(arguments.box, arguments.browser, page, [
            {"type": "type", "text": arguments.words},
            {"type": "key", "keys": "Return"},
        ])
        # The front page counts as loaded until the results start to load: wait for the address
        # to change first, or this reads the front page. Some sites show results in place, at
        # the same address: then say so rather than stop.
        result = {}
        try:
            page.wait_for_url(lambda url: url != front_page, timeout=SEARCH_SECONDS * 1000)
            page.wait_for_load_state("domcontentloaded", timeout=LOAD_SECONDS * 1000)
        except PlaywrightTimeoutError:
            result["note"] = "the address did not change after the search; read the page for its results"
        print(json.dumps({"url": page.url, "title": page.title(), **result}))
        # The page stays where it is; the browser is yours until you close it (stealthbox close).


if __name__ == "__main__":
    main()
