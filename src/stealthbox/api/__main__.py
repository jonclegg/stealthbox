"""`python -m stealthbox.api`: the API with every part it is built from.

`assemble` puts the parts together and takes the seams as arguments (the model, the
surface the agent sees and touches, the box's address), so the tests start the very same
application with a scripted model, the page's own screen and a local box.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from aiohttp import web

from stealthbox.agent.model import OpenRouter
from stealthbox.agent.notebook import Notebook
from stealthbox.agent.types import Model
from stealthbox.api.app import create_app
from stealthbox.api.context import CONTEXT
from stealthbox.api.links import LOGIN
from stealthbox.config import Config
from stealthbox.data import Data
from stealthbox.logins import Logins
from stealthbox.pool.box import Box
from stealthbox.pool.browser import Services, SurfaceFactory, TaskBrowser
from stealthbox.pool.pool import TaskPool, cgroup_memory
from stealthbox.pool.surface import screen_surfaces
from stealthbox.share import Share
from stealthbox.smoke import Smoke
from stealthbox.tasks.store import TaskStore

logger = logging.getLogger("stealthbox.api")


def assemble(config: Config, data: Data, *, model: Model, surfaces: Callable[[Box, Config], SurfaceFactory],
             box_url: str) -> web.Application:
    store = TaskStore(data)
    # Before the app answers anything: a run a restart cut off ends as failed, interrupted.
    for task_id in store.recover():
        logger.info("Task %s was cut off by the restart: its run ends as failed (interrupted)", task_id)
    share = Share(config)
    logins = Logins(data)
    box = Box(box_url, data.api_token, config.box_call_seconds, config.browser_open_seconds,
              config.box_ready_seconds)

    def login_link(site: str) -> str:
        # The app's own one-time links, so the page it opens is the one `POST /v1/links` makes.
        link = application[CONTEXT].links.issue(LOGIN, site)
        return f"{share.base_url()}/link/{link.code}"

    services = Services(config=config, data=data, store=store, box=box, model=model, surfaces=surfaces(box, config),
                        logins=logins, notebook=Notebook(data), login_link=login_link,
                        console_link=share.console_link)
    pool = TaskPool(config, store, box, lambda key, task_id, owner: TaskBrowser(key, task_id, services, owner),
                    cgroup_memory())
    application = create_app(config, data, store, pool, share, logins, Smoke(services, pool))

    async def start_pool(app: web.Application) -> None:
        pool.start()

    async def stop_pool(app: web.Application) -> None:
        # Each browser's cookies go back to the main browser as it closes.
        await asyncio.to_thread(pool.shutdown)

    application.on_startup.append(start_pool)
    application.on_cleanup.insert(0, stop_pool)
    return application


def serve(application: web.Application, config: Config) -> None:
    # No access log: it would write `/link/<code>` paths, and a code is a credential.
    web.run_app(application, host=config.api_host, port=config.api_port, access_log=None, print=None)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s api %(levelname)s %(message)s", datefmt="%H:%M:%S")
    config = Config.from_environment()
    data = Data(config.data_dir)
    serve(assemble(config, data, model=OpenRouter(config, data.model_key), surfaces=screen_surfaces,
                   box_url=config.box_url), config)


if __name__ == "__main__":
    main()
