"""A task's log, and the state folded from it.

The log is the only record of a task: an append-only file of entries, each on disk before
the caller is answered. The state is computed from the entries and stored nowhere, so the
two cannot disagree, and a restart reads the logs back. docs/architecture.md has the
entry kinds and the rules.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from stealthbox.data import append_private_line

# \Z, not $: $ matches before a final newline, which the file system takes into a folder's name.
TASK_ID = re.compile(r"\A[A-Za-z0-9_-]{6,64}\Z")
# A bot's browser (stealthbox open): b_ and 22 letters and digits.
BROWSER_ID = re.compile(r"\Ab_[A-Za-z0-9]{22}\Z")
STEPS_FILE = "steps.jsonl"
# A help run's failure that no retry in the same browser mends: its browser is gone (the
# client's `next` says to open another and start a new task, the task's browser being fixed).
BROWSER_CLOSED = ("Your browser {browser} closed before this could start (its bot closed it, it sat unused, or "
                  "Stealthbox restarted). Open a browser with stealthbox open and start a new task in it.")
# A help run's failure in a browser that is open but shows no page.
NO_PAGE = "it has no page open"
# A help run's failures to change who has the browser: the box refused the held flag.
NOT_TAKEN_BACK = ("Stealthbox could not take your browser {browser} back from the owner: {why}. Nothing was done. "
                  "Run `stealthbox take-back {browser}`, then send the message again.")
NOT_HANDED_OVER = ("This needs the owner in your browser ({question}), but Stealthbox could not hand the browser "
                   "over to them: {why}.")

CALLER, USER, STEALTHBOX, SYSTEM = "caller", "user", "stealthbox", "system"

WORKING, WAITING, STOPPED = "working", "waiting", "stopped"
DONE, FAILED, CANCELLED = "done", "failed", "cancelled"

# Why a run failed.
REPORTED, STUCK, STEP_CAP, COST_CAP, MODEL, BROWSER, INTERRUPTED, ERROR = (
    "reported", "stuck", "step_cap", "cost_cap", "model", "browser", "interrupted", "error")

SENDERS = {
    "created": {CALLER, USER},
    "message": {CALLER, USER},
    "started": {STEALTHBOX},
    "question": {STEALTHBOX},
    "result": {STEALTHBOX, SYSTEM},
    "stop": {CALLER, USER},
    "paused": {USER},
    "resumed": {USER},
    "note": {SYSTEM},
    "closed": {CALLER, USER},
}


@dataclass(frozen=True)
class Waiting:
    who: str                    # USER or CALLER: who must act
    text: str
    url: str | None             # where the user acts
    seq: int                    # the question's entry
    message: int                # the message whose run asked


@dataclass(frozen=True)
class Result:
    outcome: str                # DONE, FAILED or CANCELLED
    why: str | None             # which kind of failure
    text: str
    files: tuple[str, ...]
    cost_usd: float
    seq: int


@dataclass(frozen=True)
class State:
    state: str                  # WORKING, WAITING or STOPPED
    paused: bool
    closed: bool
    waiting: Waiting | None
    result: Result | None
    site: str | None
    message: str | None         # the task's first message
    browser: str | None         # the bot's browser its runs work in (its id)
    created: float
    updated: float
    seq: int
    running: int | None         # the message a run is working
    queued: tuple[int, ...]     # messages no run has started, oldest first


def fold(entries: list[dict]) -> State:
    """The task's state, from its entries in order."""
    if not entries or entries[0]["kind"] != "created":
        raise ValueError("a task's log starts with its created entry")
    messages: list[int] = []
    started: set[int] = set()
    ended: set[int] = set()
    last_end: dict | None = None
    first_message: str | None = None
    paused = closed = False
    site: str | None = None
    for entry in entries:
        kind = entry["kind"]
        if kind == "message":
            messages.append(entry["seq"])
            if first_message is None:
                first_message = entry["text"]
        elif kind == "started":
            started.add(entry["message"])
            site = entry.get("site") or site
        elif kind in ("question", "result"):
            ended.add(entry["message"])
            last_end = entry
            paused = False
            site = entry.get("site") or site
        elif kind == "paused":
            paused = True
        elif kind == "resumed":
            paused = False
        elif kind == "closed":
            closed = True
    open_messages = [seq for seq in messages if seq not in ended]
    running = next((seq for seq in open_messages if seq in started), None)
    queued = tuple(seq for seq in open_messages if seq not in started)
    waiting = result = None
    if open_messages:
        state = WORKING
    elif last_end is not None and last_end["kind"] == "question":
        state = WAITING
        waiting = Waiting(who=last_end["for"], text=last_end["text"], url=last_end.get("url"),
                          seq=last_end["seq"], message=last_end["message"])
    else:
        state = STOPPED
        if last_end is not None:
            result = Result(outcome=last_end["outcome"], why=last_end.get("why"), text=last_end["text"],
                            files=tuple(last_end.get("files") or ()), cost_usd=last_end.get("cost_usd") or 0.0,
                            seq=last_end["seq"])
    return State(state=state, paused=paused and state == WORKING, closed=closed, waiting=waiting, result=result,
                 site=site, message=first_message, browser=entries[0].get("browser"), created=entries[0]["time"],
                 updated=entries[-1]["time"], seq=entries[-1]["seq"], running=running, queued=queued)


def view(task_id: str, state: State, steps: int, entries: list[dict] | None = None) -> dict:
    """The task as its log and its steps make it: `steps` is how many steps its runs have
    recorded, and `entries` are there when the caller asked for some. The API adds where
    things are for the caller (api/handlers/tasks.py)."""
    task = {
        "id": task_id, "state": state.state, "paused": state.paused, "closed": state.closed, "site": state.site,
        "message": state.message, "browser": state.browser, "created": state.created, "updated": state.updated,
        "seq": state.seq, "steps": steps, "waiting": None, "result": None,
    }
    if state.waiting is not None:
        task["waiting"] = {"for": state.waiting.who, "text": state.waiting.text, "url": state.waiting.url,
                           "seq": state.waiting.seq}
    if state.result is not None:
        task["result"] = {"outcome": state.result.outcome, "why": state.result.why, "text": state.result.text,
                          "files": list(state.result.files), "cost_usd": state.result.cost_usd}
    if entries is not None:
        task["entries"] = entries
    return task


def whole_lines(path: Path, repair: bool) -> list[str]:
    """The whole lines of an append-only JSON-lines file; a last line with no newline is
    still being written. With `repair` (at a start, when nothing writes), a crash's torn
    last line is cut off, so the next line starts on a line of its own."""
    if not path.exists():
        return []
    content = path.read_bytes()
    whole = content[:content.rfind(b"\n") + 1]
    if repair and whole != content:
        with open(path, "r+b") as handle:
            handle.truncate(len(whole))
    return [line for line in whole.decode().split("\n") if line]


class StepsFile:
    """A task's steps (<task>/steps.jsonl): a run appends one line a step, synced, and the
    API reads them. The one reader and writer of the file, so all agree on a step being
    written and on a torn one."""

    def __init__(self, folder: Path):
        self.path = Path(folder) / STEPS_FILE

    def append(self, step: dict) -> None:
        append_private_line(self.path, json.dumps(step, ensure_ascii=False))

    def count(self) -> int:
        return len(whole_lines(self.path, repair=False))

    def read(self, after: int) -> list[dict]:
        """The whole steps after the first `after`."""
        return [json.loads(line) for line in whole_lines(self.path, repair=False)[after:]]

    def recover(self) -> int:
        """At a start: cut off a step a crash tore, and count the whole ones."""
        return len(whole_lines(self.path, repair=True))


class TaskLog:
    """One task's entries, in memory and on disk."""

    def __init__(self, path: Path):
        self.path = Path(path)
        # A crash cut the last line short: it was never answered for, so it goes.
        self.entries = [json.loads(line) for line in whole_lines(self.path, repair=True)]

    def append(self, kind: str, sender: str, time: float, **fields) -> dict:
        if sender not in SENDERS[kind]:
            raise ValueError(f"a {kind} entry cannot come from {sender}")
        entry = {"seq": len(self.entries) + 1, "time": time, "kind": kind, "from": sender, **fields}
        append_private_line(self.path, json.dumps(entry, ensure_ascii=False, separators=(",", ":")))
        self.entries.append(entry)
        return entry

    def state(self) -> State:
        return fold(self.entries)

    def after(self, seq: int) -> list[dict]:
        return self.entries[seq:]
