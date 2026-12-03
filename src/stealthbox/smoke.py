"""`stealthbox smoke`: show the install works by reaching a few sites.

The sites are the caller's, or with none named, the ones the bot-check module lists. Each
is entered at its front page, as a person typing its address would; a bot check on it is
worked by the agent (when the model key is set); and the page it lands on is screenshotted
into <data>/smoke/<id>/. It runs in a browser of its own, so it never shares a page or a
screen with a bot's browser.
"""

from __future__ import annotations

import dataclasses
import logging
import random
import secrets
import threading
from pathlib import PurePosixPath

import stealthbox_botcheck as botcheck
from patchright.sync_api import Error as PlaywrightError

from stealthbox.agent.loop import Job, first_line
from stealthbox.agent.page import scan
from stealthbox.agent.types import Controls, SurfaceError
from stealthbox.pool.box import BoxError
from stealthbox.pool.browser import Services, BoxBrowser
from stealthbox.pool.pool import TaskPool
from stealthbox.tasks.log import CALLER

logger = logging.getLogger("stealthbox.smoke")

CHALLENGE_MESSAGE = ("A bot check is blocking this page. Work it so the real page loads, then reply done. "
                     "Do not navigate anywhere else.")


def smoke_key(smoke_id: str) -> str:
    """The box's key for a smoke test's browser: never a bot's browser's (b_ and 22 letters
    and digits)."""
    return f"s_smoke.{smoke_id}"


class Smoke:
    def __init__(self, services: Services, pool: TaskPool):
        self.services = services
        self.pool = pool
        self.lock = threading.Lock()
        self.runs: dict[str, dict] = {}

    def start(self, sites: list[str]) -> str:
        smoke_id = secrets.token_hex(8)
        sites = list(sites) or botcheck.smoke_sites()
        with self.lock:
            self.runs[smoke_id] = {"state": "running", "results": []}
        self.pool.borrow(smoke_key(smoke_id), lambda browser: self._visit_all(smoke_id, sites, browser),
                         lambda why: self._unopened(smoke_id, sites, why))
        return smoke_id

    def get(self, smoke_id: str) -> dict | None:
        with self.lock:
            run = self.runs.get(smoke_id)
            return None if run is None else {"state": run["state"], "results": list(run["results"])}

    def _unopened(self, smoke_id: str, sites: list[str], why: str) -> None:
        """Its browser did not open: every site's result says so, and the test is done."""
        with self.lock:
            self.runs[smoke_id]["results"] = [
                {"site": site, "reached": False, "screenshot": None,
                 "error": f"the browser could not be opened: {why}"} for site in sites]
            self.runs[smoke_id]["state"] = "done"

    def _visit_all(self, smoke_id: str, sites: list[str], browser: BoxBrowser) -> None:
        """The chore, on the browser's worker: whatever goes wrong at a site is that site's
        result, so it never ends the worker, which would take the API down with it."""
        try:
            for site in sites:
                try:
                    result = self._visit(smoke_id, site, browser)
                except Exception:
                    logger.exception("Smoke test %s: visiting %s failed inside Stealthbox", smoke_id, site)
                    result = {"site": site, "reached": False, "screenshot": None,
                              "error": "Stealthbox hit an internal error on this site; its log has the details"}
                with self.lock:
                    self.runs[smoke_id]["results"].append(result)
        finally:
            with self.lock:
                self.runs[smoke_id]["state"] = "done"

    def _visit(self, smoke_id: str, site: str, browser: BoxBrowser) -> dict:
        """One site's result; a failure is a result, never an exception."""
        services = self.services
        config = services.config
        folder = services.data.folder("smoke", smoke_id)
        result = {"site": site, "reached": False, "screenshot": None, "error": None}
        try:
            context = browser.connect()
        except (BoxError, PlaywrightError) as error:
            result["error"] = f"the browser could not be opened: {first_line(error)}"
            return result
        before = set(context.pages)
        try:
            page = context.new_page()
            browser.use(page)
            page.bring_to_front()
            page.goto(f"https://{site}/", wait_until="domcontentloaded", timeout=config.load_seconds * 1000)
            page.wait_for_timeout(random.uniform(*config.smoke_settle_seconds) * config.pause_scale * 1000)
            blocks = scan(page, config).blocks
            if blocks and services.data.model_key.exists():
                job = Job(task_id=f"smoke-{smoke_id}", message=CHALLENGE_MESSAGE, sender=CALLER, message_seq=0,
                          conversation=[], remembered=[], page=page, watcher=browser.watcher,
                          surface=browser.surface, model=services.model,
                          config=dataclasses.replace(config, step_cap=config.smoke_check_steps),
                          controls=Controls(), folder=services.data.folder("smoke", smoke_id, "work", site),
                          notebook=services.notebook,
                          close_tab=browser.close_tab, on_step=lambda step: None)
                browser.work_message(job)
                blocks = scan(browser.surface.page, config).blocks
            if blocks:
                result["error"] = f"a bot check is still up ({', '.join(blocks)})" + (
                    "" if services.data.model_key.exists() else
                    "; with an OpenRouter key added (console Settings, Model key) Stealthbox's agent works it")
            result["reached"] = not blocks
        except (PlaywrightError, SurfaceError, BoxError) as error:
            result["error"] = first_line(error)
        try:
            shot = browser.surface.screenshot()
            path = folder / f"{site}.jpg"
            path.write_bytes(shot.jpeg)
            result["screenshot"] = str(path.relative_to(services.data.root))
            refused = services.data.hand_to_owner(PurePosixPath(result["screenshot"]))
            if refused is not None:
                logger.warning("Smoke test %s: the screenshot of %s could not be handed to the data folder's owner: %s",
                               smoke_id, site, refused)
                result["error"] = result["error"] or f"the screenshot could not be handed to the owner: {refused}"
        except SurfaceError as error:
            result["error"] = result["error"] or f"no screenshot: {first_line(error)}"
        # Every tab this visit opened, not just its own: the agent may move to another while it
        # works a check. Left open, they piled up until the browser ran out of memory.
        for opened in set(context.pages) - before:
            try:
                opened.close()
            except PlaywrightError:
                pass  # closed already
        return result
