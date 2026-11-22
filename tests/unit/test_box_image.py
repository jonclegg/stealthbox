"""The image and the compose file: the pinned downloads, the published ports, the host
kinds, and the settings documented. (Building the image is for a container host.)"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from stealthbox.box import supervisor
from stealthbox.config import _BOX_VARIABLES, Config

BOX = Path(__file__).resolve().parents[2] / "box"
DOCKERFILE = (BOX / "Dockerfile").read_text()
COMPOSE = yaml.safe_load((BOX / "compose.yml").read_text())
SERVICE = COMPOSE["services"]["box"]
KINDS = COMPOSE["x-host-kinds"]

# The prebuilt parts and their checksums: the core, the bot-check module, the patched
# llvmpipe, the fonts and cloudflared.
PINNED = {
    "SELAWIK_SHA256": "3f62c51e05e3b5a1e6241cf92a371f0be2ea1183aa87b30718bbd40832a8d423",
    "FONTS_UBUNTU_SHA256": "f406a58d53ba6f1b7d0c8b9641ee599181cfaaf433c4fd1276a7fe2f10ae9e38",
    "NOTO_EMOJI_SHA256": "040b1e0a0700c849b9ce59d97878019e16720d18063f7d0585d906ea609d7235",
    "CLOUDFLARED_VERSION": "2026.10.7",
    "CLOUDFLARED_SHA256_AMD64": "1f99fb518b83dec2ba8d870a7cc991d82a77e6196295a3d2754ba17ab9f91872",
    "CLOUDFLARED_SHA256_ARM64": "3df43aedc9ff291d1735b5cb576cb97e0b157488796db2e32b28aecabb445775",
    "FURY_CORE_REPO": "jonclegg/stealthbox",
    "FURY_CORE_TAG": "core-156.0.8078.47-linux.2",
    "FURY_CORE_SHA256_AMD64": "452b67005d0434e53968c002c5bf78a1b7a954d0fe66e4e55bd6260729e896f2",
    "FURY_CORE_SHA256_ARM64": "6613d3978b041e3e7617369e1d5912076bff25006cde200a533c84578b77ab58",
    "LLVMPIPE_REPO": "jonclegg/stealthbox",
    "LLVMPIPE_TAG": "llvmpipe-1",
    "LLVMPIPE_SHA256_AMD64": "dc95495c72ba5c58c6cbd77ae449a773a0a3e4dc114e7b14b78c16c9b31cb544",
    "BOTCHECK_REPO": "jonclegg/stealthbox",
    "BOTCHECK_TAG": "botcheck-2",
    "BOTCHECK_SHA256_AMD64": "419ee4ef6d613bbf96335a941818e07fd0994fdd5295463e93cfdcd8ce57e663",
    "BOTCHECK_SHA256_ARM64": "0b7e79e0b0442fc9e5a40977a5721b021baaf22df645349b5cb58dd0ef2d6d24",
}


@pytest.mark.parametrize("name, value", PINNED.items())
def test_the_prebuilt_parts_are_pinned(name, value):
    assert f"ARG {name}={value}\n" in DOCKERFILE


def test_every_download_is_checked():
    downloads = set(re.findall(r"curl -fsSL[^\n]*-o (\S+)", DOCKERFILE))
    assert len(downloads) == 7
    for target in downloads:
        assert re.search(rf'"\$\w+  {re.escape(target)}" \| sha256sum -c -', DOCKERFILE), target


def test_the_image_has_what_the_box_runs():
    for package in ("xvfb", "xdotool", "openbox", "x11vnc", "novnc", "nftables", "tini", "weston", "xwayland",
                    "fonts-droid-fallback", "fonts-liberation-sans-narrow"):
        assert re.search(rf"\b{re.escape(package)}\b", DOCKERFILE), package
    assert "websockify" not in DOCKERFILE.replace("novnc", "")
    assert 'ENTRYPOINT ["/usr/bin/tini", "--", "python3", "-m", "stealthbox.box.supervisor"]' in DOCKERFILE
    assert "useradd --uid 1500" in DOCKERFILE
    assert "python3 -m stealthbox.box.patchright_fixes" in DOCKERFILE
    assert f"COPY box/fonts {supervisor.FONT_CONFIGS}\n" in DOCKERFILE
    assert f"COPY box/windows-syn.nft {supervisor.WINDOWS_SYN}\n" in DOCKERFILE
    assert "FROM python:3.12-slim\n" in DOCKERFILE, "the bot-check module is compiled for Python 3.12"


def test_only_loopback_ports_are_published():
    assert SERVICE["ports"] == ["127.0.0.1:${STEALTHBOX_CDP_PORT:-9222}:9222", "127.0.0.1:${STEALTHBOX_API_PORT:-8423}:8423"]
    assert SERVICE["environment"]["STEALTHBOX_API_PORT"] == "8423"
    # The API's links name the port as published, which the owner may have moved.
    assert SERVICE["environment"]["STEALTHBOX_HOST_API_PORT"] == "${STEALTHBOX_API_PORT:-8423}"
    # tailscale serve forwards the tailnet address (the launcher); the box is told the same
    # address, read as the launcher reads it, so the guard trusts the address served.
    assert SERVICE["environment"]["STEALTHBOX_TAILNET_ADDRESS"] == "${STEALTHBOX_TAILNET_ADDRESS:-}"


def test_it_runs_beside_an_older_stealthbox():
    # Its name is a setting, stealthbox2 unless set, which the launcher reads the same way.
    assert SERVICE["container_name"] == SERVICE["hostname"] == "${STEALTHBOX_CONTAINER:-stealthbox2}"
    # The project too, so a second box's volumes and networks are its own (stealthbox2_profile
    # beside <name>_profile), and bringing one up never recreates the other's container.
    assert COMPOSE["name"] == "${STEALTHBOX_CONTAINER:-stealthbox2}"
    assert "${STEALTHBOX_DATA_DIR:-${HOME}/.stealthbox2/data}:/data" in SERVICE["volumes"]
    # The box is told where the data folder is on this computer: the same folder as the volume.
    assert SERVICE["environment"]["STEALTHBOX_HOST_DATA"] == "${STEALTHBOX_DATA_DIR:-${HOME}/.stealthbox2/data}"
    assert SERVICE["shm_size"] == "2gb" and SERVICE["stop_grace_period"] == "60s"


def test_the_host_kinds_carry_their_measured_settings():
    assert set(KINDS) == {"mac", "linux", "linux-gpu", "mac-linux-gpu", "windows-on-linux", "windows"}
    mac = KINDS["mac"]["services"]["box"]
    assert mac["environment"] == {"STEALTHBOX_PERSONA": "macos", "STEALTHBOX_DISPLAY_SIZE": "2880x1800"}
    assert "/System/Library/Fonts:/usr/local/share/fonts/host-system:ro" in mac["volumes"]
    linux = KINDS["linux"]["services"]["box"]
    assert linux["environment"] == {"STEALTHBOX_PERSONA": "linux", "STEALTHBOX_UDP_ANSWER": "1"}
    assert linux["sysctls"] == {"net.ipv4.tcp_rmem": "4096 131072 33554432"} and linux["cap_add"] == ["NET_ADMIN"]
    assert linux["volumes"] == ["./pci-devices:/sys/bus/pci/devices:ro"] and linux["networks"] == ["default", "ipv6"]
    assert KINDS["linux-gpu"]["services"]["box"]["devices"] == ["/dev/dri:/dev/dri"]
    windows = KINDS["windows-on-linux"]["services"]["box"]
    assert windows["sysctls"] == {"net.ipv4.ip_default_ttl": 129, "net.ipv4.tcp_timestamps": 0,
                                  "net.ipv4.tcp_rmem": "4096 131072 16000000"}
    assert windows["environment"]["STEALTHBOX_TCP_FINGERPRINT"] == "windows"
    for kind in ("linux", "linux-gpu", "mac-linux-gpu"):
        assert KINDS[kind]["networks"]["ipv6"] == {"enable_ipv4": False, "enable_ipv6": True}


def test_the_intel_pci_bus_is_one_hd_520():
    [device] = (BOX / "intel-pci").iterdir()
    # The bus address is the folder's name in the box (the launcher's copy); here it has no
    # colon, which Windows cannot check out.
    assert device.name == "0000-00-02.0" and ":" not in "".join(path.name for path in (BOX / "intel-pci").rglob("*"))
    assert (device / "vendor").read_text().strip() == "0x8086"
    assert (device / "device").read_text().strip() == "0x1916"
    assert "PCI_SLOT_NAME=0000:00:02.0" in (device / "uevent").read_text()


def test_the_windows_syn_rule_reorders_the_options():
    rule = (BOX / "windows-syn.nft").read_text()
    assert "@th,192,64 0x0101040201030308 counter @th,192,64 set 0x0103030801010402" in rule
    assert "delete table ip windows_syn" in rule


def test_every_setting_is_documented_with_its_default():
    documented = set(re.findall(r"^#? ?([A-Z_]+)=", (BOX / ".env.example").read_text(), re.M))
    inside_only = {"STEALTHBOX_DATA", "STEALTHBOX_CACHE_DIR"}
    for _, (variable, _convert) in _BOX_VARIABLES.items():
        if variable not in inside_only:
            assert variable in documented, variable
    used = set(re.findall(r"\$\{([A-Z_]+)", (BOX / "compose.yml").read_text())) - {"HOME"}
    assert used <= documented, used - documented


def test_the_image_carries_the_document_the_api_serves_where_the_api_looks_for_it():
    """GET /agents.md was a 404 in the image: it took only pyproject.toml and src."""
    served = Config(data_dir=Path("/data")).agents_document
    copied = re.findall(r"^COPY AGENTS\.md (\S+)$", DOCKERFILE, re.MULTILINE)
    assert copied == [str(served)]
    ignored = [line for line in (BOX.parent / ".dockerignore").read_text().splitlines() if not line.startswith("#")]
    assert "AGENTS.md" not in ignored and "*.md" not in ignored
