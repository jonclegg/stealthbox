"""A sandbox that runs the real launcher and installer as subprocesses, with a home folder of its
own and a PATH that holds only fake docker, curl, uname and friends plus the ordinary tools they
need. Nothing here can reach a real container engine, the network, or the real home folder."""

import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[2]
FAKE_TOOL = Path(__file__).with_name("fake_tool.py")

# What the scripts run besides the fakes. A tool left out of here is a tool "not installed". gzip is here
# because GNU tar runs it as a separate program to unpack a .tar.gz (BSD tar on a Mac reads gzip itself).
REAL_TOOLS = ["sh", "awk", "sed", "grep", "cat", "tr", "date", "sleep", "mkdir", "rm", "mv", "cp", "ln", "chmod",
              "cut", "head", "tail", "readlink", "dirname", "basename", "mktemp", "tar", "kill", "wc", "touch",
              "env", "sort", "uniq", "tee", "ls", "find", "stat", "gzip"]
FAKED_TOOLS = ["docker", "curl", "uname", "id", "sudo", "sw_vers", "systemctl", "usermod", "setfacl", "brew", "open",
               "apt-get", "dnf", "service", "tailscale"]
# Set STEALTHBOX_TEST_SHELL=/bin/dash (a full path) to run the scripts under another POSIX shell.
TEST_SHELL = os.environ.get("STEALTHBOX_TEST_SHELL", "").split()
RELEASE = "v2.0.0"
RELEASE_TARBALL_URL = "https://github.com/jonclegg/stealthbox/archive/refs/tags/{release}.tar.gz"
LATEST_URL = "https://github.com/jonclegg/stealthbox/releases/tag/{release}"
ANSI = "\x1b["


@dataclass
class Outcome:
    code: int
    stdout: str
    stderr: str
    seconds: float

    def json(self) -> dict:
        """The one JSON object on stdout; anything else on stdout makes this fail."""
        value = json.loads(self.stdout)
        assert isinstance(value, dict)
        return value

    def needs_line(self) -> str | None:
        for line in self.stderr.splitlines():
            if line.startswith("STEALTHBOX_NEEDS: "):
                return line.split(": ", 1)[1]
        return None


@dataclass
class Sandbox:
    root: Path
    environment: dict = field(default_factory=dict)

    def __post_init__(self):
        self.home = self.root / "home"
        self.state = self.root / "state"
        self.fake_bin = self.root / "fake-bin"
        self.base_bin = self.root / "base-bin"
        self.applications = self.root / "Applications"
        self.bin_dir = self.root / "bin-dir"
        self.drm = self.root / "drm"
        for folder in (self.home, self.state, self.fake_bin, self.base_bin, self.applications):
            folder.mkdir(parents=True)
        for tool in REAL_TOOLS:
            found = TEST_SHELL[0] if tool == "sh" and TEST_SHELL else shutil.which(tool)
            assert found, f"the tests need {tool} on this computer"
            (self.base_bin / tool).symlink_to(found)
        for tool in FAKED_TOOLS:
            self.install_fake(tool)
        self.home_dir = self.home / ".stealthbox2"
        self.app = self.home_dir / "app"
        self.container = "stealthbox2"
        self.environment = {
            "HOME": str(self.home), "PATH": f"{self.fake_bin}:{self.base_bin}", "FAKE_STATE": str(self.state),
            "STEALTHBOX_APPLICATIONS_DIR": str(self.applications), "STEALTHBOX_BIN_DIR": str(self.bin_dir),
            "STEALTHBOX_DRM_DIR": str(self.drm), "STEALTHBOX_BREW_DIRS": str(self.root / "no-brew-here"), "STEALTHBOX_POLL_SECONDS": "0.05", "STEALTHBOX_TICK_SECONDS": "0.01",
            "FAKE_ID_U": "1000", "STEALTHBOX_START_SECONDS": "20", "STEALTHBOX_COMMAND_SECONDS": "10", "LANG": "C",
        }
        self.scenario = {}

    def install_fake(self, tool: str):
        wrapper = self.fake_bin / tool
        wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_TOOL}" {tool} "$@"\n')
        wrapper.chmod(0o755)

    def remove_tool(self, tool: str):
        for folder in (self.fake_bin, self.base_bin):
            (folder / tool).unlink(missing_ok=True)

    def script(self, **rules):
        """Add scenario rules: script(docker={"info": {"exit": 1}})."""
        for tool, value in rules.items():
            if isinstance(value, dict) and isinstance(self.scenario.get(tool), dict):
                self.scenario[tool].update(value)
            else:
                self.scenario[tool] = value
        (self.state / "scenario.json").write_text(json.dumps(self.scenario))

    # ------------------------------------------------------------ an installed app

    def install_app(self, release: str | None = RELEASE):
        """What the installer leaves in ~/.stealthbox2/app, made from this repository's files."""
        self.app.mkdir(parents=True)
        self.copy_release_files(self.app)
        if release:
            (self.app / ".release").write_text(release + "\n")
        return self.app / "bin" / "stealthbox"

    def copy_release_files(self, destination: Path):
        (destination / "bin").mkdir(parents=True, exist_ok=True)
        (destination / "box").mkdir(exist_ok=True)
        for name in ("bin/stealthbox", "install.sh"):
            shutil.copy2(REPOSITORY / name, destination / name)
        for name in ("box/compose.yml", "box/.env.example"):
            shutil.copy2(REPOSITORY / name, destination / name)
        shutil.copytree(REPOSITORY / "box" / "intel-pci", destination / "box" / "intel-pci")

    def release_tarball(self, release: str = RELEASE, marker: str = "") -> Path:
        """A tarball like GitHub's archive of a tag: one top folder holding the repository."""
        top = self.root / "tarball" / f"stealthbox-{release.lstrip('v')}"
        if top.exists():
            shutil.rmtree(top)
        top.mkdir(parents=True)
        self.copy_release_files(top)
        (top / "MARKER").write_text(marker or release)
        path = self.root / f"{release}.tar.gz"
        with tarfile.open(path, "w:gz") as archive:
            archive.add(top, arcname=top.name)
        return path

    def publish_release(self, release: str = RELEASE, latest: bool = True):
        tarball = self.release_tarball(release)
        files = self.scenario.get("curl_files", {})
        files[RELEASE_TARBALL_URL.format(release=release)] = {"path": str(tarball)}
        self.script(curl_files=files)
        if latest:
            self.script(latest_redirect=LATEST_URL.format(release=release))

    def install(self) -> Outcome:
        """Run the real installer; a failed install fails here, with its output, not later as a launcher that
        is not there."""
        outcome = self.installer("--json")
        assert outcome.code == 0, f"the installer failed (exit {outcome.code}):\n{outcome.stdout}\n{outcome.stderr}"
        return outcome

    def give_a_gpu(self, driver: str):
        device = self.drm / "renderD128" / "device"
        driver_folder = self.root / "bus" / "drivers" / driver
        driver_folder.mkdir(parents=True)
        device.mkdir(parents=True)
        (device / "driver").symlink_to(driver_folder)

    # ------------------------------------------------------------ running things

    def run(self, command: list[str], extra_environment: dict | None = None, timeout: float = 60,
            stdin=subprocess.DEVNULL) -> Outcome:
        environment = {**self.environment, **(extra_environment or {})}
        started = time.monotonic()
        finished = subprocess.run(command, capture_output=True, text=True, env=environment, timeout=timeout,
                                  stdin=stdin, cwd=self.root)
        return Outcome(finished.returncode, finished.stdout, finished.stderr, time.monotonic() - started)

    def launcher(self, *arguments: str, extra_environment: dict | None = None, **keywords) -> Outcome:
        return self.run([*TEST_SHELL, str(self.app / "bin" / "stealthbox"), *arguments], extra_environment, **keywords)

    def installer(self, *arguments: str, extra_environment: dict | None = None, **keywords) -> Outcome:
        return self.run([*(TEST_SHELL or ["sh"]), str(REPOSITORY / "install.sh"), *arguments], extra_environment, **keywords)

    def calls(self, tool: str | None = None, startswith: list[str] | None = None) -> list[dict]:
        path = self.state / "calls.jsonl"
        entries = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [entry for entry in entries
                if (tool is None or entry["tool"] == tool)
                and (startswith is None or entry["argv"][:len(startswith)] == startswith)]

    def snapshot(self) -> list[str]:
        """Every path under the home folder, to see that nothing was changed."""
        return sorted(str(path.relative_to(self.home)) for path in self.home.rglob("*"))


@pytest.fixture
def sandbox(tmp_path) -> Sandbox:
    return Sandbox(tmp_path)


def assert_no_colour(outcome: Outcome):
    assert ANSI not in outcome.stdout and ANSI not in outcome.stderr
