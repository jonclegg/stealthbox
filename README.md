# Stealthbox

A browser for the sites that block your agent.

Stealthbox is a browser with its own agent, running in a box on your computer. Stores, hotels and listing sites treat it like a person's browser, so the task gets finished instead of ending at "Access denied." It is free, and its agent and console are open source.

**This is Stealthbox 2, a rewrite in progress.** It has no release yet, and nothing here is measured for this version. Until a release exists the install below has nothing to download.

## Install

Tell your coding agent (Claude Code, Codex, Cursor and so on):

```text
Install Stealthbox from https://github.com/jonclegg/stealthbox
```

Your agent reads [AGENTS.md](AGENTS.md) and does the rest. It installs Stealthbox on your Mac, Linux or Windows computer, asks you before it installs a container engine (Docker) if you have none, gives you a page on your own computer to paste your OpenRouter key into (Stealthbox's agent uses it; you get one at [openrouter.ai/keys](https://openrouter.ai/keys); it never goes through the chat), and then shows you it working on two or three sites you use.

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
stealthbox key        # a page to paste your OpenRouter key into
stealthbox password   # a page to choose the console password
stealthbox chat "Find a 12-cup coffee maker under \$50 with good reviews and put the best one in my cart."
```

`stealthbox start` and `stealthbox stop` start and stop the box, and `stealthbox update` installs the latest release. Everything else goes into the box. Every command takes `--json`.

## What you can hand it

Ask your agent to do things on websites "with Stealthbox". It opens a real browser on your computer, finds its way around each site the way a person would, and tells your agent what it found or did. Some examples:

- **Training.** *"Work through my assigned compliance course. Stop when you reach a quiz."* It follows the course player into its pop-up window and waits out each video until **Next** unlocks. Then it hands you the quiz.
- **Shopping around.** *"Find used electric cars under $30,000 within 50 miles and save the photos of each."*
- **Appointments.** *"Book my next cleaning on the earliest Tuesday morning."*
- **Errands.** *"Renew my library books that are due this week."*

And the rest of your list: *"Tell me if Denver to Lisbon in May drops under $700."* *"A table for 4 on Friday at 7, somewhere quiet."* *"Download my last three pay stubs."* Anything you'd do in a browser yourself. It keeps notes on each site it visits, so the next run starts out knowing where things are.

## Watch it, or step in

When a site needs you, like a sign-in, Stealthbox stops and your agent sends you a link to the console. You sign in on the page from your phone or any computer, tap **Done, carry on**, and it carries on.

The console is a private link behind a password you choose. In it you can see every task and what it is doing right now, watch the live browser, take over the mouse, type in it, hand it back, send a task a message, or stop it.

## Saved logins

When a site needs a sign-in, your agent sends you a one-time link to a page where you save that site's username and password. Stealthbox keeps them encrypted on your computer and types them in itself. Your agent never sees the password, and never asks you for it.

## Reaching it from other devices

Out of the box, Stealthbox listens only on your own computer. To open the console from your phone or another computer, run:

```bash
stealthbox share
```

It gives you a private HTTPS link through a Cloudflare tunnel, with nothing to set up and no account. The console still asks for your password; if you have not chosen one yet, it gives you a one-time link through the tunnel to choose it first, so you can set it up from your phone. The link is new each time you share, and `stealthbox unshare` turns it off.

For an address that stays the same and that only your own devices can reach, use [Tailscale](https://tailscale.com) instead. On the computer running Stealthbox, run `tailscale serve --bg 8423`, set `STEALTHBOX_URL=https://<computer>.<tailnet>.ts.net` in `~/.stealthbox2/app/box/.env`, and run `stealthbox start`. Every link Stealthbox sends then uses that address.

Port 9222, which controls the browser without a password, never leaves your computer, unless you open it to your own tailnet so a bot on another of your computers can drive the browser: set `STEALTHBOX_TAILNET_ADDRESS` in `~/.stealthbox2/app/box/.env` to one of this computer's addresses from `tailscale ip` and run `stealthbox start`. It has `tailscale serve` forward ports 9222 and 8423 on that address to the box (Docker itself still listens on 127.0.0.1 only), and `stealthbox stop` turns that off; empty the setting only after `stealthbox stop`. Use it on a tailnet of your own (or limit the two ports with a Tailscale ACL): anyone who reaches port 9222 controls the browser.

## Where things are

Stealthbox lives in `~/.stealthbox2` (the app in `app`, the one before an update in `app.previous`, your tasks and saved logins in `data`), so it runs beside an older Stealthbox. Your settings are in `~/.stealthbox2/app/box/.env`; an update keeps them. The container is called `stealthbox2`. `STEALTHBOX_HOME` and `STEALTHBOX_CONTAINER` change the folder and the name.

## What's open and what isn't

The code in this repository is open source: the agent, the console, the installers and the image. Three parts come prebuilt from this repository's [releases](https://github.com/jonclegg/stealthbox/releases) instead of as source, and the image downloads them, checking each one's checksum:

- **The browser core**: Chromium with [Fury](https://github.com/furyteamtop/fury-antidetect-browser)'s fingerprint patches, built for Linux.
- **The bot-check module** (`stealthbox_botcheck`): how Stealthbox recognizes and works a bot check. It is closed so that the companies that make bot checks cannot read it and patch against it. It is free to use and redistribute as part of Stealthbox, and Stealthbox needs it to run.
- **The GPU render match** (amd64 only): Mesa's llvmpipe, patched so a computer without a GPU draws pages the way a common laptop GPU does. MIT, as Mesa is.

## License

Stealthbox's own code is [MIT licensed](LICENSE). The browser is Chromium (BSD-3-Clause) with Fury's patches (BSD-3-Clause), and the bot-check module is closed source, free to use as part of Stealthbox; see [NOTICE](NOTICE) for every component's license. Stealthbox is an independent project, not affiliated with the Fury authors or any website it visits.
