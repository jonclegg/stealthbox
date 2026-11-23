# Stealthbox 2: architecture

Stealthbox is a browser with its own agent, in a box (a Docker container) on the owner's
computer. A caller (a coding agent, a script, the owner) gives it a goal in a sentence. It
works the goal in a real browser that websites treat like a person's, and answers. When a
page needs the owner (a sign-in, a payment, a check it could not clear) it stops, the
owner does that one step in the console's live browser, from any device, and tells the
caller, which tells the task to carry on.

This document is the contract between the parts. Each part is built and tested against
what is written here.

## Rules for the whole codebase

- **One handle.** A caller holds a task and nothing else. No sessions, no runs.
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

In: the box, the agent, tasks, the CLI, the console (what is open, used directly), saved
logins, `stealthbox share` (a Cloudflare quick tunnel), the installers, the smoke test, one
document for bots.

Out (they stay in Stealthbox 1): site tools and the `/mcp` endpoint, MCP servers the agent
calls, wallet and profiles, recordings, Google sign-in to the console, agent keys, the
hosted tunnel, opening or closing the main browser's tabs from the console.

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
  agent/secrets.py             saved-login placeholders, new passwords
  agent/notebook.py            site notes, shipped guidance, recent runs, reflect
  agent/images.py              saving a page's photos
  agent/loop.py                work one message: look, decide, act, until an outcome
  pool/box.py                  client for the box's control server
  pool/surface.py              the product's Surface: the X display's screenshot, input through the box
  pool/browser.py              one browser: its worker thread, connection and queue
  pool/pool.py                 a browser per task, limits, idle close, memory guard, cookies
  api/__main__.py              `python -m stealthbox.api`: every part put together, then served
  api/app.py                   the HTTP application and its route table
  api/auth.py                  API token, console password, devices
  api/links.py                 one-time links
  api/handlers/*.py            tasks, console, links, logins, share, smoke, status, viewer
  logins.py                    saved logins, encrypted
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
examples/drive_it_yourself.py  driving the saved browser yourself: CDP with Patchright, input through the box
AGENTS.md                      the one document for bots (also served at /agents.md)
docs/                          architecture.md, lessons/<area>.md (agent, api, box, console, install, pool), release.md
tests/unit, tests/api, tests/cli, tests/install, tests/browser, tests/console, tests/stack, tests/box
tests/support/                 fakes, the box's control server played locally, and the local test sites
```

`e2e/` and `nightly/` (real model, real sites) are not written yet.

Python 3.12. HTTP is aiohttp, in the API and in the box's control server. Browser
automation is Patchright (pinned, with the driver patches). Tests are pytest.

## Tasks

A task is a goal in plain words and the conversation that follows it, in one browser.

### The log

Each task is `<data>/tasks/<id>/log.jsonl`: append-only, one JSON entry per line, each
flushed to disk before the API answers. **The state is computed from the log and stored
nowhere else.** Entries carry `seq` (1, 2, 3 ... within the task), `time` (seconds, UTC),
`kind` and `from` (`caller`, `user`, `stealthbox`, `system`).

| kind | from | fields |
|---|---|---|
| `created` | caller, user | `tab` (the caller's tab of the main browser the task works in), only when given |
| `message` | caller, user | `id` (the sender's), `text`, `answers` (the question's seq, when it answers one) |
| `started` | stealthbox | `message` (its seq), `site` (the site the message names, or null) |
| `question` | stealthbox | `message`, `for` (`user` or `caller`), `text`, `url` (where the user acts, or null), `cost_usd`, `site`, `remembered` |
| `result` | stealthbox, system | `message`, `outcome`, `why`, `text`, `files`, `cost_usd`; from stealthbox also `site`, `remembered` |
| `stop` | caller, user | |
| `paused`, `resumed` | user | |
| `note` | system | `text` (the task's browser closed, a restart); `left_out` when it quotes what was taken out of a caller's message, which the model is never shown |
| `closed` | caller, user | the task leaves the lists and gives up its browser; a question nobody answered is withdrawn first (a `cancelled` `result` from `system`), and a closed task takes no live view |

`site` is known as soon as a run starts on a message that names one (the pool opens the
browser on that site's way out), and is then the site the browser was on when the run
ended. `remembered` is what the model kept with `remember` during the run: every later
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
waiting   the last run ended in a question nobody has answered; waiting.for says who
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
 "message": "<the first message>", "tab": null, "created": 1700000000.0, "updated": 1700000100.0, "seq": 7,
 "steps": 12, "files_folder": "/Users/amy/.stealthbox2/data/tasks/<id>/files",
 "waiting": {"for": "user", "text": "...", "url": "https://.../console#<id>", "seq": 7},
 "result": null,
 "entries": [ ...the entries after `after`... ]}
```

`tab` is null unless the task works in the caller's tab (see "A task in the caller's tab").
`waiting` is null unless waiting; `result` (`outcome`, `why`, `text`, `files`, `cost_usd`)
is null unless stopped after a run. `steps` is how many steps its runs have recorded.
`files_folder` is where `result.files` are on the caller's computer (the data folder as the
host names it, `STEALTHBOX_HOST_DATA`, which the box's compose file passes in; without it,
the data folder itself). A run hands what it saved to the data folder's owner as it ends,
when the box runs as root with a folder someone else owns (never through a symlink); a
change the system refuses is a `note`. Reading a task changes nothing on disk. A question for the user's `url` is the console at the task from
the address that works now (the share's while shared), whatever it was when asked; the
log keeps the one it had then. `entries` are there only when `after` was given.

### Rules

- **The caller picks every id**: the task's (6 to 64 of letters, digits, `-`, `_`) and each
  message's. The same request again does nothing the second time and answers as the first
  did, so a caller retries freely.
- **A message to a waiting task answers its question. The first answer wins**; the second
  gets `409` naming who answered. The caller's "Done, carry on" after a hand-off is such an answer.
- A message to a working task queues behind the run in progress. A message to a stopped
  task starts a new run in the same browser.
- A caller's sentences telling Stealthbox to leave bot checks alone (ones that name a bot check
  explicitly) are taken out before the model sees them, and quoted in a `note` with
  `left_out` that the caller sees and the model never does; a caller's message that is
  nothing else is refused with `400`.
- **Restarts are honest.** At startup a task whose log ends mid-work gets a `result`
  `failed` / `interrupted` from `system`. Nothing restarts by itself. A question stays open.
- **A waiting or watched task keeps its browser.** Its connection is made again as soon as
  it drops (a control-server or API restart). Idle stopped tasks give theirs up after
  `idle_seconds`. When a task's browser was closed anyway, its next run logs a `note` and
  tells the model it starts in a new tab.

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
| `PUT /v1/tasks/{id}` | device | `{"message": "...", "message_id": "...", "tab": "..."}`: create the task and send its first message, whose id is `message_id` (optional; the task's id when not given); the sender is `caller` for the token and `user` for a device. `tab` (optional): the CDP target id of a tab of the main browser the task works in; `400` when it is not a target id, `404` when the main browser has no such tab open, `409` while another task works or waits in it. `201`, or `200` if it already exists with that message (and that message id and tab, when given). `412` while the model key is not set |
| `POST /v1/tasks/{id}/messages` | device | `{"id": "...", "text": "...", "answers": 7, "tab": "..."}`; a `tab` other than the task's is `409`, and so is any message to a task in a tab while another task works or waits in it. `412` while the model key is not set |
| `GET /v1/tasks/{id}?after=12&steps_after=3&wait=25` | device | the task; waits up to `wait` seconds (at most 25) for an entry after `after` or, when `steps_after` is given, a step after that many |
| `GET /v1/tasks` | device | every task not closed, newest first, without entries |
| `GET /v1/tasks/{id}/steps?after=0` | device | the steps after a step number |
| `GET /v1/tasks/{id}/shots/{name}`, `/files/{path}` | device | a screenshot, a saved file |
| `POST /v1/tasks/{id}/stop` | device | stop the run in progress; `result` `cancelled` |
| `POST /v1/tasks/{id}/pause`, `/resume` | device | the user takes over; the agent holds after its current step, and looks again when handed back |
| `POST /v1/tasks/{id}/close` | device | |
| `GET /v1/changes?after=<n>&wait=25` | device | a counter that moves whenever any task changes, for the console's list |
| `GET /v1/open?seen=<version>&wait=25` | device | what is open, for the console: `tabs` (the main browser's, in its own order: `id`, `url`, `title`), `tasks` (those with a browser of their own open: `id`, `site`, `state`, `message`) and `version`; with `seen`, held until the version differs or the wait is over |
| `POST /v1/open/tabs/{tab}/front` | device | bring a tab of the main browser to the front, so the main live view shows it; `404` when it is not open, `409` while a task works or waits in another tab of the main browser (its input goes to the tab in front) |
| `GET /viewer/main` (WebSocket) | device | the main browser's live view (RFB over WebSocket): the tab in front. Without the upgrade: 200 `{"browser_open": true}`, 502 its screen does not answer, 503 the main browser is not running |
| `GET /viewer/{id}` (WebSocket) | device | the task's live browser (RFB over WebSocket), opening its browser if it has none |
| `GET /viewer/{id}` (no upgrade) | device | whether a view would work, opening nothing and keeping no connection: 200 `{"browser_open": bool}`, 503 no browser can be opened, 502 its screen does not answer |
| `POST /v1/links` | token | `{"kind": "key" or "password" or "login", "site": "..."}`: a one-time link, good 15 minutes |
| `GET /link/{code}`, `POST /link/{code}` | code | the page behind a one-time link, and its form |
| `GET /v1/logins`, `DELETE /v1/logins/{site}` | device | saved logins: site, username, when; never a password |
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

### Shapes

Exact bodies, as the code sends them. Times are seconds, UTC.

```
GET /v1/status       {"ready": true, "browser": {"ready": true, "browsers": 0, "waiting": 0, "memory": 0.0},
                      "model_key_set": true, "console_password_set": true, "share_url": null,
                      "console_url": "http://127.0.0.1:8423/console", "version": "2.0.0.dev0"}
                     (`browser` is what the pool reports; `share_url` is the tunnel's address while shared;
                      `console_url` is the link the owner opens: STEALTHBOX_URL's, else the share's, else this computer's)
POST /v1/links       201 {"url": "http://127.0.0.1:8423/link/<code>", "kind": "key", "site": null,
                          "expires_in_seconds": 900}            (`site` is set for kind `login`)
GET /v1/logins       {"logins": [{"site": "example.com", "username": "amy@example.com", "when": 1700000000.0}]}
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

`ask_user` becomes a `question` for the user, `ask_caller` a `question` for the caller,
the rest a `result`.

Each step: repair the tab, wait out a check page that clears by itself, take a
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

### Secrets

The model never sees a password. It types `{login.username}` and `{login.password}`, and
Stealthbox types the saved values. Anything headed for a password field becomes the saved
password, or an `ask_user` with a link to save one. A new account's password is made by
Stealthbox, only for a username a caller's or user's message gave whole, and never over a
login saved for another account (the user is asked instead). Payments are the user's:
the agent asks the user to pay in the console.

## The pool

Every task but one in a caller's tab (below) gets its own browser: its own display, a copy
of the main profile, and its cookies copied back when a run ends and when it closes, so a
sign-in made in one task is
there for the next (a new browser also gets the main browser's live cookies, which its copy
of the profile on disk can lag). At most 3 at once; a fourth waits for the least recently
used idle one to close. Idle means stopped and not watched: a task waiting on the user or
the caller keeps its browser. No new browser above 70% of the memory limit; above 85% an
idle one is closed; with no limit the guard is off. A browser worker that dies ends the
whole API process, so the supervisor restarts it: a box must never queue work it will not
run. A smoke test borrows a task browser of its own, under a key no task can have (`s_smoke.<id>`: a
task id has no dot), and it closes
when the smoke test is done. A run tells the task store when it starts (with the site its
message names) and when each step is on disk. `docs/lessons/pool.md` has every rule with
its test.

The main browser (the saved profile, on CDP port 9222) is for callers who drive the
browser themselves. The console lists its tabs and shows the one in front, live, for the
owner to use directly; choosing another brings that one to the front.

### A task in the caller's tab

The caller drives; Stealthbox's agent gets it unstuck. A caller driving the main browser over
CDP that meets what it cannot do (a captcha, a press-and-hold, a control it cannot work)
starts a task with `tab`, its tab's target id. That task's browser is the main browser and
its page is that tab: the same `TaskBrowser`, worker and run, connected to the main browser
(`box_key` None) instead of a browser of its own, so the run's Surface grabs the main
display and input goes to that tab. Nothing opens, closes, copies or moves the main browser:
no profile copy, no cookies copied back, no egress switch (`enter_site` is None), no tab
closed before connecting. It takes no place under the cap and waits on no memory mark, and
it is never the idle browser closed to make room. The run's `Job.tab` tells the loop: the
model is told it works in the caller's tab and to do only what the message asks there; a
window the tab opens is followed and left as usual, but no other of the caller's tabs is
taken and no new one opened; and once the caller's tab is closed (or the main browser has
gone) the run ends `failed` / `browser`, saying so. Its `Watcher` watches that tab and the
windows it opens only: the caller's other tabs, their dialogs and downloads are the
caller's. A dialog already open in the tab when the agent takes it is not dismissed: it may
be what the caller is stuck on, so the model is asked (its kind and text, no screenshot,
since it blocks the page) and it is answered OK or Cancel as the model says. That holds for a
dialog that opened while Stealthbox was connected (a task waiting on someone, a takeover): a
dialog already open when a run connects cannot be seen or answered by a new CDP client, and
Patchright's connect waits for ever while any tab has one, so the connect is bounded
(`main_connect_seconds`) and the run ends `failed` / `browser` telling the caller to answer
it itself. A hung call
never closes the caller's tab: the watchdog stops the page's running script through the box
(`Runtime.terminateExecution`, on a socket the run holds on the tab from its start: a new
one cannot attach to a hung renderer) so the call returns, and the run ends `failed` / `browser`
saying the page stopped answering. Stopping the script does not free every hang (a
synchronous request, another renderer, the compositor): a call still stuck
`hung_call_grace_seconds` later has the run's Patchright driver killed, which fails the call
without touching the tab, and the worker starts a new driver. The tab is found from one listing of the main browser's
targets (its address), not a CDP session on each of the caller's tabs. Patchright's connect
points the browser's downloads at a folder of its own; the connection sets them back to
Chrome's default at once. When a run ends in a result the connection to the main browser is
dropped (a question keeps it, for the person in the console), so nothing of Stealthbox's
holds the caller's dialogs or pages afterwards. A result (not a question) ends with where the
tab was left, and the client's `next` tells the caller to keep off the tab, and to send no
input to any tab of the main browser, while the task works or waits, and to carry on in it
once it stops. One task works or waits in a tab at a time, and one task in a tab works in the
main browser at a time, whichever its tab (`409` otherwise): the main browser has one display
and the box sends input to whatever tab is in front, so two runs would type into each
other's tabs. A second is refused rather than queued: the caller is stuck either way, and the
refusal names the task to wait for. The caller must not drive the browser meanwhile; the box
does not enforce it.

```python
class Pool(Protocol):
    def run(self, task_id: str, message_seq: int) -> None: ...   # queue a message's run
    def stop(self, task_id: str) -> None: ...
    def pause(self, task_id: str) -> None: ...
    def resume(self, task_id: str) -> None: ...
    def close(self, task_id: str) -> None: ...
    def viewer(self, task_id: str) -> str | None: ...              # the unix socket its RFB server listens on,
                                                                   # opening its browser if need be; a watcher
    def viewer_closed(self, task_id: str) -> None: ...             # until that watcher has gone
    def screen(self, task_id: str) -> str | None: ...              # its open browser's RFB socket, opening nothing
    def can_open(self, task_id: str) -> bool: ...                  # whether a view could have a browser now
    def tab_open(self, tab: str) -> bool: ...                      # whether the main browser has that tab open
    def open_tabs(self) -> list[dict]: ...                         # the main browser's tabs: id, url, title
    def show_tab(self, tab: str) -> None: ...                      # bring one to the front of its display
    def main_screen(self) -> str: ...                              # the main browser's RFB socket
    def open_browsers(self) -> list[str]: ...                      # tasks with a browser of their own open
    def status(self) -> dict: ...                                  # {"ready", "browsers", "waiting", "memory"}
```

## The box

One image. A supervisor (PID 1 is tini) starts the display, the window manager, the
control server and the API, restarts the API when it exits, and reports ready only when
the browser answers.

The control server (`stealthbox.box`) keeps Stealthbox 1's interface, because the agent,
`examples/` and outside CDP clients depend on it:

- CDP on 9222: `/json/*` and `/devtools/*`, byte for byte, with the socket address rewritten.
  It answers only a request that names this computer (a loopback `Host`), as Chrome's own
  CDP server does, and a POST or socket only from no page or the same loopback origin.
- `POST /input`: `{"target": "<tab id>", "actions": [...]}`, in the page's CSS pixels,
  delivered as X11 events; answers with the real cursor position and takes as long as the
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
- `POST /sessions/{key}/open`, `/close`, `/awake`: a task's browser on its own display. The
  open answer names the display's RFB server as `rfb_socket`, a unix socket in a folder only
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
all on one stylesheet.

- **Open**: the main browser's tabs (the browser callers drive over CDP), then any task with
  a browser of its own. Chrome lists the tab in front first; that one is highlighted, and the
  list keeps the order it first saw each tab in.
- The chosen one, live: the main browser at its front tab, or a task's own browser. The
  person clicks and types in it directly; there is no take-over and nothing view-only.
  **Full screen** fills the window with it (and the screen, where the browser allows); Esc
  leaves.
- No alerts, banners, task states or conversation: a caller hands a step to the owner in its
  own words, with the link to the task, and carries the task on when the owner says.
- Settings: password, devices, saved logins, what is set up (browser, model key, share,
  version) and the address for other devices (the share's while shared).

Its addresses: `/console` (the list, beside the main browser on a wide screen),
`/console#tab/<id>` (a tab of the main browser, brought to the front), `/console#<task>` (a
task's browser: its own, or the main browser at the task's tab), `/console#/settings`, and
`/console?signed-out#<task>` after a 401. The list reads `GET /v1/open` with `seen` and a
wait, so it follows tabs opening, closing and coming to the front. The live view is the
WebSocket `/viewer/main` or `/viewer/{id}`; when it fails to open, one plain `GET` of the same
address says why. Settings reads `GET /v1/status`, `GET /v1/devices` and `GET /v1/logins` when it
opens. There is no other channel and nothing polls faster than its wait. A link it shows
always opens from where the person is: when the console is reached through a share, links
use the share's address.

## The client

`stealthbox <command>`; every command takes `--json` and then prints exactly one JSON
object: `{"ok": true, ...}` or `{"ok": false, "error": "...", "next": "..."}`.

| Command | What |
|---|---|
| `start`, `stop`, `update` | the container (these run on the host) |
| `status` | is it ready, what is set up, where the console is |
| `chat "<message>" [--task <id>] [--message-id <id>] [--tab <target id>] [--wait <seconds>]` | start a task (under `--task`'s id when it does not exist yet, its first message under `--message-id`; in `--tab`, the caller's own tab of the main browser, to get it unstuck), or send a message to one; waits (75 seconds unless told) and prints the task. To make it safe to run twice, give it `--task` and `--message-id`: the same ids and text again send nothing. Without `--message-id`, the task's first message again is the create repeated while that message is at work or waits on its question, and a new message once it has a result or an answer |
| `wait <task> [--seconds <n>]` | wait (75 seconds unless told) for the task to stop or ask |
| `task <task>`, `tasks` | show one, list all |
| `stop-task <task>`, `close <task>` | |
| `share`, `unshare` | the console link for other devices; with no console password yet, a one-time link through it to choose one. `unshare --json` answers `{"shared": false}` (the API's own answer is `{"stopped": ...}`, above) |
| `key`, `password` | one-time pages for the model key and the console password |
| `logins`, `login-link <site>`, `forget-login <site>` | |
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
| `tests/unit` | pure logic: the log, progress, answers, prompt, auth, links, logins, input timing, persona assembly, the pool's rules, the box's code with fakes | nothing |
| `tests/api` | the HTTP API black-box, with the real saved logins and share and a fake pool and smoke test | nothing |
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
