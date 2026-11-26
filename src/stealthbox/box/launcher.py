"""Start the core: `python -m stealthbox.box.launcher`, a plan on standard input.

The control server prepares everything as root (the persona, the arguments, the
environment, the profile's preferences) and starts this with the plan. It hands the
core its persona config on descriptor 3 (--fury-fp-fd=3), gives the profile to the
browser user, drops to that user and execs the core in this process, so the control
server's handle on it stays valid.

The plan: {"core", "arguments", "config", "environment", "profile", "group"}. Standard
library only, so it starts fast.
"""

from __future__ import annotations

import glob
import json
import os
import pwd
import sys
import tempfile

BROWSER_USER = "browser"
CONFIG_DESCRIPTOR = 3


def hand_over(config: dict) -> None:
    """Give the core its config on descriptor 3. Read to EOF by the core; the file is
    unlinked so nothing else can open it."""
    with tempfile.NamedTemporaryFile("w", delete=False, dir="/tmp", prefix="fury-config-") as handle:
        json.dump(config, handle)
    descriptor = os.open(handle.name, os.O_RDONLY)
    os.unlink(handle.name)
    if descriptor != CONFIG_DESCRIPTOR:
        os.dup2(descriptor, CONFIG_DESCRIPTOR)
        os.close(descriptor)
    os.set_inheritable(CONFIG_DESCRIPTOR, True)


def give_profile(profile: str, uid: int, gid: int) -> None:
    """The profile belongs to the browser user: the control server writes the seed and
    preferences there and copies it for session browsers, as root."""
    os.chown(profile, uid, gid)
    for folder, folders, files in os.walk(profile):
        for name in folders + files:
            os.chown(os.path.join(folder, name), uid, gid, follow_symlinks=False)


def run(plan: dict) -> None:
    """Run the core as the browser user. Run as root, a page driven over CDP read the
    box's secrets (the model key and the API token, mode 600 in the data folder) through
    a file input (DOM.setFileInputFiles), and saved downloads into any folder. The group
    is an answered proxy's, which the WebRTC firewall rules match, when the plan names
    one. The host GPU's device nodes keep the host's group numbers, so those are taken
    from the nodes."""
    user = pwd.getpwnam(BROWSER_USER)
    profile = os.path.realpath(plan["profile"])
    give_profile(profile, user.pw_uid, user.pw_gid)
    hand_over(plan["config"])
    # Standard input is the plan's pipe; the core gets nothing to read.
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    os.setgroups(sorted({user.pw_gid, *(os.stat(node).st_gid for node in glob.glob("/dev/dri/*"))}))
    os.setgid(plan["group"] if plan["group"] is not None else user.pw_gid)
    os.setuid(user.pw_uid)
    os.execve(plan["core"], [plan["core"], *plan["arguments"]], plan["environment"])


def main() -> None:
    run(json.load(sys.stdin))


if __name__ == "__main__":
    main()
