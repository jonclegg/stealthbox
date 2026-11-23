"""The persona: what a page measures of the machine, as the config the core reads on
descriptor 3.

The macOS and Windows personas are real machines from Fury's catalogue
(personas/personas.json, made by `cargo run -p fury-shared --example catalogue` in
Fury). One is chosen among those whose screen is the box's display, so the screen a
page measures is the one the window is really on, and the seed picks among them, so a
profile keeps its machine across restarts.

The Linux persona is no catalogue machine: it is this machine, presenting as the Linux
Chrome it is, with only what the core cannot know about itself configured.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from stealthbox.agent import input as human_input

PERSONAS = Path(__file__).resolve().parent / "personas" / "personas.json"
# What Fury's catalogue persona does not carry and a real Mac reports: WebGL2 limits,
# shader precision, the WebGL2 extension list and the voice list, measured from Chrome
# on an Apple Silicon Mac. Without them the container's software renderer and empty
# voice list show through (read by patches 0034, 0042). The Windows and Linux personas
# take Chrome's network voices from it too.
MAC_MEASURED = Path(__file__).resolve().parent / "personas" / "mac-measured.json"

# The voices Windows 11 installs for US English, as Chrome names them (voiceURI is the
# name). The stock set, not yet measured from Chrome on a Windows PC.
WINDOWS_SYSTEM_VOICES = ["Microsoft David - English (United States)",
                         "Microsoft Mark - English (United States)",
                         "Microsoft Zira - English (United States)"]
# The Chrome the core is: built from the 156.0.8078.47 tag, which is Chrome's stable
# release itself, so the version every persona presents is the core's own. (A core
# built from a beta, 155.0.8059.12, claimed a stable build, and a bot-check vendor
# blocked it by exact version.)
CHROME_FULL_VERSION = "156.0.8078.47"
# Chrome's brand list for its major version: the GREASE brand and the order are
# derived from the major (components/embedder_support/user_agent_utils.cc). Measured
# from Google Chrome 156 on Linux.
CHROME_BRANDS = {"156": [("Not:A-Brand", "8"), ("Chromium", None), ("Google Chrome", None)]}
# WebGPU subgroup widths (min, max) per persona GPU vendor, read by patch 0043 in place
# of SwiftShader's 4. Apple measured (M-series, Chrome 154); NVIDIA is its fixed 32-wide
# warp; AMD (RDNA wave32/wave64) and Intel (SIMD8 to SIMD32) are their hardware ranges,
# not measured.
SUBGROUP_SIZES = {"apple": (32, 32), "nvidia": (32, 32), "amd": (32, 64), "intel": (8, 32)}
# Codecs VideoToolbox decodes in hardware per Apple chip generation: H.264, HEVC and
# VP9 on all of them, AV1 from M3 on (measured on an M5: all four).
APPLE_HARDWARE_DECODERS = {"M1": ["h264", "hevc", "vp9"], "M2": ["h264", "hevc", "vp9"],
                           "M3": ["h264", "hevc", "vp9", "av1"], "M4": ["h264", "hevc", "vp9", "av1"],
                           "M5": ["h264", "hevc", "vp9", "av1"]}
# PCI vendor IDs of the GPUs the catalogue has WebGPU adapters for.
PCI_VENDORS = {"0x8086": "intel", "0x1002": "amd", "0x10de": "nvidia"}
# Intel device IDs of gen-9 chips (Skylake to Comet Lake, Apollo Lake and Gemini Lake:
# HD/UHD 5xx and 6xx, Iris 5xx and 6xx) by their first two hex digits; later chips are Xe.
INTEL_GEN9_DEVICE_PREFIXES = ("0x19", "0x59", "0x5a", "0x31", "0x3e", "0x87", "0x9b")

# Chrome's default fonts per generic family, as Chrome on a Mac has them. Linux Chrome
# takes cursive and fantasy from its own defaults (Comic Sans MS, Impact) rather than
# fontconfig, so mac-fonts.conf cannot reach them. Measured against Chrome 154 on macOS
# with the same fonts: cursive is Apple Chancery, fantasy Papyrus.
MAC_DEFAULT_FONTS = {"standard": "Times", "serif": "Times", "sansserif": "Helvetica",
                     "fixed": "Menlo", "cursive": "Apple Chancery", "fantasy": "Papyrus"}
# Chrome on Windows's defaults differ from Linux Chrome's only in the fixed font
# (chrome/app/resources/locale_settings_win.grd), which Linux leaves to fontconfig's
# monospace.
WINDOWS_DEFAULT_FONTS = {"fixed": "Courier New"}

# The Linux persona's desktop: a 25 px top panel, as XFCE draws on a Linux laptop
# (_NET_WORKAREA 0, 25, 1920, 1055), where the window maximizes under it.
LINUX_PANEL_HEIGHT = 25

# What llvmpipe cannot offer and the HD 520 does: 16 and 2 samples besides 8 and 4
# (measured, Chrome 156). Patches 0034, 0053 and 0055 report these and allocate what
# the driver has.
INTEL_LLVMPIPE_GPU = {"webgl2Params": {"MAX_SAMPLES": "16"},
                      "renderbufferSampleCounts": ["16", "8", "4", "2"]}
# The HD 520's video engine as Google Chrome 156 uses it through VA-API on that
# laptop's desktop (measured): H.264 and HEVC decode in hardware (power-efficient,
# HEVC playable), nothing encodes in hardware, and WebRTC receives what the hardware
# decoder adds after the software codecs, H.264 High and H.265 Main. The container has
# no VA-API device, so canPlayType said "" for HEVC and WebRTC listed 19 receive codecs
# where the desktop lists 22.
INTEL_LLVMPIPE_MEDIA = {"hevc": True, "hardwareDecoders": ["h264", "hevc"], "hardwareEncoders": []}
INTEL_LLVMPIPE_WEBRTC = {"decoderFormats": [
    "H264;level-asymmetry-allowed=1;packetization-mode=1;profile-level-id=64001f",
    "H264;level-asymmetry-allowed=1;packetization-mode=0;profile-level-id=64001f",
    "H265;level-id=180;profile-id=1;tier-flag=0;tx-mode=SRST"]}

MASK64 = (1 << 64) - 1

# How the browser draws: on the host's GPU, on the image's llvmpipe patched to draw as
# an Intel HD 520 (the Linux persona without a GPU, amd64), or in SwiftShader.
GPU, INTEL_LLVMPIPE, SWIFTSHADER = "gpu", "intel-llvmpipe", "swiftshader"


class PersonaError(Exception):
    """No persona can be made for this box as it is set up."""


@dataclass(frozen=True)
class HostGpu:
    vendor: str   # PCI vendor id, "0x8086"
    device: str   # PCI device id, "0x5916"


@dataclass(frozen=True)
class Host:
    """What the persona takes from the machine the box runs on."""
    machine: str                     # os.uname().machine: "x86_64" or "aarch64"
    gpu: HostGpu | None              # the render node the container was given
    font_families: frozenset[str]    # the families the image's font packages installed

    @classmethod
    def detect(cls, render_node: Path, fonts: Path) -> Host:
        return cls(os.uname().machine, detect_gpu(render_node), frozenset(image_font_families(fonts)))


def detect_gpu(render_node: Path) -> HostGpu | None:
    """The GPU behind the render node the container was given, by its PCI ids."""
    if not render_node.exists():
        return None
    device = Path("/sys/class/drm") / render_node.name / "device"
    return HostGpu((device / "vendor").read_text().strip(), (device / "device").read_text().strip())


@dataclass(frozen=True)
class Catalogue:
    personas: list[dict]
    measured: dict

    @classmethod
    def load(cls, personas: Path = PERSONAS, measured: Path = MAC_MEASURED) -> Catalogue:
        return cls(json.loads(personas.read_text()), json.loads(measured.read_text()))


@dataclass(frozen=True)
class Request:
    platform: str                    # "windows", "macos" or "linux"
    seed: str
    display: tuple[int, int]
    timezone: str
    locale: str
    geolocation: dict | None         # where the exit IP is, when it is a public one
    proxied: bool
    udp_answered: bool               # WebRTC behind the proxy is answered in the box


@dataclass(frozen=True)
class Persona:
    name: str                        # the catalogue machine's id, or "linux"
    config: dict                     # handed to the core on descriptor 3
    desktop: dict                    # the screen whose available area the window fills
    rendering: str                   # GPU, INTEL_LLVMPIPE or SWIFTSHADER
    default_fonts: dict              # Chrome's default-font preferences


# Fury's sub-seed, from shared-rs/src/persona.rs (mix, sub_seed), so a profile gets the
# same noise here as it would from Fury's own agent.
def mix(z: int) -> int:
    z = (z + 0x9E3779B97F4A7C15) & MASK64
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK64
    return z ^ (z >> 31)


def sub_seed(seed: int, purpose: str) -> int:
    h = seed
    for byte in purpose.encode():
        h = mix(h ^ byte)
    return mix(h) & 0x7FFFFFFF


def seed_number(seed: str) -> int:
    """The seed as the number Fury's derivation takes. A seed is any word of letters,
    digits, - and _: int() of a word stopped the browser from starting. A number stays
    that number, so a profile keeps its machine; a word is hashed to one."""
    if re.fullmatch(r"-?\d+", seed):
        return int(seed)
    return int.from_bytes(hashlib.sha256(seed.encode()).digest()[:8], "big")


def chrome_brands(full_version: str) -> tuple[list[str], list[str]]:
    """The brands and fullVersionList client hints Google Chrome gives at this version."""
    major = full_version.split(".")[0]
    if major not in CHROME_BRANDS:
        raise PersonaError(f"add Chrome {major}'s brand list to CHROME_BRANDS")
    brands = [f"{brand}/{grease or major}" for brand, grease in CHROME_BRANDS[major]]
    full = [f"{brand}/{f'{grease}.0.0.0' if grease else full_version}" for brand, grease in CHROME_BRANDS[major]]
    return brands, full


def languages_for(locale: str) -> list[str]:
    language = locale.split("-")[0]
    if language == "en":
        return [locale, "en"] if locale != "en" else ["en-US", "en"]
    return [locale, language, "en-US", "en"]


def rendering_for(platform: str, host: Host) -> str:
    """The Windows persona always draws in SwiftShader; the macOS persona on the host's
    GPU when the container has one; the Linux persona on the GPU, else on the Intel
    llvmpipe on amd64 (the datacenter hosts), else in SwiftShader."""
    if platform == "windows":
        return SWIFTSHADER
    if host.gpu is not None:
        return GPU
    if platform == "linux" and host.machine == "x86_64":
        return INTEL_LLVMPIPE
    return SWIFTSHADER


def choose_machine(catalogue: Catalogue, platform: str, seed: int, display: tuple[int, int]) -> dict:
    wanted_os = {"macos": "macOS", "windows": "Windows"}[platform]
    width, height = display
    matching = [
        persona for persona in catalogue.personas
        if persona["os"] == wanted_os
        and round(persona["screen"]["width"] * persona["screen"]["devicePixelRatio"]) == width
        and round(persona["screen"]["height"] * persona["screen"]["devicePixelRatio"]) == height
    ]
    if not matching:
        raise PersonaError(f"no {wanted_os} persona has a {width}x{height} screen; "
                           "set STEALTHBOX_DISPLAY_SIZE to one that a catalogue persona has")
    # Weighted by how common the machine is, as Fury's own pick is.
    point = (mix(seed) % 1_000_000) / 1_000_000 * sum(persona["weight"] for persona in matching)
    for persona in matching:
        point -= persona["weight"]
        if point < 0:
            return persona
    return matching[-1]


def host_gpu_adapter(catalogue: Catalogue, gpu: HostGpu) -> dict:
    """The catalogue's WebGPU adapter for the host GPU's maker and generation.

    WebGPU runs on that GPU (Dawn on Mesa's Vulkan driver), and takes the adapter a
    Windows PC with the same kind of GPU presents: its vendor, architecture, features
    and limits, where Mesa's own adapter would present Linux (an rgba8unorm canvas
    format, among others).
    """
    vendor = PCI_VENDORS.get(gpu.vendor)
    if vendor is None:
        raise PersonaError(f"no catalogue WebGPU adapter for GPU vendor {gpu.vendor}")
    personas = sorted(catalogue.personas, key=lambda persona: -persona["weight"])
    adapters = [persona["config"]["gpu"]["webgpu"] for persona in personas
                if persona["config"]["gpu"].get("webgpu", {}).get("vendor") == vendor]
    if vendor == "intel":
        gen9 = gpu.device.startswith(INTEL_GEN9_DEVICE_PREFIXES)
        adapters = [adapter for adapter in adapters if (adapter["architecture"] == "gen-9") == gen9]
    return copy.deepcopy(adapters[0])


def apple_chip(config: dict) -> str:
    """The persona's Apple chip generation ("M1" ... "M5") from its WebGL renderer."""
    renderer = config["gpu"]["webglParams"]["UNMASKED_RENDERER_WEBGL"]
    match = re.search(r"Apple (M\d)", renderer)
    if not match:
        raise PersonaError(f"not an Apple renderer: {renderer}")
    return match.group(1)


def image_font_families(fonts: Path) -> set[str]:
    """Families the image's own font packages installed (the Linux ones: Liberation,
    WenQuanYi, ...) that neither persona's machine has; a Mac host's own fonts are
    mounted elsewhere. Measured: Liberation Sans rendered in a macOS profile without this.

    fc-scan reads the files themselves: for the macOS persona mac-fonts.conf rejects
    these from fontconfig, and fc-list then lists none of them. Chrome on Linux still
    answers a request for one with its metric-compatible stand-in (Liberation Sans gets
    Arial), so a page found them present unless hidden.
    """
    listing = subprocess.run(["fc-scan", "--format", "%{family}\n", str(fonts)],
                             capture_output=True, text=True, check=True).stdout
    families = set()
    for line in listing.splitlines():
        families.update(name.strip() for name in line.split(",") if name.strip())
    # Not files in the image: Chrome on Linux answers these croscore names with their
    # metric-compatible counterparts (Arial, Times New Roman, Courier New), so they
    # measured as present with the Mac's own fonts mounted.
    return families | {"Arimo", "Tinos", "Cousine"}


def network_voices(catalogue: Catalogue) -> list[str]:
    """Google Chrome's network voices, the same 19 on every desktop (measured on a Mac
    and on Ubuntu), in the persona's "name\\tlang\\tlocal\\tdefault\\turi" form."""
    return [voice for voice in catalogue.measured["speech"]["syntheticVoices"] if voice.split("\t")[2] == "0"]


def set_webrtc_policy(config: dict, request: Request) -> None:
    """WebRTC's UDP only through the proxy when there is one (patch 0070 reads
    webrtc.ipHandlingPolicy). Fury's catalogue gives every persona
    disable_non_proxied_udp, which leaves WebRTC no UDP candidate unless a proxy carries
    it. Without a proxy that is a WebRTC that finds nothing at all, which no real Chrome
    has (CreepJS: "blocked"; pixelscan's scan never finished). With one, an HTTP proxy
    carries no UDP, so without the policy WebRTC asks STUN straight from the host and
    hands the page the host's own address: a proxied datacenter box showed pages the
    datacenter IP behind the residential one. With the policy it gathers no candidates,
    which home Chrome never does; where the box answers this browser's UDP with the
    proxy's exit IP (udp_answer, which also drops whatever else would leave without the
    proxy), WebRTC keeps Chrome's default policy and gathers what a home machine does."""
    webrtc = config.setdefault("webrtc", {})
    if request.proxied and not request.udp_answered:
        webrtc["ipHandlingPolicy"] = "disable_non_proxied_udp"
    else:
        webrtc.pop("ipHandlingPolicy", None)


def linux_config(request: Request, host: Host, catalogue: Catalogue) -> dict:
    """Linux Chrome as it runs here. What the core cannot know about itself: that Google
    Chrome's brands and stable version are the ones to present (it is built as
    Chromium), the translate service and network voices Google Chrome has, the
    desktop's audio rate, and the locale and position of the exit IP. Everything else is
    the machine's own; the fonts are a stock Ubuntu desktop's (linux-fonts.conf).

    Measured against Google Chrome 156 on an Ubuntu desktop: platform "Linux" with an
    empty platform version.
    """
    brands, full_version_list = chrome_brands(CHROME_FULL_VERSION)
    config = {
        "schema_version": 1,
        "locale": {"timezone": request.timezone, "locale": request.locale},
        "navigator": {"languages": languages_for(request.locale)},
        "clientHints": {
            "architecture": {"x86_64": "x86", "aarch64": "arm"}[host.machine],
            "bitness": "64",
            "brands": brands,
            "formFactors": ["Desktop"],
            "fullVersion": CHROME_FULL_VERSION,
            "fullVersionList": full_version_list,
            "mobile": False,
            "model": "",
            "platform": "Linux",
            "platformVersion": "",
            "wow64": False,
        },
        "translate": {"serviceAvailable": True},
        # Chrome on Linux has no system voices (no speech-dispatcher), only its network
        # ones, the first the default; patch 0060 makes them speak.
        "speech": {"syntheticVoices": network_voices(catalogue)},
        # A desktop's sound server runs at 48 kHz with a 512-frame quantum; the
        # container's dummy device ran at 44.1 kHz (measured against a Linux laptop).
        "audio": {"sampleRate": 48000, "baseLatency": 512 / 48000},
    }
    if request.geolocation is not None:
        config["geolocation"] = dict(request.geolocation)
    if rendering_for("linux", host) == INTEL_LLVMPIPE:
        config["gpu"] = copy.deepcopy(INTEL_LLVMPIPE_GPU)
        config["media"] = copy.deepcopy(INTEL_LLVMPIPE_MEDIA)
        config["webrtc"] = copy.deepcopy(INTEL_LLVMPIPE_WEBRTC)
    set_webrtc_policy(config, request)
    return config


def catalogue_config(machine: dict, request: Request, host: Host, catalogue: Catalogue) -> dict:
    """A catalogue machine, with what the box knows better than the catalogue."""
    seed = seed_number(request.seed)
    config = copy.deepcopy(machine["config"])
    config["locale"] = {"timezone": request.timezone, "locale": request.locale}
    config["navigator"]["languages"] = languages_for(request.locale)
    # The Device-Memory header comes from this machine's memory, not the persona: with
    # the persona's value in JS the two disagreed (header 16, JS 8). Chrome 155 no longer
    # caps either at 8 (a real Mac answers 32 on both).
    del config["navigator"]["deviceMemory"]
    # Canvas noise only. clientRects noise moves element boxes off the 1/64 px grid every
    # real Chrome layout lands on (measured: 224.9845 against 224.9844). Audio noise turns
    # the host's real audio fingerprint, which is the one every machine of its CPU family
    # answers, into a value no machine answers: without it the container gives
    # 124.0434748024636, exactly Chrome on an M-series Mac.
    config["noise"] = {"canvasSeed": sub_seed(seed, "canvas")}
    config["noise"]["deviceIdSalt"] = sub_seed(seed, "deviceId")
    # The catalogue's chrome height is the persona machine's toolbar (87 px on a Mac),
    # but mouse events land under this window's own toolbar (89 px): every event's
    # screenY - clientY sat 2 px off window.screenY + outerHeight - innerHeight, and the
    # maximized window came up 2 px short of availHeight. Pages without input never saw
    # it; a bot-check vendor challenged every run that moved the mouse. Without the delta
    # the core reports the real window.
    del config["screen"]["chromeHeightDelta"]
    config["fontsHidden"] = sorted(set(config["fontsHidden"]) | host.font_families)
    # Fury's derivation writes [], and Chrome on a desktop answers ["Desktop"]: measured
    # against a stock Chrome 146 on the same page.
    config["clientHints"]["formFactors"] = ["Desktop"]
    # Google Chrome has a translate service, and with it Blink gives <a> its
    # hrefTranslate (patch 0054); the core has no Google API keys and no service
    # (measured: HTMLAnchorElement has 33 members on a Mac, 32 without).
    config["translate"] = {"serviceAvailable": True}
    # A mouse wheel notch scrolls 40 px in Chrome on a Mac and 100 on Windows (patch
    # 0056), where X11's is 120: wheelDeltaY / deltaY was -1, Linux's. The agent's own
    # scrolling counts in the same notches.
    config["input"] = {"wheelNotchPixels": human_input.notch_pixels(config["navigator"]["platform"])}
    # The catalogue captured its machines on an older Chrome; they present the core's.
    config["clientHints"]["brands"], config["clientHints"]["fullVersionList"] = chrome_brands(CHROME_FULL_VERSION)
    config["clientHints"]["fullVersion"] = CHROME_FULL_VERSION
    config["navigator"]["userAgent"] = re.sub(r"Chrome/\d+\.0\.0\.0", f"Chrome/{CHROME_FULL_VERSION.split('.')[0]}.0.0.0",
                                              config["navigator"]["userAgent"])
    if request.geolocation is not None:
        config["geolocation"] = dict(request.geolocation)

    # The macOS persona on a host whose GPU the container was given renders on that
    # GPU, as the Linux persona does, and names the GPU it renders on.
    on_gpu = rendering_for(request.platform, host) == GPU
    if request.platform == "macos":
        measured = catalogue.measured
        config["gpu"].update(copy.deepcopy(measured["gpu"]))
        config.setdefault("speech", {}).update(copy.deepcopy(measured["speech"]))
        # What Chrome on a Mac answers and a Linux host does not (patches 0045-0048,
        # 0051), measured against Chrome 154 on an M5 Mac: text set as CoreText sets
        # it, macOS system colors, HEVC and the hardware codecs VideoToolbox has, Touch
        # ID and passkeys, a Bluetooth radio, the Mac US keyboard's ISO key, and
        # BarcodeDetector.
        config["text"] = {"rendering": "mac"}
        config["systemColors"] = copy.deepcopy(measured["systemColors"])
        # No hardware encoders: claiming VideoToolbox's h264 and hevc made
        # isConfigSupported say yes and then encoding a frame fail, which proves the
        # claim false. Without the claim, h264 encodes in software.
        config["media"] = {"hevc": True,
                           "hardwareDecoders": APPLE_HARDWARE_DECODERS[apple_chip(config)],
                           "hardwareEncoders": []}
        config["webauthn"] = copy.deepcopy(measured["webauthn"])
        config["bluetooth"] = {"available": True}
        config["keyboard"] = {"layoutOverrides": copy.deepcopy(measured["keyboardLayoutOverrides"])}
        config["barcodeDetector"] = {"formats": copy.deepcopy(measured["barcodeFormats"])}
        # VideoToolbox's H.264 High and H.265, which Chrome on a Mac lists after its
        # software codecs; a WebRTC offer numbers its payload types from the list.
        config["webrtc"].update(encoderFormats=copy.deepcopy(measured["webrtcEncoderFormats"]),
                                decoderFormats=copy.deepcopy(measured["webrtcDecoderFormats"]))
        # Chrome's own tier rule (content/browser/cpu_performance): an M-series chip
        # with 8 or more cores is "ultra" (4), else it goes by core count.
        cores = config["navigator"]["hardwareConcurrency"]
        config["navigator"]["cpuPerformance"] = 4 if cores >= 8 else 3 if cores >= 5 else 2
        # On a host GPU, WebGPU names the same maker as WebGL: an Apple adapter beside
        # WebGL's Intel renderer contradicted itself (BrowserScan, Pixelscan,
        # Fingerprint's tampering, the detector's `WebGPU vs WebGL`). Chrome 154 on an
        # Apple GPU also offers subgroup-size-control, which the catalogue's Apple list
        # predates.
        if on_gpu:
            config["gpu"]["webgpu"] = host_gpu_adapter(catalogue, host.gpu)
        elif "webgpu" in config["gpu"]:
            config["gpu"]["webgpu"]["features"] = copy.deepcopy(measured["webgpuFeatures"])
    else:
        # Windows core fonts' regular faces have their family names as full names, so
        # local("Arial") answers there; here only a stand-in has it (patch 0057).
        config["fontsLocalStandIns"] = True
        # The container has no voices, and a persona without a list answers none
        # (CreepJS: "blocked"). Chrome on Windows lists the system voices, the first the
        # default, then Chrome's network voices, which are the Mac's.
        system = [f"{name}\ten-US\t1\t{int(index == 0)}\t{name}" for index, name in enumerate(WINDOWS_SYSTEM_VOICES)]
        config["speech"] = {"syntheticVoices": system + network_voices(catalogue)}
    set_webrtc_policy(config, request)
    # The adapter a hardware GPU presents (patch 0043); without a GPU the core's adapter
    # is SwiftShader, which says it is a fallback adapter with 4-wide subgroups and
    # prefers rgba8unorm, the Linux canvas format. Macs and Windows PCs prefer
    # bgra8unorm. One catalogue machine has no WebGPU at all.
    if "webgpu" in config["gpu"]:
        webgpu = config["gpu"]["webgpu"]
        # Features and limits are the persona's narrowed to what the real adapter can
        # grant (patch 0032), SwiftShader without a GPU and the host GPU's Vulkan driver
        # with one: requestDevice() asking for all of them succeeds, as on a real
        # machine. SwiftShader lacks shader-f16 (and, for an Apple persona,
        # dual-source-blending, primitive-index and the texture tiers), and caps 2D
        # textures at 8192 and buffers at 1 GiB.
        webgpu["isFallbackAdapter"] = False
        webgpu["preferredCanvasFormat"] = "bgra8unorm"
        webgpu["subgroupMinSize"], webgpu["subgroupMaxSize"] = SUBGROUP_SIZES[webgpu["vendor"]]
    # Its Apple renderer string over Mesa's (or SwiftShader's) drawing failed one
    # vendor's device check on two retail sites every time; with the GPU's own name it
    # passed, and another vendor's sites still did.
    if on_gpu:
        del config["gpu"]["webglParams"]["UNMASKED_RENDERER_WEBGL"]
        del config["gpu"]["webglParams"]["UNMASKED_VENDOR_WEBGL"]
    return config


def assemble(request: Request, host: Host, catalogue: Catalogue) -> Persona:
    rendering = rendering_for(request.platform, host)
    if request.platform == "linux":
        width, height = request.display
        desktop = {"width": width, "height": height, "devicePixelRatio": 1, "availLeft": 0,
                   "availTop": LINUX_PANEL_HEIGHT, "availWidth": width, "availHeight": height - LINUX_PANEL_HEIGHT}
        return Persona("linux", linux_config(request, host, catalogue), desktop, rendering, {})
    machine = choose_machine(catalogue, request.platform, seed_number(request.seed), request.display)
    config = catalogue_config(machine, request, host, catalogue)
    default_fonts = MAC_DEFAULT_FONTS if request.platform == "macos" else WINDOWS_DEFAULT_FONTS
    return Persona(machine["id"], config, copy.deepcopy(config["screen"]), rendering, dict(default_fonts))
