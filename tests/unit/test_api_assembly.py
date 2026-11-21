"""`python -m stealthbox.api`'s assembly, started as the product starts it, with a box that is
not there: the restart is honest before anything answers, the parts are the product's, a
task whose browser cannot be opened says so, and a clean stop stops the pool."""

from __future__ import annotations

import asyncio

from aiohttp.test_utils import TestClient, TestServer

from stealthbox.api.__main__ import assemble
from stealthbox.api.context import CONTEXT
from stealthbox.config import Config
from stealthbox.data import Data, write_private
from stealthbox.pool.pool import TaskPool
from stealthbox.smoke import Smoke
from stealthbox.tasks.log import BROWSER, CALLER, FAILED, INTERRUPTED
from stealthbox.tasks.store import TaskStore
from tests.support.scripted_model import ScriptedModel, play

NO_BOX = "http://127.0.0.1:9"


def surfaces(box, config):
    def make(display, page):
        raise AssertionError("no browser opens without a box, so no surface is made")
    return make


async def test_the_assembled_api_runs_with_the_products_parts(tmp_path):
    config = Config(data_dir=tmp_path / "data", box_call_seconds=2, browser_open_seconds=2, box_ready_seconds=1)
    data = Data(config.data_dir)
    write_private(data.model_key, b"sk-or-v1-test\n")
    before = TaskStore(data)
    before.create("task-cut", "Buy a kettle", CALLER)
    before.started("task-cut", 2, None)

    app = assemble(config, data, model=ScriptedModel(play()), surfaces=surfaces, box_url=NO_BOX)
    context = app[CONTEXT]
    cut = context.store.state("task-cut")
    assert (cut.result.outcome, cut.result.why) == (FAILED, INTERRUPTED), "recovered before the app answers"
    assert isinstance(context.pool, TaskPool) and isinstance(context.smoke, Smoke)

    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        assert context.pool.housekeeping.is_alive()
        token = {"Authorization": f"Bearer {data.api_token.read_text().strip()}"}
        status = await (await client.get("/v1/status", headers=token)).json()
        assert status["ready"] is False
        assert status["browser"] == {"ready": False, "browsers": 0, "waiting": 0, "memory": 0.0}

        link = context.smoke.services.login_link("shop.example")
        code = link.rsplit("/", 1)[1]
        assert link == f"http://127.0.0.1:{config.api_port}/link/{code}"
        assert context.links.peek(code).site == "shop.example", "the app's own one-time link"

        assert (await client.put("/v1/tasks/task-new", json={"message": "Find a kettle"}, headers=token)).status == 201
        for _ in range(300):
            result = context.store.state("task-new").result
            if result is not None:
                break
            await asyncio.sleep(0.1)
        assert (result.outcome, result.why) == (FAILED, BROWSER)
        # Asked first which browsers the box runs (one from before a restart is taken up on its egress).
        assert result.text.startswith("The browser could not be opened: the box did not answer GET /: ")
    finally:
        await client.close()
    assert context.pool.stopping.is_set() and not context.pool.housekeeping.is_alive()
