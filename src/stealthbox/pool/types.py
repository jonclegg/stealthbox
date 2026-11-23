"""The seam between the API and the browsers."""

from __future__ import annotations

from typing import Protocol


class Pool(Protocol):
    def run(self, task_id: str, message: int) -> None:
        """Queue a run for one of the task's messages. Returns at once; the run reports
        to the task store (started, then a question or a result)."""
        ...

    def stop(self, task_id: str) -> None:
        """End the task's run in progress; it reports a cancelled result."""
        ...

    def pause(self, task_id: str) -> None:
        """Hold the run after its current step: the user is driving."""
        ...

    def resume(self, task_id: str) -> None: ...

    def close(self, task_id: str) -> None:
        """Give up the task's browser."""
        ...

    def viewer(self, task_id: str) -> str | None:
        """The unix socket of the RFB server showing the task's browser, opening the
        browser if the task has none; None when no browser can be opened right now.
        Blocks while it opens. A socket answered counts a watcher until `viewer_closed` (a
        watched task keeps its browser); None counts none."""
        ...

    def viewer_closed(self, task_id: str) -> None:
        """A live view `viewer` answered has ended."""
        ...

    def screen(self, task_id: str) -> str | None:
        """The unix socket of the RFB server of the task's open browser; None while it has
        none open. Opens nothing and counts no watcher."""
        ...

    def can_open(self, task_id: str) -> bool:
        """Whether `viewer` could show the task now, without opening anything to find out."""
        ...

    def tab_open(self, tab: str) -> bool:
        """Whether the main browser has this tab (a CDP target id) open, for a task to work in.
        Raises BoxError when the box does not answer."""
        ...

    def open_tabs(self) -> list[dict]:
        """The main browser's open tabs, in its own order: {"id", "url", "title"}. Raises
        BoxError when the box does not answer."""
        ...

    def show_tab(self, tab: str) -> None:
        """Bring a tab of the main browser to the front of its display."""
        ...

    def main_screen(self) -> str:
        """The unix socket of the RFB server showing the main browser. Raises BoxError when
        the box does not answer or the main browser is not running."""
        ...

    def open_browsers(self) -> list[str]:
        """The tasks with a browser of their own open now, oldest first."""
        ...

    def status(self) -> dict:
        """{"ready": bool, "browsers": int, "waiting": int, "memory": float}"""
        ...
