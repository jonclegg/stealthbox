"""Who may call: the API token, the console password, and the devices signed in with it.

The API token is a file in the data folder. The console password is a scrypt hash in
another; signing in with it gives that browser its own random cookie, good for
`device_days` on the Host it signed in through. Only a hash of each cookie is kept, so a
copy of the devices file signs nobody in.

Wrong passwords count per visitor: after `sign_in_tries` that visitor waits
`sign_in_lockout_seconds`; `sign_in_tries_everyone` from everyone within that time stop
all sign-in for as long. A share address is public (certificate logs list it), so one
stranger's guesses lock out only that stranger; the cap on everyone's guesses together
still bounds guessing from many addresses. A new password lifts both locks.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import re
import secrets
import threading
from collections.abc import Callable
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from aiohttp import web

from stealthbox.config import Config
from stealthbox.data import Data, write_private

logger = logging.getLogger("stealthbox.api")
COOKIE_NAME = "stealthbox_console"
# Refused anywhere in a password, whatever its length.
GUESSABLE = ("password", "stealthbox", "qwerty", "123456", "abcdef", "letmein", "iloveyou")
SCRYPT_BLOCK_SIZE, SCRYPT_PARALLELISM = 8, 1
SYSTEMS = (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Macintosh", "Mac"),
           ("Windows", "Windows"), ("CrOS", "ChromeOS"), ("Linux", "Linux"))
BROWSERS = (("Edg", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("FxiOS", "Firefox"),
            ("CriOS", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari"))


class SignInRefused(Exception):
    """A wrong password, or a visitor locked out. The message is what to tell the person."""

    def __init__(self, message: str, locked: bool):
        super().__init__(message)
        self.locked = locked


class ApiToken:
    """The token callers send as `Authorization: Bearer`. Made on the first start, and handed
    to the data folder's owner on every start: on a Linux host the box writes it as root, and
    a program of the owner's on that computer could not read the token it calls the API with.
    Still 0600, so the browser's user (uid 1500) cannot."""

    def __init__(self, data: Data):
        if data.api_token.exists():
            self.value = data.api_token.read_text().strip()
            if not self.value:
                raise ValueError(f"{data.api_token} is empty: delete it and a new token is made on the next start")
        else:
            self.value = secrets.token_urlsafe(32)
            write_private(data.api_token, (self.value + "\n").encode())
        refused = data.hand_to_owner(PurePosixPath(data.api_token.name))
        if refused is not None:
            # The API still works through `stealthbox`, which reads the token in the box.
            logger.warning("the API token could not be handed to the data folder's owner: %s", refused)

    def accepts(self, authorization: str | None) -> bool:
        scheme, _, given = (authorization or "").partition(" ")
        return scheme == "Bearer" and hmac.compare_digest(given.strip().encode(errors="replace"),
                                                           self.value.encode())


def strength(password: str, min_length: int) -> tuple[int, str]:
    """0 to 4 and the words the meter shows. The page's script (pages/password.html) runs the
    same rules, and a test holds the two together."""
    lowered = password.lower()
    if len(password) < min_length:
        return 0, f"Too short: at least {min_length} characters"
    if len(set(lowered)) < 5 or any(word in lowered for word in GUESSABLE):
        return 0, "Too easy to guess"
    pool = sum(size for pattern, size in ((r"[a-z]", 26), (r"[A-Z]", 26), (r"[0-9]", 10), (r"[^A-Za-z0-9]", 33))
               if re.search(pattern, password))
    bits = len(password) * math.log2(pool)
    if bits < 50:
        return 1, "Weak: make it longer, or mix in capitals, numbers and symbols"
    if bits < 65:
        return 2, "Fair"
    if bits < 85:
        return 3, "Strong"
    return 4, "Very strong"


def password_refusal(password: str, again: str, config: Config) -> str | None:
    """Why `password` cannot be the console password, or None when it can."""
    if password != again:
        return "The two passwords don't match."
    score, words = strength(password, config.password_min_length)
    if score < config.password_min_strength:
        return f"That password is too weak ({words.split(':')[0].lower()})."
    return None


class ConsolePassword:
    def __init__(self, data: Data, config: Config, clock: Callable[[], float]):
        self.path = data.console_password
        self.config = config
        self.clock = clock
        self.lock = threading.Lock()
        # Per visitor: wrong passwords since its last lock or right one, and when its lock ends.
        self.failures: dict[str, int] = {}
        self.locked_until: dict[str, float] = {}
        # Everyone's wrong passwords in the last lockout period, and the lock on everyone.
        self.recent: list[float] = []
        self.everyone_locked_until = 0.0

    def is_set(self) -> bool:
        return self.path.exists()

    def set(self, password: str) -> None:
        """Store a password already checked with `password_refusal`, and lift every lock."""
        salt = secrets.token_bytes(16)
        cost = self.config.password_scrypt_n
        digest = self._hash(password, salt, cost)
        record = {"scrypt_n": cost, "salt": salt.hex(), "hash": digest.hex()}
        write_private(self.path, (json.dumps(record) + "\n").encode())
        with self.lock:
            self.failures, self.locked_until, self.recent = {}, {}, []
            self.everyone_locked_until = 0.0

    def check(self, password: str, visitor: str) -> None:
        """Return if the password is right. Otherwise raise SignInRefused saying what to tell
        the person. A locked visitor is refused before the password is looked at."""
        lockout = self.config.sign_in_lockout_seconds
        minutes = math.ceil(lockout / 60)
        with self.lock:
            now = self.clock()
            self.locked_until = {who: until for who, until in self.locked_until.items() if until > now}
            wait = max(self.everyone_locked_until, self.locked_until.get(visitor, 0.0)) - now
            if wait > 0:
                raise SignInRefused(f"Too many wrong passwords. Try again in {math.ceil(wait / 60)} minutes, "
                                    "or ask for a password reset link (stealthbox password).", locked=True)
            record = json.loads(self.path.read_text())
            digest = self._hash(password, bytes.fromhex(record["salt"]), record["scrypt_n"])
            if hmac.compare_digest(digest.hex(), record["hash"]):
                self.failures.pop(visitor, None)
                return
            self.recent = [at for at in self.recent if at > now - lockout] + [now]
            if len(self.recent) >= self.config.sign_in_tries_everyone:
                self.recent = []
                self.everyone_locked_until = now + lockout
                raise SignInRefused("Wrong password. Too many wrong passwords from everywhere: "
                                    f"sign-in is locked for {minutes} minutes.", locked=True)
            failures = self.failures.pop(visitor, 0) + 1
            if failures >= self.config.sign_in_tries:
                self.locked_until[visitor] = now + lockout
                raise SignInRefused(f"Wrong password. Sign-in is locked for {minutes} minutes.", locked=True)
            self.failures[visitor] = failures
            left = self.config.sign_in_tries - failures
            raise SignInRefused(f"Wrong password. {left} {'try' if left == 1 else 'tries'} left, "
                                f"then sign-in locks for {minutes} minutes.", locked=False)

    @staticmethod
    def _hash(password: str, salt: bytes, cost: int) -> bytes:
        # scrypt needs about 128 * n * r bytes; the default limit is smaller than a real cost.
        return hashlib.scrypt(password.encode(), salt=salt, n=cost, r=SCRYPT_BLOCK_SIZE, p=SCRYPT_PARALLELISM,
                              maxmem=256 * 1024 * 1024)


def describe_device(user_agent: str | None) -> str:
    agent = user_agent or ""
    system = next((name for marker, name in SYSTEMS if marker in agent), "Unknown device")
    browser = next((name for marker, name in BROWSERS if marker in agent), "a browser")
    return f"{system} · {browser}"


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Devices:
    """Browsers signed in to the console, kept in the data folder so a restart keeps them."""

    def __init__(self, data: Data, config: Config, clock: Callable[[], float]):
        self.path = data.devices
        self.seconds = config.device_days * 24 * 3600
        self.clock = clock
        self.lock = threading.Lock()
        self.devices: list[dict] = json.loads(self.path.read_text()) if self.path.exists() else []

    def sign_in(self, host: str, user_agent: str | None) -> str:
        """A new device on `host`. Returns the cookie value, which is never stored."""
        token = secrets.token_urlsafe(32)
        now = self.clock()
        with self.lock:
            self.devices.append({"id": secrets.token_hex(6), "token_sha256": token_hash(token), "host": host,
                                 "label": describe_device(user_agent), "signed_in": now,
                                 "expires": now + self.seconds})
            self._save()
        return token

    def find(self, token: str | None, host: str | None) -> dict | None:
        """The device this cookie belongs to, if it is current and came in through `host`: a
        cookie carried to another address is not valid there."""
        if not token:
            return None
        digest = token_hash(token)
        now = self.clock()
        with self.lock:
            return next((device for device in self.devices
                         if hmac.compare_digest(device["token_sha256"], digest)
                         and device["host"] == host and device["expires"] > now), None)

    def listing(self, current: dict | None) -> list[dict]:
        now = self.clock()
        with self.lock:
            return [{"id": device["id"], "label": device["label"], "host": device["host"],
                     "signed_in": device["signed_in"], "expires": device["expires"],
                     "current": current is not None and device["id"] == current["id"]}
                    for device in sorted(self.devices, key=lambda device: -device["signed_in"])
                    if device["expires"] > now]

    def sign_out(self, device_id: str) -> bool:
        with self.lock:
            kept = [device for device in self.devices if device["id"] != device_id]
            return self._replace(kept)

    def sign_out_host(self, host: str) -> int:
        with self.lock:
            before = len(self.devices)
            self._replace([device for device in self.devices if device["host"] != host])
            return before - len(self.devices)

    def sign_out_everyone(self) -> int:
        with self.lock:
            before = len(self.devices)
            self._replace([])
            return before

    def _replace(self, kept: list[dict]) -> bool:
        changed = len(kept) != len(self.devices)
        self.devices = kept
        self._save()
        return changed

    def _save(self) -> None:
        now = self.clock()
        self.devices = [device for device in self.devices if device["expires"] > now]
        write_private(self.path, (json.dumps(self.devices, indent=2) + "\n").encode())


def hostname_of(host_header: str | None) -> str:
    """The name in a Host header, without its port or brackets."""
    host = (host_header or "").strip().lower()
    if host.startswith("["):
        return host[1:host.find("]")] if "]" in host else host[1:]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def origin_allowed(host_header: str | None, origin: str | None, public_url: str | None) -> bool:
    """Browsers send Origin on every POST and WebSocket, so a page on another site cannot
    borrow a signed-in device's cookie. A request with no Origin is a navigation or not a
    browser at all, and passes."""
    if origin is None:
        return True
    netloc = urlsplit(origin).netloc
    return netloc == host_header or (public_url is not None and netloc == urlsplit(public_url).netloc)


def visitor_of(request: web.Request) -> str:
    """Who is signing in, for the lockout. Through a Cloudflare share the connection is the
    tunnel's, so it is the address its edge saw (Cloudflare sets that header itself);
    otherwise the connection's own. Someone who forges the header still meets the cap on
    everyone's wrong passwords together."""
    if hostname_of(request.host).endswith(".trycloudflare.com"):
        return request.headers.get("Cf-Connecting-Ip") or "share"
    return request.remote or "unknown"
