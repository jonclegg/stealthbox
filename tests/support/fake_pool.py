"""A Pool for tests: it records what it is asked, and a test plays the run it would have made.

    pool = FakePool(store)
    pool.started("task-one")                     # the run for the task's newest queued message begins
    pool.ask("task-one", USER, "Sign in, please", url="http://127.0.0.1:8423/console#task-one")
    pool.finish("task-one", "The price is $5")

A test that wants the runs played by themselves sets `on_run` (see `scripted_runs.py`).
`stop` does what the real pool does: a run in progress ends with a cancelled result.
"""

from __future__ import annotations

from collections.abc import Callable

from stealthbox.tasks.log import CANCELLED, DONE
from stealthbox.tasks.store import TaskStore


class FakePool:
    def __init__(self, store: TaskStore):
        self.store = store
        self.calls: list[tuple] = []            # ("run", task_id, message), ("stop", task_id), ...
        # Where the task's screen is; None: no browser can be opened for it.
        self.viewer_address: tuple[str, int] | None = None
        self.browser_open = True                # False: it has none open yet, and a view would open one
        self.ready = True
        self.on_run: Callable[[str, int], None] | None = None   # plays a run itself, as `ScriptedRuns` does

    # What the API asks

    def run(self, task_id: str, message: int) -> None:
        self.calls.append(("run", task_id, message))
        if self.on_run is not None:
            self.on_run(task_id, message)

    def stop(self, task_id: str) -> None:
        self.calls.append(("stop", task_id))
        running = self.store.state(task_id).running
        if running is not None:
            self.store.result(task_id, running, CANCELLED, None, "Stopped.", [], 0.0, None)

    def pause(self, task_id: str) -> None:
        self.calls.append(("pause", task_id))

    def resume(self, task_id: str) -> None:
        self.calls.append(("resume", task_id))

    def close(self, task_id: str) -> None:
        self.calls.append(("close", task_id))

    def viewer(self, task_id: str) -> tuple[str, int] | None:
        self.calls.append(("viewer", task_id))
        return self.viewer_address

    def viewer_closed(self, task_id: str) -> None:
        self.calls.append(("viewer_closed", task_id))

    def screen(self, task_id: str) -> tuple[str, int] | None:
        return self.viewer_address if self.browser_open else None

    def can_open(self, task_id: str) -> bool:
        return self.viewer_address is not None

    def status(self) -> dict:
        return {"ready": self.ready, "browsers": 0, "waiting": 0, "memory": 0.0}

    # What a test plays

    def runs(self, task_id: str) -> list[int]:
        return [call[2] for call in self.calls if call[:2] == ("run", task_id)]

    def started(self, task_id: str, message: int | None = None, site: str | None = None) -> int:
        message = message if message is not None else self._oldest_unstarted(task_id)
        self.store.started(task_id, message, site)
        return message

    def ask(self, task_id: str, who: str, text: str, url: str | None = None, site: str | None = "example.com") -> None:
        message = self._running(task_id)
        self.store.question(task_id, message, who, text, url, 0.01, site)

    def finish(self, task_id: str, text: str, outcome: str = DONE, why: str | None = None,
               files: list[str] | None = None, site: str | None = "example.com") -> None:
        message = self._running(task_id)
        self.store.result(task_id, message, outcome, why, text, files or [], 0.01, site)

    def _oldest_unstarted(self, task_id: str) -> int:
        queued = self.store.state(task_id).queued
        if not queued:
            raise AssertionError(f"task {task_id} has no message waiting for a run")
        return queued[0]

    def _running(self, task_id: str) -> int:
        running = self.store.state(task_id).running
        if running is None:
            raise AssertionError(f"task {task_id} has no run in progress: call started() first")
        return running
