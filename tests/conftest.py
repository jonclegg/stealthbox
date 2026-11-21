"""Shared by every test: the closed bot-check module is imported from its source here,
with its guidance embedded first. (The image installs it compiled.)"""

import subprocess
import sys
from pathlib import Path

CLOSED = Path(__file__).resolve().parent.parent / "closed"
subprocess.run([sys.executable, str(CLOSED / "embed_guidance.py")], check=True)
if str(CLOSED) not in sys.path:
    sys.path.insert(0, str(CLOSED))
