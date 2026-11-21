"""The tests in tests/box run only inside the built image. These hold them to what was
learned running them there the first time (docs/lessons/box.md, "Running the image")."""

from __future__ import annotations

from pathlib import Path

BOX_TESTS = Path(__file__).resolve().parents[1] / "box"


def test_box_tests_read_the_pages_own_world():
    """Patchright evaluates in an isolated world unless told otherwise: there the events
    page's `recorded` was not defined, and a page's own globals are not what it sees."""
    for path in BOX_TESTS.glob("*.py"):
        for line in path.read_text().splitlines():
            if ".evaluate(" in line:
                assert path.name == "box_support.py" and "isolated_context=False" in line, f"{path.name}: {line.strip()}"


def test_chromes_proc_entries_are_read_as_the_browser_user_and_group():
    """Root in the box has no CAP_SYS_PTRACE, and the kernel compares gids as well as
    uids: Chrome's /proc/<pid>/environ was "Permission denied" to root and to the
    browser's uid with root's groups."""
    text = (BOX_TESTS / "test_processes.py").read_text()
    assert 'user="browser", group="browser", extra_groups=[]' in text
    assert 'Path(f"/proc/{pid}/environ")' not in text and "os.readlink" not in text
