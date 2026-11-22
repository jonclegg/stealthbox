"""Write tests/unit/box_fixtures/persona_cases.json.gz: what Stealthbox 1's launch chain
gave Chrome for a table of seeds, display sizes and hosts, so the box's persona code is
held to it.

    .venv/bin/python tests/support/box/make_persona_fixtures.py <stealthbox 1 checkout>

It runs the checkout's own code: cdp-server's argument assembly (build_args, and the
base and global arguments the image passed) feeding image/launch-browser's main(), with
only the host around them replaced: the persona files are the checkout's, the host's
architecture, GPU and installed font families are set per case, GeoIP's place is a
fixed answer, and the final exec, the descriptor handoff and openbox are captured.

Each case stores the persona config, Chrome's arguments (raw, and with the three
changes the box makes on purpose, see NORMALIZED), the profile's Preferences, the GPU
cache marker, the desktop margins, the library path and the rewritten openbox rc.xml.
"""

from __future__ import annotations

import copy
import gzip
import importlib.machinery
import importlib.util
import json
import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURE = HERE.parent.parent / "unit" / "box_fixtures" / "persona_cases.json.gz"

# Families fc-scan finds under the image's /usr/share/fonts, a fixed stand-in list.
IMAGE_FONT_FAMILIES = ["DejaVu Sans", "DejaVu Sans Mono", "DejaVu Serif", "Droid Sans Fallback", "FreeSans",
                       "IPAGothic", "Liberation Mono", "Liberation Sans", "Liberation Sans Narrow",
                       "Liberation Serif", "Noto Color Emoji", "Noto Sans", "Noto Sans CJK JP", "Noto Serif",
                       "Selawik", "Ubuntu", "WenQuanYi Zen Hei"]
# What GeoIP places a public exit IP at.
GEOLOCATION = {"latitude": 40.7143, "longitude": -74.006, "accuracy": 20000.0}

# The arguments the box leaves out on purpose, compared with Stealthbox 1:
# --disable-dev-shm-usage (the container's /dev/shm is 2 GB), the second copy of
# --ignore-gpu-blocklist, and feature switches with an empty list.
EMPTY_SWITCHES = ("--enable-features=", "--disable-features=", "--disable-blink-features=")
# What the box adds on purpose: after SwiftShader's Vulkan, --disable-vulkan-surface (its
# X11 swapchain left the window blank on the display, which Stealthbox 1 never read).
ADDED_AFTER = {"--use-vulkan=swiftshader": "--disable-vulkan-surface"}


def normalized(arguments: list[str]) -> list[str]:
    kept, seen_blocklist = [], False
    for argument in arguments:
        if argument == "--disable-dev-shm-usage" or argument in EMPTY_SWITCHES:
            continue
        if argument == "--ignore-gpu-blocklist":
            if seen_blocklist:
                continue
            seen_blocklist = True
        kept.append(argument)
        if argument in ADDED_AFTER:
            kept.append(ADDED_AFTER[argument])
    return kept


GPUS = {
    "intel-gen9": ("0x8086", "0x5916"),
    "intel-xe": ("0x8086", "0x9a49"),
    "amd": ("0x1002", "0x73bf"),
    "nvidia": ("0x10de", "0x2504"),
}


def cases() -> list[dict]:
    found = []

    def add(**case):
        base = dict(machine="x86_64", gpu=None, proxy_server=None, udp_answered=False,
                    timezone="America/New_York", locale="en-US", exit_ip="8.8.8.8")
        found.append({**base, **case})

    for size in ("1920x1080", "1366x768", "2560x1440", "1536x864"):
        for seed in ("12345", "56492", "1", "99999", "my-seed_01", "-7"):
            add(platform="windows", seed=seed, display_size=size)
    add(platform="windows", seed="40001", display_size="1920x1080", locale="de-DE", timezone="Europe/Berlin",
        exit_ip="192.168.1.5")
    add(platform="windows", seed="40002", display_size="1920x1080", proxy_server="http://127.0.0.1:41234",
        exit_ip="1.1.1.1", locale="ja-JP", timezone="Asia/Tokyo")
    add(platform="windows", seed="40003", display_size="1920x1080", proxy_server="socks5://203.0.113.5:1080",
        udp_answered=True, exit_ip=None)
    for size in ("2880x1800", "3456x2234", "3024x1964", "2940x1912", "3420x2224"):
        for seed in ("12345", "56492", "777", "word-seed"):
            add(platform="macos", seed=seed, display_size=size)
    for gpu in GPUS:
        add(platform="macos", seed="12345", display_size="2880x1800", gpu=gpu)
        add(platform="macos", seed="31337", display_size="3456x2234", gpu=gpu, proxy_server="http://127.0.0.1:41234")
    add(platform="macos", seed="50005", display_size="2880x1800", locale="fr-FR", timezone="Europe/Paris",
        proxy_server="http://127.0.0.1:41234", udp_answered=True)
    for machine, gpu in (("x86_64", None), ("aarch64", None), ("x86_64", "intel-gen9"), ("x86_64", "amd")):
        for seed in ("12345", "8"):
            add(platform="linux", seed=seed, display_size="1920x1080", machine=machine, gpu=gpu)
    add(platform="linux", seed="60006", display_size="1920x1080", proxy_server="http://127.0.0.1:41234",
        locale="en-GB", timezone="Europe/London", exit_ip="81.2.69.142")
    add(platform="linux", seed="60007", display_size="1920x1080", proxy_server="http://127.0.0.1:41234",
        udp_answered=True)
    add(platform="linux", seed="60008", display_size="1920x1080", gpu="intel-gen9", exit_ip="10.1.2.3")
    return found


class Exec(Exception):
    """launch-browser reached the exec of the core."""


def load(checkout: Path):
    sys.path.insert(0, str(checkout / "serve"))
    from stealthbox_launcher import browser as old_browser  # noqa: PLC0415 - the checkout is only on the path now

    loader = importlib.machinery.SourceFileLoader("launch_browser", str(checkout / "image" / "launch-browser"))
    spec = importlib.util.spec_from_file_location("launch_browser", str(checkout / "image" / "launch-browser"),
                                                  loader=loader)
    launch_browser = importlib.util.module_from_spec(spec)
    loader.exec_module(launch_browser)
    return old_browser, launch_browser


def run_case(case: dict, checkout: Path, old_browser, launch_browser) -> dict:
    original_system = platform.system
    platform.system = lambda: "Linux"  # the image's host, which build_args branches on
    try:
        fingerprint = [f"--fingerprint={case['seed']}"]
        if case["platform"] != "windows":
            fingerprint.append(f"--fingerprint-platform={case['platform']}")
        if case["proxy_server"]:
            fingerprint.append(f"--proxy-server={case['proxy_server']}")
        if case["exit_ip"]:
            fingerprint.append(f"--fingerprint-webrtc-ip={case['exit_ip']}")
        chrome_args = old_browser.build_args(stealth_args=True, extra_args=fingerprint, timezone=case["timezone"],
                                             locale=case["locale"], headless=False)
    finally:
        platform.system = original_system
    global_args = ["--force-device-scale-factor=2"] if case["platform"] == "macos" else []
    base = ["--no-first-run", "--no-default-browser-check", "--disable-dev-shm-usage", "--metrics-recording-only",
            "--ignore-gpu-blocklist"]
    profile_marker = "/profile/default"
    with tempfile.TemporaryDirectory() as scratch:
        scratch = Path(scratch)
        profile = scratch / "profile"
        profile.mkdir()
        argv = base + chrome_args + global_args + ["--remote-debugging-port=5100",
                                                   "--remote-debugging-address=127.0.0.1",
                                                   f"--user-data-dir={profile}"]
        llvmpipe = scratch / "llvmpipe"
        llvmpipe.mkdir()
        (llvmpipe / "libEGL_mesa.so.0").write_text("")
        sysfs = scratch / "sys"
        render_node = scratch / "dev" / "renderD128"
        if case["gpu"]:
            render_node.parent.mkdir()
            render_node.write_text("")
            vendor, device = GPUS[case["gpu"]]
            (sysfs / "device").mkdir(parents=True)
            (sysfs / "device" / "vendor").write_text(vendor + "\n")
            (sysfs / "device" / "device").write_text(device + "\n")
        openbox_system = scratch / "openbox-system.xml"
        openbox_system.write_text((HERE / "openbox-rc.xml").read_text())
        openbox_user = scratch / "openbox" / "rc.xml"
        captured: dict = {}

        real_open = open

        def fake_open(path, *args, **kwargs):
            path = str(path)
            if path.startswith("/sys/class/drm/renderD128/"):
                path = str(sysfs / path.removeprefix("/sys/class/drm/renderD128/"))
            return real_open(path, *args, **kwargs)

        def hand_over(config):
            captured["config"] = copy.deepcopy(config)

        def reserve(screen):
            captured["screen"] = copy.deepcopy(screen)
            original_run = subprocess.run
            subprocess.run = lambda *args, **kwargs: None
            try:
                launch_browser.__dict__["_reserve_original"](screen)
            finally:
                subprocess.run = original_run

        def run_core(args, user_data_dir):
            captured["args"] = list(args)
            raise Exec

        class Uname:
            machine = case["machine"]

        environment = {"STEALTHBOX_DISPLAY_SIZE": case["display_size"], "PATH": "/usr/bin"}
        if case["udp_answered"]:
            environment["STEALTHBOX_WEBRTC_UDP"] = "answered"
        saved_environment = dict(os.environ)
        os.environ.clear()
        os.environ.update(environment)
        launch_browser.__dict__.setdefault("_reserve_original", launch_browser.reserve_persona_desktop)
        patches = {
            "PERSONAS": str(checkout / "browser" / "personas" / "personas.json"),
            "MAC_MEASURED": str(checkout / "browser" / "personas" / "mac-measured.json"),
            "GPU_RENDER_NODE": str(render_node),
            "INTEL_LLVMPIPE": str(llvmpipe),
            "OPENBOX_SYSTEM_CONFIG": str(openbox_system),
            "OPENBOX_CONFIG": str(openbox_user),
            "open": fake_open,
            "image_font_families": lambda: set(IMAGE_FONT_FAMILIES),
            "geolocation_for": lambda ip: dict(GEOLOCATION),
            "hand_over": hand_over,
            "reserve_persona_desktop": reserve,
            "run_core": run_core,
        }
        saved = {name: launch_browser.__dict__.get(name) for name in patches}
        launch_browser.__dict__.update(patches)
        original_uname = os.uname
        os.uname = lambda: Uname
        original_argv = sys.argv
        sys.argv = ["launch-browser", *argv]
        try:
            launch_browser.main()
            raise AssertionError("launch-browser returned without running the core")
        except Exec:
            pass
        finally:
            sys.argv = original_argv
            os.uname = original_uname
            for name, value in saved.items():
                if value is None:
                    launch_browser.__dict__.pop(name, None)
                else:
                    launch_browser.__dict__[name] = value
            library_path = os.environ.get("LD_LIBRARY_PATH")
            os.environ.clear()
            os.environ.update(saved_environment)

        preferences_path = profile / "Default" / "Preferences"
        marker = profile / "VulkanBackend"
        raw = [argument.replace(str(profile), profile_marker) for argument in captured["args"]]
        return {
            "case": case,
            "config": captured["config"],
            "old_chrome_arguments": raw,
            "chrome_arguments": normalized(raw),
            "preferences": json.loads(preferences_path.read_text()) if preferences_path.exists() else None,
            "vulkan_backend": marker.read_text() if marker.exists() else None,
            "desktop": captured["screen"],
            "library_path": library_path.replace(str(llvmpipe), "/opt/stealthbox/llvmpipe-intel")
            if library_path else None,
            "openbox_rc": openbox_user.read_text(),
        }


def main() -> None:
    checkout = Path(sys.argv[1]).resolve()
    old_browser, launch_browser = load(checkout)
    results = [run_case(case, checkout, old_browser, launch_browser) for case in cases()]
    payload = {"image_font_families": IMAGE_FONT_FAMILIES, "geolocation": GEOLOCATION, "cases": results}
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(FIXTURE, "wt") as handle:
        json.dump(payload, handle, sort_keys=True)
    print(f"{len(results)} cases written to {FIXTURE}")


if __name__ == "__main__":
    main()
