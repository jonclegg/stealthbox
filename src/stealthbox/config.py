"""Every setting and limit, read once from the environment.

Nothing else in Stealthbox reads the environment or holds a limit of its own. A value
that cannot be read stops the program at startup with the name of the variable.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


class ConfigError(Exception):
    """A setting in the environment cannot be used."""


@dataclass(frozen=True)
class Config:
    # Where things are
    data_dir: Path
    api_port: int = 8423
    box_url: str = "http://127.0.0.1:9222"
    public_url: str | None = None            # STEALTHBOX_URL: the address the owner opens the console at

    # The model
    model: str = "deepseek/deepseek-v4.1-flash"
    escalation_model: str = "anthropic/claude-sonnet-5.5"
    model_api_url: str = "https://openrouter.ai/api/v1/chat/completions"
    model_timeout_seconds: float = 180.0
    model_failures_in_a_row: int = 3
    # Reasoning counts against it, so a small budget comes back empty; an answer cut off
    # there is asked for once more with twice the room.
    model_max_tokens: int = 8000

    # One message's limits
    stuck_steps: int = 12                    # steps in a row that change nothing on the page
    step_cap: int = 400
    escalation_steps: int = 8                # steps a message may give to the stronger model
    message_cost_limit_usd: float = 0.50
    watchdog_seconds: float = 120.0          # the longest one browser call may take
    dead_tabs_in_a_row: int = 5
    screenshot_tries: int = 5
    check_wait_seconds: float = 15.0         # a check page that clears by itself
    still_waits: int = 3                     # waits on an unchanged screen before the model is told; twice that escalates

    # One step's waits and sizes
    load_seconds: float = 45.0               # a page load for open and goto: the nightly check's limit
    back_seconds: float = 10.0
    # The frames of one scan, beyond the page itself: on an ad-heavy page each frame waits on
    # the page's busy main thread, and weather.com's 131 frames took 47 s a scan (05.11.2026).
    scan_seconds: float = 10.0
    # A header search button often opens an overlay whose field takes focus a moment later.
    focus_wait_seconds: float = 2.0
    # How long after an action that can start a download to wait for it to start; one that
    # starts later is saved after the next step. Waiting after every step cost a second each.
    download_start_seconds: float = 1.0
    select_settle_seconds: float = 2.0       # a custom list's smooth scroll stopping
    scroll_start_seconds: float = 1.0        # a wheel turn's smooth scroll starting, before "did not move"
    custom_select_scrolls: int = 20          # a year list from 1900 is about 13 screens of rows
    native_select_rounds: int = 3
    search_url: str = "https://www.bing.com/"
    search_challenge_seconds: float = 20.0   # Bing's "One last step" checkbox showing, then clearing
    hints_shown: int = 40
    recent_steps_shown: int = 8
    read_text_characters: int = 6000
    read_links: int = 60
    pause_scale: float = 1.0                 # the pauses between actions (agent/input.py); tests set 0

    # Browsers
    task_browsers: int = 3
    idle_seconds: float = 1800.0
    memory_no_new_browser: float = 0.70
    memory_close_one: float = 0.85

    # Waiting
    longest_wait_seconds: float = 25.0       # under a Cloudflare tunnel's 100-second limit
    link_seconds: float = 900.0              # a one-time link

    # Console sign-in
    sign_in_tries: int = 5
    sign_in_lockout_seconds: float = 900.0
    sign_in_tries_everyone: int = 30
    device_days: int = 30

    @classmethod
    def from_environment(cls, environment: Mapping[str, str] | None = None) -> Config:
        environment = os.environ if environment is None else environment
        values: dict[str, object] = {}
        for field_name, (variable, convert) in _VARIABLES.items():
            raw = environment.get(variable)
            if raw is None or raw == "":
                continue
            try:
                values[field_name] = convert(raw)
            except ValueError as error:
                raise ConfigError(f"{variable}={raw!r} cannot be used: {error}") from error
        if "data_dir" not in values:
            raise ConfigError("STEALTHBOX_DATA is not set: it names the folder Stealthbox keeps its data in")
        config = cls(**values)  # type: ignore[arg-type]
        config.check()
        return config

    def check(self) -> None:
        if not 0 < self.memory_no_new_browser <= self.memory_close_one <= 1:
            raise ConfigError("the memory limits must satisfy 0 < no-new-browser <= close-one <= 1")
        for name in ("stuck_steps", "step_cap", "task_browsers", "sign_in_tries"):
            if getattr(self, name) < 1:
                raise ConfigError(f"{name} must be at least 1")
        if self.longest_wait_seconds > 90:
            raise ConfigError("a wait longer than 90 seconds does not survive a Cloudflare tunnel")


def _positive_float(raw: str) -> float:
    value = float(raw)
    if value <= 0:
        raise ValueError("must be more than 0")
    return value


def _url(raw: str) -> str:
    if not raw.startswith(("http://", "https://")):
        raise ValueError("must start with http:// or https://")
    return raw.rstrip("/")


_VARIABLES = {
    "data_dir": ("STEALTHBOX_DATA", Path),
    "api_port": ("STEALTHBOX_API_PORT", int),
    "box_url": ("STEALTHBOX_BOX_URL", _url),
    "public_url": ("STEALTHBOX_URL", _url),
    "model": ("STEALTHBOX_MODEL", str),
    "escalation_model": ("STEALTHBOX_ESCALATION_MODEL", str),
    "stuck_steps": ("STEALTHBOX_STUCK_STEPS", int),
    "message_cost_limit_usd": ("STEALTHBOX_MESSAGE_COST_LIMIT", _positive_float),
    "task_browsers": ("STEALTHBOX_TASK_BROWSERS", int),
    "idle_seconds": ("STEALTHBOX_IDLE_SECONDS", _positive_float),
}
