"""The smoke test: visit sites and report. The work is the Smoke's; this is its door."""

from __future__ import annotations

from pathlib import PurePosixPath

from aiohttp import web

from stealthbox.api.http import ApiError, context_of, read_object, reply, checked_site



async def start_smoke(request: web.Request) -> web.Response:
    body = await read_object(request) if request.can_read_body else {}
    sites = body.get("sites", [])
    most = context_of(request).config.smoke_most_sites
    if not isinstance(sites, list) or len(sites) > most:
        raise ApiError(400, f'"sites" is a list of at most {most} sites', None)
    smoke_id = context_of(request).smoke.start([checked_site(site) for site in sites])
    return reply({"id": smoke_id}, 202)


async def get_smoke(request: web.Request) -> web.Response:
    context = context_of(request)
    smoke_id = request.match_info["id"]
    smoke = context.smoke.get(smoke_id)
    if smoke is None:
        raise ApiError(404, f"no smoke test {smoke_id}", "stealthbox smoke <site>")
    # A screenshot's path on the caller's computer, where it can be opened (the smoke test
    # handed it to the data folder's owner when it wrote it).
    results = [{**result,
                "screenshot": result["screenshot"] and context.on_host(PurePosixPath(result["screenshot"]))}
               for result in smoke["results"]]
    return reply({"id": smoke_id, "state": smoke["state"], "results": results})
