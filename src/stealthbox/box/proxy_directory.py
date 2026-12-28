"""A proxy directory: a service the owner runs that lists named proxies, each leaving from
a place of its own (a relay with a proxy in each of several countries, say). A bot asks which
there are (`stealthbox proxies`) and opens a browser on one by its name
(`stealthbox open --egress <name>`).

    GET <STEALTHBOX_PROXY_DIRECTORY>
    {"proxies": [{"name": "eu-west-1", "url": "socks5://relay:10809",
                  "place": "Ireland", "country": "IE"}, ...]}

`name` is lower-case letters, digits and hyphens. `url` is a proxy Chrome can use as it is:
http://, https:// or socks5://, with no username and password. `place` and `country` say
where it leaves from, for whoever picks, and may be left out. Anything else in an entry is
ignored.

The directory is asked every time, so a proxy added to it is there without a restart, and
one bad entry refuses the whole listing: a proxy is never guessed at.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlparse

NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
# The box's own two ways out: a directory's proxy cannot take their names.
RESERVED_NAMES = ("direct", "proxy")
PROXY_SCHEMES = ("http", "https", "socks5")


class DirectoryError(Exception):
    """The directory could not be asked, or its listing cannot be used as it is."""


@dataclass(frozen=True)
class NamedProxy:
    name: str
    url: str
    place: str | None       # where it leaves from, in the directory's words
    country: str | None


def _optional_text(entry: dict, key: str) -> str | None:
    value = entry.get(key)
    if value is not None and not isinstance(value, str):
        raise DirectoryError(f"a proxy's {key} must be text")
    return value or None


def parse(listing: object) -> list[NamedProxy]:
    """The proxies in a directory's answer."""
    if not isinstance(listing, dict) or not isinstance(listing.get("proxies"), list):
        raise DirectoryError('the answer must be {"proxies": [...]}')
    proxies: list[NamedProxy] = []
    for entry in listing["proxies"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str) \
                or not isinstance(entry.get("url"), str):
            raise DirectoryError("every proxy needs a name and a url")
        name, url = entry["name"], entry["url"]
        if not NAME.fullmatch(name) or name in RESERVED_NAMES:
            raise DirectoryError(f"a proxy cannot be named {name!r}: lower-case letters, digits and hyphens, "
                                 f"and not {' or '.join(RESERVED_NAMES)}")
        if any(proxy.name == name for proxy in proxies):
            raise DirectoryError(f"two proxies are named {name}")
        parsed = urlparse(url)
        if parsed.scheme not in PROXY_SCHEMES or not parsed.hostname:
            raise DirectoryError(f"the proxy {name}'s url must be {', '.join(PROXY_SCHEMES)}://host:port")
        if parsed.username is not None or parsed.password is not None:
            raise DirectoryError(f"the proxy {name}'s url must have no username and password")
        proxies.append(NamedProxy(name, url, _optional_text(entry, "place"), _optional_text(entry, "country")))
    return proxies


class ProxyDirectory:
    def __init__(self, url: str, request_seconds: float = 5.0):
        self.url = url
        self.request_seconds = request_seconds

    def proxies(self) -> list[NamedProxy]:
        """What the directory lists now. Blocks: call it off the event loop."""
        try:
            with urllib.request.urlopen(self.url, timeout=self.request_seconds) as response:
                listing = json.load(response)
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise DirectoryError(f"the proxy directory at {self.url} could not be asked: {error}") from error
        try:
            return parse(listing)
        except DirectoryError as error:
            raise DirectoryError(f"the proxy directory at {self.url}: {error}") from error
