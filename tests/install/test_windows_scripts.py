"""The Windows scripts cannot be run here: there is no PowerShell and no Windows. These tests read them
as text and hold them to what the shell scripts do and to the Windows lessons, so a change that breaks
the parity or loses a lesson fails on any computer. CI parses them with PowerShell on Windows."""

import re

import pytest

from tests.install.conftest import REPOSITORY

LAUNCHER = (REPOSITORY / "bin" / "stealthbox.ps1").read_text()
INSTALLER = (REPOSITORY / "install.ps1").read_text()
SHELL_LAUNCHER = (REPOSITORY / "bin" / "stealthbox").read_text()
SHELL_INSTALLER = (REPOSITORY / "install.sh").read_text()
COMMAND_FILE = (REPOSITORY / "bin" / "stealthbox.cmd").read_text()

# Settings that only mean something on macOS and Linux.
UNIX_ONLY = {"STEALTHBOX_HOST_KIND", "STEALTHBOX_DRM_DIR", "STEALTHBOX_APPLICATIONS_DIR", "STEALTHBOX_TICK_SECONDS",
             "STEALTHBOX_BIN_DIR", "STEALTHBOX_BREW_DIRS", "STEALTHBOX_TARBALL_URL"}


def settings(text: str) -> set[str]:
    return set(re.findall(r"\bSTEALTHBOX_[A-Z_]+\b", text))


@pytest.mark.parametrize("name", ["bin/stealthbox.ps1", "install.ps1", "bin/stealthbox.cmd", "bin/stealthbox", "install.sh"])
def test_the_scripts_are_plain_ascii(name):
    # Windows PowerShell 5.1 reads a script with no byte-order mark as the local code page.
    (REPOSITORY / name).read_bytes().decode("ascii")


def test_the_launcher_reads_the_settings_the_shell_launcher_reads():
    expected = settings(SHELL_LAUNCHER) - UNIX_ONLY
    missing = sorted(name for name in expected if name not in LAUNCHER)
    assert not missing, missing


def test_the_installer_reads_the_settings_the_shell_installer_reads():
    expected = settings(SHELL_INSTALLER) - UNIX_ONLY
    missing = sorted(name for name in expected if name not in INSTALLER)
    assert not missing, missing
    assert "STEALTHBOX_ZIP_URL" in INSTALLER and "STEALTHBOX_RELEASE" in INSTALLER


@pytest.mark.parametrize("script", [LAUNCHER, INSTALLER], ids=["launcher", "installer"])
def test_the_exit_codes_and_the_needs_lines_are_the_shell_ones(script):
    for line in ("$ExitFailed = 1", "$ExitUsage = 2", "$ExitEngine = 3", "$ExitOwner = 4"):
        assert line in script
    assert 'STEALTHBOX_NEEDS: $needs' in script
    assert '"docker"' in script and '"user"' in script
    assert re.search(r'ok = \$false; error = \$problem; next =', script)


@pytest.mark.parametrize("script", [LAUNCHER, INSTALLER], ids=["launcher", "installer"])
def test_the_output_is_one_stream_without_colour(script):
    assert "Write-Host" not in script and "-ForegroundColor" not in script and "\x1b" not in script
    assert "[Console]::Out.WriteLine" in script and "[Console]::Error.WriteLine" in script


@pytest.mark.parametrize("script", [LAUNCHER, INSTALLER], ids=["launcher", "installer"])
def test_native_stderr_never_stops_the_script(script):
    # Windows PowerShell 5.1 turns a native command's stderr into a terminating error under "Stop".
    assert '$ErrorActionPreference = "Continue"' in script
    assert '$ErrorActionPreference = "Stop"' not in script


def test_the_launcher_has_the_same_commands_and_the_same_forwarding():
    for command in ('"start"', '"stop"', '"update"'):
        assert command in LAUNCHER
    assert '"exec", $script:Container, "stealthbox-client"' in LAUNCHER
    assert "ExitCode" in LAUNCHER
    # No redirection: the client's output and exit code go straight through.
    forward = LAUNCHER[LAUNCHER.index("function Send-ToBox"):LAUNCHER.index("function Show-Help")]
    assert "RedirectStandardOutput" not in forward and "UseShellExecute = $false" in forward


def test_arguments_are_quoted_for_windows_and_never_given_to_cmd():
    assert "function ConvertTo-WindowsArgument" in LAUNCHER and "CommandLineToArgvW" in LAUNCHER
    assert "cmd.exe /c" not in LAUNCHER and "Invoke-Expression" not in LAUNCHER
    assert "%*" in COMMAND_FILE and "-File" in COMMAND_FILE and "%~dp0stealthbox.ps1" in COMMAND_FILE
    assert "exit /b %errorlevel%" in COMMAND_FILE
    assert "double quotes" in COMMAND_FILE


def test_the_windows_lessons_are_kept():
    # Windows has no HOME for compose to read the data folder from.
    assert "STEALTHBOX_DATA_DIR" in LAUNCHER and "Windows has no HOME" in LAUNCHER
    # Docker Desktop needs WSL first, then a restart only when WSL does not work without one.
    assert INSTALLER.index("Install-Wsl") < INSTALLER.index("winget install")
    installed = INSTALLER.index('Invoke-ElevatedWsl @("--install", "--no-distribution")')
    assert installed < INSTALLER.index("if ((Test-Wsl) -and -not (Test-RestartPending)) { return }", installed) < INSTALLER.index(
        "Windows needs a restart to finish it", installed)
    assert "and Windows then needs a restart" not in INSTALLER
    assert "Tls12" in INSTALLER
    assert "Unblock-File" in INSTALLER
    assert 'DoNotExpandEnvironmentNames' in INSTALLER and "ExpandString" in INSTALLER and "SendMessageTimeout" in INSTALLER
    assert 'Set-Location $HOME' in INSTALLER
    assert "releases/latest" in INSTALLER and "-Method Head" in INSTALLER
    assert "--latest=false" in INSTALLER
    # Windows containers are refused, Linux containers are required.
    assert "Switch to Linux containers" in LAUNCHER and "Switch to Linux containers" in INSTALLER


def test_the_installer_is_safe_under_iex_and_under_a_file():
    assert "if ($PSCommandPath) { exit $code }" in INSTALLER
    assert "throw" in INSTALLER


def test_consent_is_required_before_anything_is_installed():
    assert INSTALLER.index("function Test-Consent") < INSTALLER.index("function Install-Wsl")
    for needle in ("function Install-DockerDesktop", "function Install-Wsl"):
        body = INSTALLER[INSTALLER.index(needle):]
        assert "Test-Consent" in body[:700]


def test_a_detached_docker_command_runs_in_the_box_folder():
    """`compose build` reads compose.yml from where it runs; the shell launcher enters the box
    folder first, and a detached PowerShell job ran wherever the caller stood."""
    start_detached = LAUNCHER[LAUNCHER.index("function Start-Detached"):LAUNCHER.index("function Wait-Detached")]
    assert "-WorkingDirectory $script:BoxDirectory" in start_detached
