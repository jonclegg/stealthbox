"""The console: its page, its static files, signing in and out, devices, the password, the model key."""

from __future__ import annotations

import asyncio

from aiohttp import web

from stealthbox.api.auth import COOKIE_NAME, SignInRefused, password_refusal, visitor_of
from stealthbox.api.context import THIS_COMPUTER
from stealthbox.api.http import CALLER_KEY, DEVICE, ApiError, context_of, file_inside, read_object, reply, text_field
from stealthbox.api.openrouter import KeyRejected
from stealthbox.api.pages import CONSOLE, problem, render
from stealthbox.data import write_private
from stealthbox.tasks.log import TASK_ID

# Only a signed-in device gets the app; the files that make the sign-in page are for anyone.
WITHHELD = ("index.html", "sign-in.html")
NO_PASSWORD = ("No console password yet, so the console opens only on the computer running Stealthbox. To open it "
               "here, run `stealthbox password` on that computer: it gives a one-time page to choose one.")


def html_response(text: str, status: int = 200) -> web.Response:
    return web.Response(status=status, text=text, content_type="text/html")


def sign_in_page(message: str | None, task: str = "", status: int = 401) -> web.Response:
    return html_response(render(CONSOLE / "sign-in.html", message=problem(message), task=task), status)


def form_text(form, name: str) -> str:
    value = form.get(name, "")
    return value if isinstance(value, str) else ""


async def console_page(request: web.Request) -> web.Response:
    if context_of(request).device_of(request) is None:
        return sign_in_page(None, status=200)
    return html_response((CONSOLE / "index.html").read_text())


async def static_file(request: web.Request) -> web.StreamResponse:
    path = file_inside(CONSOLE, request.match_info["path"])
    if path.is_relative_to(CONSOLE.resolve() / "pages") or (path.parent == CONSOLE.resolve() and path.name in WITHHELD):
        raise ApiError(404, "no such file", None)
    return web.FileResponse(path)


async def sign_in(request: web.Request) -> web.Response:
    context = context_of(request)
    form = await request.post()
    task = form_text(form, "task")
    task = task if TASK_ID.match(task) else ""
    if context.open_without_password(request):
        return web.Response(status=303, headers={"Location": f"/console#{task}" if task else "/console"})
    if not context.password.is_set():
        return sign_in_page(NO_PASSWORD)
    try:
        await asyncio.to_thread(context.password.check, form_text(form, "password"), visitor_of(request))
    except SignInRefused as refused:
        return sign_in_page(str(refused), task, 429 if refused.locked else 401)
    response = web.Response(status=303, headers={"Location": f"/console#{task}" if task else "/console"})
    await asyncio.to_thread(context.sign_in_device, request, response)
    return response


async def sign_out(request: web.Request) -> web.Response:
    context = context_of(request)
    device = context.device_of(request)
    if device is not None:
        await asyncio.to_thread(context.devices.sign_out, device["id"])
    response = web.Response(status=303, headers={"Location": "/console"})
    response.del_cookie(COOKIE_NAME, path="/")
    return response


async def list_devices(request: web.Request) -> web.Response:
    context = context_of(request)
    return reply({"devices": context.devices.listing(context.device_of(request))})


async def sign_out_device(request: web.Request) -> web.Response:
    if not await asyncio.to_thread(context_of(request).devices.sign_out, request.match_info["id"]):
        raise ApiError(404, "no such device", None)
    return reply({"signed_out": 1})


async def sign_out_all_devices(request: web.Request) -> web.Response:
    return reply({"signed_out": await asyncio.to_thread(context_of(request).devices.sign_out_everyone)})


async def change_password(request: web.Request) -> web.Response:
    """Change the password, or choose the first one from the console on this computer."""
    context = context_of(request)
    body = await read_object(request)
    caller = request[CALLER_KEY]
    if not context.password.is_set():
        if caller.kind != DEVICE or caller.device["id"] != THIS_COMPUTER:
            raise ApiError(409, "there is no console password to change", "stealthbox password")
    else:
        # The current password is checked like a sign-in, so it counts toward the lockout.
        await asyncio.to_thread(context.password.check, text_field(body, "current"), visitor_of(request))
    refusal = password_refusal(text_field(body, "password"), text_field(body, "again"), context.config)
    if refusal is not None:
        raise ApiError(400, refusal, None)
    # The scrypt hash takes a good part of a second: off the event loop.
    await asyncio.to_thread(context.set_password, body["password"])
    response = reply({"saved": True})
    if caller.kind == DEVICE:
        await asyncio.to_thread(context.sign_in_device, request, response)
    return response


async def save_key(request: web.Request) -> web.Response:
    """The model key, pasted into the console's Settings. OpenRouter is asked first, so a key
    that would fail every task is never saved."""
    context = context_of(request)
    key = text_field(await read_object(request), "key").strip()
    try:
        await asyncio.to_thread(context.validate_key, key, context.config.key_check_seconds)
    except KeyRejected as rejected:
        raise ApiError(400, str(rejected), None) from rejected
    await asyncio.to_thread(write_private, context.data.model_key, (key + "\n").encode())
    return reply({"saved": True})
