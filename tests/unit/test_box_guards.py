"""Who may reach the browsers: the Origin and Host guards."""

from __future__ import annotations

import pytest

from stealthbox.box.guards import host_port, is_loopback, origin_is_allowed


def test_programs_send_no_origin_and_are_let_in():
    assert origin_is_allowed(None, "127.0.0.1:9555")


def test_the_same_loopback_origin_is_let_in():
    assert origin_is_allowed("http://127.0.0.1:9555", "127.0.0.1:9555")
    assert origin_is_allowed("http://localhost:9222", "localhost:9222")
    assert origin_is_allowed("http://[::1]:9222", "[::1]:9222")


def test_devtools_is_let_in():
    assert origin_is_allowed("devtools://devtools", "127.0.0.1:9555")
    assert origin_is_allowed("chrome-devtools://devtools", "127.0.0.1:9555")


@pytest.mark.parametrize("origin", [
    "http://attacker.example", "https://attacker.example", "http://PUBLIC_HOST:9555", "http://attacker.example:9555",
    "http://127.0.0.1:9555/", "http://127.0.0.1:9555/path", "http://127.0.0.1:9555?q=1", "http://127.0.0.1:9555#fragment",
    "http://user@127.0.0.1:9555", "http://@127.0.0.1:9555", "http://:@127.0.0.1:9555", "http://127.0.0.1:",
    "null", "file://", "", "http://127.0.0.1:9556",
])
def test_a_page_of_another_origin_is_refused(origin):
    assert not origin_is_allowed(origin, "127.0.0.1:9555")


def test_a_page_that_rebinds_its_name_to_this_machine_is_refused():
    assert not origin_is_allowed("http://attacker.example:9555", "attacker.example:9555")


@pytest.mark.parametrize("host", [
    "user@127.0.0.1:9555", "127.0.0.1:9555/path", "127.0.0.1:9555?x=1", "127.0.0.1:9555#fragment",
    "127.0.0.1:9555, attacker.example:9555", "@127.0.0.1:9555", ":@127.0.0.1:9555", "127.0.0.1:", "[::1]:", "",
])
def test_a_malformed_host_is_refused_even_when_its_name_is_loopback(host):
    assert not origin_is_allowed("http://127.0.0.1:9555", host)


def test_the_scheme_sets_the_default_port():
    assert origin_is_allowed("https://localhost", "localhost", request_scheme="https")
    assert not origin_is_allowed("https://localhost", "localhost", request_scheme="http")
    assert origin_is_allowed("https://localhost", "localhost", request_scheme="https, http")


@pytest.mark.parametrize("name, loopback", [("127.0.0.1", True), ("localhost", True), ("LOCALHOST.", True),
                                            ("[::1]", True), ("127.8.9.1", True), ("10.0.0.5", False),
                                            ("stealthbox2", False), ("attacker.example", False)])
def test_loopback_names(name, loopback):
    assert is_loopback(name) is loopback


def test_host_port_normalizes():
    assert host_port("LocalHost:9222", 80) == ("localhost", 9222)
    assert host_port("127.0.0.1", 443) == ("127.0.0.1", 443)
    assert host_port("a:1,b:2", 80) is None
