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
    model_timeout_seconds: float = 180.0
    model_failures_in_a_row: int = 3

    # One message's limits
    stuck_steps: int = 12                    # steps in a row that change nothing on the page
    step_cap: int = 400
    escalation_steps: int = 8                # steps a message may give to the stronger model
    message_cost_limit_usd: float = 0.50
    watchdog_seconds: float = 120.0          # the longest one browser call may take
    dead_tabs_in_a_row: int = 5
    screenshot_tries: int = 5
    check_wait_seconds: float = 15.0         # a check page that clears by itself

    # Browsers
    task_browsers: int = 3
    idle_seconds: float = 1800.0
    memory_no_new_browser: float = 0.70
    memory_close_one: float = 0.85

    # Waiting
    longest_wait_seconds: float = 25.0       # under a Cloudflare tunnel's 100-second limit
    link_seconds: float = 900.0              # a one-time link
    waiting_threads: int = 256               # one thread per request waiting on a task or the change counter

    # Console sign-in
    sign_in_tries: int = 5
    sign_in_lockout_seconds: float = 900.0
    sign_in_tries_everyone: int = 30
    device_days: int = 30
    password_min_length: int = 8
    password_min_strength: int = 2           # 2 is "Fair" on the meter; 0 and 1 are refused
    password_scrypt_n: int = 2 ** 17         # scrypt's cost for a new password; each hash records its own

    # Sharing and one-time pages
    share_start_seconds: float = 30.0        # how long cloudflared gets to print its address
    share_stop_seconds: float = 5.0          # how long it gets to exit before it is killed
    key_check_seconds: float = 20.0          # asking OpenRouter whether a pasted key is real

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
