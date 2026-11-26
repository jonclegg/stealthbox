"""`python -m stealthbox.api`'s assembly, started as the product starts it, with a box that is
not there: the restart is honest before anything answers, the parts are the product's, a
browser that cannot be opened says so, and a clean stop stops the pool."""

from __future__ import annotations

from aiohttp.test_utils import TestClient, TestServer

from stealthbox.api.__main__ import assemble
from stealthbox.api.context import CONTEXT
from stealthbox.config import Config
from stealthbox.data import Data, write_private
from stealthbox.pool.pool import TaskPool
from stealthbox.smoke import Smoke
from stealthbox.tasks.log import CALLER, FAILED, INTERRUPTED
from stealthbox.tasks.store import TaskStore
from tests.support.fake_pool import browser_for
from tests.support.scripted_model import ScriptedModel, play

NO_BOX = "http://127.0.0.1:9"


def surfaces(box, config):
    def make(key, display, page):
        raise AssertionError("no browser opens without a box, so no surface is made")
    return make


async def test_the_assembled_api_runs_with_the_products_parts(tmp_path):
    config = Config(data_dir=tmp_path / "data", box_call_seconds=2, browser_open_seconds=2, box_ready_seconds=1)
    data = Data(config.data_dir)
    write_private(data.model_key, b"sk-or-v1-test\n")
    before = TaskStore(data)
    before.create("task-cut", "Buy a kettle", CALLER, browser=browser_for("task-cut"))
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

        opened = await client.post("/v1/browsers", headers=token)
        assert opened.status == 502
        answer = await opened.json()
        assert answer["error"].startswith("the browser could not be opened: the box did not answer POST /sessions/b_")
        assert answer["next"] == "stealthbox status" and context.pool.browsers == {}
    finally:
        await client.close()
    assert context.pool.stopping.is_set() and not context.pool.housekeeping.is_alive()
