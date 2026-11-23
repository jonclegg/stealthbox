"""The one message a step sends the model: text in named sections, and the screenshot.

There is no chat history and no system message: each step is decided from this message
alone, so everything the model needs is in it. The action list and the answer format come
from the action table (actions.py).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

import stealthbox_botcheck as botcheck

from stealthbox.agent import message_filter
from stealthbox.agent.actions import ACTIONS, KEPT_ASIDE
from stealthbox.agent.progress import Taken
from stealthbox.agent.secrets import LOGIN_NEW_PASSWORD, LOGIN_PASSWORD, LOGIN_USERNAME
from stealthbox.tasks.log import CALLER, STEALTHBOX, USER

# The clause of the bot-check module's advice that asks for `blocked` and `block_type`.
REPORT_FIELDS = re.compile(r" set blocked=true and name its block_type, then ")
SPEAKERS = {CALLER: "caller", USER: "user (the person, in the console)"}
NOTICE = "Stealthbox (a notice)"


@dataclass(frozen=True)
class Situation:
    """What one step's message is made from."""

    message: str
    sender: str                         # CALLER or USER
    today: str                          # the browser's date, as words: "Saturday 21 November 2026"
    conversation: list[dict]            # the task's log entries before this message
    notebook: str                       # Notebook.context_for the site the page is on
    memory: list[str]                   # remembered on earlier messages, then this one's, then notices
    step: int                           # this step's number within the message, from 1
    stuck_steps: int
    recent: list[Taken]
    last_read: str | None               # the page's text, when the step before was a `read`
    still: int                          # waits in a row that left the screen as it was
    still_limit: int
    stuck: bool
    url: str
    screenshot_size: tuple[int, int]
    viewport: dict                      # page.facts: width, height, ratio
    hints: list[dict]
    blocks: list[str]


def _filtered(text: str, sender: str) -> str:
    """A caller's words without their bot-check cautions; the user is taken at their word."""
    return message_filter.strip(text)[0] if sender == CALLER else text


def conversation_text(entries: list[dict]) -> str:
    """Who said what so far: the caller is the agent or program that gave the task, the user
    is the person, typing in the console."""
    lines = []
    for entry in entries:
        kind, sender = entry["kind"], entry["from"]
        if kind == "message":
            lines.append(f"{SPEAKERS[sender]}: {_filtered(entry['text'], sender)}")
        elif kind == "question":
            lines.append(f"you (asked the {entry['for']}): {entry['text']}")
        elif kind == "result" and sender == STEALTHBOX:
            lines.append(f"you ({entry['outcome']}): {entry['text']}")
        elif kind == "result":
            lines.append(f"{NOTICE}: ({entry['outcome']}) {entry['text']}")
        elif kind == "note" and "left_out" not in entry:
            # A note of what was taken out of a caller's message is for the caller only.
            lines.append(f"{NOTICE}: {entry['text']}")
    return "\n".join(lines) or "(this is the first message)"


DIALOG_QUESTION = "A dialog is open on the page in the caller's tab"


def dialog_question(message: str, sender: str, conversation: list[dict], kind: str, text: str,
                    suggested: str | None) -> str:
    """The question about a dialog that was open in the caller's tab when the agent took it:
    no screenshot (an open dialog blocks the page), just what it asks and what was asked of
    the agent, answered OK or Cancel."""
    who = "Caller" if sender == CALLER else "User"
    asks = f"{text!r}" + (f", with the suggested answer {suggested!r}" if kind == "prompt" else "")
    return (f"{identity()}\n\n"
            f"Conversation so far:\n{conversation_text(conversation)}\n\n"
            f"{who}'s latest message: {_filtered(message, sender)}\n\n"
            f"{DIALOG_QUESTION}: a {kind} dialog, {asks}. It blocks the page until it is answered, and it may be "
            f"what the caller needs help with. Answer it as the latest message wants, with one JSON object: "
            f'{{"answer": "ok" or "cancel", "text": "<for a prompt dialog, your answer; leave out to keep the '
            f'suggested one>", "reason": "<why>"}}')


def identity() -> str:
    return ("You are Stealthbox. You operate a real Chrome browser for a caller (an agent or a program) "
            "and the user (the person it works for). Work through the latest message one browser action "
            "per step, then reply.")


def conversation(situation: Situation) -> str:
    who = "Caller" if situation.sender == CALLER else "User"
    # A message may name a date by today ("one night two weeks from today"): without the date
    # the model took a booking form's default (today) for two weeks out (2026-11-21).
    return (f"Today is {situation.today}.\n\n"
            f"Conversation so far:\n{conversation_text(situation.conversation)}\n\n"
            f"{who}'s latest message: {_filtered(situation.message, situation.sender)}")


def notebook(situation: Situation) -> str:
    return ("Your notebook (guidance that ships with Stealthbox, lessons you wrote on earlier runs, and "
            f"the run log):\n{situation.notebook}")


def memory(situation: Situation) -> str:
    items = "\n".join(f"- {item}" for item in situation.memory) or "(empty)"
    return f"Your working memory for this task:\n{items}"


def steps(situation: Situation) -> str:
    recent = [{"step": taken.number, "url": taken.url, "action": taken.action, "text": taken.text, "did": taken.did}
              for taken in situation.recent]
    text = (f"Step {situation.step}. The run stops when {situation.stuck_steps} steps in a row change nothing "
            f"on the page. Your recent steps: {json.dumps(recent, ensure_ascii=False) if recent else 'none'}")
    if situation.last_read is not None:
        text += f"\n\nText of the page from your last `read`:\n{situation.last_read}"
    if situation.still >= situation.still_limit:
        text += (f"\n\nNOTE: nothing on the screen changed during your last {situation.still} waits, so waiting "
                 "is not moving this on. A video whose time has not moved is paused: press its play button. "
                 "A page that stays the same is waiting for you to do something.")
    if situation.stuck:
        text += ("\n\nWARNING: you are going round in circles: the same few actions on the same page, and it "
                 "is not moving on. Do something different: `type` with x,y, press Enter, `read` to find the "
                 "link you need and `goto` it, or reply.")
    return text


def page(situation: Situation) -> str:
    width, height = situation.screenshot_size
    viewport = situation.viewport
    return (f"Current URL: {situation.url}\n"
            f"The screenshot is exactly {width}x{height} pixels. The CSS viewport is "
            f"{viewport['width']}x{viewport['height']} at devicePixelRatio {viewport['ratio']}. Screenshot "
            f"pixels map 1:1 to CSS pixels, so give x,y in screenshot pixels.\n"
            f"Interactive elements found in the DOM, with centre coordinates already in screenshot pixels "
            f"(use these when they match what you see):\n"
            f"{json.dumps(situation.hints, separators=(',', ':'), ensure_ascii=False)}")


def actions() -> str:
    lines = [f"- {action.prompt}" for action in ACTIONS]
    return "Actions:\n" + "\n".join(lines)


def rules() -> str:
    return (
        "Files the browser downloads (a Download button, a file link) are saved by themselves, and the step "
        "log says \"downloaded <name>\". Once it does, do not download that file again.\n"
        f"To sign in, type {LOGIN_USERNAME} into the email or username field and {LOGIN_PASSWORD} into the "
        "password field, exactly so: Stealthbox types the login the user saved for the site, and you never "
        "see it. With none saved it asks the user to save one. To create an account when asked to, type "
        f"{LOGIN_NEW_PASSWORD} into the new password field (and its confirm field) with \"username\" set to "
        "the email or username you sign up with: Stealthbox makes a strong password, saves the login and "
        "types it; you never see it. Never use it on a sign-in form. A one-time code the site sends is "
        "\"needs_input\".\n"
        "A payment is the user's: never type card or bank details. When it is time to pay, reply "
        "\"needs_user\" asking the user to pay in the console, saying what for and how much.\n"
        "Never invent a username, password or personal detail the conversation does not give you: ask "
        "(\"needs_input\"). A bot check you cannot clear is \"needs_user\": reply with `text` saying exactly "
        "what they need to do. They do it in the console, then tell you to carry on.\n"
        "A JavaScript dialog (an alert, a confirm, a prompt) your action opens is answered by Stealthbox at "
        "once, and the step log says what it asked. One that opened while you were not acting is dismissed, "
        "and you are told.\n"
        "For several items from a list (the first three results, every order), `read` the list once, "
        "`remember` each item's URL, then `goto` them one by one; going back to a results page is slow and "
        "loses your place.\n"
        "Keep notes for yourself. `remember` facts you will need later (listing URLs, prices, what you "
        "saved), because old steps scroll out of view; they stay for the rest of the task. Write a `note` "
        "when you learn something about a site that would save time next run: an obstacle, what got past "
        "it, where things are. A note is about the site, not this message's answer (no prices or results).")


def bot_check_advice() -> str:
    """The bot-check module's advice without what it asks the model to report: `blocked`
    and `block_type` are not fields of the answer (the scan finds the checks), and a prompt
    asking for fields the answer check ignores costs tokens and invites answers it refuses."""
    advice = REPORT_FIELDS.sub(", ", botcheck.PROMPT)
    if re.search(r"\bblocked\b|block_type", advice):
        raise ValueError("the bot-check module's advice asks for fields the answer does not have")
    return advice


def bot_checks(situation: Situation) -> str:
    return f"{bot_check_advice()}\nDetected from the DOM right now: {', '.join(situation.blocks) or 'no bot check'}"


def answer_format() -> str:
    fields = {}
    for action in ACTIONS:
        for argument, _required in action.arguments:
            fields.setdefault(argument.name, (argument, []))[1].append(action.name)
    names = "|".join(f'"{action.name}"' for action in ACTIONS)
    lines = ['{"observation": "<one sentence: what is on screen>",', f' "action": {names},']
    for name, (argument, used) in fields.items():
        lines.append(f' "{name}": {argument.shown},  (for {", ".join(used)})')
    lines += [' "remember": "<optional: a fact to add to your working memory>",',
              ' "note": {"site": "<domain or general>", "text": "<optional: a lesson for future runs>"},',
              ' "reason": "<why>"}']
    return ("Reply with ONLY a JSON object, leaving out the fields your action does not take:\n" + "\n".join(lines)
            + f"\n`remember` and `note` go beside an action; they are not actions ({', '.join(KEPT_ASIDE)}).")


def build(situation: Situation) -> str:
    return "\n\n".join([
        identity(), conversation(situation), notebook(situation), memory(situation), steps(situation),
        page(situation), actions(), rules(), bot_checks(situation), answer_format(),
    ])
