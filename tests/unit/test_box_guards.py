"""Who may reach the browsers: the Origin and Host guards."""

from __future__ import annotations

import pytest

from stealthbox.box.guards import host_names_this_computer, host_port, is_loopback, origin_is_allowed

TAILNET = "100.102.112.109"


def allowed(origin, host, request_scheme="http", tailnet_address=None):
    return origin_is_allowed(origin, host, tailnet_address=tailnet_address, request_scheme=request_scheme)


def test_programs_send_no_origin_and_are_let_in():
    assert allowed(None, "127.0.0.1:9555")


def test_the_same_loopback_origin_is_let_in():
    assert allowed("http://127.0.0.1:9555", "127.0.0.1:9555")
    assert allowed("http://localhost:9222", "localhost:9222")
    assert allowed("http://[::1]:9222", "[::1]:9222")


def test_devtools_is_let_in():
    assert allowed("devtools://devtools", "127.0.0.1:9555")
    assert allowed("chrome-devtools://devtools", "127.0.0.1:9555")


@pytest.mark.parametrize("origin", [
    "http://attacker.example", "https://attacker.example", "http://PUBLIC_HOST:9555", "http://attacker.example:9555",
    "http://127.0.0.1:9555/", "http://127.0.0.1:9555/path", "http://127.0.0.1:9555?q=1", "http://127.0.0.1:9555#fragment",
    "http://user@127.0.0.1:9555", "http://@127.0.0.1:9555", "http://:@127.0.0.1:9555", "http://127.0.0.1:",
    "null", "file://", "", "http://127.0.0.1:9556",
])
def test_a_page_of_another_origin_is_refused(origin):
    assert not allowed(origin, "127.0.0.1:9555")


def test_a_page_that_rebinds_its_name_to_this_machine_is_refused():
    assert not allowed("http://attacker.example:9555", "attacker.example:9555")


@pytest.mark.parametrize("host", [
    "user@127.0.0.1:9555", "127.0.0.1:9555/path", "127.0.0.1:9555?x=1", "127.0.0.1:9555#fragment",
    "127.0.0.1:9555, attacker.example:9555", "@127.0.0.1:9555", ":@127.0.0.1:9555", "127.0.0.1:", "[::1]:", "",
])
def test_a_malformed_host_is_refused_even_when_its_name_is_loopback(host):
    assert not allowed("http://127.0.0.1:9555", host)


def test_the_scheme_sets_the_default_port():
    assert allowed("https://localhost", "localhost", request_scheme="https")
    assert not allowed("https://localhost", "localhost", request_scheme="http")
    assert allowed("https://localhost", "localhost", request_scheme="https, http")


@pytest.mark.parametrize("name, loopback", [("127.0.0.1", True), ("localhost", True), ("LOCALHOST.", True),
                                            ("[::1]", True), ("127.8.9.1", True), ("10.0.0.5", False),
                                            ("stealthbox2", False), ("attacker.example", False)])
def test_loopback_names(name, loopback):
    assert is_loopback(name) is loopback


def test_host_port_normalizes():
    assert host_port("LocalHost:9222", 80) == ("localhost", 9222)
    assert host_port("127.0.0.1", 443) == ("127.0.0.1", 443)
    assert host_port("a:1,b:2", 80) is None


@pytest.mark.parametrize("host", [f"{TAILNET}:9222", TAILNET, f"{TAILNET}:8423"])
def test_the_tailnet_address_names_this_computer_only_when_it_is_set(host):
    assert host_names_this_computer(host, TAILNET)
    assert not host_names_this_computer(host, None)


@pytest.mark.parametrize("host", ["100.102.112.110:9222", "100.64.0.1:9222", f"{TAILNET}.attacker.example:9222",
                                  f"{TAILNET}.:9222", "attacker.example:9222", "10.0.0.5:9222", f"user@{TAILNET}:9222",
                                  f"{TAILNET}:9222, attacker.example:9222", ""])
def test_no_other_name_or_address_is_this_computer(host):
    assert not host_names_this_computer(host, TAILNET)


def test_the_tailnet_address_is_compared_as_an_address():
    assert host_names_this_computer("[FD7A:115C:A1E0:0::1]:9222", "fd7a:115c:a1e0::1")
    assert not host_names_this_computer("[fd7a:115c:a1e0::2]:9222", "fd7a:115c:a1e0::1")


def test_loopback_names_this_computer_with_or_without_a_tailnet_address():
    for tailnet in (None, TAILNET):
        assert host_names_this_computer("127.0.0.1:9222", tailnet)
        assert host_names_this_computer("localhost:9222", tailnet)


def test_a_page_on_the_tailnet_address_must_be_the_very_host_and_port():
    assert allowed(f"http://{TAILNET}:9222", f"{TAILNET}:9222", tailnet_address=TAILNET)
    assert not allowed(f"http://{TAILNET}:9222", f"{TAILNET}:9222", tailnet_address=None)
    assert not allowed(f"http://{TAILNET}:9223", f"{TAILNET}:9222", tailnet_address=TAILNET)
    assert not allowed("http://127.0.0.1:9222", f"{TAILNET}:9222", tailnet_address=TAILNET)
    assert not allowed(f"http://{TAILNET}:9222", "127.0.0.1:9222", tailnet_address=TAILNET)
    assert not allowed("http://attacker.example:9222", f"{TAILNET}:9222", tailnet_address=TAILNET)
    assert not allowed("http://attacker.example:9222", "attacker.example:9222", tailnet_address=TAILNET)
    assert allowed(None, f"{TAILNET}:9222", tailnet_address=TAILNET)
