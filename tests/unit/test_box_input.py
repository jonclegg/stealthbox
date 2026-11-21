"""Native input: actions to xdotool steps, and the timing that keeps them human."""

from __future__ import annotations

import random
import statistics

import pytest

from stealthbox.box import geometry
from stealthbox.box.input import (
    BUTTON_HOLD_SECONDS, KEY_HOLD_SECONDS, InputError, check_actions, pointer_from_shell, script, typing,
    wheel_notches, xdotool_steps,
)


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
    assert xdotool_steps({"type": "move", "x": 100, "y": 40}, (217, 287), zoom=1.5) == [(0.0, ["mousemove", "367", "347"])]


def test_a_click_moves_first_and_holds_the_button():
    steps = xdotool_steps({"type": "click", "x": 5, "y": 6}, (0, 173))
    assert [argv for _, argv in steps] == [["mousemove", "5", "179"], ["mousedown", "1"], ["mouseup", "1"]]
    assert steps[1][0] == 0.0
    assert BUTTON_HOLD_SECONDS[0] <= steps[2][0] <= BUTTON_HOLD_SECONDS[1]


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
    with pytest.raises(InputError):
        check_actions([{"type": "move", "x": 1, "y": 1}, {"type": "teleport"}])
    assert check_actions([]) == []


def test_the_steps_become_one_script():
    assert script([(0.0, ["mousemove", "1", "2"]), (0.0123, ["mousedown", "1"]), (0.5, [])]) == (
        "mousemove 1 2\nsleep 0.0123\nmousedown 1\nsleep 0.5000\n")
    assert script([]) == ""
    with pytest.raises(InputError):
        script([(0.0, ["type", "--", "a b"])])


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
