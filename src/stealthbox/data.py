"""The data folder: where each thing is kept, and the only code that writes files there.

    api-token            the API token (0600)
    model-key            the OpenRouter key (0600)
    console-password     the console password's hash (0600)
    devices.json         browsers signed in to the console (0600)
    logins.enc, logins.key   saved logins, encrypted, and their key (0600)
    tasks/<id>/log.jsonl     a task's log (0600)
    tasks/<id>/steps.jsonl   its steps
    tasks/<id>/shots/        its screenshots
    tasks/<id>/files/        files it saved
    smoke/<id>/              a smoke test's screenshots, and the agent's steps on any bot check
    notes/general.md, notes/sites/<site>.md, notes/sites/<site>.jsonl   the notebook

Everything under it is private to the owner: folders 0700, files 0600.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


class Data:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)

    @property
    def api_token(self) -> Path:
        return self.root / "api-token"

    @property
    def model_key(self) -> Path:
        return self.root / "model-key"

    @property
    def console_password(self) -> Path:
        return self.root / "console-password"

    @property
    def devices(self) -> Path:
        return self.root / "devices.json"

    @property
    def logins(self) -> Path:
        return self.root / "logins.enc"

    @property
    def logins_key(self) -> Path:
        return self.root / "logins.key"

    @property
    def tasks(self) -> Path:
        return self.folder("tasks")

    @property
    def smoke(self) -> Path:
        return self.folder("smoke")

    @property
    def notes(self) -> Path:
        return self.folder("notes")

    def task(self, task_id: str) -> Path:
        return self.folder("tasks", task_id)

    def folder(self, *parts: str) -> Path:
        path = self.root.joinpath(*parts)
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        return path


def write_private(path: Path, content: bytes) -> None:
    """Replace `path` with `content`, readable by the owner only, all or nothing."""
    path = Path(path)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "wb") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


def append_private_line(path: Path, line: str) -> None:
    """Add one line to `path` and put it on disk before returning."""
    if "\n" in line:
        raise ValueError("a log line cannot hold a line break")
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(descriptor, line.encode() + b"\n")
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
