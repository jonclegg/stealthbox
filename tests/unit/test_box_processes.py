import os
import sys
import time

from stealthbox.box import processes

# Prints its helper's pid, then sleeps; the helper ignores SIGTERM.
GROUP = """
import os, signal, sys, time
child = os.fork()
if child == 0:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(60)
    os._exit(0)
print(child, flush=True)
time.sleep(60)
"""


def gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def test_stop_group_kills_a_helper_that_ignores_sigterm(tmp_path):
    log = tmp_path / "log"
    process = processes.start([sys.executable, "-c", GROUP], log=log)
    deadline = time.monotonic() + 10
    while not log.read_text().strip() and time.monotonic() < deadline:
        time.sleep(0.05)
    helper = int(log.read_text())
    processes.stop_group(process, seconds=0.5)
    assert process.returncode is not None
    deadline = time.monotonic() + 5
    while not gone(helper) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert gone(helper)


def test_stop_group_of_a_process_that_has_ended_returns(tmp_path):
    process = processes.start([sys.executable, "-c", "pass"])
    process.wait(timeout=10)
    processes.stop_group(process, seconds=0.5)
