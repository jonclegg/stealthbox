"""Health, status and the document for bots."""

from __future__ import annotations

import asyncio

from aiohttp import web

from stealthbox import VERSION
from stealthbox.api.http import ApiError, context_of, reply


async def health(request: web.Request) -> web.Response:
    return reply({"ok": True})


async def status(request: web.Request) -> web.Response:
    context = context_of(request)
    # The pool asks the box whether it is ready, which can take seconds: off the event loop.
    browser = await asyncio.to_thread(context.pool.status)
    return reply({"ready": browser["ready"], "browser": browser,
                  "model_key_set": context.data.model_key.exists(),
                  "console_password_set": context.password.is_set(),
                  "share_url": context.share.url, "console_url": f"{context.share.base_url()}/console",
                  "version": VERSION})


async def agents_document(request: web.Request) -> web.Response:
    path = context_of(request).agents_document
    if not path.is_file():
        raise ApiError(404, "this install has no AGENTS.md", "Read the project's README instead")
    text = await asyncio.to_thread(path.read_text)
    return web.Response(text=text, content_type="text/markdown")
