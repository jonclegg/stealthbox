"""AGENTS.md and README.md are checked against the client that exists: every `stealthbox ...` command
line in them, every flag, every argument, every JSON field name and every setting they mention. A
document that tells a bot something the client cannot do fails here."""

import re
import shlex
from pathlib import Path

import pytest
import yaml

from stealthbox.box import input as native_input, patchright_fixes
from stealthbox.client import EXIT_CODES
from stealthbox.client.commands import DEFAULT_WAIT_SECONDS

from tests.cli.test_golden import message
from tests.install.conftest import RELEASE, Sandbox

REPOSITORY = Path(__file__).resolve().parents[2]
DOCUMENTS = ["AGENTS.md", "README.md"]
MAXIMUM_AGENT_DOCUMENT_LINES = 120

# Code spans in the documents that look like field names and are not.
NOT_FIELDS = {"stealthbox", "page.mouse", "page.keyboard", "fill", "app", "app.previous", "data", "stealthbox_botcheck",
              "install.sh", "install.ps1"}
# Words that are values, not fields: the states and outcomes of a task, who a question is for, the
# states and kinds of stop that the launcher and installer report.
VALUES = {"working", "waiting", "stopped", "done", "failed", "cancelled", "user", "caller", "docker",
          "installing", "starting", "ready", "stopping", "true", "false", "null",
          "reported", "stuck", "step_cap", "cost_cap", "model", "browser", "interrupted", "error"}
LAUNCHER_COMMANDS = {"start", "stop", "update"}
# The box's POST /input: its actions, what they carry, and its answer's cursor.
INPUT_WORDS = native_input.INPUT_ACTION_TYPES | {name for names in native_input.NUMBERS.values() for name in names} | {
    "type", "button", "clicks", "delay_ms", "direction", "keys", "points", "text", "cursor"}


def read(name: str) -> str:
    return (REPOSITORY / name).read_text()


# ---------------------------------------------------------------- what the client has

class Spec:
    """One command's usage, read from the `arguments` string `stealthbox help --json` prints."""

    def __init__(self, arguments: str):
        self.flags = set(re.findall(r"--[a-z][a-z-]*", arguments)) | {"--json"}
        self.value_flags = set(re.findall(r"(--[a-z][a-z-]*) <", arguments))
        required = re.sub(r"\[[^\]]*\]", "", arguments.split(" | ")[0])
        positional = re.findall(r"<[^>]+>", required)
        # "<site> ... | --run <id>": either the sites or the run, so neither is required alone.
        self.minimum = 0 if " | " in arguments else len(positional)
        self.maximum = None if "..." in required else len(positional)
        if "[<" in arguments and not positional and arguments.startswith("[<"):
            self.maximum = 1


@pytest.fixture
def commands(run):
    listing = run("help", "--json").json
    specs = {entry["name"]: Spec(entry["arguments"]) for entry in listing["commands"]}
    assert set(listing["launcher_commands"]) == LAUNCHER_COMMANDS
    for name in LAUNCHER_COMMANDS:
        specs[name] = Spec("")
    return specs


def command_lines(text: str) -> list[tuple[str, list[str]]]:
    """(the line, its words after `stealthbox`) for every stealthbox command in a document."""
    found = []
    candidates = []
    for block in re.findall(r"```[a-z]*\n(.*?)```", text, re.S):
        candidates.extend(line.strip().removeprefix("$ ") for line in block.splitlines())
    without_blocks = re.sub(r"```.*?```", "", text, flags=re.S)
    candidates.extend(re.findall(r"`([^`\n]+)`", without_blocks))
    for line in candidates:
        if "stealthbox.ps1" in line:
            words = shlex.split(line, comments=True)
            index = next(i for i, word in enumerate(words) if word.endswith("stealthbox.ps1"))
            found.append((line, words[index + 1:]))
        elif line.startswith("stealthbox "):
            found.append((line, shlex.split(line, comments=True)[1:]))
    return found


def check_command(words: list[str], commands: dict) -> str | None:
    """None when the client has this command line, else why not."""
    if not words:
        return "no command"
    name, rest = words[0], words[1:]
    if name == "--help":
        return None
    if name not in commands:
        return f"there is no command {name}"
    spec = commands[name]
    positionals = 0
    index = 0
    while index < len(rest):
        word = rest[index]
        if word.startswith("--"):
            if word not in spec.flags:
                return f"{name} has no flag {word}"
            index += 2 if word in spec.value_flags else 1
            if word in spec.value_flags and index > len(rest):
                return f"{word} needs a value"
        else:
            positionals += 1
            index += 1
    if positionals < spec.minimum:
        return f"{name} needs {spec.minimum} argument(s) and has {positionals}"
    if spec.maximum is not None and positionals > spec.maximum:
        return f"{name} takes at most {spec.maximum} argument(s) and has {positionals}"
    return None


@pytest.mark.parametrize("document", DOCUMENTS)
def test_every_command_line_is_one_the_client_has(document, commands):
    lines = command_lines(read(document))
    assert lines, f"{document} shows no stealthbox command at all"
    problems = [f"{line!r}: {problem}" for line, words in lines if (problem := check_command(words, commands))]
    assert not problems, "\n".join(problems)


def test_the_checker_catches_what_it_should(commands):
    assert check_command(["chat", "hello", "--task", "a", "--wait", "5", "--json"], commands) is None
    assert check_command(["smoke", "a.com", "b.com", "--seconds", "5"], commands) is None
    assert check_command(["smoke", "--run", "x"], commands) is None
    assert check_command(["start", "--json"], commands) is None
    assert "no flag --force" in check_command(["start", "--force"], commands)
    assert "no flag --wait" in check_command(["wait", "t", "--wait", "5"], commands)
    assert "no command uninstall" in check_command(["uninstall"], commands)
    assert "no command run" in check_command(["run", "x"], commands)
    assert "needs 1" in check_command(["chat"], commands)
    assert "at most 1" in check_command(["task", "a", "b"], commands)
    assert "at most 0" in check_command(["status", "extra"], commands)


def test_the_documents_name_the_launcher_commands_the_client_lists(commands):
    for document in DOCUMENTS:
        mentioned = {words[0] for _, words in command_lines(read(document)) if words}
        assert "start" in mentioned or document == "README.md"
    assert {"start", "stop", "update"} <= {words[0] for _, words in command_lines(read("AGENTS.md")) if words}


# ---------------------------------------------------------------- the fields they mention

def paths(value, prefix: str = "") -> set[str]:
    """Every field path of a JSON value: task.waiting.text, results[].screenshot."""
    found = set()
    if isinstance(value, dict):
        for key, inner in value.items():
            path = f"{prefix}.{key}" if prefix else key
            found.add(path)
            found |= paths(inner, path)
    elif isinstance(value, list):
        for item in value:
            found |= paths(item, prefix + "[]")
    return found


@pytest.fixture
def real_fields(run, api):
    """The field paths of what the client prints, from real runs against the real API."""
    seeds = {
        "done-task": [message("Find the price."), ("started", "stealthbox", {"message": 2}),
                 ("result", "stealthbox", {"message": 2, "outcome": "done", "why": None, "text": "$59.",
                                           "files": ["shoes.png"], "cost_usd": 0.04, "site": "shop.example.com"})],
        "wait-task": [message("Buy."), ("started", "stealthbox", {"message": 2}),
                 ("question", "stealthbox", {"message": 2, "for": "user", "text": "Sign in.",
                                             "url": "http://127.0.0.1:8423/console#wait-task", "cost_usd": 0.01,
                                             "site": "shop.example.com"})],
        "ask-task": [message("Order."), ("started", "stealthbox", {"message": 2}),
                ("question", "stealthbox", {"message": 2, "for": "caller", "text": "Which size?", "url": None,
                                            "cost_usd": 0.01})],
        "fail-task": [message("Open."), ("started", "stealthbox", {"message": 2}),
                 ("result", "stealthbox", {"message": 2, "outcome": "failed", "why": "stuck", "text": "No change.",
                                           "files": [], "cost_usd": 0.2})],
        "work-task": [message("Look."), ("started", "stealthbox", {"message": 2})],
    }
    for name, steps in seeds.items():
        api.seed(name, *steps)
    found = set()
    outputs = [run("task", name, "--json").json for name in seeds]
    outputs += [run(*arguments, "--json").json for arguments in (
        ("status",), ("tasks",), ("share",), ("unshare",), ("key",), ("password",), ("logins",),
        ("login-link", "example.com"), ("stop-task", "work-task"), ("close", "done-task"), ("smoke", "example.com"),
        ("wait", "ask-task", "--seconds", "0"))]
    api.set_model_key(False)
    outputs.append(run("status", "--json").json)
    api.set_model_key(True)
    outputs.append(run("task", "nothing-like-this", "--json").json)
    for output in outputs:
        found |= paths(output)
    return found


@pytest.fixture
def launcher_fields(tmp_path):
    """The field paths of what the launcher and the installer print."""
    sandbox = Sandbox(tmp_path)
    sandbox.publish_release()
    found = set()
    found |= paths(sandbox.install().json())
    (sandbox.state / "images.json").unlink()
    sandbox.script(docker={"pull": {"sleep": 3}})
    found |= paths(sandbox.launcher("start", "--json", extra_environment={"STEALTHBOX_START_SECONDS": "1"}).json())
    sandbox.remove_tool("docker")
    found |= paths(sandbox.launcher("start", "--json").json())
    found |= paths(sandbox.launcher("stop", "--json").json())
    assert {"ok", "state", "release", "command", "needs", "error", "next", "detail", "missing", "console_url"} <= found
    return found


def field_references(text: str) -> set[str]:
    without_blocks = re.sub(r"```.*?```", "", text, flags=re.S)
    spans = re.findall(r"`([^`\n]+)`", without_blocks)
    return {span for span in spans if re.fullmatch(r"[a-z][a-z_]*(\.[a-z_]+|\[\]\.[a-z_]+)*", span)}


@pytest.mark.parametrize("document", DOCUMENTS)
def test_every_json_field_a_document_names_exists(document, real_fields, launcher_fields, commands):
    known = real_fields | launcher_fields
    allowed_words = VALUES | NOT_FIELDS | INPUT_WORDS | set(commands)
    unknown = sorted(span for span in field_references(read(document))
                     if span not in known and span not in allowed_words)
    assert not unknown, (f"{document} names fields the client and the launcher never print: {unknown}. "
                         "Fix the document, or add the word to VALUES or NOT_FIELDS if it is not a field.")


def test_the_field_check_catches_an_invented_field(real_fields, launcher_fields):
    assert "task.waiting.url" in real_fields and "model_key_set" in real_fields
    assert "results[].screenshot" in real_fields
    assert "task.needs_user" not in real_fields | launcher_fields
    assert "needs_user" not in real_fields | launcher_fields


# ---------------------------------------------------------------- settings, size, promises

def settings_in_the_product() -> str:
    names = ["bin/stealthbox", "install.sh", "install.ps1", "bin/stealthbox.ps1", "box/.env.example", "box/compose.yml",
             "src/stealthbox/config.py"]
    return "\n".join(read(name) for name in names)


@pytest.mark.parametrize("document", DOCUMENTS)
def test_every_setting_a_document_names_exists(document):
    product = settings_in_the_product()
    mentioned = set(re.findall(r"\bSTEALTHBOX_[A-Z_]+\b", read(document)))
    missing = sorted(name for name in mentioned if name not in product)
    assert not missing, f"{document} names settings the product does not read: {missing}"


def test_the_document_for_bots_is_short():
    lines = read("AGENTS.md").splitlines()
    assert len(lines) <= MAXIMUM_AGENT_DOCUMENT_LINES


def test_there_is_one_document_for_bots():
    assert not list(REPOSITORY.glob("skills/**/SKILL.md"))
    assert not (REPOSITORY / "docs" / "agents.md").exists()


def test_the_document_sends_a_bot_to_the_clients_own_next_sentence():
    text = read("AGENTS.md")
    assert text.count("Follow `next`") >= 1 and "Exit codes: 0 done" in text
    for needed in ("STEALTHBOX_NEEDS: docker", "STEALTHBOX_NEEDS: user", "STEALTHBOX_INSTALL_DOCKER=yes"):
        assert needed in text


def test_the_documents_never_ask_for_a_secret_in_chat_or_on_a_command_line():
    text = read("AGENTS.md")
    assert "Never ask for it in chat" in text and "never put one on a command line" in text
    for line, words in command_lines(text):
        assert not any(word in ("--key", "--password", "--token") for word in words), line


def test_the_installer_lines_name_the_installers_that_exist():
    text = read("AGENTS.md") + read("README.md")
    for name in re.findall(r"main/(install\.(?:sh|ps1))", text):
        assert (REPOSITORY / name).exists()
    assert RELEASE.startswith("v")


# ---------------------------------------------------------------- numbers, exit codes, driving it yourself

def test_every_wait_the_document_states_is_the_clients_and_the_launchers():
    """A bot sizes its shell's limit by these: a document that says 100 when the client waits
    75, or a launcher that runs past what the document promises, gets the bot cut off."""
    text = read("AGENTS.md")
    stated = {int(number) for number in re.findall(r"(\d+) seconds", text)}
    stated |= {int(number) for number in re.findall(r"wait (\d+) unless told", text)}
    assert DEFAULT_WAIT_SECONDS in stated and stated <= {int(DEFAULT_WAIT_SECONDS), 90}, stated
    assert f"waits up to {DEFAULT_WAIT_SECONDS:g} seconds" in text
    launcher = read("bin/stealthbox")
    start_seconds = int(re.search(r"STEALTHBOX_START_SECONDS:-(\d+)", launcher).group(1))
    assert DEFAULT_WAIT_SECONDS < 90 and start_seconds < 90


def test_the_documents_exit_codes_are_the_clients_and_the_launchers(installed_launcher_help):
    text = read("AGENTS.md")
    line = re.search(r"Exit codes: (.*?)\. Your shell", text).group(1)
    documented = dict(re.findall(r"(\d) ([^;]+)", line))
    assert set(documented) == {"0", "1", "2", "3", "4"}
    # A task stopped with `stop-task` ends cancelled and the client exits 0 (test_chat: a cancelled task exits 0).
    assert "cancelled" in documented["0"] and "cancelled" in EXIT_CODES
    for code in documented:
        assert f"{code} " in EXIT_CODES and f"{code} " in installed_launcher_help, code
    assert "3 this computer needs a container engine" in EXIT_CODES
    assert "3 this computer needs a container engine" in installed_launcher_help


@pytest.fixture
def installed_launcher_help(tmp_path) -> str:
    sandbox = Sandbox(tmp_path)
    launcher = sandbox.install_app()
    return sandbox.run([str(launcher), "--help"]).stdout


def test_the_drive_it_yourself_lines_are_exact():
    """Every name in them is one the product has: the Patchright pin, the fixes' file and the
    example as the installed app holds them, the port, and the box's input route and body."""
    text = read("AGENTS.md")
    [line] = [line for line in text.splitlines() if line.startswith("- **Driving the browser yourself.**")]
    assert f"pip install patchright=={patchright_fixes.PATCHRIGHT_VERSION}" in line
    assert f'"patchright=={patchright_fixes.PATCHRIGHT_VERSION}"' in read("pyproject.toml")
    # The installed app is this repository as released.
    named = re.findall(r"~/\.stealthbox2/app/([\w./-]+)", line)
    assert {"src/stealthbox/box/patchright_fixes.py", "examples/drive_it_yourself.py"} <= set(named)
    for path in named:
        assert (REPOSITORY / path).is_file(), path
    port = yaml.safe_load(read("box/compose.yml"))["services"]["box"]["ports"][0]
    assert port == "127.0.0.1:${STEALTHBOX_CDP_PORT:-9222}:9222" and "http://127.0.0.1:9222" in line
    server = read("src/stealthbox/box/server.py")
    assert '"/input"' in server and 'body.get("target")' in server and 'body.get("actions")' in server
    assert '`POST http://127.0.0.1:9222/input` (`{"target": "<tab\'s target id>", "actions": [...]}`)' in line
    example = read("examples/drive_it_yourself.py")
    for name in ("connect_over_cdp", "contexts[0]", "/input", f"patchright=={patchright_fixes.PATCHRIGHT_VERSION}",
                 "~/.stealthbox2/app/src/stealthbox/box/patchright_fixes.py"):
        assert name in example and name in line, name


def test_the_document_never_contradicts_itself_on_the_data_folder():
    text = read("AGENTS.md")
    assert "results[].screenshot" in text and "task.files_folder" in text
    assert "Do not read the files in the data folder" not in text


def test_ci_runs_exactly_the_documented_test_commands():
    architecture = read("docs/architecture.md")
    workflow = yaml.safe_load(read(".github/workflows/ci.yml"))
    commands = [step["run"] for job in workflow["jobs"].values() for step in job["steps"] if "run" in step]
    assert "python -m pytest" in commands
    assert "python -m pytest tests/install" in commands
    assert "`pytest tests/install` runs the launcher and installer tests" in architecture
    assert "python -m pytest -m browser tests/browser tests/console tests/stack" in commands
    assert "`pytest -m browser tests/browser\ntests/console tests/stack`" in architecture
    configured = re.search(r"testpaths = \[(.*?)\]", read("pyproject.toml")).group(1)
    assert configured == '"tests/unit", "tests/api", "tests/cli"'
    assert "`pytest` runs the first three (the configured test paths)" in architecture


def test_the_image_build_is_skipped_only_when_the_release_files_need_a_login():
    """A red image job must mean a broken build: the files are checked first, over the same URLs the Dockerfile uses."""
    steps = yaml.safe_load(read(".github/workflows/ci.yml"))["jobs"]["image"]["steps"]
    [check] = [step for step in steps if step.get("id") == "files"]
    dockerfile = read("box/Dockerfile")
    # The Dockerfile fills in the architecture of the first and third name itself.
    for prefix, name, stem in (("FURY_CORE", "fury-core-linux-x64.tar.xz", "fury-core-linux-"),
                               ("LLVMPIPE", "stealthbox-llvmpipe-linux-x86_64.tar.xz", "stealthbox-llvmpipe-linux-x86_64.tar.xz"),
                               ("BOTCHECK", "stealthbox-botcheck-linux-x86_64.tar.gz", "stealthbox-botcheck-linux-")):
        assert f"ARG {prefix}_REPO=" in dockerfile and f"ARG {prefix}_TAG=" in dockerfile
        assert prefix in check["run"] and name in check["run"] and stem in dockerfile
    assert "curl -fsSIL" in check["run"]
    after = steps[steps.index(check) + 1:]
    assert after and all(step["if"] == "steps.files.outputs.public == 'true'" for step in after)


def test_what_unshare_answers_is_what_the_architecture_says_at_each_layer(run, api):
    """The API answers `stopped` (tests/api/test_share.py); the client prints `shared: false`."""
    architecture = read("docs/architecture.md")
    assert 'DELETE /v1/share     {"stopped": true}' in architecture
    assert '`unshare --json` answers `{"shared": false}`' in architecture
    assert run("unshare", "--json").json == {"ok": True, "shared": False}


def test_the_hand_off_lines_name_the_password_first_and_the_fresh_login_link():
    text = read("AGENTS.md")
    assert "The console cannot be opened without one, even on this computer" in text
    assert "needed only to reach the console" not in text
    assert "`stealthbox login-link <site>` for a new one" in text
    assert "When the owner names another address" in text and "`install.sh`" in text


def test_the_command_the_document_says_is_safe_to_run_twice_is(run, api):
    """Run three times against the real API, the line AGENTS.md shows starts one run."""
    text = read("AGENTS.md")
    assert "To make a command safe to run twice (your shell may stop it), give it `--task` and `--message-id`" in text
    [words] = [words for _, words in command_lines(text)
               if "--message-id" in words and "<goal>" in words and "--tab" not in words]
    values = {"<goal>": "finish", "<your-task-id>": "doc-errand", "<your-message-id>": "doc-goal-1"}
    filled = [values.get(word, word) for word in words]
    assert filled != words
    for _ in range(3):
        assert run(*filled).code == 0
    assert api.pool.runs("doc-errand") == [2]


def test_the_getting_unstuck_command_works_in_the_callers_tab_and_is_safe_to_run_twice(run, api):
    text = read("AGENTS.md")
    [words] = [words for _, words in command_lines(text) if "--tab" in words]
    tab = "4F1C0A2B9D8E7F6A5B4C3D2E1F0A9B8C"
    api.pool.tabs.add(tab)
    values = {"<target-id>": tab, "<your-task-id>": "doc-unstuck", "<your-message-id>": "doc-unstuck-1",
              "<what you need, in a sentence>": "finish"}
    filled = [values.get(word, word) for word in words]
    assert filled != words and "<" not in " ".join(filled)
    for _ in range(2):
        result = run(*filled)
        assert result.code == 0 and result.json["task"]["tab"] == tab
    assert api.pool.runs("doc-unstuck") == [2]
    assert "Do not touch the tab until `task.state` is `stopped`" in text


def test_the_hand_off_command_carries_a_task_waiting_on_the_owner_on(run, api):
    """The console has no "Done" button: the owner tells the caller, which sends this line."""
    text = read("AGENTS.md")
    [words] = [words for _, words in command_lines(text) if "Done, carry on" in words]
    api.store.create("doc-hand-off", "Buy the tickets", "caller")
    api.pool.started("doc-hand-off")
    api.pool.ask("doc-hand-off", "user", "Sign in to the shop in the console, please.")
    values = {"<task>": "doc-hand-off", "<new-message-id>": "doc-done-1"}
    filled = [values.get(word, word) for word in words]
    assert filled != words and "<" not in " ".join(filled)
    for _ in range(2):
        assert run(*filled).code == 0
    # It answered the owner's question and started one run, though sent twice.
    assert len(api.pool.runs("doc-hand-off")) == 1
    assert api.store.state("doc-hand-off").waiting is None
