"""Shared by every test: the closed bot-check module, and the one Playwright of a run.

The module's source is private (jonclegg/stealthbox-closed). With STEALTHBOX_CLOSED set to a
checkout of it, the tests import its source, with its guidance embedded first; otherwise they
import the compiled module (the release file the image installs), which CI installs."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from patchright.sync_api import sync_playwright

if os.environ.get("STEALTHBOX_CLOSED"):
    CLOSED = Path(os.environ["STEALTHBOX_CLOSED"]).expanduser().resolve()
    subprocess.run([sys.executable, str(CLOSED / "embed_guidance.py")], check=True)
    if str(CLOSED) not in sys.path:
        sys.path.insert(0, str(CLOSED))
try:
    import stealthbox_botcheck  # noqa: F401
except ImportError as error:
    raise SystemExit("The tests need the bot-check module: set STEALTHBOX_CLOSED to a checkout of "
                     "jonclegg/stealthbox-closed, or install the compiled release file "
                     "(scripts/install-botcheck.sh, Linux and Python 3.12 only).") from error


@pytest.fixture(scope="session")
def playwright():
    """One Playwright for the whole run. Sync Playwright allows one at a time on a thread,
    and a folder's session fixtures last to the end of the run: a second, for another
    folder, fails to start while the first is still open."""
    with sync_playwright() as running:
        yield running
