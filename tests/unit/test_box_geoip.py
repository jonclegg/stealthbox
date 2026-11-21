"""A browser's timezone, locale and position come from its exit IP, by city."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from stealthbox.box import geoip
from stealthbox.box.geoip import Deadline, GeoError, GeoIP


class Answer:
    def __init__(self, body=None, error=None, text=""):
        self.body, self.error, self.text = body, error, text

    def raise_for_status(self):
        if self.error:
            raise self.error

    def json(self):
        return self.body


def city(time_zone, country, city_name, latitude=39.5, longitude=-98.35):
    return SimpleNamespace(location=SimpleNamespace(time_zone=time_zone, latitude=latitude, longitude=longitude),
                           country=SimpleNamespace(iso_code=country), city=SimpleNamespace(name=city_name))


@pytest.fixture
def reader(monkeypatch):
    places = {}

    class Reader:
        def __init__(self, path):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def city(self, ip):
            if ip not in places:
                raise geoip.geoip2.errors.AddressNotFoundError(ip)
            return places[ip]

    monkeypatch.setattr(geoip.geoip2.database, "Reader", Reader)
    return places


def located(tmp_path, ip):
    return GeoIP(tmp_path, 20, 86400, 10, 300).locate(ip, Deadline(20))


def test_a_city_gives_the_zone_locale_and_position(tmp_path, reader):
    reader["81.2.69.142"] = city("Europe/London", "GB", "London", 51.5, -0.12)
    place = located(tmp_path, "81.2.69.142")
    assert (place.timezone, place.locale, place.exit_ip) == ("Europe/London", "en-GB", "81.2.69.142")
    assert place.geolocation == {"latitude": 51.5, "longitude": -0.12, "accuracy": 20000.0}


def test_an_ip_placed_only_by_country_is_placed_by_city_through_ipinfo(tmp_path, reader, monkeypatch):
    """GeoLite2 put a New York residential IP at the middle of the US (America/Chicago)."""
    reader["198.51.200.11"] = city("America/Chicago", "US", None)
    seen = []
    monkeypatch.setattr(httpx, "get", lambda url, timeout: seen.append(url) or Answer(
        {"timezone": "America/New_York", "loc": "40.7143,-74.0060"}))
    place = located(tmp_path, "198.51.200.11")
    assert seen == ["https://ipinfo.io/198.51.200.11/json"]
    assert place.timezone == "America/New_York" and place.locale == "en-US"
    assert place.geolocation == {"latitude": 40.7143, "longitude": -74.006, "accuracy": 20000.0}


@pytest.mark.parametrize("answer", [Answer(error=httpx.HTTPError("down")),
                                    Answer({"timezone": "Not/AZone", "loc": "1,2"}), Answer({})])
def test_without_ipinfo_the_country_zone_stays(tmp_path, reader, monkeypatch, answer):
    reader["198.51.200.11"] = city("America/Chicago", "US", None)
    monkeypatch.setattr(httpx, "get", lambda url, timeout: answer)
    place = located(tmp_path, "198.51.200.11")
    assert place.timezone == "America/Chicago" and place.geolocation["latitude"] == 39.5


def test_a_private_exit_has_no_position(tmp_path, reader):
    reader["10.1.2.3"] = city("America/New_York", "US", "New York")
    assert located(tmp_path, "10.1.2.3").geolocation is None


def test_a_country_with_no_locale_or_an_unknown_ip_stops_the_launch(tmp_path, reader):
    reader["203.0.113.77"] = city("Antarctica/Troll", "AQ", "Troll")
    with pytest.raises(GeoError, match="no locale"):
        located(tmp_path, "203.0.113.77")
    with pytest.raises(GeoError, match="does not know"):
        located(tmp_path, "192.0.2.1")


def test_the_exit_ip_comes_from_the_echo_services_through_the_proxy(monkeypatch):
    asked = []

    def get(url, proxy, timeout):
        asked.append((url, proxy))
        return Answer(error=httpx.ConnectError("refused")) if "ipify" in url else Answer(text="198.51.100.14\n")

    monkeypatch.setattr(httpx, "get", get)
    assert geoip.exit_ip("http://proxy:1", Deadline(20), 10) == "198.51.100.14"
    assert asked == [("https://api.ipify.org", "http://proxy:1"), ("https://checkip.amazonaws.com", "http://proxy:1")]


def test_an_echo_service_answering_nonsense_is_skipped(monkeypatch):
    monkeypatch.setattr(httpx, "get", lambda url, proxy, timeout: Answer(text="<html>rate limited</html>"))
    assert geoip.exit_ip(None, Deadline(20), 10) is None


def test_no_exit_ip_stops_the_launch_and_the_proxys_own_address_stands_in(tmp_path, reader, monkeypatch):
    found = GeoIP(tmp_path, 20, 86400, 10, 300)
    monkeypatch.setattr(found, "ensure_database", lambda: None)
    monkeypatch.setattr(geoip, "exit_ip", lambda proxy, deadline, request_seconds: None)
    with pytest.raises(GeoError, match="no echo service"):
        found.place(None)
    reader["203.0.113.5"] = city("Europe/Berlin", "DE", "Berlin")
    assert found.place("http://203.0.113.5:8080").exit_ip == "203.0.113.5"


def test_the_database_is_downloaded_once_and_refreshed_when_a_month_old(tmp_path, monkeypatch):
    downloads = []
    monkeypatch.setattr(geoip, "download", lambda destination, seconds: downloads.append(destination) or (
        destination.parent.mkdir(parents=True, exist_ok=True), destination.write_text("db")))
    found = GeoIP(tmp_path, 20, 86400, 10, 300)
    found.ensure_database()
    found.ensure_database()
    assert downloads == [tmp_path / "geoip" / "GeoLite2-City.mmdb"]
    stale = GeoIP(tmp_path, 20, 0, 10, 300)
    threads = []
    monkeypatch.setattr(geoip.threading, "Thread", lambda target, daemon, name: SimpleNamespace(
        start=lambda: threads.append(name)))
    stale.ensure_database()
    assert threads == ["geoip-refresh"]


def test_a_database_that_cannot_be_downloaded_stops_the_launch(tmp_path, monkeypatch):
    def fail(destination, seconds):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(geoip, "download", fail)
    with pytest.raises(GeoError, match="could not be downloaded"):
        GeoIP(tmp_path, 20, 86400, 10, 300).ensure_database()
