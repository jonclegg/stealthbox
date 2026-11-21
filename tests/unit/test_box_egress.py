"""Which way a browser leaves, its exit IPs, and what a report may do."""

from __future__ import annotations

import pytest

from stealthbox.box.egress import Egress, EgressError, cookie_matches, has_api_token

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
    assert await made.requested(None, "www.shop.example") == "proxy"
    assert await made.requested(None, "shop.example") == "direct"
    assert await made.requested("direct", None) == "direct"
    assert await made.requested(None, None) == "proxy"
    with pytest.raises(EgressError):
        await made.requested("direct", "shop.example")


async def test_a_launch_moves_the_exit_ip_the_evidence_goes_by(tmp_path):
    made, _ = egress(tmp_path)
    await made.exit_ips_now()
    made.note_exit_ip("proxy", "198.51.100.99")
    assert made.exit_ips["proxy"] == "198.51.100.99"


async def test_get_egress_describes_one_site_or_the_table(tmp_path):
    made, _ = egress(tmp_path)
    choice = await made.describe("www.shop.example")
    assert (choice["egress"], choice["exit_ip"]) == ("proxy", "198.51.100.14")
    table = await made.describe(None)
    assert table["exit_ips"] == {"direct": "203.0.113.10", "proxy": "198.51.100.14"}


@pytest.mark.parametrize("cookie, matches", [
    ({"name": "a vendor", "domain": ".shop.example"}, True),
    ({"name": "a vendor", "domain": "www.shop.example"}, True),
    ({"name": "a vendor", "domain": "notugg.com"}, False),
    ({"name": "incap_ses_123_456", "domain": "shop.example"}, True),
    ({"name": "vendor_ses", "domain": "shop.example"}, False),
    ({"name": "session", "domain": "shop.example"}, False),
])
def test_a_vendors_cookies_are_known_by_name_or_prefix(cookie, matches):
    assert cookie_matches(cookie, "shop.example", ["a vendor", "incap_ses_"]) is matches


def test_only_the_boxs_api_token_may_report(tmp_path):
    token = tmp_path / "api-token"
    assert not has_api_token("Bearer ", token), "nothing is let in before the API has made its token"
    token.write_text("box-token\n")
    assert has_api_token("Bearer box-token", token)
    assert not has_api_token("Bearer guess", token)
    assert not has_api_token("", token)
    token.write_text("\n")
    assert not has_api_token("Bearer ", token)
