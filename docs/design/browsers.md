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
