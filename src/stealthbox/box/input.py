"""Native input: real X11 events through xdotool, on the display the browser draws on.

CDP's Input.dispatch* events are trusted, but they skip the OS input pipeline. This
drives the X display itself, so events arrive the way a physical mouse and keyboard
deliver them. Coordinates are a page's viewport CSS pixels, mapped to the screen from
the real window bounds (geometry.py).

POST /input {"target": "<tab id>", "actions": [...]}:

    click  [x, y], button (1), steady   a hand's reach to the point, a settle, a press held 60-140 ms
    move   x, y, steady             a hand's reach to the point
    hold   x, y, ms                 reach, press, the hand drifting a little for ms, let go
    drag   x, y, x2, y2             reach, press, an eased drag that overshoots and settles, let go
    type   text, delay_ms (a typist's 95-160)   one timeline of key presses, as a typist's
    key    keys                     an X keysym or combination ("Return", "ctrl+0"), held
    wheel  direction "down"|"up", clicks (1)   notches in flicks, each the persona's notch
    path   points [[x, y, ms]]      exactly these points, each after ms: for callers that make their own human paths
    down, up   button (1)           press or let go where the pointer is
    sleep  ms

A reach (agent/input.py, as the agent's own) starts where the pointer really is, curves,
lands short and corrects, at the mouse's report rate on the persona's platform; steady
is one near-straight stroke, for moving inside an open hover menu. A teleport and an
instant press are what bot checks score, so only `path` places the pointer exactly.

The answer: {"ok": true, "origin": [x, y], "zoom": z, "actions": n, "cursor": [x, y]},
where cursor is the pointer's real position afterwards in viewport CSS pixels ([] actions
just reads it). The request takes as long as the hand does.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import random
from dataclasses import dataclass

from stealthbox.agent import input as human
from stealthbox.agent.types import Cursor

INPUT_ACTION_TYPES = {"click", "move", "hold", "drag", "type", "key", "wheel", "path", "down", "up", "sleep"}
# What each action must carry, as numbers.
NUMBERS = {"move": ("x", "y"), "hold": ("x", "y", "ms"), "drag": ("x", "y", "x2", "y2"), "sleep": ("ms",)}
BUTTONS = (1, 2, 3)                     # left, middle, right
WHEEL_DIRECTIONS = ("down", "up")
# A pointer this close to a click's point is already there: the hand presses without a
# reach (a double-click sent as two clicks; a reach adds 120 ms or more).
ALREADY_THERE_PIXELS = 2.0
# How long a hand holds a mouse button or a key down, in seconds. xdotool's own click,
# key and type press and release in the same instant (measured on a page: 1 ms from
# mousedown to mouseup, 0-11 ms from keydown to keyup), which no person does, and a
# bot-check vendor challenged every run that clicked or typed that way.
BUTTON_HOLD_SECONDS = (0.06, 0.14)
KEY_HOLD_SECONDS = (0.07, 0.17)
# A typist presses Shift ahead of the key it shifts and lets go after it; xdotool, left
# to add Shift itself, pressed and released it within 0-2 ms of the key (measured on a
# page), which no hand does.
SHIFT_LEAD_SECONDS = (0.04, 0.11)
SHIFT_TRAIL_SECONDS = (0.02, 0.08)
# The US layout's shifted symbols and the keys they are typed with.
US_SHIFTED = dict(zip('~!@#$%^&*()_+{}|:"<>?', "`1234567890-=[]\\;',./"))

Step = tuple[float, list[str]]   # (seconds to wait first, xdotool command)

logger = logging.getLogger("stealthbox.box")


class InputError(ValueError):
    """The request does not describe input the box can send."""


def is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def is_whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def check_actions(actions: object) -> list[dict]:
    """The actions, refused before anything is sent if one cannot be."""
    if not isinstance(actions, list) or not all(
        isinstance(action, dict) and action.get("type") in INPUT_ACTION_TYPES for action in actions
    ):
        raise InputError(f"actions must be objects with type in {sorted(INPUT_ACTION_TYPES)}")
    for action in actions:
        kind = action["type"]
        names = NUMBERS.get(kind, ("x", "y") if kind == "click" and ("x" in action or "y" in action) else ())
        if not all(is_number(action.get(name)) for name in names):
            raise InputError(f"{kind} takes numbers {', '.join(names)}: {action}")
        if any(action[name] < 0 for name in names if name == "ms"):
            raise InputError(f"{kind} takes ms of 0 or more: {action}")
        if not isinstance(action.get("steady", False), bool):
            raise InputError(f"steady is true or false: {action}")
        if kind == "path" and not (isinstance(action.get("points"), list) and all(
                isinstance(point, list) and len(point) == 3 and all(is_number(value) for value in point)
                and point[2] >= 0 for point in action["points"])):
            raise InputError(f"path takes points [[x, y, ms], ...], ms 0 or more: {action}")
        if "button" in action and not (is_whole(action["button"]) and action["button"] in BUTTONS):
            raise InputError(f"button is one of {list(BUTTONS)}: {action}")
        if kind == "wheel" and not (is_whole(action.get("clicks", 1)) and action.get("clicks", 1) >= 1
                                    and action.get("direction", "down") in WHEEL_DIRECTIONS):
            raise InputError(f"wheel takes clicks, a whole number of 1 or more, and direction "
                             f"{' or '.join(WHEEL_DIRECTIONS)}: {action}")
        if kind == "type" and not (isinstance(action.get("text"), str)
                                   and (is_number(action.get("delay_ms")) and action["delay_ms"] > 0
                                        if "delay_ms" in action else True)):
            raise InputError(f"type takes text, and delay_ms above 0 if any: {action}")
        if kind == "key" and not (isinstance(action.get("keys"), str) and action["keys"]):
            raise InputError(f"key takes keys, an X key name or combination: {action}")
    return actions


@dataclass(frozen=True)
class Limits:
    """What one request may do (BoxConfig's input_*), on a viewport of width x height CSS px."""
    width: float
    height: float
    margin: float
    hold_ms: int
    seconds: float
    wheel_clicks: int
    path_points: int
    text_characters: int


def check_limits(actions: list[dict], limits: Limits) -> None:
    """Every point the caller names within the viewport and its margin, every hold within
    the longest, and nothing that would build steps without end (a billion wheel notches
    would fill the box's memory before check_duration saw them); checked actions only."""
    for action in actions:
        kind = action["type"]
        points = [point[:2] for point in action["points"]] if kind == "path" else [
            (action[x], action[y]) for x, y in (("x", "y"), ("x2", "y2")) if x in action]
        for x, y in points:
            if not (-limits.margin <= x <= limits.width + limits.margin
                    and -limits.margin <= y <= limits.height + limits.margin):
                raise InputError(f"{kind} at ({x}, {y}) is more than {limits.margin:g} px outside the "
                                 f"{limits.width:g}x{limits.height:g} viewport")
        if kind == "hold" and action["ms"] > limits.hold_ms:
            raise InputError(f"a hold is at most {limits.hold_ms} ms, not {action['ms']}")
        if kind == "wheel" and action.get("clicks", 1) > limits.wheel_clicks:
            raise InputError(f"a wheel turn is at most {limits.wheel_clicks} notches, not {action['clicks']}")
        if kind == "path" and len(action["points"]) > limits.path_points:
            raise InputError(f"a path is at most {limits.path_points} points, not {len(action['points'])}")
        if kind == "type" and len(action["text"]) > limits.text_characters:
            raise InputError(f"type takes at most {limits.text_characters} characters, not {len(action['text'])}")


def check_duration(steps: list[Step], limits: Limits) -> None:
    planned = sum(delay for delay, _ in steps)
    if planned > limits.seconds:
        raise InputError(f"the input would take {planned:.1f} s; one request is at most {limits.seconds:g} seconds")


def by_hand(actions: list[dict], start: Cursor, platform: str, view: tuple[float, float]) -> list[dict]:
    """The actions with every move to a point made as a hand makes it (agent/input.py, the
    agent's own), from where the pointer is, at platform's (navigator.platform) mouse
    rate: click at a point, move, hold and drag become paths, settles, presses. The rest
    pass through as given, `path` untouched."""
    cursor, result = start, []
    for action in actions:
        kind = action["type"]
        steady = action.get("steady", False)
        there = kind in ("click", "move") and "x" in action and \
            math.dist((cursor.x, cursor.y), (action["x"], action["y"])) <= ALREADY_THERE_PIXELS
        if kind == "click" and "x" in action:
            if there:
                reached = [human.sleep(human.CLICK_SETTLE_MS), {"type": "click"}]
            else:
                reached = human.click(cursor, action["x"], action["y"], platform, steady_hand=steady)
            reached[-1]["button"] = action.get("button", 1)
        elif kind == "move":
            reached = [] if there else human.move(cursor, action["x"], action["y"], platform, steady_hand=steady)
        elif kind == "hold":
            reached = human.hold(cursor, action["x"], action["y"], action["ms"], platform, view)
        elif kind == "drag":
            reached = human.drag(cursor, action["x"], action["y"], action["x2"], action["y2"], platform)
        else:
            reached = [action]
        for step in reached:
            if step["type"] == "path" and step["points"]:
                cursor = Cursor(*step["points"][-1][:2])
        result += reached
    return result


def keystroke(keysym: str, gap: float = 0.0) -> list[Step]:
    """One key pressed after gap seconds and held for a human moment."""
    return [(gap, ["keydown", "--", keysym]), (random.uniform(*KEY_HOLD_SECONDS), ["keyup", "--", keysym])]


def typing(text: str, gap: float) -> list[Step]:
    """Text typed as a person types it, keys about gap seconds apart (down to down).

    One timeline for the whole text, so a key goes down before the one before it comes
    up whenever the gap is shorter than the hold, as with a fluent typist (measured on a
    person typing in Chrome: 27 of 28 keys pressed while another was still down; holds
    76-176 ms, gaps from 40 ms). Pressed one at a time, none ever overlapped. Shift is
    pressed ahead of the first key it shifts, held across a run of them, and let go
    before the next unshifted key.
    """
    def shifted(char: str) -> bool:
        return "A" <= char <= "Z" or char in US_SHIFTED

    events: list[Step] = []
    now = 0.0
    shift_down = False
    # When each key was last let go: a key cannot go down again while it is still down
    # (X drops the press: "Hello" typed as "Helo").
    released: dict[str, float] = {}
    for index, char in enumerate(text):
        if index:
            # Down-to-down gaps spread around the typist's pace, a little longer after a word.
            now += max(0.035, random.lognormvariate(math.log(gap), 0.35))
            if text[index - 1] == " " and random.random() < 0.3:
                now += random.uniform(0.10, 0.35)
        if shifted(char) and not shift_down:
            # Ahead of this key, but after the key before it went down, which would
            # otherwise be shifted too.
            previous_down = max((t for t, argv in events if argv[0] in ("keydown", "type")), default=now - 1.0)
            events.append((max(previous_down + 0.01, now - random.uniform(*SHIFT_LEAD_SECONDS)),
                           ["keydown", "--", "Shift_L"]))
            shift_down = True
        if shift_down and not shifted(char):
            # Released after the last shifted key went down, before this one.
            last_down = max(t for t, argv in events if argv[0] == "keydown")
            events.append((max(last_down + 0.01, now - random.uniform(0.01, 0.04)), ["keyup", "--", "Shift_L"]))
            shift_down = False
        if char == "\n":
            keysym = "Return"
        elif char == "\t":
            keysym = "Tab"
        elif shifted(char):
            # The unshifted key (a printable ASCII keysym is its code point).
            keysym = hex(ord(char.lower() if "A" <= char <= "Z" else US_SHIFTED[char]))
        elif " " <= char <= "~":
            keysym = hex(ord(char))
        else:
            # Not on the keyboard's map: xdotool binds a spare key to the character for
            # one keystroke, which does not survive a separate keydown and keyup
            # (measured: ñ dropped). A person types these with a compose key anyway.
            events.append((now, ["type", "--", char]))
            continue
        if keysym in released and now < released[keysym] + 0.02:
            now = released[keysym] + random.uniform(0.02, 0.06)
        events.append((now, ["keydown", "--", keysym]))
        released[keysym] = now + random.uniform(*KEY_HOLD_SECONDS)
        events.append((released[keysym], ["keyup", "--", keysym]))
    if shift_down:
        last_down = max(t for t, argv in events if argv[0] == "keydown")
        events.append((last_down + random.uniform(*SHIFT_TRAIL_SECONDS) + KEY_HOLD_SECONDS[1], ["keyup", "--", "Shift_L"]))
    events.sort(key=lambda event: event[0])
    start = events[0][0] if events else 0.0
    steps, previous = [], start
    for when, argv in events:
        steps.append((when - previous, argv))
        previous = when
    return steps


def wheel_notches(button: str, clicks: int) -> list[Step]:
    """Wheel notches as a finger turns a wheel: flicks of a few notches, quick and uneven
    within a flick, a pause between flicks. xdotool's --repeat --delay sent them exactly
    60 ms apart, a rhythm no finger keeps. A notch is a press and release of the wheel's
    button: xdotool's click waits about 100 ms after each (measured: four clicks took
    480 ms), which held flicks to one notch per ~130 ms."""
    steps: list[Step] = []
    remaining = clicks
    while remaining:
        flick = min(remaining, random.randint(2, 6))
        for notch in range(flick):
            # Log-normal, as a finger's timing is: a uniform 18-70 ms spread came out even
            # enough over a few flicks to read as a metronome (variation 0.14 over eight
            # gaps, one run in three).
            within = min(0.14, max(0.012, random.lognormvariate(math.log(0.04), 0.5)))
            gap = within if notch else (random.uniform(0.12, 0.32) if steps else 0.0)
            steps += [(gap, ["mousedown", button]), (random.uniform(0.001, 0.004), ["mouseup", button])]
        remaining -= flick
    return steps


def xdotool_steps(action: dict, origin: tuple[int, int], zoom: float = 1.0) -> list[Step]:
    """One action of by_hand's as (delay seconds, xdotool command) steps. Coordinates are
    CSS pixels; zoom (page zoom times device scale factor) scales them to X11 pixels."""
    kind = action["type"]
    left, top = origin
    if kind in ("move", "hold", "drag") or (kind == "click" and "x" in action):
        raise InputError(f"{kind} to a point is a hand's reach: send it through by_hand")
    if kind == "path":
        return [(point[2] / 1000.0, ["mousemove", str(round(left + point[0] * zoom)), str(round(top + point[1] * zoom))])
                for point in action["points"]]
    if kind in ("down", "up"):
        return [(0.0, [f"mouse{kind}", str(action.get("button", 1))])]
    if kind == "click":
        button = str(action.get("button", 1))
        return [(0.0, ["mousedown", button]), (random.uniform(*BUTTON_HOLD_SECONDS), ["mouseup", button])]
    if kind == "wheel":
        button = "4" if action.get("direction", "down") == "up" else "5"
        return wheel_notches(button, action.get("clicks", 1))
    if kind == "type":
        # A caller that names no pace gets the agent's typist's.
        delay_ms = action["delay_ms"] if "delay_ms" in action else random.randint(*human.TYPING_DELAY_MS)
        return typing(action["text"], delay_ms / 1000.0)
    if kind == "key":
        return keystroke(action["keys"])
    if kind == "sleep":
        return [(action["ms"] / 1000.0, [])]
    raise InputError(f"unknown input action type: {kind!r}")


def script(steps: list[Step]) -> str:
    """The steps as one xdotool script: a sleep line before each delayed command."""
    lines = []
    for delay, argv in steps:
        if delay:
            lines.append(f"sleep {delay:.4f}")
        if argv:
            # A script line is split on whitespace; no argument carries any.
            if any(char.isspace() for arg in argv for char in arg):
                raise InputError(f"an xdotool argument cannot hold white space: {argv}")
            lines.append(" ".join(argv))
    return "\n".join(lines) + "\n" if lines else ""


async def run_xdotool(argv: list[str], display: str) -> str:
    """One xdotool command on a display; its output."""
    process = await asyncio.create_subprocess_exec(
        "xdotool", *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        env={**os.environ, "DISPLAY": display})
    stdout, stderr = await process.communicate()
    if process.returncode != 0:
        raise RuntimeError(f"xdotool {' '.join(argv)} failed: {stderr.decode().strip()}")
    return stdout.decode()


async def run_script(steps: list[Step], display: str, seconds: float) -> None:
    """Run the steps as one xdotool process, sleeping between commands as told, stopped
    (and the request failed) if it still runs after `seconds`, or if the request is
    cancelled. A process per command waited on each start, 10-30 ms idle and far more on
    a busy machine (measured: a key meant to be held 50-120 ms held 850 ms, long enough
    for X to auto-repeat it, while another container used three of four cores), and paths
    meant to sample every 6-12 ms ran at the pace of process starts."""
    text = script(steps)
    if not text:
        return
    process = await asyncio.create_subprocess_exec(
        "xdotool", "-", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, env={**os.environ, "DISPLAY": display})
    try:
        async with asyncio.timeout(seconds):
            _, stderr = await process.communicate(text.encode())
    except BaseException as failure:
        process.kill()
        await process.wait()
        await let_go(steps, display, seconds)
        if isinstance(failure, TimeoutError):
            raise RuntimeError(f"xdotool still ran after {seconds:g} s and was stopped") from failure
        raise
    if process.returncode != 0:
        raise RuntimeError(f"xdotool script failed: {stderr.decode().strip()}")


def pressed_by(steps: list[Step]) -> list[list[str]]:
    """Releases for every button and key the steps press: stopped anywhere, any of them may
    still be down."""
    buttons = dict.fromkeys(argv[1] for _, argv in steps if argv[:1] == ["mousedown"])
    keys = dict.fromkeys(argv[2] for _, argv in steps if argv[:1] == ["keydown"])
    return [["mouseup", button] for button in buttons] + [["keyup", "--", key] for key in keys]


async def let_go(steps: list[Step], display: str, seconds: float) -> None:
    """After xdotool was stopped mid-script, let go of what it may have held down: a button
    or key left down stays down on the display for the next request (a drag that never
    ends, every key typed shifted). A release that fails is logged: the stopped request
    fails either way."""
    releases = [(0.0, argv) for argv in pressed_by(steps)]
    try:
        await run_script(releases, display, seconds)
    except RuntimeError as failure:
        logger.error("Letting go of what a stopped xdotool held on %s failed: %s", display, failure)


def pointer_from_shell(shell: str, origin: tuple[int, int], zoom: float) -> list[float]:
    """`xdotool getmouselocation --shell` as the viewport's CSS pixels (off the page too)."""
    values = dict(line.split("=", 1) for line in shell.split())
    return [(int(values["X"]) - origin[0]) / zoom, (int(values["Y"]) - origin[1]) / zoom]


async def pointer(origin: tuple[int, int], zoom: float, display: str) -> list[float]:
    return pointer_from_shell(await run_xdotool(["getmouselocation", "--shell"], display), origin, zoom)
