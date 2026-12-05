"""The persona and Chrome's command line are what websites measure: for a table of
seeds, display sizes and hosts they must equal what the reference launch chain gave
Chrome. The expectations were made by running that code
(tests/support/box/make_persona_fixtures.py) and are stored in box_fixtures/."""

from __future__ import annotations

import gzip
import json
import subprocess
from pathlib import Path

import pytest

from stealthbox.box import chrome
from stealthbox.box.persona import (
    GPU, INTEL_LLVMPIPE, SWIFTSHADER, Catalogue, Host, HostGpu, PersonaError, Request, assemble, choose_machine,
    image_font_families, languages_for, mix, rendering_for, seed_number, sub_seed,
)

FIXTURES = json.loads(gzip.open(Path(__file__).parent / "box_fixtures" / "persona_cases.json.gz", "rt").read())
CASES = FIXTURES["cases"]
GPUS = {"intel-gen9": ("0x8086", "0x5916"), "intel-xe": ("0x8086", "0x9a49"),
        "amd": ("0x1002", "0x73bf"), "nvidia": ("0x10de", "0x2504")}
CATALOGUE = Catalogue.load()
PROFILE = Path("/profile/default")


def case_id(entry: dict) -> str:
    case = entry["case"]
    return "-".join(str(part) for part in (case["platform"], case["display_size"], case["seed"], case["machine"],
                                           case["gpu"] or "nogpu", "proxy" if case["proxy_server"] else "direct",
                                           "answered" if case["udp_answered"] else "", case["locale"]))


def made(entry: dict):
    case = entry["case"]
    host = Host(case["machine"], HostGpu(*GPUS[case["gpu"]]) if case["gpu"] else None,
                frozenset(FIXTURES["image_font_families"]))
    public = case["exit_ip"] is not None and not case["exit_ip"].startswith(("10.", "192.168."))
    width, height = (int(n) for n in case["display_size"].split("x"))
    request = Request(case["platform"], case["seed"], (width, height), case["timezone"], case["locale"],
                      dict(FIXTURES["geolocation"]) if public else None, proxied=case["proxy_server"] is not None,
                      udp_answered=case["udp_answered"])
    persona = assemble(request, host, CATALOGUE)
    launch = chrome.Launch(PROFILE, 5100, ":99", case["locale"], case["proxy_server"])
    return persona, launch


@pytest.mark.parametrize("entry", CASES, ids=case_id)
def test_the_persona_config_equals_the_reference_launchers(entry):
    persona, _ = made(entry)
    assert persona.config == entry["config"]
    assert persona.desktop == entry["desktop"]


@pytest.mark.parametrize("entry", CASES, ids=case_id)
def test_chromes_arguments_equal_the_reference_launch_chains(entry):
    persona, launch = made(entry)
    assert chrome.arguments(persona, entry["case"]["platform"], launch) == entry["chrome_arguments"]


@pytest.mark.parametrize("entry", CASES[:3] + CASES[-3:], ids=case_id)
def test_the_arguments_differ_from_the_reference_only_where_meant(entry):
    """Left out on purpose: --disable-dev-shm-usage (the box's /dev/shm is 2 GB), the
    second --ignore-gpu-blocklist and feature switches with an empty list. Added on
    purpose: --disable-vulkan-surface after SwiftShader's Vulkan."""
    old = entry["old_chrome_arguments"]
    dropped = list(old)
    for argument in entry["chrome_arguments"]:
        if argument != "--disable-vulkan-surface":
            dropped.remove(argument)
    assert set(dropped) <= {"--disable-dev-shm-usage", "--ignore-gpu-blocklist", "--enable-features=",
                            "--disable-features=", "--disable-blink-features="}


@pytest.mark.parametrize("entry", CASES, ids=case_id)
def test_the_profile_preferences_and_gpu_cache_marker_equal_the_reference(entry, tmp_path):
    persona, _ = made(entry)
    platform = entry["case"]["platform"]
    chrome.prepare_profile(tmp_path, platform, persona)
    preferences = json.loads((tmp_path / "Default" / "Preferences").read_text())
    marker = tmp_path / "VulkanBackend"
    assert (marker.read_text() if marker.exists() else None) == entry["vulkan_backend"]
    if platform == "linux":
        # The reference leaves Chrome's password manager on for the Linux persona; the box turns it off.
        assert entry["preferences"] is None
        assert preferences == {"credentials_enable_service": False, "credentials_enable_autosignin": False,
                               "profile": {"password_manager_enabled": False}}
    else:
        assert preferences == entry["preferences"]


@pytest.mark.parametrize("entry", CASES, ids=case_id)
def test_the_library_path_equals_the_reference(entry):
    persona, launch = made(entry)
    environment = chrome.environment({"PATH": "/usr/bin"}, launch, persona)
    assert environment.get("LD_LIBRARY_PATH") == entry["library_path"]


@pytest.mark.parametrize("entry", [CASES[0], *[case for case in CASES if case["case"]["platform"] != "windows"][:2],
                                   CASES[-1]], ids=case_id)
def test_the_openbox_desktop_equals_the_reference(entry):
    persona, _ = made(entry)
    system = (Path(__file__).parent.parent / "support" / "box" / "openbox-rc.xml").read_text()
    assert chrome.openbox_config(system, persona.desktop) == entry["openbox_rc"]


@pytest.mark.parametrize("platform", ["windows", "macos", "linux"])
def test_password_saving_is_off_on_every_persona(platform, tmp_path):
    entry = next(case for case in CASES if case["case"]["platform"] == platform)
    persona, _ = made(entry)
    (tmp_path / "Default").mkdir()
    (tmp_path / "Default" / "Preferences").write_text(json.dumps({"credentials_enable_service": True,
                                                                  "profile": {"name": "Person 1"}}))
    chrome.prepare_profile(tmp_path, platform, persona)
    preferences = json.loads((tmp_path / "Default" / "Preferences").read_text())
    assert preferences["credentials_enable_service"] is False
    assert preferences["credentials_enable_autosignin"] is False
    assert preferences["profile"] == {"name": "Person 1", "password_manager_enabled": False}


def test_fury_sub_seeds_are_pinned():
    # Fury's shared-rs/src/persona.rs; a profile keeps its noise only while these hold.
    assert mix(0) == 0xE220A8397B1DCDAF
    assert sub_seed(12345, "canvas") == sub_seed(12345, "canvas")
    assert (sub_seed(12345, "canvas"), sub_seed(12345, "deviceId")) == (
        CASES[0]["config"]["noise"]["canvasSeed"], CASES[0]["config"]["noise"]["deviceIdSalt"])


def test_a_seed_word_is_hashed_and_a_number_stays_a_number():
    assert seed_number("12345") == 12345
    assert seed_number("-7") == -7
    assert seed_number("my-seed_01") == seed_number("my-seed_01") != seed_number("my-seed_02")


def test_the_seed_keeps_the_machine():
    first = choose_machine(CATALOGUE, "windows", 12345, (1920, 1080))
    assert choose_machine(CATALOGUE, "windows", 12345, (1920, 1080)) is first


def test_a_display_no_catalogue_machine_has_is_refused():
    with pytest.raises(PersonaError, match="STEALTHBOX_DISPLAY_SIZE"):
        choose_machine(CATALOGUE, "macos", 1, (1920, 1080))


@pytest.mark.parametrize("locale, languages", [("en-US", ["en-US", "en"]), ("en-GB", ["en-GB", "en"]),
                                               ("en", ["en-US", "en"]), ("de-DE", ["de-DE", "de", "en-US", "en"])])
def test_languages_follow_the_locale(locale, languages):
    assert languages_for(locale) == languages


@pytest.mark.parametrize("platform, machine, gpu, rendering", [
    ("windows", "x86_64", HostGpu("0x8086", "0x5916"), SWIFTSHADER),
    ("macos", "x86_64", None, SWIFTSHADER),
    ("macos", "aarch64", HostGpu("0x1002", "0x73bf"), GPU),
    ("linux", "x86_64", None, INTEL_LLVMPIPE),
    ("linux", "aarch64", None, SWIFTSHADER),
    ("linux", "aarch64", HostGpu("0x8086", "0x5916"), GPU),
])
def test_how_each_persona_draws(platform, machine, gpu, rendering):
    assert rendering_for(platform, Host(machine, gpu, frozenset())) == rendering


@pytest.mark.parametrize("entry", CASES, ids=case_id)
def test_a_window_composited_on_swiftshader_vulkan_is_copied_to_the_display(entry):
    """SwiftShader's X11 swapchain left the window a flat grey on the display (the macOS
    persona on an arm64 Mac host): screenshots of the display and the live view were
    blank. Every core compositing on SwiftShader's Vulkan presents without VkSurface."""
    persona, launch = made(entry)
    arguments = chrome.arguments(persona, entry["case"]["platform"], launch)
    assert ("--disable-vulkan-surface" in arguments) == ("--use-vulkan=swiftshader" in arguments)


def test_the_intel_llvmpipe_must_be_in_the_image(tmp_path):
    persona, _ = made(next(case for case in CASES if case["case"]["platform"] == "linux"
                           and case["case"]["gpu"] is None and case["case"]["machine"] == "x86_64"))
    with pytest.raises(RuntimeError, match="llvmpipe"):
        chrome.check_rendering(persona, tmp_path)
    (tmp_path / "libEGL_mesa.so.0").write_text("")
    chrome.check_rendering(persona, tmp_path)


def test_the_gpu_cache_is_emptied_when_the_vulkan_backend_changes(tmp_path):
    (tmp_path / "GPUPersistentCache").mkdir()
    (tmp_path / "GPUPersistentCache" / "data").write_text("swiftshader's")
    (tmp_path / "VulkanBackend").write_text("swiftshader")
    chrome.clear_gpu_cache_on_backend_change(tmp_path, "swiftshader")
    assert (tmp_path / "GPUPersistentCache" / "data").exists()
    chrome.clear_gpu_cache_on_backend_change(tmp_path, "native")
    assert not (tmp_path / "GPUPersistentCache").exists()
    assert (tmp_path / "VulkanBackend").read_text() == "native"


def test_chrome_gets_no_secret_from_the_environment():
    persona, launch = made(CASES[0])
    environment = chrome.environment({"PATH": "/usr/bin", "TZ": "America/Chicago", "STEALTHBOX_PROXY": "http://u:p@h:1",
                                      "COMPOSE_FILE": "x", "OPENROUTER_API_KEY": "k", "GITHUB_TOKEN": "t",
                                      "DB_PASSWORD": "p", "SOME_SECRET": "s", "LANG": "C.UTF-8"}, launch, persona)
    assert environment == {"PATH": "/usr/bin", "TZ": "America/Chicago", "LANG": "C.UTF-8", "DISPLAY": ":99",
                           "HOME": "/home/browser", "USER": "browser", "LOGNAME": "browser"}


def test_the_image_fonts_hidden_include_the_croscore_names(monkeypatch):
    """Chrome on Linux answers Arimo, Tinos and Cousine with Arial, Times New Roman and
    Courier New, so they are hidden though the image has no such files."""
    def fc_scan(argv, **kwargs):
        assert argv[:3] == ["fc-scan", "--format", "%{family}\n"]
        return subprocess.CompletedProcess(argv, 0, stdout="Liberation Sans,Liberation Sans Narrow\nSelawik\n\n")
    monkeypatch.setattr(subprocess, "run", fc_scan)
    assert image_font_families(Path("/usr/share/fonts")) == {"Liberation Sans", "Liberation Sans Narrow", "Selawik",
                                                             "Arimo", "Tinos", "Cousine"}


def test_the_openbox_config_must_have_what_it_rewrites():
    with pytest.raises(RuntimeError, match="margins"):
        chrome.openbox_config("<openbox_config></openbox_config>", CASES[0]["desktop"])
