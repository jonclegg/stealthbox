"""Resting: a browser no client has used for rest_seconds has the tab in front of each of
its windows frozen (Page.setWebLifecycleState), so its page stops running and drawing,
and the display keeps showing its last frame. Its pages then read `hidden`, as a
minimized Chrome's do.

Chrome renders every window's front tab (X tells it nothing is covered), in software at
the macOS persona's 2x scale: on a Linux laptop, browsers left on listings pages took
two cores with nothing running. One showing CarGurus took 1.08 cores, and 0.03 frozen.
Tabs behind it are hidden and throttled already.

When container RAM is tight (above `rest_ram_pressure` or `rest_psi_pressure`), idle
browsers freeze after `rest_under_pressure_seconds` instead of waiting `rest_seconds`,
so Linux can page their cold memory cleanly into swap without thrashing.

A browser rests unless the API holds it awake (it works in it, or someone watches it)
or someone is connected to its RFB server. A command that uses it wakes it first.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable

import aiohttp

from stealthbox.box import cdp, input as native_input
from stealthbox.box.browsers import Browser, Browsers, watched_screens
from stealthbox.memory import MemoryReading, cgroup_memory

logger = logging.getLogger("stealthbox.box")


async def wake(browser: Browser, xdotool_seconds: float) -> None:
    """A client uses the browser: note it, and unfreeze its tabs if it is resting.
    xdotool_seconds bounds restoring its windows (BoxConfig.input_grace_seconds)."""
    browser.last_active = time.monotonic()
    # Resting right now: wait for it, then undo it, so no command reaches a page as it freezes.
    if not browser.frozen and not browser.rest_lock.locked():
        return
    async with browser.rest_lock:
        if not browser.frozen:
            return
        targets, browser.frozen = browser.frozen, []
        await cdp.set_lifecycle_state(browser.port, targets, "active")
        await show_windows(browser, xdotool_seconds)
    logger.info("Woke browser %s (%d tabs)", browser.key, len(targets))


async def show_windows(browser: Browser, xdotool_seconds: float) -> None:
    """Minimize a browser's windows and restore them, the active one last. A page made
    active again after freezing still reads itself hidden, and is not drawn, until its
    window's visibility changes. Restoring through the window manager keeps a maximized
    window maximized."""
    display = browser.display.name
    try:
        windows = (await native_input.run_xdotool(["search", "--onlyvisible", "--pid", str(browser.process.pid)],
                                                  display)).split()
    except RuntimeError:
        return  # no window: xdotool finds none and fails
    try:
        active = (await native_input.run_xdotool(["getactivewindow"], display)).strip()
    except RuntimeError:
        active = None
    order = [window for window in windows if window != active] + [window for window in windows if window == active]
    steps = [(0.0, ["windowminimize", window]) for window in windows] + [(0.3, [])]
    steps += [(0.0, ["windowactivate", window]) for window in order]
    try:
        await native_input.run_script(steps, display, xdotool_seconds)
    except RuntimeError as error:
        # A window closed meanwhile; the rest were restored up to it.
        logger.warning("Restoring browser %s's windows: %s", browser.key, error)


def effective_rest_seconds(browsers: Browsers, reading: MemoryReading | None) -> float:
    """How long a browser stays idle before freezing: shorter when RAM is tight so Linux
    can swap out cold browsers gracefully instead of thrashing."""
    config = browsers.config
    if reading is None:
        return config.rest_seconds
    under_pressure = (reading.ram > config.rest_ram_pressure
                      or reading.psi_some_10 > config.rest_psi_pressure)
    if under_pressure:
        return min(config.rest_seconds, config.rest_under_pressure_seconds)
    return config.rest_seconds


async def rest_idle_browsers(browsers: Browsers,
                             memory: Callable[[], MemoryReading] | None = None) -> None:
    """One pass: rest each browser unused for rest_seconds, and wake one someone watches."""
    watched = await asyncio.to_thread(watched_screens)
    reading = memory() if memory is not None else None
    rest_seconds = effective_rest_seconds(browsers, reading)
    for browser in list(browsers.browsers.values()):
        if not browser.running:
            continue
        if str(browser.display.rfb_socket) in watched:
            await wake(browser, browsers.config.input_grace_seconds)
            continue
        if browser.frozen or browser.kept_awake or time.monotonic() - browser.last_active < rest_seconds:
            continue
        async with browser.rest_lock:
            # Used while this pass waited for the lock.
            if time.monotonic() - browser.last_active < rest_seconds or browser.kept_awake:
                continue
            try:
                browser.frozen = await cdp.freeze_front_tabs(browser.port)
            except (OSError, cdp.CdpError, asyncio.TimeoutError, aiohttp.ClientError, KeyError) as error:
                # Closing, starting or hung (the hang watch deals with that): the next pass tries again.
                logger.warning("Could not rest browser %s: %s", browser.key, error)
                continue
        logger.info("Browser %s rests: froze %d tabs", browser.key, len(browser.frozen))


async def rest_idle(browsers: Browsers,
                    memory: Callable[[], MemoryReading] | None = None) -> None:
    reader = memory if memory is not None else cgroup_memory()
    while True:
        await asyncio.sleep(browsers.config.rest_check_seconds)
        await rest_idle_browsers(browsers, reader)
