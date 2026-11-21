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

Everything under it is private to the owner: folders 0700, files 0600. What a caller is told
to open (a task's files, a smoke test's screenshots) is handed to the data folder's owner.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path, PurePosixPath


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
    def notes(self) -> Path:
        return self.folder("notes")

    def task(self, task_id: str) -> Path:
        return self.folder("tasks", task_id)

    def folder(self, *parts: str) -> Path:
        path = self.root.joinpath(*parts)
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        return path

    def hand_to_owner(self, relative: PurePosixPath) -> str | None:
        """Give a path a caller is told to open, the folders above it in the data folder and
        everything in it to the data folder's owner, so it opens on the computer running the
        box; called when it is written. On a Linux host the box writes as root into a folder
        mounted from the owner's home, and the owner could open neither the folders (0700,
        root's) nor the files (first run in a container); Docker Desktop and OrbStack make them
        the owner's already. The rest of the data folder stays the box's. A symlink is handed
        over itself, never what it points at, and never descended into. Returns why the system
        refused, or None."""
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"{relative} is not a path inside the data folder")
        owner = self.root.stat()
        if os.geteuid() != 0 or owner.st_uid == 0:
            return None
        paths = []
        path = self.root
        for part in relative.parts:
            path = path / part
            if not os.path.lexists(path):
                break
            paths.append(path)
        else:
            if path.is_dir() and not path.is_symlink():
                for folder, folders, files in os.walk(path):
                    paths.extend(Path(folder, name) for name in folders + files)
        try:  # the mount may refuse it
            for path in paths:
                os.chown(path, owner.st_uid, owner.st_gid, follow_symlinks=False)
        except OSError as error:
            return error.strerror or str(error)
        return None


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
