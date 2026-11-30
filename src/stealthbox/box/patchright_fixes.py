"""Seven fixes to Patchright 1.63.0's driver. The image applies them at build
(`python -m stealthbox.box.patchright_fixes`); a caller that drives the box's browser with
its own Patchright runs this file with that Python, from the installed app:

    python3 ~/.stealthbox2/app/src/stealthbox/box/patchright_fixes.py

It needs only the standard library and finds the Patchright of the Python running it.

1. A page whose main CDP session closes while Patchright sets up request interception
   (a tab closed by a site, by the user, or by the agent's watchdog) rejected a promise
   nothing awaits, and Node ended the whole driver: every later call failed with
   "Connection closed while reading from the driver". A closed main session means the
   page is gone, so it is ignored like a closed child one.

2. Patchright intercepts every request of every page (Fetch.enable on "*") so it can
   inject init scripts into documents, even when no route or init script is set.
   Stealthbox sets neither, and the interception broke some framework pages: a store's
   search results rendered on 2 loads in 5 with it, 5 in 5 without it (and with stock
   Playwright). It is now on only when a route needs it, as in stock Playwright.
   Patchright still never sends Runtime.enable.

3. Patchright auto-attaches to every service worker, and Chrome never stops one a
   debugger is attached to. A page can see that: a worker it messages once keeps running
   past Chrome's 30 s idle timeout (the detector's `service worker kept alive`: 30 s with
   nothing attached, 120 s with Patchright). It also kept every visited site's worker and
   renderer alive, which filled a Linux laptop's memory. Service workers are now left out
   of the browser-level auto-attach, so they are never attached or paused. Stealthbox
   uses no service worker APIs.

4. Patchright turns on focus emulation (Emulation.setFocusEmulationEnabled) for every
   page, so a page put behind another tab stays visible and focused, with no blur and no
   visibilitychange. Two of a site's tabs then both say they have focus, which one window
   never gives (the detector's `two tabs focused`: 15 of 15 messages with Patchright, 0 of
   15 without). Clicking through from Bing opens the site in a new tab, and Bing's tab
   kept saying it was focused. No longer sent.

5. Patchright pins prefers-color-scheme light, reduced motion, contrast and forced colors
   to their defaults on every page (Emulation.setEmulatedMedia), in place of the
   browser's own. No longer sent by default; a page's emulate_media still is.

6. Connected over CDP, Patchright has Chrome save downloads into a folder it makes with
   mkdtemp, mode 700. In the box Chrome runs as its own user and the API's Patchright as
   root, so Chrome could not write there and every download failed. The folder is now
   1733: anyone may create a file in it, only its owner (root) lists it.

7. When the CDP connection closes (the box's control server restarts), the driver failed
   the calls in flight on its root session only. A call on any other session sent just
   before the close, such as a browser CDP session's detach, was never answered or failed,
   and the Python thread that made it waited forever: the pool's worker for a task
   waiting on the person never connected again, and the box closed the browser they were
   signing in in (seen 1 run in 20 to 60 of the stack tests, 2026-11-23). Every session
   now fails its calls in flight when the connection closes, and such a call raises
   Patchright's Error, which the pool takes for a lost connection.

Anything else that drives Stealthbox with its own Patchright should run it too, so every
client behaves the same. Running it again changes nothing. It fails if Patchright's code
no longer matches: the version is pinned in pyproject.toml.
"""

import importlib.metadata
import importlib.util
import pathlib
import sys

PATCHRIGHT_VERSION = "1.63.0"
# The default filter (browser and tab targets left out) with service workers left out too.
AUTO_ATTACH = 'session2.send("Target.setAutoAttach", { autoAttach: true, waitForDebuggerOnStart: true, flatten: true })'
AUTO_ATTACH_WITHOUT_SERVICE_WORKERS = (
    'session2.send("Target.setAutoAttach", { autoAttach: true, waitForDebuggerOnStart: true, flatten: true, '
    'filter: [{ type: "service_worker", exclude: true }, { type: "browser", exclude: true }, '
    '{ type: "tab", exclude: true }, {}] })')
# (old, new, how many times old appears)
PATCHES = [
    ("""            if (info.isMain) return cb(info);
            return cb(info).catch((e) => {""",
     """            return cb(info).catch((e) => {""", 1),
    ("""        this._networkManager.setRequestInterception(true);
        this.initScriptTag""",
     """        this._networkManager.setRequestInterception(this._page.needsRequestInterception());
        this.initScriptTag""", 1),
    # The browser's own session, persistent context or not.
    (AUTO_ATTACH, AUTO_ATTACH_WITHOUT_SERVICE_WORKERS, 2),
    ("""          if (this._isMainFrame() && !this._crPage._browserContext._options.focusControl)
            promises2.push(this._client.send("Emulation.setFocusEmulationEnabled", { enabled: true }));""",
     """          // Stealthbox: no focus emulation; a page behind another tab loses focus, as in Chrome.""", 1),
    ("""          if (!skipDefaultOverrides) promises2.push(this._updateEmulateMedia());""",
     """          // Stealthbox: no default media emulation; the browser's own color scheme and the like.""", 1),
    ("""          artifactsDir = await progress2.race(import_fs27.default.promises.mkdtemp(ARTIFACTS_FOLDER2));
          tempDirectories.push(artifactsDir);""",
     """          artifactsDir = await progress2.race(import_fs27.default.promises.mkdtemp(ARTIFACTS_FOLDER2));
          // Stealthbox: the browser runs as another user and saves downloads here.
          await import_fs27.default.promises.chmod(artifactsDir, 0o1733);
          tempDirectories.push(artifactsDir);""", 1),
    ("""        this.rootSession.dispose();
        Promise.resolve().then(() => this.emit(ConnectionEvents.Disconnected));""",
     """        // Stealthbox: every session fails its calls in flight, not only the root one.
        for (const session of [...this._sessions.values()])
          session.dispose();
        Promise.resolve().then(() => this.emit(ConnectionEvents.Disconnected));""", 1),
]


def _applied(source, old, new, count):
    return old not in source and source.count(new) == count


class PatchrightMissing(Exception):
    """This Python has no Patchright, or not the version the fixes are for."""


def driver_bundle():
    """The driver code of the Patchright this Python imports, found without importing it."""
    spec = importlib.util.find_spec("patchright")
    if spec is None or spec.origin is None:
        raise PatchrightMissing(f"this Python has no Patchright: pip install patchright=={PATCHRIGHT_VERSION}")
    version = importlib.metadata.version("patchright")
    if version != PATCHRIGHT_VERSION:
        raise PatchrightMissing(f"these fixes are for Patchright {PATCHRIGHT_VERSION} and this Python has {version}: "
                                f"pip install patchright=={PATCHRIGHT_VERSION}")
    return pathlib.Path(spec.origin).parent / "driver" / "package" / "lib" / "coreBundle.js"


class PatchrightChanged(Exception):
    """The driver no longer has the code a fix replaces."""


def patched(source):
    """The driver's source with every fix it lacks; how many were applied."""
    applied = 0
    for old, new, count in PATCHES:
        if _applied(source, old, new, count):
            continue
        if source.count(old) != count:
            raise PatchrightChanged(f"Patchright changed; re-check this fix:\n{old}")
        source = source.replace(old, new)
        applied += 1
    return source, applied


def patch(bundle):
    source, applied = patched(bundle.read_text())
    if applied:
        bundle.write_text(source)
    return applied


def main():
    try:
        bundle = driver_bundle()
        count = patch(bundle)
    except (PatchrightMissing, PatchrightChanged) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    # stdout: success is not an error (Windows PowerShell shows anything on stderr as one).
    print(f"{count} of {len(PATCHES)} fixes applied, the rest already there: {bundle}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
