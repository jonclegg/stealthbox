"""Saved logins: which sites have one, and forgetting one. Never a password."""

from __future__ import annotations

from aiohttp import web

from stealthbox.api.http import ApiError, context_of, reply


async def list_logins(request: web.Request) -> web.Response:
    return reply({"logins": context_of(request).logins.list()})


async def forget_login(request: web.Request) -> web.Response:
    site = request.match_info["site"]
    if not context_of(request).logins.forget(site):
        raise ApiError(404, f"no login is saved for {site}", "GET /v1/logins lists them")
    return reply({"site": site, "forgotten": True})
