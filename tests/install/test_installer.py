"""The installer, `install.sh`, run as a real subprocess against fake docker, curl, uname and
engine installers, in a home folder of its own."""

import json
import shutil
import stat
import subprocess
import time

import pytest

from tests.install.conftest import REPOSITORY, RELEASE, TEST_SHELL, assert_no_colour

RELEASE_IMAGE = f"ghcr.io/jonclegg/stealthbox:{RELEASE}"
GET_DOCKER = "https://get.docker.com"
ORBSTACK_PAGE = "https://orbstack.dev/download"


@pytest.fixture
def published(sandbox):
    sandbox.publish_release()
    return sandbox


def downloads(sandbox):
    return [call for call in sandbox.calls("curl") if "-o" in call["argv"] and "/dev/null" not in call["argv"]]


def installer_ran_well(outcome):
    assert outcome.code == 0, outcome.stderr
    assert_no_colour(outcome)
    return outcome.json()


def engine_installer(sandbox, destination: str, seconds: float = 0):
    """What get.docker.com does to this fake computer: the docker command appears."""
    template = sandbox.root / "docker-wrapper"
    template.write_text((sandbox.fake_bin / "docker").read_text())
    template.chmod(0o755)
    sandbox.remove_tool("docker")
    script = sandbox.root / "get-docker.sh"
    script.write_text(f'mkdir -p "$(dirname "{destination}")" && cp "{template}" "{destination}"\n')
    files = sandbox.scenario.get("curl_files", {})
    files[GET_DOCKER] = {"path": str(script), "sleep": seconds}
    sandbox.script(curl_files=files)


# ---------------------------------------------------------------- a first install

def test_a_first_install_on_linux_downloads_the_latest_release_and_starts_it(published):
    outcome = published.installer("--json")
    body = installer_ran_well(outcome)
    assert body["ok"] is True and body["state"] == "ready" and body["release"] == RELEASE
    assert body["command"] == str(published.bin_dir / "stealthbox")
    app = published.app
    assert (app / ".release").read_text() == RELEASE + "\n"
    assert (app / "MARKER").read_text() == RELEASE
    assert (app / "bin" / "stealthbox").stat().st_mode & stat.S_IXUSR
    assert (published.bin_dir / "stealthbox").resolve() == (app / "bin" / "stealthbox").resolve()
    assert not (published.home_dir / "app.previous").exists()
    assert not list(published.home_dir.glob(".download.*"))
    assert [call["argv"] for call in published.calls("docker", ["pull"])] == [["pull", RELEASE_IMAGE]]
    assert published.calls("docker", ["compose", "up"])


def test_the_release_comes_from_the_latest_tag_over_https_with_limits(published):
    installer_ran_well(published.installer("--json"))
    redirect, download = published.calls("curl")[0], downloads(published)[0]
    assert redirect["argv"][-1] == "https://github.com/jonclegg/stealthbox/releases/latest"
    assert download["argv"][-1] == "https://github.com/jonclegg/stealthbox/archive/refs/tags/v2.0.0.tar.gz"
    for call in (redirect, download):
        assert "--max-time" in call["argv"] and "--connect-timeout" in call["argv"]


def test_a_named_release_is_installed_instead_of_the_latest(published):
    published.publish_release("v1.9.0", latest=False)
    body = installer_ran_well(published.installer("--json", extra_environment={"STEALTHBOX_RELEASE": "v1.9.0"}))
    assert body["release"] == "v1.9.0"
    assert not [call for call in published.calls("curl") if "-w" in call["argv"]]
    assert docker_pulled(published) == ["ghcr.io/jonclegg/stealthbox:v1.9.0"]


def docker_pulled(sandbox):
    return [call["argv"][1] for call in sandbox.calls("docker", ["pull"])]


def test_a_source_address_override_installs_that_tarball_and_builds_the_image(sandbox):
    sandbox.script(curl_files={"https://example.test/stealthbox.tar.gz": {"path": str(sandbox.release_tarball("v0.0.0"))}})
    body = installer_ran_well(sandbox.installer("--json", extra_environment={
        "STEALTHBOX_TARBALL_URL": "https://example.test/stealthbox.tar.gz"}))
    assert body["release"] is None
    assert not (sandbox.app / ".release").exists()
    assert sandbox.calls("docker", ["compose", "build"]) and not sandbox.calls("docker", ["pull"])
    assert not [call for call in sandbox.calls("curl") if "-w" in call["argv"]]


def test_the_text_output_says_where_the_command_is_and_what_is_ready(published):
    outcome = published.installer()
    assert outcome.code == 0, outcome.stderr
    assert f"The stealthbox command is {published.bin_dir}/stealthbox" in outcome.stdout
    assert "use that full path" in outcome.stdout
    assert "Stealthbox is ready. Console: http://127.0.0.1:8423/console" in outcome.stdout
    assert_no_colour(outcome)


def test_piped_from_curl_it_runs_to_the_end_without_a_file(published):
    with open(REPOSITORY / "install.sh") as script:
        outcome = published.run(["sh", "-s", "--", "--json"], stdin=script)
    assert installer_ran_well(outcome)["state"] == "ready"


def test_the_json_is_one_object_whatever_else_runs(published):
    published.script(docker={"pull": {"stdout": "pulling...\n", "stderr": "progress\n"}})
    outcome = published.installer("--json")
    assert outcome.json()["ok"] is True
    assert "pulling" not in outcome.stdout


def test_the_command_goes_in_local_bin_with_the_path_line_once(published):
    environment = {"STEALTHBOX_BIN_DIR": str(published.home / ".local" / "bin")}
    installer_ran_well(published.installer("--json", extra_environment=environment))
    installer_ran_well(published.installer("--json", extra_environment=environment))
    line = 'export PATH="$HOME/.local/bin:$PATH"'
    for name in (".profile", ".zprofile", ".zshrc", ".bashrc"):
        assert (published.home / name).read_text().splitlines().count(line) == 1, name
    assert not (published.home / ".bash_profile").exists()


# ---------------------------------------------------------------- twice, and updates

def test_running_it_twice_changes_nothing_the_second_time(published):
    installer_ran_well(published.installer("--json"))
    dotenv = published.app / "box" / ".env"
    dotenv.write_text(dotenv.read_text() + "STEALTHBOX_PROXY=http://user:secret@proxy:8080\n")
    before = dotenv.read_text()
    body = installer_ran_well(published.installer("--json"))
    assert body["state"] == "ready" and body["release"] == RELEASE
    assert dotenv.read_text() == before
    assert len(downloads(published)) == 1
    assert not (published.home_dir / "app.previous").exists(), "the same release must not replace the previous copy"
    assert docker_pulled(published) == [RELEASE_IMAGE]


def test_an_update_keeps_the_previous_copy_and_the_settings(published):
    installer_ran_well(published.installer("--json"))
    dotenv = published.app / "box" / ".env"
    dotenv.write_text(dotenv.read_text() + "STEALTHBOX_PROXY=http://user:secret@proxy:8080\n")
    published.publish_release("v2.0.1")
    body = installer_ran_well(published.installer("--json"))
    assert body["release"] == "v2.0.1"
    assert (published.home_dir / "app.previous" / ".release").read_text() == RELEASE + "\n"
    assert (published.home_dir / "app.previous" / "MARKER").read_text() == RELEASE
    assert (published.app / ".release").read_text() == "v2.0.1\n"
    assert "STEALTHBOX_PROXY=http://user:secret@proxy:8080" in (published.app / "box" / ".env").read_text()
    assert docker_pulled(published) == [RELEASE_IMAGE, "ghcr.io/jonclegg/stealthbox:v2.0.1"]
    assert published.calls("docker", ["compose", "up"])[-1]["env"]["STEALTHBOX_IMAGE"].endswith(":v2.0.1")


def test_update_through_the_launcher_does_the_same(published):
    installer_ran_well(published.installer("--json"))
    published.publish_release("v2.0.1")
    outcome = published.launcher("update", "--json")
    assert installer_ran_well(outcome)["release"] == "v2.0.1"
    assert (published.home_dir / "app.previous").is_dir()


def test_an_interrupted_download_is_cleaned_up_by_the_next_run(published):
    (published.home_dir / ".download.AbCdEf").mkdir(parents=True)
    (published.home_dir / ".download.AbCdEf" / "half").write_text("x")
    installer_ran_well(published.installer("--json"))
    assert not list(published.home_dir.glob(".download.*"))


# ---------------------------------------------------------------- without a container engine

def test_without_an_engine_and_without_consent_it_changes_nothing_and_exits_3(published):
    published.remove_tool("docker")
    before = published.snapshot()
    outcome = published.installer("--json")
    assert outcome.code == 3 and outcome.needs_line() == "docker"
    body = outcome.json()
    assert body["needs"] == "docker" and "Docker Engine" in body["next"]
    # The command to run with consent keeps --json, as the agent ran it.
    assert f"STEALTHBOX_INSTALL_DOCKER=yes sh {REPOSITORY / 'install.sh'} --json  " in body["next"]
    assert "Nothing has been installed or changed" in body["next"]
    assert published.snapshot() == before == []
    assert not downloads(published) and not published.calls("sudo")
    text = published.installer()
    assert text.code == 3 and "Next: " + body["next"].replace(" --json  ", "  ") in text.stderr
    assert_no_colour(text)


def test_the_consent_line_for_a_piped_install_downloads_the_installer_again(published):
    published.remove_tool("docker")
    with open(REPOSITORY / "install.sh") as script:
        outcome = published.run(["sh", "-s", "--", "--json"], stdin=script)
    assert outcome.code == 3
    assert ("curl -fsSL https://raw.githubusercontent.com/jonclegg/stealthbox/main/install.sh | "
            "STEALTHBOX_INSTALL_DOCKER=yes sh") in outcome.json()["next"]


def test_a_mac_without_an_engine_names_orbstack_and_changes_nothing(published):
    published.remove_tool("docker")
    outcome = published.installer("--json", extra_environment={"FAKE_UNAME_S": "Darwin"})
    assert outcome.code == 3 and outcome.needs_line() == "docker"
    assert "OrbStack" in outcome.json()["next"]
    assert published.snapshot() == []


def test_with_consent_linux_installs_docker_and_lets_the_user_use_it(published):
    engine_installer(published, str(published.fake_bin / "docker"))
    published.script(docker={"info": {"answers": [
        {"exit": 1, "stderr": "permission denied while trying to connect to the Docker daemon socket"}, {"exit": 0}]}})
    outcome = published.installer("--json", extra_environment={"STEALTHBOX_INSTALL_DOCKER": "yes"})
    assert installer_ran_well(outcome)["state"] == "ready"
    sudo_commands = [call["argv"] for call in published.calls("sudo")]
    assert ["sh"] in sudo_commands
    ordered = [argv[:2] for argv in sudo_commands if argv[0] in ("systemctl", "usermod", "setfacl")]
    assert ordered == [["systemctl", "enable"], ["usermod", "-aG"], ["setfacl", "-m"]]
    assert [call for call in published.calls("curl") if call["argv"][-1] == GET_DOCKER]


def test_with_consent_but_no_sudo_it_hands_the_owner_the_commands(published):
    published.remove_tool("docker")
    published.script(sudo={"-n": {"exit": 1}, "-v": {"exit": 1}})
    outcome = published.installer("--json", extra_environment={"STEALTHBOX_INSTALL_DOCKER": "yes"})
    assert outcome.code == 4 and outcome.needs_line() == "user"
    assert "get.docker.com" in outcome.json()["next"] and "usermod" in outcome.json()["next"]
    assert not downloads(published)


def test_a_failed_engine_install_is_a_failure_with_its_output(published):
    engine_installer(published, str(published.fake_bin / "docker"))
    (published.root / "get-docker.sh").write_text("echo 'E: Unable to locate package' >&2; exit 100\n")
    outcome = published.installer("--json", extra_environment={"STEALTHBOX_INSTALL_DOCKER": "yes"})
    assert outcome.code == 1 and outcome.needs_line() is None
    assert "Unable to locate package" in outcome.json()["error"]


# How each Docker says its daemon is not running: before 29, and 29's (a clean Debian 13
# machine, 2026-11-21, which the installer took for an unknown failure and exited 1).
DAEMON_NOT_RUNNING = [
    "Cannot connect to the Docker daemon. Is the docker daemon running?",
    "Server:\nfailed to connect to the docker API at unix:///var/run/docker.sock; check if the path is correct and "
    "if the daemon is running: dial unix /var/run/docker.sock: connect: no such file or directory",
]


@pytest.mark.parametrize("message", ["permission denied while trying to connect", *DAEMON_NOT_RUNNING])
def test_docker_installed_but_not_usable_without_consent_gives_the_owner_the_commands(published, message):
    published.script(docker={"info": {"exit": 1, "stderr": message}})
    outcome = published.installer("--json")
    assert outcome.code == 4 and outcome.needs_line() == "user"
    next_step = outcome.json()["next"]
    assert "usermod" in next_step and "STEALTHBOX_INSTALL_DOCKER=yes" in next_step
    assert published.snapshot() == []


@pytest.mark.parametrize("message", DAEMON_NOT_RUNNING)
def test_docker_not_running_with_consent_starts_it(published, message):
    published.script(docker={"info": {"answers": [{"exit": 1, "stderr": message}, {"exit": 0}]}})
    outcome = published.installer("--json", extra_environment={"STEALTHBOX_INSTALL_DOCKER": "yes"})
    assert installer_ran_well(outcome)["state"] == "ready"
    assert [call["argv"][:3] for call in published.calls("sudo") if call["argv"][0] == "systemctl"] == [
        ["systemctl", "enable", "--now"]]


def test_a_group_that_applies_only_at_login_asks_the_owner_to_log_in_again(published):
    published.remove_tool("setfacl")
    published.remove_tool("apt-get")
    published.remove_tool("dnf")
    published.script(docker={"info": {"exit": 1, "stderr": "permission denied while trying to connect"}})
    outcome = published.installer("--json", extra_environment={"STEALTHBOX_INSTALL_DOCKER": "yes"})
    assert outcome.code == 4 and outcome.needs_line() == "user"
    assert "log out and back in" in outcome.json()["next"]


def test_podman_is_not_docker(published):
    published.script(docker={"--version": {"stdout": "podman version 5.0.0"}})
    outcome = published.installer("--json")
    assert outcome.code == 4 and outcome.needs_line() == "user"
    assert "podman-docker" in outcome.json()["error"]


def test_docker_that_hangs_fails_within_the_limit(published):
    published.script(docker={"info": {"sleep": 6}})
    outcome = published.installer("--json", extra_environment={"STEALTHBOX_COMMAND_SECONDS": "1"})
    assert outcome.code == 1 and outcome.seconds < 5
    assert outcome.needs_line() is None


def test_a_missing_compose_plugin_needs_consent_and_then_is_installed(published):
    published.script(docker={"compose version": {"exit": 1, "stderr": "docker: 'compose' is not a docker command."}})
    outcome = published.installer("--json")
    assert outcome.code == 3 and outcome.needs_line() == "docker"
    assert "compose plugin" in outcome.json()["error"]
    assert published.snapshot() == []
    published.script(docker={"compose version": {"answers": [{"exit": 1}, {"exit": 0, "stdout": "v2"}]}})
    consented = published.installer("--json", extra_environment={"STEALTHBOX_INSTALL_DOCKER": "yes"})
    assert installer_ran_well(consented)["state"] == "ready"
    assert any(call["argv"][:2] == ["apt-get", "install"] for call in published.calls("sudo"))


def test_a_missing_compose_plugin_with_no_package_manager_asks_the_owner(published):
    for tool in ("apt-get", "dnf"):
        published.remove_tool(tool)
    published.script(docker={"compose version": {"exit": 1}})
    outcome = published.installer("--json", extra_environment={"STEALTHBOX_INSTALL_DOCKER": "yes"})
    assert outcome.code == 4 and outcome.needs_line() == "user"
    assert "docs.docker.com/compose" in outcome.json()["next"]


# ---------------------------------------------------------------- macOS

MAC = {"FAKE_UNAME_S": "Darwin", "FAKE_UNAME_M": "arm64"}


def test_a_mac_with_orbstack_uses_its_engine_for_stealthbox_only(published):
    (published.applications / "OrbStack.app").mkdir()
    body = installer_ran_well(published.installer("--json", extra_environment=MAC))
    assert body["state"] == "ready"
    assert {call["env"].get("DOCKER_CONTEXT") for call in published.calls("docker")} == {"orbstack"}


def test_a_mac_with_another_running_engine_uses_it(published):
    body = installer_ran_well(published.installer("--json", extra_environment=MAC))
    assert body["state"] == "ready"
    assert not any("DOCKER_CONTEXT" in call["env"] for call in published.calls("docker"))


def test_a_mac_with_consent_installs_orbstack_with_homebrew(published):
    engine_installer(published, str(published.home / ".orbstack" / "bin" / "docker"))
    published.script(effects={"brew": f'mkdir -p "{published.applications}/OrbStack.app"; '
                                      f'mkdir -p "{published.home}/.orbstack/bin"; '
                                      f'cp "{published.root}/docker-wrapper" "{published.home}/.orbstack/bin/docker"'})
    outcome = published.installer("--json", extra_environment={**MAC, "STEALTHBOX_INSTALL_DOCKER": "yes"})
    assert installer_ran_well(outcome)["state"] == "ready"
    assert published.calls("brew")[0]["argv"] == ["install", "--cask", "orbstack"]


def test_a_mac_with_consent_and_no_homebrew_opens_the_download_page_and_asks_the_owner(published):
    published.remove_tool("docker")
    published.remove_tool("brew")
    outcome = published.installer("--json", extra_environment={**MAC, "STEALTHBOX_INSTALL_DOCKER": "yes"})
    assert outcome.code == 4 and outcome.needs_line() == "user"
    assert ORBSTACK_PAGE in outcome.json()["next"]
    assert published.calls("open")[0]["argv"] == [ORBSTACK_PAGE]


def test_an_old_macos_is_told_which_engines_support_it(published):
    published.remove_tool("docker")
    published.script(sw_vers={"-productVersion": {"stdout": "13.6"}})
    outcome = published.installer("--json", extra_environment=MAC)
    assert outcome.code == 4 and outcome.needs_line() == "user"
    assert "Colima" in outcome.json()["next"] and "macOS 13" in outcome.json()["error"]


def test_a_mac_engine_without_compose_asks_the_owner_to_update_it(published):
    published.script(docker={"compose version": {"exit": 1}})
    outcome = published.installer("--json", extra_environment=MAC)
    assert outcome.code == 4 and outcome.needs_line() == "user"
    assert "docker compose" in outcome.json()["error"]


# ---------------------------------------------------------------- stops before the engine

@pytest.mark.parametrize("tool", ["curl", "tar", "mktemp"])
def test_a_missing_tool_needs_the_owner(published, tool):
    published.remove_tool(tool)
    outcome = published.installer("--json")
    assert outcome.code == 4 and outcome.needs_line() == "user"
    assert tool in outcome.json()["error"]
    assert published.snapshot() == []


def test_a_computer_that_is_not_a_mac_or_linux_is_wrong_usage(published):
    outcome = published.installer("--json", extra_environment={"FAKE_UNAME_S": "FreeBSD"})
    assert outcome.code == 2 and "install.ps1" in outcome.json()["next"]


def test_an_unsupported_processor_is_a_plain_failure(published):
    outcome = published.installer("--json", extra_environment={"FAKE_UNAME_M": "armv7l"})
    assert outcome.code == 1 and "armv7l" in outcome.json()["error"]


def test_run_with_sudo_is_wrong_usage(published):
    outcome = published.installer("--json", extra_environment={"FAKE_ID_U": "0", "SUDO_USER": "owner"})
    assert outcome.code == 2 and "not with sudo" in outcome.json()["next"]


def test_unknown_arguments_are_wrong_usage(published):
    outcome = published.installer("--force")
    assert outcome.code == 2 and "takes only --json" in outcome.stderr


def test_the_installer_unpacks_its_download_with_only_the_sandbox_tools(published):
    """GNU tar (Linux) runs gzip as a program of its own to read a .tar.gz; BSD tar (a Mac) does not."""
    assert installer_ran_well(published.installer("--json"))["state"] == "ready"
    assert (published.app / ".release").read_text().strip() == RELEASE


def test_the_installer_acts_as_an_ordinary_user_whoever_runs_the_tests(published):
    """Under root the installer calls nothing through sudo, so the tests would find no sudo call to check."""
    outcome = published.run(["sh", "-c", "echo $(id -u) $(id -un)"])
    assert outcome.stdout.split() == ["1000", "tester"]


def test_a_failed_install_in_the_sandbox_shows_the_installers_own_output(sandbox):
    # No release is published, so the installer cannot download one.
    with pytest.raises(AssertionError, match=r"the installer failed \(exit 1\)[\s\S]*\"ok\": false"):
        sandbox.install()


def test_no_home_folder_is_a_failure(published):
    outcome = published.installer("--json", extra_environment={"HOME": ""})
    assert outcome.code == 1 and "HOME" in outcome.json()["error"]


def test_a_newest_release_that_is_not_a_stealthbox_version_is_refused(published):
    published.script(latest_redirect="https://github.com/jonclegg/stealthbox/releases/tag/core-156.0.8078.47-linux.2")
    outcome = published.installer("--json")
    assert outcome.code == 1 and "core-156" in outcome.json()["error"]
    assert "STEALTHBOX_RELEASE=v<version>" in outcome.json()["next"]
    assert published.snapshot() == []


def test_a_release_name_that_is_not_a_version_is_refused(published):
    outcome = published.installer("--json", extra_environment={"STEALTHBOX_RELEASE": "main"})
    assert outcome.code == 1 and "not a Stealthbox release" in outcome.json()["error"]


def test_a_release_that_cannot_be_downloaded_is_a_failure_that_leaves_nothing(sandbox):
    sandbox.script(latest_redirect="https://github.com/jonclegg/stealthbox/releases/tag/v9.9.9")
    outcome = sandbox.installer("--json")
    assert outcome.code == 1 and "could not download" in outcome.json()["error"]
    assert not sandbox.app.exists() and not list(sandbox.home_dir.glob(".download.*"))


def test_a_download_that_is_not_stealthbox_is_refused_and_the_old_copy_stays(published):
    installer_ran_well(published.installer("--json"))
    bogus = published.root / "bogus.tar.gz"
    bogus.write_bytes(b"not a tarball")
    published.script(curl_files={"https://example.test/bogus.tar.gz": {"path": str(bogus)}})
    outcome = published.installer("--json", extra_environment={"STEALTHBOX_TARBALL_URL": "https://example.test/bogus.tar.gz"})
    assert outcome.code == 1
    assert (published.app / "MARKER").read_text() == RELEASE


# ---------------------------------------------------------------- time limits

def test_an_engine_install_that_outlasts_the_limit_carries_on_and_is_checked_by_running_again(published):
    engine_installer(published, str(published.fake_bin / "docker"), seconds=3)
    environment = {"STEALTHBOX_INSTALL_DOCKER": "yes", "STEALTHBOX_START_SECONDS": "1"}
    first = published.installer("--json", extra_environment=environment)
    assert first.code == 0 and first.seconds < 3
    body = first.json()
    assert body["state"] == "installing" and "Docker Engine" in body["detail"]
    assert "STEALTHBOX_INSTALL_DOCKER=yes sh" in body["next"]
    assert not downloads(published)
    deadline = time.monotonic() + 10
    while not (published.home_dir / "jobs" / "docker-engine.status").exists() and time.monotonic() < deadline:
        time.sleep(0.2)
    second = published.installer("--json", extra_environment={"STEALTHBOX_INSTALL_DOCKER": "yes"})
    assert installer_ran_well(second)["state"] == "ready"
    assert len([call for call in published.calls("curl") if call["argv"][-1] == GET_DOCKER]) == 1


def test_a_slow_first_start_is_passed_on_as_still_going(published):
    published.script(docker={"pull": {"sleep": 4}})
    outcome = published.installer("--json", extra_environment={"STEALTHBOX_START_SECONDS": "3"})
    assert outcome.code == 0 and outcome.seconds < 8
    body = outcome.json()
    assert body["state"] == "starting" and body["release"] == RELEASE
    assert body["next"].startswith("Run stealthbox start again")


def test_a_start_that_needs_the_owner_passes_its_exit_code_and_stop_on(published):
    published.script(docker={"compose up": {"exit": 1, "stderr": "port is already allocated"}})
    published.script(docker={"pull": {"exit": 0}})
    outcome = published.installer("--json")
    assert outcome.code == 4 and outcome.needs_line() == "user"
    body = outcome.json()
    assert body["needs"] == "user" and body["release"] == RELEASE and body["command"]


def test_run_from_its_own_folder_the_consent_line_runs_that_file_again(published):
    # `sh install.sh --json` in the folder that holds it: $0 has no folder in it.
    published.remove_tool("docker")
    shutil.copy(REPOSITORY / "install.sh", published.root / "install.sh")
    outcome = published.run([*(TEST_SHELL or ["sh"]), "install.sh", "--json"])
    assert outcome.code == 3
    assert "If they agree, run: STEALTHBOX_INSTALL_DOCKER=yes sh install.sh --json  " in outcome.json()["next"]


def test_an_install_from_before_the_rename_stops_with_the_owners_steps(published):
    (published.home / ".stealthbox2" / "app").mkdir(parents=True)
    outcome = published.installer("--json")
    assert outcome.code == 4 and outcome.needs_line() == "user"
    body = outcome.json()
    assert "before Stealthbox's rename" in body["error"] and "docker rm -f stealthbox2" in body["next"]
    assert not (published.home / ".stealthbox" / "app").exists()


def test_a_stealthbox_1_install_stops_with_the_owners_steps(published):
    (published.home / ".stealthbox" / "app" / "agent").mkdir(parents=True)
    outcome = published.installer("--json")
    assert outcome.code == 4 and "version 1" in outcome.json()["error"]
    assert (published.home / ".stealthbox" / "app" / "agent").is_dir()


def test_another_home_is_not_held_up_by_earlier_installs(published):
    (published.home / ".stealthbox2" / "app").mkdir(parents=True)
    outcome = published.installer("--json", extra_environment={"STEALTHBOX_HOME": str(published.home / "elsewhere")})
    assert outcome.code == 0, outcome.stderr
