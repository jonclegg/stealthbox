# Stealthbox

A browser for the sites that block your agent.

[![Watch the Stealthbox film (48 seconds)](docs/images/film-poster.jpg)](https://wooten-labs.com/stealthbox/media/stealthbox-promo.mp4)

Stealthbox is a browser with its own agent, running in a box on your computer. Stores, hotels and listing sites treat it like a person's browser, so the task gets finished instead of ending at "Access denied." It is free, and its agent and console are open source.

**This is Stealthbox, a rewrite.** Nothing here is measured for this version yet: how often sites let it through is not known.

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
