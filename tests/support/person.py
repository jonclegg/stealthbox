"""What the person at the console does in a task's browser, from outside Patchright, as their
clicks in the live view reach Chrome: answer a JavaScript dialog, and look at the page.

Chrome tells only a CDP session with the Page domain on about a dialog, and only one that
opens after it was on: the person's socket is opened before the dialog is.

    with Person(cdp_url, "/dialogs/") as person:
        ...                                       # something raises a dialog
        person.answer_dialog(accept=False)        # the CDP answer: an `error` when none was showing
        person.dialog_open()                      # whether one is showing, unanswered
"""

from __future__ import annotations

import asyncio
import itertools
import threading

import aiohttp

ANSWER_SECONDS = 10.0


class Person:
    def __init__(self, cdp_url: str, url_part: str):
        self.cdp_url, self.url_part = cdp_url, url_part
        self.ids = itertools.count(1)
        self.events: list[dict] = []
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self._call(self._connect())
        self.command("Page.enable")

    def __enter__(self) -> Person:
        return self

    def __exit__(self, *_exception) -> None:
        self._call(self._close())
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)

    def answer_dialog(self, accept: bool) -> dict:
        return self.command("Page.handleJavaScriptDialog", {"accept": accept})

    def dialog_open(self) -> bool:
        """Whether a dialog the page opened is showing still. A command the browser itself
        answers (a dialog blocks the page's own) first reads every event sent before it."""
        self.command("Target.getTargetInfo")
        methods = [event.get("method") for event in self.events]
        return methods.count("Page.javascriptDialogOpening") > methods.count("Page.javascriptDialogClosed")

    def value(self, expression: str):
        answer = self.command("Runtime.evaluate", {"expression": expression, "returnByValue": True})
        return answer["result"]["result"].get("value")

    def command(self, method: str, params: dict | None = None) -> dict:
        return self._call(self._command(method, params or {}))

    def _call(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(ANSWER_SECONDS)

    async def _connect(self) -> None:
        self.http = aiohttp.ClientSession()
        async with self.http.get(f"{self.cdp_url}/json/list") as answer:
            targets = await answer.json(content_type=None)
        target = next(target for target in targets if target["type"] == "page" and self.url_part in target["url"])
        self.socket = await self.http.ws_connect(target["webSocketDebuggerUrl"])

    async def _command(self, method: str, params: dict) -> dict:
        number = next(self.ids)
        await self.socket.send_json({"id": number, "method": method, "params": params})
        while True:
            message = await self.socket.receive_json()
            if message.get("id") == number:
                return message
            if "method" in message:
                self.events.append(message)

    async def _close(self) -> None:
        await self.socket.close()
        await self.http.close()
