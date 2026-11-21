"""The viewer: a WebSocket bridged to the task's RFB server, with the device cookie as the credential."""

from __future__ import annotations

import asyncio

import aiohttp
import pytest

from tests.api.test_task_routes import put


@pytest.fixture
async def echo_server():
    """A TCP server that sends a greeting, as an RFB server does, then echoes what it is sent."""
    received = []
    closed = asyncio.Event()

    async def handle(reader, writer):
        writer.write(b"RFB 003.008\n")
        await writer.drain()
        while data := await reader.read(65536):
            received.append(data)
            writer.write(data)
            await writer.drain()
        closed.set()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    server.received, server.closed = received, closed
    yield server
    server.close()


async def test_bytes_go_both_ways_between_the_browser_and_the_screen(api, bearer, device, pool, echo_server):
    pool.viewer_address = ("127.0.0.1", echo_server.sockets[0].getsockname()[1])
    await put(api, bearer)
    async with api.ws_connect("/viewer/task-one", headers=device, protocols=("binary",)) as socket:
        assert socket.protocol == "binary"
        greeting = await socket.receive(timeout=2)
        assert greeting.type == aiohttp.WSMsgType.BINARY and greeting.data == b"RFB 003.008\n"
        payload = bytes(range(256)) * 300                        # more than one read, with every byte value
        await socket.send_bytes(payload)
        echoed = b""
        while len(echoed) < len(payload):
            echoed += (await socket.receive(timeout=2)).data
        assert echoed == payload
    await asyncio.wait_for(echo_server.closed.wait(), 2)
    assert ("viewer", "task-one") in pool.calls
    # The watcher is let go once the view ends: a watched task keeps its browser.
    for _ in range(50):
        if ("viewer_closed", "task-one") in pool.calls:
            break
        await asyncio.sleep(0.02)
    assert ("viewer_closed", "task-one") in pool.calls


async def test_the_screen_closing_closes_the_socket(api, bearer, device, pool):
    async def hang_up(reader, writer):
        writer.write(b"bye")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(hang_up, "127.0.0.1", 0)
    pool.viewer_address = ("127.0.0.1", server.sockets[0].getsockname()[1])
    await put(api, bearer)
    async with api.ws_connect("/viewer/task-one", headers=device) as socket:
        assert (await socket.receive(timeout=2)).data == b"bye"
        assert (await socket.receive(timeout=2)).type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED)
    server.close()


async def test_without_a_signed_in_device_there_is_no_socket(api, bearer, pool, echo_server):
    pool.viewer_address = ("127.0.0.1", echo_server.sockets[0].getsockname()[1])
    await put(api, bearer)
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect("/viewer/task-one")
    assert refused.value.status == 401
    assert echo_server.received == []


async def test_a_socket_from_another_website_is_refused_even_with_the_cookie(api, bearer, device, pool, echo_server):
    pool.viewer_address = ("127.0.0.1", echo_server.sockets[0].getsockname()[1])
    await put(api, bearer)
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect("/viewer/task-one", headers={**device, "Origin": "https://evil.example"})
    assert refused.value.status == 403
    async with api.ws_connect("/viewer/task-one", headers={**device, "Origin": f"http://127.0.0.1:{api.port}"}):
        pass


async def test_a_cookie_for_another_host_gives_no_socket(api, bearer, device, pool, echo_server):
    pool.viewer_address = ("127.0.0.1", echo_server.sockets[0].getsockname()[1])
    await put(api, bearer)
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect("/viewer/task-one", headers={**device, "Host": "elsewhere.example.com"})
    assert refused.value.status == 401


async def test_a_task_with_no_browser_to_show_is_503(api, bearer, device, pool):
    await put(api, bearer)
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect("/viewer/task-one", headers=device)
    assert refused.value.status == 503


async def test_a_screen_that_does_not_answer_is_502(api, bearer, device, pool):
    server = await asyncio.start_server(lambda reader, writer: None, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    pool.viewer_address = ("127.0.0.1", port)
    await put(api, bearer)
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect("/viewer/task-one", headers=device)
    assert refused.value.status == 502
    assert ("viewer_closed", "task-one") in pool.calls, "a view that never opened is not counted as watching"


async def test_an_unknown_task_has_no_viewer(api, device):
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect("/viewer/nothing-here", headers=device)
    assert refused.value.status == 404
