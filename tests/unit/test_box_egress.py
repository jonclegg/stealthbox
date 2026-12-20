"""Which way a browser leaves, its exit IPs, and what a report may do."""

from __future__ import annotations

import asyncio
import fcntl
import threading
import time

import pytest

from stealthbox.box.egress import Egress, EgressError, cookie_matches, has_api_token
from stealthbox.box.proxy_directory import DirectoryError, NamedProxy
from tests.support.egress_sites import DIRECT_SITE, PROXY_SITE

PROXY = "http://user:pass@proxy.example:8080"


def egress(tmp_path, proxy=PROXY, found=None):
    asked = []

    def find(through):
        asked.append(through)
        return (found or {}).get(through, "198.51.100.14" if through else "203.0.113.10")

    made = Egress(tmp_path / "egress-table.json", proxy, find)
    return made, asked


async def test_the_default_egress_is_the_proxy_when_there_is_one(tmp_path):
    assert egress(tmp_path)[0].default() == "proxy"
    assert egress(tmp_path, proxy=None)[0].default() == "direct"


async def test_the_owner_can_keep_the_proxy_for_the_browsers_that_ask_for_it(tmp_path):
    kept = Egress(tmp_path / "egress-table.json", PROXY, lambda through: "203.0.113.10", "direct")
    assert kept.default() == "direct" and await kept.requested("proxy", None) == "proxy"
    with pytest.raises(EgressError, match="no proxy"):
        Egress(tmp_path / "egress-table.json", None, lambda through: "203.0.113.10", "proxy")


async def test_direct_takes_no_proxy_and_proxy_needs_one(tmp_path):
    with_proxy, _ = egress(tmp_path)
    assert with_proxy.proxy_for("direct") is None and with_proxy.proxy_for("proxy") == PROXY
    without, _ = egress(tmp_path, proxy=None)
    with pytest.raises(EgressError, match="no proxy"):
        without.proxy_for("proxy")
    with pytest.raises(EgressError, match="must be one of"):
        without.proxy_for("tor")


async def test_exit_ips_are_found_once_through_each_egress(tmp_path):
    made, asked = egress(tmp_path)
    assert await made.exit_ips_now() == {"direct": "203.0.113.10", "proxy": "198.51.100.14"}
    await made.exit_ips_now()
    assert asked == [None, PROXY]


async def test_an_exit_ip_that_cannot_be_found_is_a_502(tmp_path):
    made, _ = egress(tmp_path, proxy=None, found={None: None})
    with pytest.raises(EgressError) as failure:
        await made.exit_ips_now()
    assert failure.value.status == 502


async def test_a_site_picks_the_tables_egress(tmp_path):
    made, _ = egress(tmp_path)
    assert await made.requested(None, f"www.{PROXY_SITE}") == "proxy"
    assert await made.requested(None, DIRECT_SITE) == "direct"
    assert await made.requested("direct", None) == "direct"
    assert await made.requested(None, None) == "proxy"
    with pytest.raises(EgressError):
        await made.requested("direct", DIRECT_SITE)


async def test_a_launch_moves_the_exit_ip_the_evidence_goes_by(tmp_path):
    made, _ = egress(tmp_path)
    await made.exit_ips_now()
    made.note_exit_ip("proxy", "198.51.100.99")
    assert made.exit_ips["proxy"] == "198.51.100.99"


async def test_get_egress_describes_one_site_or_the_table(tmp_path):
    made, _ = egress(tmp_path)
    choice = await made.describe(f"www.{PROXY_SITE}")
    assert (choice["egress"], choice["exit_ip"]) == ("proxy", "198.51.100.14")
    table = await made.describe(None)
    assert table["exit_ips"] == {"direct": "203.0.113.10", "proxy": "198.51.100.14"}


@pytest.mark.parametrize("cookie, matches", [
    ({"name": "vendor_id", "domain": ".shop.example"}, True),
    ({"name": "vendor_id", "domain": "www.shop.example"}, True),
    ({"name": "vendor_id", "domain": "notshop.example"}, False),
    ({"name": "vendor_ses_123_456", "domain": "shop.example"}, True),
    ({"name": "vendor_ses", "domain": "shop.example"}, False),
    ({"name": "session", "domain": "shop.example"}, False),
])
def test_a_vendors_cookies_are_known_by_name_or_prefix(cookie, matches):
    assert cookie_matches(cookie, "shop.example", ["vendor_id", "vendor_ses_"]) is matches


def test_only_the_boxs_api_token_may_report(tmp_path):
    token = tmp_path / "api-token"
    assert not has_api_token("Bearer ", token), "nothing is let in before the API has made its token"
    token.write_text("box-token\n")
    assert has_api_token("Bearer box-token", token)
    assert not has_api_token("Bearer guess", token)
    assert not has_api_token("", token)
    token.write_text("\n")
    assert not has_api_token("Bearer ", token)


async def test_a_report_waiting_on_the_tables_lock_leaves_the_event_loop_free(tmp_path):
    """The table can be one file every box on a host shares, under a file lock: another box
    holding it must not stop the control server answering."""
    made, _ = egress(tmp_path, proxy=None)
    await made.exit_ips_now()
    holding = threading.Event()

    def hold():
        with open(tmp_path / "egress-table.json.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            holding.set()
            time.sleep(0.6)
    holder = threading.Thread(target=hold)
    holder.start()
    holding.wait()
    report = asyncio.create_task(made.record({"site": DIRECT_SITE, "egress": "direct",
                                              "observation": {"title": "A shop", "text": "Boots", "frames": []}}))
    started = time.monotonic()
    await asyncio.sleep(0.05)
    assert time.monotonic() - started < 0.3, "the event loop waited on the egress table's lock"
    await report
    holder.join()


# Named proxies, from the owner's directory

class Directory:
    """Stands in for the owner's proxy directory."""

    def __init__(self, *proxies: NamedProxy):
        self.listed = list(proxies)
        self.down = False
        self.asked = 0

    def proxies(self) -> list[NamedProxy]:
        self.asked += 1
        if self.down:
            raise DirectoryError("the proxy directory at http://relay.example/proxies could not be asked")
        return self.listed


TOKYO = NamedProxy("tokyo", "socks5://relay.example:10829", "Tokyo", "JP")
DUBLIN = NamedProxy("eu-west-1", "socks5://relay.example:10809", "Ireland", None)


def with_directory(tmp_path, directory, proxy=PROXY):
    return Egress(tmp_path / "egress-table.json", proxy, lambda through: "203.0.113.10", "direct" if proxy else None,
                  directory)


async def test_a_bot_may_name_a_proxy_the_directory_lists_and_it_leaves_through_that_proxy(tmp_path):
    made = with_directory(tmp_path, Directory(TOKYO, DUBLIN))
    assert await made.proxy_url("tokyo") == "socks5://relay.example:10829"
    assert await made.proxy_url("eu-west-1") == "socks5://relay.example:10809"
    # The box's own two ways out are as before, and ask the directory nothing.
    asked = made.directory.asked
    assert await made.proxy_url("direct") is None and await made.proxy_url("proxy") == PROXY
    assert made.directory.asked == asked


async def test_a_name_no_proxy_has_is_refused_and_says_how_to_list_them(tmp_path):
    for made in (with_directory(tmp_path, Directory(TOKYO)), with_directory(tmp_path, None)):
        with pytest.raises(EgressError, match="stealthbox proxies") as refused:
            await made.proxy_url("osaka")
        assert refused.value.status == 400


async def test_a_proxy_taken_off_the_directory_can_no_longer_be_named(tmp_path):
    directory = Directory(TOKYO)
    made = with_directory(tmp_path, directory)
    assert await made.proxy_url("tokyo") == "socks5://relay.example:10829"
    directory.listed.clear()
    with pytest.raises(EgressError, match="no way out is named tokyo"):
        await made.proxy_url("tokyo")


async def test_naming_a_proxy_asks_the_directory_nothing_until_a_browser_is_launched_on_it(tmp_path):
    """The API takes up a running browser after a restart by asking for it again on its
    egress: a directory that is down or has dropped the name must not refuse that, or the
    bot's live browser is closed (review of PR #30)."""
    directory = Directory()
    made = with_directory(tmp_path, directory)
    assert await made.requested("tokyo", None) == "tokyo"
    assert directory.asked == 0
    with pytest.raises(EgressError, match="no proxy is configured"):
        await with_directory(tmp_path, None, proxy=None).requested("proxy", None)


async def test_a_directory_that_cannot_be_asked_is_the_boxes_fault_not_the_bots(tmp_path):
    directory = Directory(TOKYO)
    directory.down = True
    made = with_directory(tmp_path, directory)
    for ask in (made.proxy_url("tokyo"), made.proxies()):
        with pytest.raises(EgressError, match="could not be asked") as failed:
            await ask
        assert failed.value.status == 502
    # The box's own ways out do not need it.
    assert await made.requested("proxy", None) == "proxy" and await made.requested(None, None) == "direct"


async def test_the_proxies_a_bot_may_name_are_listed_with_their_places_and_no_addresses(tmp_path):
    assert await with_directory(tmp_path, Directory(TOKYO, DUBLIN)).proxies() == [
        {"egress": "proxy", "place": None, "country": None},
        {"egress": "tokyo", "place": "Tokyo", "country": "JP"},
        {"egress": "eu-west-1", "place": "Ireland", "country": None}]
    assert await with_directory(tmp_path, Directory(TOKYO), proxy=None).proxies() == [
        {"egress": "tokyo", "place": "Tokyo", "country": "JP"}]
    assert await with_directory(tmp_path, None).proxies() == [{"egress": "proxy", "place": None, "country": None}]
    assert await with_directory(tmp_path, None, proxy=None).proxies() == []


async def test_with_no_directory_everything_is_as_before(tmp_path):
    made, _ = egress(tmp_path)
    assert made.default() == "proxy" and await made.requested(None, None) == "proxy"
    assert await made.requested("direct", None) == "direct" and await made.proxies() == [
        {"egress": "proxy", "place": None, "country": None}]


async def test_the_site_table_never_sees_a_named_proxys_exit(tmp_path):
    made = with_directory(tmp_path, Directory(TOKYO))
    made.note_exit_ip("tokyo", "198.51.100.77")
    assert "tokyo" not in made.exit_ips
    assert set(await made.exit_ips_now()) == {"direct", "proxy"}
