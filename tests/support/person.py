"""What the person at the console does in a task's browser, from outside Patchright, as their
clicks in the live view reach Chrome: answer a JavaScript dialog, and look at the page.

Chrome tells only a CDP session with the Page domain on about a dialog, and only one that
opens after it was on: the person's socket is opened before the dialog is.

    with Person(cdp_url, "/dialogs/") as person:
        ...                                       # something raises a dialog
        person.answer_dialog(accept=False)        # the CDP answer: an `error` when none was showing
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

    async def _close(self) -> None:
        await self.socket.close()
        await self.http.close()
