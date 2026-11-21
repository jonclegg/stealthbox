"""The data folder: what a caller is told to open is handed to the folder's owner."""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath

import pytest

from stealthbox import data as data_module
from stealthbox.data import Data, write_private


def as_root(monkeypatch) -> list:
    """The box as root, with a data folder someone else owns: what it hands over, recorded."""
    given = []

    def chown(path, uid, gid, *, follow_symlinks=True):
        assert follow_symlinks is False, f"{path} was handed over through a symlink"
        given.append((str(path), uid, gid))
    monkeypatch.setattr(data_module.os, "chown", chown)
    monkeypatch.setattr(data_module.os, "geteuid", lambda: 0)
    return given


def test_what_a_caller_opens_is_handed_to_the_data_folders_owner_and_nothing_else(tmp_path, monkeypatch):
    # On a Linux host the box writes as root into the owner's folder: a smoke screenshot under
    # smoke/ (0755) and <run>/ (0700, root's) could not be opened by the owner it was named to.
    data = Data(tmp_path / "data")
    write_private(data.folder("tasks", "t1") / "log.jsonl", b"{}\n")
    write_private(data.folder("tasks", "t1", "files", "photos") / "front.jpg", b"jpeg")
    write_private(data.model_key, b"sk-or-v1-test\n")
    given = as_root(monkeypatch)
    assert data.hand_to_owner(PurePosixPath("tasks", "t1", "files")) is None
    owner = os.stat(data.root)
    root = str(data.root)
    assert sorted(given) == sorted((f"{root}/{path}", owner.st_uid, owner.st_gid) for path in (
        "tasks", "tasks/t1", "tasks/t1/files", "tasks/t1/files/photos", "tasks/t1/files/photos/front.jpg"))
    # A folder not made yet is handed over up to where it ends, and nothing is made.
    given.clear()
    assert data.hand_to_owner(PurePosixPath("tasks", "t2", "files")) is None
    assert given == [(f"{root}/tasks", owner.st_uid, owner.st_gid)] and not (data.root / "tasks" / "t2").exists()


def test_only_a_path_inside_the_data_folder_is_handed_over(tmp_path):
    data = Data(tmp_path / "data")
    for outside in ("/", "/s/a.jpg", "smoke/../../etc"):
        with pytest.raises(ValueError):
            data.hand_to_owner(PurePosixPath(outside))


def test_a_symlink_in_what_is_handed_over_is_never_followed(tmp_path, monkeypatch):
    """A link the box did not mean to hand out: its target, a file or a folder, stays the box's."""
    data = Data(tmp_path / "data")
    elsewhere = tmp_path / "elsewhere"
    write_private(Path(elsewhere.mkdir() or elsewhere) / "secret.txt", b"box's\n")
    files = data.folder("tasks", "t1", "files")
    (files / "link.txt").symlink_to(elsewhere / "secret.txt")
    (files / "linked-folder").symlink_to(elsewhere, target_is_directory=True)
    given = as_root(monkeypatch)
    assert data.hand_to_owner(PurePosixPath("tasks", "t1", "files")) is None
    handed = {path for path, _, _ in given}
    assert f"{files}/link.txt" in handed and f"{files}/linked-folder" in handed
    assert not any(path.startswith(str(elsewhere)) for path in handed), handed


def test_a_files_folder_that_is_a_symlink_hands_over_nothing_inside_it(tmp_path, monkeypatch):
    data = Data(tmp_path / "data")
    elsewhere = tmp_path / "elsewhere"
    write_private(Path(elsewhere.mkdir() or elsewhere) / "secret.txt", b"box's\n")
    data.folder("tasks", "t1")
    (data.root / "tasks" / "t1" / "files").symlink_to(elsewhere, target_is_directory=True)
    given = as_root(monkeypatch)
    data.hand_to_owner(PurePosixPath("tasks", "t1", "files"))
    assert not any(path.startswith(str(elsewhere)) or path.endswith("secret.txt") for path, _, _ in given), given


def test_a_change_the_system_refuses_is_said_and_not_raised(tmp_path, monkeypatch):
    data = Data(tmp_path / "data")
    write_private(data.folder("tasks", "t1", "files") / "a.csv", b"x\n")
    monkeypatch.setattr(data_module.os, "geteuid", lambda: 0)

    def refuse(path, uid, gid, *, follow_symlinks=True):
        raise PermissionError(1, "Operation not permitted", str(path))
    monkeypatch.setattr(data_module.os, "chown", refuse)
    assert data.hand_to_owner(PurePosixPath("tasks", "t1", "files")) == "Operation not permitted"


def test_nothing_is_handed_over_unless_the_box_runs_as_root(tmp_path, monkeypatch):
    data = Data(tmp_path / "data")
    write_private(data.folder("tasks", "t1", "files") / "a.csv", b"x\n")
    monkeypatch.setattr(data_module.os, "chown", lambda *arguments, **options: pytest.fail("chown as non-root"))
    monkeypatch.setattr(data_module.os, "geteuid", lambda: 1000)
    assert data.hand_to_owner(PurePosixPath("tasks", "t1", "files")) is None
