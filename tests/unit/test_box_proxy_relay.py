"""Tests for the relay that adds a proxy login Chrome cannot send."""

import asyncio
import base64

import pytest

from stealthbox.box.proxy_relay import ProxyRelay, redact_proxy_url
from stealthbox.config import proxy_needs_relay


class TestProxyNeedsRelay:
    def test_http_with_login(self):
        assert proxy_needs_relay("http://user:pass@host:8080") is True

    def test_without_login(self):
        assert proxy_needs_relay("http://host:8080") is False
        assert proxy_needs_relay("socks5://host:1080") is False

    def test_socks_with_login_is_refused(self):
        with pytest.raises(ValueError, match="socks5"):
            proxy_needs_relay("socks5://user:pass@host:1080")


class TestRedactProxyUrl:
    def test_password_hidden(self):
        assert redact_proxy_url("http://user:secret@host:8080") == "http://user:***@host:8080"

    def test_without_password_unchanged(self):
        assert redact_proxy_url("http://host:8080") == "http://host:8080"
        # A login that is only a token, in the username's place, is a secret all the same.
        assert redact_proxy_url("http://tok3n-abc@host:8080") == "http://***@host:8080"
        assert redact_proxy_url(None) is None


async def _fake_upstream(reply: bytes):
    """An upstream proxy that records each request head, sends `reply`, then echoes."""
    heads = []

    async def handle(reader, writer):
        heads.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(reply)
        await writer.drain()
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1], heads


def _expected_authorization(login: str) -> bytes:
    return b"Proxy-Authorization: Basic " + base64.b64encode(login.encode())


class TestProxyRelay:
    def test_connect_tunnel_carries_login(self):
        async def run():
            server, port, heads = await _fake_upstream(b"HTTP/1.1 200 Connection established\r\n\r\n")
            # A percent-encoded password is sent decoded, as the upstream issued it.
            relay = ProxyRelay(f"http://user:p%40ss@127.0.0.1:{port}")
            relay_url = await relay.start(0)
            reader, writer = await asyncio.open_connection("127.0.0.1", int(relay_url.rsplit(":", 1)[1]))
            writer.write(b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n"
                         b"Proxy-Authorization: Basic stale\r\n\r\n")
            await writer.drain()
            assert await reader.readuntil(b"\r\n\r\n") == b"HTTP/1.1 200 Connection established\r\n\r\n"
            writer.write(b"tunnelled bytes")
            await writer.drain()
            assert await reader.readexactly(len(b"tunnelled bytes")) == b"tunnelled bytes"
            writer.close()
            await relay.close()
            server.close()
            head = heads[0]
            assert head.startswith(b"CONNECT example.com:443 HTTP/1.1\r\n")
            assert _expected_authorization("user:p@ss") in head
            assert b"stale" not in head
            assert b"Connection: close" not in head

        asyncio.run(run())

    def test_plain_http_request_closes_after_one_response(self):
        async def run():
            server, port, heads = await _fake_upstream(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
            relay = ProxyRelay(f"http://user:secret@127.0.0.1:{port}")
            relay_url = await relay.start(0)
            reader, writer = await asyncio.open_connection("127.0.0.1", int(relay_url.rsplit(":", 1)[1]))
            writer.write(b"GET http://example.com/ HTTP/1.1\r\nHost: example.com\r\n"
                         b"Proxy-Connection: keep-alive\r\n\r\n")
            await writer.drain()
            assert (await reader.readuntil(b"\r\n\r\n")).startswith(b"HTTP/1.1 200 OK")
            writer.close()
            await relay.close()
            server.close()
            head = heads[0]
            assert _expected_authorization("user:secret") in head
            assert b"Connection: close\r\n" in head
            assert b"keep-alive" not in head

        asyncio.run(run())

    def test_unreachable_upstream_answers_502(self):
        async def run():
            # A port nothing listens on: bind one, then close it.
            probe = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
            port = probe.sockets[0].getsockname()[1]
            probe.close()
            await probe.wait_closed()
            relay = ProxyRelay(f"http://user:secret@127.0.0.1:{port}")
            relay_url = await relay.start(0)
            reader, writer = await asyncio.open_connection("127.0.0.1", int(relay_url.rsplit(":", 1)[1]))
            writer.write(b"CONNECT example.com:443 HTTP/1.1\r\n\r\n")
            await writer.drain()
            assert (await reader.readuntil(b"\r\n\r\n")).startswith(b"HTTP/1.1 502")
            writer.close()
            await relay.close()

        asyncio.run(run())

    def test_close_ends_open_tunnels(self):
        async def run():
            server, port, _ = await _fake_upstream(b"HTTP/1.1 200 Connection established\r\n\r\n")
            relay = ProxyRelay(f"http://user:secret@127.0.0.1:{port}")
            relay_url = await relay.start(0)
            reader, writer = await asyncio.open_connection("127.0.0.1", int(relay_url.rsplit(":", 1)[1]))
            writer.write(b"CONNECT example.com:443 HTTP/1.1\r\n\r\n")
            await writer.drain()
            await reader.readuntil(b"\r\n\r\n")
            # The tunnel is still open; close() must not wait on it.
            await asyncio.wait_for(relay.close(), timeout=2)
            assert await asyncio.wait_for(reader.read(), timeout=2) == b""
            writer.close()
            server.close()

        asyncio.run(run())


    def test_a_fixed_port_is_the_one_chrome_is_pointed_at(self):
        async def run():
            probe = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
            port = probe.sockets[0].getsockname()[1]
            probe.close()
            await probe.wait_closed()
            relay = ProxyRelay("http://user:secret@127.0.0.1:1")
            assert await relay.start(port) == f"http://127.0.0.1:{port}"
            await relay.close()

        asyncio.run(run())
