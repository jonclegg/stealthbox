"""Bots' browsers: open, list, read, close, take over and hand back, and a preview of the screen.
The owner opens one of their own from the console, taken over and sent to an address.

Every pool call runs off the event loop: opening one takes seconds to minutes, closing
waits for its cookies to be copied back, and the rest asks the box."""

from __future__ import annotations

import asyncio
import re
import urllib.parse

from aiohttp import web

from stealthbox.agent.types import SurfaceError
from stealthbox.api.context import Context
from stealthbox.api.http import CALLER_KEY, DEVICE, ApiError, checked_site, context_of, read_object, reply
from stealthbox.pool.box import BoxError
from stealthbox.pool.types import NoSuchBrowser, PoolFull
from stealthbox.tasks.log import BROWSER_ID

# The shape of a way out a bot may name: "direct" (this computer's own IP), "proxy" (the one
# STEALTHBOX_PROXY sets) or a proxy the owner's directory lists. The box says whether there is one.
EGRESS_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")

# Where a browser the owner opens in the console goes when no address is typed, and where
# words that are no address are searched for.
HOME = "https://www.google.com/"
SEARCH = "https://www.google.com/search?q="
WEB_ADDRESS = re.compile(r"https?://", re.IGNORECASE)
OTHER_SCHEME = re.compile(r"[a-z][a-z0-9+.-]*://", re.IGNORECASE)
LOCAL_HOST = re.compile(r"localhost(:\d+)?(/|$)", re.IGNORECASE)
LONGEST_ADDRESS = 2000


def browser_id(request: web.Request) -> str:
    key = request.match_info["id"]
    if not BROWSER_ID.match(key):
        raise NoSuchBrowser(key)
    return key


def with_addresses(context: Context, view: dict) -> dict:
    """The opened browser with where its bot reaches it: its CDP, and the box's input route."""
    base = f"http://127.0.0.1:{context.config.host_cdp_port}"
    return {**view, "cdp": f"{base}/sessions/{view['id']}", "input": f"{base}/input"}


def checked_egress(value: object) -> str | None:
    if value is not None and not (isinstance(value, str) and EGRESS_NAME.fullmatch(value)):
        raise ApiError(400, "egress must be direct, proxy or a proxy's name", "stealthbox proxies")
    return value


def address_from(value: object) -> str:
    """The web address for what the owner typed: an address as it is (`https://` put before a
    bare `example.com`), a Google search for anything else, Google for nothing."""
    if value is None:
        return HOME
    if not isinstance(value, str) or len(value) > LONGEST_ADDRESS:
        raise ApiError(400, f"address must be text, at most {LONGEST_ADDRESS} characters", None)
    text = value.strip()
    if not text:
        return HOME
    search = SEARCH + urllib.parse.quote_plus(text)
    if any(character.isspace() for character in text):
        return search
    if WEB_ADDRESS.match(text):
        if not names_a_host(text):
            raise ApiError(400, f"{value!r} is not a web address, such as example.com", None)
        return text
    if OTHER_SCHEME.match(text):
        raise ApiError(400, "only http and https addresses open", None)
    address = f"https://{text}"
    # Anything else that does not read as a host (`weather`, `javascript:alert(1)`) is searched for.
    return address if ("." in text or LOCAL_HOST.match(text)) and names_a_host(address) else search


def names_a_host(address: str) -> bool:
    try:
        parts = urllib.parse.urlsplit(address)
        parts.port      # raises when what follows the host's colon is no port
    except ValueError:
        return False
    return bool(parts.hostname)


async def opened(context: Context, site: str | None, egress: str | None) -> dict:
    """A new browser's view, the box's refusals turned into the API's. PoolFull when none may open now."""
    try:
        return await asyncio.get_running_loop().run_in_executor(context.opens, context.pool.open, site, egress)
    except BoxError as error:
        if error.status == 400:
            # The box refused what was asked: the caller's to change.
            if egress is not None:
                # The proxy when none is set, or a name no proxy has.
                raise ApiError(400, str(error), "stealthbox proxies") from None
            raise ApiError(400, str(error), None) from None
        raise ApiError(502, str(error), "stealthbox status") from None


async def open_browser(request: web.Request) -> web.Response:
    context = context_of(request)
    body = await read_object(request) if request.can_read_body else {}
    site = checked_site(body["site"]) if body.get("site") is not None else None
    egress = checked_egress(body.get("egress"))
    if egress is not None and site is not None:
        raise ApiError(400, "pass egress or site, not both", None)
    try:
        view = await opened(context, site, egress)
    except PoolFull as error:
        raise ApiError(503, str(error), "stealthbox close <your browser's id>") from None
    return reply(with_addresses(context, view), 201)


async def open_owners_browser(request: web.Request) -> web.Response:
    """The owner opens a browser of their own in the console: it starts taken over, at the
    address typed (Google when none was). It stays open until the owner closes it or hands it back."""
    context = context_of(request)
    body = await read_object(request) if request.can_read_body else {}
    address = address_from(body.get("address"))
    egress = checked_egress(body.get("egress"))
    try:
        key = (await opened(context, None, egress))["id"]
    except PoolFull as error:
        raise ApiError(503, str(error), None) from None
    try:
        await asyncio.to_thread(context.pool.take, key)
    except BoxError as error:
        raise ApiError(502, f"the browser opened but the box did not take it over: {error}", None) from None
    try:
        await asyncio.to_thread(context.pool.go, key, address)
    except BoxError as error:
        raise ApiError(502, f"the browser opened but did not go to {address}: {error}", None) from None
    return reply(await asyncio.to_thread(context.pool.view, key), 201)


async def list_proxies(request: web.Request) -> web.Response:
    context = context_of(request)
    try:
        return reply({"proxies": await asyncio.to_thread(context.pool.proxies)})
    except BoxError as error:
        raise ApiError(502, str(error), "stealthbox status") from None


async def list_browsers(request: web.Request) -> web.Response:
    context = context_of(request)
    return reply({"browsers": await asyncio.to_thread(context.pool.views)})


async def get_browser(request: web.Request) -> web.Response:
    context = context_of(request)
    return reply(await asyncio.to_thread(context.pool.view, browser_id(request)))


async def close_browser(request: web.Request) -> web.Response:
    context = context_of(request)
    key = browser_id(request)
    # In the console the owner closes only a browser they have taken over: one its bot is
    # driving is not closed under it by a slip.
    if request[CALLER_KEY].kind == DEVICE and not (await asyncio.to_thread(context.pool.view, key))["held"]:
        raise ApiError(409, "take the browser over before closing it", None)
    try:
        await asyncio.to_thread(context.pool.close_browser, key)
    except BoxError as error:
        raise ApiError(504, str(error), f"stealthbox close {key}") from None
    return reply({"closed": True})


async def take_browser(request: web.Request) -> web.Response:
    context = context_of(request)
    key = browser_id(request)
    try:
        await asyncio.to_thread(context.pool.take, key)
    except BoxError as error:
        raise ApiError(502, f"the box did not take the browser over: {error}", None) from None
    return reply(await asyncio.to_thread(context.pool.view, key))


async def give_browser(request: web.Request) -> web.Response:
    context = context_of(request)
    key = browser_id(request)
    try:
        await asyncio.to_thread(context.pool.give, key)
    except BoxError as error:
        raise ApiError(502, f"the box did not take the browser back: {error}", None) from None
    return reply(await asyncio.to_thread(context.pool.view, key))


async def browser_shot(request: web.Request) -> web.Response:
    context = context_of(request)
    try:
        jpeg = await asyncio.to_thread(context.pool.shot, browser_id(request))
    except SurfaceError as error:
        raise ApiError(502, str(error), None) from None
    return web.Response(body=jpeg, content_type="image/jpeg")
