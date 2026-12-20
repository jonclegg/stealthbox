"""The HTTP application. Every route is one row of ROUTES: its method, path, who may call
it and its handler. The check of who is made once, in `guard`, from that row; handlers
never look at credentials."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from aiohttp import web

from stealthbox.api.auth import ApiToken, ConsolePassword, Devices, SignInRefused, origin_allowed
from stealthbox.api.context import CONTEXT, Context
from stealthbox.api.handlers import browsers, console, smoke, status, tasks, viewer
from stealthbox.api.handlers import links as link_handlers
from stealthbox.api.handlers import share as share_handlers
from stealthbox.api.http import ANYONE, CALLER_KEY, DEVICE, LINK, TOKEN, ApiError, Caller, LinkGone, failure
from stealthbox.api.links import KEY, Links
from stealthbox.api.openrouter import check_key
from stealthbox.api.pages import page
from stealthbox.api.protocols import Smoke
from stealthbox.config import Config
from stealthbox.data import Data
from stealthbox.pool.types import NoSuchBrowser, Pool
from stealthbox.share import Share, ShareFailed
from stealthbox.tasks.store import NoSuchTask, Refused, TaskStore

logger = logging.getLogger("stealthbox.api")

# Who may call a route.
NONE, BY_TOKEN, BY_DEVICE, BY_CODE = "none", "token", "device", "code"
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    who: str
    handler: Handler


ROUTES = (
    Route("GET", "/v1/health", NONE, status.health),
    Route("GET", "/v1/status", BY_DEVICE, status.status),
    Route("PUT", "/v1/tasks/{id}", BY_DEVICE, tasks.create_task),
    Route("POST", "/v1/tasks/{id}/messages", BY_DEVICE, tasks.send_message),
    Route("GET", "/v1/tasks/{id}", BY_DEVICE, tasks.get_task),
    Route("GET", "/v1/tasks", BY_DEVICE, tasks.list_tasks),
    Route("GET", "/v1/tasks/{id}/steps", BY_DEVICE, tasks.get_steps),
    Route("GET", "/v1/tasks/{id}/shots/{name}", BY_DEVICE, tasks.get_shot),
    Route("GET", "/v1/tasks/{id}/files/{path:.+}", BY_DEVICE, tasks.get_file),
    Route("POST", "/v1/tasks/{id}/stop", BY_DEVICE, tasks.stop_task),
    Route("POST", "/v1/tasks/{id}/pause", BY_DEVICE, tasks.pause_task),
    Route("POST", "/v1/tasks/{id}/resume", BY_DEVICE, tasks.resume_task),
    Route("POST", "/v1/tasks/{id}/close", BY_DEVICE, tasks.close_task),
    Route("GET", "/v1/changes", BY_DEVICE, tasks.get_changes),
    Route("POST", "/v1/browsers", BY_TOKEN, browsers.open_browser),
    Route("POST", "/v1/console/browsers", BY_DEVICE, browsers.open_owners_browser),
    Route("GET", "/v1/proxies", BY_DEVICE, browsers.list_proxies),
    Route("GET", "/v1/browsers", BY_DEVICE, browsers.list_browsers),
    Route("GET", "/v1/browsers/{id}", BY_DEVICE, browsers.get_browser),
    Route("POST", "/v1/browsers/{id}/close", BY_DEVICE, browsers.close_browser),
    Route("POST", "/v1/browsers/{id}/take", BY_DEVICE, browsers.take_browser),
    Route("POST", "/v1/browsers/{id}/give", BY_DEVICE, browsers.give_browser),
    Route("GET", "/v1/browsers/{id}/shot", BY_DEVICE, browsers.browser_shot),
    Route("GET", "/viewer/{id}", BY_DEVICE, viewer.view_browser),
    Route("POST", "/v1/links", BY_TOKEN, link_handlers.make_link),
    Route("GET", "/link/{code}", BY_CODE, link_handlers.show_link),
    Route("POST", "/link/{code}", BY_CODE, link_handlers.submit_link),
    Route("POST", "/v1/share", BY_TOKEN, share_handlers.start_share),
    Route("DELETE", "/v1/share", BY_TOKEN, share_handlers.stop_share),
    Route("POST", "/v1/smoke", BY_TOKEN, smoke.start_smoke),
    Route("GET", "/v1/smoke/{id}", BY_TOKEN, smoke.get_smoke),
    Route("GET", "/console", NONE, console.console_page),
    Route("POST", "/console/sign-in", NONE, console.sign_in),
    Route("POST", "/console/sign-out", NONE, console.sign_out),
    Route("GET", "/console/{path:.+}", NONE, console.static_file),
    Route("GET", "/v1/devices", BY_DEVICE, console.list_devices),
    Route("POST", "/v1/devices/sign-out-all", BY_DEVICE, console.sign_out_all_devices),
    Route("POST", "/v1/devices/{id}/sign-out", BY_DEVICE, console.sign_out_device),
    Route("POST", "/v1/password", BY_DEVICE, console.change_password),
    Route("POST", "/v1/key", BY_DEVICE, console.save_key),
    Route("GET", "/agents.md", NONE, status.agents_document),
)


def authorise(request: web.Request, context: Context, who: str) -> Caller:
    """Who is calling, or the refusal. The one place a credential is looked at."""
    if request.method not in SAFE_METHODS or request.headers.get("Upgrade", "").lower() == "websocket":
        if not origin_allowed(request.headers.get("Host"), request.headers.get("Origin"), context.config.public_url):
            raise ApiError(403, "this request came from another website", None)
    if who == NONE:
        return Caller(ANYONE)
    if who == BY_CODE:
        link = context.links.peek(request.match_info["code"])
        if link is None:
            raise LinkGone
        if link.kind == KEY and not context.may_open_key_page(request.headers.get("Host")):
            raise ApiError(403, "the key page opens only on this computer, or through the link's own address", None)
        return Caller(LINK, link=link)
    authorization = request.headers.get("Authorization")
    if context.token.accepts(authorization):
        return Caller(TOKEN)
    # A token that was sent and is wrong is refused as such, even where a device would pass:
    # a client with a stale token must hear that, not be let in or told it is the console.
    if authorization is not None:
        raise ApiError(401, "missing or wrong API token", None)
    device = context.device_of(request)
    if who == BY_DEVICE:
        if device is None:
            raise ApiError(401, "not signed in", None)
        return Caller(DEVICE, device=device)
    if device is not None:
        raise ApiError(403, "this needs the API token; the console cannot do it", None)
    raise ApiError(401, "missing or wrong API token", None)


def guard(route: Route, context: Context) -> Handler:
    async def guarded(request: web.Request) -> web.StreamResponse:
        request[CALLER_KEY] = authorise(request, context, route.who)
        return await route.handler(request)
    return guarded


@web.middleware
async def errors(request: web.Request, handler: Handler) -> web.StreamResponse:
    """Every failure leaves as JSON: what failed and what to do. Nothing else, nothing secret."""
    try:
        return await handler(request)
    except ApiError as error:
        return failure(error.status, error.error, error.next_step)
    except NoSuchTask as error:
        return failure(404, f"no task {error}", "stealthbox tasks")
    except NoSuchBrowser as error:
        return failure(404, f"no browser {error} is open", "stealthbox browsers")
    except Refused as error:
        return failure(409, str(error), None)
    except ShareFailed as error:
        return failure(502, str(error), error.next_step)
    except SignInRefused as error:
        return failure(429 if error.locked else 403, str(error), None)
    except LinkGone:
        minutes = int(request.app[CONTEXT].config.link_seconds // 60)
        return web.Response(status=410, text=page("This link has expired", "expired", minutes=minutes),
                            content_type="text/html")
    except web.HTTPException as error:
        return failure(error.status, error.reason, None)
    except asyncio.CancelledError:
        raise
    except Exception:
        # Only the route's pattern is logged: a path can hold a one-time code.
        resource = request.match_info.route.resource
        logger.exception("unhandled error in %s %s", request.method, resource.canonical if resource else "(no route)")
        return failure(500, "something went wrong inside Stealthbox", None)


@web.middleware
async def headers(request: web.Request, handler: Handler) -> web.StreamResponse:
    response = await handler(request)
    # The share goes through Cloudflare's CDN: nothing private may be cached there.
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
    response.headers["X-Content-Type-Options"] = "nosniff"
    # `same-origin`, not `no-referrer`: with none, a form posts `Origin: null`, which is refused.
    response.headers["Referrer-Policy"] = "same-origin"
    return response


def create_app(config: Config, data: Data, store: TaskStore, pool: Pool, share: Share, smoke: Smoke,
               *, validate_key: Callable[[str, float], None] = check_key,
               clock: Callable[[], float] = time.time) -> web.Application:
    context = Context(
        config=config, data=data, store=store, pool=pool, share=share, smoke=smoke,
        token=ApiToken(data), password=ConsolePassword(data, config, clock), devices=Devices(data, config, clock),
        links=Links(config.link_seconds, clock), validate_key=validate_key, clock=clock,
        waiters=ThreadPoolExecutor(max_workers=config.waiting_threads, thread_name_prefix="waiting"),
        opens=ThreadPoolExecutor(max_workers=config.opening_threads, thread_name_prefix="opening"))
    app = web.Application(middlewares=[headers, errors])
    app[CONTEXT] = context
    for route in ROUTES:
        app.router.add_route(route.method, route.path, guard(route, context))
    app.on_cleanup.append(close)
    return app


async def close(app: web.Application) -> None:
    context = app[CONTEXT]
    await context.share.stop()
    context.waiters.shutdown(wait=False, cancel_futures=True)
    context.opens.shutdown(wait=False, cancel_futures=True)
