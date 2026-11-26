# Stealthbox 2: architecture

Stealthbox gives each bot (a coding agent, a script) a real browser of its own, in a box (a
Docker container) on the owner's computer, that websites treat like a person's, signed in
where the owner is; the bot drives it over CDP. When the bot is stuck (a captcha, a
press-and-hold, a control that will not work) it asks Stealthbox's agent, which works in the
bot's own page. When a page needs the owner (a sign-in, a payment) the bot hands that
browser over to them: the owner works in it in the console, from any device, and the bot
takes it back.

`docs/design/browsers.md` is the decision record of "a browser per bot" and of "the bot
hands its browser over" (both 2026-11-26).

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

In: the box, a browser per bot, the agent, tasks, the CLI, the console (watch; work in a browser its bot handed over),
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
  pool/pool.py                 a browser per bot, limits, idle close, memory guard, handing over and taking back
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
          waiting.url set, only the owner can do the step, in the console at the task's browser,
          which is handed over to them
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
 "steps": 12, "files_folder": "/Users/amy/.stealthbox2/data/tasks/<id>/files", "browser_held": true,
 "waiting": {"for": "caller", "text": "...", "url": "https://.../console#b_...", "seq": 7},
 "result": null,
 "entries": [ ...the entries after `after`... ]}
```

`browser` is the bot's browser the task works in (see "A help run in a bot's browser").
`waiting` is null unless waiting; `result` (`outcome`, `why`, `text`, `files`, `cost_usd`)
is null unless stopped after a run. `steps` is how many steps its runs have recorded.
`browser_held` is whether the task's browser is handed over to the owner now (false when it
is not open): a question's `url` says the owner must act, and only this says the bot has not
taken the browser back since. `files_folder` is where `result.files` are on the caller's computer (the data folder as the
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
  gets `409` naming who answered. The bot's "done, carry on" once the owner has done their
  step is such an answer, and takes the browser back before the run goes on.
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
| `POST /v1/tasks/{id}/stop` | device | stop the run in progress; `result` `cancelled`. A task that waited on the owner gives its browser back to the bot (`502` when the box did not, next `stealthbox take-back <browser>`) |
| `POST /v1/tasks/{id}/pause`, `/resume` | device | the agent holds after its current step, and looks again when resumed |
| `POST /v1/tasks/{id}/close` | device | a task that waited on the owner gives its browser back to the bot, as a stop does |
| `GET /v1/changes?after=<n>&wait=25` | device | a counter that moves whenever any task changes, and when a browser opens, closes, is handed over or taken back, or its front page's address changes (read at each pool check) |
| `POST /v1/browsers` | token | `{"site": "example.com"}` (optional; it picks the way out): open a browser for a bot. `201` the browser with `cdp` and `input`, its addresses on the caller's computer; `503` when `task_browsers` are open or memory is short (the bot closes a browser it opened itself or waits; next `stealthbox close <your browser's id>`); `502` when the box could not open it |
| `GET /v1/browsers`, `GET /v1/browsers/{id}` | device | the open bots' browsers, newest first; one |
| `POST /v1/browsers/{id}/close` | token | close it, its cookies copied back first, and runs queued in it end failed: `{"closed": true}` once it has closed; `504` while it is still closing |
| `POST /v1/browsers/{id}/hand-over` | token | the bot hands it to the owner: `held` is true, the box refuses `/input` for it (`409`) and a help run working in it holds. The browser, with `console_url`, the console at it from the address that works now. Already handed over: the same answer. `502` when the box did not take the hold |
| `POST /v1/browsers/{id}/take-back` | token | it is the bot's again: `held` is false and a held help run goes on. The browser. Not handed over: the same answer |
| `GET /v1/browsers/{id}/shot` | device | `image/jpeg`: its screen now, from its X display (a resting browser is not woken), at most 640 px wide |
| `GET /viewer/{id}` (WebSocket) | device | a browser's live screen (RFB over WebSocket) |
| `GET /viewer/{id}` (no upgrade) | device | whether a view would work, keeping no connection: 200 `{"browser_open": true}`, 404 not open, 502 its screen does not answer |
| `POST /v1/links` | token | `{"kind": "key" or "password"}`: a one-time link, good 15 minutes |
| `GET /link/{code}`, `POST /link/{code}` | code | the page behind a one-time link, and its form |
| `POST /v1/share`, `DELETE /v1/share` | token | start or stop the quick tunnel. With no console password yet it starts all the same (nobody can sign in) and answers a one-time link through it to choose one |
| `POST /v1/smoke`, `GET /v1/smoke/{id}` | token | visit sites and report: `state` and one result per site |
| `GET /console`, `POST /console/sign-in`, `POST /console/sign-out` | none | the console or its sign-in page |
| `GET /console/{path}` | none | the console's script, stylesheet, images and noVNC; never the app page or the templates |
| `GET /v1/devices`, `POST /v1/devices/{id}/sign-out`, `POST /v1/devices/sign-out-all`, `POST /v1/password` | device | the devices; sign one out; sign every one out, the caller's too; change the password |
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
                      "console_url": "http://127.0.0.1:8423/console", "version": "2.0.0.dev0"}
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
POST /v1/browsers    201 {"id": "b_...", "opened": 1700000000.0, "url": "", "title": "", "held": false, "helping": null,
                          "egress": "direct", "cdp": "http://127.0.0.1:9222/sessions/b_...",
                          "input": "http://127.0.0.1:9222/input"}
                     (`cdp` and `input` on the port compose publishes, STEALTHBOX_HOST_CDP_PORT)
GET /v1/browsers     {"browsers": [{"id": "b_...", "opened": 1700000000.0, "url": "https://...", "title": "...",
                                    "held": false, "helping": null | "<task id>", "egress": "direct"}]}
                     (`url` and `title`: its front page at the last pool check; `held`: handed over to the owner,
                      who works in it in the console; `helping`: the task working or waiting in it)
POST /v1/browsers/{id}/hand-over   the browser as above, "held": true, and "console_url": "http://127.0.0.1:8423/console#b_..."
POST /v1/browsers/{id}/take-back   the browser as above, "held": false
POST /v1/browsers/{id}/close   {"closed": true}
GET /v1/devices      {"devices": [{"id": "...", "label": "iPhone · Safari", "host": "...", "signed_in": 1700000000.0,
                                   "expires": 1702592000.0, "current": false}]}
POST /v1/devices/{id}/sign-out   {"signed_out": 1}
POST /v1/devices/sign-out-all    {"signed_out": 3}
POST /v1/password    {"saved": true}                           (every device is signed out; a device caller gets a new cookie in the answer)
POST /console/sign-in  form `password` (and `task`): 303 to `/console` or `/console#<task>` with the device cookie;
                       an HTML page with 401 (wrong), 429 (locked out)
```

Long waits stop at 25 seconds: a Cloudflare tunnel ends a request at 100, and it holds
server-sent events back, so there is no event stream.

Console sign-in keeps Stealthbox 1's rules: scrypt password, 5 wrong tries lock a visitor
out for 15 minutes, 30 across all visitors lock everyone, a device cookie lasts 30 days
and is bound to the Host it was made for, a POST with a foreign Origin is refused. Setting
a new password signs every device out.

## The agent

One message is worked by `agent.loop.work(message, surface, model, ...)`, which returns an
`Outcome`:

```
Outcome(kind, text, why, files, cost_usd)
kind: done | ask_user | ask_caller | failed | cancelled
```

Every ask is a `question` for the caller: `ask_caller` with no `url`, `ask_user` (a step
only the owner can do) with `url`, the console at the task's browser, which the run hands
over to the owner as it asks; the bot tells its person, and its answer once they are done
takes the browser back. The rest is a `result`.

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
someone, the browser is handed over) is left on screen for the person; if it is still open when
the agent goes on it is dismissed, never accepted, and the model is told.

### Limits

All in `config.py`: 12 steps in a row with no change on the page ends the run `stuck`;
400 steps a message; a stronger model for one step when stuck, never two in a row, at most
8 a message; a cost cap a message; 3 model failures in a row; a 120-second watchdog on
every browser call of the agent's (never while the owner has the browser). The no-progress check runs before the model call, not after.

### Sign-ins and payments

The agent never types a password and Stealthbox keeps none. A `type` headed for a
password field (masked, or one the page labels a password) becomes a hand-off: the run
hands the browser over, the owner signs in (or makes the account) in the console and tells
the bot, and the bot's answer takes the browser back and the run carries on. The browser's cookies go to the saved profile, so
every browser opened after is signed in. Payments are the owner's too.

## The pool

A bot opens a browser (`POST /v1/browsers`, `stealthbox open`) and gets its id: `b_` and 22
random letters and digits, the only handle; every later call names it. Each is a box
session: its own Chrome, X display, keyboard and mouse and CDP, from a copy of the saved
profile, with the main browser's live cookies copied in when it opens (Chrome writes the
profile to disk on a timer, so a sign-in a moment ago may not be in the copy). Its cookies go
back to the main browser every `cookie_save_seconds` (60), when a help run ends and when it
closes, so a sign-in made in one browser is in every browser opened after it. At most
`task_browsers` (3) are open, none above 70% of the memory limit; there is no queue: a bot
told no (503) closes one of its own or waits. A browser closes when its bot closes it,
when Stealthbox stops, or when nothing has used it (no CDP command that wakes it, no input,
as the box counts it) for `browser_idle_seconds` (1800); one being watched, handed over to
the owner or with a help run working in it does not. Above 85% of the memory limit the one
unused longest of those closes, one each check; with no limit the guard is off. At each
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
page undo each other.

**Who has a browser** is its bot's to change, never the console's. `hand_over` (`stealthbox
hand-over <browser>`) makes it the owner's: `held` is true, the box refuses `/input` for it
(the agent's as the bot's), the console's view takes the owner's mouse and keyboard, and a
help run working in it is paused. `take_back` (`stealthbox take-back <browser>`) makes it the
bot's again and the run goes on. Both are safe to repeat. A help run that ends in a question
only the owner can act on (`waiting.url`) hands the browser over itself, before the question
is in the log; the bot's answer to that question takes it back before its run is queued
(found from the task's log, so after a restart of the API too); a second question hands it
over again. A box that refuses either ends the run `failed` / `browser`, saying so. Stopping
or closing a task that waits on the owner takes the browser back too (the API does it, after
the store and the pool); closing the browser or stopping Stealthbox ends any hold; a restart
of the API alone keeps it (read back from the box). A held browser does not idle-close.

```python
class Pool(Protocol):
    def open(self, site: str | None) -> dict: ...                 # a bot's browser; PoolFull, BoxError
    def view(self, key: str) -> dict: ...                          # NoSuchBrowser unless open
    def views(self) -> list[dict]: ...
    def close_browser(self, key: str) -> None: ...                 # cookies copied back first
    def hand_over(self, key: str) -> None: ...                     # the owner's: input refused, its help run pauses
    def take_back(self, key: str) -> None: ...                     # the bot's again; both are safe to repeat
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
  of that browser only (404 otherwise; refused with 409 while it is handed over to the owner), in the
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

What decides how the browser looks to a site is carried over exactly, as data and as
tested code: the persona assembly, the Chrome flags per persona, the fonts, the window
model, the input timing, GeoIP timezone and locale, WebRTC and TCP handling, the
Patchright driver patches. `docs/lessons/box.md` lists each with its test.

The compose file names the container `${STEALTHBOX_CONTAINER:-stealthbox2}`, mounts the data
folder from the host (`STEALTHBOX_DATA_DIR`) and tells the box that folder's host name
(`STEALTHBOX_HOST_DATA`), so the paths the API gives callers open on the host, and the
API's port there (`STEALTHBOX_HOST_API_PORT`), so its links do. It names the project after the
container, so a second box's volumes and networks are its own. The launcher
writes the host kind's block of the compose file to `box/compose.override.yml`, and for the
`linux` kind copies `box/intel-pci/0000-00-02.0` to `box/pci-devices/0000:00:02.0` (the
device's bus address, which Windows cannot check out) for the mount on `/sys/bus/pci/devices`.

## The console

One page application with no build step, plus the sign-in page and the one-time pages,
all on one stylesheet. It shows the open browsers and nothing else: a strip of previews
along the bottom (`GET /v1/browsers/{id}/shot`), the picked one live and large (the
WebSocket `/viewer/{id}`: view only and marked **Live**, or taking the owner's mouse and
keyboard and marked **You have control** while the browser is `held`), and Settings, a dialog over the console (the password behind a Change button, devices,
the address for other devices, the version, and the model key only when it is missing).
The console never asks anyone anything and has no control that changes who has a browser: a
step only the owner can do reaches them through their bot, which hands the browser over and
sends a link to the console at it (`/console#<browser id>`).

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
| `open [--site <site>]` | a browser for the bot: prints its id, its CDP address and the input route |
| `browsers` | the open browsers |
| `hand-over <browser>` | hand the bot's browser to the owner: prints `console_url`, the console at it (through the share while shared), and `next` says to send the owner the link, keep off the browser until they are done, then run `take-back` |
| `take-back <browser>` | the browser is the bot's again; a help run the hand-over held goes on |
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
The local test sites (`tests/support/sites`) are small pages that reproduce what real
sites do: a shop with search, filters and a cart; forms with native and custom dropdowns;
a sign-in; a new tab; a download; dialogs; frames and shadow roots; lookalikes of each
kind of bot check.
