"""The host launcher, `bin/stealthbox`, run as a real subprocess against fake docker."""

import json
import os
import pty
import re
import select
import subprocess
import time

import pytest
import yaml

from tests.install.conftest import REPOSITORY, RELEASE, assert_no_colour

RELEASE_IMAGE = f"ghcr.io/jonclegg/stealthbox2:{RELEASE}"
NOT_READY = {"ok": False, "ready": False, "error": "Stealthbox is not ready", "next": "stealthbox status"}


def ready_status(**changes) -> dict:
    status = {"ok": True, "ready": True, "model_key_set": True, "console_password_set": True, "share_url": None,
              "console_url": "http://127.0.0.1:8423/console", "version": "2.0.2", "next": None}
    status.update(changes)
    return status


def has_image(sandbox, image: str = RELEASE_IMAGE):
    (sandbox.state / "images.json").write_text(json.dumps({image: True}))


@pytest.fixture
def installed(sandbox):
    sandbox.install_app()
    return sandbox


def docker_calls(sandbox, *prefix):
    return sandbox.calls("docker", list(prefix))


# ---------------------------------------------------------------- usage

def test_no_command_is_wrong_usage(installed):
    outcome = installed.launcher()
    assert outcome.code == 2
    assert "wrong usage" in outcome.stderr and "Next: stealthbox --help" in outcome.stderr


def test_help_lists_the_launcher_commands_and_the_exit_codes(installed):
    outcome = installed.launcher("--help")
    assert outcome.code == 0
    for word in ("start", "stop", "update", "Exit codes", "3 this computer needs a container engine"):
        assert word in outcome.stdout
    assert not installed.calls("docker")


@pytest.mark.parametrize("command", ["start", "stop", "update"])
def test_a_launcher_command_takes_only_json(installed, command):
    outcome = installed.launcher(command, "--force")
    assert outcome.code == 2
    assert f"{command} takes only --json" in outcome.stderr
    assert not installed.calls("docker")


def test_wrong_usage_with_json_is_one_object(installed):
    outcome = installed.launcher("start", "--json", "--force")
    assert outcome.code == 2
    body = outcome.json()
    assert body["ok"] is False and "wrong usage" in body["error"] and body["next"] == "stealthbox --help"


# ---------------------------------------------------------------- forwarding

AWKWARD_ARGUMENTS = [
    ["chat", "find a coffee maker & add it | to <cart> > now"],
    ["chat", 'say "hello" and \'goodbye\''],
    ["chat", "two\nlines"],
    ["chat", ""],
    ["chat", "$HOME `date` $(id) ${PATH}"],
    ["chat", "*", "?", "[a-z]"],
    ["chat", "50% off %s %d %%"],
    ["chat", "back\\slash \\n \\\\"],
    ["chat", "-leading-dash", "--also-a-flag-shaped-message"],
    ["chat", "  padded  "],
    ["chat", "café ☕ 你好"],
    ["chat", "http://example.com/a?b=1&c=2|d", "--task", "a-b_c", "--wait", "5", "--json"],
    ["help", "--json"],
    ["smoke", "example.com"],
    ["x" * 5000],
]


@pytest.mark.parametrize("arguments", AWKWARD_ARGUMENTS, ids=range(len(AWKWARD_ARGUMENTS)))
def test_every_argument_reaches_the_client_exactly_as_given(installed, arguments):
    outcome = installed.launcher(*arguments)
    assert outcome.code == 0
    execs = docker_calls(installed, "exec")
    assert len(execs) == 1
    assert execs[0]["argv"] == ["exec", "stealthbox2", "stealthbox-client", *arguments]


def test_the_exit_code_and_both_streams_come_back_unchanged(installed):
    installed.script(docker={"exec stealthbox2 stealthbox-client chat": {
        "exit": 7, "stdout": "on stdout\n", "stderr": "on stderr\n"}})
    outcome = installed.launcher("chat", "hello")
    assert (outcome.code, outcome.stdout, outcome.stderr) == (7, "on stdout\n", "on stderr\n")


@pytest.mark.parametrize("code", [0, 1, 2, 4])
def test_the_clients_exit_codes_pass_through(installed, code):
    installed.script(docker={"exec stealthbox2 stealthbox-client status": {"exit": code}})
    assert installed.launcher("status").code == code


def test_forwarding_works_with_a_terminal_attached(installed):
    installed.script(docker={"exec stealthbox2 stealthbox-client chat": {"exit": 5, "stdout": "from the box\n"}})
    master, slave = pty.openpty()
    process = subprocess.Popen([str(installed.app / "bin" / "stealthbox"), "chat", "a & b | c"],
                               env=installed.environment, stdin=slave, stdout=slave, stderr=slave, cwd=installed.root)
    os.close(slave)
    output = b""
    while select.select([master], [], [], 10)[0]:
        try:
            chunk = os.read(master, 1024)
        except OSError:
            break
        if not chunk:
            break
        output += chunk
    process.wait(timeout=10)
    os.close(master)
    assert process.returncode == 5
    assert b"from the box" in output
    assert docker_calls(installed, "exec")[0]["argv"][3:] == ["chat", "a & b | c"]


def test_forwarding_works_with_no_input_at_all(installed):
    outcome = installed.launcher("status", stdin=subprocess.DEVNULL)
    assert outcome.code == 0 and docker_calls(installed, "exec")


def test_forwarding_asks_for_the_container_by_its_setting(installed):
    installed.launcher("status", extra_environment={"STEALTHBOX_CONTAINER": "beside-the-old-one"})
    assert docker_calls(installed, "inspect")[0]["argv"][-1] == "beside-the-old-one"
    assert docker_calls(installed, "exec")[0]["argv"][1] == "beside-the-old-one"


def test_the_container_name_in_the_settings_file_is_the_one_compose_gives_the_box(installed):
    (installed.app / "box" / ".env").write_text("STEALTHBOX_CONTAINER=named-in-the-file\n")
    installed.launcher("status")
    assert docker_calls(installed, "exec")[0]["argv"][1] == "named-in-the-file"


def setting_names(text: str, pattern: str) -> set[str]:
    return set(re.findall(pattern, text))


def test_the_launchers_and_the_compose_file_agree_on_every_setting():
    """A setting the launchers read or hand to compose is spelled as compose spells it, with
    the same default, and every one is in box/.env.example."""
    compose = (REPOSITORY / "box" / "compose.yml").read_text()
    in_compose = setting_names(compose, r"\$\{(STEALTHBOX_[A-Z_]+)")
    documented = setting_names((REPOSITORY / "box" / ".env.example").read_text(), r"(?m)^#? ?(STEALTHBOX_[A-Z_]+)=")
    shell = (REPOSITORY / "bin" / "stealthbox").read_text()
    powershell = (REPOSITORY / "bin" / "stealthbox.ps1").read_text()
    # What each launcher reads the way compose does (the environment, then box/.env).
    read_by_shell = setting_names(shell, r"setting (STEALTHBOX_[A-Z_]+)")
    read_by_powershell = setting_names(powershell, r'Get-Setting "(STEALTHBOX_[A-Z_]+)"')
    # What each hands to compose through its environment.
    handed_by_shell = setting_names(shell, r"export (STEALTHBOX_[A-Z_]+)")
    handed_by_powershell = setting_names(powershell, r"(?m)^\s*\$env:(STEALTHBOX_[A-Z_]+) = ")
    assert handed_by_shell == handed_by_powershell == {"STEALTHBOX_DATA_DIR", "STEALTHBOX_IMAGE"}
    assert handed_by_shell <= in_compose
    # Read by a launcher and meant for compose: the container's name, its data folder, its
    # image and its ports.
    for name in ("STEALTHBOX_CONTAINER", "STEALTHBOX_DATA_DIR", "STEALTHBOX_IMAGE", "STEALTHBOX_CDP_PORT",
                 "STEALTHBOX_API_PORT"):
        assert name in in_compose and name in read_by_shell and name in read_by_powershell, name
    # The host kind is the launcher's own: it picks the block of compose.yml.
    assert "STEALTHBOX_HOST_KIND" in read_by_shell and "x-host-kinds:" in compose
    assert (read_by_shell | read_by_powershell | in_compose) <= documented | {"STEALTHBOX_DATA_DIR"}, \
        (read_by_shell | read_by_powershell | in_compose) - documented
    # The defaults agree.
    assert "${STEALTHBOX_CONTAINER:-stealthbox2}" in compose
    assert "CONTAINER=${CONTAINER:-stealthbox2}" in shell and '$script:Container = "stealthbox2"' in powershell
    assert "${STEALTHBOX_CDP_PORT:-9222}" in compose and "${cdp_port:-9222}" in shell and '$cdp = "9222"' in powershell
    assert "${STEALTHBOX_API_PORT:-8423}" in compose and "${api_port:-8423}" in shell and '$api = "8423"' in powershell


def test_forwarding_says_when_the_box_is_not_running(installed):
    installed.script(docker={"inspect": {"exit": 1, "stderr": "Error: No such object: stealthbox2"}})
    outcome = installed.launcher("chat", "hello")
    assert outcome.code == 1
    assert "Stealthbox is not running" in outcome.stderr and "Next: stealthbox start" in outcome.stderr
    assert not docker_calls(installed, "exec")


def test_forwarding_says_it_in_json_when_asked(installed):
    installed.script(docker={"inspect": {"stdout": "false"}})
    outcome = installed.launcher("status", "--json")
    assert outcome.code == 1
    assert outcome.json() == {"ok": False, "error": "Stealthbox is not running", "next": "stealthbox start"}


def test_forwarding_with_no_engine_needs_docker(installed):
    installed.remove_tool("docker")
    outcome = installed.launcher("status", "--json")
    assert outcome.code == 3 and outcome.needs_line() == "docker"
    assert outcome.json()["needs"] == "docker"


def test_a_symlink_on_the_path_finds_the_app(installed):
    installed.bin_dir.mkdir()
    link = installed.bin_dir / "stealthbox"
    link.symlink_to(os.path.relpath(installed.app / "bin" / "stealthbox", installed.bin_dir))
    outcome = installed.run([str(link), "start", "--json"])
    assert outcome.code == 0 and outcome.json()["state"] == "ready"
    assert docker_calls(installed, "compose", "up")[0]["cwd"].endswith("/app/box")


# ---------------------------------------------------------------- start

def start_json(sandbox, **keywords):
    outcome = sandbox.launcher("start", "--json", **keywords)
    assert_no_colour(outcome)
    return outcome, outcome.json()


def test_start_brings_the_box_up_and_says_it_is_ready(installed):
    has_image(installed)
    outcome, body = start_json(installed)
    assert outcome.code == 0
    assert body == {"ok": True, "state": "ready", "console_url": "http://127.0.0.1:8423/console",
                    "missing": [], "next": "stealthbox open"}
    up = docker_calls(installed, "compose", "up")[0]
    assert up["argv"] == ["compose", "up", "-d"]
    assert up["cwd"] == str(installed.app / "box")
    assert up["env"]["STEALTHBOX_IMAGE"] == RELEASE_IMAGE
    assert up["env"]["STEALTHBOX_DATA_DIR"] == str(installed.home_dir / "data")
    assert (installed.home_dir / "data").is_dir()


def test_start_in_text_says_what_is_ready_and_what_to_run_next(installed):
    has_image(installed)
    outcome = installed.launcher("start")
    assert outcome.code == 0
    assert "Stealthbox is ready. Console: http://127.0.0.1:8423/console" in outcome.stdout
    assert "Next: stealthbox open" in outcome.stdout
    assert_no_colour(outcome)


def test_start_says_what_is_missing_and_the_exact_next_command(installed):
    has_image(installed)
    installed.script(docker={"exec stealthbox2 stealthbox-client status": {
        "stdout": json.dumps(ready_status(model_key_set=False, console_password_set=False))}})
    outcome, body = start_json(installed)
    assert outcome.code == 0
    assert body["missing"] == ["console_password"] and body["next"] == "stealthbox password"
    text = installed.launcher("start")
    assert "Still missing: the console password." in text.stdout
    assert "Next: stealthbox password" in text.stdout


def test_start_without_a_model_key_is_ready_with_nothing_missing(installed):
    has_image(installed)
    installed.script(docker={"exec stealthbox2 stealthbox-client status": {
        "stdout": json.dumps(ready_status(model_key_set=False))}})
    _, body = start_json(installed)
    assert body["missing"] == [] and body["next"] == "stealthbox open"


def test_start_with_only_the_password_missing_points_at_it(installed):
    has_image(installed)
    installed.script(docker={"exec stealthbox2 stealthbox-client status": {
        "stdout": json.dumps(ready_status(console_password_set=False))}})
    _, body = start_json(installed)
    assert body["missing"] == ["console_password"] and body["next"] == "stealthbox password"


def test_start_waits_for_the_box_to_become_ready(installed):
    has_image(installed)
    key = "exec stealthbox2 stealthbox-client status"
    installed.script(docker={key: {"answers": [
        {"exit": 1, "stdout": json.dumps(NOT_READY)}, {"exit": 1, "stdout": json.dumps(NOT_READY)},
        {"stdout": json.dumps(ready_status())}]}})
    outcome, body = start_json(installed)
    assert outcome.code == 0 and body["state"] == "ready"
    assert len(docker_calls(installed, "exec")) == 3


def test_start_downloads_a_releases_image_once(installed):
    installed.launcher("start", "--json")
    assert [call["argv"] for call in docker_calls(installed, "pull")] == [["pull", RELEASE_IMAGE]]
    installed.launcher("start", "--json")
    assert len(docker_calls(installed, "pull")) == 1
    assert not docker_calls(installed, "compose", "build")


def test_start_without_a_release_builds_the_image(installed):
    (installed.app / ".release").unlink()
    outcome, body = start_json(installed)
    assert outcome.code == 0 and body["state"] == "ready"
    assert docker_calls(installed, "compose", "build")[0]["cwd"] == str(installed.app / "box")
    assert docker_calls(installed, "compose", "up")[0]["env"]["STEALTHBOX_IMAGE"] == "stealthbox2:local"
    assert not docker_calls(installed, "pull")


def test_a_built_image_is_built_again_at_every_start(installed):
    """An update or a pull changes the source under an image that is already there; Docker's
    cache makes the build a no-op when nothing changed. Only checking that the image existed
    kept an updated install running the old code (23.11.2026)."""
    (installed.app / ".release").unlink()
    has_image(installed, "stealthbox2:local")
    for _ in range(2):
        outcome, body = start_json(installed)
        assert outcome.code == 0 and body["state"] == "ready"
    assert len(docker_calls(installed, "compose", "build")) == 2
    assert not docker_calls(installed, "pull")


def test_a_failed_build_stops_start_even_with_an_older_image(installed):
    """Starting the old image would be the silent stale code this build is there to prevent."""
    (installed.app / ".release").unlink()
    has_image(installed, "stealthbox2:local")
    installed.script(docker={"compose build": {"exit": 1, "stderr": "failed to solve: boom"}})
    outcome = installed.launcher("start", "--json")
    body = outcome.json()
    assert outcome.code == 1 and body["error"].startswith("could not build the image stealthbox2:local")
    assert "boom" in body["error"] and body["next"].startswith("Fix what the error says")
    assert not docker_calls(installed, "compose", "up")


def test_an_image_still_building_at_the_limit_says_building(installed):
    (installed.app / ".release").unlink()
    has_image(installed, "stealthbox2:local")
    installed.script(docker={"compose build": {"sleep": 4}})
    first = installed.launcher("start", "--json", extra_environment={"STEALTHBOX_START_SECONDS": "2"})
    assert first.code == 0 and first.json()["state"] == "starting"
    assert "still building" in first.json()["detail"]


def test_an_image_of_the_owners_own_is_used_as_given(installed):
    installed.launcher("start", "--json", extra_environment={"STEALTHBOX_IMAGE": "registry.example/mine:3"})
    assert docker_calls(installed, "pull")[0]["argv"] == ["pull", "registry.example/mine:3"]
    assert docker_calls(installed, "compose", "up")[0]["env"]["STEALTHBOX_IMAGE"] == "registry.example/mine:3"


def test_the_settings_file_is_created_once_and_kept(installed):
    has_image(installed)
    installed.launcher("start", "--json")
    dotenv = installed.app / "box" / ".env"
    assert dotenv.read_text() == (REPOSITORY / "box" / ".env.example").read_text()
    assert dotenv.stat().st_mode & 0o777 == 0o600
    dotenv.write_text(dotenv.read_text() + "STEALTHBOX_PROXY=http://user:secret@host:8080\n")
    before = dotenv.read_text()
    outcome = installed.launcher("start", "--json")
    assert dotenv.read_text() == before
    assert "secret" not in outcome.stdout + outcome.stderr


def test_the_data_folder_can_be_set_in_the_settings_file_and_a_tilde_is_spelled_out(installed):
    has_image(installed)
    box = installed.app / "box"
    box.mkdir(exist_ok=True)
    (box / ".env").write_text("STEALTHBOX_DATA_DIR=~/elsewhere  # not the default\n")
    installed.launcher("start", "--json")
    assert docker_calls(installed, "compose", "up")[0]["env"]["STEALTHBOX_DATA_DIR"] == str(installed.home / "elsewhere")
    assert (installed.home / "elsewhere").is_dir() and not (installed.home_dir / "data").exists()
    outcome = installed.launcher("start", "--json", extra_environment={"STEALTHBOX_DATA_DIR": str(installed.root / "wins")})
    assert (installed.root / "wins").is_dir(), outcome.stderr


def test_the_box_is_not_recreated_when_it_is_already_running(installed):
    has_image(installed)
    installed.launcher("start", "--json")
    installed.launcher("start", "--json")
    for call in docker_calls(installed, "compose", "up"):
        assert call["argv"] == ["compose", "up", "-d"]


# ---------------------------------------------------------------- the host kind

def compose_kinds() -> dict:
    return yaml.safe_load((REPOSITORY / "box" / "compose.yml").read_text())["x-host-kinds"]


def written_override(sandbox):
    path = sandbox.app / "box" / "compose.override.yml"
    return yaml.safe_load(path.read_text()) if path.exists() else None


def test_the_override_files_hold_each_kinds_block_unchanged(installed):
    # Whatever kind it is, the file is the block of compose.yml with its indent removed.
    has_image(installed)
    for kind, block in compose_kinds().items():
        installed.launcher("start", "--json", extra_environment={"STEALTHBOX_HOST_KIND": kind})
        assert written_override(installed) == (block or None), kind


def test_a_mac_gets_the_mac_block(installed):
    has_image(installed)
    installed.launcher("start", "--json", extra_environment={"FAKE_UNAME_S": "Darwin"})
    override = written_override(installed)
    assert override == compose_kinds()["mac"]
    assert override["services"]["box"]["environment"]["STEALTHBOX_PERSONA"] == "macos"


def test_linux_without_a_gpu_gets_the_software_block(installed):
    has_image(installed)
    installed.launcher("start", "--json")
    assert written_override(installed) == compose_kinds()["linux"]


def test_the_pci_bus_the_software_block_mounts_is_the_hd_520_under_its_bus_address_byte_for_byte(installed):
    """The repository holds the device without a colon in its name, which Windows cannot
    check out; the box must see it under its bus address, 0000:00:02.0, unchanged."""
    has_image(installed)
    installed.launcher("start", "--json")
    [mount] = compose_kinds()["linux"]["services"]["box"]["volumes"]
    assert mount == "./pci-devices:/sys/bus/pci/devices:ro"
    bus = installed.app / "box" / "pci-devices"
    source = REPOSITORY / "box" / "intel-pci" / "0000-00-02.0"
    assert [path.name for path in bus.iterdir()] == ["0000:00:02.0"]
    copied = {path.relative_to(bus / "0000:00:02.0"): path.read_bytes() for path in (bus / "0000:00:02.0").rglob("*")}
    assert copied == {path.relative_to(source): path.read_bytes() for path in source.rglob("*")} and len(copied) >= 10
    # Started again, it is made afresh, not nested in the last one.
    installed.launcher("start", "--json")
    assert [path.name for path in bus.iterdir()] == ["0000:00:02.0"]


def test_a_kind_that_mounts_no_pci_bus_gets_none(installed):
    has_image(installed)
    installed.launcher("start", "--json", extra_environment={"FAKE_UNAME_S": "Darwin"})
    assert not (installed.app / "box" / "pci-devices").exists()


@pytest.mark.parametrize("driver", ["i915", "xe", "amdgpu", "radeon", "nouveau"])
def test_linux_with_a_mesa_gpu_gets_the_gpu_block(installed, driver):
    has_image(installed)
    installed.give_a_gpu(driver)
    installed.launcher("start", "--json")
    assert written_override(installed) == compose_kinds()["linux-gpu"]


def test_linux_with_a_gpu_mesa_cannot_drive_is_software(installed):
    has_image(installed)
    installed.give_a_gpu("nvidia")
    installed.launcher("start", "--json")
    assert written_override(installed) == compose_kinds()["linux"]


def test_the_windows_persona_is_opt_in_and_is_no_override(installed):
    has_image(installed)
    installed.launcher("start", "--json")
    assert (installed.app / "box" / "compose.override.yml").exists()
    outcome = installed.launcher("start", "--json", extra_environment={"STEALTHBOX_HOST_KIND": "windows"})
    assert outcome.code == 0
    assert not (installed.app / "box" / "compose.override.yml").exists()


def test_the_kind_can_be_set_in_the_settings_file(installed):
    has_image(installed)
    box = installed.app / "box"
    (box / ".env").write_text("STEALTHBOX_HOST_KIND=windows-on-linux  # opt in\n")
    installed.launcher("start", "--json")
    assert written_override(installed) == compose_kinds()["windows-on-linux"]


def test_an_unknown_kind_stops_and_lists_the_known_ones(installed):
    has_image(installed)
    outcome = installed.launcher("start", "--json", extra_environment={"STEALTHBOX_HOST_KIND": "amiga"})
    assert outcome.code == 1
    body = outcome.json()
    assert "amiga" in body["error"]
    for kind in compose_kinds():
        assert kind in body["next"]


# ---------------------------------------------------------------- stops that need a person

def break_engine_missing(sandbox):
    sandbox.remove_tool("docker")


def break_engine_not_running_linux(sandbox):
    sandbox.script(docker={"info": {"exit": 1, "stderr": "Cannot connect to the Docker daemon at "
                                    "unix:///var/run/docker.sock. Is the docker daemon running?"}})


def break_engine_not_running_mac(sandbox):
    sandbox.script(docker={"info": {"exit": 1, "stderr": "Cannot connect to the Docker daemon"}})
    sandbox.environment.update({"FAKE_UNAME_S": "Darwin", "STEALTHBOX_START_SECONDS": "2"})


def break_not_in_the_docker_group(sandbox):
    sandbox.script(docker={"info": {"exit": 1, "stderr": "permission denied while trying to connect to the "
                                    "Docker daemon socket at unix:///var/run/docker.sock"}})


def break_compose_missing(sandbox):
    sandbox.script(docker={"compose version": {"exit": 1, "stderr": "docker: 'compose' is not a docker command."}})


def break_podman(sandbox):
    sandbox.script(docker={"--version": {"stdout": "podman version 5.0.0"}})


def break_windows_containers(sandbox):
    sandbox.script(docker={"info --format": {"stdout": "windows"}})


def break_port_in_use(sandbox):
    has_image(sandbox)
    sandbox.script(docker={"compose up": {"exit": 1, "stderr": "Bind for 127.0.0.1:8423 failed: port is already allocated"}})


def break_no_disk_space(sandbox):
    sandbox.script(docker={"pull": {"exit": 1, "stderr": "write /var/lib/docker/tmp/x: no space left on device"}})


def break_no_disk_space_on_up(sandbox):
    has_image(sandbox)
    sandbox.script(docker={"compose up": {"exit": 1, "stderr": "failed to create task: no space left on device"}})


NEEDS_STOPS = [
    ("no engine", break_engine_missing, 3, "docker", "OrbStack|Docker Engine"),
    ("engine not running, linux", break_engine_not_running_linux, 4, "user", "systemctl"),
    ("engine not running, mac", break_engine_not_running_mac, 4, "user", "first-run setup"),
    ("not in the docker group", break_not_in_the_docker_group, 4, "user", "usermod"),
    ("compose missing", break_compose_missing, 3, "docker", "compose"),
    ("podman", break_podman, 4, "user", "Podman"),
    ("windows containers", break_windows_containers, 4, "user", "Linux containers"),
    ("a port in use", break_port_in_use, 4, "user", "STEALTHBOX_API_PORT"),
    ("no disk space", break_no_disk_space, 4, "user", "disk space"),
    ("no disk space starting", break_no_disk_space_on_up, 4, "user", "disk space"),
]


@pytest.mark.parametrize("name,break_it,code,needs,words", NEEDS_STOPS, ids=[stop[0] for stop in NEEDS_STOPS])
def test_a_stop_that_needs_a_person_says_so_in_both_forms(installed, name, break_it, code, needs, words):
    break_it(installed)
    text = installed.launcher("start")
    assert text.code == code, text.stderr
    assert text.needs_line() == needs
    assert "STEALTHBOX_NEEDS" not in text.stdout
    assert_no_colour(text)
    as_json = installed.launcher("start", "--json")
    assert as_json.code == code
    assert as_json.needs_line() == needs
    body = as_json.json()
    assert body["ok"] is False and body["needs"] == needs and body["error"] and body["next"]
    assert f"Next: {body['next']}" in text.stderr
    assert any(word in body["next"] + body["error"] for word in words.split("|"))


def test_a_mac_whose_engine_app_is_not_open_is_asked_to_open(installed):
    break_engine_not_running_mac(installed)
    (installed.applications / "OrbStack.app").mkdir()
    outcome = installed.launcher("start", "--json")
    assert outcome.code == 4
    assert installed.calls("open")[0]["argv"] == ["-a", "OrbStack"]
    assert installed.calls("docker", ["info"])[0]["env"].get("DOCKER_CONTEXT") == "orbstack"


def test_no_engine_names_the_engine_it_would_install_and_installs_nothing(installed):
    installed.remove_tool("docker")
    mac = installed.launcher("start", "--json", extra_environment={"FAKE_UNAME_S": "Darwin"}).json()
    assert "OrbStack" in mac["next"] and "STEALTHBOX_INSTALL_DOCKER=yes" in mac["next"]
    linux = installed.launcher("start", "--json").json()
    assert "Docker Engine" in linux["next"]
    assert not installed.calls("docker")


def test_a_download_that_fails_for_another_reason_is_a_plain_failure(installed):
    installed.script(docker={"pull": {"exit": 1, "stderr": "Get https://ghcr.io: dial tcp: no such host"}})
    outcome = installed.launcher("start", "--json")
    assert outcome.code == 1 and outcome.needs_line() is None
    assert "no such host" in outcome.json()["error"]
    # The next start tries again.
    installed.script(docker={"pull": {"exit": 0}})
    assert installed.launcher("start", "--json").code == 0


def test_a_box_that_stops_right_after_it_starts_shows_its_log(installed):
    has_image(installed)
    installed.script(docker={
        "exec stealthbox2 stealthbox-client status": {"exit": 1, "stdout": json.dumps(NOT_READY)},
        "inspect -f {{.State.Status}}": {"stdout": "exited"},
        "logs": {"stdout": "the supervisor says boom"}})
    outcome = installed.launcher("start", "--json")
    assert outcome.code == 1 and "the supervisor says boom" in outcome.json()["error"]


# ---------------------------------------------------------------- time limits

def test_an_image_still_downloading_at_the_limit_is_reported_and_checked_again_later(installed):
    installed.script(docker={"pull": {"sleep": 4}})
    first = installed.launcher("start", "--json", extra_environment={"STEALTHBOX_START_SECONDS": "2"})
    assert first.code == 0 and first.seconds < 4
    body = first.json()
    assert body["state"] == "starting" and "still downloading" in body["detail"]
    assert body["next"].startswith("Run stealthbox start again")
    again = installed.launcher("start", "--json", extra_environment={"STEALTHBOX_START_SECONDS": "1"})
    assert again.json()["state"] == "starting"
    assert len(docker_calls(installed, "pull")) == 1, "the second start must not begin a second download"
    deadline = time.monotonic() + 10
    while not (installed.home_dir / "jobs" / "image.status").exists() and time.monotonic() < deadline:
        time.sleep(0.2)
    last = installed.launcher("start", "--json")
    assert last.code == 0 and last.json()["state"] == "ready"
    assert len(docker_calls(installed, "pull")) == 1


def test_a_download_does_not_hold_the_calling_shell_open(installed):
    # The agent's shell waits for every process that still holds its output open.
    installed.script(docker={"pull": {"sleep": 6}})
    outcome = installed.launcher("start", "--json", extra_environment={"STEALTHBOX_START_SECONDS": "1"}, timeout=5)
    assert outcome.json()["state"] == "starting"


def test_an_engine_that_does_not_answer_fails_within_the_limit(installed):
    installed.script(docker={"info": {"sleep": 6}})
    outcome = installed.launcher("start", "--json", extra_environment={"STEALTHBOX_COMMAND_SECONDS": "1"})
    assert outcome.code == 1 and outcome.seconds < 4
    assert "did not answer within 1 seconds" in outcome.json()["error"]


def test_compose_up_still_working_at_the_limit_is_reported(installed):
    has_image(installed)
    installed.script(docker={"compose up": {"sleep": 6}})
    outcome = installed.launcher("start", "--json", extra_environment={"STEALTHBOX_START_SECONDS": "2"})
    assert outcome.code == 0 and outcome.seconds < 5
    assert outcome.json()["state"] == "starting"


def test_a_box_that_is_not_ready_at_the_limit_is_reported(installed):
    has_image(installed)
    installed.script(docker={"exec stealthbox2 stealthbox-client status": {"exit": 1, "stdout": json.dumps(NOT_READY)}})
    outcome = installed.launcher("start", "--json", extra_environment={"STEALTHBOX_START_SECONDS": "2"})
    assert outcome.code == 0 and outcome.seconds < 5
    body = outcome.json()
    assert body["state"] == "starting" and "stealthbox start" in body["next"]


def test_a_status_that_hangs_does_not_hang_start(installed):
    has_image(installed)
    installed.script(docker={"exec stealthbox2 stealthbox-client status": {"sleep": 8}})
    outcome = installed.launcher("start", "--json", extra_environment={
        "STEALTHBOX_START_SECONDS": "3", "STEALTHBOX_COMMAND_SECONDS": "1"})
    assert outcome.code == 0 and outcome.seconds < 6
    assert outcome.json()["state"] == "starting"


# ---------------------------------------------------------------- stop and update

def test_stop_takes_the_box_down_and_keeps_the_data(installed):
    outcome = installed.launcher("stop", "--json")
    assert outcome.code == 0
    assert outcome.json() == {"ok": True, "state": "stopped", "next": "stealthbox start"}
    down = docker_calls(installed, "compose", "down")[0]
    assert down["argv"] == ["compose", "down"] and down["cwd"] == str(installed.app / "box")
    assert "volumes" not in " ".join(down["argv"]) and "-v" not in down["argv"]


def test_stop_with_no_engine_is_already_stopped(installed):
    installed.remove_tool("docker")
    outcome = installed.launcher("stop", "--json")
    assert outcome.code == 0 and outcome.json()["state"] == "stopped"


def test_stop_with_the_engine_down_is_already_stopped(installed):
    installed.script(docker={"info": {"exit": 1, "stderr": "Cannot connect"}})
    assert installed.launcher("stop").code == 0


def test_stop_still_working_at_the_limit_says_how_to_check(installed):
    installed.script(docker={"compose down": {"sleep": 6}})
    outcome = installed.launcher("stop", "--json", extra_environment={"STEALTHBOX_START_SECONDS": "2"})
    assert outcome.code == 0 and outcome.seconds < 5
    body = outcome.json()
    assert body["state"] == "stopping" and "stealthbox stop" in body["next"]


def test_stop_that_fails_says_what_docker_said(installed):
    installed.script(docker={"compose down": {"exit": 1, "stderr": "something odd"}})
    outcome = installed.launcher("stop", "--json")
    assert outcome.code == 1 and "something odd" in outcome.json()["error"]


def test_update_runs_the_installers_in_the_installed_copy_and_passes_json(installed):
    stub = installed.app / "install.sh"
    stub.write_text('#!/bin/sh\nprintf "%s\\n" "$*" > "$HOME/update-arguments"\n')
    assert installed.launcher("update", "--json").code == 0
    assert (installed.home / "update-arguments").read_text() == "--json\n"
    assert installed.launcher("update").code == 0
    assert (installed.home / "update-arguments").read_text() == "\n"


def test_update_from_a_copy_that_is_not_installed_says_so(installed):
    elsewhere = installed.root / "clone"
    installed.copy_release_files(elsewhere)
    outcome = installed.run([str(elsewhere / "bin" / "stealthbox"), "update", "--json"])
    assert outcome.code == 1 and "not the installed copy" in outcome.json()["error"]
    assert "install.sh" in outcome.json()["next"]


def test_there_is_no_uninstall(installed):
    # `uninstall` is not a launcher command, so it goes to the client, which refuses it.
    installed.script(docker={"exec stealthbox2 stealthbox-client uninstall": {"exit": 2}})
    assert installed.launcher("uninstall").code == 2
    assert "uninstall" not in installed.launcher("--help").stdout


# Another program on the box's ports, seen before the box starts (OrbStack publishes them anyway).
SS_LISTENING = "LISTEN 0 4096 {address}:{port} 0.0.0.0:*\n"


def listening(sandbox, address, port):
    sandbox.install_fake("ss")
    sandbox.script(ss={"": {"stdout": SS_LISTENING.format(address=address, port=port)}})


@pytest.mark.parametrize("address", ["127.0.0.1", "0.0.0.0", "*", "[::]"])
def test_another_program_on_the_boxs_port_stops_the_start(installed, address):
    has_image(installed)
    listening(installed, address, 9222)
    outcome, body = start_json(installed)
    assert outcome.code == 4 and body["needs"] == "user"
    assert body["error"] == "port 9222 is already in use by another program on this computer"
    assert "STEALTHBOX_CDP_PORT=9333" in body["next"]
    assert not docker_calls(installed, "compose", "up")


def test_a_program_on_another_address_is_no_clash(installed):
    has_image(installed)
    listening(installed, "10.0.0.5", 9222)
    outcome, body = start_json(installed)
    assert outcome.code == 0 and body["state"] == "ready"


def test_a_running_or_restarting_box_holds_its_own_ports(installed):
    has_image(installed)
    listening(installed, "127.0.0.1", 8423)
    for state in ("running", "restarting"):
        installed.script(docker={"inspect -f {{.State.Status}}": {"stdout": state}})
        outcome, body = start_json(installed)
        assert outcome.code == 0 and body["state"] == "ready", state


PROJECT_CONTAINERS = "ps -a --filter label=com.docker.compose.project=stealthbox2 --format {{.Names}}"


def test_a_container_left_created_by_a_start_that_ran_out_of_time_is_removed_first(installed):
    # The first install of v2.0.0 (2026-11-30): the image download took most of the installer's time,
    # compose up was stopped after it created the container, and the next up failed on its name.
    has_image(installed)
    installed.script(docker={"inspect -f {{.State.Status}}": {"stdout": "created"},
                             PROJECT_CONTAINERS: {"stdout": "stealthbox2\n"}})
    start_json(installed)
    removed = docker_calls(installed, "rm", "-f", "stealthbox2")
    up = docker_calls(installed, "compose", "up")
    assert removed and up
    calls = [call["argv"] for call in installed.calls("docker")]
    assert calls.index(removed[0]["argv"]) < calls.index(up[0]["argv"])


def test_the_box_left_under_a_temporary_name_by_a_recreate_cut_short_is_removed(installed):
    # The update to v2.0.1 (2026-11-30): compose up was stopped while it recreated the box, and
    # compose then ran it as ed958d2df719_stealthbox2 while every command looked for stealthbox2.
    has_image(installed)
    installed.script(docker={"inspect -f {{.State.Status}}": {"exit": 1, "stderr": "No such container"},
                             PROJECT_CONTAINERS: {"stdout": "ed958d2df719_stealthbox2\n"}})
    start_json(installed)
    assert docker_calls(installed, "rm", "-f", "ed958d2df719_stealthbox2")
    assert docker_calls(installed, "compose", "up")


def test_compose_up_carries_on_past_the_command_and_is_not_started_twice(installed):
    has_image(installed)
    installed.script(docker={"compose up": {"sleep": 3}})
    outcome, body = start_json(installed, extra_environment={"STEALTHBOX_START_SECONDS": "1"})
    assert outcome.code == 0 and body["state"] == "starting" and body["detail"] == "docker compose up is still working"
    outcome, body = start_json(installed, extra_environment={"STEALTHBOX_START_SECONDS": "1"})
    assert len(docker_calls(installed, "compose", "up")) == 1
    assert not docker_calls(installed, "rm")


def test_a_stopped_box_is_started_as_it_is(installed):
    has_image(installed)
    installed.script(docker={"inspect -f {{.State.Status}}": {"stdout": "exited"}})
    start_json(installed)
    assert not docker_calls(installed, "rm")
