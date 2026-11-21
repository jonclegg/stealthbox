"""Start and stop the quick tunnel."""

from __future__ import annotations

from urllib.parse import urlsplit

from aiohttp import web

from stealthbox.api.http import ApiError, context_of, reply


async def start_share(request: web.Request) -> web.Response:
    context = context_of(request)
    # The link would open the console to anyone who finds it, so it waits for a password.
    if not context.password.is_set():
        raise ApiError(412, "the console has no password yet", "stealthbox password")
    address = await context.share.start()
    return reply({"url": address, "console_url": f"{address}/console"})


async def stop_share(request: web.Request) -> web.Response:
    context = context_of(request)
    address = context.share.url
    stopped = await context.share.stop()
    if address is not None:
        # The address will not come back, so the devices signed in through it are of no use.
        context.devices.sign_out_host(urlsplit(address).netloc)
    return reply({"stopped": stopped})
