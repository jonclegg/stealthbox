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
- To make a `chat` safe to run twice (a shell may stop it), give it `--task` and `--message-id`: the same ids and text again start nothing. The same goal sent again after a failed run now runs again, and every `next` that says to run `chat` names a new message id.
- A dialog a page opens while you have the browser, or while the task waits, is left for you; if it is still open when the agent takes the browser back it is cancelled, never answered OK, and the agent is told what it asked.
- The agent opens only plainly written web addresses (a host of letters, digits, dots and hyphens, maybe a port): odd spellings such as a backslash, a percent-encoded or fullwidth host, or a user name before `@` are refused, so none can reach this computer.
- The date the agent is told is the browser's own, whose timezone is the way out's, not the box's clock.
- Driving the browser yourself: `examples/drive_it_yourself.py`, and the Patchright fixes run as `python3 ~/.stealthbox2/app/src/stealthbox/box/patchright_fixes.py`.
- `POST /input` moves like a person by itself: a `click` or `move` at a point reaches it from where the pointer is along a hand's path (curved, landing short and correcting, at the persona's mouse rate) and presses after a settle, the way Stealthbox's own agent does. New `hold` (press and hold at a point for `ms`, for press-and-hold checks) and `drag` (to `x2`, `y2`, for sliders). `type` with no `delay_ms` takes the agent's typist's pace (95-160 ms a key, was 90). Only `path` places the pointer exactly, for callers that make their own paths. A request now takes as long as the hand does (a reach is a few hundred ms, a hold its `ms`). A click where the pointer already is presses without moving, so two make a double-click. One request is at most 150 s of input, a hold at most 30 s, 2000 characters typed, 200 wheel notches, 5000 path points, and points no more than 400 px outside the viewport; more, or a field of the wrong kind (a wheel's `clicks` must be a whole number from 1), is refused with 400. If xdotool has to be stopped mid-request, the buttons and keys it pressed are let go.

**Operators.**
- Install: `curl -fsSL https://raw.githubusercontent.com/jonclegg/stealthbox/main/install.sh | sh` (macOS, Linux) or `install.ps1` (Windows). Without a container engine the installer changes nothing and exits 3 until `STEALTHBOX_INSTALL_DOCKER=yes` is set.
- The image is `ghcr.io/jonclegg/stealthbox2:<release>` (amd64 and arm64), about 2 GB, downloaded once per release. A copy of the repository with no release builds the image on the computer instead.
- `/input` moving like a person needs nothing from an operator and costs nothing.
- Cost: nothing but the model's usage on the owner's OpenRouter key, the disk for the image and the browser profile, and up to 6 GB of memory for the box (`STEALTHBOX_MEMORY_LIMIT`).
- CI runs on GitHub-hosted runners: the fast tests, the browser tests, ShellCheck, a PowerShell parse check and an image build. The image build is skipped, with a notice on the run, while the prebuilt release files are in a private repository (CI checks with a HEAD request that they can be downloaded without a login), so a red image job is a real break.
- On a Linux host, where the box runs as root, a run's files and a smoke test's screenshots are handed to the data folder's owner as they are written, never through a symlink; reading a task no longer changes anything on disk. If the mount refuses, the task gets a note saying so. Nothing to do.
- `STEALTHBOX_CONTAINER` may be set in `box/.env` as well as the environment; compose and both launchers read it alike. Nothing to do on an existing install.
- Not yet verified on real machines: the Windows launcher and installer, a first release and its image, the PCI device copy the launcher makes for the `linux` host kind.
- First real-site run of this version, on 2026-11-21, on a test box with no proxy and fresh notes: the twelve nightly tasks were run twice. 11 of 12 finished in each pass. The ticketing site blocked the box's address both times and the task asked for a person. Answers were checked against the final screenshot: 10 of 12 right in the first pass (the hotel task returned today's price because the model was not told the date; since fixed) and 11 of 12 in the second. Model cost was $0.10 for the first pass and $0.25 for the second; five steps on the stronger model made up $0.12 of the second total. The previous version finished 130 of 144 over twelve nights, with a proxy available for two of the sites and notes kept between nights.
- Not run at all: anything on Windows; a Mac host; a host with a GPU; the proxy way out; the console in iOS Safari. A public install is not possible until the prebuilt release files, which today sit in a private repository, can be downloaded by anyone.
