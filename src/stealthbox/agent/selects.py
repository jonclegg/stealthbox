"""The select action: choosing an option in a native or a custom dropdown.

Sign-up forms are where these matter (birthdays, countries, phone codes), and where the
model, clicking rows itself, kept landing one row off.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from patchright.sync_api import ElementHandle, JSHandle

from stealthbox.agent import input
from stealthbox.agent.page import script

if TYPE_CHECKING:  # the run's state is defined with the actions, which call in here
    from stealthbox.agent.actions import Run

OPTIONS_SHOWN = 30
SETTLE_POLL_MS = 100


def matching_option(labels: list[str], text: str) -> int | None:
    """The index of the option `text` names: the same label, else one that starts with it
    ("Oct"), else one that holds it; None when none does. A day of "1" must not pick "11",
    so the exact label wins."""
    wanted = text.strip().lower()
    lowered = [label.lower() for label in labels]
    for test in (lambda label: label == wanted, lambda label: label.startswith(wanted),
                 lambda label: wanted in label):
        matches = [index for index, label in enumerate(lowered) if test(label)]
        if matches:
            return matches[0]
    return None


def _within(point: tuple[int, int], box: list[float]) -> bool:
    left, top, right, bottom = box
    return left <= point[0] <= right and top <= point[1] <= bottom


def select(run: Run, x: int, y: int, text: str) -> str:
    dropdown = run.page.evaluate_handle(script("dropdown_at"), [x, y]).as_element()
    if dropdown is None:
        return f"select: there is no dropdown list at or near ({x},{y})"
    described = dropdown.evaluate(script("describe_dropdown"))
    # Work at the dropdown's centre: the point may only have been near it.
    aimed = (x, y)
    x, y = described["x"], described["y"]
    moved = "" if _within(aimed, described["box"]) else f" (the nearest dropdown, at {x},{y})"
    if described["native"]:
        return _native(run, dropdown, described, x, y, text) + moved
    return _custom(run, dropdown, x, y, text) + moved


def _native(run: Run, dropdown: ElementHandle, described: dict, x: int, y: int, text: str) -> str:
    options = described["options"]
    target = matching_option(options, text)
    if target is None:
        return f"select: no option like {text!r}; options: {options[:OPTIONS_SHOWN]}"
    # Focus it the way a person does and close the list, then type the option's label: a
    # focused list jumps to the option its typed text starts. Then step with the arrow keys
    # from wherever it is. Arrows alone stopped short on Linux (Tumblr's birthday,
    # 16.11.2026: 17 for 19, and 33 of 100-odd years every time, for 70 steps).
    run.send(input.click(run.cursor(), x, y, run.platform))
    run.pause(input.SELECT_AFTER_CLICK)
    run.send(input.key("Escape"))
    if not dropdown.evaluate(script("describe_dropdown"))["focused"]:
        # Typed anyway, the label would land in whatever field still has focus.
        return f"select: the click at ({x},{y}) did not focus the dropdown list; click it first"
    # Up to the first whitespace: a space opens the list ("United States"); arrows finish it.
    words = options[target].split()
    if words:
        run.send(input.typing(words[0]))
        run.pause(input.SELECT_AFTER_TYPING)
    now = dropdown.evaluate(script("describe_dropdown"))["selected"]
    for _ in range(run.job.config.native_select_rounds):
        if now == target:
            break
        steps = target - now
        for _ in range(abs(steps)):
            run.send(input.key("ArrowDown" if steps > 0 else "ArrowUp"))
            run.pause(input.SELECT_BETWEEN_ARROWS)
        run.pause(input.SELECT_AFTER_ARROWS)
        now = dropdown.evaluate(script("describe_dropdown"))["selected"]
    if now != target:
        return (f"select {options[target]!r} did not take: the list shows option {now}; "
                f"try clicking the option's label on the page")
    return f"select {options[target]!r}"


def _settled(run: Run, dropdown: ElementHandle, target: int, before: JSHandle) -> dict | None:
    """The open list once the wheel's smooth scroll has stopped: Chrome on Linux animates a
    wheel turn, and a box read mid-animation sent the click to 11 for 19."""
    listed = dropdown.evaluate(script("open_options"), before)
    deadline = time.monotonic() + run.job.config.select_settle_seconds
    while listed and target < len(listed["options"]) and time.monotonic() < deadline:
        run.page.wait_for_timeout(SETTLE_POLL_MS)
        again = dropdown.evaluate(script("open_options"), before)
        if again and target < len(again["options"]) and \
                again["options"][target]["top"] == listed["options"][target]["top"]:
            return again
        listed = again
    return listed


def _custom(run: Run, dropdown: ElementHandle, x: int, y: int, text: str) -> str:
    """Opens the dropdown with a click, wheels its list until the option is in view, and
    clicks the option's own box from the DOM. On TikTok's sign-up the model clicked list
    rows itself and landed one row off five times in a row (18 for 19), and the list
    scrolled away under it."""
    before = run.page.evaluate_handle(script("items_in_view"))
    run.send(input.click(run.cursor(), x, y, run.platform))
    run.pause(input.CUSTOM_SELECT_AFTER_OPEN)
    listed = dropdown.evaluate(script("open_options"), before)
    if not listed:
        return f"select: clicking the dropdown at ({x},{y}) opened no list of options"
    labels = [option["label"] for option in listed["options"]]
    target = matching_option(labels, text)
    if target is None:
        run.send(input.key("Escape"))
        return f"select: no option like {text!r}; options: {labels[:OPTIONS_SHOWN]}"
    for _ in range(run.job.config.custom_select_scrolls):
        option, box = listed["options"][target], listed["list"]
        top, bottom = max(box["top"], 0), min(box["bottom"], listed["viewport"])
        if top <= option["top"] and option["bottom"] <= bottom:
            break
        run.send(input.move(run.cursor(), box["x"], (top + bottom) / 2, run.platform))
        run.send(input.wheel(round(option["y"] - (top + bottom) / 2), run.platform))
        listed = _settled(run, dropdown, target, before)
        if not listed or [option["label"] for option in listed["options"]] != labels:
            run.send(input.key("Escape"))
            return (f"select: the list at ({x},{y}) closed or changed while scrolling to "
                    f"{labels[target]!r}; click the dropdown and pick the row yourself")
    else:
        run.send(input.key("Escape"))
        return f"select: could not scroll {labels[target]!r} into view in the list at ({x},{y})"
    run.send(input.click(run.cursor(), round(option["x"]), round(option["y"]), run.platform))
    run.pause(input.CUSTOM_SELECT_AFTER_CHOICE)
    shown = dropdown.evaluate(script("shown_parts"))
    wanted = labels[target].lower()
    if wanted not in [part.lower() for part in shown] and " ".join(shown).lower() != wanted:
        return f"select {labels[target]!r} did not take: the dropdown shows {' '.join(shown)[:60]!r}"
    return f"select {labels[target]!r}"
