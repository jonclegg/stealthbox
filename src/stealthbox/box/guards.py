"""Who may use the control server. It has no password: it is published on the host's
127.0.0.1 only, and anyone who reaches CDP controls the browser and every site it is
signed in to. What these guards keep out is a web page in the owner's own browser:

- A WebSocket upgrade or a POST that carries an Origin must come from DevTools, or from
  a page whose Origin is the very loopback host and port the request was sent to.
  Programs (Playwright, Puppeteer, the API) send no Origin and are let in; a browser
  always sends one on a cross-site POST, so a no-cors form cannot open or close
  browsers here without reading the answer.
- A request's Host decides the Origin check only when it is a loopback name, so a page
  that rebinds its own name to this machine is still another origin.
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


def origin_is_allowed(origin: str | None, host: str | None, request_scheme: str = "http") -> bool:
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
    if not is_loopback(request_host[0]):
        return False
    return origin_host == request_host
