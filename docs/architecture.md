# Stealthbox: architecture

Stealthbox gives each bot (a coding agent, a script) a real browser of its own, in a box (a
Docker container) on the owner's computer, that websites treat like a person's, signed in
where the owner is; the bot drives it over CDP. When the bot is stuck (a captcha, a
press-and-hold, a control that will not work) it asks Stealthbox's agent, which works in the
bot's own page. When a page needs the owner (a sign-in, a payment) the owner takes that
browser over in the console, from any device, and hands it back.

`docs/design/browsers.md` is the decision record of "a browser per bot" (2026-11-26).

This document is the contract between the parts. Each part is built and tested against
what is written here.

## Rules for the whole codebase

- **Two handles.** A bot holds its browser's id and the tasks it starts in it, nothing else.
  No sessions, no runs, and no default browser: every call names the browser.
- **One vocabulary.** Task states and outcomes below are the only status words, in the API,
  the CLI, the console and the docs.
- **One client.** Every command is the same program on macOS, Linux and Windows.
- **Seams where tests need them, nowhere else.** The model, the screen and input, the
  browser pool and the box are each behind a small protocol. The product has one
  implementation of each; tests have a fake. No other indirection.
- **Every lesson has a test.** A number, a wait or a workaround carried over from
  Stealthbox 1 goes in `docs/lessons/<area>.md` with the test that guards it.
- **Fail fast.** No silent fallbacks. `try/except` only where the outside world comes in
  (HTTP, the model, the browser, the disk at startup).
- Full words in names. Imports at the top. Settings and limits live in `config.py` and
  nowhere else.

## What is in and what is out

In: the box, a browser per bot, the agent, tasks, the CLI, the console (watch, take over, hand back, open a browser of the owner's own and close it),
`stealthbox share` (a Cloudflare quick tunnel), the installers, the smoke test, one
document for bots.

Out (they stay in Stealthbox 1): site tools and the `/mcp` endpoint, MCP servers the agent
calls, wallet and profiles, recordings, Google sign-in to the console, agent keys, the
hosted tunnel, the main-browser tab manager.

Reused as prebuilt downloads, never rebuilt here: the patched browser core, the bot-check
module (`stealthbox_botcheck`), the patched llvmpipe.

## Layout

```
pyproject.toml                 one Python project, package `stealthbox`
src/stealthbox/
  config.py                    every setting and limit, read once from the environment
  data.py                      the data folder: paths, private (0600) and atomic writes
  tasks/log.py                 a task's append-only log and the state folded from it
  tasks/store.py               every task: create, message, answer, stop, wait, recover
  agent/model.py               the Model protocol, the OpenRouter client, answer parsing
  agent/prompt.py              the one message a step sends, built from named sections
  agent/actions.py             the action table: name, arguments, handler, prompt line
  agent/page.py                screenshot, scan, read, tab repair, downloads
  agent/page_scripts/*.js      scripts run in the page, one file each
  agent/selects.py             native and custom dropdowns
  agent/input.py               human input: paths, typing, wheel, hold, drag
  agent/search.py              web search (Bing)
  agent/progress.py            screen difference, stuck, repeats, the limits
  agent/signin.py              a password field is the user's: the hand-off
  agent/notebook.py            site notes, shipped guidance, recent runs, reflect
  agent/images.py              saving a page's photos
  agent/loop.py                work one message: look, decide, act, until an outcome
  pool/box.py                  client for the box's control server
  pool/surface.py              the product's Surface: the X display's screenshot, input through the box;
                               a browser's preview from its display
  pool/browser.py              one browser: its worker thread, help runs, cookies
  pool/pool.py                 a browser per bot, limits, idle close, memory guard, taking over
  api/__main__.py              `python -m stealthbox.api`: every part put together, then served
  api/app.py                   the HTTP application and its route table
  api/auth.py                  API token, console password, devices
  api/links.py                 one-time links
  api/handlers/*.py            browsers, tasks, console, links, share, smoke, status, viewer
  share.py                     the quick tunnel
  smoke.py                     visit sites, screenshot each, report
  cli.py, client/              the client: commands, the next sentence for each state, text output
  console/                     the console's pages, script and stylesheet (no build step)
  box/                         the box's supervisor, control server and browser launcher (see "The box");
                               box/patchright_fixes.py also runs alone, with any Python that has Patchright
box/                           Dockerfile, compose.yml (with each host kind's block), .env.example, fonts,
                               intel-pci (the PCI bus of the llvmpipe host kind), windows-syn.nft
bin/stealthbox, bin/stealthbox.ps1, bin/stealthbox.cmd   host launcher: start, stop, update; forwards the rest
install.sh, install.ps1
examples/drive_it_yourself.py  driving a browser of your own: CDP with Patchright, input through the box
AGENTS.md                      the one document for bots (also served at /agents.md)
docs/                          architecture.md, lessons/<area>.md (agent, api, box, console, install, pool), release.md
tests/unit, tests/api, tests/cli, tests/install, tests/browser, tests/console, tests/stack, tests/box
tests/support/                 fakes, the box's control server played locally, and the local test sites
```

`e2e/` and `nightly/` (real model, real sites) are not written yet.

Python 3.12. HTTP is aiohttp, in the API and in the box's control server. Browser
automation is Patchright (pinned, with the driver patches). Tests are pytest.

## Tasks

A task is a help run's goal in plain words and the conversation that follows it, in the
front page of one bot's browser.

### The log

Each task is `<data>/tasks/<id>/log.jsonl`: append-only, one JSON entry per line, each
flushed to disk before the API answers. **The state is computed from the log and stored
nowhere else.** Entries carry `seq` (1, 2, 3 ... within the task), `time` (seconds, UTC),
`kind` and `from` (`caller`, `user`, `stealthbox`, `system`).

| kind | from | fields |
|---|---|---|
| `created` | caller, user | `browser` (the bot's browser the task works in) |
| `message` | caller, user | `id` (the sender's), `text`, `answers` (the question's seq, when it answers one) |
| `started` | stealthbox | `message` (its seq), `site` (the site the message names, or null) |
| `question` | stealthbox | `message`, `for` (`user` or `caller`), `text`, `url` (where the user acts, or null), `cost_usd`, `site`, `remembered` |
| `result` | stealthbox, system | `message`, `outcome`, `why`, `text`, `files`, `cost_usd`; from stealthbox also `site`, `remembered` |
| `stop` | caller, user | |
| `paused`, `resumed` | user | |
| `note` | system | `text` (files that could not be handed over); `left_out` when it quotes what was taken out of a caller's message, which the model is never shown |
| `closed` | caller, user | the task leaves the lists and lets go of what its question kept in the browser; a question nobody answered is withdrawn first (a `cancelled` `result` from `system`) |

`site` is known as soon as a run starts on a message that names one, and is then the site
the browser was on when the run ended. `remembered` is what the model kept with `remember` during the run: every later
message of the task is worked with all of it.

A run's steps are not in the log. They are in `<data>/tasks/<id>/steps.jsonl`, one JSON
line a step: `number`, `time`, `message` (the seq of the message whose run took it), `url`,
`observation`, `action`, `x`, `y`, `text` (what was typed, chosen, searched or opened: a
placeholder, never a secret), `did`, `reason`, `thinking`, `model`, `cost_usd`, `seconds`
(per phase) and `shot` (the file under `<data>/tasks/<id>/shots/`). Files a run saved are
in `<data>/tasks/<id>/files/`. Steps are counted by the task store: the pool tells it when
each is on disk, and a long wait on the task can end at the next step.

### State

```
working   a message has no question or result yet (queued, running, or paused by the user)
waiting   the last run ended in a question nobody has answered: the caller's (waiting.for); with
          waiting.url set, only the owner can do the step, in the console at the task's browser
stopped   the last run ended in a result, or there was never a message
```

`result.outcome` is `done`, `failed` or `cancelled`. `result.why` says which kind of
failure, so a caller can tell "gave up" from "broken":

| why | meaning |
|---|---|
| `reported` | the agent itself said it could not do it |
| `stuck` | too many steps in a row changed nothing on the page |
| `step_cap` | the most steps one message gets |
| `cost_cap` | the most money one message gets |
| `model` | the model could not be reached, or the key is wrong or out of credit |
| `browser` | the browser stopped answering |
| `interrupted` | a restart cut the run off |
| `error` | a bug |

A task as the API gives it:

```json
{"id": "...", "state": "waiting", "paused": false, "closed": false, "site": "example.com",
 "message": "<the first message>", "browser": "b_...", "created": 1700000000.0, "updated": 1700000100.0, "seq": 7,
 "steps": 12, "files_folder": "/Users/amy/.stealthbox/data/tasks/<id>/files",
 "waiting": {"for": "caller", "text": "...", "url": "https://.../console#b_...", "seq": 7},
 "result": null,
 "entries": [ ...the entries after `after`... ]}
```

`browser` is the bot's browser the task works in (see "A help run in a bot's browser").
`waiting` is null unless waiting; `result` (`outcome`, `why`, `text`, `files`, `cost_usd`)
is null unless stopped after a run. `steps` is how many steps its runs have recorded.
`files_folder` is where `result.files` are on the caller's computer (the data folder as the
host names it, `STEALTHBOX_HOST_DATA`, which the box's compose file passes in; without it,
the data folder itself). A run hands what it saved to the data folder's owner as it ends,
when the box runs as root with a folder someone else owns (never through a symlink); a
change the system refuses is a `note`. Reading a task changes nothing on disk. A question's
`url` is the console at the task's browser from the address that works now (the share's
while shared), whatever it was when asked; the log keeps the one it had then. `entries` are there only when `after` was given.

### Rules

- **The caller picks every id**: the task's (6 to 64 of letters, digits, `-`, `_`) and each
  message's. The same request again does nothing the second time and answers as the first
  did, so a caller retries freely.
- **A message to a waiting task answers its question. The first answer wins**; the second
  gets `409` naming who answered. The bot's "done, carry on" after the owner handed the
  browser back is such an answer.
- A message to a working task queues behind the run in progress. A message to a stopped
  task starts a new run in the same browser, which must still be open (`404` otherwise).
- **A task names its browser**: a new task without one is `400` (next `stealthbox open`), one
  that is not open is `404`, and one help run works or waits in a browser at a time (`409`).
- A caller's sentences telling Stealthbox to leave bot checks alone (ones that name a bot check
  explicitly) are taken out before the model sees them, and quoted in a `note` with
  `left_out` that the caller sees and the model never does; a caller's message that is
  nothing else is refused with `400`.
- **Restarts are honest.** At startup a task whose log ends mid-work gets a `result`
  `failed` / `interrupted` from `system`. Nothing restarts by itself. A question stays open.
- **The browser is the bot's.** A task never opens or closes one; a run for a browser that
  closed meanwhile ends `failed` / `browser`, saying so.

## The API

Every response is JSON (pages and files aside). An error is
`{"error": "<what failed>", "next": "<a stealthbox command, or null>"}` with a fitting
status; never a bare 500 page. `next` is read by a bot on the command line and by a person
in the console, so it is a `stealthbox ...` command where one helps (an unknown task:
`stealthbox tasks`), and never HTTP. Who may call a route is declared in the route table:

- `none`: anyone who can reach the port.
- `token`: `Authorization: Bearer <api token>` (the file `<data>/api-token`, mode 0600, owned by the data folder's owner so their own programs on that computer can read it).
- `device`: a console sign-in cookie. Device routes also accept the token.
- `code`: a one-time link's code.

| Method and path | Who | What |
|---|---|---|
| `GET /v1/health` | none | `{"ok": true}` once the API can take tasks |
| `GET /v1/status` | device | ready, browser, model key set, console password set, share url, console url, version; no secret, so Settings shows it |
| `PUT /v1/tasks/{id}` | device | `{"message": "...", "message_id": "...", "browser": "b_..."}`: create the task and send its first message, whose id is `message_id` (optional; the task's id when not given); the sender is `caller` for the token and `user` for a device. `browser` (required): the bot's browser the task works in; `400` without one (next `stealthbox open`) or when it is not a browser id, `404` when it is not open, `409` while another task works or waits in it. `201`, or `200` if it already exists with that message (and that message id and browser, when given). `412` while the model key is not set |
| `POST /v1/tasks/{id}/messages` | device | `{"id": "...", "text": "...", "answers": 7, "browser": "b_..."}`; a `browser` other than the task's is `409`, and so is any message while another task works or waits in its browser; `404` when its browser is not open. `412` while the model key is not set |
| `GET /v1/tasks/{id}?after=12&steps_after=3&wait=25` | device | the task; waits up to `wait` seconds (at most 25) for an entry after `after` or, when `steps_after` is given, a step after that many |
| `GET /v1/tasks` | device | every task not closed, newest first, without entries |
| `GET /v1/tasks/{id}/steps?after=0` | device | the steps after a step number |
| `GET /v1/tasks/{id}/shots/{name}`, `/files/{path}` | device | a screenshot, a saved file |
| `POST /v1/tasks/{id}/stop` | device | stop the run in progress; `result` `cancelled` |
| `POST /v1/tasks/{id}/pause`, `/resume` | device | the user takes over; the agent holds after its current step, and looks again when handed back |
| `POST /v1/tasks/{id}/close` | device | |
| `GET /v1/changes?after=<n>&wait=25` | device | a counter that moves whenever any task changes, and when a browser opens, closes, is taken over or handed back, or its front page's address changes (read at each pool check) |
| `POST /v1/browsers` | token | `{"site": "example.com"}` (optional; it picks the way out): open a browser for a bot. `201` the browser with `cdp` and `input`, its addresses on the caller's computer; `503` when memory, swap, pinned RAM or Linux PSI memory pressure is short (the bot closes a browser it opened itself or waits; next `stealthbox close <your browser's id>`); `502` when the box could not open it |
| `GET /v1/browsers`, `GET /v1/browsers/{id}` | device | the open bots' browsers, newest first; one |
| `POST /v1/browsers/{id}/close` | device | close it, its cookies copied back first, and runs queued in it end failed: `{"closed": true}` once it has closed; `504` while it is still closing. From the console (no token) only a browser the owner has taken over: `409` otherwise |
| `POST /v1/console/browsers` | device | `{"address", "egress"}` (both optional): the owner opens a browser of their own in the console. It is taken over at once and its front page sent to the address: a web address as typed (`https://` before a bare `example.com`; only `http` and `https`), a Google search for anything else, Google for none. `201` the browser, `held: true`, no `cdp`; `400`, `502` and `503` as `POST /v1/browsers`, and `502` when it opened but did not take the address (it stays open and the owner's) |
| `GET /v1/proxies` | device | the proxies a browser can leave through, for a bot (`stealthbox proxies`) and for the console's New browser dialog |
| `POST /v1/browsers/{id}/take`, `/give` | device | the owner takes it over in the console (the box refuses outside input, a help run in it holds) or hands it back; the browser |
| `GET /v1/browsers/{id}/shot` | device | `image/jpeg`: its screen now, from its X display (a resting browser is not woken), at most 640 px wide |
| `GET /viewer/{id}` (WebSocket) | device | a browser's live screen (RFB over WebSocket) |
| `GET /viewer/{id}` (no upgrade) | device | whether a view would work, keeping no connection: 200 `{"browser_open": true}`, 404 not open, 502 its screen does not answer |
| `POST /v1/links` | token | `{"kind": "key" or "password"}`: a one-time link, good 15 minutes |
| `GET /link/{code}`, `POST /link/{code}` | code | the page behind a one-time link, and its form |
| `POST /v1/share`, `DELETE /v1/share` | token | start or stop the quick tunnel. With no console password yet it starts all the same (nobody can sign in) and answers a one-time link through it to choose one |
| `POST /v1/smoke`, `GET /v1/smoke/{id}` | token | visit sites and report: `state` and one result per site |
| `GET /console`, `POST /console/sign-in`, `POST /console/sign-out` | none | the console or its sign-in page |
| `GET /console/{path}` | none | the console's script, stylesheet, images and noVNC; never the app page or the templates |
| `GET /v1/devices`, `POST /v1/devices/{id}/sign-out`, `POST /v1/devices/sign-out-all`, `POST /v1/password` | device | the devices; sign one out; sign every one out, the caller's too; change the password, or choose the first one from the console on this computer |
| `POST /v1/key` | device | `{"key": "..."}`: the model key, pasted into the console's Settings; OpenRouter checks it first (`400` with its words when it refuses) |
| `GET /agents.md` | none | the document for bots |

**Needs the owner (`412`).** When a request cannot work until the owner does something, the
answer is `412` with the usual body, and the client exits 4: `PUT /v1/tasks/{id}` and
`POST /v1/tasks/{id}/messages` without a model key (`"the model key is not set"`, next
`stealthbox key`; nothing is written to the task's log).

A browser the API does not have open is `404` `{"error": "no browser <id> is open", "next":
"stealthbox browsers"}` on every browser route.

### Shapes

Exact bodies, as the code sends them. Times are seconds, UTC.

```
GET /v1/status       {"ready": true, "browser": {"ready": true, "browsers": 0, "waiting": 0, "memory": 0.0},
                      "model_key_set": true, "console_password_set": true, "share_url": null,
                      "console_url": "http://127.0.0.1:8423/console", "version": "2.1.0"}
                     (`browser` is what the pool reports; `share_url` is the tunnel's address while shared;
                      `console_url` is the link the owner opens: STEALTHBOX_URL's, else the share's, else this computer's)
POST /v1/links       201 {"url": "http://127.0.0.1:8423/link/<code>", "kind": "key",
                          "expires_in_seconds": 900}
POST /v1/share       {"url": "https://<name>.trycloudflare.com", "console_url": "https://<name>.trycloudflare.com/console",
                      "password_url": null}
                     (with no console password yet: "console_url": null and "password_url":
                      "https://<name>.trycloudflare.com/link/<code>", a one-time link to choose it)
DELETE /v1/share     {"stopped": true}                         (false when nothing was shared)
POST /v1/smoke       202 {"id": "<smoke id>"}
GET /v1/smoke/{id}   {"id": "<smoke id>", "state": "running" | "done",
                      "results": [{"site": "example.com", "reached": true,
                                   "screenshot": "<path on the caller's computer>" | null, "error": null | "<why>"}]}
GET /v1/tasks        {"tasks": [ ...each task as above, without entries... ]}
GET /v1/tasks/{id}/steps   {"steps": [ ...the steps after `after`, each as in steps.jsonl... ]}
GET /v1/changes      {"changes": 41}
GET /v1/proxies      {"proxies": [{"egress": "proxy", "place": null, "country": null},
                                   {"egress": "tokyo", "place": "Tokyo", "country": "JP"}]}
                     (the box's own proxy when one is set, then the proxy directory's; no addresses)
POST /v1/browsers    [{"site"} | {"egress": "direct" | "proxy" | "<a proxy GET /v1/proxies lists>"}]
                     201 {"id": "b_...", "opened": 1700000000.0, "url": "", "title": "", "held": false, "helping": null,
                          "egress": "direct", "cdp": "http://127.0.0.1:9222/sessions/b_...",
                          "input": "http://127.0.0.1:9222/input"}
                     (`cdp` and `input` on the port compose publishes, STEALTHBOX_HOST_CDP_PORT)
GET /v1/browsers     {"browsers": [{"id": "b_...", "opened": 1700000000.0, "url": "https://...", "title": "...",
                                    "held": false, "helping": null | "<task id>", "egress": "direct"}]}
                     (`url` and `title`: its front page at the last pool check; `held`: the owner has it in the
                      console; `helping`: the task working or waiting in it)
POST /v1/browsers/{id}/close   {"closed": true}
POST /v1/console/browsers   [{"address": "example.com" | "words to search", "egress": "..."}]
                     201 the browser as GET /v1/browsers gives it, "held": true
GET /v1/devices      {"devices": [{"id": "...", "label": "iPhone · Safari", "host": "...", "signed_in": 1700000000.0,
                                   "expires": 1702592000.0, "current": false}]}
POST /v1/devices/{id}/sign-out   {"signed_out": 1}
POST /v1/devices/sign-out-all    {"signed_out": 3}
POST /v1/password    {"saved": true}                           (every device is signed out; a device caller gets a new cookie in the answer)
POST /v1/key         {"saved": true}
POST /console/sign-in  form `password` (and `task`): 303 to `/console` or `/console#<task>` with the device cookie;
                       an HTML page with 401 (wrong), 429 (locked out)
```

Long waits stop at 25 seconds: a Cloudflare tunnel ends a request at 100, and it holds
server-sent events back, so there is no event stream.

Console sign-in keeps Stealthbox 1's rules: scrypt password, 5 wrong tries lock a visitor
out for 15 minutes, 30 across all visitors lock everyone, a device cookie lasts 30 days
and is bound to the Host it was made for, a POST with a foreign Origin is refused. Setting
a new password signs every device out.

The password is optional. With none chosen, the console opens without one on this computer
only, as the browsers' own port 9222 does: a request whose Host is a loopback name, with no
proxy's forwarding header, while the console is not shared and STEALTHBOX_URL is unset (both
ports are published on 127.0.0.1 only). It counts as a device, "this computer", that can
choose the first password in Settings. Anywhere else the sign-in page says to run
`stealthbox password`.

## The agent

One message is worked by `agent.loop.work(message, surface, model, ...)`, which returns an
`Outcome`:

```
Outcome(kind, text, why, files, cost_usd)
kind: done | ask_user | ask_caller | failed | cancelled
```

Every ask is a `question` for the caller: `ask_caller` with no `url`, `ask_user` (a step
only the owner can do) with `url`, the console at the task's browser, where the owner takes
it over; the bot tells its person, and answers once they hand it back. The rest is a
`result`.

A run works in the bot's page (`Job.callers_page`, its target id); the smoke test's in a
browser of its own. Each step: repair the tab, wait out a check page that clears by itself, take a
screenshot, scan the page, decide (one model call), act, record the step. The model gets
one message per step (text and the screenshot) with no chat history, and answers with one
JSON object naming one action.

### Seams

```python
class Model(Protocol):
    def complete(self, request: ModelRequest) -> ModelAnswer: ...
# ModelRequest(model, text, image_jpeg, max_tokens)   ModelAnswer(content, cost_usd, reasoning)

class Surface(Protocol):                 # what the agent sees and touches
    def screenshot(self) -> Screenshot: ...          # JPEG at CSS-pixel scale, with its size
    def send(self, actions: list[dict]) -> Cursor: ... # input actions, in CSS pixels
    def cursor(self) -> Cursor: ...
```

The product's `Surface` grabs the X display and sends real X11 input through the box. The
tests' `Surface` uses the page's own screenshot and mouse, so the whole loop runs on a
laptop with stock Chromium. The product's `Model` is OpenRouter; the tests' `Model` is a
script.

### Actions

`click`, `hover`, `type`, `select`, `press`, `hold`, `drag`, `scroll`, `wait`, `back`,
`search`, `open`, `goto`, `read`, `save_images`, `reply`. They are defined once, in
`actions.py`, as a table; the prompt's action list and the answer check are generated from
it. An answer may also carry `remember` (kept for the rest of the task) and `note` (kept
for the site, for every later task).

`reply` carries `status`: `done`, `needs_user`, `needs_input` or `failed`, which map to
`done`, `ask_user`, `ask_caller` and `failed` / `reported`.

An address the model asks for (`open`, `goto`) or a page offers (`save_images`) is loaded
only when it is the web: `http` or `https` to a public host, never another scheme and never
this computer or its network (`STEALTHBOX_ALLOW_LOCAL_SITES=1`, for the tests' local sites
only, lifts the second rule). Its part before the path must be plainly `host` or `host:port`
in ASCII letters, digits, dots and hyphens, so the host judged is the host Chrome loads; the
model is told to write the plain address or use `search`. Where search results and
redirects lead is the browser's business. `save_images` takes the photos' bytes from the
browser and never fetches them itself.

A JavaScript dialog that opens while the agent acts is answered at once (OK, a prompt's
suggested text) and the model is told. One that opens while it does not (the task waits on
someone, the user has taken over) is left on screen for the person; if it is still open when
the agent takes the browser back it is dismissed, never accepted, and the model is told.

### Limits

All in `config.py`: 12 steps in a row with no change on the page ends the run `stuck`;
400 steps a message; a stronger model for one step when stuck, never two in a row, at most
8 a message; a cost cap a message; 3 model failures in a row; a 120-second watchdog on
every browser call of the agent's (never while the user has taken over). The no-progress check runs before the model call, not after.

### Sign-ins and payments

The agent never types a password and Stealthbox keeps none. A `type` headed for a
password field (masked, or one the page labels a password) becomes a hand-off: the owner
takes the browser over in the console, signs in (or makes the account) and hands it back,
and the bot tells the run to carry on. The browser's cookies go to the saved profile, so
every browser opened after is signed in. Payments are the owner's too.

## The pool

A bot opens a browser (`POST /v1/browsers`, `stealthbox open`) and gets its id: `b_` and 22
random letters and digits, the only handle; every later call names it. Each is a box
session: its own Chrome, X display, keyboard and mouse and CDP, from a copy of the saved
profile (the box keeps one made ahead of time, so an open does not wait for it), or a browser the
box started ahead of time on that egress (one on the default, one on the last other egress
asked for; both give way under memory pressure), with the main browser's live cookies copied in when it opens (Chrome writes the
profile to disk on a timer, so a sign-in a moment ago may not be in the copy). Its cookies go
back to the main browser every `cookie_save_seconds` (60), when a help run ends and when it
closes, so a sign-in made in one browser is in every browser opened after it. There is no
fixed browser count cap: a new browser opens whenever RAM + swap commit (75%), swap (80%),
pinned RAM (70%) and Linux PSI memory pressure (15%) have room; there is no queue: a bot
told no (503) closes one of its own or waits. A browser closes when its bot closes it,
when Stealthbox stops, or when nothing has used it (no CDP command that wakes it, no input,
as the box counts it) for `browser_idle_seconds` (1800); one being watched, held by the
owner or with a help run working in it does not. Under RAM pressure, idle browsers freeze
after 30 s instead of 300 s so Linux can page them cleanly into swap. Above 85% commit
(or 90% swap, or sustained PSI thrashing), the browser unused longest (past 60 s) closes,
one each check; busy browsers close only at the emergency ceiling (92% commit, 95% swap,
or 40% PSI full stall); with no limit the guard is off. At each
check (`pool_check_seconds`) the pool reads every browser's front page (the first page of
its `/json/list`) for the console's list. At the API's start the bots' browsers the box still
runs are taken up as they are; any other is closed. A browser worker that dies ends the
whole API process, so the supervisor restarts it: a box must never queue work it will not
run. A smoke test borrows a browser of its own under `s_smoke.<id>` (never a bot's id), which
waits for a place and closes when the smoke test is done. A run tells the task store when
it starts (with the site its message names) and when each step is on disk.
`docs/lessons/pool.md` has every rule with its test.

The main browser (the saved profile, on CDP port 9222) is the home of the saved profile and
its cookies. Only Stealthbox itself reaches it, with the API token; bots never drive it.

### A help run in a bot's browser

The bot drives; Stealthbox's agent gets it unstuck. A bot that meets what it cannot do (a
captcha, a press-and-hold, a control it cannot work, a sign-in) starts a task naming its
browser. The run works in that browser's front page, as the bot left it, following the
windows that page opens (`Job.callers_page`): the model is told it works in the caller's
page and to do only what the message asks there; no other of the bot's pages is taken and
none opened, and once the page is closed the run ends `failed` / `browser`, saying so. Its
`Watcher` watches that page and the windows it opens only. It connects for the run
(bounded by `connect_seconds`: Patchright's connect waits for ever while any page has a
JavaScript dialog open, and a new client can neither see nor answer one, so the run ends
telling the bot to answer it) and lets go after a result, setting the browser's downloads
back to Chrome's way (Patchright's connect pointed them at a folder of its own, which goes
with the connection); a question keeps the connection and its watcher for the person. A
dialog already open in the page when the agent takes it is put to the model and answered OK
or Cancel as it says, never dismissed unasked. A hung call never closes the bot's page: the
watchdog stops the page's running script through the box (`Runtime.terminateExecution`, on a
socket the run holds on the page from its start), and a call still stuck
`hung_call_grace_seconds` later has the run's Patchright driver killed; the run ends
`failed` / `browser` saying the page stopped answering. A result ends with where the page was
left. One help run works or waits in a browser at a time (`409`): two agents driving one
page undo each other. Taking the browser over in the console pauses a help run working in
it; handing it back resumes it.

```python
class Pool(Protocol):
    def open(self, site: str | None, egress: str | None = None) -> dict: ...  # a bot's browser; PoolFull, BoxError
    def proxies(self) -> list[dict]: ...                           # the proxies a bot may name; BoxError
    def view(self, key: str) -> dict: ...                          # NoSuchBrowser unless open
    def views(self) -> list[dict]: ...
    def close_browser(self, key: str) -> None: ...                 # cookies copied back first
    def take(self, key: str) -> None: ...                          # the owner holds it; its help run pauses
    def give(self, key: str) -> None: ...
    def shot(self, key: str) -> bytes: ...                         # JPEG of its X display, waking nothing
    def viewer(self, key: str) -> str | None: ...                  # its RFB socket; a watcher until
    def viewer_closed(self, key: str) -> None: ...                 # that view has gone
    def screen(self, key: str) -> str | None: ...                  # its RFB socket, counting no watcher
    def run(self, task_id: str, message_seq: int) -> None: ...     # queue a message's run in its browser
    def stop(self, task_id: str) -> None: ...
    def pause(self, task_id: str) -> None: ...
    def resume(self, task_id: str) -> None: ...
    def close(self, task_id: str) -> None: ...                     # let go of what its question kept
    def status(self) -> dict: ...                                  # {"ready", "browsers", "waiting", "memory"}
```

## The box

One image. A supervisor (PID 1 is tini) starts the display, the window manager, the
control server and the API, restarts the API when it exits, and reports ready only when
the browser answers.

The control server (`stealthbox.box`) keeps Stealthbox 1's interface, because the agent,
`examples/` and outside CDP clients depend on it:

- CDP on 9222, byte for byte, with the socket address rewritten: a session browser's at
  `/sessions/<key>/json/*` and `/sessions/<key>/devtools/*` (a bot's: `connect_over_cdp(
  "http://127.0.0.1:9222/sessions/b_...")`); the main browser's `/json/*` and `/devtools/*`
  only with the API token (403 otherwise: open a browser of your own). It answers only a
  request that names this computer (a loopback `Host`), as Chrome's own CDP server does, and
  a POST or socket only from no page or the same loopback origin.
- `POST /input`: `{"browser": "<its key>", "target": "<page id>", "actions": [...]}`, to a page
  of that browser only (404 otherwise; refused with 409 while the owner holds it), in the
  page's CSS pixels, delivered as X11 events on its own display; answers with the real cursor position and takes as long as the
  hand does. `click` (at `x`, `y`, or where the pointer is), `move`, `hold` (`ms`) and
  `drag` (to `x2`, `y2`) move as a hand does, from where the pointer really is, with the
  agent's own `agent/input.py` at the persona's mouse rate (`steady` for one near-straight
  stroke). `type` (`delay_ms`, the agent's typist's pace by default), `key`, `wheel`
  (`clicks` of the persona's notch), `down`, `up` and `sleep` as named. `path` (`points`
  `[[x, y, ms], ...]`) is sent exactly as given, for callers that make their own human
  paths; it is the only way to place the pointer exactly. A click or move within 2 px of
  the pointer does not reach. Refused with 400 before anything is sent: a point more than
  `input_margin_pixels` outside the viewport, a hold over `input_hold_max_ms`, a request
  planned over `input_seconds`; xdotool still running `input_grace_seconds` later is
  stopped (BoxConfig).
- `POST /sessions/{key}/open`, `/close`, `/awake`, `/held` (the API token): a session
  browser (a bot's, `b_...`, or the smoke test's, `s_smoke.<id>`) on its own display; the box
  closes none by itself. `GET /` (the API token too) names each one's `opened`, `held` and
  `idle_seconds` (since a command that wakes it, or input, last used it): a bot reaches its own
  browser by its id, never the list. `GET /ready`, a session browser's CDP and `POST /input`
  take no token. The open answer names the display's RFB
  server as `rfb_socket`, a unix socket in a folder only
  root may enter (`/run/stealthbox/screens`): it has no password, so it listens on no TCP
  port a page in the box could reach. The API, root in the same box, bridges the console's
  WebSocket to it.
- `GET /egress`, `POST /egress/report`: which way out a site gets, from the bot-check module.
- `GET /proxies`: the proxies a bot may name as an egress: the box's own (`STEALTHBOX_PROXY`), and
  those the owner's proxy directory lists (`STEALTHBOX_PROXY_DIRECTORY`, `box/proxy_directory.py`),
  asked each time. A browser on a named proxy takes its timezone and language from that proxy's exit
  IP like any other; the site table chooses between direct and proxy only.

What decides how the browser looks to a site is carried over exactly, as data and as
tested code: the persona assembly, the Chrome flags per persona, the fonts, the window
model, the input timing, GeoIP timezone and locale, WebRTC and TCP handling, the
Patchright driver patches. `docs/lessons/box.md` lists each with its test.

The compose file names the container `${STEALTHBOX_CONTAINER:-stealthbox}`, mounts the data
folder from the host (`STEALTHBOX_DATA_DIR`) and tells the box that folder's host name
(`STEALTHBOX_HOST_DATA`), so the paths the API gives callers open on the host, and the
API's port there (`STEALTHBOX_HOST_API_PORT`), so its links do. It names the project after the
container, so a second box's volumes and networks are its own. The launcher
writes the host kind's block of the compose file to `box/compose.override.yml`, and for the
`linux` kind copies `box/intel-pci/0000-00-02.0` to `box/pci-devices/0000:00:02.0` (the
device's bus address, which Windows cannot check out) for the mount on `/sys/bus/pci/devices`.

## The console

One page application with no build step, plus the sign-in page and the one-time pages,
all on one stylesheet. It shows the open browsers and nothing else: one bar along the top
with every open browser as a tab, a small preview and its site (`GET /v1/browsers/{id}/shot`),
and the picked one live under it, edge to edge (the WebSocket `/viewer/{id}`), **Take over** and **Hand back** (`POST /v1/browsers/{id}/take`,
`/give`), **New browser** (a dialog: an address and where to connect from; `POST /v1/console/browsers`), a × on the tab of
a browser the owner holds (`POST /v1/browsers/{id}/close`), and Settings, a dialog over the console (the password behind a Change button, devices,
the address for other devices, the version, and the model key only when it is missing).
The console never asks anyone anything: a step only the owner can do reaches them through
their bot, with a link to the console at that browser (`/console#<browser id>`).

It reads `GET /v1/changes` with waits, and `GET /v1/browsers` when the counter moves;
Settings reads `GET /v1/status` and `GET /v1/devices` when it opens. The previews are
fetched every 10 s, only while the browsers' screen is shown. There is no other channel,
and nothing else polls faster than its wait. A link it shows always opens from where
the person is: when the console is reached through a share, links use the share's address.

## The client

`stealthbox <command>`; every command takes `--json` and then prints exactly one JSON
object: `{"ok": true, ...}` or `{"ok": false, "error": "...", "next": "..."}`.

| Command | What |
|---|---|
| `start`, `stop`, `update` | the container (these run on the host) |
| `status` | is it ready, what is set up, where the console is |
| `open [--site <site> \| --egress direct\|<proxy>]` | a browser for the bot (on the way out named): prints its id, its CDP address and the input route |
| `proxies` | the owner's proxies a browser can leave through, and where each leaves from |
| `browsers` | the open browsers |
| `close <browser>` | close the bot's browser when it is done |
| `chat "<message>" [--browser <id>] [--task <id>] [--message-id <id>] [--wait <seconds>]` | start a task in `--browser`'s front page (a new task needs it; under `--task`'s id when it does not exist yet, its first message under `--message-id`), or send a message to one; waits (75 seconds unless told) and prints the task. To make it safe to run twice, give it `--task` and `--message-id`: the same ids and text again send nothing. Without `--message-id`, the task's first message again is the create repeated while that message is at work or waits on its question, and a new message once it has a result or an answer |
| `wait <task> [--seconds <n>]` | wait (75 seconds unless told) for the task to stop or ask |
| `task <task>`, `tasks` | show one, list all |
| `stop-task <task>`, `close-task <task>` | |
| `share`, `unshare` | the console link for other devices; with no console password yet, a one-time link through it to choose one. `unshare --json` answers `{"shared": false}` (the API's own answer is `{"stopped": ...}`, above) |
| `key`, `password` | one-time pages for the model key and the console password |
| `smoke <site> ... [--seconds <n>]`, `smoke --run <id>` | prove it reaches the sites named; waits 75 seconds unless told, then says how to keep waiting |
| `help [<command>]` | usage; `help --json` is the command list |

Exit codes: 0 done, cancelled, waiting or still working, 1 failed, 2 wrong usage, 3 the computer needs
a container engine (from the launcher), 4 the user must do something. A failure always says
what to do next, and `next` is the client's own sentence for the state the bot is in. No
command waits without a limit, and every one returns inside a shell's 90 to 120 seconds.
Paths it prints (a task's `files_folder`, a smoke test's screenshots) are on the caller's
computer.

## Tests

| Folder | What runs | Needs |
|---|---|---|
| `tests/unit` | pure logic: the log, progress, answers, prompt, auth, links, input timing, persona assembly, the pool's rules, the box's code with fakes | nothing |
| `tests/api` | the HTTP API black-box, with the real share and a fake pool and smoke test | nothing |
| `tests/cli` | every command's output and exit code; `AGENTS.md` and `README.md` checked against the client and the launcher | nothing |
| `tests/install` (`test_*.py`) | the launcher and the installers run for real against fake docker, curl and engine installers; the Windows scripts read as text | a POSIX shell |
| `tests/browser` | the loop on a real Chromium against the local test sites, with a scripted model | Chromium |
| `tests/console` | the console in a real browser against the API with a scripted agent | Chromium |
| `tests/stack` | the whole product as a bot drives it: the client, the API process, the pool, the agent, a local stand-in for the box's control server, the test sites; and `examples/` | Chromium |
| `tests/box` | inside the built image: input arrives as real events, the persona, the screen, Chrome's processes | the image |
| `tests/install/on-a-clean-machine` | the installer and a whole conversation on a fresh Linux machine with its own Docker | a container host |
| `e2e/`, `nightly/` (not written yet) | real model, real sites: the twelve nightly tasks | a model key |

`pytest` runs the first three (the configured test paths), in well under a minute.
`pytest tests/install` runs the launcher and installer tests (minutes of shell). `pytest -m browser tests/browser
tests/console tests/stack` runs the ones that need Chromium, one at a time. CI runs all three,
and ShellCheck on the shell scripts.

Every test imports the closed bot-check module (`stealthbox_botcheck`), whose source is in a
private repository (`jonclegg/stealthbox-closed`). With `STEALTHBOX_CLOSED` set to a checkout
of it, the tests import its source; otherwise they need the compiled release file installed:
`scripts/install-botcheck.sh` (Linux, Python 3.12, `gh`), which CI runs. The tests that name the
vendors and widgets the module knows live in that repository and run against a checkout of this one.

The local test sites (`tests/support/sites`) are small pages that reproduce what real
sites do: a shop with search, filters and a cart; forms with native and custom dropdowns;
a sign-in; a new tab; a download; dialogs; frames and shadow roots; lookalikes of each
kind of bot check.
