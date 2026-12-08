"""Native input: actions to xdotool steps, and the timing that keeps them human."""

from __future__ import annotations

import asyncio
import math
import os
import random
import statistics

import pytest

from stealthbox.agent import input as human
from stealthbox.agent.types import Cursor
from stealthbox.box import geometry
from stealthbox.box.input import (
    BUTTON_HOLD_SECONDS, KEY_HOLD_SECONDS, InputError, Limits, by_hand, check_actions, check_limits,
    pointer_from_shell, run_script, script, typing, wheel_notches, xdotool_steps,
)

ORIGIN = (0, 0)
VIEW = (1280.0, 720.0)


def timeline(steps):
    """Each command with the time it runs at."""
    now, result = 0.0, []
    for delay, argv in steps:
        now += delay
        result.append((now, argv))
    return result


def test_a_path_offsets_its_points_and_keeps_their_delays():
    steps = xdotool_steps({"type": "path", "points": [[10, 20, 0], [15.4, 22.6, 16]]}, (100, 200))
    assert steps == [(0.0, ["mousemove", "110", "220"]), (0.016, ["mousemove", "115", "223"])]


def test_page_zoom_scales_css_pixels():
    assert xdotool_steps({"type": "path", "points": [[100, 40, 0]]}, (217, 287), zoom=1.5) == [
        (0.0, ["mousemove", "367", "347"])]


def steps_by_hand(actions, start=Cursor(0, 0), platform="Win32"):
    return timeline([step for action in by_hand(check_actions(actions), start, platform, VIEW)
                     for step in xdotool_steps(action, ORIGIN)])


def moves_of(events):
    return [(when, int(argv[1]), int(argv[2])) for when, argv in events if argv and argv[0] == "mousemove"]


def test_a_click_at_a_point_reaches_it_along_a_hands_path_then_presses():
    random.seed(2)
    for _ in range(50):
        events = steps_by_hand([{"type": "click", "x": 500, "y": 300}])
        moves = moves_of(events)
        assert len(moves) > 10, "a path, not one jump"
        assert max(math.dist(a[1:], b[1:]) for a, b in zip(moves, moves[1:])) < 100
        assert math.dist(moves[-1][1:], (500, 300)) <= 3
        commands = [argv[0] for _, argv in events if argv]
        assert commands[-2:] == ["mousedown", "mouseup"] and "mousedown" not in commands[:-2]
        down, up = (when for when, argv in events if argv and argv[0] in ("mousedown", "mouseup"))
        assert down - moves[-1][0] >= human.CLICK_SETTLE_MS[0] / 1000 - 1e-9
        assert BUTTON_HOLD_SECONDS[0] <= up - down <= BUTTON_HOLD_SECONDS[1]
        # A person's time, not an instant (test_agent_input.py pins the reach's timing).
        assert 0.15 <= moves[-1][0] <= 2.0


def test_a_reach_starts_where_the_pointer_really_is():
    random.seed(4)
    moves = moves_of(steps_by_hand([{"type": "move", "x": 900, "y": 500}], start=Cursor(800, 450)))
    assert math.dist(moves[0][1:], (800, 450)) < 30
    assert math.dist(moves[-1][1:], (900, 500)) <= 1


def test_the_next_reach_starts_where_the_last_one_ended():
    random.seed(6)
    actions = by_hand(check_actions([{"type": "click", "x": 500, "y": 300}, {"type": "move", "x": 520, "y": 310}]),
                      Cursor(0, 0), "Win32", VIEW)
    second = [action for action in actions if action["type"] == "path"][-1]["points"]
    assert math.dist(second[0][:2], (500, 300)) < 25


@pytest.mark.parametrize("platform, poll_ms", [("MacIntel", 16.7), ("Win32", 8.0), ("Linux x86_64", 8.0)])
def test_a_reach_reports_at_the_platforms_mouse_rate(platform, poll_ms):
    random.seed(8)
    gaps = [ms for action in by_hand([{"type": "move", "x": 600, "y": 400}], Cursor(0, 0), platform, VIEW)
            if action["type"] == "path" for _x, _y, ms in action["points"]]
    at_rate = [gap for gap in gaps if abs(gap - poll_ms) <= human.POLL_JITTER_MS + 1e-9]
    assert len(at_rate) / len(gaps) > 0.6
    assert statistics.median(gaps) == pytest.approx(poll_ms, abs=0.3)


def test_a_steady_click_has_no_corrections():
    random.seed(10)
    for _ in range(30):
        actions = by_hand(check_actions([{"type": "click", "x": 700, "y": 100, "steady": True}]), Cursor(0, 0), "Win32", VIEW)
        points = [point for action in actions if action["type"] == "path" for point in action["points"]]
        assert all(ms < 30 for _x, _y, ms in points), "no near-stop before a correction"


def test_a_click_where_the_pointer_already_is_presses_without_a_reach():
    """A double-click sent as two clicks at one point: the second presses where the hand
    already is, after a person's moment, with no reach (a reach adds 120 ms or more)."""
    random.seed(13)
    for start in (Cursor(500, 300), Cursor(501.5, 299)):
        actions = by_hand(check_actions([{"type": "click", "x": 500, "y": 300}]), start, "Win32", VIEW)
        assert [action["type"] for action in actions] == ["sleep", "click"]
        assert human.CLICK_SETTLE_MS[0] <= actions[0]["ms"] <= human.CLICK_SETTLE_MS[1]
    assert by_hand([{"type": "move", "x": 500, "y": 300}], Cursor(500, 301), "Win32", VIEW) == []
    assert len(by_hand([{"type": "click", "x": 500, "y": 300}], Cursor(504, 300), "Win32", VIEW)) == 3


def test_a_path_is_passed_through_untouched():
    path = {"type": "path", "points": [[10, 20, 0], [15.4, 22.6, 16], [400, 300, 1]]}
    assert by_hand([path], Cursor(0, 0), "Win32", VIEW) == [path]


def test_a_click_names_its_button():
    random.seed(12)
    commands = [argv for _, argv in steps_by_hand([{"type": "click", "x": 30, "y": 30, "button": 3}]) if argv]
    assert commands[-2:] == [["mousedown", "3"], ["mouseup", "3"]]


def test_a_hold_presses_where_it_reached_and_drifts_for_its_time():
    random.seed(14)
    events = steps_by_hand([{"type": "hold", "x": 300, "y": 200, "ms": 2000}])
    down = next(index for index, (_, argv) in enumerate(events) if argv and argv[0] == "mousedown")
    up = next(index for index, (_, argv) in enumerate(events) if argv and argv[0] == "mouseup")
    reach, held = moves_of(events[:down]), moves_of(events[down:up])
    assert len(reach) > 10 and math.dist(reach[-1][1:], (300, 200)) <= 1
    assert len(held) > 5 and all(math.dist(move[1:], (300, 200)) <= 4 for move in held)
    assert 2.0 <= events[up][0] - events[down][0] <= 2.2


def test_a_drag_presses_at_its_start_and_lets_go_at_its_end():
    random.seed(16)
    events = steps_by_hand([{"type": "drag", "x": 100, "y": 200, "x2": 400, "y2": 210}])
    down = next(index for index, (_, argv) in enumerate(events) if argv and argv[0] == "mousedown")
    up = next(index for index, (_, argv) in enumerate(events) if argv and argv[0] == "mouseup")
    assert math.dist(moves_of(events[:down])[-1][1:], (100, 200)) <= 1
    dragged = moves_of(events[down:up])
    assert len(dragged) >= 28 and math.dist(dragged[-1][1:], (400, 210)) <= 3


@pytest.mark.parametrize("action", [
    {"type": "move", "x": 1}, {"type": "click", "x": 1, "y": "2"}, {"type": "hold", "x": 1, "y": 2},
    {"type": "hold", "x": 1, "y": 2, "ms": -5}, {"type": "drag", "x": 1, "y": 2, "x2": 3},
    {"type": "move", "x": 1, "y": 2, "steady": "yes"}, {"type": "path", "points": [[1, 2]]},
    {"type": "path", "points": "[[1, 2, 3]]"}, {"type": "path"},
    {"type": "wheel", "clicks": "3"}, {"type": "wheel", "clicks": 2.5}, {"type": "wheel", "clicks": -1},
    {"type": "wheel", "clicks": 0}, {"type": "wheel", "clicks": True}, {"type": "wheel", "direction": "left"},
    {"type": "type", "text": 5}, {"type": "type"}, {"type": "type", "text": "a", "delay_ms": 0},
    {"type": "type", "text": "a", "delay_ms": "fast"}, {"type": "key", "keys": 5}, {"type": "key", "keys": ""},
    {"type": "click", "button": 0}, {"type": "click", "button": 4}, {"type": "down", "button": "1"},
    {"type": "up", "button": 1.0}, {"type": "sleep", "ms": "1"}, {"type": "sleep"},
])
def test_an_action_missing_what_it_needs_is_refused(action):
    with pytest.raises(InputError):
        check_actions([action])


def test_a_click_without_a_point_clicks_where_the_pointer_is():
    steps = xdotool_steps({"type": "click", "button": 3}, (0, 0))
    assert [argv for _, argv in steps] == [["mousedown", "3"], ["mouseup", "3"]]


def test_down_and_up_press_and_release():
    assert xdotool_steps({"type": "down"}, (0, 0)) == [(0.0, ["mousedown", "1"])]
    assert xdotool_steps({"type": "up", "button": 2}, (0, 0)) == [(0.0, ["mouseup", "2"])]


def test_button_holds_spread_over_60_to_140_ms():
    random.seed(1)
    holds = [xdotool_steps({"type": "click"}, (0, 0))[1][0] for _ in range(400)]
    assert min(holds) >= 0.06 and max(holds) <= 0.14
    assert max(holds) - min(holds) > 0.06


def test_typing_holds_each_key_and_shift_around_the_shifted_one():
    steps = xdotool_steps({"type": "type", "text": "-A\n"}, (0, 0))
    assert sorted(argv for _, argv in steps) == sorted([
        ["keydown", "--", "0x2d"], ["keyup", "--", "0x2d"],
        ["keydown", "--", "Shift_L"], ["keyup", "--", "Shift_L"],
        ["keydown", "--", "0x61"], ["keyup", "--", "0x61"],
        ["keydown", "--", "Return"], ["keyup", "--", "Return"],
    ])
    times = {tuple(argv): when for when, argv in timeline(steps)}
    assert times[("keydown", "--", "Shift_L")] < times[("keydown", "--", "0x61")]
    assert times[("keydown", "--", "0x61")] < times[("keyup", "--", "Shift_L")] < times[("keydown", "--", "Return")]
    for key in ("0x2d", "0x61", "Return"):
        held = times[("keyup", "--", key)] - times[("keydown", "--", key)]
        assert KEY_HOLD_SECONDS[0] <= held <= KEY_HOLD_SECONDS[1]


LIMITS = Limits(width=1280, height=720, margin=400, hold_ms=30000, seconds=60, wheel_clicks=200, path_points=5000,
                text_characters=2000)


@pytest.mark.parametrize("action", [
    {"type": "hold", "x": 10, "y": 10, "ms": 30001},
    {"type": "click", "x": 1281 + 400, "y": 10}, {"type": "move", "x": 10, "y": -401},
    {"type": "drag", "x": 10, "y": 10, "x2": 1e9, "y2": 10},
    {"type": "path", "points": [[10, 10, 0], [10, 720 + 401, 8]]},
    {"type": "wheel", "clicks": 201}, {"type": "wheel", "clicks": 10 ** 9},
    {"type": "path", "points": [[1, 1, 1]] * 5001}, {"type": "type", "text": "a" * 2001},
])
def test_a_point_far_off_the_page_or_a_hold_too_long_is_refused(action):
    """Refused before a single step is built: a million wheel notches would be two million
    steps in the event loop, a billion would exhaust its memory."""
    with pytest.raises(InputError):
        check_limits([action], LIMITS)


def test_points_within_the_margin_and_a_long_hold_pass():
    check_limits([{"type": "click", "x": -399, "y": 1119}, {"type": "hold", "x": 1, "y": 1, "ms": 30000},
                  {"type": "path", "points": [[1680, -400, 0]] * 5000}, {"type": "wheel", "clicks": 200},
                  {"type": "wheel"}, {"type": "type", "text": "a" * 2000}], LIMITS)


def test_typing_with_no_pace_named_takes_the_typists():
    random.seed(18)
    for _ in range(40):
        downs = [when for when, argv in timeline(xdotool_steps({"type": "type", "text": "ab"}, ORIGIN))
                 if argv[0] == "keydown"]
        # Log-normal around the pace (sigma 0.35): far outside 95-160 ms only rarely.
        assert 0.035 <= downs[1] - downs[0] <= 0.5


def test_typing_off_the_keymap_uses_xdotool_type():
    assert xdotool_steps({"type": "type", "text": "ñ", "delay_ms": 0}, (0, 0)) == [(0.0, ["type", "--", "ñ"])]


def test_a_key_held_down_is_not_pressed_again_until_released():
    random.seed(3)
    for _ in range(50):
        events = timeline(typing("Hello, little loop", 0.035))
        down: dict[str, float] = {}
        for when, argv in events:
            if argv[0] == "keydown":
                assert argv[2] not in down, f"{argv[2]} pressed while down"
                down[argv[2]] = when
            elif argv[0] == "keyup":
                down.pop(argv[2])


def test_shift_is_held_across_a_run_of_shifted_keys():
    steps = typing("ABC", 0.09)
    assert [argv for _, argv in steps].count(["keydown", "--", "Shift_L"]) == 1


def test_typing_gaps_follow_the_typists_pace():
    """Down-to-down gaps are log-normal around delay_ms (sigma 0.35), at least 35 ms."""
    random.seed(7)
    gaps = []
    for _ in range(60):
        downs = [when for when, argv in timeline(typing("abcdefghij", 0.09)) if argv[0] == "keydown"]
        gaps += [later - earlier for earlier, later in zip(downs, downs[1:])]
    assert min(gaps) >= 0.035
    assert 0.08 <= statistics.median(gaps) <= 0.10
    assert statistics.stdev(gaps) > 0.02


def test_fluent_typing_overlaps_keys():
    """Measured on a person typing in Chrome: 27 of 28 keys pressed while another was still down."""
    random.seed(11)
    events = timeline(typing("the quick brown fox jumps over", 0.06))
    held, overlapped = set(), 0
    for _, argv in events:
        if argv[0] == "keydown":
            overlapped += bool(held)
            held.add(argv[2])
        elif argv[0] == "keyup":
            held.discard(argv[2])
    assert overlapped > 10


def test_a_key_combination_is_held():
    steps = xdotool_steps({"type": "key", "keys": "ctrl+0"}, (0, 0))
    assert [argv for _, argv in steps] == [["keydown", "--", "ctrl+0"], ["keyup", "--", "ctrl+0"]]
    assert KEY_HOLD_SECONDS[0] <= steps[1][0] <= KEY_HOLD_SECONDS[1]


def test_wheel_notches_come_in_uneven_flicks():
    random.seed(5)
    steps = wheel_notches("5", 30)
    downs = [delay for delay, argv in steps if argv[0] == "mousedown"]
    assert len(downs) == 30 and downs[0] == 0.0
    within = [gap for gap in downs[1:] if gap <= 0.14]
    between = [gap for gap in downs[1:] if gap > 0.14]
    assert within and between, "flicks of notches, and pauses between flicks"
    assert all(0.012 <= gap <= 0.14 for gap in within) and all(0.12 <= gap <= 0.32 for gap in between)
    assert statistics.stdev(within) / statistics.mean(within) > 0.2, "no metronome"
    assert all(0.001 <= delay <= 0.004 for delay, argv in steps if argv[0] == "mouseup")


def test_wheel_direction_picks_the_button():
    assert {argv[1] for _, argv in xdotool_steps({"type": "wheel", "direction": "up", "clicks": 3}, (0, 0))} == {"4"}
    assert {argv[1] for _, argv in xdotool_steps({"type": "wheel"}, (0, 0))} == {"5"}


def test_sleep_is_a_pause():
    assert xdotool_steps({"type": "sleep", "ms": 250}, (0, 0)) == [(0.25, [])]


def test_an_unknown_action_fails():
    with pytest.raises(InputError):
        xdotool_steps({"type": "teleport"}, (0, 0))
    with pytest.raises(InputError, match="by_hand"):
        xdotool_steps({"type": "move", "x": 1, "y": 1}, (0, 0))
    with pytest.raises(InputError):
        check_actions([{"type": "move", "x": 1, "y": 1}, {"type": "teleport"}])
    assert check_actions([]) == []


def test_the_steps_become_one_script():
    assert script([(0.0, ["mousemove", "1", "2"]), (0.0123, ["mousedown", "1"]), (0.5, [])]) == (
        "mousemove 1 2\nsleep 0.0123\nmousedown 1\nsleep 0.5000\n")
    assert script([]) == ""
    with pytest.raises(InputError):
        script([(0.0, ["type", "--", "a b"])])


@pytest.fixture
def slow_xdotool(tmp_path, monkeypatch):
    """An xdotool that keeps each script it is given and hangs on one that sleeps, as one
    driving a display for hours would; the others (the release) finish at once."""
    tool = tmp_path / "xdotool"
    tool.write_text("#!/bin/sh\nhere=$(dirname \"$0\")\nn=$(ls \"$here\" | grep -c '^script')\n"
                    "cat > \"$here/script$n\"\necho $$ > \"$here/pid$n\"\n"
                    "if grep -q '^sleep' \"$here/script$n\"; then exec sleep 30; fi\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    return tmp_path


PRESSES = [(0.0, ["mousemove", "1", "1"]), (0.0, ["mousedown", "1"]), (0.0, ["keydown", "--", "Shift_L"]),
           (0.0, ["keydown", "--", "0x61"]), (5.0, []), (0.0, ["mouseup", "1"]), (0.0, ["keyup", "--", "0x61"])]


def released(folder):
    return (folder / "script1").read_text().splitlines()


async def test_an_xdotool_run_past_its_time_is_stopped_and_lets_go_of_what_it_pressed(slow_xdotool):
    with pytest.raises(RuntimeError, match="stopped"):
        await run_script(PRESSES, ":99", seconds=0.5)
    with pytest.raises(ProcessLookupError):
        os.kill(int((slow_xdotool / "pid0").read_text()), 0)
    # Whatever the cut-off script pressed is let go, so the next request starts with
    # nothing held; what it never pressed is left alone.
    assert sorted(released(slow_xdotool)) == ["keyup -- 0x61", "keyup -- Shift_L", "mouseup 1"]


async def test_a_cancelled_request_stops_xdotool_and_lets_go_of_what_it_pressed(slow_xdotool):
    running = asyncio.create_task(run_script(PRESSES, ":99", seconds=30))
    await asyncio.sleep(0.5)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert sorted(released(slow_xdotool)) == ["keyup -- 0x61", "keyup -- Shift_L", "mouseup 1"]


def test_the_pointer_is_answered_in_viewport_css_pixels():
    assert pointer_from_shell("X=1300\nY=844\nSCREEN=0\nWINDOW=123\n", (0, 244), 2.0) == [650.0, 300.0]


class TestViewportOrigin:
    def test_maximized(self):
        bounds = {"left": 0, "top": 0, "width": 1920, "height": 1080, "windowState": "maximized"}
        assert geometry.viewport_origin(bounds, 1920, 907) == (0, 173)

    def test_retina(self):
        bounds = {"left": 64, "top": 102, "width": 1224, "height": 684, "windowState": "normal"}
        assert geometry.viewport_origin(bounds, 2432, 1118, device_scale_factor=2) == (136, 446)

    def test_a_normal_window_has_a_4_pixel_frame(self):
        bounds = {"left": 300, "top": 120, "width": 1200, "height": 800, "windowState": "normal"}
        assert geometry.viewport_origin(bounds, 1192, 623) == (304, 293)

    def test_a_popup_with_no_side_frame(self):
        # Stripe's Link popup: the window manager's title bar, no frame at the sides.
        bounds = {"left": 71, "top": 65, "width": 1369, "height": 738, "windowState": "normal"}
        assert geometry.viewport_origin(bounds, 2738, 1406, device_scale_factor=2) == (142, 200)

    def test_a_pane_beside_the_page_is_refused(self):
        bounds = {"left": 0, "top": 0, "width": 1440, "height": 900, "windowState": "maximized"}
        with pytest.raises(geometry.GeometryError):
            geometry.viewport_origin(bounds, 1040, 700)

    def test_page_zoom_and_the_device_scale_factor_together(self):
        bounds = {"left": 0, "top": 33, "width": 1440, "height": 867, "windowState": "maximized"}
        metrics = {"visualViewport": {"clientWidth": 2880, "clientHeight": 1576, "scale": 1, "zoom": 1.25},
                   "cssVisualViewport": {"clientWidth": 1152}}
        found = geometry.viewport(bounds, metrics, 1152)
        # 2.5 CSS to X11 pixels at DPR 2 and 125 % page zoom; the viewport sits flush with the window bottom.
        assert found.zoom == 2.5 and found.origin == (0, (33 + 867) * 2 - 1576)

    def test_pinch_zoom_is_refused(self):
        metrics = {"visualViewport": {"clientWidth": 1920, "clientHeight": 900, "scale": 2},
                   "cssVisualViewport": {"clientWidth": 960}}
        with pytest.raises(geometry.GeometryError, match="pinch"):
            geometry.viewport({"left": 0, "top": 0, "width": 1920, "height": 1080}, metrics, 1920)
