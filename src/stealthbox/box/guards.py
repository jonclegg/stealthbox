"""Who may use the control server. It has no password: it is published on the host's
127.0.0.1, and on the owner's Tailscale address when they set one (STEALTHBOX_TAILNET_ADDRESS,
which only their own devices reach), and anyone who reaches CDP controls the browser and every
site it is signed in to. What these guards keep out is a web page in the owner's own browser:

- Every request (GET and WebSocket too) must name this computer in its Host: a loopback name
  or address, or exactly the tailnet address. A page whose own name is rebound to 127.0.0.1
  (or to the tailnet address) is same-origin with itself, so only its Host header tells it
  apart, as Chrome's own CDP server tells it apart. Without this it could read /json/list
  (every tab's address and title), the browsers' state and the egress table.
- A WebSocket upgrade or a POST that carries an Origin must come from DevTools, or from
  a page whose Origin is the very host and port the request was sent to, that host being
  this computer's. Programs (Playwright, Puppeteer, the API) send no Origin and are let in;
  a browser always sends one on a cross-site POST, so a no-cors form cannot open or close
  browsers here without reading the answer.
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlparse

TRUSTED_ORIGINS = {"devtools://devtools", "chrome-devtools://devtools"}


def host_port(netloc: str, default_port: int) -> tuple[str, int] | None:
    """A normalized (host, port) from an Origin's or a Host header's netloc; None when it
    is anything but a plain host and port."""
    if "," in netloc:
        return None
    try:
        parsed = urlparse(f"//{netloc.strip()}")
        authority = parsed.netloc.rsplit("@", 1)[-1]
        if (not parsed.hostname or parsed.username is not None or parsed.password is not None
                or authority.endswith(":") or parsed.path or parsed.params or parsed.query or parsed.fragment):
            return None
        return parsed.hostname.lower(), parsed.port if parsed.port is not None else default_port
    except ValueError:
        return None


def is_loopback(hostname: str) -> bool:
    hostname = hostname.strip("[]").rstrip(".").lower()
    if hostname == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def is_this_computer(hostname: str, tailnet_address: str | None) -> bool:
    """A loopback name or address, or the tailnet address itself. The tailnet address is
    compared as an address, so any spelling of it is it, and no name ever is."""
    if is_loopback(hostname):
        return True
    if tailnet_address is None:
        return False
    try:
        return ipaddress.ip_address(hostname.strip("[]")) == ipaddress.ip_address(tailnet_address)
    except ValueError:
        return False


def host_is_loopback(host: str | None) -> bool:
    """Whether a Host header names this computer by a loopback name or address, and a port."""
    request_host = host_port(host or "", 80)
    return request_host is not None and is_loopback(request_host[0])


def host_names_this_computer(host: str | None, tailnet_address: str | None) -> bool:
    """Whether a Host header names this computer: loopback, or the tailnet address when set."""
    request_host = host_port(host or "", 80)
    return request_host is not None and is_this_computer(request_host[0], tailnet_address)


def origin_is_allowed(origin: str | None, host: str | None, *, tailnet_address: str | None,
                      request_scheme: str = "http") -> bool:
    """Whether a request with this Origin, sent to this Host, may reach the browsers."""
    if origin is None:
        return True
    origin = origin.strip()
    if not origin or origin.lower() == "null":
        return False
    if origin in TRUSTED_ORIGINS:
        return True
    try:
        parsed = urlparse(origin)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    if parsed.path or parsed.params or parsed.query or parsed.fragment:
        return False
    request_scheme = request_scheme.split(",", 1)[0].strip().lower()
    origin_host = host_port(parsed.netloc, 443 if parsed.scheme == "https" else 80)
    request_host = host_port(host or "", 443 if request_scheme in ("https", "wss") else 80)
    if origin_host is None or request_host is None:
        return False
    if not is_this_computer(request_host[0], tailnet_address):
        return False
    return origin_host == request_host
