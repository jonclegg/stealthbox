"""Shared by every test: the closed bot-check module is imported from its source here,
with its guidance embedded first (the image installs it compiled), and the one Playwright
of a run."""

import subprocess
import sys
from pathlib import Path

import pytest
from patchright.sync_api import sync_playwright

CLOSED = Path(__file__).resolve().parent.parent / "closed"
subprocess.run([sys.executable, str(CLOSED / "embed_guidance.py")], check=True)
if str(CLOSED) not in sys.path:
    sys.path.insert(0, str(CLOSED))


@pytest.fixture(scope="session")
def playwright():
    """One Playwright for the whole run. Sync Playwright allows one at a time on a thread,
    and a folder's session fixtures last to the end of the run: a second, for another
    folder, fails to start while the first is still open."""
    with sync_playwright() as running:
        yield running
