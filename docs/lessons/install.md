# Lessons carried into the way in

The launcher (`bin/stealthbox`, `bin/stealthbox.ps1`), the installers (`install.sh`, `install.ps1`) and the documents for bots. Each rule says why it exists and which test guards it. Tests are in `tests/install/` and `tests/cli/test_documents.py`. The Windows scripts cannot be run where they are written: their rows are guarded by reading them as text (`test_windows_scripts.py`) and by a PowerShell parse in CI.

## The stop protocol

| Rule | Why | Test |
|---|---|---|
| Every stop that needs a person prints `STEALTHBOX_NEEDS: docker` or `user` and exits 3 or 4, in text and in JSON (`needs`, `next`) | A bot cannot tell "retry" from "ask the owner" from prose; Stealthbox 1 printed `Problem:` and exit 1 for OrbStack not ready, a missing compose plugin, Windows containers, podman and a port in use | `test_a_stop_that_needs_a_person_says_so_in_both_forms`, the `needs` tests in `test_installer.py` |
| No engine and no `STEALTHBOX_INSTALL_DOCKER=yes`: exit 3, nothing changed, the engine named | A coding agent must not install system software on its own | `test_without_an_engine_and_without_consent_it_changes_nothing_and_exits_3`, `test_a_mac_without_an_engine_names_orbstack_and_changes_nothing`, `test_no_engine_names_the_engine_it_would_install_and_installs_nothing` |
| Exit 3 is for installing an engine (or its compose plugin); exit 4 for what only the owner can do (start it, join the group, free a port or disk) | Stealthbox 1 answered "install Docker" when Docker was only stopped | `test_docker_installed_but_not_usable_without_consent_gives_the_owner_the_commands`, `NEEDS_STOPS` |
| A daemon that is not running is recognised in Docker 29's words too ("failed to connect to the docker API ... no such file or directory"), not only the older "Cannot connect to the Docker daemon" | On a clean Debian 13 machine the installer took Docker 29's message for an unknown failure and exited 1 ("docker info failed") instead of starting Docker with consent or asking the owner (2026-11-21) | `test_docker_not_running_with_consent_starts_it`, `test_docker_installed_but_not_usable_without_consent_gives_the_owner_the_commands` |
| Windows exit codes: run the installer as a file (`-File`); under `irm \| iex` it throws instead of `exit`, which would close the owner's terminal | `irm \| iex` has no exit code | `test_the_installer_is_safe_under_iex_and_under_a_file` |
| `--json` prints exactly one object; progress text is off, and nothing a subprocess prints reaches stdout | A bot parses stdout whole | `test_the_json_is_one_object_whatever_else_runs`, `test_wrong_usage_with_json_is_one_object` |
| No colour codes, ever | A bot reads the bytes | `assert_no_colour` in every start, stop, install test |

## Time

| Rule | Why | Test |
|---|---|---|
| Nothing waits without a limit; a start, stop or install returns within about 90 seconds and says which command checks again | A bot's shell stops a command after a minute or two and leaves a half-done install behind | `test_an_image_still_downloading_at_the_limit_is_reported_and_checked_again_later`, `test_an_engine_install_that_outlasts_the_limit_carries_on_and_is_checked_by_running_again`, `test_a_slow_first_start_is_passed_on_as_still_going`, `test_compose_up_still_working_at_the_limit_is_reported`, `test_a_box_that_is_not_ready_at_the_limit_is_reported`, `test_stop_still_working_at_the_limit_says_how_to_check` |
| A docker query is limited too (`docker info` that never answers fails, it does not hang) | A stuck engine would hold the shell forever | `test_an_engine_that_does_not_answer_fails_within_the_limit`, `test_a_status_that_hangs_does_not_hang_start` |
| A download or build carries on in the background, ignoring a hang-up, and holds none of the caller's pipes | The agent's shell waits for every process that holds its output | `test_a_download_does_not_hold_the_calling_shell_open`, the second `start` starts no second download |
| Asking again does not start the work again | A bot retrying must not restart a 2 GB download | `test_an_image_still_downloading_...` (one `pull`), `test_an_engine_install_that_outlasts_...` (one `get.docker.com`) |

## The box

| Rule | Why | Test |
|---|---|---|
| Compose runs in `box/`, where `compose.yml`, `.env` and `compose.override.yml` are | Run elsewhere, Stealthbox 1's `share` failed with "no configuration file" | `test_start_brings_the_box_up_and_says_it_is_ready` (cwd), `test_stop_takes_the_box_down_and_keeps_the_data` |
| Both launchers read the settings compose reads (the container's name, the data folder, the image, the ports) from the environment, then `box/.env`, with compose's defaults; every one is in `box/.env.example` | A name set in `box/.env` that compose used and the launcher did not would leave the launcher asking for a container that is not there | `test_the_launchers_and_the_compose_file_agree_on_every_setting`, `test_the_container_name_in_the_settings_file_is_the_one_compose_gives_the_box` |
| The compose project is named after the container (`${STEALTHBOX_CONTAINER:-stealthbox2}`) | First run in a container (2026-11-21): a box named `sb2test-box` still made `stealthbox2_profile` and `stealthbox2_default`, so a second box would share the first one's browser profile and its `up` would replace the first one's container | `test_it_runs_beside_an_older_stealthbox` |
| No file or folder in the repository has a colon in its name; the PCI device is copied to its bus address (`0000:00:02.0`) by `stealthbox start` | Windows can neither check out nor unpack a name with a colon | `test_the_intel_pci_bus_is_one_hd_520`, `test_the_pci_bus_the_software_block_mounts_is_the_hd_520_under_its_bus_address_byte_for_byte` |
| The host kind's block of `compose.yml` is written to `compose.override.yml`: Mac, Linux (GPU by the render node's kernel driver, Mesa's only), Windows opt-in by setting and no override | The persona must match the machine; NVIDIA's own driver is not one Mesa drives | `test_the_override_files_hold_each_kinds_block_unchanged`, `test_a_mac_gets_the_mac_block`, `test_linux_with_a_mesa_gpu_gets_the_gpu_block`, `test_linux_with_a_gpu_mesa_cannot_drive_is_software`, `test_the_windows_persona_is_opt_in_and_is_no_override` |
| `.env` is made from `.env.example` once, mode 600, and kept; nothing prints it | It may hold a proxy's password | `test_the_settings_file_is_created_once_and_kept` |
| The data folder is made by this user and read from the environment or `box/.env`; a leading `~/` is spelled out | On Linux the bind mount would be root's; Stealthbox 1 read it from the environment only, so `.env` was ignored; compose does not expand `~`; Windows has no HOME | `test_start_brings_the_box_up_and_says_it_is_ready`, `test_the_data_folder_can_be_set_in_the_settings_file_and_a_tilde_is_spelled_out` |
| A release's image is downloaded once and never replaced; a start never recreates a running box | A release's image never changes; Stealthbox 1's start always recreated, which cut runs off | `test_start_downloads_a_releases_image_once`, `test_the_box_is_not_recreated_when_it_is_already_running` |
| An image built on this computer is built again at every start (Docker's cache makes it about a second when nothing changed); the box is recreated only when the image did change | `update` replaced the source but kept the old image, because start only checked that one existed: the box ran the old code with no word of it (23.11.2026) | `test_a_built_image_is_built_again_at_every_start`, `test_an_image_still_building_at_the_limit_says_building` |
| A build that fails stops start, even with an older image there; a detached job on Windows runs in the box folder | Starting the old image would be the stale code again; PowerShell's detached `compose build` ran wherever the caller stood and found no compose.yml | `test_a_failed_build_stops_start_even_with_an_older_image`, `test_a_detached_docker_command_runs_in_the_box_folder` |
| OrbStack's `docker` is found outside the PATH, and its engine is used for Stealthbox's commands only | The owner's default Docker context must stay | `test_a_mac_with_orbstack_uses_its_engine_for_stealthbox_only`, `test_a_mac_with_another_running_engine_uses_it` |
| podman-docker is refused | It answers to `docker` but cannot run the compose stack | `test_podman_is_not_docker`, the launcher's podman stop |

## The installers

| Rule | Why | Test |
|---|---|---|
| The latest release must be a `v*` tag | The browser core, bot-check and llvmpipe releases are created with `--latest=false` but a wrong one must still be refused | `test_a_newest_release_that_is_not_a_stealthbox_version_is_refused` |
| Stage inside the home folder; swap by rename; clear leftovers; keep one `app.previous`; carry `box/.env`; the same release again replaces nothing | An interrupted run, a cross-filesystem move and a second run must all leave a working copy and the real previous one | `test_an_interrupted_download_is_cleaned_up_by_the_next_run`, `test_an_update_keeps_the_previous_copy_and_the_settings`, `test_running_it_twice_changes_nothing_the_second_time`, `test_a_download_that_is_not_stealthbox_is_refused_and_the_old_copy_stays` |
| `sudo` never waits on a prompt nobody can see | An agent has no terminal | `test_with_consent_but_no_sudo_it_hands_the_owner_the_commands` |
| The docker group applies only at the next login, so `setfacl` grants the socket now; minimal images have no `setfacl` and it is installed, else the owner is asked to log in again | Ubuntu cloud and Debian slim | `test_with_consent_linux_installs_docker_and_lets_the_user_use_it`, `test_a_group_that_applies_only_at_login_asks_the_owner_to_log_in_again` |
| The command's full path is printed and is in the JSON (`command`) | The new `PATH` reaches only new terminals; Stealthbox 1 left the bot with "command not found" | `test_the_text_output_says_where_the_command_is_and_what_is_ready`, `test_a_first_install_on_linux_downloads_the_latest_release_and_starts_it` |
| Piped from curl it reads no more of its own script | A child that reads standard input would eat the rest of a piped script | `test_piped_from_curl_it_runs_to_the_end_without_a_file` |
| Homebrew is looked for outside the PATH | A shell that did not read the owner's profile has no `brew` | `test_a_mac_with_consent_and_no_homebrew_opens_the_download_page_and_asks_the_owner` |

## On a clean machine

`tests/install/on-a-clean-machine/run.sh` installs the last commit, as a release tarball, on a
fresh Debian 13 machine (a privileged container with its own Docker engine). First run
2026-11-21 on the a cloud host test host, `--without-key`, the box image from a `docker save`: the whole
conversation passed (installer 85 s to a running box, then status, awkward arguments, the
password link, smoke with the screenshot opened as the tester, share and unshare through a real
tunnel, update keeping `box/.env`, stop and start; 7 min 50 s with building the machine).

| Rule | Why | Test |
|---|---|---|
| The machine and its image are `sb2-clean-machine` and `stealthbox2:clean-machine`; it publishes no ports, never mounts the host's Docker socket, and mounts one fresh folder under `TMPDIR`, which holds the source, the secrets, the scripts and the engine's image store; that store is removed from inside a container at the end | Test hosts run other containers; the machine is privileged | `run.sh` itself (by hand on a container host) |
| The engine's image store is a folder on the host's disk (`dockerd --data-root /test/engine`) | In the container's own layer it would be an overlay on an overlay, which the engine cannot use | `run.sh` (by hand) |
| A saved box image is tagged `stealthbox2:local` after loading | An install without a release runs that tag, and would otherwise try to build it, which needs the private release files | `conversation.sh` (by hand) |

## On Linux in CI (GitHub's runners, first run 2026-11-21)

The tests under `tests/install` had only ever run on a Mac. Run in a `python:3.12-slim` container (dash as `/bin/sh`), as root and as an ordinary user, they pass with these fixes.

| Rule | Why | Test |
|---|---|---|
| `gzip` is one of the sandbox's real tools | GNU tar (Linux) runs `gzip` as a separate program to read a `.tar.gz`, and the sandbox's PATH held neither; BSD tar (a Mac) reads gzip itself, so the installer's unpacking failed only on Linux | `test_the_installer_unpacks_its_download_with_only_the_sandbox_tools` |
| The fake `id` answers `-u` and `-un` as an ordinary user (`1000`, `tester`) unless a test sets `FAKE_ID_U` | The real `id` under root made the installer skip every `sudo` call the tests look for; five tests failed in a root container | `test_the_installer_acts_as_an_ordinary_user_whoever_runs_the_tests` |
| `Sandbox.install()` asserts the installer's exit code and shows its output | The document tests ran the launcher after a failed install and died on a missing file, hiding the installer's message | `test_a_failed_install_in_the_sandbox_shows_the_installers_own_output` |
| The image job checks with HEAD requests that the prebuilt release files can be downloaded without a login, and skips the build with a notice when they cannot | The files are release assets of a private repository, so every build failed for a reason that is not a break in the code | `test_the_image_build_is_skipped_only_when_the_release_files_need_a_login` |
| A test waits for what the product does, never a fixed time: the person answers a dialog once it is open; the notes of two devices are read once they settle; the box told to let a browser rest is waited for after the task's last answer; the Backspace after the last typed letter is waited for too | On the Linux runner the click came more than a second after the model's answer, the losing device's page showed Working before its refused press came back, and the pool's browser thread told the box a moment after the answer | `test_a_dialog_that_opens_while_the_user_has_taken_over_is_theirs_to_answer`, `test_i_two_devices_press_done_at_once`, `test_a_help_run_finishes_with_an_answer_and_a_saved_file`, `test_c_take_over_type_and_paste_then_hand_back` |

## Windows (read as text, never run here)

| Rule | Why | Test |
|---|---|---|
| `$ErrorActionPreference` is `Continue`, never `Stop` | Windows PowerShell 5.1 turns a native command's stderr into a terminating error under `Stop`, and `docker` writes there when the engine is down | `test_native_stderr_never_stops_the_script` |
| WSL before Docker Desktop, then a restart asked of the owner | Without WSL, Docker Desktop installs but never starts | `test_the_windows_lessons_are_kept` |
| TLS 1.2, `Unblock-File`, the registry PATH written unexpanded and broadcast, the folder left before the swap, the github.com redirect rather than the API | PowerShell 5.1 defaults to TLS 1.0, files from the internet are blocked, `SetEnvironmentVariable` expands the PATH, a folder in use cannot be moved, the API allows 60 requests an hour | `test_the_windows_lessons_are_kept` |
| Arguments are quoted by CommandLineToArgvW and given to `docker.exe` directly, never through `cmd.exe`; the scripts are ASCII | The old `.cmd` wrapper mangled `& \| < >` and `%`; PowerShell 5.1 reads a script without a byte-order mark as the local code page | `test_arguments_are_quoted_for_windows_and_never_given_to_cmd`, `test_the_scripts_are_plain_ascii` |

## The documents

| Rule | Why | Test |
|---|---|---|
| One document for bots, at most 120 lines, and no separate skill | Stealthbox 1 had three that disagreed (`--tab`, `status` shapes, the wallet) | `test_the_document_for_bots_is_short`, `test_there_is_one_document_for_bots` |
| Every `stealthbox` command, flag, argument, JSON field and setting in `AGENTS.md` and `README.md` exists; every wait and exit code it states is the client's and the launcher's; the "drive it yourself" lines name the pinned Patchright, files the installed app has, the port and the box's input route | A document must not tell a bot something the client cannot do; a bot sizes its shell's limit by the waits | `tests/cli/test_documents.py` |
| Where the client's `next` sentence tells a bot what to do, the document says "follow `next`" | A rule written twice drifts | `test_the_document_sends_a_bot_to_the_clients_own_next_sentence` |
