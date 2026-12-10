"""Whether a run is getting anywhere: screen differences, circles, repeats, escalation.

A run stops on steps that change nothing on the page, not on how many steps it took:
one training lesson took more than 40 steps of real progress (videos, Next buttons) and
was cut off by a step count. Going back and forth between two screens (A, B, A, B) counts
as no progress too.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field

from PIL import Image, ImageChops

# A pixel this much brighter or darker counts as changed. Compared at full size, so a
# video's clock moving counts as a change.
CHANGE_LEVEL = 40
# The window `stuck` looks back over, and the grid a point is snapped to for comparing
# actions without a known target.
STUCK_WINDOW = 6
SIGNATURE_GRID = 20
# Two points this close are one place for `repeats`.
REPEAT_REACH = 12
# Consecutive steps on one blocked URL before the stronger vision model takes over.
BLOCK_ESCALATE_STEPS = 4
# Actions that are not going round in circles when repeated.
PATIENT = ("wait", "hold")


@dataclass(frozen=True)
class Screen:
    """How a step's screenshot compares with the two before it."""

    same_as_previous: bool
    same_as_either: bool              # the previous one or the one before (A, B, A, B)


@dataclass
class Taken:
    """One step as the run remembers it."""

    number: int
    url: str
    screen: Screen                    # the screenshot it was decided on
    action: str | None = None         # None when the model call failed
    x: int | None = None
    y: int | None = None
    text: str | None = None
    target: str | None = None         # the element under x,y, by tag and box
    did: str = ""
    escalated: bool = False
    blocks: list[str] = field(default_factory=list)


class Screens:
    """The last two screenshots, each new one compared with them."""

    def __init__(self) -> None:
        self.kept: list[Image.Image] = []

    def record(self, jpeg: bytes) -> Screen:
        with Image.open(io.BytesIO(jpeg)) as image:
            now = image.convert("L")
        same = [earlier.size == now.size and not changed(now, earlier) for earlier in self.kept]
        screen = Screen(same_as_previous=bool(same) and same[-1], same_as_either=any(same))
        self.kept = (self.kept + [now])[-2:]
        return screen


def changed(now: Image.Image, earlier: Image.Image) -> bool:
    """Any pixel clearly different."""
    return ImageChops.difference(now, earlier).point(lambda value: 255 if value > CHANGE_LEVEL else 0).getbbox() is not None


def without_progress(history: list[Taken], current: Screen) -> int:
    """How many screenshots in a row, ending with the current one, matched one of the two before."""
    if not current.same_as_either:
        return 0
    count = 1
    for taken in reversed(history):
        if not taken.screen.same_as_either:
            break
        count += 1
    return count


def still_waits(history: list[Taken], current: Screen) -> int:
    """How many of the last steps were waits that left the screen as it was.

    Waiting out a video or a loading page is right while the screen moves on. A training
    course's video stopped itself at 0:59 on a "check yourself" card, and the model waited
    40 steps, each time reporting it "playing at 0:59".
    """
    after = [taken.screen for taken in history[1:]] + [current]
    count = 0
    for taken, screen in zip(reversed(history), reversed(after)):
        if taken.action != "wait" or not screen.same_as_previous:
            break
        count += 1
    return count


def _signature(taken: Taken) -> tuple:
    spot = None
    if taken.x is not None and taken.y is not None:
        spot = (round(taken.x / SIGNATURE_GRID), round(taken.y / SIGNATURE_GRID))
    return taken.action, taken.target or spot, taken.text


def stuck(history: list[Taken]) -> bool:
    """True when the model is going round in circles on a page that is not moving on: the
    last three steps were one action, or the last STUCK_WINDOW steps on one URL used at most
    two (Escape, click, Escape, click; read, scroll, read, scroll). Waiting out a check is not."""
    if len(history) >= 3:
        last = history[-3:]
        if (len({_signature(taken) for taken in last}) == 1 and len({taken.url for taken in last}) == 1
                and last[0].action not in PATIENT):
            return True
    if len(history) < STUCK_WINDOW:
        return False
    last = history[-STUCK_WINDOW:]
    if len({taken.url for taken in last}) != 1:
        return False
    if any(taken.action in (*PATIENT, "save_images") for taken in last):
        return False
    return len({_signature(taken) for taken in last}) <= 2


def repeats(history: list[Taken], taken: Taken) -> bool:
    """True when this step and the two before it are one action on one target on one URL.

    The target is the element under the point when it is known, so clicks that wander
    around one big field count: ChatGPT's composer was clicked at three spots 200 times,
    each far enough from the last to look like a new click.
    """
    if len(history) < 2 or taken.action in ("wait", "read", "scroll", None):
        return False

    def same_place(earlier: Taken) -> bool:
        if earlier.target and taken.target:
            return earlier.target == taken.target
        return all(a is None and b is None or a is not None and b is not None and abs(a - b) <= REPEAT_REACH
                   for a, b in ((earlier.x, taken.x), (earlier.y, taken.y)))

    def same(earlier: Taken) -> bool:
        return (earlier.url == taken.url and earlier.action == taken.action and earlier.text == taken.text
                and same_place(earlier))
    return same(history[-1]) and same(history[-2])


NON_INTERACTIVE_BLOCKS = frozenset({
    "access_denied",
    "access_restricted",
    "device_check",
    "too_many_requests",
    "error_page",
})


NON_VISUAL_BLOCKS = NON_INTERACTIVE_BLOCKS | frozenset({
    "interstitial",
    "press_and_hold",
    "blocked",
    "blocked_url",
})


def has_interactive_block(blocks: list[str] | tuple[str, ...]) -> bool:
    """True when any detected block is an interactive bot check rather than a hard ban."""
    return any(block not in NON_INTERACTIVE_BLOCKS for block in blocks)


def has_visual_block(blocks: list[str] | tuple[str, ...]) -> bool:
    """True when any detected block may host an interactive visual verification puzzle."""
    return any(block not in NON_VISUAL_BLOCKS for block in blocks)


def _stalled_on_block(history: list[Taken], current_url: str, current_blocks: list[str]) -> bool:
    """True when the last BLOCK_ESCALATE_STEPS steps stayed on the same interactively blocked URL.

    Multi-click or drag visual puzzles (character-order or drag-and-drop checks) change pixels
    on each step so `stuck` never fires; once the default model fails its first pass, consecutive
    escalated steps let the stronger vision model finish the whole sequence. Hard bans and
    passive waits do not trigger consecutive escalation.
    """
    if len(history) < BLOCK_ESCALATE_STEPS:
        return False
    if not has_interactive_block(current_blocks):
        return False
    recent = history[-BLOCK_ESCALATE_STEPS:]
    if not all(taken.url == current_url and taken.blocks for taken in recent):
        return False
    return any(taken.action not in (*PATIENT, None) for taken in recent)


def escalates(history: list[Taken], still: int, still_limit: int, escalations: int, escalation_limit: int,
              current_url: str = "", current_blocks: list[str] | tuple[str, ...] = (),
              has_visual_challenge: bool = False) -> bool:
    """Whether this step goes to the stronger model: an open visual challenge widget (puzzle,
    slider, or click-in-order modal), a bot check that has stayed up on one URL for
    BLOCK_ESCALATE_STEPS steps, or a run going round in circles / unchanged through twice
    `still_limit` waits, while the message has escalated steps left. Outside an active
    multi-step bot check, escalate one step at a time: in 455 runs (to 17.11.2026), 348 of
    372 escalated steps left the page as it was, and once a run escalated it stayed so (81
    steps in a row on one, $2.94)."""
    if escalations >= escalation_limit:
        return False
    if has_visual_challenge and has_visual_block(current_blocks):
        return True
    if _stalled_on_block(history, current_url, list(current_blocks)):
        return True
    if not (stuck(history) or still >= 2 * still_limit):
        return False
    if history and history[-1].escalated:
        return False
    return True
