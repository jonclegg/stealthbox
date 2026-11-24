"""Drive Stealthbox's saved browser yourself: open a site at its front page and search it.

The browser is the box's main one, with the owner's saved profile (its cookies and
sign-ins), reached over CDP on this computer. Three rules keep it looking like a person's:

  - Patchright 1.63.0 with Stealthbox's seven driver fixes, never stock Playwright or
    Puppeteer (they send Runtime.enable, which sites detect).
  - Mouse and keyboard go to the box's POST /input, which sends them as real X11 events
    and moves as a hand does: a click at a point reaches it from where the pointer is,
    along a curved path, and presses after a moment; typing keeps a typist's pace. Never
    page.mouse, page.keyboard, fill, press or click: those are CDP's input, which a site
    can tell from a hand's.
  - A site is entered at its front page and searched with its own search box, as a person
    who typed its address would.

Once, with the Python that runs this:

    pip install patchright==1.63.0
    python3 ~/.stealthbox2/app/src/stealthbox/box/patchright_fixes.py

Then:

    python3 ~/.stealthbox2/app/examples/drive_it_yourself.py example.com "blue shoes"
"""

from __future__ import annotations

import argparse
import json
import random
import urllib.request

from patchright.sync_api import Page, sync_playwright

BOX = "http://127.0.0.1:9222"          # CDP and /input; STEALTHBOX_CDP_PORT in box/.env moves it
LOAD_SECONDS = 45


def target_id(page: Page) -> str:
    """The tab's CDP target id, which /input sends the events to."""
    session = page.context.new_cdp_session(page)
    try:
        return session.send("Target.getTargetInfo")["targetInfo"]["targetId"]
    finally:
        session.detach()


def send_input(box: str, page: Page, actions: list[dict]) -> dict:
    """Real mouse and keyboard events for the tab, moved as a hand moves. Points are the
    page's CSS pixels; the answer's `cursor` is where the pointer really is now. The answer
    comes once the hand is done: a reach is a few hundred ms, a hold its ms."""
    request = urllib.request.Request(f"{box}/input", method="POST", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"target": target_id(page), "actions": actions}).encode())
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
    parser.add_argument("site", help="the site, such as example.com")
    parser.add_argument("words", help="what to search the site for")
    parser.add_argument("--box", default=BOX, help=f"where the box's CDP is (default {BOX})")
    arguments = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(arguments.box)
        profile = browser.contexts[0]           # the saved profile: the owner's cookies and sign-ins
        page = profile.new_page()
        page.goto(f"https://{arguments.site}/", wait_until="domcontentloaded", timeout=LOAD_SECONDS * 1000)
        x, y = a_point_inside(page, "input[type=search], input[name=q], [role=searchbox]")
        send_input(arguments.box, page, [
            {"type": "click", "x": x, "y": y},
            {"type": "type", "text": arguments.words},
            {"type": "key", "keys": "Return"},
        ])
        page.wait_for_load_state("domcontentloaded", timeout=LOAD_SECONDS * 1000)
        print(json.dumps({"url": page.url, "title": page.title()}))
        # The tab this opened goes; the browser and the profile stay, for the owner and for Stealthbox.
        page.close()


if __name__ == "__main__":
    main()
