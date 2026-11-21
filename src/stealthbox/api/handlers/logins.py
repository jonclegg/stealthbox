"""Saved logins: which sites have one, and forgetting one. Never a password."""

from __future__ import annotations

import asyncio

from aiohttp import web

from stealthbox.api.http import ApiError, context_of, reply


async def list_logins(request: web.Request) -> web.Response:
    # Read and decrypted off the event loop, as every disk access in a handler is.
    return reply({"logins": await asyncio.to_thread(context_of(request).logins.list)})


async def forget_login(request: web.Request) -> web.Response:
    site = request.match_info["site"]
    if not await asyncio.to_thread(context_of(request).logins.forget, site):
        raise ApiError(404, f"no login is saved for {site}", "stealthbox logins")
    return reply({"site": site, "forgotten": True})
