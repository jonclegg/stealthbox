"""One program that plays every command the launcher and the installer run on the outside world
(docker, curl, uname, sudo, brew, ...). A wrapper script per command calls it with the command's name.

It records every call to $FAKE_STATE/calls.jsonl and answers as $FAKE_STATE/scenario.json says:

    {"docker": {"info": {"exit": 1, "stderr": "permission denied"},
                "compose up": {"answers": [{"exit": 1}, {"exit": 0}]}}}

A rule is found by the longest key that is a prefix of the arguments joined with spaces. A rule
may hold exit, stdout, stderr, sleep (seconds, before it answers) and answers (a list, one for
each call, the last repeated). `docker pull` and `docker compose build` leave their image on this
fake computer when they finish; `docker image inspect` answers from that.
"""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

STATE = Path(os.environ["FAKE_STATE"])

READY_STATUS = {
    "ok": True, "ready": True, "browser": {"ready": True, "browsers": 0, "waiting": 0, "memory": 0.0},
    "model_key_set": True, "console_password_set": True, "share_url": None,
    "console_url": "http://127.0.0.1:8423/console", "version": "2.0.0.dev0", "next": None,
}

DEFAULTS = {
    "docker": {
        "--version": {"stdout": "Docker version 27.0.0, build abc"},
        "info": {"stdout": "Server: Docker Engine"},
        "compose version": {"stdout": "Docker Compose version v2.29.0"},
        "inspect": {"stdout": "true"},
        "exec": {"stdout": ""},
        "exec stealthbox2 stealthbox-client status": {"stdout": json.dumps(READY_STATUS)},
    },
    "curl": {},
    "sw_vers": {"": {"stdout": "15.0"}},
    # This computer's Tailscale addresses, and the forwards stealthbox start makes.
    "tailscale": {
        "ip": {"stdout": "100.102.112.109\nfd7a:115c:a1e0::1:2\n"},
        "serve status": {"stdout": json.dumps({"TCP": {"9222": {"TCPForward": "127.0.0.1:9222"},
                                                       "8423": {"TCPForward": "127.0.0.1:8423"},
                                                       "443": {"HTTPS": True}}}, indent=2)},
    },
}


def load(name):
    path = STATE / name
    return json.loads(path.read_text()) if path.exists() else {}


def save(name, value):
    (STATE / name).write_text(json.dumps(value))


def record(tool, arguments):
    interesting = ("STEALTHBOX_IMAGE", "STEALTHBOX_DATA_DIR", "DOCKER_CONTEXT", "STEALTHBOX_INSTALL_DOCKER")
    entry = {"tool": tool, "argv": arguments, "cwd": os.getcwd(),
             "env": {name: os.environ[name] for name in interesting if name in os.environ}}
    with open(STATE / "calls.jsonl", "a") as calls:
        calls.write(json.dumps(entry) + "\n")


def find_rule(tool, arguments):
    scenario = load("scenario.json").get(tool, {})
    text = " ".join(arguments)
    keys = sorted((key for key in {**DEFAULTS.get(tool, {}), **scenario} if text.startswith(key)), key=len, reverse=True)
    if not keys:
        return {}
    key = keys[0]
    rule = scenario[key] if key in scenario else DEFAULTS[tool][key]
    if "answers" in rule:
        counters = load("counters.json")
        index = counters.get(f"{tool} {key}", 0)
        counters[f"{tool} {key}"] = index + 1
        save("counters.json", counters)
        rule = rule["answers"][min(index, len(rule["answers"]) - 1)]
    return rule


def answer(rule):
    time.sleep(rule.get("sleep", 0))
    sys.stdout.write(rule.get("stdout", ""))
    sys.stderr.write(rule.get("stderr", ""))
    sys.stdout.flush()
    sys.exit(rule.get("exit", 0))


def docker(arguments):
    rule = find_rule("docker", arguments)
    text = " ".join(arguments)
    images = load("images.json")
    if text.startswith("image inspect") and "exit" not in rule:
        image = arguments[2]
        answer({"exit": 0 if image in images else 1, "stderr": "" if image in images else f"No such image: {image}"})
    time.sleep(rule.get("sleep", 0))
    if rule.get("exit", 0) == 0:
        if arguments[0] == "pull":
            images[arguments[-1]] = True
        if text.startswith("compose build"):
            images["stealthbox2:local"] = True
        save("images.json", images)
    answer({**rule, "sleep": 0})


def curl(arguments):
    rule = find_rule("curl", arguments)
    if "exit" in rule:
        answer(rule)
    files = load("scenario.json").get("curl_files", {})
    url = arguments[-1]
    if "-w" in arguments:
        sys.stdout.write(load("scenario.json").get("latest_redirect", ""))
        sys.exit(0)
    if url not in files:
        sys.stderr.write(f"curl: (22) The requested URL returned error: 404 {url}\n")
        sys.exit(22)
    time.sleep(files[url].get("sleep", 0))
    source = Path(files[url]["path"])
    if "-o" in arguments:
        shutil.copyfile(source, arguments[arguments.index("-o") + 1])
    else:
        sys.stdout.write(source.read_text())
    sys.exit(0)


def uname(arguments):
    if arguments == ["-s"]:
        print(os.environ.get("FAKE_UNAME_S", "Linux"))
    elif arguments == ["-m"]:
        print(os.environ.get("FAKE_UNAME_M", "x86_64"))
    else:
        print(os.environ.get("FAKE_UNAME_S", "Linux"))


def identity(arguments):
    """Whoever the scripts run as is never the real user: root would skip every sudo call the tests look for."""
    user_id = os.environ["FAKE_ID_U"]
    if arguments == ["-u"]:
        print(user_id)
    elif arguments == ["-un"]:
        print("root" if user_id == "0" else "tester")
    else:
        sys.exit(f"the fake id answers only -u and -un, not {arguments}")


def sudo(arguments):
    rule = find_rule("sudo", arguments)
    if arguments[:1] in (["-n"], ["-v"]):
        answer({"exit": rule.get("exit", 0)})
    os.execvp(arguments[0], arguments)


def generic(tool, arguments):
    rule = find_rule(tool, arguments)
    effect = load("scenario.json").get("effects", {}).get(tool)
    if effect and rule.get("exit", 0) == 0:
        subprocess.run(["/bin/sh", "-c", effect], check=True)
    answer(rule)


def main():
    tool, arguments = sys.argv[1], sys.argv[2:]
    record(tool, arguments)
    handlers = {"docker": docker, "curl": curl, "uname": uname, "id": identity, "sudo": sudo}
    if tool in handlers:
        handlers[tool](arguments)
    else:
        generic(tool, arguments)


main()
