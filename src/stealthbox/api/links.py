"""One-time links: the single way a person types a secret that must not pass through an agent.

A link is a random code good for `link_seconds` and for one use, however many requests
race for it. Three kinds share the mechanism: `key` (paste the OpenRouter key), `password`
(set or reset the console password) and `login` (save one site's username and password).
"""

from __future__ import annotations

import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass

KEY, PASSWORD, LOGIN = "key", "password", "login"
KINDS = (KEY, PASSWORD, LOGIN)


@dataclass(frozen=True)
class Link:
    code: str
    kind: str
    site: str | None            # the one site a login link is for
    expires: float


class Links:
    def __init__(self, seconds: float, clock: Callable[[], float]):
        self.seconds = seconds
        self.clock = clock
        self.lock = threading.Lock()
        self.links: dict[str, Link] = {}

    def issue(self, kind: str, site: str | None) -> Link:
        if kind not in KINDS:
            raise ValueError(f"a link is one of {', '.join(KINDS)}")
        if (kind == LOGIN) != (site is not None):
            raise ValueError("a login link names its site, and the others do not")
        link = Link(code=secrets.token_urlsafe(16), kind=kind, site=site, expires=self.clock() + self.seconds)
        with self.lock:
            self._forget_expired()
            self.links[link.code] = link
        return link

    def peek(self, code: str) -> Link | None:
        """The link, if it is still good. Looking does not use it up."""
        with self.lock:
            self._forget_expired()
            return self.links.get(code)

    def take(self, code: str) -> Link | None:
        """Use the link up: the link for exactly one caller while it is good, however many race."""
        with self.lock:
            self._forget_expired()
            return self.links.pop(code, None)

    def void(self) -> None:
        """Every link given out stops working: a new password leaves no older link able to set one."""
        with self.lock:
            self.links.clear()

    def _forget_expired(self) -> None:
        now = self.clock()
        self.links = {code: link for code, link in self.links.items() if link.expires > now}
