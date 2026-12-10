"""Whether a run is getting anywhere: screens, circles, repeats, waits, escalation."""

from __future__ import annotations

import io

import pytest
from PIL import Image, ImageDraw

from stealthbox.agent.progress import (
    Screen, Screens, Taken, escalates, repeats, still_waits, stuck, without_progress,
)

CHANGED = Screen(False, False)
SAME = Screen(True, True)
BACK = Screen(False, True)          # as the one before the previous: A, B, A


def jpeg(colour=(255, 255, 255), clock: str | None = None, size=(320, 200)) -> bytes:
    image = Image.new("RGB", size, colour)
    if clock:
        ImageDraw.Draw(image).text((10, 10), clock, fill=(0, 0, 0))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=85)
    return out.getvalue()


def taken(action="click", x=100, y=100, url="https://a.example/", screen=CHANGED, text=None, target=None,
          escalated=False, number=1):
    return Taken(number=number, url=url, screen=screen, action=action, x=x, y=y, text=text, target=target,
                 escalated=escalated)


def test_a_screen_is_compared_with_the_two_before_it():
    screens = Screens()
    white, grey = jpeg(), jpeg((128, 128, 128))
    assert screens.record(white) == Screen(False, False)
    assert screens.record(white) == Screen(True, True)
    assert screens.record(grey) == Screen(False, False)
    assert screens.record(white) == Screen(False, True)          # A, B, A
    assert screens.record(grey) == Screen(False, True)           # A, B, A, B


def test_a_video_clock_moving_counts_as_a_change_but_jpeg_noise_does_not():
    screens = Screens()
    screens.record(jpeg(clock="0:58"))
    assert screens.record(jpeg(clock="0:59")) == Screen(False, False)
    assert screens.record(jpeg(clock="0:59")) == Screen(True, True)
    assert screens.record(jpeg((250, 250, 250), clock="0:59")) == Screen(True, True)   # within 40 levels


def test_a_screen_of_another_size_is_a_change():
    screens = Screens()
    screens.record(jpeg())
    assert screens.record(jpeg(size=(321, 200))) == Screen(False, False)


def test_steps_without_progress_count_back_from_the_current_screen():
    assert without_progress([], CHANGED) == 0
    assert without_progress([taken(screen=CHANGED)], SAME) == 1
    assert without_progress([taken(screen=CHANGED), taken(screen=SAME), taken(screen=BACK)], SAME) == 3
    assert without_progress([taken(screen=SAME), taken(screen=CHANGED)], SAME) == 1
    assert without_progress([taken(screen=SAME)], CHANGED) == 0


def test_still_waits_count_waits_that_left_the_screen_as_it_was():
    history = [taken("click"), taken("wait", screen=CHANGED), taken("wait", screen=SAME), taken("wait", screen=SAME)]
    # Each wait is judged by the screen after it: the next step's, or the current one.
    assert still_waits(history, SAME) == 3
    assert still_waits(history, CHANGED) == 0
    assert still_waits(history[:2] + [taken("wait", screen=CHANGED)], SAME) == 1
    assert still_waits([taken("wait"), taken("wait", screen=SAME)], SAME) == 2
    assert still_waits([taken("click", screen=SAME)], SAME) == 0
    # A video's clock moving is a change: waiting it out is right.
    assert still_waits([taken("wait"), taken("wait", screen=CHANGED)], CHANGED) == 0


def test_three_identical_actions_on_one_page_are_circles():
    assert stuck([taken(), taken(), taken()])
    assert not stuck([taken(), taken()])
    assert not stuck([taken(), taken(), taken(x=200)])
    assert not stuck([taken(), taken(url="https://a.example/2"), taken()])
    assert stuck([taken(x=100), taken(x=105), taken(x=95)])             # one 20 px spot
    assert stuck([taken(x=10, target="input#q"), taken(x=300, target="input#q"), taken(x=600, target="input#q")])


@pytest.mark.parametrize("action", ["wait", "hold"])
def test_waiting_or_holding_is_not_circles(action):
    assert not stuck([taken(action), taken(action), taken(action)])


def test_six_steps_of_two_actions_on_one_page_are_circles():
    two = [taken("press", x=None, y=None, text="Escape"), taken("click")] * 3
    assert stuck(two)
    assert not stuck(two[:5])
    three = two[:4] + [taken("read", x=None, y=None), taken("click")]
    assert not stuck(three)
    assert not stuck(two[:5] + [taken("wait")])
    assert not stuck(two[:5] + [taken("save_images")])


def test_the_same_action_at_the_same_place_three_times_repeats():
    history = [taken(), taken(x=108)]
    assert repeats(history, taken(x=96))
    assert not repeats(history, taken(x=120))
    assert not repeats(history, taken(text="other"))
    assert not repeats(history, taken(url="https://a.example/2"))
    assert not repeats([taken()], taken())


def test_repeats_go_by_the_target_when_it_is_known():
    history = [taken(x=10, target="div#composer 0,0 600x100"), taken(x=300, target="div#composer 0,0 600x100")]
    assert repeats(history, taken(x=590, target="div#composer 0,0 600x100"))
    assert not repeats(history, taken(x=12, target="button#send 0,0 40x40"))


@pytest.mark.parametrize("action", ["wait", "read", "scroll", None])
def test_waiting_reading_scrolling_or_no_action_never_repeats(action):
    assert not repeats([taken(action), taken(action)], taken(action))


def test_a_stuck_step_escalates_one_at_a_time_up_to_the_limit():
    circling = [taken(), taken(), taken()]
    assert escalates(circling, still=0, still_limit=3, escalations=0, escalation_limit=8)
    assert not escalates(circling[:1], still=0, still_limit=3, escalations=0, escalation_limit=8)
    assert not escalates(circling[:2] + [taken(escalated=True)], still=0, still_limit=3, escalations=1,
                         escalation_limit=8)
    assert not escalates(circling, still=0, still_limit=3, escalations=8, escalation_limit=8)


def test_a_screen_still_through_twice_the_wait_limit_escalates():
    history = [taken("wait")]
    assert escalates(history, still=6, still_limit=3, escalations=0, escalation_limit=8)
    assert not escalates(history, still=5, still_limit=3, escalations=0, escalation_limit=8)


def test_a_persistent_bot_check_escalates_consecutively_up_to_the_limit():
    blocked = [Taken(number=i, url="https://a.example/captcha", screen=Screen(False, False),
                     action="click", x=100 + i * 30, y=200, blocks=["captcha"])
               for i in range(1, 5)]
    assert not escalates(blocked[:3], still=0, still_limit=3, escalations=0, escalation_limit=8,
                         current_url="https://a.example/captcha", current_blocks=["captcha"])
    assert escalates(blocked, still=0, still_limit=3, escalations=0, escalation_limit=8,
                     current_url="https://a.example/captcha", current_blocks=["captcha"])
    # Consecutive steps stay escalated while the same check remains up, until the cap is hit.
    blocked[-1].escalated = True
    assert escalates(blocked, still=0, still_limit=3, escalations=1, escalation_limit=8,
                     current_url="https://a.example/captcha", current_blocks=["captcha"])
    assert not escalates(blocked, still=0, still_limit=3, escalations=8, escalation_limit=8,
                         current_url="https://a.example/captcha", current_blocks=["captcha"])
    assert not escalates(blocked, still=0, still_limit=3, escalations=1, escalation_limit=8,
                         current_url="https://a.example/captcha", current_blocks=[])
    # Non-interactive hard bans and pure-wait histories do not trigger consecutive escalation.
    assert not escalates(blocked, still=0, still_limit=3, escalations=0, escalation_limit=8,
                         current_url="https://a.example/captcha", current_blocks=["access_denied"])
    waits = [Taken(number=i, url="https://a.example/captcha", screen=Screen(False, False),
                   action="wait", blocks=["captcha"])
             for i in range(1, 5)]
    assert not escalates(waits, still=0, still_limit=3, escalations=0, escalation_limit=8,
                         current_url="https://a.example/captcha", current_blocks=["captcha"])


def test_an_interactive_visual_challenge_escalates_immediately_up_to_the_limit():
    assert escalates([], still=0, still_limit=3, escalations=0, escalation_limit=12,
                     current_url="https://a.example/verify", current_blocks=["visual_verification"],
                     has_visual_challenge=True)
    # Consecutive steps stay escalated while the visual challenge is active, up to the cap.
    assert escalates([taken(escalated=True)], still=0, still_limit=3, escalations=11, escalation_limit=12,
                     current_url="https://a.example/verify", current_blocks=["visual_verification"],
                     has_visual_challenge=True)
    assert not escalates([taken(escalated=True)], still=0, still_limit=3, escalations=12, escalation_limit=12,
                         current_url="https://a.example/verify", current_blocks=["visual_verification"],
                         has_visual_challenge=True)
    # Non-blocked pages and non-interactive hard bans never escalate on visual-challenge alone.
    assert not escalates([], still=0, still_limit=3, escalations=0, escalation_limit=12,
                         current_url="https://a.example/home", current_blocks=[],
                         has_visual_challenge=True)
    assert not escalates([], still=0, still_limit=3, escalations=0, escalation_limit=12,
                         current_url="https://a.example/denied", current_blocks=["access_denied"],
                         has_visual_challenge=True)

