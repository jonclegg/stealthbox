"""The model the whole-stack tests run with: scripts, chosen by the first word of a task's
first message, that play against the local test sites as a model would.

    download <nonce>          open the reports page, download the report, reply done
    needs-user <nonce>        open the sign-in page, ask the user; "Done..." then finishes, quoting
                              any dialog it was told was dismissed; "Not yet..." asks the user again
    needs-input <nonce>       ask the caller which size; the answer finishes it
    remember <nonce>          remember a price; a later message replies with its working memory
    clock <nonce>             wait on a page whose clock ticks, until stopped; after the owner had
                              the browser it looks again and finishes; a later message finishes at once
    until <path> <nonce>      wait on the ticking page until the file at <path> exists
    sign-in <nonce>           sign in to the members page (a cookie), reply done
    who <nonce>               read the members page and reply with who is signed in
    visit <nonce>             open the shop and reply done; a later message replies with the page
                              it starts on
    help <nonce>              in the caller's own page (told so, or it fails): click "Show a notice"
                              where the caller left the page, reply done
    help-until <path> <nonce> in the caller's own page: wait until the file at <path> exists
    help-stuck <nonce>        in the caller's own page: click "Load more", then keep waiting
    A bot check ...           the smoke test's own message: says it is done

A JavaScript dialog open in the caller's page when a run starts is answered Cancel.

Each step a script answers can take a moment (`step_seconds`), as a model does, so a test
can stop a run, or hand its browser over, between steps.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from stealthbox.agent.loop import IN_CALLERS_PAGE
from stealthbox.agent.prompt import DIALOG_QUESTION
from stealthbox.agent.types import ModelAnswer, ModelRequest
from tests.support.scripted_model import at, hint, reply, url_of

LATEST = ("Caller's latest message: ", "User's latest message: ")
SPEAKERS = ("caller: ", "user (the person, in the console): ")
TAKEN_OVER = "The user took over the browser"


def messages(text: str) -> tuple[str, str]:
    """(the task's first message, the message being worked) from a step's request."""
    conversation = text.split("Conversation so far:\n", 1)[1].split("\n\n", 1)[0]
    latest = next(line.split(": ", 1)[1] for line in text.split("\n") if line.startswith(LATEST))
    if conversation == "(this is the first message)":
        return latest, latest
    first = conversation.split("\n", 1)[0]
    return next(first.removeprefix(speaker) for speaker in SPEAKERS if first.startswith(speaker)), latest


def section(text: str, heading: str) -> str:
    return text.split(heading, 1)[1].split("\n\n", 1)[0].strip() if heading in text else ""


class StackModel:
    def __init__(self, sites: str, step_seconds: float):
        self.sites = sites
        self.step_seconds = step_seconds
        self.lock = threading.Lock()
        self.states: dict[str, dict] = {}

    def complete(self, request: ModelRequest) -> ModelAnswer:
        if request.image_jpeg is None and DIALOG_QUESTION in request.text:   # a dialog open in the caller's page
            return ModelAnswer(content='{"answer": "cancel", "reason": "scripted"}', cost_usd=0.0, reasoning="scripted")
        if request.image_jpeg is None:   # the lessons after a troubled message
            return ModelAnswer(content='{"notes": []}', cost_usd=0.0, reasoning="scripted")
        first, latest = messages(request.text)
        with self.lock:
            state = self.states.setdefault(first, {"phase": 0})
        script = getattr(self, first.split()[0].replace("-", "_").lower())
        answer = script(request, state, first, latest)
        return ModelAnswer(content=json.dumps(answer), cost_usd=0.0, reasoning="scripted")

    def _tick(self) -> None:
        time.sleep(self.step_seconds)

    def _open(self, path: str) -> dict:
        return {"action": "open", "text": f"{self.sites}{path}", "reason": "go there"}

    # Scripts

    def download(self, request, state, first, latest):
        if "/download/" not in url_of(request):
            return self._open("/download/")
        if "downloaded report.csv" not in request.text:
            return at(hint(request, text="Download the November report"))
        return reply("The November report is saved as report.csv.")

    def needs_user(self, request, state, first, latest):
        if latest.startswith("Done"):
            dismissed = [line for line in request.text.split("\n") if "was dismissed" in line]
            return reply("Signed in; carried on and finished." + "".join(f" Told: {line}" for line in dismissed))
        if latest.startswith("Not yet"):
            return reply("Please finish signing in to the shop in the console.", "needs_user")
        if "/signin/" not in url_of(request):
            return self._open("/signin/")
        return reply("Please sign in to the shop in the console, then press Done, carry on.", "needs_user")

    def needs_input(self, request, state, first, latest):
        if latest == first:
            return reply("Which size do you want?", "needs_input")
        return reply(f"Ordered the {latest} kettle.")

    def remember(self, request, state, first, latest):
        if latest == first:
            if state["phase"] == 0:
                state["phase"] = 1
                return {"action": "wait", "remember": "The steel kettle costs $25", "reason": "keep it"}
            return reply("Found the price.")
        return reply("Working memory: " + section(request.text, "Your working memory for this task:\n"))

    def clock(self, request, state, first, latest):
        if latest != first:
            return reply("Carried on from where it was.")
        if "/clock/" not in url_of(request):
            return self._open("/clock/")
        if TAKEN_OVER in request.text:
            return reply("Looked again after the owner had the browser, and finished.")
        self._tick()
        return {"action": "wait", "reason": "still working"}

    def until(self, request, state, first, latest):
        if "/clock/" not in url_of(request):
            return self._open("/clock/")
        if Path(first.split()[1]).exists():
            return reply("Released.")
        self._tick()
        return {"action": "wait", "reason": "waiting for the test"}

    def sign_in(self, request, state, first, latest):
        if "/account/" not in url_of(request):
            return self._open("/account/")
        if state["phase"] == 0:
            state["phase"] = 1
            return at(hint(request, label="Email"), "type", text="amy@example.com", submit=True)
        return reply("Signed in as amy@example.com.")

    def who(self, request, state, first, latest):
        if "/account/" not in url_of(request):
            return self._open("/account/")
        read = section(request.text, "Text of the page from your last `read`:\n")
        if not read:
            return {"action": "read", "reason": "who is signed in"}
        return reply(read.split("\n")[0])

    def visit(self, request, state, first, latest):
        if latest == first:
            if "/shop/" not in url_of(request):
                return self._open("/shop/")
            return reply("Here is the shop.")
        return reply(f"Starts on {url_of(request)}")

    def help(self, request, state, first, latest):
        if IN_CALLERS_PAGE not in request.text:
            return reply("I was not told I work in the caller's page.", "failed")
        if state["phase"] == 0:
            state["phase"] = 1
            return at(hint(request, text="Show a notice"))
        return reply("Showed the notice.")

    def help_until(self, request, state, first, latest):
        if Path(first.split()[1]).exists():
            return reply("Released.")
        self._tick()
        return {"action": "wait", "reason": "waiting for the test"}

    def help_stuck(self, request, state, first, latest):
        if state["phase"] == 0:
            state["phase"] = 1
            return at(hint(request, text="Load more"))
        return {"action": "wait", "reason": "loading"}

    def a(self, request, state, first, latest):
        return reply("Worked the check.")
