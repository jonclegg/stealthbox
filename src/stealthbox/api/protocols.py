"""What the API needs from parts built elsewhere, so it is tested with fakes."""

from __future__ import annotations

from typing import Protocol


class Logins(Protocol):
    def save(self, site: str, username: str, password: str) -> None: ...

    def list(self) -> list[dict]:
        """One entry per saved login: `site`, `username` and `when` (seconds, UTC). Never a password."""
        ...

    def forget(self, site: str) -> bool:
        """Delete the site's login. False when there was none."""
        ...


class Smoke(Protocol):
    def start(self, sites: list[str]) -> str:
        """Begin visiting the sites (the default few when the list is empty) and return the smoke test's id."""
        ...

    def get(self, smoke_id: str) -> dict | None:
        """`{"state": "running" | "done", "results": [...]}`, one result per site so far: `site`,
        `reached`, `screenshot` (its path inside the data folder, or None) and `error` (or None).
        None when there is no smoke test with that id."""
        ...
