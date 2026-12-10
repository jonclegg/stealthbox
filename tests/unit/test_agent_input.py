"""Human input timelines: the shapes a person's hand makes, checked over many samples."""

from __future__ import annotations

import math
import random
import statistics

import pytest

from stealthbox.agent import input as human
from stealthbox.agent.types import Cursor

SAMPLES = 300
START = Cursor(100.0, 100.0)
VIEW = (1280.0, 720.0)


@pytest.fixture(autouse=True)
def seeded():
    random.seed(20261120)


def points_of(actions):
    return [point for action in actions if action["type"] == "path" for point in action["points"]]


def test_the_pointer_reports_at_a_mouse_rate_for_the_platform():
    for platform, rate in (("MacIntel", 16.7), ("Linux x86_64", 8.0), ("Win32", 8.0)):
        gaps = [ms for _x, _y, ms in human.stroke(0, 0, 500, 300, 400, 0.1, human.poll_ms(platform))[:-1]]
        assert all(abs(gap - rate) <= 0.2 for gap in gaps), platform


def test_a_reach_starts_where_the_pointer_is_and_ends_on_the_target():
    for _ in range(SAMPLES):
        points = points_of(human.move(START, 700, 400, "Linux x86_64"))
        assert math.dist(points[0][:2], (100, 100)) < 40
        assert points[-1][:2] == pytest.approx([700, 400], abs=1e-6)


def test_the_first_stroke_lands_short_and_beside_then_corrections_follow():
    counts = []
    for _ in range(SAMPLES):
        actions = human.move(START, 900, 100, "Linux x86_64")
        points = points_of(actions)
        # Corrections show as a near stop (drift points 40-160 ms apart) before each.
        counts.append(sum(1 for _x, _y, ms in points if ms >= 30))
    shares = [counts.count(number) / SAMPLES for number in range(4)]
    weights = [weight / sum(human.CORRECTION_WEIGHTS) for weight in human.CORRECTION_WEIGHTS]
    assert all(abs(share - weight) < 0.1 for share, weight in zip(shares, weights)), shares


def test_a_short_reach_has_no_corrections():
    for _ in range(SAMPLES):
        points = points_of(human.move(START, 120, 110, "Linux x86_64"))
        assert all(ms < 30 for _x, _y, ms in points)


def test_a_reach_takes_a_persons_time():
    distance = math.dist((100, 100), (900, 500))
    for _ in range(SAMPLES):
        total = sum(ms for _x, _y, ms in points_of(human.move(START, 900, 500, "Linux x86_64")))
        assert 120 + 0.3 * distance <= total <= 200 + 0.5 * distance + 3 * (150 + 2 * distance + 110) + 10


def test_a_stroke_is_fastest_early_and_slows_onto_its_end():
    peaks = []
    for _ in range(SAMPLES):
        points = human.stroke(0, 0, 1000, 0, 600, 0.0, 8.0)
        speeds = [abs(b[0] - a[0]) for a, b in zip(points, points[1:])]
        peaks.append(speeds.index(max(speeds)) / len(speeds))
    assert 0.08 <= statistics.median(peaks) <= 0.35


def test_a_steady_stroke_stays_near_the_straight_line():
    for _ in range(SAMPLES):
        points = points_of(human.move(START, 600, 100, "Linux x86_64", steady_hand=True))
        assert max(abs(y - 100) for _x, y, _ms in points) <= 0.03 * 500 + 1
        assert all(ms < 30 for _x, _y, ms in points)


def test_a_click_waits_a_moment_on_the_target_then_clicks():
    for _ in range(SAMPLES):
        actions = human.click(START, 300, 200, "MacIntel")
        assert [action["type"] for action in actions] == ["path", "sleep", "click"]
        assert 80 <= actions[1]["ms"] <= 220


def test_a_held_mouse_drifts_within_its_reach_for_the_hold():
    for _ in range(SAMPLES):
        actions = human.hold(START, 300, 200, 8000, "Linux x86_64", VIEW)[-5:]
        assert [action["type"] for action in actions] == ["path", "sleep", "down", "path", "up"]
        assert actions[0]["points"][-1][:2] == [300, 200]
        assert 150 <= actions[1]["ms"] <= 300
        drift = actions[3]["points"]
        assert sum(ms for _x, _y, ms in drift) == 8000
        assert all(abs(x - 300) <= 2.5 and abs(y - 200) <= 2.5 for x, y, _ms in drift)
        assert len({(x, y) for x, y, _ms in drift}) > 10, "a held mouse is never still"


def test_a_hold_wanders_over_the_page_for_a_few_seconds_first():
    for _ in range(SAMPLES):
        actions = human.hold(START, 300, 200, 8000, "Linux x86_64", VIEW)
        looking = actions[:-5]
        assert [action["type"] for action in looking] == ["path", "sleep"] * (len(looking) // 2)
        assert 4 <= len(looking) // 2 <= 6
        assert all(300 <= action["ms"] <= 850 for action in looking if action["type"] == "sleep")
        ends = [action["points"][-1] for action in looking if action["type"] == "path"]
        assert all(abs(x - 300) <= 200 and abs(y - 200) <= 150 for x, y, _ms in ends)
        seconds = sum(action["ms"] for action in looking if action["type"] == "sleep") / 1000 + sum(
            ms for action in looking if action["type"] == "path" for _x, _y, ms in action["points"]) / 1000
        assert 1.5 <= seconds <= 14


def test_a_hold_near_the_page_edge_looks_over_the_page_not_past_or_onto_its_edge():
    for x, y in ((1270, 710), (5, 5), (640, 700)):
        for _ in range(SAMPLES):
            looking = human.hold(START, x, y, 8000, "Linux x86_64", VIEW)[:-5]
            ends = [action["points"][-1] for action in looking if action["type"] == "path"]
            assert all(12 <= px <= 1268 and 12 <= py <= 708 for px, py, _ms in ends)


def test_a_drag_eases_overshoots_and_settles():
    for platform, rate in (("MacIntel", 16.7), ("Linux x86_64", 8.0)):
        for _ in range(SAMPLES):
            actions = human.drag(START, 50, 300, 350, 300, platform)
            assert [action["type"] for action in actions] == ["path", "sleep", "down", "sleep", "path", "sleep", "up"]
            assert 120 <= actions[1]["ms"] <= 250 and 50 <= actions[3]["ms"] <= 140 and 60 <= actions[5]["ms"] <= 150
            points = actions[4]["points"]
            assert points[-1][:2] == pytest.approx([350, 300], abs=1e-6)
            assert 353.0 <= max(px for px, _py, _ms in points) <= 359.5
            total_ms = sum(ms for _x, _y, ms in points)
            assert 500 <= total_ms <= 1600
            # Nearly all intervals match the platform's mouse poll rate (the last point of each stroke takes the remainder).
            on_rate = sum(1 for _x, _y, ms in points if abs(ms - rate) <= 0.25)
            assert on_rate >= len(points) - 2


def test_typing_is_one_action_at_a_typists_pace():
    delays = set()
    for _ in range(SAMPLES):
        [action] = human.typing("kettle")
        assert action["type"] == "type" and action["text"] == "kettle"
        delays.add(action["delay_ms"])
    assert min(delays) >= 95 and max(delays) <= 160 and len(delays) > 30


@pytest.mark.parametrize(("name", "keys"), [("Enter", "Return"), ("Backspace", "BackSpace"), ("ArrowDown", "Down"),
                                            ("PageUp", "Prior"), ("Escape", "Escape"), ("Control+a", "ctrl+a"),
                                            ("Control+Shift+Tab", "ctrl+shift+Tab"), ("Control+0", "ctrl+0")])
def test_key_names_become_the_boxs_keysyms(name, keys):
    assert human.key(name) == [{"type": "key", "keys": keys}]


@pytest.mark.parametrize(("platform", "amount", "direction", "clicks"), [
    ("MacIntel", 600, "down", 15), ("Win32", 600, "down", 6), ("Linux x86_64", 600, "down", 5),
    ("Linux x86_64", -240, "up", 2), ("Linux x86_64", 10, "down", 1)])
def test_a_wheel_turn_is_the_platforms_notches(platform, amount, direction, clicks):
    assert human.wheel(amount, platform) == [{"type": "wheel", "direction": direction, "clicks": clicks}]


def test_a_box_is_clicked_in_its_middle_not_its_centre():
    box = {"x": 100, "y": 50, "width": 200, "height": 40}
    points = [human.point_in_box(box) for _ in range(SAMPLES)]
    assert all(160 <= x <= 240 and 64 <= y <= 76 for x, y in points)
    assert len({round(x) for x, _y in points}) > 20


def test_pauses_scale():
    assert human.pause_seconds(human.WAIT, 0) == 0
    assert all(1.0 <= human.pause_seconds(human.WAIT, 1) <= 1.8 for _ in range(SAMPLES))
