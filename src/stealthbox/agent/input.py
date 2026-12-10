"""Human input: what a person's hand does, as the action lists `Surface.send` takes.

Every function here returns the box's /input actions that send exactly what they say
(path, down, up, click with no point, wheel, type, key, sleep) and nothing else: no I/O.
A path is [x, y, ms] points, each `ms` after the one before, in viewport CSS pixels.
Moves start from where the pointer really is (the caller passes the Surface's cursor).
The box moves an outside caller's click, move, hold and drag at a point with these same
functions (box/input.py by_hand), so the agent and a bot driving the browser have one hand.

The numbers below were measured against people and against what bot-check vendors
score; docs/lessons/agent.md lists each with the test that guards it.
"""

from __future__ import annotations

import math
import random

from stealthbox.agent.types import Cursor

# How often the mouse reports, which is how far apart the page's pointer events are: a
# 125 Hz USB mouse on Linux and Windows, a Mac's trackpad at 60 Hz (measured: 71% of a
# person's pointermoves on a Mac 16-17 ms apart). Points at random intervals have no rate
# at all (measured: 22% at the commonest gap).
POLL_MS_MAC = 16.7
POLL_MS_OTHER = 8.0
POLL_JITTER_MS = 0.2

# A wheel notch scrolls what it does in Chrome on the persona's OS (the browser core's
# patch 0056): 40 px on a Mac, 100 on Windows, X11's own 120 on Linux.
NOTCH_PIXELS = {"MacIntel": 40, "Win32": 100}
NOTCH_PIXELS_LINUX = 120

# The first stroke of a reach: its time, and how far short of and beside the target it lands.
FIRST_STROKE_MS = (120, 200)
FIRST_STROKE_MS_PER_PIXEL = (0.3, 0.5)
FIRST_STROKE_SHORT = (0.04, 0.12)       # of the distance
FIRST_STROKE_SIDE = (-0.05, 0.05)
FIRST_STROKE_BEND = (0.08, 0.3)         # either side
# Corrections after it: none on a short reach; on others 0, 1, 2 or 3, weighted (measured:
# 1 to 5 corrections on most reaches, none on some short ones; one smooth stroke straight
# onto the target, every time, is a script's).
SHORT_REACH_PIXELS = 40
CORRECTIONS = (0, 1, 2, 3)
CORRECTION_WEIGHTS = (2, 4, 3, 1)
CORRECTION_SHRINK = (0.2, 0.45)
CORRECTION_MS = (70, 150)
CORRECTION_MS_PER_PIXEL = (1.0, 2.0)
CORRECTION_BEND = (-0.05, 0.05)
# The hand nearly stops before each correction, without resting (300 ms still would end the reach).
CORRECTION_DRIFT_MS = (30, 110)
# Speed along a stroke is a skewed bell, Beta(2, b): fastest a quarter to two fifths of the
# way through, then a long slowing onto the end (measured: peaks at 8-35% of the reach).
# A symmetric bell is a script's.
SPEED_SKEW = (2.2, 4.5)
# A steady stroke: one near-straight move with no corrections, for moving within an open
# hover menu, which a sideways swing or an overshoot would close (Temu's account menu).
STEADY_MS = (120, 200)
STEADY_MS_PER_PIXEL = (0.4, 0.6)
STEADY_BEND = (-0.03, 0.03)

# A held mouse is never perfectly still; a hold with no pointermove at all is what a
# script sends (measured: none in 1.5 s).
DRIFT_PIXELS = 2.5
DRIFT_NUDGE = 0.8
DRIFT_STEP_MS = (40, 160)

CLICK_SETTLE_MS = (80, 220)             # from arriving to pressing
HOLD_SETTLE_MS = (150, 300)
# Before a hold the hand wanders over the page for a few seconds, as a person reads the
# check first. A press-and-hold check refused every hold that only reached the button and
# held (a marketplace's check, fresh profile each: 0 of 8 holds) and passed one after this
# wandering every time (4 of 4, on the second hold) (08.12.2026). Shortening the wander on
# a repeat hold to 1-2 reaches made the second hold fail 6 of 6 times (09.12.2026), because
# the check starts a fresh sensor window for the replacement button.
HOLD_LOOK_REACHES = (4, 6)
HOLD_LOOK_SPREAD = (200.0, 150.0)       # how far from the button, across and down, at most
HOLD_LOOK_EDGE = 12.0                   # and never nearer the page's edge than this
HOLD_LOOK_PAUSE_MS = (300, 850)
# Slider checks score the path, not the endpoints: platform poll rate, skewed speed bell,
# gentle curve, slight overshoot and smooth settle back onto the target.
DRAG_SETTLE_MS = (120, 250)
DRAG_GRIP_MS = (50, 140)
DRAG_MS = (320, 520)
DRAG_MS_PER_PIXEL = (0.7, 1.3)
DRAG_BEND = (-0.05, 0.05)
DRAG_OVERSHOOT = (3.0, 9.0)
DRAG_SETTLE_STROKE_MS = (90, 180)
DRAG_RELEASE_MS = (60, 150)
# Typing is one action, so the box types it on one timeline with keys overlapping as a
# fluent typist's do; this is the typist's pace, key to key, sent with every `type` (the
# box's own default is only for callers that name none).
TYPING_DELAY_MS = (95, 160)

# Pauses between actions, in seconds: what a person takes to see what an action did.
AFTER_CLICK_BEFORE_TYPING = (0.2, 0.4)
AFTER_TYPING = (0.3, 0.7)
AFTER_SUBMIT = (0.8, 1.6)
AFTER_PRESS = (0.6, 1.2)
AFTER_SCROLL = (0.6, 1.2)
AFTER_HOVER = (0.6, 1.0)
AFTER_NAVIGATION = (0.8, 1.6)
AFTER_HOLD = (1.0, 1.8)
AFTER_DRAG = (1.0, 1.8)
WAIT = (1.0, 1.8)
AFTER_MODEL_FAILURE = (1.5, 2.5)
AFTER_ZOOM_RESET = (0.4, 0.8)
SELECT_AFTER_CLICK = (0.3, 0.6)
SELECT_AFTER_TYPING = (0.4, 0.7)
SELECT_BETWEEN_ARROWS = (0.08, 0.2)
SELECT_AFTER_ARROWS = (0.4, 0.8)
CUSTOM_SELECT_AFTER_OPEN = (0.4, 0.7)
CUSTOM_SELECT_AFTER_CHOICE = (0.4, 0.8)
SEARCH_AFTER_CONSENT = (0.4, 0.9)
SEARCH_AFTER_CLICK = (0.2, 0.5)
SEARCH_AFTER_TYPING = (0.4, 0.9)
# Bing's challenge frame shows a "Verifying..." spinner before its checkbox; a click on
# that restarts the check.
SEARCH_BEFORE_CHECKBOX = (2.5, 4.0)
# How often a click looks for a new tab or a quiet page, in ms; four looks at most.
CLICK_POLL_MS = (200, 350)
CLICK_POLLS = 4

# A point to click in an element found by script (Bing's search box and buttons): somewhere
# in its middle, not its exact centre.
BOX_ACROSS = (0.3, 0.7)
BOX_DOWN = (0.35, 0.65)

# Key names the model writes (Playwright's) to the X11 keysyms the box sends.
KEYSYMS = {
    "Enter": "Return",
    "Backspace": "BackSpace",
    "ArrowDown": "Down",
    "ArrowUp": "Up",
    "ArrowLeft": "Left",
    "ArrowRight": "Right",
    "PageDown": "Next",
    "PageUp": "Prior",
    "Space": "space",
    "Control": "ctrl",
    "Shift": "shift",
    "Alt": "alt",
    "Meta": "super",
}


def poll_ms(platform: str) -> float:
    return POLL_MS_MAC if platform == "MacIntel" else POLL_MS_OTHER


def notch_pixels(platform: str) -> int:
    return NOTCH_PIXELS.get(platform, NOTCH_PIXELS_LINUX)


def stroke(x0: float, y0: float, x1: float, y1: float, duration: float, bend: float,
           poll: float) -> list[list[float]]:
    """Timed points for one stroke of the hand, one per mouse report, along a cubic bent
    sideways by `bend` (a fraction of its length), with the speed of a person's reach."""
    dx, dy = x1 - x0, y1 - y0
    cx1, cy1 = x0 + dx * 0.3 - dy * bend, y0 + dy * 0.3 + dx * bend
    cx2, cy2 = x0 + dx * 0.7 - dy * bend * 0.6, y0 + dy * 0.7 + dx * bend * 0.6
    skew = random.uniform(*SPEED_SKEW)
    points, elapsed = [], 0.0
    while elapsed < duration:
        step = min(poll + random.uniform(-POLL_JITTER_MS, POLL_JITTER_MS), duration - elapsed + 0.5)
        elapsed += step
        progress = min(1.0, elapsed / duration)
        t = 1 - (1 - progress) ** skew * (1 + skew * progress)
        u = 1 - t
        x = u ** 3 * x0 + 3 * u ** 2 * t * cx1 + 3 * u * t ** 2 * cx2 + t ** 3 * x1
        y = u ** 3 * y0 + 3 * u ** 2 * t * cy1 + 3 * u * t ** 2 * cy2 + t ** 3 * y1
        points.append([x, y, step])
    return points


def steady(x0: float, y0: float, x1: float, y1: float, poll: float) -> list[list[float]]:
    """One near-straight stroke with no corrections."""
    length = math.hypot(x1 - x0, y1 - y0)
    duration = random.uniform(*STEADY_MS) + length * random.uniform(*STEADY_MS_PER_PIXEL)
    return stroke(x0, y0, x1, y1, duration, random.uniform(*STEADY_BEND), poll)


def drift(x: float, y: float, ms: float) -> list[list[float]]:
    """Points for a hand holding still for `ms`: a slow wander within DRIFT_PIXELS of (x, y)."""
    points, held, px, py = [], 0, x, y
    while held < ms:
        step = min(random.randint(*DRIFT_STEP_MS), ms - held)
        px = x + max(-DRIFT_PIXELS, min(DRIFT_PIXELS, px - x + random.uniform(-DRIFT_NUDGE, DRIFT_NUDGE)))
        py = y + max(-DRIFT_PIXELS, min(DRIFT_PIXELS, py - y + random.uniform(-DRIFT_NUDGE, DRIFT_NUDGE)))
        points.append([px, py, step])
        held += step
    return points


def curve(x0: float, y0: float, x1: float, y1: float, poll: float) -> list[list[float]]:
    """Timed points from (x0, y0) to (x1, y1) as a hand reaches: a first stroke that lands
    short of the target and to one side, then up to three smaller corrections."""
    distance = math.hypot(x1 - x0, y1 - y0)
    corrections = 0 if distance < SHORT_REACH_PIXELS else random.choices(CORRECTIONS, CORRECTION_WEIGHTS)[0]
    unit_x, unit_y = ((x1 - x0) / distance, (y1 - y0) / distance) if distance else (0.0, 0.0)
    short = distance * random.uniform(*FIRST_STROKE_SHORT)
    side = distance * random.uniform(*FIRST_STROKE_SIDE)
    points, x, y = [], x0, y0
    for number in range(corrections + 1):
        if number == corrections:
            aim_x, aim_y = x1, y1
        else:
            aim_x, aim_y = x1 - unit_x * short + unit_y * side, y1 - unit_y * short - unit_x * side
            short, side = short * random.uniform(*CORRECTION_SHRINK), side * random.uniform(*CORRECTION_SHRINK)
        length = math.hypot(aim_x - x, aim_y - y)
        if number == 0:
            duration = random.uniform(*FIRST_STROKE_MS) + length * random.uniform(*FIRST_STROKE_MS_PER_PIXEL)
            bend = random.choice([-1, 1]) * random.uniform(*FIRST_STROKE_BEND)
        else:
            points += drift(x, y, random.randint(*CORRECTION_DRIFT_MS))
            duration = random.uniform(*CORRECTION_MS) + length * random.uniform(*CORRECTION_MS_PER_PIXEL)
            bend = random.uniform(*CORRECTION_BEND)
        points += stroke(x, y, aim_x, aim_y, duration, bend, poll)
        x, y = aim_x, aim_y
    return points


def move(start: Cursor, x: float, y: float, platform: str, steady_hand: bool = False) -> list[dict]:
    """A reach from where the pointer really is. Starting anywhere else makes the pointer
    jump there first: the page sees one pointermove hundreds of pixels long (560 x 294 px)."""
    path = steady if steady_hand else curve
    return [{"type": "path", "points": path(start.x, start.y, x, y, poll_ms(platform))}]


def sleep(span_ms: tuple[int, int]) -> dict:
    return {"type": "sleep", "ms": random.randint(*span_ms)}


def click(start: Cursor, x: float, y: float, platform: str, steady_hand: bool = False) -> list[dict]:
    return move(start, x, y, platform, steady_hand) + [sleep(CLICK_SETTLE_MS), {"type": "click"}]


def around(centre: float, spread: float, size: float) -> float:
    """A point within spread of centre and inside the page (0..size) by HOLD_LOOK_EDGE: on
    the page, never piled up on its edge."""
    low = max(HOLD_LOOK_EDGE, centre - spread)
    high = min(size - HOLD_LOOK_EDGE, centre + spread)
    return random.uniform(low, high) if low < high else centre


def look_over(start: Cursor, x: float, y: float, platform: str, view: tuple[float, float]) -> tuple[list[dict], Cursor]:
    """Reaches to points around (x, y) on a page view = (width, height), each followed by a
    pause, and where the hand ends."""
    actions, here = [], start
    for _ in range(random.randint(*HOLD_LOOK_REACHES)):
        there = Cursor(around(x, HOLD_LOOK_SPREAD[0], view[0]), around(y, HOLD_LOOK_SPREAD[1], view[1]))
        actions += move(here, there.x, there.y, platform) + [sleep(HOLD_LOOK_PAUSE_MS)]
        here = there
    return actions, here


def hold(start: Cursor, x: float, y: float, ms: int, platform: str, view: tuple[float, float]) -> list[dict]:
    looking, here = look_over(start, x, y, platform, view)
    return looking + move(here, x, y, platform) + [
        sleep(HOLD_SETTLE_MS), {"type": "down"}, {"type": "path", "points": drift(x, y, ms)}, {"type": "up"}]


def drag(start: Cursor, x: float, y: float, x2: float, y2: float, platform: str) -> list[dict]:
    """Press at (x, y), drag to (x2, y2) at the platform's mouse rate along a slightly curved
    human stroke that overshoots slightly and settles onto (x2, y2), then release."""
    actions = move(start, x, y, platform) + [sleep(DRAG_SETTLE_MS), {"type": "down"}, sleep(DRAG_GRIP_MS)]
    poll = poll_ms(platform)
    distance = math.hypot(x2 - x, y2 - y)
    duration = random.uniform(*DRAG_MS) + distance * random.uniform(*DRAG_MS_PER_PIXEL)
    overshoot = random.uniform(*DRAG_OVERSHOOT) if distance >= 20 else 0.0
    unit_x, unit_y = ((x2 - x) / distance, (y2 - y) / distance) if distance else (0.0, 0.0)
    over_x, over_y = x2 + unit_x * overshoot, y2 + unit_y * overshoot
    points = stroke(x, y, over_x, over_y, duration, random.uniform(*DRAG_BEND), poll)
    if overshoot:
        points += stroke(over_x, over_y, x2, y2, random.uniform(*DRAG_SETTLE_STROKE_MS),
                         random.uniform(*CORRECTION_BEND), poll)
    return actions + [{"type": "path", "points": points}, sleep(DRAG_RELEASE_MS), {"type": "up"}]


def typing(text: str) -> list[dict]:
    return [{"type": "type", "text": text, "delay_ms": random.randint(*TYPING_DELAY_MS)}]


def key(name: str) -> list[dict]:
    """A key or a chord ("Enter", "Control+a")."""
    return [{"type": "key", "keys": "+".join(KEYSYMS.get(part, part) for part in name.split("+"))}]


def point_in_box(box: dict) -> tuple[float, float]:
    """Where a hand clicks an element of box {x, y, width, height}."""
    return (box["x"] + box["width"] * random.uniform(*BOX_ACROSS),
            box["y"] + box["height"] * random.uniform(*BOX_DOWN))


def wheel(amount: int, platform: str) -> list[dict]:
    """Wheel notches for `amount` pixels, positive down."""
    clicks = max(1, round(abs(amount) / notch_pixels(platform)))
    return [{"type": "wheel", "direction": "down" if amount > 0 else "up", "clicks": clicks}]


def pause_seconds(span: tuple[float, float], scale: float) -> float:
    return random.uniform(*span) * scale
