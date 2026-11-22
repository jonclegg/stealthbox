"""The box's settings, from the environment, refused at startup when they cannot work."""

from __future__ import annotations

from pathlib import Path

import pytest

from stealthbox.config import BoxConfig, ConfigError


def read(**variables):
    return BoxConfig.from_environment({"STEALTHBOX_DATA": "/data", **variables})


def test_defaults():
    config = read()
    assert (config.persona, config.display, config.fingerprint_seed, config.proxy) == ("windows", (1920, 1080), None, None)
    assert (config.port, config.api_port, config.task_browsers, config.rest_seconds) == (9222, 8423, 3, 300.0)
    assert config.egress_table_path == Path("/data/egress-table.json")
    assert config.profile_dir == Path("/profile/default") and config.cache_dir == Path("/cache")
    assert (config.udp_answer, config.tcp_fingerprint, config.container_timezone) == (False, None, None)
    assert config.tailnet_address is None


def test_every_setting_is_read():
    config = read(STEALTHBOX_PERSONA="macos", STEALTHBOX_DISPLAY_SIZE="2880x1800", STEALTHBOX_FINGERPRINT_SEED="my-seed_01",
                  STEALTHBOX_PROXY="user:pass@proxy.example:8080", STEALTHBOX_TASK_BROWSERS="2",
                  STEALTHBOX_REST_SECONDS="0", STEALTHBOX_UNATTENDED_SECONDS="60", STEALTHBOX_GEOIP_TIMEOUT_SECONDS="5",
                  STEALTHBOX_UDP_ANSWER="1", STEALTHBOX_TCP_FINGERPRINT="windows", STEALTHBOX_EGRESS_TABLE="/shared/t.json",
                  STEALTHBOX_CACHE_DIR="/c", STEALTHBOX_API_PORT="8500", TZ="Europe/Berlin",
                  STEALTHBOX_TAILNET_ADDRESS="100.102.112.109")
    assert config.persona == "macos" and config.display == (2880, 1800) and config.fingerprint_seed == "my-seed_01"
    # A proxy without a scheme is an HTTP proxy.
    assert config.proxy == "http://user:pass@proxy.example:8080"
    assert (config.task_browsers, config.rest_seconds, config.unattended_seconds, config.geoip_timeout_seconds) == (
        2, 0.0, 60.0, 5.0)
    assert config.udp_answer and config.tcp_fingerprint == "windows"
    assert config.egress_table_path == Path("/shared/t.json") and config.cache_dir == Path("/c")
    assert config.api_port == 8500 and config.container_timezone == "Europe/Berlin"
    assert config.tailnet_address == "100.102.112.109"


@pytest.mark.parametrize("variables, named", [
    ({"STEALTHBOX_PERSONA": "android"}, "STEALTHBOX_PERSONA"),
    ({"STEALTHBOX_DISPLAY_SIZE": "big"}, "STEALTHBOX_DISPLAY_SIZE"),
    ({"STEALTHBOX_FINGERPRINT_SEED": "../evil"}, "STEALTHBOX_FINGERPRINT_SEED"),
    ({"STEALTHBOX_PROXY": "socks5://user:pass@host:1080"}, "STEALTHBOX_PROXY"),
    ({"STEALTHBOX_UDP_ANSWER": "yes"}, "STEALTHBOX_UDP_ANSWER"),
    ({"STEALTHBOX_TCP_FINGERPRINT": "macos"}, "STEALTHBOX_TCP_FINGERPRINT"),
    ({"STEALTHBOX_REST_SECONDS": "-1"}, "STEALTHBOX_REST_SECONDS"),
    ({"STEALTHBOX_TASK_BROWSERS": "three"}, "STEALTHBOX_TASK_BROWSERS"),
])
def test_a_setting_that_cannot_work_stops_the_box_naming_it(variables, named):
    with pytest.raises(ConfigError, match=named):
        read(**variables)


@pytest.mark.parametrize("address, kept", [("100.64.0.1", "100.64.0.1"), ("100.127.255.254", "100.127.255.254"),
                                           ("FD7A:115C:A1E0:0:0:0:0:1", "fd7a:115c:a1e0::1"),
                                           ("fd7a:115c:a1e0:ab12:4843:cd96:6258:b240", "fd7a:115c:a1e0:ab12:4843:cd96:6258:b240")])
def test_a_tailscale_address_is_kept(address, kept):
    assert read(STEALTHBOX_TAILNET_ADDRESS=address).tailnet_address == kept


@pytest.mark.parametrize("address", ["192.168.1.5", "10.0.0.5", "8.8.8.8", "127.0.0.1", "0.0.0.0", "100.63.255.255",
                                     "100.128.0.1", "100.102.112.0109", "fd7a:115c:a1e1::1", "fd00::1", "::",
                                     "fd7a:115c:a1e0::1%eth0", "[fd7a:115c:a1e0::1]", "my-laptop", "my-laptop.tailnet.ts.net"])
def test_an_address_off_the_tailnet_stops_the_box_saying_why(address):
    """CDP has no password: published anywhere but the owner's tailnet, anyone who reached it
    would control the browser."""
    with pytest.raises(ConfigError, match="STEALTHBOX_TAILNET_ADDRESS.*Tailscale.*CDP has no password"):
        read(STEALTHBOX_TAILNET_ADDRESS=address)


def test_the_data_folder_must_be_named():
    with pytest.raises(ConfigError, match="STEALTHBOX_DATA"):
        BoxConfig.from_environment({})


def test_a_socks_proxy_without_a_login_is_kept_as_it_is():
    assert read(STEALTHBOX_PROXY="socks5://203.0.113.5:1080").proxy == "socks5://203.0.113.5:1080"


def test_the_settings_depend_on_no_part_of_stealthbox():
    """Every part reads its settings from config.py; config.py reading a part back would
    tie the client and the API to the box's code."""
    source = (Path(__file__).resolve().parents[2] / "src" / "stealthbox" / "config.py").read_text()
    assert "from stealthbox" not in source and "import stealthbox" not in source
