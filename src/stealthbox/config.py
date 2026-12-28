"""Every setting and limit, read once from the environment.

Nothing else in Stealthbox reads the environment or holds a limit of its own. A value
that cannot be read stops the program at startup with the name of the variable.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse


class ConfigError(Exception):
    """A setting in the environment cannot be used."""


@dataclass(frozen=True)
class Config:
    # Where things are
    data_dir: Path
    # The data folder as the computer running the box sees it: it is a folder there, mounted
    # into the box, and a path inside the box means nothing to a caller. None: the same folder.
    host_data_dir: str | None = None
    # In the box the API listens on every interface of the container; compose publishes the
    # port on the host's loopback only.
    api_host: str = "0.0.0.0"
    api_port: int = 8423
    # The port compose publishes api_port on, on the computer running the box: the links the
    # API hands out open there. With 8423 taken the owner moves it, and links on 8423 opened
    # nothing, or another Stealthbox. None: the same port.
    host_api_port: int | None = None
    box_url: str = "http://127.0.0.1:9222"
    # The port compose publishes the box's CDP port on, on the computer running the box: the
    # CDP address a bot is given for its browser opens there (STEALTHBOX_CDP_PORT moves it).
    host_cdp_port: int = 9222
    public_url: str | None = None            # STEALTHBOX_URL: the address the owner opens the console at
    # The document for bots, served at /agents.md: where the image puts it (box/Dockerfile).
    agents_document: Path = Path("/opt/stealthbox/AGENTS.md")

    # The model
    model: str = "deepseek/deepseek-v4.1-flash"
    escalation_model: str = "google/gemini-4-neon"
    model_api_url: str = "https://openrouter.ai/api/v1/chat/completions"
    model_timeout_seconds: float = 180.0
    model_failures_in_a_row: int = 3
    # Reasoning counts against it, so a small budget comes back empty; an answer cut off
    # there is asked for once more with reasoning effort set to "none" instead of doubling
    # into a minute-long reasoning loop.
    model_max_tokens: int = 4000

    # One message's limits
    stuck_steps: int = 12                    # steps in a row that change nothing on the page
    step_cap: int = 400
    escalation_steps: int = 12               # steps a message may give to the stronger model
    message_cost_limit_usd: float = 0.50
    watchdog_seconds: float = 120.0          # the longest one browser call may take
    # In the caller's page, how long a call may stay stuck after the watchdog stopped the page's
    # script before the run's connection is cut (the page is never closed).
    hung_call_grace_seconds: float = 20.0
    # How long a help run's connect to a bot's browser may take: Patchright's connect waits
    # for ever while any of its pages has a JavaScript dialog open (22.11.2026).
    connect_seconds: float = 20.0
    dead_tabs_in_a_row: int = 5
    screenshot_tries: int = 5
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
    # Whether the model may load this computer and its network (localhost, 10.x, ...): only the
    # tests' local sites need it; in the product such an address is the box's own services.
    allow_local_sites: bool = False
    search_challenge_seconds: float = 20.0   # Bing's "One last step" checkbox showing, then clearing
    hints_shown: int = 40
    recent_steps_shown: int = 8
    read_text_characters: int = 6000
    read_links: int = 60
    image_candidates: int = 150              # save_images: the addresses a page offers that are tried
    image_load_seconds: float = 30.0         # save_images: the page loading the photos it had not loaded yet
    pause_scale: float = 1.0                 # the pauses between actions (agent/input.py); tests set 0

    # Browsers
    browser_idle_seconds: float = 1800.0     # a bot's browser nothing has used closes
    browser_busy_grace_seconds: float = 60.0 # idle less than this: skipped on soft memory close
    cookie_save_seconds: float = 60.0        # a bot's browser's cookies go to the main browser this often
    # Memory and swap guard (fractions of cgroup limits; PSI pressure in percent).
    memory_no_new_browser: float = 0.75      # RAM + swap committed of total limit
    memory_close_one: float = 0.85           # close an idle browser above this
    memory_emergency: float = 0.92           # close even a busy browser above this
    swap_no_new_browser: float = 0.80        # swap used of swap limit
    swap_close_one: float = 0.90             # close an idle browser above this
    swap_emergency: float = 0.95             # close even a busy browser above this
    unswappable_no_new_browser: float = 0.70 # pinned/kernel RAM of RAM limit
    memory_pressure_no_new_browser: float = 15.0  # PSI some avg60 (%)
    memory_pressure_close_one: float = 15.0       # PSI full avg60 (%)
    memory_pressure_emergency: float = 40.0       # PSI full avg10 (%)
    # Copying the profile and starting Chrome on a new display: seconds on a fast machine,
    # minutes on a slow one with several starting at once.
    browser_open_seconds: float = 180.0
    box_call_seconds: float = 30.0           # any other call to the box's control server
    box_ready_seconds: float = 5.0           # asking whether the box is ready, for status
    # Before connecting, tabs that would stall Patchright's connect are closed (pool/box.py):
    # each tab gets tab_answer_seconds to answer, one being made unborn_tab_seconds to get
    # its address, the closed ones closing_tabs_seconds to go, and all of it tabs_check_seconds.
    tab_answer_seconds: float = 5.0
    unborn_tab_seconds: float = 2.0
    closing_tabs_seconds: float = 10.0
    tabs_check_seconds: float = 60.0
    screen_answer_seconds: float = 5.0       # a browser's RFB server sending its greeting, when the console asks
    # How often an idle worker reads what its browser sent: sync Patchright reads the driver
    # only during a call, and an idle browser's events piled up to 2.6 GB over a night.
    browser_check_seconds: float = 3.0
    # Idle close, the memory guard, idle service workers, each browser's front page.
    pool_check_seconds: float = 10.0
    window_min_width: int = 800              # a window shrunk below this is maximized again
    window_min_height: int = 500
    window_restore_seconds: tuple[float, float] = (0.4, 0.8)   # a window coming back on screen once restored
    flat_screenshot_stddev: float = 1.0      # a screenshot no channel of which varies more is one flat colour
    smoke_check_steps: int = 12              # steps the agent gets to work one site's bot check
    smoke_most_sites: int = 20               # sites one smoke test may visit
    # A front page's own scripts settling, and a check that shows a moment after the load.
    smoke_settle_seconds: tuple[float, float] = (3.0, 4.5)

    # Waiting
    longest_wait_seconds: float = 25.0       # under a Cloudflare tunnel's 100-second limit
    link_seconds: float = 900.0              # a one-time link
    waiting_threads: int = 256               # one thread per request waiting on a task or the change counter
    opening_threads: int = 16                # one per bot's browser opening, which can take minutes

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
    # The client's wait for POST /v1/share: longer than the API's start and stop together,
    # so a client never gives up and retries while the first start still runs.
    share_request_seconds: float = 45.0
    client_request_seconds: float = 30.0     # the client's wait for any other request
    # The client's wait for a browser to open or to close (its cookies copied back): inside a
    # bot's shell limit. A browser that opens later is in `stealthbox browsers`.
    client_open_seconds: float = 80.0
    # How long `chat`, `wait` and `smoke` wait unless told: inside a bot's shell limit of
    # 90 to 120 seconds, with room to spare.
    client_wait_seconds: float = 75.0
    client_poll_seconds: float = 1.0         # `smoke` reading its report again
    key_check_seconds: float = 20.0          # asking OpenRouter whether a pasted key is real

    @classmethod
    def from_environment(cls, environment: Mapping[str, str] | None = None) -> Config:
        values = _read(_VARIABLES, os.environ if environment is None else environment)
        if "data_dir" not in values:
            raise ConfigError("STEALTHBOX_DATA is not set: it names the folder Stealthbox keeps its data in")
        config = cls(**values)  # type: ignore[arg-type]
        config.check()
        return config

    def check(self) -> None:
        if not 0 < self.memory_no_new_browser <= self.memory_close_one <= self.memory_emergency <= 1:
            raise ConfigError("the memory limits must satisfy 0 < no-new-browser <= close-one <= emergency <= 1")
        if not 0 < self.swap_no_new_browser <= self.swap_close_one <= self.swap_emergency <= 1:
            raise ConfigError("the swap limits must satisfy 0 < no-new-browser <= close-one <= emergency <= 1")
        if not 0 < self.unswappable_no_new_browser <= 1:
            raise ConfigError("unswappable_no_new_browser must satisfy 0 < value <= 1")
        if not 0 < self.memory_pressure_no_new_browser <= 100:
            raise ConfigError("memory_pressure_no_new_browser must satisfy 0 < value <= 100")
        if not 0 < self.memory_pressure_close_one <= self.memory_pressure_emergency <= 100:
            raise ConfigError("the pressure limits must satisfy 0 < close-one <= emergency <= 100")
        if self.browser_busy_grace_seconds < 0:
            raise ConfigError("browser_busy_grace_seconds cannot be below 0")
        for name in ("stuck_steps", "step_cap", "sign_in_tries"):
            if getattr(self, name) < 1:
                raise ConfigError(f"{name} must be at least 1")
        if self.longest_wait_seconds > 90:
            raise ConfigError("a wait longer than 90 seconds does not survive a Cloudflare tunnel")
        if self.tabs_check_seconds <= self.unborn_tab_seconds + self.tab_answer_seconds + self.closing_tabs_seconds:
            raise ConfigError("the tab check must outlast one unborn tab, one tab's answer and the closing together")
        if self.share_request_seconds <= self.share_start_seconds + self.share_stop_seconds:
            raise ConfigError("the client's share request must outlast the API's share start and stop")


def _read(variables: Mapping[str, tuple[str, object]], environment: Mapping[str, str]) -> dict[str, object]:
    """The fields the environment sets, each converted; an empty variable is unset."""
    values: dict[str, object] = {}
    for field_name, (variable, convert) in variables.items():
        raw = environment.get(variable)
        if raw is None or raw == "":
            continue
        try:
            values[field_name] = convert(raw)  # type: ignore[operator]
        except ValueError as error:
            raise ConfigError(f"{variable}={raw!r} cannot be used: {error}") from error
    return values


def _positive_float(raw: str) -> float:
    value = float(raw)
    if value <= 0:
        raise ValueError("must be more than 0")
    return value


def _switch(raw: str) -> bool:
    if raw not in ("0", "1"):
        raise ValueError("must be 1 or 0")
    return raw == "1"


def _url(raw: str) -> str:
    if not raw.startswith(("http://", "https://")):
        raise ValueError("must start with http:// or https://")
    return raw.rstrip("/")


_VARIABLES = {
    "data_dir": ("STEALTHBOX_DATA", Path),
    "host_data_dir": ("STEALTHBOX_HOST_DATA", str),
    "api_host": ("STEALTHBOX_API_HOST", str),
    "api_port": ("STEALTHBOX_API_PORT", int),
    "host_api_port": ("STEALTHBOX_HOST_API_PORT", int),
    "host_cdp_port": ("STEALTHBOX_HOST_CDP_PORT", int),
    "box_url": ("STEALTHBOX_BOX_URL", _url),
    "public_url": ("STEALTHBOX_URL", _url),
    "agents_document": ("STEALTHBOX_AGENTS_DOCUMENT", Path),
    "model": ("STEALTHBOX_MODEL", str),
    "escalation_model": ("STEALTHBOX_ESCALATION_MODEL", str),
    "stuck_steps": ("STEALTHBOX_STUCK_STEPS", int),
    "message_cost_limit_usd": ("STEALTHBOX_MESSAGE_COST_LIMIT", _positive_float),
    "browser_idle_seconds": ("STEALTHBOX_BROWSER_IDLE_SECONDS", _positive_float),
    "cookie_save_seconds": ("STEALTHBOX_COOKIE_SAVE_SECONDS", _positive_float),
    "allow_local_sites": ("STEALTHBOX_ALLOW_LOCAL_SITES", _switch),
}


@dataclass(frozen=True)
class BoxConfig:
    """The box's settings (the control server and the supervisor, inside the image)."""

    data_dir: Path
    # How the browser presents: "windows", "macos" or "linux", on a display of this size.
    # A macOS or Windows persona is a catalogue machine whose screen is that size.
    persona: str = "windows"
    display_size: str = "1920x1080"
    fingerprint_seed: str | None = None      # None: made once and kept in the profile
    proxy: str | None = None                 # the second egress; None: direct only
    default_egress: str | None = None        # "direct" or "proxy"; None: the proxy when one is set
    proxy_directory: str | None = None       # where the owner's named proxies are listed; None: none
    rest_seconds: float = 300.0              # an unused browser's front tabs freeze; 0: never
    ready_browser: bool = True               # keep a browser started ahead for the next open
    rest_under_pressure_seconds: float = 30.0  # freeze unused browsers sooner when RAM is tight
    rest_ram_pressure: float = 0.80          # active RAM fraction that triggers faster resting
    rest_psi_pressure: float = 10.0          # PSI some avg10 (%) that triggers faster resting
    geoip_timeout_seconds: float = 20.0
    geoip_request_seconds: float = 10.0      # one request to a GeoIP or IP-echo service
    geoip_download_seconds: float = 300.0    # the GeoIP database (~70 MB)
    ready_check_seconds: float = 5.0         # the supervisor asking a service whether it answers
    udp_answer: bool = False                 # WebRTC behind the proxy answered in the box
    tcp_fingerprint: str | None = None       # "windows": Windows' SYN (needs the sysctls)
    egress_table: Path | None = None         # None: <data>/egress-table.json
    cache_dir: Path = Path("/cache")         # the GeoIP database
    api_port: int = 8423
    container_timezone: str | None = None    # TZ: the container's clock; the browser's is GeoIP's

    # Where things are in the image
    port: int = 9222
    proxy_relay_port: int = 9230             # the local relay that adds the proxy's login
    profile_dir: Path = Path("/profile/default")
    browsers_dir: Path = Path("/tmp/stealthbox/browsers")   # session browsers' profile copies
    run_dir: Path = Path("/run/stealthbox")                 # the browsers' record, readiness

    # Limits
    browser_start_seconds: float = 45.0      # several browsers starting at once took over 10 s
    hang_check_seconds: float = 30.0
    hang_check_timeout_seconds: float = 10.0
    hung_seconds: float = 120.0
    browser_close_seconds: float = 10.0
    rest_check_seconds: float = 5.0
    display_start_seconds: float = 10.0
    widevine_seconds: float = 90.0
    restart_delay_seconds: float = 2.0
    geoip_refresh_seconds: float = 30 * 86400.0
    stop_seconds: float = 50.0               # inside compose's 60 s stop grace
    # One /input request: points at most this many CSS px beyond the viewport, a hold, a
    # wheel turn, a path and a text at most this long, and all of it planned within
    # input_seconds, or it is refused (400) before a step is built; xdotool still running
    # input_grace_seconds after that is stopped and what it held let go. A caller that
    # gave up cannot leave the display driven for hours. input_seconds plus the grace stays
    # under the pool's own wait for /input (browser_open_seconds, 180): about 1,100
    # characters typed at the agent's pace.
    input_margin_pixels: float = 400.0
    input_hold_max_ms: int = 30000           # press-and-hold checks want 8-10 s
    input_wheel_clicks_max: int = 200        # the agent's longest scroll is a few dozen
    input_path_points_max: int = 5000        # a 30 s hold drifts in ~400 points
    input_text_characters_max: int = 2000
    input_seconds: float = 150.0
    input_grace_seconds: float = 10.0

    @classmethod
    def from_environment(cls, environment: Mapping[str, str] | None = None) -> BoxConfig:
        values = _read(_BOX_VARIABLES, os.environ if environment is None else environment)
        if "data_dir" not in values:
            raise ConfigError("STEALTHBOX_DATA is not set: it names the folder Stealthbox keeps its data in")
        config = cls(**values)  # type: ignore[arg-type]
        config.check()
        return config

    def check(self) -> None:
        if self.persona not in ("windows", "macos", "linux"):
            raise ConfigError(f"STEALTHBOX_PERSONA must be windows, macos or linux, not {self.persona!r}")
        if self.tcp_fingerprint not in (None, "windows"):
            raise ConfigError(f"STEALTHBOX_TCP_FINGERPRINT can only be windows, not {self.tcp_fingerprint!r}")
        if self.rest_seconds < 0:
            raise ConfigError("rest_seconds cannot be below 0")
        if self.rest_under_pressure_seconds < 0:
            raise ConfigError("rest_under_pressure_seconds cannot be below 0")
        if not 0 < self.rest_ram_pressure <= 1:
            raise ConfigError("rest_ram_pressure must satisfy 0 < value <= 1")
        if not 0 < self.rest_psi_pressure <= 100:
            raise ConfigError("rest_psi_pressure must satisfy 0 < value <= 100")

    @property
    def display(self) -> tuple[int, int]:
        width, height = self.display_size.split("x")
        return int(width), int(height)

    @property
    def egress_table_path(self) -> Path:
        return self.egress_table or self.data_dir / "egress-table.json"

    @property
    def screens_dir(self) -> Path:
        """The displays' RFB sockets: root's alone (displays.py)."""
        return self.run_dir / "screens"


def _display_size(raw: str) -> str:
    if not re.fullmatch(r"[1-9]\d{2,4}x[1-9]\d{2,4}", raw):
        raise ValueError("must be WIDTHxHEIGHT in pixels, like 1920x1080")
    return raw


def _seed(raw: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", raw):
        raise ValueError("must be 1 to 128 letters, digits, - or _")
    return raw


def proxy_needs_relay(proxy_url: str) -> bool:
    """Whether Chrome needs the relay for this proxy: an HTTP(S) proxy with a login.

    Chrome has no SOCKS login either, and the relay speaks only HTTP to its
    upstream, so a SOCKS proxy with a login is refused rather than sent on
    without one.
    """
    parsed = urlparse(proxy_url)
    if parsed.username is None and parsed.password is None:
        return False
    if parsed.scheme in ("http", "https"):
        return True
    raise ValueError(f"A {parsed.scheme} proxy with a username and password is not supported; "
                     "use an http:// proxy for a login, or one that allows this IP without a login")


def _egress(raw: str) -> str:
    if raw not in ("direct", "proxy"):
        raise ValueError("must be direct or proxy")
    return raw


def _directory(raw: str) -> str:
    """The address a proxy directory's listing is read from (box/proxy_directory.py)."""
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("must be an http:// or https:// address")
    return raw


def _proxy(raw: str) -> str:
    """A proxy URL, http:// when it names no scheme. A SOCKS proxy cannot take a login:
    Chrome sends none and the relay that adds one speaks HTTP."""
    proxy = raw if "://" in raw else f"http://{raw}"
    proxy_needs_relay(proxy)
    return proxy


def _not_negative_float(raw: str) -> float:
    value = float(raw)
    if value < 0:
        raise ValueError("cannot be below 0")
    return value


_BOX_VARIABLES = {
    "data_dir": ("STEALTHBOX_DATA", Path),
    "persona": ("STEALTHBOX_PERSONA", str),
    "display_size": ("STEALTHBOX_DISPLAY_SIZE", _display_size),
    "fingerprint_seed": ("STEALTHBOX_FINGERPRINT_SEED", _seed),
    "proxy": ("STEALTHBOX_PROXY", _proxy),
    "default_egress": ("STEALTHBOX_DEFAULT_EGRESS", _egress),
    "proxy_directory": ("STEALTHBOX_PROXY_DIRECTORY", _directory),
    "rest_seconds": ("STEALTHBOX_REST_SECONDS", _not_negative_float),
    "ready_browser": ("STEALTHBOX_READY_BROWSER", _switch),
    "geoip_timeout_seconds": ("STEALTHBOX_GEOIP_TIMEOUT_SECONDS", _positive_float),
    "udp_answer": ("STEALTHBOX_UDP_ANSWER", _switch),
    "tcp_fingerprint": ("STEALTHBOX_TCP_FINGERPRINT", str),
    "egress_table": ("STEALTHBOX_EGRESS_TABLE", Path),
    "cache_dir": ("STEALTHBOX_CACHE_DIR", Path),
    "api_port": ("STEALTHBOX_API_PORT", int),
    "container_timezone": ("TZ", str),
}
