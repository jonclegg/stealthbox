# Release log

Newest first. Each entry says what changed for its users and what an operator must do and what it costs. A release is a `v*` tag; its entry is headed `## v<version> (date)`.

**Releasing.** Set the version in `pyproject.toml` and `src/stealthbox/__init__.py`, head the release's entry `## v<version> (date)`, merge, run the bot-check module's `check-public.sh` against `main`, then push the tag `v<version>`. `.github/workflows/release.yml` builds the image for amd64 and arm64, pushes `ghcr.io/jonclegg/stealthbox:v<version>` and `:latest`, and publishes the release with this entry as its notes, marked latest (the installers install the latest `v*` release).

## v2.1.12 (2026-12-19)

A bot can list the owner's proxies and pick one for each browser, and the owner can open a browser of their own in the console (PR #30).

**For users.**
- `stealthbox proxies` lists the proxies a browser can leave through: the owner's own (`proxy`), and every proxy the owner's proxy directory lists, each with the place and country it leaves from. `stealthbox open --egress <egress>` opens a browser on one. Before, `--egress` took only `direct` or `proxy`. The API has the same as `GET /v1/proxies` and `POST /v1/browsers {"egress": "<egress>"}`.
- A browser on a named proxy takes its timezone and language from that proxy's exit IP, like any other. Its WebRTC gathers no candidates (the answer in the box is set up for `STEALTHBOX_PROXY` only).
- A browser the box refuses to open (a proxy name no proxy has, or `--egress proxy` with no proxy set) is now a 400 that points at `stealthbox proxies`. Before, the box's status was lost on the way and the bot got a 502 that pointed at `stealthbox status`.
- The console has a **New browser** button (the + beside the tabs, and on the empty screen). It asks for an address (a search works too; empty opens Google) and where to connect from: this computer or one of the listed proxies, named by country and place ("Sweden · Stockholm"). A browser on a proxy shows that country's code on its tab. The browser opens already taken over, so you can use it at once, and it shares the cookies of every other browser. It stays open until you close it or hand it back. Before, only a bot could open a browser.
- A browser you have taken over has a × on its tab that closes it. A browser its bot is driving has none: take it over first.
- A browser opens in about 1.3 s (25–28 s before). The box keeps one browser already started on the default way out, and one on the last other way out a browser was opened on (the owner's Sweden proxy, say), and hands it over when a browser is asked for on that way out; another is started in the background. It also keeps a copy of the saved profile made ahead of time, so a browser it has to start fresh does not wait for the copy (about 10 s of the old 25 s on the Dell, with a 900 MB profile). Measured on the Dell from the console: 1.2–2.3 s with one to three browsers open. The first browser on a way out not kept ready still takes 6–17 s. Both are made again after 30 minutes, so neither is older than that. Logins are the same either way: every new browser gets the main browser's live cookies when it opens.
- The ready browsers and the profile copy give way to the browsers in use: while the box's memory is tight (above 80% RAM, or 10% memory pressure) the ready browsers close and no copy is made, until a minute after it eases, and new ones are made only with RAM 15% below that line. With four or more browsers open in the Dell’s 6 GB, a new browser starts fresh (6–10 s).
- The console's New browser returns once the page has started loading, not when the site first answers (a second more through a far proxy).
- A browser refused for memory is now logged (`Refused a new browser: ...`).
- With no directory set nothing changes: `--egress` still takes `direct` and `proxy`, and a browser opened without it leaves as before.

**For operators.** Nothing to do unless you want named proxies: set `STEALTHBOX_PROXY_DIRECTORY` in `box/.env` to the address of a service of yours that answers `GET` with `{"proxies": [{"name", "url", "place", "country"}]}` (`url`: `http://`, `https://` or `socks5://`, no login), then `stealthbox stop` and `stealthbox start`. The box asks it each time, so proxies added to the service need no restart. The change itself costs nothing to run; the proxies cost whatever your service does. The spare profile copy takes as much disk as one more open browser's copy (the size of the saved profile, without its caches). The ready browsers hold memory while they wait (an idle Chrome on a new tab, a few hundred MB each), inside `STEALTHBOX_MEMORY_LIMIT`; `STEALTHBOX_READY_BROWSER=0` in `box/.env` turns them off.

## v2.1.11 (2026-12-18)

A bot can ask for the proxy by name (PR #29).

**For users.**
- `stealthbox open --egress proxy` opens a browser that leaves through the owner's proxy (`STEALTHBOX_PROXY`), and `--egress direct` one on this computer's own connection. Before, a bot could only pass `--site` and let the site table pick. `--egress` and `--site` cannot be given together. The API takes the same as `POST /v1/browsers {"egress": "proxy"}`.
- New setting `STEALTHBOX_DEFAULT_EGRESS` (`direct` or `proxy`): the way out of the main browser and of a browser opened for no site. Empty keeps today's behaviour (the proxy when one is set). `direct` keeps a proxy, for example one in another country, for the browsers that ask for it.

**For operators.** Nothing to do unless you want a proxy kept for named browsers: set `STEALTHBOX_PROXY` and `STEALTHBOX_DEFAULT_EGRESS=direct` in `box/.env`, then `stealthbox stop` and `stealthbox start`. A browser on the proxy takes its timezone and language from the proxy's country. The change itself costs nothing to run. A small cloud server as a proxy (for example an AWS t4g.nano running squid) costs about $7 a month with a fixed public IP, plus traffic.

## 2026-12-17: plain Chrome from the same connection in the README (PR #28)

**For users.** The README's results now answer "is it just the home connection?": stock Chrome, run through the same 80 sites from the same computer and connection with the same agent model, finished 27% of the tasks (61 of 223 attempts) where Stealthbox v2.1.8 finished 93%. It is a new column in the by-protection table, beside Browser Use's own plain-Chrome figure (50%, March, another network). No change to Stealthbox itself.

**For operators.** Nothing to do, and this change costs nothing. The Chrome run cost $5.61 in Browser Use credits; a re-run of v2.1.10 was started and stopped unfinished (at most $2.08: the agent credits left when it ran out), so the README still reports v2.1.8.

## 2026-12-14: benchmark results in the README (PR #27)

**For users.** The README now says how often sites let Stealthbox through: 93% of tasks finished (224 of 240) on Browser Use's Stealth Bench V1, 76 of 80 sites passed, measured on v2.1.8 on December 11 from a home connection. A table sets it beside Browser Use's published March 2026 results for eight other browsers, by protection, and names the four sites that blocked it. The line that called Stealthbox a rewrite and said nothing was measured is gone. No change to Stealthbox itself.

**For operators.** Nothing to do, and this change costs nothing. The benchmark run it reports cost $14.38 in Browser Use credits and $1.24 through OpenRouter.

## v2.1.10 (2026-12-12)

**For users.**
- Removed the fixed 3-browser cap (`task_browsers` / `STEALTHBOX_TASK_BROWSERS`): bots can open as many browsers as the container's RAM and swap allow, and CDP port allocation wraps across 1,000 ports instead of exhausting after 100 opens.
- The memory guard now accounts for swap gracefully instead of charging swapped pages against the RAM limit alone:
  - Admission and eviction measure committed RAM + swap against the container's combined `memory.max + memory.swap.max` limit (14 GB by default), swap use against `memory.swap.max`, pinned/unswappable RAM (`unevictable + kernel - slab_reclaimable`) against `memory.max`, and Linux cgroup v2 memory pressure (`memory.pressure` PSI) to detect active thrashing.
  - When active RAM exceeds 80% of the RAM limit (or PSI `some avg10` exceeds 10%), idle browsers freeze after 30 s instead of 300 s so Linux can page their cold memory cleanly into swap.
  - Soft memory eviction closes the longest-idle browser and spares actively used browsers (idle under 60 s); busy browsers close only at the emergency ceiling (commit > 92%, swap > 95%, or PSI `full avg10` > 40%) to prevent host OOM kills or hangs.
- `POST /input` now returns HTTP 404 instead of 500 if a browser closes while input is in flight.

**For operators.** Any `STEALTHBOX_TASK_BROWSERS` setting in `box/.env` is no longer read and can be removed. Update with `stealthbox update` once released (recreates the box, closing open browsers). No additional cost.

## v2.1.9 (2026-12-11)

**For users.**
- Opening a browser no longer fails now and then with "the box refused POST /sessions/<id>/open (500): 500 Internal Server Error" (PR #25). A new browser starts from a copy of the main browser's profile, taken while the main browser runs; when Chrome renamed one of its half-saved files (`.org.chromium.Chromium.*`) away during the copy, the whole open failed. Such a file is now left out of the copy. It hit 5 of 240 opens in the Dec 11 benchmark run, all on a freshly started box.

**For operators.** Update with `stealthbox update`; it recreates the box, so open browsers close. Nothing else to do. No cost.

## v2.1.8 (2026-12-10)

**For users.**
- Copy and paste in the console work both ways, and on a Mac (PR #24):
  - **Copy from the browser.** Text you copy in the box's browser (Ctrl+C, or ⌘C on a Mac) lands on your own computer's clipboard; a new **Copy** button next to Paste does the same. Before, copied text never left the box. One limit: if the first thing you copy after opening the console is text the box's clipboard already held, nothing comes over; anything new does.
  - **⌘ shortcuts on a Mac.** ⌘C, ⌘X, ⌘V, ⌘A, ⌘Z and ⌘Y now act in the box's browser. The box runs Linux and received them as Alt or Super shortcuts, so they did nothing; ⌘V in particular never pasted.
  - **Pasting again.** Every paste after the first now pastes the new text. Before, the box's browser kept pasting the first paste's text (its clipboard owner never changed, so it reused what it had cached); the box now clears the clipboard's owner before each paste.
  - **Full screen with a long address.** The address shrinks, so Take over, Hand back and Exit full screen stay on screen. Before, a long address pushed them past the window's edge.
- The console looks more finished: on a computer the browser's screen sits framed and slightly lifted, with a blue ring while you have control; tabs are cards with a coloured state dot; the address shows its site in bold; Live and You have control are pills; Copy and Paste sit under the screen, and what they did shows for a few seconds over it. Phones keep the screen edge to edge. The screenshots in `docs/images/console/` are new.

**For operators.** Update with `stealthbox update`; it recreates the box, so open browsers close. Nothing else to do. No cost.

## v2.1.7 (2026-12-10)

**For users.**
- Interactive visual verification puzzles (click-in-order symbol puzzles and drag-and-drop path/piece puzzles) solve much more reliably:
  - When a compact interactive visual puzzle modal is visible on a blocked page, the agent automatically sends a 2× zoomed close-up of the widget annotated with top and left page-CSS coordinate rulers alongside the full screenshot, and escalates immediately to the stronger vision model (`google/gemini-4-neon`, up to 12 escalation steps per message; persistent non-visual interactive checks also escalate after 4 steps instead of 6).
  - Generic security-verification modals are recognized as interactive blocks, and the agent must attempt solving interactive visual puzzles itself before handing off to the owner.
  - General guidance adds detailed instructions for click-in-order badges and drag-and-drop path/piece alignment (checking target characters, matching connector open ends, distinguishing placed pieces from empty gaps, and nudging slightly offset pieces flush).
- The CDP proxy now keeps sites from seeing `Runtime.enable` leaks from outside CDP clients: `Runtime.enable` is answered locally (clients that wait for `Runtime.executionContextCreated` events remain unsupported) and main-world `Runtime.evaluate` calls on page targets run in an isolated world.
- Slider, drag-and-drop, click-in-order, and press-and-hold bot checks pass much more reliably:
  - `drag` now moves along a curved human path at platform pointer cadence instead of uniform linear steps.
  - Press-and-hold checks run the full pre-hold pointer look on every attempt, narrow wide challenge wrappers down to their visible inner button iframe, and wait out post-completion redirects instead of clicking or reloading too early.
  - General agent guidance covers click-in-order puzzles, piece-fitting drags, and interstitial waits, and click-target inspection stops tagging non-interactive elements as repeated targets on multi-click image puzzles.
- Faster, more reliable model steps and automatic escalation on hard multi-step puzzles:
  - Default `model_max_tokens` is tightened from 8,000 to 4,000, and length-cutoff retries now ask with `reasoning: {"effort": "none"}` instead of doubling the token cap into a long reasoning loop.
  - Tasks stop promptly when cancelled during a model call (recording the spent step cleanly) and skip the post-click download pause while a bot check is active.

**For operators.** Update once released (`stealthbox update`); it recreates the box, so open browsers close. Default per-step model cost stays roughly the same (~$0.0002–$0.001/step on the default model). Interactive visual puzzles now escalate immediately to `google/gemini-4-neon` (up to 12 steps, typically $0.08–$0.24 per solved puzzle, bounded by the $0.50 per-message cost cap).

## v2.1.6 (2026-12-08)

**For users.**
- Press-and-hold checks pass more often (2026-12-08). Before a hold, the pointer now wanders over the page for a few seconds, 4 to 8 short moves within 200 px of the button, on the page, as a person reads the check first; then it reaches the button and holds as before. On a marketplace's check, fresh profiles each time from a home connection, holds that only reached and held were refused 8 times out of 8; with the wandering the second hold passed in 4 tries out of 4. This applies to the helper's holds and to every `hold` a caller sends to `/input`. The look over the page stays on the page. A hold takes about 2 to 13 seconds longer.
- The helper no longer reloads the page between holds (bot-check module botcheck-3). A refused hold is followed by a new button in its place, and the second hold often passes; reloading threw that chance away. On the same check, fresh profile each try, the helper passed 3 of 3 in 80 to 89 seconds, against 2 of 3 in 110 to 117 seconds with v2.1.3. It reloads only when a hold got no reaction at all.

**For operators.** Nothing to do once released (`stealthbox update`). No cost.

## v2.1.5 (2026-12-08)

**For users.**
- Opening a browser no longer fails about one time in twenty with a 502, "the browser could not be opened" (2026-12-07), as it still did in v2.1.4. Each browser's screen restarted itself the moment Stealthbox finished checking that it was up, and the window manager (openbox), starting just then, could not reach it and quit. The screen no longer restarts itself. If the window manager still fails, the error now says what it reported.

**For operators.** Update to the release that carries it (`stealthbox update`); it recreates the box, so open browsers close. No cost.

## v2.1.4 (2026-12-07)

**For users.**
- Opening a browser no longer fails now and then with a 502, "the browser could not be opened" (2026-12-07). Each browser gets a new screen, and Stealthbox set it up before that screen's window manager (openbox) had started: 12 of 20 opens failed so with the macOS persona on a GPU host, and a second try worked. Opening now waits for the window manager, up to 10 seconds, and fails saying so if it never starts.

**For operators.** Update to the release that carries it (`stealthbox update`); it recreates the box, so open browsers close. No cost. If an open still fails with "openbox on :N did not start", openbox's own output is in the box at `/tmp/openbox-N.log`.

## v2.1.3 (2026-12-05)

**For users.**
- Pasting into the browser from the console works (2026-12-05). The text never reached the remote browser: x11vnc, which serves each browser's screen, takes 8 to 45 seconds after a viewer connects before it can own the clipboard, and a paste in that time left the clipboard empty for as long as the console stayed open. The Paste button and Ctrl+V / ⌘V on the screen now paste at once.

**For operators.** Update to the release that carries it (`stealthbox update`); it recreates the box, so open browsers close. No cost.

## v2.1.2 (2026-12-03)

**For users.**
- The install explains Stealthbox first (PR #12): before anything is installed, the agent tells the owner what it is (a real Chrome that sites which block bots treat like a person's), that it runs in Docker on their computer, that the first download is about 2 GB, and that they can watch it in the console.
- The console password is optional: the agent asks whether the owner wants one. Without one the console opens on this computer only (a loopback address, no proxy, not shared, no `STEALTHBOX_URL`), as port 9222 already does; `stealthbox share` still asks for one first. Settings now has a **Set…** button to choose the first password from the console itself.
- The OpenRouter key is no longer asked for during the install. When a bot check stops an agent and there is no key, `stealthbox chat`'s answer tells it to recommend the key to the owner, who pastes it in the console's new **Settings → Model key** (OpenRouter checks it before it is saved). `stealthbox key` still gives a one-time link.
- Windows: after installing WSL the installer no longer asks for a restart when WSL already works without one (an owner was told to restart a Windows 11 PC that did not need it). The consent question says a restart "may" be needed.

**For operators.** Nothing to do; an install keeps its password if it has one. Stealthbox Cloud boxes set `STEALTHBOX_URL`, so their console still needs sign-in; the Cloud portal does not block the new `POST /v1/key` route (a user could replace their box's key from the browser). No cost.

## v2.1.1 (2026-12-02)

**For users.**
- The memory guard no longer closes browsers for page cache (2026-12-02): it read the kernel's page cache as memory in use, and the kernel lets that cache fill the container to its limit, so on a 6 GB laptop it closed a browser generating images on a chat site five times mid-generation with 265 MB of anon memory when measured. It now counts what the kernel cannot drop (anon, shared memory, unevictable and kernel memory, and swap) and leaves out the file cache, reclaimable slab and the swap cache. Swap still counts whole, so heavy swapping still trips it.

**For operators.** Update to the release that carries it; drop any `memory.reclaim` loop run as a workaround. No cost.

## v2.1.0 (2026-11-30)

**For users.**
- It is just Stealthbox now (PR #9): the folder is `~/.stealthbox`, the box's container `stealthbox`, its volumes `stealthbox_profile` and `stealthbox_cache`, and the image `ghcr.io/jonclegg/stealthbox`. Before, each was named `stealthbox2`. The version stays 2.x.

**For operators.**
- An install of v2.0.0 to v2.0.2 does not update in place: the installer stops (exit 4) and says to remove it first. To move one over and keep its sign-ins:
  1. `~/.stealthbox2/app/bin/stealthbox stop`, then `docker rm -f stealthbox2`.
  2. Copy the browser profile: `docker volume create stealthbox_profile`, then `docker run --rm -v stealthbox2_profile:/from -v stealthbox_profile:/to --entrypoint sh ghcr.io/jonclegg/stealthbox2:v2.0.2 -c "cp -a /from/. /to/"`.
  3. Move the folder: `mv ~/.stealthbox2 ~/.stealthbox` (it holds the data folder and `box/.env`). In `~/.stealthbox/app/box/.env`, change `STEALTHBOX_IMAGE=stealthbox2:local` to `STEALTHBOX_IMAGE=stealthbox:local` (`sed -i.bak 's/^STEALTHBOX_IMAGE=stealthbox2:local$/STEALTHBOX_IMAGE=stealthbox:local/' ~/.stealthbox/app/box/.env`). Re-create the driver venv in `~/.stealthbox/driver`: a venv does not survive a move.
  4. Run the installer again.
  On Windows the folder is `$HOME\.stealthbox2`.
- A Stealthbox 1 install in `~/.stealthbox` stops the installer too, with the steps to move it aside. No cost.

## v2.0.2 (2026-11-30)

**For users.**
- `stealthbox start`, `stealthbox update` and the installers no longer stop `docker compose up` halfway (PR #8). When an image download used most of a command's time, compose was stopped partway through, and left a copy of the box behind. A copy that was created and never started was handled in v2.0.1. A box left under a temporary name (`<id>_stealthbox`) by a recreate cut short was not: compose ran it under that name, and every command then said Stealthbox was not running (found updating v2.0.0 to v2.0.1 on a fresh Debian machine). `compose up` now carries on in the background like the image download, the command says the box is still starting, and the next `stealthbox start` picks it up. A copy of the box left under another name by an earlier version is removed first; the profile, data and settings are kept. macOS, Linux and Windows. Operators: if a box says "not running" after updating to v2.0.1, run `stealthbox start` once on v2.0.2. No cost.

## v2.0.1 (2026-11-30)

**For users.**
- The first install no longer stalls (PR #12): when the image download took most of the installer's time, `docker compose up` was stopped after it created the box's container, and every later `stealthbox start` then failed with "the container name is already in use". A container left created and never started is now removed before the box starts (macOS, Linux and Windows). Found on the first real install of v2.0.0 on a fresh Debian machine. Nothing to do: `stealthbox update`, or the installer, picks it up. No cost.

## v2.0.0 (2026-11-30)

The first release of the rewrite (version 2).

**For users.**
- The first release (2026-11-30, PR #6): install with `curl -fsSL https://raw.githubusercontent.com/jonclegg/stealthbox/main/install.sh | sh` (macOS, Linux) or `install.ps1` (Windows), or tell your coding agent "Install Stealthbox from https://github.com/jonclegg/stealthbox". The image is `ghcr.io/jonclegg/stealthbox:v2.0.0`, built for amd64 and arm64 by `.github/workflows/release.yml`. Nothing to do; no cost.
- Onboarding, tested on fresh machines (2026-11-29, PR #5): Debian 13 with Docker, Ubuntu 24.04 and Fedora 41 with Docker installed by the installer, macOS with OrbStack, and Windows Server 2022 with Docker Desktop on WSL 2, each run as an agent following `AGENTS.md` from "Install Stealthbox" to driving a browser. What changed:
  - Windows: Docker Desktop puts `docker.exe` and an extensionless `docker` script on the PATH, and the installer and the launcher ran both as one program, so every docker call failed; they use `docker.exe`. `stealthbox` typed in PowerShell runs as its own process, so `$s = stealthbox status --json` gets the answer (it got nothing). An out-of-date WSL (Windows Server's, "kernel file is not found") is updated with `wsl --update` instead of installed again, which asked for one restart after another. Docker Desktop's minutes-long first start is "still starting" (exit 0), not a setup step for the owner. With no winget, the installer says the owner must install Docker Desktop instead of asking consent for winget.
  - Every OS: another program on port 9222 or 8423 stops the start with the owner's step; on a Mac OrbStack published the ports anyway and the console link opened the other program. The installer's consent and re-run commands keep `--json`.
  - `AGENTS.md` and `examples/drive_it_yourself.py` set up Patchright in its own venv (a fresh Debian or Ubuntu has no pip, and its Python refuses `pip install`), and say how to get Python on Windows. The example waits for the results page before reading it (it read the front page).
  - The model key: `chat` without one says the key is optional and to ask the owner; the key page says what the key is for and that its use is billed to the owner's OpenRouter account.
  Nothing to do; no cost.
- The bot-check module's source left this repository (2026-11-29, PR #22) for a private one, `jonclegg/stealthbox-closed`, with the tests that name the vendors and widgets it knows, so this repository can be made public. The image is unchanged: it installs the module compiled from this repository's `botcheck-N` releases, as before. Developers: set `STEALTHBOX_CLOSED` to a checkout of the private repository to run the tests, or install the compiled module with `scripts/install-botcheck.sh` (Linux). The clean-machine test reads its ssh host from `STEALTHBOX_TEST_HOST`. Operators: a deploy that ran `closed/embed_guidance.py` from the app folder must run it from the private checkout. No cost.
- The README opens with the Stealthbox film (2026-11-29, PR #21): 48 seconds, its narration and screens made for Stealthbox (the one-bar console, a real Stealthbox browser, `stealthbox open`). The picture links to the film on wooten-labs.com. Nothing to do; no cost.
- `examples/drive_it_yourself.py` finds search boxes that are textareas (Google's), and clicks the box in one `/input` request and types in the next once the page has settled; `AGENTS.md` says to do the same. Found by Grok Bot on a shop, 2026-11-28: a click, the words and Return in one request lost the words while the page was still loading. Nothing to do; no cost.
- The model key is optional. Without one, `stealthbox status` exits 0 (it used to exit 4, "the owner must do something") and its `next` says that bots can open and drive browsers as usual and only `stealthbox chat` needs a key; `stealthbox start` no longer lists the key as missing, and its next step is `stealthbox open`. `AGENTS.md` step 5 asks the owner whether they want a key instead of requiring one. `chat` without a key still exits 4 with `next` `stealthbox key`. Nothing to do; no cost (no key means no OpenRouter spend).
- `AGENTS.md` and `examples/drive_it_yourself.py` now say which page a bot works in: the one its browser opened with (`pages[0]`), with a new window (never a tab) for a second page. The example used to open a page of its own. `AGENTS.md` also names the `origin` and `zoom` in `/input`'s answer. Found by Grok Bot following the documents, 2026-11-26. Nothing to do; no cost.
- Settings is a dialog over the console, closed with its ×, Escape or a click outside; the browser you were watching stays behind it. The password is one line with a **Change…** button that opens the form in place. Devices show when they signed in (no address and port). "Browser: Ready", "Share link" and "Model key: Set" are gone: the model key is mentioned only when it is missing. Nothing to do; no cost.
- The console gives the browser most of the window (2026-11-29). One bar along the top holds every open browser as a tab (a small preview and its site), the picked one's address, Live, **Take over** / **Hand back**, full screen and Settings (both now icons); the live screen fills the rest, edge to edge. The strip of large previews along the bottom and the heading row are gone. On an upright phone the tabs and the picked browser's controls take a row each; on a phone on its side the bar is one short row and Keyboard and Paste stand beside the screen, so the screen gets nearly all the height. Nothing to do; no cost.
- The console has **Full screen** again, as Stealthbox 1 had: the picked browser fills the screen, with Take over and Hand back in a bar under it. **Exit full screen**, or Escape, brings the console back. Where the browser cannot make an element full screen (iPhone Safari), the view covers the window instead. Nothing to do; no cost.
- Tell your coding agent "Install Stealthbox from <repository>". It reads `AGENTS.md`, runs the installer, asks you before it installs a container engine, and then uses the `stealthbox` command.
- **A browser per bot** (2026-11-26, `docs/design/browsers.md`). Every bot opens a browser of its own (`stealthbox open [--site <site>]`, or `POST /v1/browsers` with the API token) and names it by its id (`b_` and 22 letters and digits) in every call: its own Chrome, display, keyboard, mouse and CDP (`http://127.0.0.1:9222/sessions/<id>`). Two bots on one computer can no longer type into each other's pages (on 2026-11-26 a bot's script brought its tab forward while a sign-in waited in another tab of the one shared browser). `POST /input` takes `"browser"` and goes only to a page of that browser. `stealthbox browsers` lists them, `stealthbox close <id>` closes one; one nothing has used for 30 minutes closes by itself. A browser starts signed in where the owner is, and its cookies go back to the saved profile every minute and when it closes, so a sign-in made in one is in every browser opened after it. The box's list of browsers (`GET /` on 9222) and opening, closing or holding them are the API's too (the token); a bot reaches its own browser only by its id. When all are in use, a bot is told to close a browser it opened itself or wait. A browser where the agent asked a question stays open until the task is answered or closed, and an owner's takeover survives a restart of the API. The main browser on port 9222 is Stealthbox's own: its CDP answers only the API token, so a script that connected to `http://127.0.0.1:9222` must open a browser first and connect to its `cdp`.
- Getting unstuck: `stealthbox chat --browser <id> "<what you need>"` works in that browser's front page, where the bot left it, following windows it opens, and leaves it open where it stopped; the answer says where. A new task needs `--browser`; follow-ups do not. One task works in a browser at a time. A dialog open in the page is answered as the request needs, never just dismissed; a page that hangs ends the task without closing it. Gone: tasks with a browser of their own, `--tab` and the task field `tab` (now `browser`), and `stealthbox close <task>` (now `close-task`).
- When a page needs you (a sign-in, a payment), your agent sends you a link to the console at its browser: you take it over, do the step, hand it back and tell your agent, which answers "done, carry on". The console never asks you anything itself; every question is your agent's (`task.waiting.for` is `caller`, and `task.waiting.url` is set when only you can do it).
- The console shows the open browsers: a preview of each, the picked one live, **Take over** and **Hand back** (new routes `GET /v1/browsers`, `GET /v1/browsers/{id}`, `POST /v1/browsers/{id}/take` and `/give`, `GET /v1/browsers/{id}/shot`; `/viewer/{id}` is a browser's). Taking a browser over pauses a help run in it and refuses outside input until it is handed back.
- One vocabulary: a task is `working`, `waiting` (on your agent) or `stopped`.
- The command is the same on macOS, Linux and Windows. Every command takes `--json` and prints one JSON object; every failure says what to do next. `stealthbox start`, `stop` and `update` run on the computer; every other command goes into the box.
- A command that would take longer than about 90 seconds (the first image download, an update) returns within that time, says it is still going, and says which command checks again.
- Not carried over from Stealthbox 1: site tools, MCP servers, wallet and profiles, recordings, Google sign-in to the console, agent keys, the hosted tunnel.
- Saved logins are gone: no `logins`, `login-link` or `forget-login` commands, no Saved logins card in Settings, no `/v1/logins` and no `login` kind of one-time link. Stealthbox never types a password: when a site wants one, you sign in in the console in your agent's browser, and every browser opened after is signed in.
- Set up from anywhere: `stealthbox share` works before there is a console password and gives a one-time link through the share to choose one; the model key's link opens through the share too.
- `chat`, `wait` and `smoke` wait 75 seconds unless told. `key` has no `--wait`: run `stealthbox status` to see the key is set.
- A task's files and a smoke test's screenshots are given as paths on your computer (`task.files_folder`, `results[].screenshot`), not inside the box.
- The console's line of what a task is doing follows each step, Settings shows what is set up and the share's address, and a question's link works from where you are once the console is shared.
- To make a `chat` safe to run twice (a shell may stop it), give it `--task` and `--message-id`: the same ids and text again start nothing. The same goal sent again after a failed run now runs again, and every `next` that says to run `chat` names a new message id.
- A dialog a page opens while you have the browser, or while the task waits, is left for you; if it is still open when the agent takes the browser back it is cancelled, never answered OK, and the agent is told what it asked.
- The agent opens only plainly written web addresses (a host of letters, digits, dots and hyphens, maybe a port): odd spellings such as a backslash, a percent-encoded or fullwidth host, or a user name before `@` are refused, so none can reach this computer.
- The date the agent is told is the browser's own, whose timezone is the way out's, not the box's clock.
- On a Linux host the API token (`~/.stealthbox/data/api-token`) is yours, not root's, so a program of yours on that computer can call the task API with it (found 2026-11-22 running a program of the owner's on a Linux laptop). It is handed over at every start, so an install gets it on its next `stealthbox start`; nothing to do, no cost.
- Driving the browser yourself: `examples/drive_it_yourself.py`, and the Patchright fixes run as `python3 ~/.stealthbox/app/src/stealthbox/box/patchright_fixes.py`.
- On a Mac host (and wherever the Mac or Windows persona runs without a GPU) the agent's screenshots and the console's live view show the browser: they were a flat grey, and the agent worked from page text alone. A screenshot of one flat colour of a page that has content is no longer handed to the agent as the page; it is retried, and the run ends if it stays that way. Nothing to do; it costs nothing.
- `POST /input` moves like a person by itself: a `click` or `move` at a point reaches it from where the pointer is along a hand's path (curved, landing short and correcting, at the persona's mouse rate) and presses after a settle, the way Stealthbox's own agent does. New `hold` (press and hold at a point for `ms`, for press-and-hold checks) and `drag` (to `x2`, `y2`, for sliders). `type` with no `delay_ms` takes the agent's typist's pace (95-160 ms a key, was 90). Only `path` places the pointer exactly, for callers that make their own paths. A request now takes as long as the hand does (a reach is a few hundred ms, a hold its `ms`). A click where the pointer already is presses without moving, so two make a double-click. One request is at most 150 s of input, a hold at most 30 s, 2000 characters typed, 200 wheel notches, 5000 path points, and points no more than 400 px outside the viewport; more, or a field of the wrong kind (a wheel's `clicks` must be a whole number from 1), is refused with 400. If xdotool has to be stopped mid-request, the buttons and keys it pressed are let go.
- A new box no longer dies on its first start while fetching Widevine. The supervisor stopped only the main process of the browser it fetches with, then deleted that browser's scratch profile while the browser's helpers were still writing to it, and failed with "Directory not empty" (seen 2026-11-23 on a Mac, on the first fresh start tried). It now stops the whole process group and waits for it first. Nothing to do; no cost.
- A seventh fix to Patchright's driver fails every call in flight when the CDP connection closes; before, a check of a connection made as the box's control server restarted waited forever (found 2026-11-23: 1 run in 20 to 60 of the stack tests). If you drive a browser with your own Patchright, run the fixes again: `python3 ~/.stealthbox/app/src/stealthbox/box/patchright_fixes.py`. No cost.

**Operators.**
- Install: `curl -fsSL https://raw.githubusercontent.com/jonclegg/stealthbox/main/install.sh | sh` (macOS, Linux) or `install.ps1` (Windows). Without a container engine the installer changes nothing and exits 3 until `STEALTHBOX_INSTALL_DOCKER=yes` is set.
- The image is `ghcr.io/jonclegg/stealthbox:<release>` (amd64 and arm64), about 2 GB, downloaded once per release. A copy of the repository with no release builds the image on the computer instead.
- `/input` moving like a person needs nothing from an operator and costs nothing.
- An install without a release (built on this computer) now builds its image at every `stealthbox start`, so `update` or a pull of a clone runs the new code; before, start kept the image that was there. With nothing changed the build is Docker's cache, about a second; after a change it rebuilds only the changed layers (a minute or two for a code change), and the box is recreated, cutting off any task at work. Nothing to do.
- Saved logins removed: an install that saved any keeps `logins.enc` and `logins.key` in `~/.stealthbox/data`; nothing reads them any more, and they can be deleted. Sites already signed in stay signed in through the browser profile. No cost.
- Cost: nothing but the model's usage on the owner's OpenRouter key, the disk for the image and the browser profile, and up to 6 GB of memory for the box (`STEALTHBOX_MEMORY_LIMIT`).
- CI runs on GitHub-hosted runners: the fast tests, the browser tests, ShellCheck, a PowerShell parse check and an image build. The image build is skipped, with a notice on the run, while the prebuilt release files are in a private repository (CI checks with a HEAD request that they can be downloaded without a login), so a red image job is a real break.
- On a Linux host, where the box runs as root, a run's files and a smoke test's screenshots are handed to the data folder's owner as they are written, never through a symlink; reading a task no longer changes anything on disk. If the mount refuses, the task gets a note saying so. Nothing to do.
- Browsers per bot: `STEALTHBOX_TASK_BROWSERS` (3) caps the bots' open browsers, about 1 GB and a core each while in use; a bot that finds them all in use is refused (503) and closes one of its own or waits. New settings in `box/.env`: `STEALTHBOX_BROWSER_IDLE_SECONDS` (1800, an unused browser closes) and `STEALTHBOX_COOKIE_SAVE_SECONDS` (60). `STEALTHBOX_UNATTENDED_SECONDS` and `STEALTHBOX_IDLE_SECONDS` are gone (the box closes no browser by itself; an existing `.env` that sets them is simply not read for them). Compose now passes `STEALTHBOX_HOST_CDP_PORT` (from `STEALTHBOX_CDP_PORT`), so the CDP address a bot is given opens on this computer. An update restarts the box: browsers open at the time, and the task browsers of before, close; tasks from before keep their history but take no new message (they named no browser). Every bot or script that drove `http://127.0.0.1:9222` must open a browser first (`stealthbox open`). No cost beyond the memory of the browsers bots open.
- The egress table no longer learns from runs: the report a task's run sent when its page settled on a site went with the move to another way out mid-run. A browser keeps the way out it opened on (`stealthbox open --site <site>` picks the site's). Nothing to do.
- `STEALTHBOX_CONTAINER` may be set in `box/.env` as well as the environment; compose and both launchers read it alike. Nothing to do on an existing install.
- Not yet verified on real machines: the Windows launcher and installer, a first release and its image, the PCI device copy the launcher makes for the `linux` host kind.
- First real-site run of this version, on 2026-11-21, on a test box with no proxy and fresh notes: the twelve nightly tasks were run twice. 11 of 12 finished in each pass. The ticketing site blocked the box's address both times and the task asked for a person. Answers were checked against the final screenshot: 10 of 12 right in the first pass (the hotel task returned today's price because the model was not told the date; since fixed) and 11 of 12 in the second. Model cost was $0.10 for the first pass and $0.25 for the second; five steps on the stronger model made up $0.12 of the second total. The previous version finished 130 of 144 over twelve nights, with a proxy available for two of the sites and notes kept between nights.
- Not run at all: anything on Windows; a Mac host; a host with a GPU; the proxy way out; the console in iOS Safari. A public install is not possible until the prebuilt release files, which today sit in a private repository, can be downloaded by anyone.
