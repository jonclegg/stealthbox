"""The whole product, driven the way a bot drives it (conftest.py says how it is put together)."""

from __future__ import annotations

import time

from tests.stack.conftest import nonce


def test_a_task_finishes_with_an_answer_and_a_saved_file(stack):
    result = stack.client("chat", f"download {nonce()}", "--wait", "60")
    assert result.code == 0, result.err + stack.logs()[-3000:]
    task = result.json["task"]
    assert task["state"] == "stopped" and task["result"]["outcome"] == "done"
    assert task["result"]["text"] == "The November report is saved as report.csv."
    assert task["result"]["files"] == ["downloads/report.csv"]
    saved = stack.data.task(task["id"]) / "files" / "downloads" / "report.csv"
    assert saved.read_text().startswith("date,total")
    assert [key for key, _ in stack.box.opened] == [f"s_{task['id']}"]
    assert stack.box.opened[0][1] == {"site": None} or stack.box.opened[0][1] == {}
