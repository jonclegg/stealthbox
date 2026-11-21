"""The logins Stealthbox signs in to sites with, kept encrypted.

The user saves a site's login on a one-time page, or Stealthbox makes one when it signs up
for an account; a run types it into the site's form (agent/secrets.py) and the model never
sees the password.

Logins live in <data>/logins.enc, encrypted with AES-256-GCM under a random key in
<data>/logins.key. Both are the owner's alone (0600). The key beside the file keeps a copy
of logins.enc on its own (a backup, a synced folder) unreadable; whoever can read the whole
data folder can read the logins, as they can use the signed-in browser profile already.
"""

from __future__ import annotations

import json
import secrets
import string
import threading
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlparse

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from stealthbox.data import Data, write_private

KEY_BYTES = 32
NONCE_BYTES = 12
PASSWORD_LENGTH = 16
# Symbols nearly every site takes: a shop allows only $ ! # & @ ? % =, and refused a
# password with + in it (its confirm field stayed disabled, 16.11.2026).
PASSWORD_SYMBOLS = "!#$%?@"


class LoginsError(Exception):
    """The logins file or its key cannot be used."""


class LoginSaved(Exception):
    """A new account's password would replace a login saved for another account."""


def _key(key_path: Path) -> bytes:
    if not key_path.exists():
        write_private(key_path, secrets.token_bytes(KEY_BYTES))
    key = key_path.read_bytes()
    if len(key) != KEY_BYTES:
        raise LoginsError(f"{key_path} is not a {KEY_BYTES}-byte key")
    return key


def read_sealed(path: Path, key_path: Path):
    """The JSON value in `path`, encrypted under the key in `key_path`; {} when there is no file."""
    if not path.exists():
        return {}
    blob = path.read_bytes()
    return json.loads(AESGCM(_key(key_path)).decrypt(blob[:NONCE_BYTES], blob[NONCE_BYTES:], None))


def write_sealed(path: Path, key_path: Path, value) -> None:
    """Encrypt `value` as JSON into `path` (0600), under the key in `key_path`, made on first use."""
    nonce = secrets.token_bytes(NONCE_BYTES)
    write_private(path, nonce + AESGCM(_key(key_path)).encrypt(nonce, json.dumps(value).encode(), None))


def strong_password() -> str:
    """Letters of both cases, digits and a symbol, at least one of each: what sign-up forms
    ask for. Sixteen long, about 100 bits: some sites allow no more."""
    groups = (string.ascii_lowercase, string.ascii_uppercase, string.digits, PASSWORD_SYMBOLS)
    every = "".join(groups)
    while True:
        password = "".join(secrets.choice(every) for _ in range(PASSWORD_LENGTH))
        if all(any(character in group for character in password) for group in groups):
            return password


class Logins:
    """Saved site logins, by site (example.com), encrypted at rest. Safe across threads."""

    def __init__(self, data: Data, clock: Callable[[], float] = time.time):
        self.path = data.logins
        self.key_path = data.logins_key
        self.clock = clock
        self.lock = threading.Lock()

    def _read(self) -> dict:
        return read_sealed(self.path, self.key_path)

    def _write(self, logins: dict) -> None:
        write_sealed(self.path, self.key_path, logins)

    def get(self, site: str) -> tuple[str, str] | None:
        """(username, password) for `site`, or None."""
        with self.lock:
            login = self._read().get(site)
        return (login["username"], login["password"]) if login else None

    def save(self, site: str, username: str, password: str) -> None:
        """Save `site`'s login. One it replaces for another username is kept in "previous",
        so an account made earlier (a sign-up with another address) keeps its password."""
        with self.lock:
            logins = self._read()
            logins[site] = self._replacing(logins.get(site), username, password)
            self._write(logins)

    def new_password(self, site: str, username: str) -> tuple[str, bool]:
        """The password for a new `username` account on `site`: the one already saved for that
        username (a confirm field, or a sign-up tried again), else a new strong one, saved
        before it is typed so a sign-up that goes through never loses it. One lock around
        both, so two sign-ups at once cannot save different passwords. Returns (password,
        whether it was made just now). A login saved for another account is never replaced:
        it may be the owner's own, and only the owner decides to give it up."""
        with self.lock:
            logins = self._read()
            old = logins.get(site)
            if old and old["username"] == username:
                return old["password"], False
            if old:
                raise LoginSaved(f"a login for another account on {site} is already saved")
            password = strong_password()
            logins[site] = self._replacing(None, username, password)
            self._write(logins)
            return password, True

    def _replacing(self, old: dict | None, username: str, password: str) -> dict:
        previous = list(old.get("previous", [])) if old else []
        if old and old["username"] != username:
            previous.append({key: old[key] for key in ("username", "password", "when")})
        return {"username": username, "password": password, "when": self.clock(), "previous": previous}

    def forget(self, site: str) -> bool:
        """Delete `site`'s login; False if there was none."""
        with self.lock:
            logins = self._read()
            if logins.pop(site, None) is None:
                return False
            self._write(logins)
            return True

    def site_for(self, url: str) -> str | None:
        """The saved site `url` is on (www.example.com is on example.com), or None: the longest
        saved site the host is or is under, so costco.com.evil.example is not costco.com."""
        host = (urlparse(url or "").hostname or "").lower()
        with self.lock:
            saved = self._read()
        matches = [site for site in saved if host == site or host.endswith("." + site)]
        return max(matches, key=len) if matches else None

    def list(self) -> list[dict]:
        """Each saved login without its password: site, username, `when` it was saved (seconds, UTC)."""
        with self.lock:
            logins = self._read()
        return [{"site": site, "username": login["username"], "when": login["when"]}
                for site, login in sorted(logins.items())]
