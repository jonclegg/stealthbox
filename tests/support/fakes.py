"""Stand-ins for the parts the API meets but does not own, shared by the API tests and the
client's tests: saved logins, the smoke test, and the cloudflared program."""

from __future__ import annotations

import stat
import sys
from pathlib import Path

SHARE_ADDRESS = "https://fake-name-here.trycloudflare.com"
CLOUDFLARED_OUTPUT = ("INF Requesting new quick Tunnel", f"INF |  {SHARE_ADDRESS}  |")
SMOKE_RESULT = {"site": "example.com", "reached": True, "screenshot": "/data/smoke/1/example.com.jpg",
                "error": None}


class FakeLogins:
    def __init__(self):
        self.saved: dict[str, dict] = {}

    def save(self, site: str, username: str, password: str) -> None:
        self.saved[site] = {"site": site, "username": username, "password": password, "when": 1_700_000_000.0}

    def list(self) -> list[dict]:
        return [{"site": entry["site"], "username": entry["username"], "when": entry["when"]}
                for entry in self.saved.values()]

    def forget(self, site: str) -> bool:
        return self.saved.pop(site, None) is not None


class FakeSmoke:
    """Every smoke test it starts reports `results`, after saying `running` for `polls_before_done` reads."""

    def __init__(self):
        self.started: list[list[str]] = []
        self.results: list[dict] = [SMOKE_RESULT]
        self.polls_before_done = 0
        self.polls: dict[str, int] = {}

    def start(self, sites: list[str]) -> str:
        self.started.append(sites)
        smoke_id = f"smoke-{len(self.started)}"
        self.polls[smoke_id] = 0
        return smoke_id

    def get(self, smoke_id: str) -> dict | None:
        if smoke_id not in self.polls:
            return None
        self.polls[smoke_id] += 1
        if self.polls[smoke_id] <= self.polls_before_done:
            return {"state": "running", "results": []}
        return {"state": "done", "results": self.results}


def fake_cloudflared(folder: Path, lines: tuple[str, ...] = CLOUDFLARED_OUTPUT) -> Path:
    """A script that prints what cloudflared prints (to stderr, as it does), then runs until stopped."""
    script = folder / "cloudflared"
    script.write_text(f"""#!{sys.executable}
import sys, time
# Written first: a test reads it as soon as the address is out.
open(__file__ + ".arguments", "a").write(" ".join(sys.argv[1:]) + "\\n")
for line in {list(lines)!r}:
    print(line, file=sys.stderr, flush=True)
time.sleep(60)
""")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script
