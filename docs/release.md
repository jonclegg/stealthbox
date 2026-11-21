# Release log

Newest first. Each entry says what changed for its users and what an operator must do and what it costs. A release is a `v*` tag; its entry is headed `## v<version> (date)`.

## Unreleased

Stealthbox 2: a clean rewrite. It runs beside an older Stealthbox (its container is `stealthbox2`, its folder `~/.stealthbox2`) and has not been released.

**For users.**
- Tell your coding agent "Install Stealthbox from <repository>". It reads `AGENTS.md`, runs the installer, asks you before it installs a container engine, and then uses the `stealthbox` command.
- One vocabulary: you give a task a goal; it is `working`, `waiting` (for you or for your agent) or `stopped`. When a page needs you, you finish that one step in the console, from any device, and press **Done, carry on**.
- The command is the same on macOS, Linux and Windows. Every command takes `--json` and prints one JSON object; every failure says what to do next. `stealthbox start`, `stop` and `update` run on the computer; every other command goes into the box.
- A command that would take longer than about 90 seconds (the first image download, an update) returns within that time, says it is still going, and says which command checks again.
- Not carried over from Stealthbox 1: site tools, MCP servers, wallet and profiles, recordings, Google sign-in to the console, agent keys, the hosted tunnel.
- Set up from anywhere: `stealthbox share` works before there is a console password and gives a one-time link through the share to choose one; the model key's link opens through the share too.
- `chat`, `wait` and `smoke` wait 75 seconds unless told. `key` has no `--wait`: run `stealthbox status` to see the key is set.
- A task's files and a smoke test's screenshots are given as paths on your computer (`task.files_folder`, `results[].screenshot`), not inside the box.
- The console's line of what a task is doing follows each step, Settings shows what is set up and the share's address, and a question's link works from where you are once the console is shared.
- Driving the browser yourself: `examples/drive_it_yourself.py`, and the Patchright fixes run as `python3 ~/.stealthbox2/app/src/stealthbox/box/patchright_fixes.py`.

**Operators.**
- Install: `curl -fsSL https://raw.githubusercontent.com/jonclegg/stealthbox/main/install.sh | sh` (macOS, Linux) or `install.ps1` (Windows). Without a container engine the installer changes nothing and exits 3 until `STEALTHBOX_INSTALL_DOCKER=yes` is set.
- The image is `ghcr.io/jonclegg/stealthbox2:<release>` (amd64 and arm64), about 2 GB, downloaded once per release. A copy of the repository with no release builds the image on the computer instead.
- Cost: nothing but the model's usage on the owner's OpenRouter key, the disk for the image and the browser profile, and up to 6 GB of memory for the box (`STEALTHBOX_MEMORY_LIMIT`).
- CI runs on GitHub-hosted runners: the fast tests, the browser tests, ShellCheck, a PowerShell parse check and an image build.
- `STEALTHBOX_CONTAINER` may be set in `box/.env` as well as the environment; compose and both launchers read it alike. Nothing to do on an existing install.
- Not yet verified on real machines: the Windows launcher and installer, a first release and its image, the PCI device copy the launcher makes for the `linux` host kind.
