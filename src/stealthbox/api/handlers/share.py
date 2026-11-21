"""Start and stop the quick tunnel."""

from __future__ import annotations

import asyncio
from urllib.parse import urlsplit

from aiohttp import web

from stealthbox.api.http import context_of, reply
from stealthbox.api.links import PASSWORD


async def start_share(request: web.Request) -> web.Response:
    """The share, and the console's address through it. With no console password yet nobody
    can sign in through it, so it starts all the same and answers a one-time link through it
    where the owner, who is usually away from this computer, chooses one."""
    context = context_of(request)
    address = await context.share.start()
    if context.password.is_set():
        return reply({"url": address, "console_url": f"{address}/console", "password_url": None})
    link = context.links.issue(PASSWORD, None)
    return reply({"url": address, "console_url": None, "password_url": f"{address}/link/{link.code}"})


async def stop_share(request: web.Request) -> web.Response:
    context = context_of(request)
    address = context.share.url
    stopped = await context.share.stop()
    if address is not None:
        # The address will not come back, so the devices signed in through it are of no use.
        await asyncio.to_thread(context.devices.sign_out_host, urlsplit(address).netloc)
    return reply({"stopped": stopped})
