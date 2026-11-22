"""Which addresses the model may have the browser load: the web, never this computer."""

from __future__ import annotations

import socket

import pytest

from stealthbox.agent.page import AddressRefused, web_address


def address_refusal(url: str, allow_local_sites: bool) -> str | None:
    try:
        web_address(url, allow_local_sites)
    except AddressRefused as refusal:
        return str(refusal)
    return None


@pytest.mark.parametrize("url", [
    "file://localhost/etc/passwd", "file:///etc/passwd", "chrome://settings/", "javascript:alert(1)",
    "data:text/html,<h1>hi</h1>", "view-source:https://example.com/", "ftp://example.com/",
    "http://127.0.0.1:9222/json/list", "http://localhost:8423/v1/status", "http://LOCALHOST./",
    "http://app.localhost/", "http://[::1]:9222/", "http://[::ffff:127.0.0.1]/", "http://0.0.0.0:9222/",
    "http://2130706433/", "http://0x7f.1/", "http://0177.0.0.1/", "http://127.1/",
    "http://10.0.0.5/", "http://172.16.3.4/", "http://192.168.1.1/admin", "http://169.254.169.254/latest/meta-data/",
    "http://[fe80::1]/", "http://[fd00::1]/", "http://100.64.0.1/", "http://100.102.112.109:9222/json/list",
    "http://[fd7a:115c:a1e0::1]:9222/",
    "http://stealthbox2:8423/", "http://box/", "http://host.docker.internal:8423/", "http://printer.local/",
    "http://router.home.arpa/", "https:///nohost", "http://[zz::1]/", "http://[fe80::1%25eth0]/",
    "HTTP://LOCALHOST/", "http://127.0.0.1./", "http://3232235777/", "http://0300.0250.0.1/",
])
def test_this_computer_its_network_and_other_schemes_are_refused(url):
    assert address_refusal(url, allow_local_sites=False) is not None


def test_this_computers_own_name_is_refused(monkeypatch):
    monkeypatch.setattr(socket, "gethostname", lambda: "Stealthbox.Example")
    assert address_refusal("http://stealthbox.example:8423/", allow_local_sites=False) is not None


# Anything but a plain host and port before the path: Python's urlparse and Chrome read some of
# these as different hosts (the first three load 127.0.0.1 in Chrome; Python sees example.com,
# no host, and no host).
@pytest.mark.parametrize("url", [
    "http://127.0.0.1:9222\\@example.com/../json/list", "http://%31%32%37.0.0.1:9222/json/list",
    "http://\uff11\uff12\uff17.\uff10.\uff10.\uff11:9222/", "http://user:pass@example.com/",
    "http://example.com@127.0.0.1/", "https://[2606:4700::1111]/", "http://exa mple.com/", "http://example.com\t/",
    "http:\\\\example.com/", "http:example.com/", "https://m\u00fcller.de/", "http://\u212aettle.com/",
    " http://example.com/", "http://example.com:80a/",
])
def test_an_address_that_is_not_plainly_a_host_and_port_is_refused(url):
    refusal = address_refusal(url, allow_local_sites=True)
    assert refusal is not None and "use search" in refusal, refusal


@pytest.mark.parametrize("url", [
    "https://example.com/", "http://www.shop.example/us/en/", "https://93.184.215.14/", "https://0x.example/",
    "https://1password.com/", "HTTPS://Example.COM:8443/a/b?q=100%25&to=a@b.com#top", "https://example.com",
    "https://example.com?q=1", "https://example.com#top", "https://shop.example.com./cart",
])
def test_the_web_is_not(url):
    assert address_refusal(url, allow_local_sites=False) is None


def test_local_test_sites_are_allowed_only_when_the_setting_says_so():
    assert address_refusal("http://shop.localhost:8080/", allow_local_sites=True) is None
    assert address_refusal("http://127.0.0.1:8080/", allow_local_sites=True) is None
    # Other schemes never.
    assert address_refusal("file:///etc/passwd", allow_local_sites=True) is not None
    assert address_refusal("chrome://settings/", allow_local_sites=True) is not None
