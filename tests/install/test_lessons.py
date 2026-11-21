"""Every test the lessons document names exists, so a renamed or deleted test cannot leave a lesson unguarded."""

import re

from tests.install.conftest import REPOSITORY


def test_every_test_the_lessons_name_exists():
    lessons = (REPOSITORY / "docs" / "lessons" / "install.md").read_text()
    sources = "\n".join(path.read_text() for path in (REPOSITORY / "tests").rglob("test_*.py"))
    names = {name for name in re.findall(r"`(test_[a-z0-9_]+)(?:\.\.\.)?`", lessons) if not name.endswith("_")}
    names |= {name.rstrip("_") for name in re.findall(r"`(test_[a-z0-9_]+)\.\.\.`", lessons)}
    assert names, "the lessons name no test"
    missing = sorted(name for name in names if f"def {name}" not in sources)
    # A name cut short with "..." is a prefix of the test it means.
    prefixes = {name for name in missing if re.search(rf"def {re.escape(name)}\w*", sources)}
    assert not (set(missing) - prefixes), sorted(set(missing) - prefixes)
