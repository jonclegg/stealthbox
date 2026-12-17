# Stealthbox

A browser for the sites that block your agent.

[![Watch the Stealthbox film (48 seconds)](docs/images/film-poster.jpg)](https://wooten-labs.com/stealthbox/media/stealthbox-promo.mp4)

Stealthbox is a browser with its own agent, running in a box on your computer. Stores, hotels and listing sites treat it like a person's browser, so the task gets finished instead of ending at "Access denied." It is free, and its agent and console are open source.

## How often sites let it through

On Browser Use's [Stealth Bench V1](https://github.com/browser-use/benchmark), 80 sites behind Cloudflare, PerimeterX, DataDome, Akamai and others, with the same agent model driving every browser, Stealthbox finished **93%** of the tasks (224 of 240 attempts, three per site). The best cloud browser, Browser Use's own (they publish the benchmark), finished 77%. Stealthbox got through on 76 of the 80 sites, and on 72 of them all three times.

![Stealth Bench V1, tasks finished: Stealthbox 93%, Browser Use Cloud 77%, Anchor 72%, Kernel 68%, Browserless 57%, Steel 47%, Browserbase 43%, Hyperbrowser 40%, plain Chrome 50%](docs/images/stealth-bench.svg)

Share of tasks finished, by the protection the benchmark lists for each site. The best in each row is in bold. The rows at the bottom have only one to four sites each, so one site moves them a long way.

| Protection (sites) | Stealthbox | Plain Chrome, same connection | Browser Use Cloud | Anchor | Kernel | Browserless | Steel | Browserbase | Hyperbrowser | Plain Chrome (Browser Use) |
|---|---|---|---|---|---|---|---|---|---|---|
| Cloudflare (22) | 92% | 23% | **93%** | 74% | 80% | 58% | 61% | 67% | 44% | 54% |
| PerimeterX / HUMAN (18) | **94%** | 15% | 81% | 81% | 31% | 28% | 26% | 22% | 30% | 28% |
| DataDome (13) | **92%** | 17% | 69% | 76% | 62% | 69% | 59% | 12% | 36% | 68% |
| Akamai (6) | **100%** | 11% | 80% | 67% | **100%** | 56% | 17% | 13% | 11% | 0% |
| reCAPTCHA (6) | **100%** | 65% | 80% | 78% | 89% | 83% | 72% | 83% | 83% | 77% |
| Custom (5) | **100%** | 77% | 80% | 80% | **100%** | 87% | 83% | 85% | 73% | 80% |
| GeeTest (4) | 75% | 50% | 50% | 42% | 75% | **83%** | 42% | 50% | 33% | 70% |
| hCaptcha (3) | **100%** | 0% | 33% | 67% | 67% | 56% | 22% | 50% | 33% | 33% |
| Kasada, Shape (2) | 83% | 83% | 60% | 33% | 50% | 0% | 17% | 25% | 17% | **90%** |
| Temu slider (1) | 67% | 0% | 0% | 0% | **100%** | **100%** | 0% | 0% | 0% | 0% |
| **All 80 sites** | **93%** | 27% | 77% | 72% | 68% | 57% | 47% | 43% | 40% | 50% |

Of Stealthbox's 240 attempts, 224 finished the task, 12 were blocked and on 4 the agent reached the site and did not finish. The 12 blocks are four sites, each blocked all three times: zoro.com, anthropologie.com, leboncoin.fr and smythstoys.com.

Is it just the home connection? No. On December 17, six days after the Stealthbox run, stock Chrome ran the same list from the same computer and connection, with the same agent model and the same rules: it finished **27%** of the tasks (61 of 223 attempts; 17 attempts did not run because of a bug in our test harness). On those same 223 site-runs Stealthbox finished 93%. That is the "Plain Chrome, same connection" column. Our Chrome result is lower than the 50% in Browser Use's results, which ran in March from a different network.

How the numbers were made: Stealthbox v2.1.8 ran on December 11, 2026 on a home computer and home connection, with a fresh profile for every attempt. When a bot check stopped the benchmark's agent, Stealthbox's own agent worked the check and handed the page back: that happened in 42 of the 240 attempts and cost $1.24 in all through OpenRouter. The current release has not been measured again. The "Plain Chrome, same connection" column is our own run of stock Chrome on December 17 from that computer and connection, over 223 attempts where the Stealthbox column counts all 240 (on Chrome's 223 alone, Stealthbox's per-row shares move by at most two points). The other browsers' numbers are [Browser Use's published results](https://github.com/browser-use/benchmark/tree/main/stealth_bench/official_results) from March 2026, not runs of ours, added up from their result files over all 80 sites (Browser Use's own charts leave 9 sites out, so their figures differ). Their runner turns on each cloud browser's stealth mode, with its proxy and captcha solver where the vendor has one; plain Chrome is stock Chrome with a window. They ran three to five times through the list, nine months earlier and from other networks, so read the comparison as a guide and not as a same-day test.

## Install

Tell your coding agent (Claude Code, Codex, Cursor and so on):

```text
Install Stealthbox from https://github.com/jonclegg/stealthbox
```

Your agent reads [AGENTS.md](AGENTS.md) and does the rest. It tells you what Stealthbox is, installs it on your Mac, Linux or Windows computer, asks you before it installs a container engine (Docker) if you have none, asks whether you want a password on the console (optional: without one it opens only on your own computer), and then shows you it working on two or three sites you use. If a site's bot check ever stops your agent, it will suggest an OpenRouter key (you get one at [openrouter.ai/keys](https://openrouter.ai/keys)): with it, Stealthbox's agent gets your agent past the check. You paste the key in the console's Settings; it never goes through the chat.

Or install it yourself. On macOS and Linux:

```bash
curl -fsSL https://raw.githubusercontent.com/jonclegg/stealthbox/main/install.sh | sh
```

On Windows, in PowerShell:

```powershell
irm https://raw.githubusercontent.com/jonclegg/stealthbox/main/install.ps1 | iex
```

Then:

```bash
stealthbox key        # optional: a page to paste an OpenRouter key into (only stealthbox chat needs it)
stealthbox password   # optional: a page to choose the console password
stealthbox open       # a browser of your own: prints its id and its CDP address
stealthbox chat --browser <id> "Find a 12-cup coffee maker under \$50 with good reviews and put the best one in my cart."
stealthbox close <id>
```

`stealthbox start` and `stealthbox stop` start and stop the box, and `stealthbox update` installs the latest release. Everything else goes into the box. Every command takes `--json`.

Each agent opens a browser of its own and names it by its id in every call, so two agents on one computer never type into each other's pages. It starts signed in where you are, and a sign-in made in one is in every browser opened after it. An agent drives its browser itself over CDP and asks Stealthbox's agent in it when it gets stuck.

## What you can hand it

Ask your agent to do things on websites "with Stealthbox". It opens a real browser on your computer, finds its way around each site the way a person would, and tells your agent what it found or did. Some examples:

- **Training.** *"Work through my assigned compliance course. Stop when you reach a quiz."* It follows the course player into its pop-up window and waits out each video until **Next** unlocks. Then it hands you the quiz.
- **Shopping around.** *"Find used electric cars under $30,000 within 50 miles and save the photos of each."*
- **Appointments.** *"Book my next cleaning on the earliest Tuesday morning."*
- **Errands.** *"Renew my library books that are due this week."*

And the rest of your list: *"Tell me if Denver to Lisbon in May drops under $700."* *"A table for 4 on Friday at 7, somewhere quiet."* *"Download my last three pay stubs."* Anything you'd do in a browser yourself. It keeps notes on each site it visits, so the next run starts out knowing where things are.

## Watch it, or step in

When a site needs you, like a sign-in, Stealthbox stops and your agent sends you a link to the console. You take its browser over from your phone or any computer, sign in, hand it back, and tell your agent it is done.

The console is a page on your computer, behind a password if you choose one (without one it opens on your own computer only). Its Settings is where the model key and the password go. It shows every open browser: a preview of each, the one you pick live and large, **Take over** and **Hand back**.

## Signing in

Stealthbox never types a password. When a site wants one, your agent hands the page to you: take its browser over in the console, sign in and hand it back. Every browser opened after that is signed in too.

## Reaching it from other devices

Out of the box, Stealthbox listens only on your own computer. To open the console from your phone or another computer, run:

```bash
stealthbox share
```

It gives you a private HTTPS link through a Cloudflare tunnel, with nothing to set up and no account. The console still asks for your password; if you have not chosen one yet, it gives you a one-time link through the tunnel to choose it first, so you can set it up from your phone. The link is new each time you share, and `stealthbox unshare` turns it off.

For an address that stays the same and that only your own devices can reach, use [Tailscale](https://tailscale.com) instead. On the computer running Stealthbox, run `tailscale serve --bg 8423`, set `STEALTHBOX_URL=https://<computer>.<tailnet>.ts.net` in `~/.stealthbox/app/box/.env`, and run `stealthbox start`. Every link Stealthbox sends then uses that address.

Port 9222, which controls the browser without a password, never leaves your computer.

## Where things are

Stealthbox lives in `~/.stealthbox` (the app in `app`, the one before an update in `app.previous`, your tasks in `data`). Your settings are in `~/.stealthbox/app/box/.env`; an update keeps them. The container is called `stealthbox`. `STEALTHBOX_HOME` and `STEALTHBOX_CONTAINER` change the folder and the name.

## What's open and what isn't

The code in this repository is open source: the agent, the console, the installers and the image. Three parts come prebuilt from this repository's [releases](https://github.com/jonclegg/stealthbox/releases) instead of as source, and the image downloads them, checking each one's checksum:

- **The browser core**: Chromium with [Fury](https://github.com/furyteamtop/fury-antidetect-browser)'s fingerprint patches, built for Linux.
- **The bot-check module** (`stealthbox_botcheck`): how Stealthbox recognizes and works a bot check. It is closed so that the companies that make bot checks cannot read it and patch against it. It is free to use and redistribute as part of Stealthbox, and Stealthbox needs it to run.
- **The GPU render match** (amd64 only): Mesa's llvmpipe, patched so a computer without a GPU draws pages the way a common laptop GPU does. MIT, as Mesa is.

## License

Stealthbox's own code is [MIT licensed](LICENSE). The browser is Chromium (BSD-3-Clause) with Fury's patches (BSD-3-Clause), and the bot-check module is closed source, free to use as part of Stealthbox; see [NOTICE](NOTICE) for every component's license. Stealthbox is an independent project, not affiliated with the Fury authors or any website it visits.
