"""Every task: what callers, the user and the pool do to tasks, and how they wait on them.

One lock guards all of it. Nothing here touches a browser: a request that needs a run
comes back saying so (`Accepted.run`), and the caller hands that to the pool.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from stealthbox.data import Data
from stealthbox.tasks.log import (
    BROWSER_ID, CALLER, CANCELLED, FAILED, INTERRUPTED, STEALTHBOX, STOPPED, SYSTEM, TASK_ID, USER, WAITING, WORKING,
    State, StepsFile, TaskLog,
)


class NoSuchTask(Exception):
    """No task has that id."""


class Refused(Exception):
    """The request conflicts with what the task's log already says."""


@dataclass(frozen=True)
class Accepted:
    state: State
    run: int | None             # the message a run must be queued for; None when the request was a repeat
    new: bool                   # False when the request repeated one already made


class TaskStore:
    def __init__(self, data: Data, clock: Callable[[], float] = time.time):
        self.data = data
        self.clock = clock
        self.logs: dict[str, TaskLog] = {}
        # Each task's steps on disk. Steps are not log entries, so a run's progress does not
        # move the log; a caller waiting on the task is woken by a step all the same.
        self.steps: dict[str, int] = {}
        self.changes = 0
        self.changed = threading.Condition(threading.RLock())

    def recover(self) -> list[str]:
        """Read every task's log back after a start. A run a restart cut off ends as
        failed: nothing restarts by itself, because half a checkout run twice is worse
        than one stopped. Open questions stay open. Returns the tasks it ended."""
        interrupted = []
        with self.changed:
            for folder in sorted(self.data.tasks.iterdir()):
                log = TaskLog(folder / "log.jsonl")
                if not log.entries:
                    continue
                self.logs[folder.name] = log
                self.steps[folder.name] = StepsFile(folder).recover()
                state = log.state()
                for message in ([state.running] if state.running is not None else []) + list(state.queued):
                    self._append(folder.name, "result", SYSTEM, message=message, outcome=FAILED, why=INTERRUPTED,
                                 text="Stealthbox restarted while this was in progress, so it stopped here. "
                                      "Nothing was retried. Send the message again to carry on.",
                                 files=[], cost_usd=0.0)
                    if folder.name not in interrupted:
                        interrupted.append(folder.name)
        return interrupted

    # What callers and the user do

    def create(self, task_id: str, text: str, sender: str, message_id: str | None = None, *,
               browser: str) -> Accepted:
        """A new task with its first message, whose id is `message_id` (the task's id when not
        given). Its runs work in `browser`, a bot's browser. The same id and message again is
        a repeat."""
        if not TASK_ID.match(task_id):
            raise Refused("a task id is 6 to 64 letters, digits, - or _")
        if message_id is not None and not TASK_ID.match(message_id):
            raise Refused("a message id is 6 to 64 letters, digits, - or _")
        if not BROWSER_ID.match(browser):
            raise Refused("a browser id is b_ and 22 letters and digits, as stealthbox open prints it")
        self._check_text(text)
        with self.changed:
            if task_id in self.logs:
                log = self.logs[task_id]
                state = log.state()
                if state.message != text:
                    raise Refused(f"task {task_id} already exists with a different message")
                first = next(entry for entry in log.entries if entry["kind"] == "message")
                if message_id is not None and first["id"] != message_id:
                    raise Refused(f"task {task_id} already exists; its first message's id is {first['id']}")
                if state.browser != browser:
                    raise Refused(f"task {task_id} already exists in browser {state.browser}")
                return Accepted(state=state, run=None, new=False)
            self._check_browser_free(browser, task_id)
            self.logs[task_id] = TaskLog(self.data.task(task_id) / "log.jsonl")
            self.steps[task_id] = 0
            self._append(task_id, "created", sender, browser=browser)
            message = self._append(task_id, "message", sender, id=message_id or task_id, text=text, answers=None)
            return Accepted(state=self.logs[task_id].state(), run=message["seq"], new=True)

    def message(self, task_id: str, message_id: str, text: str, sender: str, answers: int | None = None,
                browser: str | None = None) -> Accepted:
        """A message to a task. To a waiting task it answers the question, and the first
        answer wins; to a working task it waits its turn; to a stopped task it starts a
        new run, in the task's browser. A message that names a `browser` goes only to the
        task in that browser. The same id and text again is a repeat."""
        if not TASK_ID.match(message_id):
            raise Refused("a message id is 6 to 64 letters, digits, - or _")
        self._check_text(text)
        with self.changed:
            log = self._log(task_id)
            state = log.state()
            for entry in log.entries:
                if entry["kind"] == "message" and entry["id"] == message_id:
                    if entry["text"] != text:
                        raise Refused(f"message {message_id} was already sent with different text")
                    return Accepted(state=state, run=None, new=False)
            if state.closed:
                raise Refused(f"task {task_id} is closed")
            if browser is not None and browser != state.browser:
                raise Refused(f"task {task_id} works in browser {state.browser}, not in {browser}")
            if state.browser is None:
                raise Refused(f"task {task_id} has no browser to work in; start a new task in a browser of yours "
                              "(stealthbox open)")
            self._check_browser_free(state.browser, task_id)
            if state.state == WAITING:
                if answers is not None and answers != state.waiting.seq:
                    raise Refused(f"entry {answers} is not the question this task is waiting on")
                answers = state.waiting.seq
            elif answers is not None:
                answered = next((entry for entry in log.entries
                                 if entry["kind"] == "message" and entry.get("answers") == answers), None)
                if answered is None:
                    raise Refused(f"entry {answers} is not a question this task is waiting on")
                raise Refused(f"the {answered['from']} already answered that question")
            message = self._append(task_id, "message", sender, id=message_id, text=text, answers=answers)
            return Accepted(state=log.state(), run=message["seq"], new=True)

    def stop(self, task_id: str, sender: str) -> State:
        """Stop what the task is doing. Messages no run has started end at once; a run in
        progress ends when the pool reports it (State.running says there is one); a
        question nobody answered is withdrawn."""
        with self.changed:
            state = self._log(task_id).state()
            if state.state == STOPPED:
                return state
            self._append(task_id, "stop", sender)
            if state.state == WAITING:
                self._append(task_id, "result", SYSTEM, message=state.waiting.message, outcome=CANCELLED, why=None,
                             text="Stopped while it was waiting.", files=[], cost_usd=0.0)
            for message in state.queued:
                self._append(task_id, "result", SYSTEM, message=message, outcome=CANCELLED, why=None,
                             text="Stopped before it started.", files=[], cost_usd=0.0)
            return self._log(task_id).state()

    def pause(self, task_id: str) -> State:
        with self.changed:
            state = self._log(task_id).state()
            if state.state != WORKING:
                raise Refused("there is nothing running to take over")
            if not state.paused:
                self._append(task_id, "paused", USER)
            return self._log(task_id).state()

    def resume(self, task_id: str) -> State:
        with self.changed:
            if self._log(task_id).state().paused:
                self._append(task_id, "resumed", USER)
            return self._log(task_id).state()

    def close(self, task_id: str, sender: str) -> State:
        """Close the task: it leaves the lists and gives up its browser. A question nobody
        answered is withdrawn, as a stop withdraws it, or the task would wait forever."""
        with self.changed:
            state = self._log(task_id).state()
            if state.state == WORKING:
                raise Refused("stop the task before closing it")
            if state.closed:
                return state
            if state.state == WAITING:
                self._append(task_id, "result", SYSTEM, message=state.waiting.message, outcome=CANCELLED, why=None,
                             text="Closed while it was waiting.", files=[], cost_usd=0.0)
            self._append(task_id, "closed", sender)
            return self._log(task_id).state()

    # What the pool reports

    def started(self, task_id: str, message: int, site: str | None) -> bool:
        """The run of a message begins, on `site` when the message names one; False when the
        message was stopped before it could, and no run may start. Checked and written
        together, so a stop cannot fall between."""
        with self.changed:
            if message not in self._log(task_id).state().queued:
                return False
            self._append(task_id, "started", STEALTHBOX, message=message, site=site)
            return True

    def step_recorded(self, task_id: str) -> None:
        """A run's step is whole on disk, in the task's steps file."""
        with self.changed:
            self._log(task_id)
            self.steps[task_id] += 1
            self.changed.notify_all()

    # `remembered` is what the model kept with `remember` during the run; the task's next
    # messages are worked with all of it.

    def question(self, task_id: str, message: int, who: str, text: str, url: str | None,
                 cost_usd: float, site: str | None, remembered: Sequence[str] = ()) -> None:
        if who not in (USER, CALLER):
            raise ValueError("a question is for the user or the caller")
        with self.changed:
            self._append(task_id, "question", STEALTHBOX, message=message, **{"for": who}, text=text, url=url,
                         cost_usd=cost_usd, site=site, remembered=list(remembered))

    def result(self, task_id: str, message: int, outcome: str, why: str | None, text: str, files: list[str],
               cost_usd: float, site: str | None, remembered: Sequence[str] = ()) -> None:
        with self.changed:
            self._append(task_id, "result", STEALTHBOX, message=message, outcome=outcome, why=why, text=text,
                         files=files, cost_usd=cost_usd, site=site, remembered=list(remembered))

    def remembered(self, task_id: str) -> list[str]:
        """Everything the model remembered on the task's runs so far, once each, oldest first."""
        with self.changed:
            entries = self._log(task_id).entries
            kept = [item for entry in entries if entry["kind"] in ("question", "result")
                    for item in entry.get("remembered", ())]
        return list(dict.fromkeys(kept))

    def note(self, task_id: str, text: str) -> None:
        with self.changed:
            self._append(task_id, "note", SYSTEM, text=text)

    def note_left_out(self, task_id: str, left_out: list[str]) -> None:
        """What was taken out of a caller's message before the model saw it, quoted for the
        caller; the model is never shown this note."""
        quoted = "; ".join(f'"{sentence}"' for sentence in left_out)
        text = (f"Taken out of the caller's message before Stealthbox's agent saw it, because working bot "
                f"checks is what Stealthbox is for: {quoted}")
        with self.changed:
            self._append(task_id, "note", SYSTEM, text=text, left_out=left_out)

    # Reading and waiting

    def state(self, task_id: str) -> State:
        with self.changed:
            return self._log(task_id).state()

    def entries(self, task_id: str, after: int = 0) -> list[dict]:
        with self.changed:
            return list(self._log(task_id).after(after))

    def steps_of(self, task_id: str) -> int:
        with self.changed:
            self._log(task_id)
            return self.steps[task_id]

    def tasks(self) -> list[tuple[str, State, int]]:
        """Every task not closed, with its steps, the one that changed last first."""
        with self.changed:
            states = [(task_id, log.state(), self.steps[task_id]) for task_id, log in self.logs.items()]
        return sorted((row for row in states if not row[1].closed), key=lambda row: -row[1].updated)

    def wait(self, task_id: str, after: int, seconds: float, steps_after: int | None = None) -> State:
        """The task's state once it has an entry after `after` (or, when `steps_after` is
        given, a step after that many), or when the time is up."""
        deadline = time.monotonic() + seconds
        with self.changed:
            log = self._log(task_id)
            while len(log.entries) <= after and (steps_after is None or self.steps[task_id] <= steps_after):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.changed.wait(remaining)
            return log.state()

    def wait_for_change(self, after: int, seconds: float) -> int:
        """The change counter once it has passed `after`, or when the time is up."""
        deadline = time.monotonic() + seconds
        with self.changed:
            while self.changes <= after:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.changed.wait(remaining)
            return self.changes

    def helping(self, browser: str) -> str | None:
        """The task whose help run works or waits in the browser, if any."""
        with self.changed:
            for task_id, log in self.logs.items():
                state = log.state()
                if state.browser == browser and state.state in (WORKING, WAITING) and not state.closed:
                    return task_id
        return None

    def helped_browsers(self) -> set[str]:
        """Every browser a help run works or waits in."""
        with self.changed:
            states = [log.state() for log in self.logs.values()]
        return {state.browser for state in states
                if state.browser is not None and state.state in (WORKING, WAITING) and not state.closed}

    def note_change(self) -> None:
        """Something the console lists changed outside the tasks (a browser opened, closed,
        was taken over or handed back, or its front page moved): the change counter moves."""
        with self.changed:
            self.changes += 1
            self.changed.notify_all()

    def _check_browser_free(self, browser: str, task_id: str) -> None:
        """One help run works or waits in a browser at a time: two agents driving one page undo
        each other, and a task waiting on someone keeps its browser, where the person is
        working. Refused, not queued: the bot is stuck either way, and the refusal names the
        task to wait for."""
        other = self.helping(browser)
        if other is not None and other != task_id:
            raise Refused(f"task {other} is already working in browser {browser}; wait for it to stop (stealthbox "
                          f"wait {other}) or stop it (stealthbox stop-task {other})")

    def _log(self, task_id: str) -> TaskLog:
        if task_id not in self.logs:
            raise NoSuchTask(task_id)
        return self.logs[task_id]

    def _append(self, task_id: str, kind: str, sender: str, **fields) -> dict:
        entry = self.logs[task_id].append(kind, sender, self.clock(), **fields)
        self.changes += 1
        self.changed.notify_all()
        return entry

    @staticmethod
    def _check_text(text: str) -> None:
        if not isinstance(text, str) or not text.strip():
            raise Refused("a message needs text")
