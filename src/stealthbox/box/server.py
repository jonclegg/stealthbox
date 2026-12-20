"""The control server: `python -m stealthbox.box.server`, on port 9222 in the box.

    GET  /                                     every browser's state (API token)
    GET  /ready                                200 once the main browser answers, else 503
    GET  /json/version, /json/list, /json      the main browser's, socket addresses rewritten (API token)
    GET  /devtools/<path>                      the main browser's CDP sockets, frame for frame (API token)
    POST /input {"browser", "target", "actions"}   native input to a page of a session browser,
                                               moved as a hand moves (input.py)
    POST /sessions/<key>/open [{"egress"} | {"site"}]   a session's browser on its own display (API token)
    POST /sessions/<key>/close                 close it and delete its profile copy (API token)
    POST /sessions/<key>/awake {"awake": bool} (API token)
    POST /sessions/<key>/held {"held": bool}   the owner has it in the console (API token)
    GET  /sessions/<key>/json/version|list     a session browser's, as above
    GET  /sessions/<key>/devtools/<path>
    GET  /egress[?site=], POST /egress/report  egress.py (the report with the API token)
    GET  /proxies                 the proxies a bot may name as an egress (egress.py)

The main browser is the home of the saved profile: only Stealthbox itself reaches it, with
the API token, and only the API lists, opens, closes and holds browsers. A bot drives a
session browser of its own by its id: its CDP and /input take no token. Every error is
{"error": "..."} with a fitting status.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from pathlib import Path

import aiohttp
from aiohttp import web

from stealthbox.agent.types import Cursor
from stealthbox.box import cdp, egress as egress_module, geometry, input as native_input, resting
from stealthbox.box.browsers import IMAGE_FONTS, RENDER_NODE, Browser, BrowserError, Browsers, Launcher
from stealthbox.box.egress import Egress, EgressError
from stealthbox.box.proxy_directory import ProxyDirectory
from stealthbox.box.geoip import GeoIP
from stealthbox.box.guards import host_is_loopback, origin_is_allowed
from stealthbox.box.persona import Catalogue, Host
from stealthbox.config import BoxConfig
from stealthbox.data import Data
from stealthbox.memory import cgroup_memory

logger = logging.getLogger("stealthbox.box")

BROWSERS = web.AppKey("browsers", Browsers)
EGRESS = web.AppKey("egress", Egress)
TOKEN_FILE = web.AppKey("token_file", Path)
PAGE_TARGET = r"[A-Fa-f0-9]{8,64}"
MAIN_IS_STEALTHBOXS = "the main browser is Stealthbox's own; open a browser of your own with stealthbox open"


def error(message: str, status: int) -> web.Response:
    return web.json_response({"error": message}, status=status)


@web.middleware
async def guard_and_answer_errors(request: web.Request, handler):
    """Nothing for a name but this computer's, no POST from a web page on another site
    (guards.py), and every refusal as JSON."""
    if not host_is_loopback(request.headers.get("Host")):
        logger.warning("Refused %s %s for Host %r", request.method, request.path, request.headers.get("Host"))
        return error("this server answers only to this computer's name", 403)
    if request.method == "POST" and not origin_is_allowed(request.headers.get("Origin"), request.headers.get("Host")):
        return error("untrusted origin", 403)
    try:
        return await handler(request)
    except (BrowserError, EgressError) as failure:
        return error(str(failure), failure.status)
    except native_input.InputError as failure:
        return error(str(failure), 400)
    except geometry.GeometryError as failure:
        return error(str(failure), 409)


async def json_body(request: web.Request, required: bool) -> dict:
    if not request.can_read_body:
        if required:
            raise native_input.InputError("this route takes a JSON body")
        return {}
    if request.content_type != "application/json":
        raise BrowserError("Content-Type must be application/json", 415)
    try:
        body = await request.json()
    except json.JSONDecodeError as failure:
        raise native_input.InputError(f"the body is not JSON: {failure}") from failure
    if not isinstance(body, dict):
        raise native_input.InputError("the body must be a JSON object")
    return body


def socket_base(request: web.Request, prefix: str) -> str:
    """Where a client reaches the browser's sockets: the loopback name and port it used (the
    guard lets nothing else in), so a client on the host gets the port published there."""
    return f"ws://{request.headers['Host']}/{prefix}devtools/"


async def chrome_json(request: web.Request, browser: Browser, endpoint: str, prefix: str) -> web.Response:
    """Chrome's /json/version or /json/list, its sockets routed through this server.
    prefix is the route in front of /devtools/: "" for the main browser, "sessions/<key>/"."""
    try:
        data = await cdp.fetch_json(browser.port, endpoint)
    except (OSError, asyncio.TimeoutError) as failure:
        logger.error("Chrome on port %d did not answer: %s", browser.port, failure)
        return error("CDP endpoint unreachable", 502)
    return web.json_response(cdp.rewrite_socket_urls(data, socket_base(request, prefix)))


async def handle_root(request: web.Request) -> web.Response:
    refused = refuse_without_token(request)
    if refused is not None:
        return refused
    return web.json_response(request.app[BROWSERS].status())


async def handle_ready(request: web.Request) -> web.Response:
    readiness = await request.app[BROWSERS].ready()
    return web.json_response(readiness, status=200 if readiness["ready"] else 503)


def refuse_without_token(request: web.Request) -> web.Response | None:
    """The main browser and the held flag answer only Stealthbox itself: the API token."""
    if egress_module.has_api_token(request.headers.get("Authorization", ""), request.app[TOKEN_FILE]):
        return None
    return error(MAIN_IS_STEALTHBOXS if request.path.startswith(("/json", "/devtools/"))
                 else "this route takes the box's API token as a bearer token", 403)


async def handle_main_json(request: web.Request) -> web.Response:
    refused = refuse_without_token(request)
    if refused is not None:
        return refused
    if request.query:
        return error(f"the main browser takes no parameters ({', '.join(request.query)}); "
                     "open a session's browser with POST /sessions/<key>/open", 400)
    browser = await request.app[BROWSERS].main()
    return await chrome_json(request, browser, request.match_info.get("endpoint", "list"), "")


async def handle_session_json(request: web.Request) -> web.Response:
    key = request.match_info["key"]
    browser = request.app[BROWSERS].session(key)
    return await chrome_json(request, browser, request.match_info["endpoint"], f"sessions/{key}/")


async def proxy_devtools(request: web.Request, browser: Browser) -> web.WebSocketResponse:
    browsers = request.app[BROWSERS]
    client = web.WebSocketResponse(max_msg_size=0)
    await client.prepare(request)
    browsers.connect(browser)
    try:
        await cdp.proxy_socket(client, f"ws://127.0.0.1:{browser.port}/devtools/{request.match_info['path']}",
                               lambda: resting.wake(browser, browsers.config.input_grace_seconds))
    finally:
        browsers.disconnect(browser)
    return client


def refuse_untrusted_socket(request: web.Request) -> web.Response | None:
    if origin_is_allowed(request.headers.get("Origin"), request.headers.get("Host")):
        return None
    logger.warning("Refused a CDP socket from Origin %r for Host %r", request.headers.get("Origin"),
                   request.headers.get("Host"))
    return web.Response(status=403, text="Forbidden: untrusted WebSocket origin\n")


async def handle_main_devtools(request: web.Request) -> web.StreamResponse:
    refused = refuse_untrusted_socket(request) or refuse_without_token(request)
    if refused is not None:
        return refused
    return await proxy_devtools(request, await request.app[BROWSERS].main())


async def handle_session_devtools(request: web.Request) -> web.StreamResponse:
    refused = refuse_untrusted_socket(request)
    if refused is not None:
        return refused
    return await proxy_devtools(request, request.app[BROWSERS].session(request.match_info["key"]))


async def handle_session_open(request: web.Request) -> web.Response:
    refused = refuse_without_token(request)
    if refused is not None:
        return refused
    key = request.match_info["key"]
    body = await json_body(request, required=False)
    egress = await request.app[EGRESS].requested(body.get("egress"), body.get("site"))
    browser = await request.app[BROWSERS].open_session(key, egress)
    return web.json_response({"session": key, "display": browser.display.name,
                              "rfb_socket": str(browser.display.rfb_socket), "opened": browser.opened,
                              "egress": browser.egress, "exit_ip": browser.exit_ip, "timezone": browser.timezone})


async def handle_session_close(request: web.Request) -> web.Response:
    refused = refuse_without_token(request)
    if refused is not None:
        return refused
    key = request.match_info["key"]
    return web.json_response({"session": key, "terminated": await request.app[BROWSERS].close(key)})


async def handle_awake(request: web.Request) -> web.Response:
    """Hold a session browser awake, or let it rest again. The API holds one while it works
    in it or someone watches it; let go, it rests after rest_seconds unused."""
    refused = refuse_without_token(request)
    if refused is not None:
        return refused
    if request.content_type != "application/json":
        return error("Content-Type must be application/json", 415)
    awake = (await json_body(request, required=True)).get("awake")
    if not isinstance(awake, bool):
        return error("awake must be true or false", 400)
    browser = request.app[BROWSERS].session(request.match_info["key"])
    browser.kept_awake = awake
    # Let go, it rests rest_seconds from now, as after any other use.
    await resting.wake(browser, request.app[BROWSERS].config.input_grace_seconds)
    return web.json_response({"awake": awake})


async def handle_held(request: web.Request) -> web.Response:
    """The owner takes a session browser over in the console, or hands it back: while held,
    input from outside is refused. Only the API sets it."""
    refused = refuse_without_token(request)
    if refused is not None:
        return refused
    held = (await json_body(request, required=True)).get("held")
    if not isinstance(held, bool):
        return error("held must be true or false", 400)
    request.app[BROWSERS].session(request.match_info["key"]).held = held
    return web.json_response({"held": held})


async def handle_input(request: web.Request) -> web.Response:
    if request.content_type != "application/json":
        return error("Content-Type must be application/json", 415)
    body = await json_body(request, required=True)
    key = body.get("browser")
    if not isinstance(key, str):
        return error("browser is required: the id of your browser (stealthbox open), whose page the input is for",
                     400)
    target = body.get("target")
    if not isinstance(target, str) or not re.fullmatch(PAGE_TARGET, target):
        return error("target must be a page target id", 400)
    actions = native_input.check_actions(body.get("actions"))
    # The browser that has the page, and so the display its input goes to.
    browser = await request.app[BROWSERS].page_of(key, target)
    if browser.held:
        return error(f"the owner has this browser in the console; wait until GET /v1/browsers/{key} says held "
                     "false", 409)
    # A frozen page would take the input without drawing it.
    try:
        await resting.wake(browser, request.app[BROWSERS].config.input_grace_seconds)
        async with cdp.session(cdp.page_url(browser.port, target)) as session:
            await session.send("Page.bringToFront")
            window = await session.send("Browser.getWindowForTarget")
            metrics = await session.send("Page.getLayoutMetrics")
            page = await cdp.isolated_page_values(session)
        viewport = geometry.viewport(window["bounds"], metrics, page["innerWidth"])
        config = request.app[BROWSERS].config
        limits = native_input.Limits(page["innerWidth"], page["innerHeight"], config.input_margin_pixels,
                                     config.input_hold_max_ms, config.input_seconds, config.input_wheel_clicks_max,
                                     config.input_path_points_max, config.input_text_characters_max)
        native_input.check_limits(actions, limits)
        # A reach starts where the pointer really is, as the hand's last one left it.
        start = Cursor(*await native_input.pointer(viewport.origin, viewport.zoom, browser.display.name))
        view = (page["innerWidth"], page["innerHeight"])
        steps = [step for action in native_input.by_hand(actions, start, page["platform"], view)
                 for step in native_input.xdotool_steps(action, viewport.origin, viewport.zoom)]
        native_input.check_duration(steps, limits)
        await native_input.run_script(steps, browser.display.name, config.input_seconds + config.input_grace_seconds)
        cursor = await native_input.pointer(viewport.origin, viewport.zoom, browser.display.name)
    except (cdp.CdpError, aiohttp.ClientError, OSError, asyncio.TimeoutError, RuntimeError) as failure:
        if not browser.running or request.app[BROWSERS].browsers.get(key) is not browser:
            raise BrowserError(f"browser {key} closed during input", 404) from failure
        raise BrowserError(f"input to browser {key} failed: {failure}", 502) from failure
    return web.json_response({"ok": True, "origin": list(viewport.origin), "zoom": viewport.zoom,
                              "actions": len(actions), "cursor": cursor})


async def handle_egress(request: web.Request) -> web.Response:
    return web.json_response(await request.app[EGRESS].describe(request.query.get("site")))


async def handle_proxies(request: web.Request) -> web.Response:
    return web.json_response({"proxies": await request.app[EGRESS].proxies()})


async def handle_egress_report(request: web.Request) -> web.Response:
    """What a page on an egress showed. Moves the site when the evidence settles it, and
    then drops the protection vendor's cookies for it from the main browser, so the
    site judges it afresh on its new egress. Only with the box's API token."""
    if not egress_module.has_api_token(request.headers.get("Authorization", ""), request.app[TOKEN_FILE]):
        return error("the egress report takes the box's API token as a bearer token", 401)
    body = await json_body(request, required=True)
    verdict, result = await request.app[EGRESS].record(body)
    dropped = None
    if result["drop_cookies"]:
        main = request.app[BROWSERS].running("main")
        if main is not None:
            dropped = await egress_module.drop_cookies(main.port, result["site"], result["drop_cookies"])
        logger.info("Egress for %s moved to %s (%s); vendor cookies dropped: %s",
                    result["site"], result["egress"], result["reason"], dropped)
    return web.json_response({"verdict": verdict, **result, "cookies_dropped": dropped})


def make_app(browsers: Browsers, egress: Egress, token_file: Path) -> web.Application:
    app = web.Application(middlewares=[guard_and_answer_errors])
    app[BROWSERS] = browsers
    app[EGRESS] = egress
    app[TOKEN_FILE] = token_file
    app.router.add_get("/", handle_root)
    app.router.add_get("/ready", handle_ready)
    for path in ("/json", "/json/"):
        app.router.add_get(path, handle_main_json)
    for path in ("/json/{endpoint:version|list}", "/json/{endpoint:version|list}/"):
        app.router.add_get(path, handle_main_json)
    app.router.add_get("/devtools/{path:.+}", handle_main_devtools)
    app.router.add_post("/input", handle_input)
    app.router.add_post("/sessions/{key}/open", handle_session_open)
    app.router.add_post("/sessions/{key}/close", handle_session_close)
    app.router.add_post("/sessions/{key}/awake", handle_awake)
    app.router.add_post("/sessions/{key}/held", handle_held)
    for path in ("/sessions/{key}/json/{endpoint:version|list}", "/sessions/{key}/json/{endpoint:version|list}/"):
        app.router.add_get(path, handle_session_json)
    app.router.add_get("/sessions/{key}/devtools/{path:.+}", handle_session_devtools)
    app.router.add_get("/egress", handle_egress)
    app.router.add_post("/egress/report", handle_egress_report)
    app.router.add_get("/proxies", handle_proxies)
    app.cleanup_ctx.append(run_browsers)
    return app


async def run_browsers(app: web.Application):
    """Take up what an earlier control server left running, start the main browser
    (not waiting for a first client), and watch them; close them all on the way out."""
    browsers = app[BROWSERS]
    await browsers.launcher.start()
    await browsers.adopt()
    watchers = [asyncio.create_task(browsers.keep_up(), name="keep-up"),
                asyncio.create_task(browsers.watch_for_hangs(), name="hang-watch")]
    if browsers.config.rest_seconds > 0:
        watchers.append(asyncio.create_task(resting.rest_idle(browsers), name="rest"))
    yield
    for watcher in watchers:
        watcher.cancel()
    for watcher in watchers:
        with contextlib.suppress(asyncio.CancelledError):
            await watcher
    await browsers.shutdown()


def build(config: BoxConfig) -> web.Application:
    geoip = GeoIP(config.cache_dir, config.geoip_timeout_seconds, config.geoip_refresh_seconds,
                  config.geoip_request_seconds, config.geoip_download_seconds)
    directory = ProxyDirectory(config.proxy_directory) if config.proxy_directory else None
    egress = Egress(config.egress_table_path, config.proxy, geoip.exit_ip, config.default_egress, directory)
    host = Host.detect(RENDER_NODE, IMAGE_FONTS)
    launcher = Launcher(config, geoip, egress, host, Catalogue.load())
    return make_app(Browsers(config, launcher, egress, cgroup_memory()), egress, Data(config.data_dir).api_token)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s box %(levelname)s %(message)s", datefmt="%H:%M:%S")
    config = BoxConfig.from_environment()
    web.run_app(build(config), host="0.0.0.0", port=config.port, print=None,
                shutdown_timeout=config.browser_close_seconds)


if __name__ == "__main__":
    main()
