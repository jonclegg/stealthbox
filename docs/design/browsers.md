# A browser per bot

Decided with Jon on 2026-11-26. Two bots on one box must never touch each other's pages,
and there are no tabs to think about. This replaces "the main browser on port 9222 that
every caller drives" and "a help run in the caller's tab".

## The idea

- A bot asks for a browser and gets an **id** (`b_` and 22 random letters and digits). The
  id is the only handle. Every later call names it; nothing has a default browser.
- Each browser is a box session: its own Chrome, its own X display, its own keyboard and
  mouse, its own CDP. It starts from a copy of the saved profile plus the main browser's
  live cookies, and its cookies are copied back to the main browser every
  `cookie_save_seconds` (default 60) and when it closes. A sign-in made in one browser is
  in every browser opened after that.
- The main browser stays, as the home of the saved profile and its cookies. Only Stealthbox
  itself reaches it (with the API token). Bots never drive it.
- A bot that wants a second window opens one in its own browser. Pop-ups a site opens stay
  in that browser.
- Stealthbox's agent ("help run", `stealthbox chat`) works only in a browser a bot names.
  There is no task with a browser of its own any more.
- The console shows the open browsers and nothing else: a strip of previews along the
  bottom, the picked one live and large, **Take over** / **Hand back**, and Settings.

## The API (port 8423, `Authorization: Bearer <API token>` unless noted)

```
POST /v1/browsers            {"site": "example.com"}?    open one; site picks its way out (egress)
   201 {"id": "b_…", "cdp": "http://127.0.0.1:9222/sessions/b_…", "input": "http://127.0.0.1:9222/input",
        "opened": 1700000000.0, "egress": "direct"}
   503 when Config.task_browsers browsers are open or memory is short:
       {"error": "all 3 browsers are in use", "next": "stealthbox browsers"}
GET  /v1/browsers            (token or device)   {"browsers": [browser, ...]}, newest first
GET  /v1/browsers/{id}       (token or device)   browser
POST /v1/browsers/{id}/close                     {"closed": true}; its cookies are copied back first
POST /v1/browsers/{id}/take  (device)            the owner takes it over in the console
POST /v1/browsers/{id}/give  (device)            the owner hands it back
GET  /v1/browsers/{id}/shot  (device)            image/jpeg: its screen now (the X display, so a
                                                 resting browser is not woken), at most 640 px wide
GET  /viewer/{id}            (device)            the live screen (WebSocket to its RFB server), as before
GET  /v1/changes             (device)            the counter now also moves when a browser opens,
                                                 closes, is taken or given back, or its front page's
                                                 address changes (checked every pool tick)

browser = {"id": "b_…", "opened": 1700000000.0, "url": "https://…", "title": "…",
           "held": false,                 # true while the owner has it in the console
           "helping": null | "<task id>", # a help run working or waiting in it
           "egress": "direct"}
```

A browser closes when its bot closes it, when Stealthbox stops, or when nothing has used it
(no CDP command that wakes it, no input) for `browser_idle_seconds` (default 1800). A
browser being watched in the console or held by the owner does not idle-close.

`task_browsers` (env `STEALTHBOX_TASK_BROWSERS`, default 3) caps open bot browsers. There is
no queue: a bot that gets 503 closes one of its own or waits.

## The box (port 9222)

- `/json*` and `/devtools/*` (the main browser) answer only with the API token (bearer
  header). Without it: 403 `{"error": "the main browser is Stealthbox's own; open a browser
  of your own with stealthbox open"}`.
- `/sessions/<key>/json/version|list` and `/sessions/<key>/devtools/*` are unchanged: that
  is the bot's CDP (Patchright `connect_over_cdp("http://127.0.0.1:9222/sessions/b_…")`).
- `POST /input` takes `{"browser": "b_…", "target": "<page target id>", "actions": [...]}`.
  `browser` is required; the target must be a page of that browser (404 otherwise). While
  the owner holds the browser: 409 `{"error": "the owner has this browser in the console;
  wait until GET /v1/browsers/<id> says held false"}`.
- `POST /sessions/<key>/held {"held": bool}` (API token): set by the API on take and give.

## Help runs

- `PUT /v1/tasks/{id}` and `POST …/messages` take `"browser": "b_…"` in place of `"tab"`.
  A new task without one is refused (400, next: `stealthbox open`). The browser must be open
  (404 otherwise).
- The run works in that browser's front page (the first page target in its `/json/list`),
  following windows that page opens, as the tab runs did. It takes no extra place.
- One help run works or waits in a browser at a time (409 otherwise).
- The agent's "ask the user" becomes a question for the caller: the bot tells its person,
  the person takes the browser over in the console, and the bot answers the question
  ("done, carry on"). The console never asks anyone anything.
- Taking the browser over pauses a help run working in it; handing it back resumes it.

## The CLI

```
stealthbox open [--site <site>]                      a browser for you; prints its id and CDP address
stealthbox browsers                                  the open browsers
stealthbox close <id>                                close yours when you are done
stealthbox chat --browser <id> "<what you need>" [--task <id>] [--message-id <id>] [--wait <s>]
```

`--tab` is gone. `next` texts name the browser id.

## What goes

- Tasks with a browser of their own, and everything only they used: the pool's idle close
  of task browsers, the egress switch mid-run (`enter_site`), the `NEW_TAB` note, a live
  view opening a browser for a task.
- Tasks in the caller's tab (`tab`), `TabUnreachable`, the main browser's connect timeout.
- The smoke test keeps its borrowed browser.

## Notes from building it (2026-11-26)

Where the build had to choose, or the design could not work exactly as written:

- **The connect timeout stays, for help runs.** Patchright's connect waits for ever while any
  page of the bot's browser has a JavaScript dialog open, as it did in the main browser, so
  the bounded connect is kept (`connect_seconds`, was `main_connect_seconds`); the run ends
  telling the bot to answer the dialog.
- **Questions are the caller's.** `waiting.for` is always `caller`; one only the owner can
  do (the agent's "ask the user") carries `waiting.url`, the console at the task's browser
  (`/console#<browser id>`).
- **`stealthbox close <id>` closes a browser**, so closing a task is `stealthbox close-task`.
- **`chat --browser` is needed for a new task only.** A task's browser is fixed at its
  creation; a later message may name it again, and another browser is `409`.
- **The box closes no browser by itself.** Its close of a browser with no CDP client
  (`STEALTHBOX_UNATTENDED_SECONDS`) would close a bot's browser between its scripts, so it
  goes; the API idle-closes by the box's own count of use, and at its start takes up the
  bots' browsers the box still runs (closing any other).
- **Idle close also spares a browser with a help run working in it**, and the memory guard
  (above 85%) closes the one unused longest of those nobody watches, holds or works in.
- **Downloads go back to Chrome's way when a help run lets go**, not as it connects: set at
  connect, the run's own download saved an empty file.
- `take` and `give` answer the browser; an open the box fails is `502`; the smoke test's
  borrowed browser waits for a place rather than being refused; `cdp` and `input` are on
  the port compose publishes (`STEALTHBOX_HOST_CDP_PORT`).
- **The egress report goes** with the egress switch mid-run that fed it; a browser keeps the
  way out it opened on.
- A dialog left open while a task waited is put to the model when the run carries on, as
  any dialog in a bot's page is, instead of being dismissed.
- Tasks from before this change named no browser and take no new message.

## The bot hands its browser over (decided 2026-11-26, after the first build)

Jon: the console has no **Take over** or **Hand back**. Getting the owner into a browser is
for the bot to ask for and get. This replaces `POST /v1/browsers/{id}/take` and `/give`
(device) and the console's two buttons.

- `POST /v1/browsers/{id}/hand-over` (API token): the browser is the owner's. `held` is
  true, the box refuses `/input` for it (409, as before), and a help run working in it is
  paused. Answers the browser view. Already held: the same answer.
- `POST /v1/browsers/{id}/take-back` (API token): the browser is the bot's again. `held` is
  false and a paused help run goes on. Not held: the same answer.
- CLI: `stealthbox hand-over <browser>` and `stealthbox take-back <browser>`. `hand-over`
  prints the console link at that browser (`console_url`, through the share while shared)
  and its `next` tells the bot to send the owner the link, wait until they say they are
  done, then run `take-back`.
- A help run that ends in a question only the owner can act on (`waiting.url` set) hands the
  browser over by itself, and the bot's answer to that question takes it back before the
  run goes on. The bot runs no extra command on that path.
- The console only shows: while `held` its view takes the owner's mouse and keyboard and
  says **You have control**; otherwise it is view only and says **Live**. It has no control
  that changes who has the browser. The owner cannot take a browser the bot has not handed
  over.
- A held browser still does not idle-close. Closing it (`stealthbox close`) or stopping
  Stealthbox ends the hold.

### Notes from building it (2026-11-26)

- **`hand-over` answers the browser view and `console_url`.** The client prints the console
  link, and only the API knows the address that works now (the share's while shared), so the
  route's answer is the view plus that one field. `take-back` answers the view alone.
- **The run hands over before it asks.** The browser is held before the question is in the
  task's log, and without pausing anything (the run has ended). Asked first, a bot quick to
  answer had its answer's take-back undone by the hand-over.
- **Which answer takes the browser back is read from the log**: a message whose `answers`
  names a question with a `url`. Nothing is remembered, so it holds after a restart of the
  API, and an answer to a question of the bot's own leaves a browser the bot handed over
  itself alone.
- **A box that will not change the hold fails the run, saying so.** Not handed over: the run
  ends `failed` / `browser` with the question in its text, rather than a question whose link
  opens a browser the owner cannot work in. Not taken back: the answer's run ends `failed` /
  `browser` telling the bot to run `stealthbox take-back`, rather than start held.
- **Stopping or closing a task that waits on the owner ends the hold too**, since the answer
  that would have taken the browser back never comes. The API does it (it reads the question
  before the store withdraws it); a hand-over the bot made itself is left alone.
- **The box's 409 on `/input`** now reads: the owner has this browser, you handed it over
  (take it back) or a question is waiting on the owner (answer it once they are done).
- **The task answer carries `browser_held`** (the pool's `holds`, which never raises), so a
  waiting task's `next` tells the bot to run `hand-over` first when it took the browser back
  after the question, and a paused task's `next` blames a hand-over only when there is one.
- **A hold does not wait for the browser's worker**: just after an API restart a browser taken
  up is held (read back from the box) before its worker has opened it, and a stop or close of
  the task waiting on the owner must still take it back.
- **A stop as the run settles on a question for the owner** ends the run cancelled and hands
  nothing over (or takes it back, when the stop lands during the hand-over).
- **`POST /v1/tasks/{id}/pause` and `/resume` (device) stay.** They hold the agent, not the
  browser: the box still takes the bot's input, and they do not change `held`. The console
  does not call them; whether they go is a separate decision.
