"""The smoke test: visit sites and report. The work is the Smoke's; this is its door."""

from __future__ import annotations

from aiohttp import web

from stealthbox.api.http import ApiError, context_of, read_object, reply, site_of

MOST_SITES = 20


async def start_smoke(request: web.Request) -> web.Response:
    body = await read_object(request) if request.can_read_body else {}
    sites = body.get("sites", [])
    if not isinstance(sites, list) or len(sites) > MOST_SITES:
        raise ApiError(400, f'"sites" is a list of at most {MOST_SITES} sites', None)
    smoke_id = context_of(request).smoke.start([site_of(site) for site in sites])
    return reply({"id": smoke_id}, 202)


async def get_smoke(request: web.Request) -> web.Response:
    smoke_id = request.match_info["id"]
    report = context_of(request).smoke.get(smoke_id)
    if report is None:
        raise ApiError(404, f"no smoke test {smoke_id}", "POST /v1/smoke starts one")
    return reply({"id": smoke_id, "report": report})
