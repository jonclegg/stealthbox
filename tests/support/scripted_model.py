"""A Model for tests: it plays a script instead of calling a service.

The script is a function from the request to the next answer: a dict (sent as JSON), a
string (sent as it is), or an exception (raised). `play(*answers)` makes one from a list,
where an answer may also be a function of the request, to aim at what the page shows:

    ScriptedModel(play(
        lambda request: click(hint(request, text="Add to cart")),
        {"action": "reply", "status": "done", "text": "Added."},
    ))
"""

from __future__ import annotations

import json
from collections.abc import Callable

from stealthbox.agent.prompt import DIALOG_QUESTION
from stealthbox.agent.types import ModelAnswer, ModelRequest

HINTS_HEADING = "Interactive elements found in the DOM"


class ScriptedModel:
    """Steps (requests with a screenshot) and questions about a dialog open in the caller's
    tab go to the script. Any other request without a screenshot is the lesson-writing call
    after a troubled message: it gets `reflection`, and is kept apart."""

    def __init__(self, script: Callable[[ModelRequest], object], cost_usd: float = 0.001,
                 reflection: object = '{"notes": []}'):
        self.script = script
        self.cost_usd = cost_usd
        self.reflection = reflection
        self.requests: list[ModelRequest] = []
        self.reflections: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelAnswer:
        if request.image_jpeg is None and DIALOG_QUESTION not in request.text:
            self.reflections.append(request)
            answer = self.reflection
        else:
            self.requests.append(request)
            answer = self.script(request)
        if isinstance(answer, Exception):
            raise answer
        content = answer if isinstance(answer, str) else json.dumps(answer)
        return ModelAnswer(content=content, cost_usd=self.cost_usd, reasoning="scripted")


class ScriptEnded(AssertionError):
    """The run asked for more steps than the script has."""


def play(*answers) -> Callable[[ModelRequest], object]:
    remaining = list(answers)

    def script(request: ModelRequest) -> object:
        if not remaining:
            raise ScriptEnded(f"the script has no answer left for step:\n{request.text[-3000:]}")
        answer = remaining.pop(0)
        return answer(request) if callable(answer) else answer
    return script


def hints(request: ModelRequest) -> list[dict]:
    """The interactive elements the request shows the model."""
    lines = request.text.split("\n")
    for index, line in enumerate(lines):
        if line.startswith(HINTS_HEADING):
            return json.loads(lines[index + 1])
    raise AssertionError("the request shows no hints")


def hint(request: ModelRequest, text: str | None = None, label: str | None = None, tag: str | None = None) -> dict:
    """The first hint whose text holds `text` (or whose label holds `label`, or of `tag`)."""
    for found in hints(request):
        if ((text is None or text in found["text"]) and (label is None or label in found["label"])
                and (tag is None or found["tag"] == tag)):
            return found
    raise AssertionError(f"no hint with text {text!r} label {label!r} tag {tag!r} in {hints(request)}")


def at(found: dict, action: str = "click", **more) -> dict:
    return {"action": action, "x": found["x"], "y": found["y"], **more}


def click(found: dict) -> dict:
    return at(found)


def reply(text: str = "Done.", status: str = "done") -> dict:
    return {"action": "reply", "status": status, "text": text}


def url_of(request: ModelRequest) -> str:
    for line in request.text.split("\n"):
        if line.startswith("Current URL: "):
            return line.removeprefix("Current URL: ")
    raise AssertionError("the request shows no URL")
