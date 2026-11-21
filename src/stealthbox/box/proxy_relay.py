"""A local relay for an HTTP proxy that needs a login.

Chrome's --proxy-server takes no username or password: given
``http://user:pass@host:port`` it fails every request with
ERR_NO_SUPPORTED_PROXIES. The relay listens on 127.0.0.1 without a login,
adds the upstream's Proxy-Authorization to each request, and forwards it, so
Chrome is pointed at the relay instead.

HTTPS goes through as a CONNECT tunnel, which carries one login for its whole
life. A plain HTTP request is sent with ``Connection: close``, so every request
on the client's side opens a new upstream connection that gets the login too.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from urllib.parse import unquote, urlparse

logger = logging.getLogger("stealthbox.box")

HEADER_LIMIT = 64 * 1024
DROPPED_HEADERS = (b"proxy-authorization:", b"proxy-connection:", b"connection:")


def proxy_needs_relay(proxy_url: str) -> bool:
    """Whether Chrome needs the relay for this proxy: an HTTP(S) proxy with a login.

    Chrome has no SOCKS login either, and the relay speaks only HTTP to its
    upstream, so a SOCKS proxy with a login is refused rather than sent on
    without one.
    """
    parsed = urlparse(proxy_url)
    if parsed.username is None and parsed.password is None:
        return False
    if parsed.scheme in ("http", "https"):
        return True
    raise ValueError(f"A {parsed.scheme} proxy with a username and password is not supported; "
                     "use an http:// proxy for a login, or one that allows this IP without a login")


def redact_proxy_url(proxy_url: str | None) -> str | None:
    """The proxy URL with its password replaced, for logs and status output."""
    if proxy_url is None:
        return None
    parsed = urlparse(proxy_url)
    if parsed.password is None:
        return proxy_url
    netloc = parsed.netloc.rsplit("@", 1)[1]
    return parsed._replace(netloc=f"{parsed.username}:***@{netloc}").geturl()


class ProxyRelay:
    """Listens on 127.0.0.1 and forwards to one upstream proxy with its login added."""

    def __init__(self, upstream_url: str):
        parsed = urlparse(upstream_url)
        if parsed.scheme not in ("http", "https") or parsed.hostname is None:
            raise ValueError(f"Not an HTTP proxy URL: {redact_proxy_url(upstream_url)}")
        self._upstream_host = parsed.hostname
        self._upstream_port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self._upstream_tls = parsed.scheme == "https"
        self._upstream_label = redact_proxy_url(upstream_url)
        login = f"{unquote(parsed.username or '')}:{unquote(parsed.password or '')}"
        self._authorization = b"Proxy-Authorization: Basic " + base64.b64encode(login.encode()) + b"\r\n"
        self._server: asyncio.Server | None = None
        # Open connections on both sides, closed by close(): on Python 3.12
        # Server.wait_closed() waits for every connection, and a tunnel can last.
        self._writers: set[asyncio.StreamWriter] = set()
        self.url: str | None = None

    async def start(self, port: int) -> str:
        """Start listening on a port of its own (0: any free one); returns the URL to give
        Chrome. A fixed port lets a restarted control server take up the browsers it left
        running, which are pointed at it."""
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", port, limit=HEADER_LIMIT)
        port = self._server.sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        logger.info("Proxy relay %s -> %s", self.url, self._upstream_label)
        return self.url

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            for writer in list(self._writers):
                writer.close()
            await self._server.wait_closed()
            self._server = None

    def rewrite_head(self, head: bytes) -> bytes:
        """The client's request head with the upstream login in place of any proxy headers."""
        lines = head.rstrip(b"\r\n").split(b"\r\n")
        request_line, headers = lines[0], lines[1:]
        kept = [line for line in headers if not line.lower().startswith(DROPPED_HEADERS)]
        if not request_line.upper().startswith(b"CONNECT "):
            kept.append(b"Connection: close")
        return b"\r\n".join([request_line, *kept]) + b"\r\n" + self._authorization + b"\r\n"

    async def _handle(self, client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter) -> None:
        self._writers.add(client_writer)
        upstream_writer = None
        try:
            try:
                head = await client_reader.readuntil(b"\r\n\r\n")
            except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
                return
            try:
                upstream_reader, upstream_writer = await asyncio.open_connection(
                    self._upstream_host, self._upstream_port, ssl=self._upstream_tls or None)
            except OSError as exc:
                logger.error("Proxy relay could not reach %s: %s", self._upstream_label, exc)
                client_writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                await client_writer.drain()
                return
            self._writers.add(upstream_writer)
            upstream_writer.write(self.rewrite_head(head))
            await upstream_writer.drain()
            await asyncio.gather(
                _pipe(client_reader, upstream_writer),
                _pipe(upstream_reader, client_writer, self._upstream_label),
            )
        except OSError:
            # The client or upstream went away mid-request (reset, timeout, TLS
            # failure); the finally closes what is left.
            pass
        finally:
            for writer in (client_writer, upstream_writer):
                if writer is not None:
                    writer.close()
                    self._writers.discard(writer)


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, upstream_label: str | None = None) -> None:
    """Copy until either side closes. Reading from the upstream (``upstream_label``
    set), it logs a 407 in the first reply: the upstream refused the login."""
    first = upstream_label is not None
    try:
        while data := await reader.read(65536):
            if first:
                first = False
                if data.startswith((b"HTTP/1.1 407", b"HTTP/1.0 407")):
                    logger.error("Proxy %s refused the login (407)", upstream_label)
            writer.write(data)
            await writer.drain()
    except OSError:
        pass
    finally:
        writer.close()
