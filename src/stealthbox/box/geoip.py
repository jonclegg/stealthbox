"""Where a browser's traffic comes from: its exit IP, and that IP's timezone, locale and
position, so the browser's clock, language and location agree with the address a site
sees. A browser that cannot be placed does not start: guessing is what gets a browser
called a VPN.

GeoLite2-City.mmdb (~70 MB, from the P3TERX mirror, no licence key) is downloaded on
first use into the cache folder and refreshed in the background when a month old.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import socket
import tempfile
import threading
import time
import zoneinfo
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import geoip2.database
import geoip2.errors
import httpx

logger = logging.getLogger("stealthbox.box")

GEOIP_DATABASE_URL = "https://github.com/P3TERX/GeoLite.mmdb/raw/download/GeoLite2-City.mmdb"
GEOIP_DATABASE = "GeoLite2-City.mmdb"
# IP echo services: fast, no sign-in, they answer with just the IP.
ECHO_URLS = ["https://api.ipify.org", "https://checkip.amazonaws.com", "https://ifconfig.me/ip"]
# Where an IP is, by city, for when GeoLite2 places it only in its country.
IP_PLACE_URL = "https://ipinfo.io/{ip}/json"
# How far off a position may be, in metres: a city.
ACCURACY_METRES = 20000.0

# One download at a time in this process, so browsers starting together do not each
# fetch the same 70 MB.
_DOWNLOAD_LOCK = threading.Lock()

# Country ISO code to BCP 47 locale.
COUNTRY_LOCALE_MAP: dict[str, str] = {
    "US": "en-US", "GB": "en-GB", "AU": "en-AU", "CA": "en-CA", "NZ": "en-NZ",
    "IE": "en-IE", "ZA": "en-ZA", "SG": "en-SG",
    "DE": "de-DE", "AT": "de-AT", "CH": "de-CH",
    "FR": "fr-FR", "BE": "fr-BE",
    "ES": "es-ES", "MX": "es-MX", "AR": "es-AR", "CO": "es-CO", "CL": "es-CL",
    "BR": "pt-BR", "PT": "pt-PT",
    "IT": "it-IT", "NL": "nl-NL",
    "JP": "ja-JP", "KR": "ko-KR", "CN": "zh-CN", "TW": "zh-TW", "HK": "zh-HK",
    "RU": "ru-RU", "UA": "uk-UA", "PL": "pl-PL", "CZ": "cs-CZ", "RO": "ro-RO",
    "IL": "he-IL", "TR": "tr-TR", "SA": "ar-SA", "AE": "ar-AE", "EG": "ar-EG",
    "IN": "hi-IN", "ID": "id-ID", "PH": "en-PH",
    "TH": "th-TH", "VN": "vi-VN", "MY": "ms-MY",
    "SE": "sv-SE", "NO": "nb-NO", "DK": "da-DK", "FI": "fi-FI",
    "GR": "el-GR", "HU": "hu-HU", "BG": "bg-BG",
    "SI": "sl-SI", "SK": "sk-SK", "HR": "hr-HR", "RS": "sr-RS", "LT": "lt-LT",
    "LV": "lv-LV", "EE": "et-EE", "IS": "is-IS", "LU": "fr-LU", "MT": "en-MT",
    "CY": "el-CY", "MD": "ro-MD", "BY": "ru-BY", "GE": "ka-GE", "AL": "sq-AL",
    "MK": "mk-MK", "BA": "bs-BA",
    "PE": "es-PE", "VE": "es-VE", "EC": "es-EC", "UY": "es-UY", "CR": "es-CR",
    "DO": "es-DO", "GT": "es-GT", "BO": "es-BO", "PY": "es-PY",
    "PK": "en-PK", "BD": "bn-BD", "LK": "si-LK", "KZ": "ru-KZ", "IR": "fa-IR",
    "IQ": "ar-IQ", "JO": "ar-JO", "LB": "ar-LB", "KW": "ar-KW", "QA": "ar-QA",
    "OM": "ar-OM", "BH": "ar-BH",
    "NG": "en-NG", "KE": "en-KE", "MA": "fr-MA", "DZ": "ar-DZ", "TN": "ar-TN",
    "GH": "en-GH",
    "AM": "hy-AM", "AZ": "az-AZ", "UZ": "uz-UZ", "KG": "ky-KG", "TJ": "tg-TJ",
    "TM": "tk-TM",
    "ME": "sr-ME", "XK": "sq-XK", "LI": "de-LI", "MC": "fr-MC", "AD": "ca-AD",
    "MM": "my-MM", "KH": "km-KH", "LA": "lo-LA", "MN": "mn-MN", "BN": "ms-BN",
    "MO": "zh-MO",
    "YE": "ar-YE", "SY": "ar-SY", "PS": "ar-PS", "LY": "ar-LY",
    "ET": "am-ET", "TZ": "sw-TZ", "UG": "en-UG", "SN": "fr-SN", "CI": "fr-CI",
    "CM": "fr-CM", "AO": "pt-AO", "MZ": "pt-MZ", "ZM": "en-ZM", "ZW": "en-ZW",
    "HN": "es-HN", "NI": "es-NI", "SV": "es-SV", "PA": "es-PA", "JM": "en-JM",
    "TT": "en-TT", "PR": "es-PR",
}


class GeoError(RuntimeError):
    """The exit IP, or where it is, could not be found."""


@dataclass(frozen=True)
class Place:
    timezone: str
    locale: str
    exit_ip: str
    # {"latitude", "longitude", "accuracy"} for a public exit IP, else None.
    geolocation: dict | None


class Deadline:
    def __init__(self, seconds: float):
        self.end = time.monotonic() + seconds
        self.seconds = seconds

    def left(self) -> float:
        return max(self.end - time.monotonic(), 0.0)

    def passed(self) -> bool:
        return time.monotonic() >= self.end


def exit_ip(proxy: str | None, deadline: Deadline, request_seconds: float) -> str | None:
    """The IP traffic leaves from, from the echo services: through the proxy when given
    (its exit IP), else the machine's own public IP."""
    for url in ECHO_URLS:
        if deadline.passed():
            return None
        try:
            answer = httpx.get(url, proxy=proxy, timeout=min(request_seconds, deadline.left()))
            answer.raise_for_status()
            found = answer.text.strip()
            ipaddress.ip_address(found)
            return found
        except (httpx.HTTPError, ValueError) as error:
            logger.warning("%s did not give the exit IP: %s", url, error)
    return None


def proxy_host_ip(proxy: str) -> str | None:
    """The proxy's own address, for when no echo service answers through it."""
    hostname = urlparse(proxy).hostname
    if not hostname:
        return None
    try:
        ipaddress.ip_address(hostname)
        return hostname
    except ValueError:
        pass
    try:
        return socket.getaddrinfo(hostname, None, socket.AF_UNSPEC, socket.SOCK_STREAM)[0][4][0]
    except OSError as error:
        logger.warning("The proxy's host %s does not resolve: %s", hostname, error)
        return None


def ip_place_online(ip: str, timeout: float) -> tuple[str, float, float]:
    """(timezone, latitude, longitude) of `ip` from ipinfo, by city.

    For when GeoLite2 knows only an IP's country, where it answers with the country's
    default zone and middle: every IP of a residential proxy's ISP in New York and a
    datacenter server in Virginia came back America/Chicago at the middle of the US, and
    Fingerprint's Smart Signals called each run's browser a VPN with timezone_mismatch
    (2026-11-08). Bot vendors place IPs by city. Raises if ipinfo does not answer with a
    real zone.
    """
    answer = httpx.get(IP_PLACE_URL.format(ip=ip), timeout=timeout)
    answer.raise_for_status()
    place = answer.json()
    zoneinfo.ZoneInfo(place["timezone"])
    latitude, longitude = (float(value) for value in place["loc"].split(","))
    return place["timezone"], latitude, longitude


class GeoIP:
    def __init__(self, cache_dir: Path, timeout_seconds: float, refresh_seconds: float, request_seconds: float,
                 download_seconds: float):
        self.database = cache_dir / "geoip" / GEOIP_DATABASE
        self.timeout_seconds = timeout_seconds
        self.refresh_seconds = refresh_seconds
        self.request_seconds = request_seconds      # one request to an echo or GeoIP service
        self.download_seconds = download_seconds    # the database

    def exit_ip(self, proxy: str | None) -> str | None:
        return exit_ip(proxy, Deadline(self.timeout_seconds), self.request_seconds)

    def place(self, proxy: str | None) -> Place:
        """The exit IP through `proxy` (or direct) and where it is. The database comes
        first: its first download legitimately outlasts the deadline."""
        self.ensure_database()
        deadline = Deadline(self.timeout_seconds)
        # Resolved even when the database fails: dropping the exit IP would let WebRTC
        # fall back to the real IP behind a proxy.
        ip = exit_ip(proxy, deadline, self.request_seconds)
        if ip is None and proxy and not deadline.passed():
            ip = proxy_host_ip(proxy)
        if ip is None:
            if deadline.passed():
                raise GeoError(f"the exit IP was not found in {deadline.seconds:.0f} s")
            raise GeoError("no echo service gave the exit IP")
        return self.locate(ip, deadline)

    def locate(self, ip: str, deadline: Deadline) -> Place:
        try:
            with geoip2.database.Reader(str(self.database)) as reader:
                found = reader.city(ip)
        except geoip2.errors.AddressNotFoundError as error:
            raise GeoError(f"the GeoIP database does not know {ip}") from error
        timezone = found.location.time_zone
        latitude, longitude = found.location.latitude, found.location.longitude
        if found.city.name is None:
            # GeoLite2 places some IPs only by country, at its middle (Kansas for the
            # US); those are placed by city through ipinfo, so position and clock agree.
            try:
                timezone, latitude, longitude = ip_place_online(
                    ip, min(self.request_seconds, deadline.left() or self.request_seconds))
                logger.info("%s is placed by country only; ipinfo places it in %s", ip, timezone)
            except (httpx.HTTPError, KeyError, ValueError, zoneinfo.ZoneInfoNotFoundError) as error:
                logger.warning("%s is placed by country only (%s) and ipinfo did not answer: %s",
                               ip, timezone, error)
        country = found.country.iso_code
        locale = COUNTRY_LOCALE_MAP.get(country) if country else None
        missing = [name for name, value in (("timezone", timezone), ("locale", locale)) if value is None]
        if missing:
            raise GeoError(f"{ip} ({country}) gave no {' and no '.join(missing)}")
        geolocation = None
        if not ipaddress.ip_address(ip).is_private:
            geolocation = {"latitude": latitude, "longitude": longitude, "accuracy": ACCURACY_METRES}
        return Place(timezone, locale, ip, geolocation)

    def ensure_database(self) -> None:
        if self.database.exists():
            if time.time() - self.database.stat().st_mtime >= self.refresh_seconds:
                threading.Thread(target=self._refresh, daemon=True, name="geoip-refresh").start()
            return
        with _DOWNLOAD_LOCK:
            if not self.database.exists():
                try:
                    download(self.database, self.download_seconds)
                except (httpx.HTTPError, OSError) as error:
                    raise GeoError(f"the GeoIP database could not be downloaded: {error}") from error

    def _refresh(self) -> None:
        if not _DOWNLOAD_LOCK.acquire(blocking=False):
            return
        try:
            download(self.database, self.download_seconds)
        except (httpx.HTTPError, OSError) as error:
            logger.warning("The GeoIP database was not refreshed: %s", error)
        finally:
            _DOWNLOAD_LOCK.release()


def download(destination: Path, seconds: float) -> None:
    """Download the database whole, then put it in place."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    logger.info("Downloading the GeoIP database (~70 MB)")
    descriptor, partial = tempfile.mkstemp(dir=destination.parent, suffix=".tmp")
    try:
        with httpx.stream("GET", GEOIP_DATABASE_URL, follow_redirects=True, timeout=seconds) as answer:
            answer.raise_for_status()
            with os.fdopen(descriptor, "wb") as handle:
                for chunk in answer.iter_bytes(chunk_size=65536):
                    handle.write(chunk)
        os.replace(partial, destination)
        logger.info("GeoIP database ready: %s", destination)
    except BaseException:
        Path(partial).unlink(missing_ok=True)
        raise
