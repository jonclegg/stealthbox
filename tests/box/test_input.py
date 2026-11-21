"""Input arrives in the page as trusted events, where it was aimed, with a hand's timing."""

from __future__ import annotations

import statistics

import pytest

from box_support import in_page, main_status, send_input

pytestmark = pytest.mark.box

# A little slack over the box's own ranges for the X server and the page's clock.
SLACK_MS = 15


def recorded(page, kind):
    return [event for event in in_page(page, "recorded") if event["type"] == kind]


def test_a_click_lands_on_its_element_held_like_a_finger(page):
    box = page.locator("#target").bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    answer = send_input(page, [{"type": "click", "x": x, "y": y}])
    assert answer["ok"] and answer["actions"] == 1
    assert abs(answer["cursor"][0] - x) <= 1 and abs(answer["cursor"][1] - y) <= 1
    page.wait_for_function("recorded.some((event) => event.type === 'click')")
    down, up = recorded(page, "mousedown")[-1], recorded(page, "mouseup")[-1]
    assert down["trusted"] and up["trusted"] and recorded(page, "click")[-1]["target"] == "target"
    assert abs(down["x"] - x) <= 1 and abs(down["y"] - y) <= 1
    assert 60 - SLACK_MS <= up["time"] - down["time"] <= 140 + SLACK_MS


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
    holds = []
    for down in downs:
        if down["key"] == "Shift":
            continue
        # By the physical key: a key let go after Shift names itself unshifted ("!" goes
        # down and "1" comes up).
        up = next(event for event in ups if event["code"] == down["code"] and event["time"] >= down["time"])
        holds.append(up["time"] - down["time"])
    assert 70 - SLACK_MS <= min(holds) and max(holds) <= 170 + SLACK_MS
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
    assert main_status()["resting"] is False
