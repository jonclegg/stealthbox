"""The actions the model can take, defined once.

ACTIONS is the table: each action's name, its arguments, the function that does it and
the line the prompt shows. The prompt's action list and answer format (prompt.py) and
the check of the model's answer (check) are made from it, so they cannot drift apart.
Coordinates are screenshot pixels, which are the page's CSS pixels.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from urllib.parse import urlparse

import stealthbox_botcheck as botcheck
from patchright.sync_api import Error as PlaywrightError
from patchright.sync_api import Page
from patchright.sync_api import TimeoutError as PlaywrightTimeout

from stealthbox.agent import images, input, search, secrets, selects
from stealthbox.agent.page import (
    URL_SHOWN, Scan, Tabs, Watchdog, Watcher, address_refusal, cdp, facts, focused_field, page_url, read_page, script,
    site_of, target_id,
)
from stealthbox.agent.progress import Taken
from stealthbox.agent.types import Cursor

if TYPE_CHECKING:  # the Job is built in loop.py, which runs these actions
    from stealthbox.agent.loop import Job

STATUSES = ("done", "needs_user", "needs_input", "failed")
HOLD_MS = 8000
SCROLL_PIXELS = 600
SCROLL_POLL_MS = 100
# Given as the action, these are kept for the model instead: 33 of 8,279 steps (to
# 17.11.2026) named one as the action, and each was lost as a wait.
KEPT_ASIDE = ("remember", "note")


@dataclass(frozen=True)
class Decision:
    """The model's answer, checked against the action table."""

    action: str
    observation: str = ""
    reason: str = ""
    remember: str | None = None
    note: dict | None = None            # {"site": domain or "general" or None, "text": str}
    x: int | None = None
    y: int | None = None
    x2: int | None = None
    y2: int | None = None
    text: str | None = None
    submit: bool = False
    amount: int | None = None
    hold_ms: int | None = None
    username: str | None = None
    status: str | None = None


@dataclass
class Run:
    """One message's work in progress: what every action and step reads and changes."""

    job: Job
    page: Page
    watcher: Watcher
    watchdog: Watchdog
    tabs: Tabs
    platform: str = ""
    history: list[Taken] = field(default_factory=list)
    memory: list[str] = field(default_factory=list)       # what the model kept this message
    scan: Scan = field(default_factory=lambda: Scan(blocks=[], hints=[]))
    last_read: str = ""
    new_passwords: set[tuple[str, str]] = field(default_factory=set)
    typed_secrets: list[str] = field(default_factory=list)  # saved values Stealthbox typed for a placeholder
    entered: str | None = None                            # the site the last `open` entered
    files: list[str] = field(default_factory=list)        # saved, under the task's files folder
    cost_usd: float = 0.0
    escalations: int = 0
    model_failures: int = 0                               # model calls in a row that failed

    def send(self, actions: list[dict]) -> Cursor:
        return self.job.surface.send(actions)

    def cursor(self) -> Cursor:
        return self.job.surface.cursor()

    def pause(self, span: tuple[float, float]) -> None:
        """A person's pause, through Patchright: its sync API takes in events (a new tab, a
        download, a dialog) only during its own calls, and after a plain sleep no new tab ever
        showed: the agent clicked a sign-in portal tile five times, opening five tabs unseen."""
        seconds = input.pause_seconds(span, self.job.config.pause_scale)
        self.page.wait_for_timeout(seconds * 1000)


# ---------------------------------------------------------------- arguments

@dataclass(frozen=True)
class Argument:
    name: str
    kind: type | tuple[str, ...]        # int, str, bool, or the allowed values
    shown: str                          # how the answer format shows its value


X = Argument("x", int, "<int px>")
Y = Argument("y", int, "<int px>")
X2 = Argument("x2", int, "<int px>")
Y2 = Argument("y2", int, "<int px>")
TEXT = Argument("text", str, '"<text to type, option, key, query, domain, URL, folder or your reply>"')
SUBMIT = Argument("submit", bool, "true|false (press Enter after typing, e.g. to run a search)")
AMOUNT = Argument("amount", int, "<int pixels, positive is down>")
HOLD = Argument("hold_ms", int, "<int milliseconds>")
USERNAME = Argument("username", str, '"<the email or username a new account is made with>"')
STATUS = Argument("status", STATUSES, "|".join(f'"{status}"' for status in STATUSES))


@dataclass(frozen=True)
class Action:
    name: str
    arguments: tuple[tuple[Argument, bool], ...]      # (argument, required)
    handler: Callable[[Run, Decision], str] | None    # None for reply, which ends the run
    prompt: str
    points: tuple[tuple[str, str], ...] = ()          # coordinates that must be on the page
    downloads: bool = False                           # can start a download


# ---------------------------------------------------------------- the actions

def click(run: Run, decision: Decision) -> str:
    page, x, y = run.page, decision.x, decision.y
    before = set(page.context.pages)
    since = facts(page)["now"]
    covered = page.evaluate(script("covered_control"), [x, y])
    url_before = page_url(page)
    aimed = botcheck.aim_at_checkbox(page, cdp, run.scan.hints, x, y)
    # After a hover the pointer is in an open menu: a curved reach can swing out of it.
    after_hover = bool(run.history) and run.history[-1].action == "hover"
    run.send(input.click(run.cursor(), *aimed, run.platform, steady_hand=after_hover))
    # A click the page has gone quiet after (a menu, a toggle) ends the wait at the second
    # look; one that loads something waits all four (every click used to wait all four,
    # about 1.1 s, 06.11.2026). A window that opens later still is followed at the next step.
    opened: list[Page] = []
    for poll in range(input.CLICK_POLLS):
        try:
            page.wait_for_timeout(random.randint(*input.CLICK_POLL_MS))
        except PlaywrightError:
            if page.is_closed():  # a Close button; the next step goes back to the window that opened it
                return f"click ({x},{y}) closed the window"
            raise
        opened = [item for item in page.context.pages if item not in before]
        if opened:
            break
        if poll >= 1:
            try:
                since, busy = page.evaluate(script("page_busy"), since)
            except PlaywrightError:  # the click navigated mid-evaluate
                busy = True
            if not busy:
                break
    if opened:
        opened[-1].wait_for_load_state("domcontentloaded")
        run.tabs.opened(page, opened[-1])
        run.page = opened[-1]
        return f"click ({x},{y}) opened a new tab"
    try:
        focused = focused_field(page)
    except PlaywrightError:  # the click navigated mid-evaluate
        focused = None
    if focused is not None and focused[1]["textField"]:
        # Said, or the model clicks a field again and again "to focus it first".
        return f"click ({x},{y}): a text field {_holding(run, focused[1])} has focus; `type` replaces what it holds"
    if aimed != (x, y):
        return f"click ({x},{y}), sent to the challenge checkbox where it is now {aimed}"
    if covered and page_url(page) == url_before:
        # Only when the click left the cover in place: one that closed a backdrop or opened
        # something did what it was for.
        try:
            still = page.evaluate(script("covered_control"), [x, y])
        except PlaywrightError:
            still = None
        if still == covered:
            return (f"click ({x},{y}) landed on {covered['cover']}, which covers the {covered['control']} "
                    f"under it; scroll so the control is clear of it, or press Enter in the form")
    return f"click ({x},{y})"


def _holding(run: Run, field: dict) -> str:
    """What a focused text field holds, for the model, never a secret: not a password or a card
    detail, and not a saved value Stealthbox typed into it for a placeholder."""
    if field["withheld"]:
        return f"holding {field['withheld']} (not shown)"
    holds = field["holds"]
    if not holds:
        return "that is empty"
    if any(secret in holds for secret in run.typed_secrets):
        return "holding what Stealthbox typed from a saved login (not shown)"
    return f"holding {holds[:80]!r}"


def hover(run: Run, decision: Decision) -> str:
    run.send(input.move(run.cursor(), decision.x, decision.y, run.platform))
    run.pause(input.AFTER_HOVER)
    return f"hover ({decision.x},{decision.y}): the mouse stays there; click the item that opened"


def type_text(run: Run, decision: Decision) -> str:
    page, x, y = run.page, decision.x, decision.y
    if x is not None and y is not None:
        run.send(input.click(run.cursor(), x, y, run.platform))
        run.pause(input.AFTER_CLICK_BEFORE_TYPING)
    deadline = time.monotonic() + run.job.config.focus_wait_seconds
    focused = focused_field(page)
    while (focused is None or not focused[1]["typable"]) and time.monotonic() < deadline:
        page.wait_for_timeout(250)
        focused = focused_field(page)
    if focused is None or not focused[1]["typable"]:
        # Typed into the page instead, the keys act on it: a space scrolls a screen and Enter
        # does nothing (a pharmacy site, where the agent then spent 38 steps looking for the
        # header it had scrolled off).
        return (f"type not done: the click at ({x},{y}) did not focus a text field; "
                f"find the field itself, or click the search icon that opens it")
    # Selected, so typing replaces it: typed after it, a second search for "jordan" became
    # "jordanjordan" on a shoe store, and a new prompt was mixed into ChatGPT's old draft
    # (200 steps clicking the box to clear it).
    focused[0].evaluate(script("select_field_text"))
    typed = secrets.type_text(run, decision.text, decision.username)
    run.pause(input.AFTER_TYPING)
    if decision.submit:
        run.send(input.key("Enter"))
        run.pause(input.AFTER_SUBMIT)
        return f"{typed} and Enter"
    return typed


def select(run: Run, decision: Decision) -> str:
    return selects.select(run, decision.x, decision.y, decision.text)


def press(run: Run, decision: Decision) -> str:
    run.send(input.key(decision.text))
    run.pause(input.AFTER_PRESS)
    return f"press {decision.text}"


def hold(run: Run, decision: Decision) -> str:
    ms = decision.hold_ms or HOLD_MS
    started = time.monotonic()
    run.send(input.hold(run.cursor(), decision.x, decision.y, ms, run.platform))
    held = round((time.monotonic() - started) * 1000)
    run.pause(input.AFTER_HOLD)
    return f"hold ({decision.x},{decision.y}) {held}ms"


def drag(run: Run, decision: Decision) -> str:
    run.send(input.drag(run.cursor(), decision.x, decision.y, decision.x2, decision.y2, run.platform))
    run.pause(input.AFTER_DRAG)
    return f"drag ({decision.x},{decision.y})->({decision.x2},{decision.y2})"


def scroll(run: Run, decision: Decision) -> str:
    amount = decision.amount or SCROLL_PIXELS
    before = run.page.evaluate(script("view_signature"))
    run.send(input.wheel(amount, run.platform))
    run.pause(input.AFTER_SCROLL)
    # A wheel turn scrolls smoothly, a moment after it arrives.
    deadline = time.monotonic() + run.job.config.scroll_start_seconds
    while run.page.evaluate(script("view_signature")) == before and time.monotonic() < deadline:
        run.page.wait_for_timeout(SCROLL_POLL_MS)
    if run.page.evaluate(script("view_signature")) == before:
        # The wheel goes to whatever is under the pointer, and a carousel there can swallow it.
        return f"scroll {amount}: the page did not move; `press` Home, End, PageUp or PageDown instead"
    return f"scroll {amount}"


def wait(run: Run, decision: Decision) -> str:
    run.pause(input.WAIT)
    return "wait"


def _loaded(run: Run, load: Callable[[], object], seconds: float) -> str:
    """Load a page; "" when it loaded, else what happened. A load that runs out of time is
    stopped: left pending, the tab answered nothing more until the watchdog closed it."""
    try:
        load()
    except PlaywrightTimeout:
        cdp(run.page, "Page.stopLoading")
        return f": the page did not load in {seconds:.0f} s, so Stealthbox stopped loading it"
    run.pause(input.AFTER_NAVIGATION)
    return ""


def back(run: Run, decision: Decision) -> str:
    seconds = run.job.config.back_seconds
    # Single-page sites go back without a load event, so wait only for the commit.
    return "back" + _loaded(run, lambda: run.page.go_back(wait_until="commit", timeout=seconds * 1000), seconds)


def web_search(run: Run, decision: Decision) -> str:
    return search.search(run, decision.text.strip())


def open_target(text: str, allow_local_sites: bool) -> tuple[str, str, str | None]:
    """What `open` enters: the site, its front page on the host `text` names (www kept: some
    sites answer only there), and the page to load once in when `text` names one. Only a web
    address (page.address_refusal)."""
    text = text.strip()
    url = text if "://" in text else f"https://{text}"
    parsed = urlparse(url)
    if not parsed.hostname:
        raise ValueError(f"open needs a domain or a URL, not {text!r}")
    refusal = address_refusal(url, allow_local_sites)
    if refusal:
        raise ValueError(refusal)
    deep = parsed.path not in ("", "/") or parsed.query
    return site_of(url), f"{parsed.scheme}://{parsed.netloc}/", (url if deep else None)


def open_site(run: Run, decision: Decision) -> str:
    try:
        site, front_page, deep = open_target(decision.text, run.job.config.allow_local_sites)
    except ValueError as error:
        return f"open refused: {error}"
    note = ""
    if run.job.enter_site is not None:
        # The hook may move the task to a browser on the site's way out (its egress).
        run.watchdog.disarm()
        run.page, note = run.job.enter_site(site, run.page)
        run.watchdog.arm(target_id(run.page))
        run.watcher.watch(run.page.context)
        run.job.surface.use(run.page)
    run.entered = site
    seconds = run.job.config.load_seconds
    # The front page, as a person typing its address: on 2026-11-15, 370 visits to 25
    # bot-protected sites were challenged as often entering from Bing (27%) as from the
    # front page (26%), Bing took 10 s more each time and put its own check in front of a
    # fresh browser on a datacenter IP.
    failed = _loaded(run, lambda: run.page.goto(front_page, wait_until="domcontentloaded", timeout=seconds * 1000),
                     seconds)
    if deep and not failed:
        # Then the page asked for: a search or item page loaded cold was challenged more
        # (33% of 120 visits against 26% for the front page, 2026-11-15).
        failed = _loaded(run, lambda: run.page.goto(deep, wait_until="domcontentloaded", timeout=seconds * 1000),
                         seconds)
    return f"{note}open {decision.text} -> {page_url(run.page)[:URL_SHOWN]}{failed}"


def goto(run: Run, decision: Decision) -> str:
    text = decision.text.strip()
    refusal = address_refusal(text, run.job.config.allow_local_sites)
    if refusal:
        return f"goto refused: {refusal}"
    if site_of(text) != site_of(page_url(run.page)):
        return f"goto refused: {site_of(text) or text} is not the site you are on; enter it with open first"
    seconds = run.job.config.load_seconds
    return f"goto {text}" + _loaded(run, lambda: run.page.goto(text, wait_until="domcontentloaded",
                                                                timeout=seconds * 1000), seconds)


def read(run: Run, decision: Decision) -> str:
    run.last_read = read_page(run.page, run.job.config)
    return f"read {len(run.last_read)} characters"


def save_images(run: Run, decision: Decision) -> str:
    folder = images.safe_folder(decision.text or f"page-{len(run.history) + 1}")
    saved = images.save_images(run.page, run.job.folder / "files" / folder, run.job.config, decision.x, decision.y)
    run.files.extend(f"{folder}/{name}" for name in saved)
    return f"saved {len(saved)} images to {folder}/"


ACTIONS: tuple[Action, ...] = (
    Action("click", ((X, True), (Y, True)), click, "click x,y: click there.", points=(("x", "y"),), downloads=True),
    Action("hover", ((X, True), (Y, True)), hover,
           "hover x,y: move the mouse there and leave it, to open a menu that shows on hover (an account "
           "menu with Sign out); then click the item in it.", points=(("x", "y"),)),
    Action("type", ((TEXT, True), (X, False), (Y, False), (SUBMIT, False), (USERNAME, False)), type_text,
           "type text: type into the field at x,y (give x,y to click the field first; it replaces what the "
           "field holds, so there is no need to clear it). submit true presses Enter after it.",
           points=(("x", "y"),), downloads=True),
    Action("select", ((TEXT, True), (X, True), (Y, True)), select,
           "select: choose `text` from the dropdown at x,y (a birthday month, a country...), native or "
           "custom; give the closed dropdown's own x,y, not an option's. It opens the list, scrolls to the "
           "option and picks it, which works where clicking list rows yourself lands on the wrong one.",
           points=(("x", "y"),)),
    Action("press", ((TEXT, True),), press,
           "press text: press a key or keys (Enter, Escape, Tab, ArrowDown, PageDown, Control+a).", downloads=True),
    Action("hold", ((X, True), (Y, True), (HOLD, False)), hold,
           f"hold x,y hold_ms: press the mouse there and hold it for hold_ms ({HOLD_MS} if not given).",
           points=(("x", "y"),)),
    Action("drag", ((X, True), (Y, True), (X2, True), (Y2, True)), drag,
           "drag x,y to x2,y2: press, drag and let go, as a hand does.", points=(("x", "y"), ("x2", "y2"))),
    Action("scroll", ((AMOUNT, False),), scroll,
           f"scroll amount: turn the mouse wheel where the mouse is, amount pixels ({SCROLL_PIXELS} if not "
           f"given; negative scrolls up)."),
    Action("wait", (), wait, "wait: give the page a moment."),
    Action("back", (), back, "back: the browser's Back button."),
    Action("search", ((TEXT, True),), web_search,
           "search: a web search for `text`, on Bing; you are left on the results to read or click. Use it "
           "to find something when you do not know the site. Never type a search into the new tab page, "
           "the address bar or Google: Google answers this browser with its /sorry/ captcha."),
    Action("open", ((TEXT, True),), open_site,
           "open: enter a site you are not already on: its domain (text \"example.com\"), or the full URL "
           "of a page on it when you were given one. It loads the site's front page, then that URL.",
           downloads=True),
    Action("goto", ((TEXT, True),), goto, "goto: a URL on the site you are already on. Refused for other sites.",
           downloads=True),
    Action("read", (), read,
           "read: get the page's text and links on your next step. Use it to read details, prices, or "
           "listing URLs instead of guessing from the screenshot. Its text includes labels only screen "
           "readers get, so for what a button or page is doing now, trust the screenshot: Stripe's "
           "checkout button reads \"Pay Processing\" in the text while the screenshot shows a plain Pay "
           "button, ready to click."),
    Action("save_images", ((TEXT, False), (X, False), (Y, False)), save_images,
           "save_images: download the photos of the item on this page into folder `text` (for example "
           "\"car-1\"). Give x,y on the main photo when there is one. Use it on a product or listing page."),
    Action("reply", ((TEXT, True), (STATUS, True)), None,
           "reply: send `text` and end this message. status \"done\" when finished (include what was asked "
           "for), \"needs_input\" to ask the caller something they can answer in chat (a texted code, a "
           "choice, a detail you were not given), \"needs_user\" when the user must act in the page "
           "themselves (they do it in the console), \"failed\" when it cannot be done."),
)
BY_NAME = {action.name: action for action in ACTIONS}
REPLY = "reply"


# ---------------------------------------------------------------- the answer check

def _convert(argument: Argument, raw):
    if isinstance(argument.kind, tuple):
        value = str(raw).strip().lower()
        if value not in argument.kind:
            raise ValueError(f"{argument.name} must be one of {', '.join(argument.kind)}")
        return value
    if argument.kind is bool:
        if isinstance(raw, bool):
            return raw
        if str(raw).strip().lower() in ("true", "false"):
            return str(raw).strip().lower() == "true"
        raise ValueError(f"{argument.name} must be true or false")
    if argument.kind is int:
        if isinstance(raw, bool):
            raise ValueError(f"{argument.name} must be a number")
        try:
            return round(float(raw))
        except (TypeError, ValueError):
            raise ValueError(f"{argument.name} must be a number, not {raw!r}") from None
    if isinstance(raw, (dict, list)):
        raise ValueError(f"{argument.name} must be text")
    return str(raw)


def check(answer: dict) -> Decision | str:
    """The model's answer as a Decision, or why it cannot be acted on."""
    action = answer.get("action")
    if not isinstance(action, str) or not action.strip():
        return "the answer named no action"
    action = action.strip().lower()
    remember = answer.get("remember")
    remember = str(remember).strip() if isinstance(remember, (str, int, float)) and str(remember).strip() else None
    note = answer.get("note")
    note = note if isinstance(note, dict) and isinstance(note.get("text"), str) and note["text"].strip() else None
    common = {"observation": str(answer.get("observation") or ""), "reason": str(answer.get("reason") or "")}
    text = answer.get("text")
    if action in KEPT_ASIDE:
        if not isinstance(text, str) or not text.strip():
            return f"{action} needs text"
        if action == "remember":
            remember = remember or text.strip()
        else:
            note = note or {"site": None, "text": text.strip()}
        return Decision(action=action, remember=remember, note=note, text=text.strip(), **common)
    spec = BY_NAME.get(action)
    if spec is None:
        return f"{action!r} is not an action; the actions are {', '.join(BY_NAME)}"
    values = {}
    missing = []
    for argument, required in spec.arguments:
        raw = answer.get(argument.name)
        if raw is None or raw == "":
            if required:
                missing.append(argument.name)
            continue
        try:
            values[argument.name] = _convert(argument, raw)
        except ValueError as error:
            return f"{action} refused: {error}"
    if missing:
        return f"{action} needs {', '.join(missing)}"
    for x_name, y_name in spec.points:
        if (x_name in values) != (y_name in values):
            return f"{action} needs both {x_name} and {y_name}"
    return Decision(action=action, remember=remember, note=note, **common, **values)


def outside(run: Run, decision: Decision) -> str | None:
    """Why a decision's point is refused, or None. Real input outside the page lands on the
    browser's toolbar or the desktop under the window (an airline site: a click at y=701 on
    a page 688 tall, then a scroll there hid the whole window)."""
    spec = BY_NAME[decision.action]
    if not spec.points:
        return None
    page = facts(run.page)
    for x_name, y_name in spec.points:
        x, y = getattr(decision, x_name), getattr(decision, y_name)
        if x is not None and y is not None and not (0 <= x < page["width"] and 0 <= y < page["height"]):
            return (f"{decision.action} refused: ({x}, {y}) is outside the page, which is "
                    f"{page['width']}x{page['height']}; scroll to bring the target into view")
    return None
