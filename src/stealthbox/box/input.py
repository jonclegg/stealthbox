"""Native input: real X11 events through xdotool, on the display the browser draws on.

CDP's Input.dispatch* events are trusted, but they skip the OS input pipeline. This
drives the X display itself, so events arrive the way a physical mouse and keyboard
deliver them. Coordinates are a page's viewport CSS pixels, mapped to the screen from
the real window bounds (geometry.py).

POST /input {"target": "<tab id>", "actions": [...]}:

    move   x, y                 the pointer to a point
    path   points [[x, y, ms]]  each point after ms (the delay before it)
    down, up   button (1)       press and hold, drag: down, a path, up
    click  [x, y], button (1)   a move (when given a point), a press held 60-140 ms
    wheel  direction "down"|"up", clicks (1)   notches in flicks
    type   text, delay_ms (DEFAULT_TYPING_DELAY_MS)   one timeline of key presses, as a typist's
    key    keys                 an X keysym or combination ("Return", "ctrl+0"), held
    sleep  ms

The answer: {"ok": true, "origin": [x, y], "zoom": z, "actions": n, "cursor": [x, y]},
where cursor is the pointer's real position afterwards in viewport CSS pixels, so a
caller starts its next path where the pointer really is ([] actions just reads it).
"""

from __future__ import annotations

import asyncio
import math
import os
import random

INPUT_ACTION_TYPES = {"move", "path", "down", "up", "click", "wheel", "type", "key", "sleep"}
# Key to key, for a `type` that names no pace: an outside caller's. The agent always names
# its own (agent/input.py TYPING_DELAY_MS).
DEFAULT_TYPING_DELAY_MS = 90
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


class InputError(ValueError):
    """The request does not describe input the box can send."""


def check_actions(actions: object) -> list[dict]:
    if not isinstance(actions, list) or not all(
        isinstance(action, dict) and action.get("type") in INPUT_ACTION_TYPES for action in actions
    ):
        raise InputError(f"actions must be objects with type in {sorted(INPUT_ACTION_TYPES)}")
    return actions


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
    """One input action as (delay seconds, xdotool command) steps. Coordinates are CSS
    pixels; zoom (page zoom times device scale factor) scales them to X11 pixels."""
    kind = action["type"]
    left, top = origin

    def move(x: float, y: float) -> list[str]:
        return ["mousemove", str(round(left + x * zoom)), str(round(top + y * zoom))]

    if kind == "move":
        return [(0.0, move(action["x"], action["y"]))]
    if kind == "path":
        return [(point[2] / 1000.0, move(point[0], point[1])) for point in action["points"]]
    if kind in ("down", "up"):
        return [(0.0, [f"mouse{kind}", str(action.get("button", 1))])]
    if kind == "click":
        button = str(action.get("button", 1))
        steps = [(0.0, move(action["x"], action["y"]))] if "x" in action else []
        return steps + [(0.0, ["mousedown", button]), (random.uniform(*BUTTON_HOLD_SECONDS), ["mouseup", button])]
    if kind == "wheel":
        button = "4" if action.get("direction", "down") == "up" else "5"
        return wheel_notches(button, action.get("clicks", 1))
    if kind == "type":
        return typing(action["text"], action.get("delay_ms", DEFAULT_TYPING_DELAY_MS) / 1000.0)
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


async def run_script(steps: list[Step], display: str) -> None:
    """Run the steps as one xdotool process, sleeping between commands as told. A process
    per command waited on each start, 10-30 ms idle and far more on a busy machine
    (measured: a key meant to be held 50-120 ms held 850 ms, long enough for X to
    auto-repeat it, while another container used three of four cores), and paths meant
    to sample every 6-12 ms ran at the pace of process starts."""
    text = script(steps)
    if not text:
        return
    process = await asyncio.create_subprocess_exec(
        "xdotool", "-", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, env={**os.environ, "DISPLAY": display})
    _, stderr = await process.communicate(text.encode())
    if process.returncode != 0:
        raise RuntimeError(f"xdotool script failed: {stderr.decode().strip()}")


def pointer_from_shell(shell: str, origin: tuple[int, int], zoom: float) -> list[float]:
    """`xdotool getmouselocation --shell` as the viewport's CSS pixels (off the page too)."""
    values = dict(line.split("=", 1) for line in shell.split())
    return [(int(values["X"]) - origin[0]) / zoom, (int(values["Y"]) - origin[1]) / zoom]


async def pointer(origin: tuple[int, int], zoom: float, display: str) -> list[float]:
    return pointer_from_shell(await run_xdotool(["getmouselocation", "--shell"], display), origin, zoom)
