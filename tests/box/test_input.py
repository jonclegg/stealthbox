"""Input arrives in the page as trusted events, where it was aimed, with a hand's timing."""

from __future__ import annotations

import asyncio
import math
import statistics
from concurrent.futures import ThreadPoolExecutor

import pytest
from box_support import bots_status, in_page, send_input

from stealthbox.box.input import KEY_HOLD_SECONDS, run_script

pytestmark = pytest.mark.box

# A little slack over the box's own ranges for the X server and the page's clock.
SLACK_MS = 15
# xdotool 3.20160805 waits its default --delay after every keydown and keyup it sends, in a
# `xdotool -` script too (measured: commands 0 ms apart arrived 13 ms apart). The box has
# always sent these commands, so this is what sites have always seen. The 12 ms sleep
# overshoots by the host's timer: 12-14 ms on Linux x86, 15.9 ms on Docker Desktop on an
# Apple Silicon Mac (400 key commands in 6370 ms on an idle box, 2026-11-22).
COMMAND_DELAY_MS = (12, 17)


def recorded(page, kind):
    return [event for event in in_page(page, "recorded") if event["type"] == kind]


def test_a_click_lands_on_its_element_held_like_a_finger(page):
    box = page.locator("#target").bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    send_input(page, [{"type": "path", "points": [[20, 20, 0]]}])
    in_page(page, "recorded.length = 0")
    answer = send_input(page, [{"type": "click", "x": x, "y": y}])
    assert answer["ok"] and answer["actions"] == 1
    assert abs(answer["cursor"][0] - x) <= 1 and abs(answer["cursor"][1] - y) <= 1
    page.wait_for_function("recorded.some((event) => event.type === 'click')")
    down, up = recorded(page, "mousedown")[-1], recorded(page, "mouseup")[-1]
    assert down["trusted"] and up["trusted"] and recorded(page, "click")[-1]["target"] == "target"
    assert abs(down["x"] - x) <= 1 and abs(down["y"] - y) <= 1
    assert 60 - SLACK_MS <= up["time"] - down["time"] <= 140 + SLACK_MS
    # It reached the target from (20, 20) as a hand does, not in one jump, and pressed after
    # arriving. No fixed cap on a single step: at a Mac's 16.7 ms reports the agent's
    # measured reach moves 50 px and more between reports at its fastest, and Chrome
    # merges reports that land in one frame (measured: 107 px between two mousemoves on
    # a 305 px reach). A jump would be the whole reach in one.
    moves = [event for event in recorded(page, "mousemove") if event["time"] < down["time"]]
    assert len(moves) > 10 and all(event["trusted"] for event in moves)
    reach = math.dist((20, 20), (x, y))
    assert max(math.dist((earlier["x"], earlier["y"]), (later["x"], later["y"]))
               for earlier, later in zip(moves, moves[1:])) < 0.5 * reach
    assert down["time"] - moves[-1]["time"] >= 80 - SLACK_MS


def test_a_hold_presses_and_drifts_where_it_was_aimed(page):
    box = page.locator("#target").bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    send_input(page, [{"type": "hold", "x": x, "y": y, "ms": 1500}])
    page.wait_for_function("recorded.some((event) => event.type === 'mouseup')")
    down, up = recorded(page, "mousedown")[-1], recorded(page, "mouseup")[-1]
    assert down["target"] == "target" and 1500 - SLACK_MS <= up["time"] - down["time"] <= 1500 + 200
    held = [event for event in recorded(page, "mousemove") if down["time"] < event["time"] < up["time"]]
    assert held and all(abs(event["x"] - x) <= 4 and abs(event["y"] - y) <= 4 for event in held)


def test_input_cut_short_lets_go_of_what_it_pressed(page):
    """xdotool stopped mid-script (past its time, or the request cancelled) would leave
    its button and keys down on the display for the next request; they are let go."""
    send_input(page, [{"type": "move", "x": 300, "y": 400}])
    in_page(page, "recorded.length = 0")
    pressed = [(0.0, ["mousedown", "1"]), (0.0, ["keydown", "--", "Shift_L"]), (5.0, []), (0.0, ["mouseup", "1"])]
    # In a thread of its own: Patchright's sync API holds this thread's event loop.
    with ThreadPoolExecutor(1) as thread, pytest.raises(RuntimeError, match="stopped"):
        thread.submit(asyncio.run, run_script(pressed, bots_status()["display"], seconds=0.5)).result()
    page.wait_for_function("recorded.some((event) => event.type === 'keyup')")
    assert [event["type"] for event in recorded(page, "mousedown") + recorded(page, "mouseup")] == [
        "mousedown", "mouseup"]
    assert [event["key"] for event in recorded(page, "keyup")] == ["Shift"]


def test_typing_keeps_every_key_with_human_holds_and_overlaps(page):
    page.click("#field")
    in_page(page, "recorded.length = 0")
    text = "Hello, World! Typing 1234 quickly"
    send_input(page, [{"type": "type", "text": text, "delay_ms": 60}])
    page.wait_for_function(f"document.querySelector('#field').value.length === {len(text)}")
    # The text is whole on the last key's down; its up (and Shift's) come after.
    page.wait_for_function("recorded.filter((event) => event.type === 'keyup').length"
                           " === recorded.filter((event) => event.type === 'keydown').length")
    assert page.input_value("#field") == text, "no key dropped (a key pressed while down is lost)"
    downs, ups = recorded(page, "keydown"), recorded(page, "keyup")
    assert all(event["trusted"] for event in downs + ups)
    shortest, longest = (seconds * 1000 for seconds in KEY_HOLD_SECONDS)
    keys = sorted(downs + ups, key=lambda event: event["time"])
    for down in downs:
        if down["key"] == "Shift":
            continue
        # By the physical key: a key let go after Shift names itself unshifted ("!" goes
        # down and "1" comes up).
        up = next(event for event in ups if event["code"] == down["code"] and event["time"] >= down["time"])
        # The hold a page sees is the planned one plus xdotool's delay after each key
        # command from this key's down to its up: its own down and every other key's down
        # or up in between (fluent typing overlaps keys).
        commands = 1 + sum(1 for event in keys if down["time"] < event["time"] < up["time"])
        hold = up["time"] - down["time"]
        assert (shortest + commands * COMMAND_DELAY_MS[0] - SLACK_MS <= hold
                <= longest + commands * COMMAND_DELAY_MS[1] + SLACK_MS), (down["key"], hold, commands)
    gaps = [later["time"] - earlier["time"] for earlier, later in zip(downs, downs[1:]) if later["key"] != "Shift"]
    assert statistics.median(gaps) > 30 and statistics.stdev(gaps) > 5
    shift = [event for event in downs if event["key"] == "Shift"]
    assert shift, "capitals and ! are typed with Shift held"


def test_the_wheel_scrolls_in_the_personas_notches(page, box_config):
    page.mouse.move(400, 400)
    send_input(page, [{"type": "move", "x": 400, "y": 400}, {"type": "wheel", "direction": "down", "clicks": 6}])
    page.wait_for_function("recorded.filter((event) => event.type === 'wheel').length >= 6")
    wheels = recorded(page, "wheel")
    assert all(event["trusted"] for event in wheels)
    notch = {"windows": 100, "macos": 40}.get(box_config.persona)
    if notch is not None:
        assert {event["deltaY"] for event in wheels} == {notch}


def test_no_actions_answers_where_the_pointer_is(page):
    send_input(page, [{"type": "move", "x": 50, "y": 60}])
    answer = send_input(page, [])
    assert answer["actions"] == 0 and answer["cursor"] == [50, 60]


def test_input_to_a_resting_browser_wakes_it_first(page):
    send_input(page, [{"type": "move", "x": 10, "y": 10}])
    assert bots_status()["resting"] is False
