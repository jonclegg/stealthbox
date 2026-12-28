"""The box's settings, from the environment, refused at startup when they cannot work."""

from __future__ import annotations

from pathlib import Path

import pytest

from stealthbox.config import BoxConfig, Config, ConfigError


def read(**variables):
    return BoxConfig.from_environment({"STEALTHBOX_DATA": "/data", **variables})


def test_defaults():
    config = read()
    assert (config.persona, config.display, config.fingerprint_seed, config.proxy) == ("windows", (1920, 1080), None, None)
    assert (config.port, config.api_port, config.rest_seconds) == (9222, 8423, 300.0)
    assert config.egress_table_path == Path("/data/egress-table.json")
    assert config.profile_dir == Path("/profile/default") and config.cache_dir == Path("/cache")
    assert (config.udp_answer, config.tcp_fingerprint, config.container_timezone) == (False, None, None)


def test_every_setting_is_read():
    config = read(STEALTHBOX_PERSONA="macos", STEALTHBOX_DISPLAY_SIZE="2880x1800", STEALTHBOX_FINGERPRINT_SEED="my-seed_01",
                  STEALTHBOX_PROXY="user:pass@proxy.example:8080",
                  STEALTHBOX_REST_SECONDS="0", STEALTHBOX_GEOIP_TIMEOUT_SECONDS="5",
                  STEALTHBOX_UDP_ANSWER="1", STEALTHBOX_TCP_FINGERPRINT="windows", STEALTHBOX_EGRESS_TABLE="/shared/t.json",
                  STEALTHBOX_CACHE_DIR="/c", STEALTHBOX_API_PORT="8500", TZ="Europe/Berlin")
    assert config.persona == "macos" and config.display == (2880, 1800) and config.fingerprint_seed == "my-seed_01"
    # A proxy without a scheme is an HTTP proxy.
    assert config.proxy == "http://user:pass@proxy.example:8080"
    assert (config.rest_seconds, config.geoip_timeout_seconds) == (0.0, 5.0)
    assert config.udp_answer and config.tcp_fingerprint == "windows"
    assert config.egress_table_path == Path("/shared/t.json") and config.cache_dir == Path("/c")
    assert config.api_port == 8500 and config.container_timezone == "Europe/Berlin"


@pytest.mark.parametrize("variables, named", [
    ({"STEALTHBOX_PERSONA": "android"}, "STEALTHBOX_PERSONA"),
    ({"STEALTHBOX_DISPLAY_SIZE": "big"}, "STEALTHBOX_DISPLAY_SIZE"),
    ({"STEALTHBOX_FINGERPRINT_SEED": "../evil"}, "STEALTHBOX_FINGERPRINT_SEED"),
    ({"STEALTHBOX_PROXY": "socks5://user:pass@host:1080"}, "STEALTHBOX_PROXY"),
    ({"STEALTHBOX_UDP_ANSWER": "yes"}, "STEALTHBOX_UDP_ANSWER"),
    ({"STEALTHBOX_TCP_FINGERPRINT": "macos"}, "STEALTHBOX_TCP_FINGERPRINT"),
    ({"STEALTHBOX_REST_SECONDS": "-1"}, "STEALTHBOX_REST_SECONDS"),
])
def test_a_setting_that_cannot_work_stops_the_box_naming_it(variables, named):
    with pytest.raises(ConfigError, match=named):
        read(**variables)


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


def test_memory_and_resting_config_invariants(tmp_path):
    with pytest.raises(ConfigError, match="memory limits"):
        Config(data_dir=tmp_path, memory_close_one=0.95, memory_emergency=0.90).check()
    with pytest.raises(ConfigError, match="swap limits"):
        Config(data_dir=tmp_path, swap_no_new_browser=0.92, swap_close_one=0.90).check()
    with pytest.raises(ConfigError, match="unswappable"):
        Config(data_dir=tmp_path, unswappable_no_new_browser=1.5).check()
    with pytest.raises(ConfigError, match="pressure limits"):
        Config(data_dir=tmp_path, memory_pressure_close_one=50.0, memory_pressure_emergency=40.0).check()
    with pytest.raises(ConfigError, match="browser_busy_grace_seconds"):
        Config(data_dir=tmp_path, browser_busy_grace_seconds=-1.0).check()
    with pytest.raises(ConfigError, match="rest_under_pressure_seconds"):
        BoxConfig(data_dir=tmp_path, rest_under_pressure_seconds=-1.0).check()
    with pytest.raises(ConfigError, match="rest_ram_pressure"):
        BoxConfig(data_dir=tmp_path, rest_ram_pressure=1.2).check()
    with pytest.raises(ConfigError, match="rest_psi_pressure"):
        BoxConfig(data_dir=tmp_path, rest_psi_pressure=101.0).check()


def test_the_proxy_directory_is_an_http_address_and_unset_by_default():
    assert read().proxy_directory is None
    assert read(STEALTHBOX_PROXY_DIRECTORY="http://relay:8080/proxies").proxy_directory == "http://relay:8080/proxies"
    for not_an_address in ("relay:8080", "socks5://relay:1080", "http://"):
        with pytest.raises(ConfigError, match="STEALTHBOX_PROXY_DIRECTORY"):
            read(STEALTHBOX_PROXY_DIRECTORY=not_an_address)
