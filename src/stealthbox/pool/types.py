"""The seam between the API and the browsers."""

from __future__ import annotations

from typing import Protocol


class PoolFull(Exception):
    """No browser can open now: all are in use, or memory is short."""


class NoSuchBrowser(Exception):
    """No open browser has that id."""


class Pool(Protocol):
    # Bots' browsers. A browser the pool does not have open raises NoSuchBrowser.

    def open(self, site: str | None, egress: str | None = None) -> dict:
        """Open a browser for a bot, on `egress` ("direct", "proxy" or a proxy `proxies`
        lists), else on the way out `site` needs; its view. Blocks while it
        opens. Raises PoolFull when none may open now, BoxError when the box failed."""
        ...

    def proxies(self) -> list[dict]:
        """The proxies a bot may name as an egress: [{"egress", "place", "country"}]. Raises
        BoxError when the box, or the owner's proxy directory, could not be asked."""
        ...

    def view(self, key: str) -> dict:
        """{"id", "opened", "url", "title", "held", "helping", "egress"}"""
        ...

    def views(self) -> list[dict]:
        """Every open bot's browser, newest first."""
        ...

    def close_browser(self, key: str) -> None:
        """Close it, its cookies copied back first. Blocks until it has closed."""
        ...

    def take(self, key: str) -> None:
        """The owner takes it over in the console: outside input is refused, and a help run
        working in it holds."""
        ...

    def give(self, key: str) -> None: ...

    def go(self, key: str, url: str) -> None:
        """Send its front page to `url`. Raises BoxError when the browser did not take the command."""
        ...

    def shot(self, key: str) -> bytes:
        """Its screen now, a JPEG at most 640 px wide, waking nothing. Raises SurfaceError when
        the display cannot be read."""
        ...

    def release_clipboard(self, key: str) -> None:
        """Leave the browser's clipboard with no owner, before the console pastes into it.
        Raises SurfaceError when its display cannot be opened."""
        ...

    def viewer(self, key: str) -> str | None:
        """The unix socket of the RFB server showing the browser; None unless it is open. A
        socket answered counts a watcher until `viewer_closed` (a watched browser stays open
        and awake); None counts none."""
        ...

    def viewer_closed(self, key: str) -> None:
        """A live view `viewer` answered has ended."""
        ...

    def screen(self, key: str) -> str | None:
        """The unix socket of the browser's RFB server; None unless it is open. Counts no watcher."""
        ...

    # Help runs

    def run(self, task_id: str, message: int) -> None:
        """Queue a run for one of the task's messages in the task's browser. Returns at once;
        the run reports to the task store (started, then a question or a result)."""
        ...

    def stop(self, task_id: str) -> None:
        """End the task's run in progress; it reports a cancelled result."""
        ...

    def pause(self, task_id: str) -> None:
        """Hold the run after its current step: the user is driving."""
        ...

    def resume(self, task_id: str) -> None: ...

    def close(self, task_id: str) -> None:
        """The task is closed: what its question kept is let go."""
        ...

    def status(self) -> dict:
        """{"ready": bool, "browsers": int, "waiting": int, "memory": float}"""
        ...
