"""Loop guard helpers that need no browser."""

from __future__ import annotations

from types import SimpleNamespace

from stealthbox.agent.actions import Decision, REPLY
from stealthbox.agent.loop import MIN_VISUAL_ATTEMPTS_BEFORE_HANDOFF, _refuse_early_visual_handoff
from stealthbox.agent.page import Scan
from stealthbox.agent.progress import Screen, Taken


def _run(blocks: list[str], hints: list[dict] | None = None, history: list[Taken] | None = None):
    return SimpleNamespace(
        scan=Scan(blocks=blocks, hints=hints or []),
        history=history or [],
    )


def _attempt(url: str, action: str = "drag", number: int = 1) -> Taken:
    return Taken(number=number, url=url, screen=Screen(False, False), action=action, blocks=["visual_verification"])


def test_refuses_premature_needs_user_handoff_on_visual_puzzle():
    url = "https://a.example/verify"
    closeup = (b"\xff\xd8crop", (400, 200, 760, 520))
    needs_user = Decision(action=REPLY, status="needs_user", text="Please solve the puzzle")

    assert _refuse_early_visual_handoff(_run(["visual_verification"]), url, closeup, needs_user)
    few = [_attempt(url, "drag", i) for i in range(1, MIN_VISUAL_ATTEMPTS_BEFORE_HANDOFF)]
    assert _refuse_early_visual_handoff(_run(["visual_verification"], history=few), url, closeup, needs_user)


def test_allows_handoff_after_enough_attempts_or_when_password_or_no_closeup():
    url = "https://a.example/verify"
    closeup = (b"\xff\xd8crop", (400, 200, 760, 520))
    needs_user = Decision(action=REPLY, status="needs_user", text="Please solve")

    enough = [_attempt(url, "click", i) for i in range(1, MIN_VISUAL_ATTEMPTS_BEFORE_HANDOFF + 1)]
    assert not _refuse_early_visual_handoff(_run(["visual_verification"], history=enough), url, closeup, needs_user)
    assert not _refuse_early_visual_handoff(_run(["visual_verification"]), url, None, needs_user)
    assert not _refuse_early_visual_handoff(
        _run(["visual_verification"], hints=[{"type": "password", "tag": "input"}]), url, closeup, needs_user
    )
    assert not _refuse_early_visual_handoff(_run(["access_denied"]), url, closeup, needs_user)
    assert not _refuse_early_visual_handoff(
        _run(["visual_verification"]), url, closeup, Decision(action=REPLY, status="done", text="ok")
    )
