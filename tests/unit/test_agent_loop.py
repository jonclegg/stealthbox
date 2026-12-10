"""Loop guard helpers that need no browser."""

from __future__ import annotations

from types import SimpleNamespace

from stealthbox.agent.actions import Decision, REPLY
from stealthbox.agent.loop import (
    MAX_VISUAL_HANDOFF_REFUSALS, MIN_VISUAL_ATTEMPTS_BEFORE_HANDOFF, _refuse_early_visual_handoff,
)
from stealthbox.agent.page import Scan
from stealthbox.agent.progress import Screen, Taken


def _run(
    blocks: list[str],
    has_password: bool = False,
    history: list[Taken] | None = None,
    visual_handoff_refusals: int = 0,
):
    return SimpleNamespace(
        scan=Scan(blocks=blocks, hints=[], has_password=has_password),
        history=history or [],
        visual_handoff_refusals=visual_handoff_refusals,
    )


def _attempt(url: str, action: str = "drag", number: int = 1, blocks: list[str] | None = None) -> Taken:
    return Taken(
        number=number,
        url=url,
        screen=Screen(False, False),
        action=action,
        blocks=["visual_verification"] if blocks is None else blocks,
    )


def test_refuses_premature_needs_user_handoff_on_visual_puzzle():
    url = "https://a.example/verify"
    closeup = (b"\xff\xd8crop", (400, 200, 760, 520))
    needs_user = Decision(action=REPLY, status="needs_user", text="Please solve the puzzle")

    assert _refuse_early_visual_handoff(_run(["visual_verification"]), url, closeup, needs_user)
    few = [_attempt(url, "drag", i) for i in range(1, MIN_VISUAL_ATTEMPTS_BEFORE_HANDOFF)]
    assert _refuse_early_visual_handoff(_run(["visual_verification"], history=few), url, closeup, needs_user)
    # Normal browsing clicks made before the visual puzzle appeared do not count as puzzle attempts.
    prior_browsing = [_attempt(url, "click", i, blocks=[]) for i in range(1, 10)]
    assert _refuse_early_visual_handoff(_run(["visual_verification"], history=prior_browsing), url, closeup, needs_user)


def test_allows_handoff_after_enough_attempts_refusal_cap_password_or_non_visual_block():
    url = "https://a.example/verify?token=2"
    closeup = (b"\xff\xd8crop", (400, 200, 760, 520))
    needs_user = Decision(action=REPLY, status="needs_user", text="Please solve")

    # Attempts across refreshed query tokens on the same site count toward the threshold.
    enough = [_attempt("https://a.example/verify?token=1", "click", i) for i in range(1, MIN_VISUAL_ATTEMPTS_BEFORE_HANDOFF + 1)]
    assert not _refuse_early_visual_handoff(_run(["visual_verification"], history=enough), url, closeup, needs_user)
    assert not _refuse_early_visual_handoff(
        _run(["visual_verification"], visual_handoff_refusals=MAX_VISUAL_HANDOFF_REFUSALS), url, closeup, needs_user
    )
    assert not _refuse_early_visual_handoff(_run(["visual_verification"]), url, None, needs_user)
    assert not _refuse_early_visual_handoff(_run(["visual_verification"], has_password=True), url, closeup, needs_user)
    for blocks in (["access_denied"], ["interstitial"], ["press_and_hold"]):
        assert not _refuse_early_visual_handoff(_run(blocks), url, closeup, needs_user)
    assert not _refuse_early_visual_handoff(
        _run(["visual_verification"]), url, closeup, Decision(action=REPLY, status="done", text="ok")
    )
