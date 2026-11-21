"""Runs that play themselves, chosen by what the message says, so the client's tests can talk to the
real API and still get every kind of task:

    finish            done, with an answer and a file
    ask user          a question for the owner with a link to this console
    ask user nolink   ... with no link
    ask user login   ... asking to save a login for shop.example.com
    ask caller        a question for the caller
    fail <why>        failed with that why
    cancel            cancelled
    work              never ends
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from stealthbox.tasks.log import CALLER, CANCELLED, FAILED, USER
from stealthbox.tasks.store import TaskStore
from tests.support.fake_pool import FakePool

STEP_SECONDS = 0.05


class ScriptedRuns:
    def __init__(self, pool: FakePool, store: TaskStore, console_link: Callable[[str], str]):
        self.pool = pool
        self.store = store
        self.console_link = console_link
        self.threads: list[threading.Thread] = []

    def __call__(self, task_id: str, message: int) -> None:
        text = self.store.entries(task_id, message - 1)[0]["text"]
        thread = threading.Thread(target=self.play, args=(task_id, message, text), daemon=True)
        self.threads.append(thread)
        thread.start()

    def play(self, task_id: str, message: int, text: str) -> None:
        # Each step takes a moment, so a client that does not wait sees the task still working.
        time.sleep(STEP_SECONDS)
        self.pool.started(task_id, message)
        if text.startswith("work"):
            return
        time.sleep(STEP_SECONDS)
        if text.startswith("finish"):
            self.pool.finish(task_id, "The answer is 42.", files=["report.txt"])
        elif text.startswith("ask user"):
            url = None if text == "ask user nolink" else self.console_link(task_id)
            if text == "ask user login":
                self.pool.ask(task_id, USER, "No login for shop.example.com is saved in Stealthbox. Save it at "
                              "http://127.0.0.1:8423/link/abc.", url=url, site="shop.example.com")
            else:
                self.pool.ask(task_id, USER, "Please sign in to the shop.", url=url)
        elif text.startswith("ask caller"):
            self.pool.ask(task_id, CALLER, "Which size do you want?")
        elif text.startswith("fail "):
            self.pool.finish(task_id, "It did not work.", outcome=FAILED, why=text.split()[1])
        elif text.startswith("cancel"):
            self.pool.finish(task_id, "Stopped.", outcome=CANCELLED)

    def finished(self) -> None:
        for thread in self.threads:
            thread.join(timeout=5)
