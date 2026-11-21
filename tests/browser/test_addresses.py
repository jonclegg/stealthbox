"""Addresses the model asks for, judged as Chrome itself reads them: a spelling Python reads as
one host and Chrome as another must never reach this computer."""

from __future__ import annotations

import ipaddress

from stealthbox.agent.page import AddressRefused, web_address
from tests.support.scripted_model import reply

# Spellings of this computer and its network, and plain web addresses, for Chrome to read.
SPELLINGS = [
    "http://127.0.0.1:9222\\@example.com/../json/list", "http://%31%32%37.0.0.1:9222/json/list",
    "http://１２７.０.０.１:9222/", "http://127。0。0。1/",
    "http://①②⑦.0.0.1/", "http://0x7f.1/", "http://2130706433/", "http://017700000001/",
    "http://127.1/", "http://0177.0.0.1/", "http://LOCALHOST/", "http://localhost./", "http://LocalHost:80/",
    "http://ｌｏｃａｌｈｏｓｔ/", "http://%6c%6f%63%61%6c%68%6f%73%74/",
    "http://example.com@127.0.0.1/", "http://user:pw@localhost/", "http://[::1]/", "http://[::ffff:7f00:1]/",
    "http://[0:0:0:0:0:ffff:127.0.0.1]/", "http:\\\\127.0.0.1\\", "http:/127.0.0.1/", "http:127.0.0.1/",
    "HTTP://127.0.0.1/", "http://12\t7.0.0.1/", "http://127.0.0.1\n/", " http://127.0.0.1/",
    "http://169.254.169.254/latest/", "http://0xa9fea9fe/", "http://127.0.0.1#@example.com/",
    "http://127.0.0.1?@example.com/", "http://127.0.0.1:80\\@example.com", "http://example.com\\@127.0.0.1/",
    "http://10.0.0.1/", "http://192.168.0.1/", "http://box/", "http://printer.local/", "http://ex%61mple.com/",
    "https://example.com/", "https://www.example.com:8443/a?b=%40@c#d", "http://93.184.215.14/",
    "HTTPS://Shop.Example.COM./cart", "https://example.com?q=1",
]
LOCAL_NAMES = ("localhost", "box")
LOCAL_ENDINGS = (".localhost", ".local")


def chrome_host(page, spelling: str) -> str | None:
    """The host Chrome reads in a spelling, or None when it is no URL to Chrome."""
    return page.evaluate("s => { try { return new URL(s).hostname } catch (e) { return null } }", spelling)


def is_local(host: str) -> bool:
    """Whether a host as Chrome writes it (IPv4 in dotted decimal, IPv6 in brackets) is this
    computer or its network, judged apart from Stealthbox's own rule."""
    try:
        return not ipaddress.ip_address(host.strip("[]")).is_global
    except ValueError:
        name = host.lower().rstrip(".")
        return name in LOCAL_NAMES or name.endswith(LOCAL_ENDINGS)


def test_every_spelling_chrome_reads_as_this_computer_is_refused(page):
    """Recorded from Chrome itself: each spelling, the host Chrome reads in it, and whether
    Stealthbox loads it. Every one Chrome would take to this computer is refused, and every
    one Stealthbox loads names to Chrome the very host Stealthbox judged."""
    table = []
    for spelling in SPELLINGS:
        host = chrome_host(page, spelling)
        try:
            judged = web_address(spelling, allow_local_sites=False).host
        except AddressRefused:
            judged = None
        table.append((spelling, host, judged))
    shown = "\n".join(f"{spelling!r}: Chrome {host!r}, loaded as {judged!r}" for spelling, host, judged in table)
    assert all(judged is None for _, host, judged in table if host is not None and is_local(host)), shown
    assert all(host is not None and host.rstrip(".") == judged for _, host, judged in table if judged is not None), shown
    assert any(host is not None and is_local(host) for _, host, _ in table), shown
    assert sum(judged is not None for _, _, judged in table) == 5, shown


def test_odd_spellings_of_this_computer_are_refused_before_any_navigation(harness):
    page = harness.open("/shop/")
    port = harness.sites.port
    asked = [f"http://127.0.0.1:{port}\\@example.com/../shop/cart.html",
             f"http://%31%32%37.0.0.1:{port}/shop/cart.html",
             f"http://１２７.０.０.１:{port}/shop/cart.html"]
    for spelling in asked:
        assert chrome_host(page, spelling) == "127.0.0.1"
    before = len(harness.sites.requests)
    harness.run(*({"action": "open", "text": url} for url in asked), reply(), allow_local_sites=False)
    for did in harness.did()[:3]:
        assert did.startswith("open refused: ") and "use search" in did, did
    assert page.url == f"{harness.sites.base}/shop/" and len(harness.sites.requests) == before


def test_goto_reads_the_site_as_chrome_does(harness):
    """A backslash spelling named the site the page is on to Python and another to Chrome."""
    page = harness.open("/shop/")
    port = harness.sites.port
    spelling = f"http://127.0.0.1:{port}\\@localhost:{port}/shop/cart.html"
    assert chrome_host(page, spelling) == "127.0.0.1"
    before = len(harness.sites.requests)
    harness.run({"action": "goto", "text": spelling}, reply())
    assert harness.did()[0].startswith("goto refused: ") and "use search" in harness.did()[0], harness.did()[0]
    assert page.url == f"{harness.sites.base}/shop/" and len(harness.sites.requests) == before
