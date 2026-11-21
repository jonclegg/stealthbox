"""Web search, on Bing.

Google answers this browser's first search with its /sorry/ image captcha (a run on
2026-11-07 spent ten steps on it and never got through), so the web is searched on Bing,
from its front page, as a person does.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import stealthbox_botcheck as botcheck
from patchright.sync_api import Error as PlaywrightError
from patchright.sync_api import Page

from stealthbox.agent import input
from stealthbox.agent.page import URL_SHOWN, cdp, page_url, script

if TYPE_CHECKING:  # the run's state is defined with the actions, which call in here
    from stealthbox.agent.actions import Run

# (CSS selector, text the element must hold or None), read with page_scripts/find.js.
SEARCH_BOXES = (('textarea[name="q"]', None), ('input[name="q"]', None), ("#sb_form_q", None))
SEARCH_BUTTONS = (("#search_icon", None), ("#sb_form_go", None), ('button[aria-label="Search"]', None))
CONSENT_BUTTONS = (("#bnp_btn_accept", None), ("button", "Accept"))
CHALLENGE_WORDS = "One last step"
CHECKBOX_POLL_MS = 500
RESULTS_POLL_MS = 1000
NAVIGATION_POLL_MS = 100


def _first_visible(page: Page, choices: tuple) -> dict | None:
    """The box of the first (selector, text) choice with a visible match, or None."""
    for selector, text in choices:
        box = page.evaluate(script("find"), [selector, text])
        if box is not None:
            return box
    return None


def _click_box(run: Run, box: dict) -> None:
    run.send(input.click(run.cursor(), *input.point_in_box(box), run.platform))


def _results(page: Page) -> int:
    try:
        return page.evaluate(script("search_results"))
    except PlaywrightError:  # Bing can load the results page twice; read it as it goes
        return 0


def search(run: Run, query: str) -> str:
    page, config = run.page, run.job.config
    try:
        page.goto(config.search_url, wait_until="domcontentloaded", timeout=config.load_seconds * 1000)
    except PlaywrightError:  # Bing redirects mid-load sometimes; the search box tells whether it came
        pass
    run.pause(input.AFTER_NAVIGATION)
    consent = _first_visible(page, CONSENT_BUTTONS)
    if consent is not None:
        _click_box(run, consent)
        run.pause(input.SEARCH_AFTER_CONSENT)
    box = _first_visible(page, SEARCH_BOXES)
    if box is None:
        return f"search {query}: Bing's search box did not show ({page_url(page)[:URL_SHOWN]}, {page.title()[:60]!r})"
    _click_box(run, box)
    run.pause(input.SEARCH_AFTER_CLICK)
    run.send(input.typing(query))
    run.pause(input.SEARCH_AFTER_TYPING)
    button = _first_visible(page, SEARCH_BUTTONS)
    front_page = page_url(page)
    if button is None:
        # One of Bing's layouts has no search button at all (#search_icon and the labelled
        # button absent, #sb_form_go display:none); Enter submits.
        run.send(input.key("Enter"))
    else:
        _click_box(run, button)
    # The input goes through the box, so Patchright cannot wait for the navigation it starts:
    # wait for the address to change, then for the results page.
    deadline = time.monotonic() + config.load_seconds
    while page_url(page) == front_page and time.monotonic() < deadline:
        page.wait_for_timeout(NAVIGATION_POLL_MS)
    page.wait_for_load_state("domcontentloaded")
    run.pause(input.AFTER_NAVIGATION)
    cleared = _clear_challenge(run)
    return f"search {query} -> {page_url(page)[:URL_SHOWN]}{cleared}"


def _clear_challenge(run: Run) -> str:
    """Bing's "One last step": a challenge checkbox over the results; what happened, for the log.

    It answers a fresh profile's first searches from a datacenter IP (09.11.2026: the first
    8 of 10 searches, every one of 14 sites in a burst), and it waits for a click: 60 s left
    alone did not clear it. One click on the checkbox once it shows, as a person would.
    """
    page, seconds = run.page, run.job.config.search_challenge_seconds
    try:
        challenged = page.evaluate(script("page_says"), CHALLENGE_WORDS)
    except PlaywrightError:  # the results page loading as it was read
        challenged = False
    if not challenged:
        return ""
    deadline = time.monotonic() + seconds
    checkbox = botcheck.challenge_hints(page, cdp)
    while not checkbox and time.monotonic() < deadline:
        page.wait_for_timeout(CHECKBOX_POLL_MS)
        checkbox = botcheck.challenge_hints(page, cdp)
    if not checkbox:
        return f"; Bing put up its \"{CHALLENGE_WORDS}\" check and it showed no checkbox"
    run.pause(input.SEARCH_BEFORE_CHECKBOX)
    run.send(input.click(run.cursor(), checkbox[0]["x"], checkbox[0]["y"], run.platform))
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        page.wait_for_timeout(RESULTS_POLL_MS)
        if _results(page):
            return f"; cleared Bing's \"{CHALLENGE_WORDS}\" check with one click"
    return f"; Bing's \"{CHALLENGE_WORDS}\" check did not clear after one click"
