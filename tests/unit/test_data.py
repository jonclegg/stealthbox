"""The data folder: what a caller is told to open is handed to the folder's owner."""

from __future__ import annotations

import os
from pathlib import PurePosixPath

import pytest

from stealthbox import data as data_module
from stealthbox.data import Data, write_private


def test_what_a_caller_opens_is_handed_to_the_data_folders_owner_and_nothing_else(tmp_path, monkeypatch):
    # On a Linux host the box writes as root into the owner's folder: a smoke screenshot under
    # smoke/ (0755) and <run>/ (0700, root's) could not be opened by the owner it was named to.
    data = Data(tmp_path / "data")
    write_private(data.folder("tasks", "t1") / "log.jsonl", b"{}\n")
    write_private(data.folder("tasks", "t1", "files", "photos") / "front.jpg", b"jpeg")
    write_private(data.model_key, b"sk-or-v1-test\n")
    given = []
    monkeypatch.setattr(data_module.os, "chown", lambda path, uid, gid: given.append((str(path), uid, gid)))
    data.hand_to_owner(PurePosixPath("tasks", "t1", "files"))
    owner = os.stat(data.root)
    root = str(data.root)
    assert sorted(given) == sorted((f"{root}/{path}", owner.st_uid, owner.st_gid) for path in (
        "tasks", "tasks/t1", "tasks/t1/files", "tasks/t1/files/photos", "tasks/t1/files/photos/front.jpg"))
    # A folder not made yet is handed over up to where it ends, and nothing is made.
    given.clear()
    data.hand_to_owner(PurePosixPath("tasks", "t2", "files"))
    assert given == [(f"{root}/tasks", owner.st_uid, owner.st_gid)] and not (data.root / "tasks" / "t2").exists()


def test_only_a_path_inside_the_data_folder_is_handed_over(tmp_path):
    data = Data(tmp_path / "data")
    for outside in ("/", "/s/a.jpg", "smoke/../../etc"):
        with pytest.raises(ValueError):
            data.hand_to_owner(PurePosixPath(outside))
