"""One-time links: making one, and the page and form behind it for each kind."""

from __future__ import annotations

import asyncio
import json

from aiohttp import web

from stealthbox.api.auth import GUESSABLE, password_refusal
from stealthbox.api.handlers.console import form_text, html_response
from stealthbox.api.http import CALLER_KEY, ApiError, LinkGone, context_of, read_object, reply, checked_site
from stealthbox.api.links import KEY, KINDS, LOGIN, PASSWORD, Link
from stealthbox.api.openrouter import KeyRejected
from stealthbox.api.pages import Markup, page, problem
from stealthbox.data import write_private

GO_BACK = "You can close this tab. If a task is waiting on you, go back to the console and press “Done, carry on”."


async def make_link(request: web.Request) -> web.Response:
    context = context_of(request)
    body = await read_object(request)
    kind = body.get("kind")
    if kind not in KINDS:
        raise ApiError(400, f'"kind" is one of {", ".join(KINDS)}', None)
    link = context.links.issue(kind, checked_site(body.get("site")) if kind == LOGIN else None)
    return reply({"url": f"{context.share.base_url()}/link/{link.code}", "kind": kind, "site": link.site,
                  "expires_in_seconds": int(context.config.link_seconds)}, 201)


def key_form(request: web.Request, link: Link, message: str | None = None) -> str:
    return page("Set up Stealthbox", "key", code=link.code, message=problem(message))


def password_form(request: web.Request, link: Link, message: str | None = None) -> str:
    context = context_of(request)
    replacing = context.password.is_set()
    return page("Console password", "password", code=link.code, message=problem(message),
                heading="Choose a new console password" if replacing else "Choose a console password",
                effect=("Saving it signs out every device that is signed in now, and signs in this one."
                        if replacing else f"Saving it signs in this browser for {context.config.device_days} days."),
                label="New password" if replacing else "Password",
                min_length=context.config.password_min_length, min_strength=context.config.password_min_strength,
                guessable=Markup(json.dumps(GUESSABLE)))


def login_form(request: web.Request, link: Link, message: str | None = None, username: str = "") -> str:
    return page(f"Save your {link.site} login", "login", code=link.code, site=link.site, username=username,
                message=problem(message))


FORMS = {KEY: key_form, PASSWORD: password_form, LOGIN: login_form}


async def show_link(request: web.Request) -> web.Response:
    link = request[CALLER_KEY].link
    return html_response(FORMS[link.kind](request, link))


async def save_key(request: web.Request, link: Link, form) -> web.Response:
    context = context_of(request)
    key = form_text(form, "key").strip()
    if not key:
        return html_response(key_form(request, link, "Paste the OpenRouter key."), 400)
    try:
        await asyncio.get_running_loop().run_in_executor(None, context.validate_key, key,
                                                          context.config.key_check_seconds)
    except KeyRejected as rejected:
        return html_response(key_form(request, link, str(rejected)), 400)
    use_up(context, link)
    await asyncio.to_thread(write_private, context.data.model_key, (key + "\n").encode())
    return html_response(page("Saved", "saved", detail="OpenRouter accepted the key.", after=GO_BACK))


async def save_password(request: web.Request, link: Link, form) -> web.Response:
    context = context_of(request)
    refusal = password_refusal(form_text(form, "password"), form_text(form, "again"), context.config)
    if refusal is not None:
        return html_response(password_form(request, link, refusal), 400)
    use_up(context, link)
    # The scrypt hash takes a good part of a second: off the event loop.
    await asyncio.to_thread(context.set_password, form_text(form, "password"))
    response = html_response(page(
        "Saved", "saved", detail="Password saved. Every other device is signed out. This one is signed in "
                                 f"for {context.config.device_days} days.",
        after=Markup('<a href="/console">Open the console</a>')))
    await asyncio.to_thread(context.sign_in_device, request, response)
    return response


async def save_login(request: web.Request, link: Link, form) -> web.Response:
    context = context_of(request)
    username, password = form_text(form, "username").strip(), form_text(form, "password")
    if not username or not password:
        return html_response(login_form(request, link, "Both the username and the password are needed.",
                                        username), 400)
    use_up(context, link)
    await asyncio.to_thread(context.logins.save, link.site, username, password)
    return html_response(page("Saved", "saved", detail=f"Stealthbox will sign in to {link.site} with this login.",
                              after=GO_BACK))


def use_up(context, link: Link) -> None:
    """The form was right: the link is spent. Of any number of requests racing for it, one gets here."""
    if context.links.take(link.code) is None:
        raise LinkGone


SAVERS = {KEY: save_key, PASSWORD: save_password, LOGIN: save_login}


async def submit_link(request: web.Request) -> web.Response:
    link = request[CALLER_KEY].link
    return await SAVERS[link.kind](request, link, await request.post())
