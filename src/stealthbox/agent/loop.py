"""Working one message: look, decide, act, until the model replies or a limit ends it.

Each step: repair the tab, wait out a check page that clears by itself, take a screenshot,
check the run is getting anywhere (before paying for a model call), scan the page, ask the
model (one message, no history), act, record the step.
"""

from __future__ import annotations

import dataclasses
import datetime
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import stealthbox_botcheck as botcheck
from patchright.sync_api import Error as PlaywrightError
from patchright.sync_api import Page

from stealthbox.agent import input, progress, prompt, signin
from stealthbox.agent.actions import BY_NAME, KEPT_ASIDE, PASSWORD_FIELD_REFUSED, REPLY, Decision, Run, check, outside
from stealthbox.agent.model import parse_answer
from stealthbox.agent.notebook import Notebook, note_site, reflect
from stealthbox.agent.page import (
    Scan, TabLost, Tabs, Watchdog, Watcher, cdp, challenge_closeup, deliver_events, facts, page_url, save_downloads,
    scan, screen_frames, script, site_of, target_id, zoom,
)
from stealthbox.agent.progress import Screens, Taken
from stealthbox.agent.types import (
    ASK_CALLER, ASK_USER, CANCELLED, DONE, FAILED, Controls, Model, ModelAccountError, ModelError, ModelRequest,
    Outcome, Screenshot, Step, Surface, SurfaceError,
)
from stealthbox.config import Config
from stealthbox.tasks.log import BROWSER, COST_CAP, MODEL, REPORTED, STEP_CAP, STUCK, StepsFile

logger = logging.getLogger("stealthbox.agent")

# How a reply's status ends the message.
ENDINGS = {"done": (DONE, None), "needs_user": (ASK_USER, None), "needs_input": (ASK_CALLER, None),
           "failed": (FAILED, REPORTED)}
# Waits before each retry of a screenshot that failed. A challenge mid-navigation destroys
# the page's context, and a press-and-hold overlay can navigate as it arms: one retry was
# not enough, the hold never ran and a beatable check was recorded as a failure. The first
# retry comes soon, for a navigation that ends quickly: a screenshot phase over 2 s was 9%
# of steps and half of all screenshot time (06.11.2026).
SCREENSHOT_RETRY_WAITS = (0.8, 2.5, 4.0, 6.0, 8.0)
SCREENSHOT_RETRY_SPREAD = 1.5
PAUSED_POLL_SECONDS = 0.25
TAKEN_OVER = ("The user took over the browser for a while: the page may have changed, so look at it again "
              "before acting.")
REPEATED = (" (the same action at the same place as your last two steps, on the same page; it is not "
            "working, so do something different)")
THINKING_CHARACTERS = 4000
ERROR_CHARACTERS = 200
# The date the prompt gives: the browser's, whose timezone is the exit address's, not the box's.
TODAY = "%A %d %B %Y"
# Steps whose page navigated under a call: tried again, as a closed tab is replaced.
NAVIGATED = ("Execution context was destroyed", "navigat")
# Told on every step of a run in the caller's own page, in the caller's browser.
IN_CALLERS_PAGE = ("You are working in the caller's own page: the caller was driving this page itself, got stuck, "
                   "and handed it to you to get it unstuck. Do what the latest message asks, here, from where the "
                   "page is now: do not go to another page, open or close tabs, or redo what the caller already "
                   "did, unless the message asks. When it is done, reply; the caller carries on in this page from "
                   "where you leave it.")
PAGE_CLOSED = ("Your page was closed (or your browser closed) while Stealthbox worked in it, so this stopped there; "
               "no other page was used.")
PAGE_HUNG = ("Your page stopped answering for {seconds:g} s, so Stealthbox stopped here without closing it. The "
             "page is still open, though it may still be busy.")
DIALOG_ANSWERS = {"ok": "OK", "cancel": "Cancel"}


@dataclass
class Job:
    """Everything one message's work needs. The pool builds it, on the thread that owns the
    task's browser (Patchright's sync objects belong to one thread), and calls work(job)
    there."""

    task_id: str
    message: str                        # the message's text
    sender: str                         # who sent it: tasks.log CALLER or USER
    message_seq: int                    # its seq in the task's log; recorded on each step
    # The task's log entries before this message. Kinds message, question, result and note
    # are shown to the model with who said them; the rest are skipped.
    conversation: list[dict]
    remembered: list[str]               # what the model kept with `remember` on earlier messages
    page: Page                          # the tab to start in (Patchright, sync API)
    # The browser's downloads and dialogs, kept by whoever holds the browser across its runs
    # (a dialog between runs is left for the person; the agent dismisses it when it starts).
    watcher: Watcher
    surface: Surface
    model: Model
    config: Config
    controls: Controls                  # set from other threads; read between steps
    folder: Path                        # the task's folder: steps.jsonl, shots/, files/
    notebook: Notebook
    # Closes a tab by its CDP target id without Patchright (the browser's /json/close/<id>).
    # Called from the watchdog's thread while the job's thread is stuck in a hung call.
    close_tab: Callable[[str], None]
    on_step: Callable[[Step], None]     # each step, once it is on disk; called on the job's thread
    # The caller's own page (its CDP target id) that `page` is, in the caller's browser: a help
    # run works there to get the caller unstuck. None for the smoke test, in a browser of its own.
    callers_page: str | None = None
    # In the caller's page, what the watchdog does instead of closing it: stops the page's
    # running script, so a hung call returns.
    stop_scripts: Callable[[], None] | None = None
    # In the caller's page, called from the watchdog's thread when a call is still stuck after
    # the page's script was stopped: cuts the run's connection to the browser, so the call fails.
    cut_off: Callable[[], None] | None = None


def work(job: Job) -> Outcome:
    """Work the message until an outcome."""
    for name in ("shots", "files"):
        (job.folder / name).mkdir(mode=0o700, parents=True, exist_ok=True)
    job.watcher.watch(job.page.context)
    notices = [IN_CALLERS_PAGE] if job.callers_page is not None else []
    notices.extend(job.watcher.take_back(job.page, job.controls))
    watchdog = Watchdog(lambda target: _free_hung_tab(job, target), job.config.watchdog_seconds,
                        on_stuck=job.cut_off, grace=job.config.hung_call_grace_seconds)
    tabs = Tabs(job.page, watchdog, job.page if job.callers_page is not None else None)
    run = Run(job=job, page=job.page, watcher=job.watcher, watchdog=watchdog, tabs=tabs)
    try:
        outcome = _answer_open_dialogs(run, notices) or _steps(run, notices)
    finally:
        watchdog.stop()
        job.watcher.let_go()
    return _finish(run, outcome)


def _outcome(run: Run, kind: str, text: str, why: str | None = None) -> Outcome:
    url = run.history[-1].url if run.history else ""
    checked = sorted({site_of(taken.url) for taken in run.history if taken.blocks} - {""})
    return Outcome(kind=kind, text=text, why=why, files=tuple(run.files), cost_usd=run.cost_usd,
                   site=site_of(url) or None, remembered=tuple(run.memory), checked_sites=tuple(checked))


def _steps(run: Run, notices: list[str]) -> Outcome:
    """`notices`: what the model is told on every step from here on."""
    job = run.job
    screens = Screens()
    first = StepsFile(job.folder).count() + 1
    troubles = 0
    for index in range(job.config.step_cap):
        if job.controls.paused:
            # The user is driving the browser. Hold here, then look again. The watchdog is
            # disarmed after every step, so it never closes the tab the user is in. The events
            # keep coming in, so a dialog the person meets is known to be theirs.
            logger.info("Task %s: the user has taken over; holding", job.task_id)
            run.watcher.let_go()
            while job.controls.paused and not job.controls.cancelled:
                deliver_events(run.page.context.browser)
                time.sleep(PAUSED_POLL_SECONDS)
            if job.controls.cancelled:
                return _outcome(run, CANCELLED, "Stopped before it was done.")
            notices.append(TAKEN_OVER)
            notices.extend(run.watcher.take_back(run.page, job.controls))
            answered = _answer_open_dialogs(run, notices)
            if answered is not None:
                return answered
        if job.controls.cancelled:
            return _outcome(run, CANCELLED, "Stopped before it was done.")
        if run.watchdog.hung:
            return _outcome(run, FAILED, PAGE_HUNG.format(seconds=job.config.watchdog_seconds), BROWSER)
        if run.tabs.lost():
            return _outcome(run, FAILED, PAGE_CLOSED, BROWSER)
        try:
            ending = _step(run, screens, first + index, notices)
        except TabLost:
            return _outcome(run, FAILED, PAGE_CLOSED, BROWSER)
        except PlaywrightError as error:
            if run.watchdog.hung:
                # The call freed in the caller's page, or the connection cut under it.
                return _outcome(run, FAILED, PAGE_HUNG.format(seconds=job.config.watchdog_seconds), BROWSER)
            if run.tabs.lost():
                return _outcome(run, FAILED, PAGE_CLOSED, BROWSER)
            if not run.tabs.closed(run.page) and not any(words in str(error) for words in NAVIGATED):
                raise
            # The tab closed (the watchdog closed a hung one, or someone did), or the page
            # navigated under a call: the next step replaces the tab or looks again. When even
            # that keeps failing the browser itself is gone: a run went round this 400 times
            # in 3 minutes (16.11.2026).
            troubles += 1
            if troubles >= job.config.dead_tabs_in_a_row:
                return _outcome(run, FAILED, f"The browser stopped answering: {first_line(error)}", BROWSER)
            continue
        finally:
            # Armed only while the step works the browser: whatever way it ended, not while
            # the loop waits on a takeover or the run is over.
            run.watchdog.disarm()
        troubles = 0
        if ending is not None:
            return ending
    return _outcome(run, FAILED, f"I stopped after {job.config.step_cap} steps, the most one message gets.", STEP_CAP)


def _free_hung_tab(job: Job, target: str) -> bool:
    """For the watchdog: the caller's own page has its script stopped, never closed; any other
    (a window the caller's page opened, or the smoke test's) is closed. Whether it was closed."""
    if target == job.callers_page:
        job.stop_scripts()
        return False
    job.close_tab(target)
    return True


def _answer_open_dialogs(run: Run, notices: list[str]) -> Outcome | None:
    """In the caller's page: each dialog held open is put to the model, which says OK or
    Cancel, and is answered so; a line for each goes to the notices. An outcome when the
    model cannot say."""
    job = run.job
    for dialog in run.watcher.open_dialogs():
        message = " ".join(dialog.message.split())
        text = prompt.dialog_question(job.message, job.sender, job.conversation, dialog.type, message,
                                      dialog.default_value)
        request = ModelRequest(model=job.config.model, text=text, image_jpeg=None,
                               max_tokens=job.config.model_max_tokens)
        try:
            answer = job.model.complete(request)
            run.cost_usd += answer.cost_usd
            parsed = parse_answer(answer.content)
            if not _dialog_answer(parsed):
                again = job.model.complete(dataclasses.replace(request, rejected=answer.content))
                run.cost_usd += again.cost_usd
                parsed = parse_answer(again.content)
        except ModelError as error:
            return _outcome(run, FAILED, str(error)[:ERROR_CHARACTERS], MODEL)
        if not _dialog_answer(parsed):
            return _outcome(run, FAILED, f"The model did not say how to answer the {dialog.type} dialog {message!r} "
                                         f"open in your page; it is still open.", MODEL)
        accepted = parsed["answer"] == "ok"
        try:
            if accepted:
                reply_text = parsed.get("text") if isinstance(parsed.get("text"), str) else dialog.default_value
                dialog.accept(reply_text if dialog.type == "prompt" else None)
            else:
                dialog.dismiss()
        except PlaywrightError:  # someone answered it first, or its page closed
            notices.append(f"a {dialog.type} dialog, {message!r}, was open on the page when you started; it was "
                           f"answered by someone else or closed with its page before your answer reached it")
            continue
        notices.append(f"a {dialog.type} dialog, {message!r}, was open on the page when you started; you answered "
                       f"it {DIALOG_ANSWERS[parsed['answer']]}")
    return None


def _dialog_answer(parsed: object) -> bool:
    return isinstance(parsed, dict) and parsed.get("answer") in DIALOG_ANSWERS


def first_line(error: BaseException) -> str:
    """An error's first line, short, for a log line or a step: the rest is a stack or a call log."""
    return (str(error).splitlines() or [type(error).__name__])[0][:ERROR_CHARACTERS]


def _screenshot(run: Run) -> Screenshot | None:
    """The screenshot, retried while a navigation settles; None when it kept failing or the tab closed."""
    for wait in (None, *SCREENSHOT_RETRY_WAITS[:run.job.config.screenshot_tries]):
        if wait is not None:
            if run.tabs.closed(run.page):
                return None
            run.pause((wait, wait + SCREENSHOT_RETRY_SPREAD))
        try:
            return run.job.surface.screenshot()
        except SurfaceError:
            continue
    return None


# After a hold or drag succeeds, challenge widgets ("Human Challenge completed, please wait"
# or a green checkmark) take a few seconds to redirect; wait it out without spending a
# model step that might reload or act on the completed widget.
POST_CHECK_WAIT_SECONDS = 8.0
POST_CHECK_POLL_MS = 500


def _wait_after_check(run: Run) -> float:
    """Wait briefly after a hold or drag while a completed check redirects."""
    if not run.history or run.history[-1].action not in ("hold", "drag"):
        return 0.0
    scale = run.job.config.pause_scale
    wait_seconds = POST_CHECK_WAIT_SECONDS * scale
    poll_ms = max(1, round(POST_CHECK_POLL_MS * scale))
    if wait_seconds <= 0:
        return 0.0
    previous_url = run.history[-1].url
    started = time.monotonic()
    while (time.monotonic() - started < wait_seconds
           and not run.job.controls.cancelled and not run.job.controls.paused):
        try:
            if page_url(run.page) != previous_url:
                break
            pending = False
            frame_deadline = min(started + wait_seconds, time.monotonic() + 1.0)
            for frame, _ in screen_frames(run.page, frame_deadline):
                if botcheck.skip_frame(frame):
                    continue
                try:
                    if frame.evaluate(script("post_check_pending")):
                        pending = True
                        break
                except PlaywrightError:
                    continue
            if not pending:
                break
            run.page.wait_for_timeout(poll_ms)
        except PlaywrightError:
            break
    return time.monotonic() - started


MIN_VISUAL_ATTEMPTS_BEFORE_HANDOFF = 4
MAX_VISUAL_HANDOFF_REFUSALS = 2


def _refuse_early_visual_handoff(
    run: Run,
    url: str,
    closeup: tuple[bytes, tuple[int, int, int, int]] | None,
    decision: Decision,
) -> bool:
    """True when the model asks for `needs_user` on an active visual verification widget before
    making enough drag/click/hold attempts to solve it itself."""
    if decision.action != REPLY or decision.status != "needs_user" or closeup is None:
        return False
    if run.visual_handoff_refusals >= MAX_VISUAL_HANDOFF_REFUSALS:
        return False
    if not progress.has_visual_block(run.scan.blocks):
        return False
    if run.scan.has_password:
        return False
    current_site = site_of(url)
    attempts = sum(
        1 for earlier in run.history
        if (site_of(earlier.url) == current_site if current_site else earlier.url == url)
        and progress.has_interactive_block(earlier.blocks)
        and earlier.action in ("click", "drag", "hold")
    )
    return attempts < MIN_VISUAL_ATTEMPTS_BEFORE_HANDOFF


def _step(run: Run, screens: Screens, number: int, notices: list[str]) -> Outcome | None:
    """One step; its outcome when it ends the message."""
    job, config = run.job, run.job.config
    if not run.tabs.closed(run.page):
        run.watchdog.arm(target_id(run.page))
    run.page, repairs = run.tabs.usable(run.page, run.history[-1].url if run.history else "")
    run.watcher.watch(run.page.context)
    job.surface.use(run.page)
    run.watchdog.arm(target_id(run.page))
    if zoom(run.page) != 1:
        run.send(input.key("Control+0"))
        run.pause(input.AFTER_ZOOM_RESET)
        repairs.append("the page was zoomed; reset it to 100%")
    check_waited = botcheck.wait_out_check(run.page, cdp, lambda: job.controls.cancelled)
    check_waited += _wait_after_check(run)
    started = time.time()
    shot = _screenshot(run)
    if shot is None:
        if run.tabs.closed(run.page):
            return None
        return _outcome(run, FAILED, "I could not take a screenshot of the page.", BROWSER)
    screen = screens.record(shot.jpeg)
    shot_name = f"{number:05d}.jpg"
    (job.folder / "shots" / shot_name).write_bytes(shot.jpeg)
    shot_done = time.time()

    # Before paying for a model call.
    if progress.without_progress(run.history, screen) >= config.stuck_steps:
        return _outcome(run, FAILED, f"I stopped: {config.stuck_steps} steps in a row changed nothing on the page.",
                        STUCK)
    if run.cost_usd >= config.message_cost_limit_usd:
        return _outcome(run, FAILED, f"I stopped: this message has cost ${run.cost_usd:.2f}, the most one message "
                                     f"may spend (${config.message_cost_limit_usd:.2f}).", COST_CAP)

    try:
        run.scan = scan(run.page, config)
    except PlaywrightError:
        if run.tabs.closed(run.page):
            raise
        run.scan = Scan(blocks=[], hints=[])  # the page navigated mid-scan; the next step scans again
    url = page_url(run.page)
    scan_done = time.time()
    still = progress.still_waits(run.history, screen)
    closeup = (
        challenge_closeup(run.page, shot.jpeg, shot.width, shot.height)
        if progress.has_visual_block(run.scan.blocks)
        else None
    )
    if closeup is None:
        run.visual_handoff_refusals = 0
    escalated = progress.escalates(
        run.history, still, config.still_waits, run.escalations, config.escalation_steps,
        current_url=url, current_blocks=run.scan.blocks, has_visual_challenge=closeup is not None,
    )
    model_name = config.escalation_model if escalated else config.model
    run.escalations += int(escalated)
    viewport = facts(run.page)
    run.platform = viewport["platform"]
    step_notice = run.step_notice
    run.step_notice = None
    step_memory = [*job.remembered, *run.memory, *notices, *([step_notice] if step_notice else [])]
    text = prompt.build(prompt.Situation(
        message=job.message, sender=job.sender, today=datetime.date(*viewport["today"]).strftime(TODAY),
        conversation=job.conversation,
        notebook=job.notebook.context_for(site_of(url)), memory=step_memory,
        step=len(run.history) + 1, stuck_steps=config.stuck_steps, recent=run.history[-config.recent_steps_shown:],
        last_read=run.last_read if run.history and run.history[-1].action == "read" else None,
        still=still, still_limit=config.still_waits, stuck=progress.stuck(run.history), url=url,
        screenshot_size=(shot.width, shot.height), viewport=viewport, hints=run.scan.hints, blocks=run.scan.blocks))
    taken = Taken(number=number, url=url, screen=screen, escalated=escalated, blocks=run.scan.blocks)
    seconds = {"screenshot": round(shot_done - started, 1), "scan": round(scan_done - shot_done, 1)}
    if check_waited >= 1:
        seconds["check_wait"] = round(check_waited, 1)

    def record(decision: Decision | None, did: str, cost: float, thinking: str = "") -> None:
        if repairs or run.watchdog.notes:
            did = "(" + "; ".join([*repairs, *run.watchdog.take_notes()]) + ") " + did
        taken.did = did
        run.history.append(taken)
        step = Step(number=number, time=round(started, 3), url=url, observation=decision.observation if decision else "",
                    action=taken.action or "", did=did, reason=decision.reason if decision else "",
                    model=model_name, cost_usd=cost, seconds=seconds, shot=shot_name, message=job.message_seq,
                    x=taken.x, y=taken.y, text=taken.text, thinking=thinking[:THINKING_CHARACTERS])
        StepsFile(job.folder).append(dataclasses.asdict(step))
        job.on_step(step)

    model_started = time.time()
    try:
        with run.watchdog.paused():
            answer, cost, thinking = _decide(run, model_name, text, shot.jpeg, closeup)
    except ModelAccountError as error:
        record(None, f"the model call failed: {error}", 0.0)
        return _outcome(run, FAILED, str(error), MODEL)
    except ModelError as error:
        run.model_failures += 1
        record(None, f"the model call failed: {str(error)[:ERROR_CHARACTERS]}", 0.0)
        if run.model_failures >= config.model_failures_in_a_row:
            return _outcome(run, FAILED, f"The model call kept failing: {str(error)[:ERROR_CHARACTERS]}", MODEL)
        run.pause(input.AFTER_MODEL_FAILURE)
        return None
    run.model_failures = 0
    seconds["model"] = round(time.time() - model_started, 1)
    if job.controls.cancelled:
        record(None, "cancelled during model call", cost, thinking)
        return _outcome(run, CANCELLED, "Stopped before it was done.")
    decision = check(answer) if answer is not None else "the answer held no JSON object, twice"
    if isinstance(decision, str):
        taken.action = answer.get("action") if isinstance(answer, dict) and isinstance(answer.get("action"), str) else None
        record(None, f"answer not acted on: {decision}", cost, thinking)
        return None
    if decision.remember:
        run.memory.append(decision.remember)
    if decision.note:
        job.notebook.add_note(note_site(decision.note.get("site"), url), decision.note["text"].strip(), job.task_id)
    taken.action, taken.x, taken.y = decision.action, decision.x, decision.y
    if decision.action in KEPT_ASIDE:
        taken.text = decision.text
        record(decision, f"{decision.action}: kept", cost, thinking)
        return None
    if _refuse_early_visual_handoff(run, url, closeup, decision):
        run.visual_handoff_refusals += 1
        taken.action, taken.text = decision.action, decision.text
        record(decision, "refused early hand-off: attempt the visual puzzle before asking the user", cost, thinking)
        run.step_notice = (
            "Do NOT reply needs_user yet on this visual verification puzzle: use the zoomed close-up "
            "coordinate ruler to trace the complete solution and perform the required drag/click/hold "
            "actions yourself."
        )
        return None
    action_started = time.time()
    try:
        decision = signin.settle(run, decision)
    except PlaywrightError as error:  # the page navigated or closed under the check; the next step looks again
        record(decision, f"action failed: {first_line(error)}", cost, thinking)
        return None
    taken.action, taken.text = decision.action, decision.text
    if decision.action == "hold":
        refusal = botcheck.hold_refusal([{"action": earlier.action, "dom_blocks": earlier.blocks}
                                         for earlier in run.history], run.scan.blocks, site_of(url) or url)
        if refusal:
            decision = dataclasses.replace(decision, action=REPLY, status="failed", text=refusal,
                                           reason="the check keeps rejecting holds")
            taken.action, taken.text = REPLY, refusal

    if decision.action == REPLY:
        lines = _after_action(run, decision)
        record(decision, "; ".join([f"reply ({decision.status})", *lines]), cost, thinking)
        kind, why = ENDINGS[decision.status]
        return _outcome(run, kind, decision.text, why)

    taken.target = _target(run, decision)
    try:
        did = outside(run, decision) or BY_NAME[decision.action].handler(run, decision)
    except (PlaywrightError, SurfaceError) as error:
        # One bad action does not end the run; the next step looks again.
        did = f"action failed: {first_line(error)}"
    if did == PASSWORD_FIELD_REFUSED:
        taken.text = None
    if progress.repeats(run.history, taken):
        # Two sites were lost this way: the same click 20 times over.
        did += REPEATED
    seconds["action"] = round(time.time() - action_started, 1)
    downloads_started = time.time()
    lines = _after_action(run, decision)
    seconds["downloads"] = round(time.time() - downloads_started, 1)
    record(decision, "; ".join([did, *lines]), cost, thinking)
    return None


def _decide(
    run: Run,
    model_name: str,
    text: str,
    jpeg: bytes,
    closeup: tuple[bytes, tuple[int, int, int, int]] | None = None,
) -> tuple[dict | None, float, str]:
    """The model's answer as JSON (or None), its cost and its reasoning. An answer that is
    not the JSON object is asked for once more, cost cap allowing."""
    config = run.job.config
    request = ModelRequest(
        model=model_name,
        text=text,
        image_jpeg=jpeg,
        max_tokens=config.model_max_tokens,
        closeup_jpeg=closeup[0] if closeup else None,
        closeup_box=closeup[1] if closeup else None,
    )
    answer = run.job.model.complete(request)
    run.cost_usd += answer.cost_usd
    cost, parsed, reasoning = answer.cost_usd, parse_answer(answer.content), answer.reasoning
    if parsed is None and not run.job.controls.cancelled and run.cost_usd < config.message_cost_limit_usd:
        again = run.job.model.complete(dataclasses.replace(request, rejected=answer.content))
        run.cost_usd += again.cost_usd
        cost, parsed, reasoning = cost + again.cost_usd, parse_answer(again.content), again.reasoning
    return parsed, cost, reasoning


def _target(run: Run, decision: Decision) -> str | None:
    """The element a click, hover, type or hold at x,y lands on."""
    if decision.action not in ("click", "hover", "type", "hold") or decision.x is None or decision.y is None:
        return None
    try:
        return run.page.evaluate(script("click_target"), [decision.x, decision.y])
    except PlaywrightError:  # the page navigated mid-evaluate
        return None


def _after_action(run: Run, decision: Decision) -> list[str]:
    """What the pages did besides: downloads saved and dialogs answered, as log lines."""
    page, config = run.page, run.job.config
    can_download = (decision.action != REPLY and not run.scan.blocks
                    and BY_NAME[decision.action].downloads
                    and (decision.action != "type" or decision.submit))
    # Patchright hands over a download only during a later call of its own, and clicks go
    # through the box: waiting on the page delivers the events, and gives a download the
    # action asked for time to start.
    try:
        page.wait_for_timeout(config.download_start_seconds * 1000 if can_download else 0)
    except PlaywrightError:
        if not run.tabs.closed(page):
            raise
    lines, names = save_downloads(run.watcher, run.job.folder / "files" / "downloads")
    run.files.extend(f"downloads/{name}" for name in names)
    return lines + run.watcher.take_dialogs()


def _finish(run: Run, outcome: Outcome) -> Outcome:
    """Log the message on each site it touched and, after trouble, ask the model for lessons."""
    job = run.job
    sites = list(dict.fromkeys(site for site in (site_of(taken.url) for taken in run.history) if site))
    blocks = sorted({block for taken in run.history for block in taken.blocks})
    entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "task": job.task_id, "message": job.message[:300],
             "outcome": outcome.kind if outcome.why is None else f"{outcome.kind} ({outcome.why})",
             "reply": outcome.text[:300], "steps": len(run.history), "cost_usd": round(outcome.cost_usd, 4),
             "blocks": blocks}
    for site in sites:
        job.notebook.log_run(site, entry)
    trouble = outcome.kind != DONE or blocks or any("failed" in taken.did or "refused" in taken.did
                                                    for taken in run.history)
    # Not when the model is out of reach or the message is out of money.
    if not trouble or not sites or outcome.kind == CANCELLED or outcome.why in (MODEL, COST_CAP):
        return outcome
    steps = [{"step": taken.number, "url": taken.url, "action": taken.action, "did": taken.did,
              "blocks": taken.blocks} for taken in run.history]
    cost = reflect(job.notebook, job.model, job.config.model, job.task_id, job.message,
                   f"{entry['outcome']}: {outcome.text}", steps, sites)
    return dataclasses.replace(outcome, cost_usd=outcome.cost_usd + cost)
