"""How the core is started for a persona: its arguments, its environment, the profile's
preferences and the window manager's desktop. All of it is done as root before the
launcher hands the core its config and drops to the browser user."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from stealthbox.box.persona import GPU, INTEL_LLVMPIPE, SWIFTSHADER, Persona

CORE = "/opt/fury/chrome"
# The user the core runs as (box/Dockerfile).
BROWSER_USER = "browser"
BROWSER_HOME = "/home/browser"
# Environment variables Chrome does not get: Stealthbox's own, and anything named like a secret.
SECRET_ENVIRONMENT = re.compile(r"^(STEALTHBOX_|COMPOSE_)|TOKEN|SECRET|PASSWORD|PASSWD|KEY", re.IGNORECASE)
# The image's llvmpipe patched to draw as a Linux laptop's Intel HD 520 does, which
# names itself that GPU; with the HD 520's PCI entry on the bus (box/intel-pci), Chrome,
# ANGLE and Skia take it for one.
INTEL_LLVMPIPE_LIBRARIES = Path("/opt/stealthbox/llvmpipe-intel")

# The core's own arguments, before the persona's.
BASE_ARGUMENTS = ["--no-first-run", "--no-default-browser-check", "--metrics-recording-only"]
INTEL_LLVMPIPE_ARGUMENTS = ["--use-gl=angle", "--use-angle=gl"]
# Arguments for a core rendering in SwiftShader: the Mac and Windows personas without a
# GPU, and the Linux persona off amd64.
SOFTWARE_GPU_ARGUMENTS = [
    # No GPU in the container: WebGL comes from SwiftShader, which Chromium no longer
    # falls back to on its own.
    "--enable-unsafe-swiftshader",
    # SwiftShader-backed 2D canvas spends ~300 ms on a page's first draw and toDataURL
    # (measured; 2 ms in software), and a bot-check vendor times exactly that.
    "--disable-accelerated-2d-canvas",
]
# Arguments every persona's core gets.
COMMON_ARGUMENTS = [
    # One microphone, one speaker and one camera, as a laptop has. Labels stay empty
    # until a site is granted the permission, as they are on Chrome.
    "--use-fake-device-for-media-stream",
    "--fury-fp-fd=3",
    # Fills the persona's available area: under the menu bar and above the Dock on a
    # Mac, above the taskbar on Windows (openbox_config).
    "--start-maximized",
    # The core runs with --no-sandbox (the tarball has no setuid helper), and Chromium
    # answers it with an "unsupported command-line flag" bar that shrinks the page.
    # --test-type is the switch that suppresses that bar.
    "--test-type",
    # What Fury's agent passes: field-trial testing config force-enables features real
    # stable Chrome ships disabled (launcher.rs).
    "--disable-field-trial-config",
    # A permission prompt (location, notifications) is browser UI drawn over the page:
    # CDP screenshots leave it out and it takes the clicks meant for the page under it
    # (one site's location prompt covered its search box for a whole run). Show none;
    # patch 0058 leaves each unanswered, as a person who ignores the prompt does, so the
    # permission stays at "prompt".
    "--deny-permission-prompts",
    # Chrome stopped by a container restart offers "Restore pages?" in a bubble over the
    # top right of the page, the same unseen click trap (it covered a store's search
    # button for a whole run).
    "--hide-crash-restore-bubble",
]


@dataclass(frozen=True)
class Launch:
    """Where one browser runs: its profile, its CDP port, its display and its proxy."""
    profile: Path
    port: int
    display: str                 # ":99"
    locale: str
    proxy_server: str | None     # what Chrome is pointed at: the proxy, or the local relay


def arguments(persona: Persona, platform: str, launch: Launch) -> list[str]:
    """The core's command line for this persona (after the core's path)."""
    software = persona.rendering == SWIFTSHADER
    # On a GPU, Chrome's own blocklist applies, as it does on a desktop; the Intel
    # llvmpipe is taken for one.
    result = [*BASE_ARGUMENTS, *(["--ignore-gpu-blocklist"] if software else []), "--no-sandbox"]
    if launch.proxy_server:
        result.append(f"--proxy-server={launch.proxy_server}")
    result.append(f"--lang={launch.locale}")
    if platform == "macos":
        # Retina: the persona's 1440x900 screen at DPR 2 on a 2880x1800 display.
        result.append("--force-device-scale-factor=2")
    result += [f"--remote-debugging-port={launch.port}", "--remote-debugging-address=127.0.0.1",
               f"--user-data-dir={launch.profile}"]
    if platform == "linux":
        # None of the Mac and Windows switches: Linux Chrome has no Web Share or Web
        # Bluetooth, and without a GPU no WebGPU (SwiftShader's adapter calls itself a
        # fallback). Fonts, wheel and screen are this machine's.
        rendering = {GPU: [], INTEL_LLVMPIPE: INTEL_LLVMPIPE_ARGUMENTS, SWIFTSHADER: SOFTWARE_GPU_ARGUMENTS}
        return result + COMMON_ARGUMENTS + rendering[persona.rendering]
    # Linux Chromium leaves out APIs that Chrome on a Mac or Windows PC has, and a Mac
    # user agent without them is a Linux machine to anyone who looks. Measured in the
    # container: no navigator.share, canShare or bluetooth, no WebGPU adapter, no media
    # devices. Each comes back with its switch.
    features = ["Vulkan", "WebShare", "WebBluetooth"]
    # --enable-unsafe-webgpu also exposes WebGPU's experimental interfaces
    # (GPUResourceTable, GPUSubgroupMatrixConfig, writeTimestamp, multiDraw*), which no
    # stable Chrome has; the adapter stays without them (measured).
    blink_disabled = ["WebGPUExperimentalFeatures", "WebGPUExperimentalResourceTable"]
    blink_enabled = []
    color_profile = []
    if platform == "macos":
        # Chrome on a Mac has BarcodeDetector (macOS supplies the detector; patch 0048
        # answers its formats) and no Notification.image, which Blink ships only off the
        # Mac.
        blink_enabled.append("BarcodeDetector")
        # AAC encoding (MediaRecorder audio/mp4, AudioEncoder mp4a) is the platform's;
        # Chrome on a Mac has it (AudioToolbox), Linux keeps it off.
        features.append("PlatformAudioEncoder")
        blink_disabled.append("NotificationContentImage")
        # Every Mac laptop since 2016 has a P3 display; the container's is sRGB.
        color_profile = ["--force-color-profile=display-p3-d65"]
    result += [f"--enable-features={','.join(features)}", f"--disable-blink-features={','.join(blink_disabled)}"]
    if blink_enabled:
        result.append(f"--enable-blink-features={','.join(blink_enabled)}")
    # On a host GPU, Vulkan (WebGPU and Chrome's compositing) runs on it through Mesa,
    # and WebGL stays on ANGLE's OpenGL backend on the same GPU. On SwiftShader a WebGPU
    # compute pass took 68-100 ms where a Mac takes 0.5 ms, which no GPU is that slow
    # at; on a laptop's HD 520 it takes 4-7 ms (measured).
    result += color_profile + ["--enable-unsafe-webgpu", f"--use-vulkan={vulkan_backend(persona)}"]
    if software:
        # Compositing on SwiftShader's Vulkan presents nothing through its X11 swapchain:
        # the window stayed a flat grey on the display while CDP screenshots rendered the
        # page, so the agent's screenshots and the live view were blank (macOS persona,
        # arm64, 22.11.2026). Without VK_KHR_surface Chrome copies each frame to the window.
        result.append("--disable-vulkan-surface")
    return result + COMMON_ARGUMENTS + (SOFTWARE_GPU_ARGUMENTS if software else [])


def vulkan_backend(persona: Persona) -> str:
    return "native" if persona.rendering == GPU else "swiftshader"


def environment(base: Mapping[str, str], launch: Launch, persona: Persona) -> dict[str, str]:
    """The core's environment: the container's, less anything secret. The container's
    environment is .env, secrets included; Chrome runs pages and needs none of
    Stealthbox's settings, so they stay out of reach of /proc/self/environ."""
    result = {name: value for name, value in base.items() if not SECRET_ENVIRONMENT.search(name)}
    result.update(DISPLAY=launch.display, HOME=BROWSER_HOME, USER=BROWSER_USER, LOGNAME=BROWSER_USER)
    if persona.rendering == INTEL_LLVMPIPE:
        result["LD_LIBRARY_PATH"] = ":".join(filter(None, [str(INTEL_LLVMPIPE_LIBRARIES), base.get("LD_LIBRARY_PATH")]))
    return result


def check_rendering(persona: Persona, libraries: Path = INTEL_LLVMPIPE_LIBRARIES) -> None:
    if persona.rendering == INTEL_LLVMPIPE and not (libraries / "libEGL_mesa.so.0").is_file():
        raise RuntimeError(f"the Linux persona draws on the Intel llvmpipe, and {libraries} has none")


def prepare_profile(profile: Path, platform: str, persona: Persona) -> None:
    """Chrome's preferences, merged into the profile before it starts: the persona's
    default fonts, and Chrome's own password manager off on every persona: left on, it
    offered "Save password?" after each sign-in, a bubble over the page the agent and the
    bots driving the browser would have to get past. The session a sign-in leaves stays in
    the profile either way."""
    path = profile / "Default" / "Preferences"
    path.parent.mkdir(parents=True, exist_ok=True)
    preferences = json.loads(path.read_text()) if path.exists() else {}
    if persona.default_fonts:
        fonts = preferences.setdefault("webkit", {}).setdefault("webprefs", {}).setdefault("fonts", {})
        for family, font in persona.default_fonts.items():
            fonts[family] = {"Zyyy": font}
    preferences["credentials_enable_service"] = False
    preferences["credentials_enable_autosignin"] = False
    preferences.setdefault("profile", {})["password_manager_enabled"] = False
    path.write_text(json.dumps(preferences))
    if platform != "linux":
        clear_gpu_cache_on_backend_change(profile, vulkan_backend(persona))


def clear_gpu_cache_on_backend_change(profile: Path, backend: str) -> None:
    """Empty the profile's GPUPersistentCache when the Vulkan backend changes.

    The cache SwiftShader wrote crashed the GPU process on a Linux laptop's Intel GPU
    (exit 139, three times in 15 s), after which Chrome turned WebGL off: a copy of that
    laptop's profile reproduced it, and a fresh profile, or one with only the other GPU
    caches, ran clean. Native Vulkan on a cache native Vulkan wrote, and SwiftShader on
    that cache, ran clean as well.
    """
    marker = profile / "VulkanBackend"
    if marker.exists() and marker.read_text() == backend:
        return
    cache = profile / "GPUPersistentCache"
    if cache.exists():
        shutil.rmtree(cache)
    marker.write_text(backend)


def openbox_config(system_config: str, desktop: dict) -> str:
    """openbox's rc.xml with the persona's menu bar and Dock (taskbar, panel) as screen
    margins, one desktop, and nothing bound on the bare desktop or the keyboard.

    The window is then started maximized, which fills exactly the persona's available
    area. Maximized is the only state in which Linux Chrome draws no frame of its own:
    un-maximized it keeps a 4 px border, so the page started 4 px right of
    window.screenX while the persona reports outerWidth == innerWidth, and every mouse
    event's screenX disagreed with its window. Measured: events at +4, window at 0.
    """
    dpr = desktop["devicePixelRatio"]
    margins = {
        "top": desktop["availTop"],
        "left": desktop["availLeft"],
        "bottom": desktop["height"] - desktop["availTop"] - desktop["availHeight"],
        "right": desktop["width"] - desktop["availLeft"] - desktop["availWidth"],
    }
    block = "<margins>" + "".join(f"<{side}>{round(value * dpr)}</{side}>" for side, value in margins.items()) + "</margins>"
    config = _replace_once(r"<margins>.*?</margins>", block, system_config, "a <margins> block")
    # One desktop, and nothing bound on the bare desktop. A click that lands below the
    # window (off the page) puts the pointer there, and openbox's default wheel binding
    # then switches to an empty desktop: the window vanished from the display while
    # Chrome still reported it maximized, and every later click went nowhere (a whole
    # shard's Bing entries failed).
    config = _replace_once(r"(<desktops>.*?<number>)\d+(</number>)", r"\g<1>1\2", config, "<desktops><number>")
    config = _replace_once(r'<context name="Root">.*?</context>', '<context name="Root"></context>', config,
                           "a Root mouse context")
    # No openbox key bindings: the agent sends real keys, and openbox's defaults switch
    # desktops (C-A-arrows, W-F1..F4), hide every window (W-d) or close one (A-F4).
    config, count = re.subn(r"<keybind key=.*?</keybind>\s*", "", config, flags=re.S)
    if count == 0:
        raise RuntimeError("openbox's rc.xml has no key bindings to remove")
    return config


def _replace_once(pattern: str, replacement: str, text: str, what: str) -> str:
    result, count = re.subn(pattern, replacement, text, flags=re.S)
    if count != 1:
        raise RuntimeError(f"openbox's rc.xml has {count} of {what}, not one")
    return result


def write_atomically(path: Path, content: str) -> None:
    """Every display's openbox reads the one rc.xml, and session browsers start at the same
    time: written whole, so none reads it half-written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # A name of its own for each write: the launches are threads of one process, so a name
    # made from the process id was shared, and one write replaced another's half-written file.
    descriptor, partial = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(descriptor, "w") as handle:
        handle.write(content)
    os.chmod(partial, 0o644)
    os.replace(partial, path)
