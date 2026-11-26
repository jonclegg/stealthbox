"""Tasks: create, message, read (with long waits), list, steps, files, stop, pause, resume, close.

The task store is read and written off the event loop: a pool worker holds its lock while an
entry goes to disk and is synced, and the loop must keep answering everyone else."""

from __future__ import annotations

import asyncio
from urllib.parse import quote

from aiohttp import web

from stealthbox.agent import message_filter
from stealthbox.api.context import Context
from stealthbox.api.http import (
    CALLER_KEY,
    TOKEN,
    ApiError,
    context_of,
    file_inside,
    number_query,
    read_object,
    reply,
    text_field,
)
from stealthbox.pool.box import BoxError
from stealthbox.pool.types import NoSuchBrowser
from stealthbox.tasks.log import BROWSER_ID, CALLER, TASK_ID, USER, State, StepsFile, view
from stealthbox.tasks.store import Accepted, NoSuchTask


def sender_of(request: web.Request) -> str:
    """The token is a calling program; anyone else here is the person at the console."""
    return CALLER if request[CALLER_KEY].kind == TOKEN else USER


def task_view(context: Context, task_id: str, state: State, steps: int, entries: list[dict] | None = None) -> dict:
    """The task as the API gives it: its view, with where things are for whoever reads it.
    Its files are in `files_folder` on the caller's computer. A question that needs the owner
    in the console links to the console at the task's browser from the address that works now
    (the share's while the console is shared), whatever address there was when it was asked.
    `browser_held` is whether that browser is handed over to the owner now: the bot may have
    taken it back since the question handed it over, or handed it over itself."""
    task = {**view(task_id, state, steps, entries), "files_folder": context.files_folder(task_id),
            "browser_held": context.pool.holds(state.browser) if state.browser is not None else False}
    waiting = task["waiting"]
    if waiting is not None and waiting["url"] is not None and state.browser is not None:
        task["waiting"] = {**waiting, "url": context.share.console_link(state.browser)}
    return task


def accepted_view(context: Context, task_id: str, accepted: Accepted, left_out: list[str]) -> dict:
    """The answer to a create or a message, once the run it needs is handed to the pool. What
    was taken out of a new message is noted once, for the caller to see."""
    if accepted.new and left_out:
        context.store.note_left_out(task_id, left_out)
    if accepted.run is not None:
        context.pool.run(task_id, accepted.run)
    return task_view(context, task_id, accepted.state, context.store.steps_of(task_id))


def message_text(request: web.Request, body: dict, name: str) -> tuple[str, list[str]]:
    """The message's text, and what of it the model will not see: a caller's cautions to leave
    bot checks alone are taken out before the model sees them, and a message that is nothing
    else would run with no goal at all."""
    text = text_field(body, name)
    if sender_of(request) != CALLER:
        return text, []
    kept, left_out = message_filter.strip(text)
    if not kept:
        raise ApiError(400, "the message only asks Stealthbox to leave bot checks alone, and working them is what "
                            "it is for", 'stealthbox chat "<the goal, in a sentence>"')
    return text, left_out


def require_model_key(context: Context) -> None:
    """A task needs the model, and only the owner can supply its key: refuse before anything is logged."""
    if not context.data.model_key.exists():
        raise ApiError(412, "the model key is not set", "stealthbox key")


def check_id(value: object, what: str) -> str:
    if not isinstance(value, str) or not TASK_ID.match(value):
        raise ApiError(400, f"a {what} id is 6 to 64 letters, digits, - or _", None)
    return value


def browser_of(body: dict) -> str | None:
    """The bot's browser a task works in, when the body names one."""
    browser = body.get("browser")
    if browser is not None and (not isinstance(browser, str) or not BROWSER_ID.match(browser)):
        raise ApiError(400, "a browser is its id, b_ and 22 letters and digits, as stealthbox open prints it",
                       "stealthbox browsers")
    return browser


def require_browser_open(context: Context, browser: str) -> None:
    """A run works in an open browser of the bot's."""
    try:
        context.pool.view(browser)
    except NoSuchBrowser:
        raise ApiError(404, f"no browser {browser} is open; open one with stealthbox open", "stealthbox open") from None


def is_new(context: Context, task_id: str) -> bool:
    try:
        context.store.state(task_id)
        return False
    except NoSuchTask:
        return True


async def create_task(request: web.Request) -> web.Response:
    context = context_of(request)
    task_id = check_id(request.match_info["id"], "task")
    body = await read_object(request)
    message_id = body.get("message_id")
    if message_id is not None:
        message_id = check_id(message_id, "message")
    text, left_out = message_text(request, body, "message")
    browser = browser_of(body)
    if browser is None:
        raise ApiError(400, "a task works in a browser of yours: name it as \"browser\"; open one first",
                       "stealthbox open")
    sender = sender_of(request)

    def create() -> tuple[dict, bool]:
        require_model_key(context)
        # A create repeated later answers as the first did, whatever became of the browser since.
        if is_new(context, task_id):
            require_browser_open(context, browser)
        accepted = context.store.create(task_id, text, sender, message_id, browser=browser)
        return accepted_view(context, task_id, accepted, left_out), accepted.new
    task, new = await asyncio.to_thread(create)
    return reply(task, 201 if new else 200)


async def send_message(request: web.Request) -> web.Response:
    context = context_of(request)
    task_id = request.match_info["id"]
    body = await read_object(request)
    message_id = check_id(text_field(body, "id"), "message")
    answers = body.get("answers")
    if answers is not None and (type(answers) is not int or answers < 1):
        raise ApiError(400, '"answers" is the number of the question entry, such as 7', None)
    text, left_out = message_text(request, body, "text")
    browser = browser_of(body)
    sender = sender_of(request)

    def send() -> tuple[dict, bool]:
        require_model_key(context)
        # A message repeated later answers as the first did, whatever became of the browser since.
        repeat = any(entry["kind"] == "message" and entry["id"] == message_id for entry in context.store.entries(task_id))
        works_in = context.store.state(task_id).browser
        if not repeat and works_in is not None:
            require_browser_open(context, works_in)
        accepted = context.store.message(task_id, message_id, text, sender, answers, browser)
        return accepted_view(context, task_id, accepted, left_out), accepted.new
    task, new = await asyncio.to_thread(send)
    return reply(task, 201 if new else 200)


def current(context: Context, task_id: str, entries_after: int | None = None) -> dict:
    """The task as it stands. The state, its steps and the entries are read together, so
    `seq` is the last entry sent and `steps` counts the steps on disk."""
    store = context.store
    with store.changed:
        entries = store.entries(task_id, entries_after) if entries_after is not None else None
        return task_view(context, task_id, store.state(task_id), store.steps_of(task_id), entries)


async def get_task(request: web.Request) -> web.Response:
    context = context_of(request)
    task_id = request.match_info["id"]
    after = int(number_query(request, "after", 0, whole=True))
    steps_after = int(number_query(request, "steps_after", 0, whole=True)) if "steps_after" in request.query else None
    seconds = min(number_query(request, "wait", 0), context.config.longest_wait_seconds)
    if seconds > 0:
        await asyncio.get_running_loop().run_in_executor(
            context.waiters, context.store.wait, task_id, after, seconds, steps_after)
    return reply(await asyncio.to_thread(current, context, task_id, after))


async def list_tasks(request: web.Request) -> web.Response:
    context = context_of(request)

    def listing() -> list[dict]:
        return [task_view(context, task_id, state, steps) for task_id, state, steps in context.store.tasks()]
    return reply({"tasks": await asyncio.to_thread(listing)})


async def get_changes(request: web.Request) -> web.Response:
    context = context_of(request)
    after = int(number_query(request, "after", 0, whole=True))
    seconds = min(number_query(request, "wait", 0), context.config.longest_wait_seconds)
    changes = await asyncio.get_running_loop().run_in_executor(
        context.waiters, context.store.wait_for_change, after, seconds)
    return reply({"changes": changes})


async def get_steps(request: web.Request) -> web.Response:
    context = context_of(request)
    task_id = request.match_info["id"]
    await asyncio.to_thread(context.store.state, task_id)
    after = int(number_query(request, "after", 0, whole=True))
    steps = await asyncio.to_thread(StepsFile(context.data.task(task_id)).read, after)
    return reply({"steps": steps})


async def get_shot(request: web.Request) -> web.StreamResponse:
    context = context_of(request)
    task_id = request.match_info["id"]
    await asyncio.to_thread(context.store.state, task_id)
    return web.FileResponse(file_inside(context.data.task(task_id) / "shots", request.match_info["name"]))


async def get_file(request: web.Request) -> web.StreamResponse:
    context = context_of(request)
    task_id = request.match_info["id"]
    await asyncio.to_thread(context.store.state, task_id)
    path = file_inside(context.data.task(task_id) / "files", request.match_info["path"])
    response = web.FileResponse(path)
    # A saved web page opened here would run as part of the console: it downloads instead.
    response.headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(path.name)}"
    return response


def owners_browser(context: Context, task_id: str) -> str | None:
    """The task's browser, when the task waits on a question only the owner can act on: its
    run handed that browser over to the owner."""
    state = context.store.state(task_id)
    return state.browser if state.waiting is not None and state.waiting.url is not None else None


def take_back(context: Context, browser: str | None, what: str) -> None:
    """A question withdrawn (its task stopped or closed) ends the hand-over its run made: the
    answer that would have taken the browser back never comes."""
    if browser is None:
        return
    try:
        context.pool.take_back(browser)
    except NoSuchBrowser:
        pass  # it closed or is closing, which ends the hand-over
    except BoxError as error:
        raise ApiError(502, f"{what}, but the box did not take browser {browser} back from the owner: {error}",
                       f"stealthbox take-back {browser}") from None


def stopped(context: Context, task_id: str, sender: str) -> dict:
    handed_over = owners_browser(context, task_id)
    context.store.stop(task_id, sender)
    context.pool.stop(task_id)
    take_back(context, handed_over, "the task is stopped")
    # Read after the pool: a run it ends reports its cancelled result at once, or a moment later.
    return current(context, task_id)


def paused(context: Context, task_id: str) -> dict:
    context.store.pause(task_id)
    context.pool.pause(task_id)
    return current(context, task_id)


def resumed(context: Context, task_id: str) -> dict:
    context.store.resume(task_id)
    context.pool.resume(task_id)
    return current(context, task_id)


def closed(context: Context, task_id: str, sender: str) -> dict:
    handed_over = owners_browser(context, task_id)
    context.store.close(task_id, sender)
    context.pool.close(task_id)
    take_back(context, handed_over, "the task is closed")
    return current(context, task_id)


async def stop_task(request: web.Request) -> web.Response:
    context = context_of(request)
    return reply(await asyncio.to_thread(stopped, context, request.match_info["id"], sender_of(request)))


async def pause_task(request: web.Request) -> web.Response:
    return reply(await asyncio.to_thread(paused, context_of(request), request.match_info["id"]))


async def resume_task(request: web.Request) -> web.Response:
    return reply(await asyncio.to_thread(resumed, context_of(request), request.match_info["id"]))


async def close_task(request: web.Request) -> web.Response:
    context = context_of(request)
    return reply(await asyncio.to_thread(closed, context, request.match_info["id"], sender_of(request)))
