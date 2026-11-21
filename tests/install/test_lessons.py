"""Every test the lessons documents name exists, so a renamed or deleted test cannot leave a lesson unguarded."""

import re

import pytest

from tests.install.conftest import REPOSITORY

LESSONS = sorted((REPOSITORY / "docs" / "lessons").glob("*.md"))


@pytest.mark.parametrize("lessons", LESSONS, ids=[path.stem for path in LESSONS])
def test_every_test_the_lessons_name_exists(lessons):
    text = lessons.read_text()
    sources = "\n".join(path.read_text() for path in (REPOSITORY / "tests").rglob("test_*.py"))
    names = {name for name in re.findall(r"`(test_[a-z0-9_]+)(?:\.\.\.)?`", text) if not name.endswith("_")}
    names |= {name.rstrip("_") for name in re.findall(r"`(test_[a-z0-9_]+)\.\.\.`", text)}
    assert names, "the lessons name no test"
    # A test file named in a path (`tests/box/test_input.py`) or with a test (`test_box_client.py`) is a file.
    files = {path.stem for path in (REPOSITORY / "tests").rglob("test_*.py")}
    missing = sorted(name for name in names if f"def {name}" not in sources and name not in files)
    # A name cut short with "..." is a prefix of the test it means.
    prefixes = {name for name in missing if re.search(rf"def {re.escape(name)}\w*", sources)}
    assert not (set(missing) - prefixes), sorted(set(missing) - prefixes)


def test_every_area_has_its_lessons():
    assert {path.stem for path in LESSONS} == {"agent", "api", "box", "console", "install", "pool"}
