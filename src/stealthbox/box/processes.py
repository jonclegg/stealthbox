"""The box's long-lived processes, whether this process started them or took them up
after a restart: X servers, window managers, RFB servers and browsers.

Each runs in a session of its own, so a signal to the control server's process group
does not reach it, and it outlives a control server that dies. A restarted control
server takes the ones still running back up (AdoptedProcess) from its record.
"""

from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Protocol


class Process(Protocol):
    pid: int
    args: list[str]

    def poll(self) -> int | None: ...
    def terminate(self) -> None: ...
    def kill(self) -> None: ...
    def wait(self, timeout: float | None = None) -> int: ...


def start(argv: list[str], environment: dict[str, str] | None = None, log: Path | None = None,
          stdin: int | None = subprocess.DEVNULL) -> subprocess.Popen:
    """Start a process in its own session, its output to `log` (or this process's)."""
    output = open(log, "ab") if log is not None else None
    try:
        return subprocess.Popen(argv, env=environment, stdin=stdin, stdout=output or subprocess.DEVNULL,
                                stderr=output, start_new_session=True)
    finally:
        if output is not None:
            output.close()


def command_line(pid: int) -> list[str] | None:
    """A running process's arguments; None once it has gone or is a zombie."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        if state == "Z":
            return None
        return Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace").split("\0")[:-1]
    except (FileNotFoundError, ProcessLookupError, IndexError):
        return None


class AdoptedProcess:
    """A process an earlier control server started and this one took up. It is not this
    process's child, so it is watched through /proc; PID 1 (tini) reaps it."""

    def __init__(self, pid: int, args: list[str]):
        self.pid = pid
        self.args = args
        self.returncode: int | None = None

    @classmethod
    def find(cls, pid: int, args: list[str]) -> AdoptedProcess | None:
        """The process `pid`, if it runs and its command line holds every one of `args`
        (a pid can have been reused by another process)."""
        arguments = command_line(pid)
        if arguments is None or not set(args) <= set(arguments):
            return None
        return cls(pid, args)

    def poll(self) -> int | None:
        if self.returncode is None and command_line(self.pid) is None:
            self.returncode = -1
        return self.returncode

    def terminate(self) -> None:
        self._signal(signal.SIGTERM)

    def kill(self) -> None:
        self._signal(signal.SIGKILL)

    def wait(self, timeout: float | None = None) -> int:
        deadline = None if timeout is None else time.monotonic() + timeout
        while self.poll() is None:
            if deadline is not None and time.monotonic() > deadline:
                raise subprocess.TimeoutExpired(f"pid {self.pid}", timeout)
            time.sleep(0.05)
        return self.returncode

    def _signal(self, number: int) -> None:
        try:
            os.kill(self.pid, number)
        except ProcessLookupError:
            self.returncode = -1


def stop(process: Process, seconds: float = 5.0) -> None:
    """SIGTERM, then SIGKILL if it has not gone after `seconds`."""
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=seconds)
