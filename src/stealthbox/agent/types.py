"""What the agent's parts hand each other, and the seams tests replace."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

# How working one message ends.
DONE, ASK_USER, ASK_CALLER, FAILED, CANCELLED = "done", "ask_user", "ask_caller", "failed", "cancelled"


@dataclass(frozen=True)
class Outcome:
    kind: str                       # DONE, ASK_USER, ASK_CALLER, FAILED or CANCELLED
    text: str
    why: str | None = None          # for FAILED: one of the reasons in stealthbox.tasks.log
    files: tuple[str, ...] = ()     # paths under the task's files folder
    cost_usd: float = 0.0
    site: str | None = None         # the site the browser was on at the end
    remembered: tuple[str, ...] = ()  # what the model kept with `remember`, for the task's next messages
    checked_sites: tuple[str, ...] = ()  # the sites a bot check showed on during the run


@dataclass(frozen=True)
class ModelRequest:
    model: str
    text: str
    image_jpeg: bytes | None
    max_tokens: int = 8000
    # An answer of the model's to this same request that held no JSON object: it is sent
    # back as the model's own turn, with a request to answer with the object alone.
    rejected: str | None = None
    # Optional zoomed close-up crop of an active visual challenge widget, with its
    # page CSS bounds (left, top, right, bottom) so small symbols and slider gaps read clearly.
    closeup_jpeg: bytes | None = None
    closeup_box: tuple[int, int, int, int] | None = None


@dataclass(frozen=True)
class ModelAnswer:
    content: str
    cost_usd: float
    reasoning: str = ""


class ModelError(Exception):
    """The model could not be asked, or gave nothing usable. Worth another try."""


class ModelAccountError(ModelError):
    """The key is wrong or revoked, or the account is out of credit. Trying again will not help."""


class Model(Protocol):
    def complete(self, request: ModelRequest) -> ModelAnswer: ...


@dataclass(frozen=True)
class Screenshot:
    jpeg: bytes
    width: int                      # in CSS pixels: one screenshot pixel is one CSS pixel
    height: int


@dataclass(frozen=True)
class Cursor:
    x: float
    y: float


class SurfaceError(Exception):
    """The screen could not be read, or input could not be delivered."""


class Surface(Protocol):
    """What the agent sees and touches. Coordinates are CSS pixels of the page's viewport."""

    def use(self, page) -> None:
        """Look at and touch this Patchright page's tab from now on: the agent calls it
        whenever it moves to another tab (a new tab, a replaced one, a popup)."""
        ...

    def screenshot(self) -> Screenshot:
        """The tab's viewport as the screen shows it. Raises SurfaceError."""
        ...

    def send(self, actions: list[dict]) -> Cursor:
        """Deliver input actions (the box's /input shapes: move, path, down, up, click,
        wheel, type, key, sleep) and say where the pointer ended. Raises SurfaceError."""
        ...

    def cursor(self) -> Cursor: ...


@dataclass
class Controls:
    """What the outside can ask of a run in progress. The loop reads these between steps."""

    cancelled: bool = False
    paused: bool = False


@dataclass(frozen=True)
class Step:
    """One step as it is recorded and shown."""

    number: int
    time: float
    url: str
    observation: str
    action: str
    did: str
    reason: str
    model: str
    cost_usd: float
    seconds: dict = field(default_factory=dict)
    shot: str | None = None         # the screenshot's file name under the task's shots folder
    message: int = 0                # the seq of the message whose run took the step
    x: int | None = None
    y: int | None = None
    text: str | None = None         # what was typed, chosen, searched or opened; a placeholder, never a secret
    thinking: str = ""              # the model's reasoning, cut short
