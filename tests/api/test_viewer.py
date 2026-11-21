"""The viewer: a WebSocket bridged to the task's RFB server, on its unix socket, with the device
cookie as the credential."""

from __future__ import annotations

import asyncio
import shutil

import aiohttp
import pytest

from tests.api.test_task_routes import put
from tests.support.fake_rfb import socket_folder


@pytest.fixture
def sockets():
    """A short folder for the screens' unix sockets."""
    folder = socket_folder()
    yield folder
    shutil.rmtree(folder)


async def unix_server(handle, folder, name="screen"):
    server = await asyncio.start_unix_server(handle, str(folder / name))
    server.path = str(folder / name)
    return server


async def gone_socket(folder) -> str:
    """A socket path nothing listens on any more."""
    server = await unix_server(lambda reader, writer: None, folder, "gone")
    server.close()
    await server.wait_closed()
    return server.path


@pytest.fixture
async def echo_server(sockets):
    """A server that sends a greeting, as an RFB server does, then echoes what it is sent."""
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

    server = await unix_server(handle, sockets)
    server.received, server.closed = received, closed
    yield server
    server.close()


async def test_bytes_go_both_ways_between_the_browser_and_the_screen(api, bearer, device, pool, echo_server):
    pool.viewer_socket = echo_server.path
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


async def test_the_screen_closing_closes_the_socket(api, bearer, device, pool, sockets):
    async def hang_up(reader, writer):
        writer.write(b"bye")
        await writer.drain()
        writer.close()

    server = await unix_server(hang_up, sockets)
    pool.viewer_socket = server.path
    await put(api, bearer)
    async with api.ws_connect("/viewer/task-one", headers=device) as socket:
        assert (await socket.receive(timeout=2)).data == b"bye"
        assert (await socket.receive(timeout=2)).type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED)
    server.close()


async def test_without_a_signed_in_device_there_is_no_socket(api, bearer, pool, echo_server):
    pool.viewer_socket = echo_server.path
    await put(api, bearer)
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect("/viewer/task-one")
    assert refused.value.status == 401
    assert echo_server.received == []


async def test_a_socket_from_another_website_is_refused_even_with_the_cookie(api, bearer, device, pool, echo_server):
    pool.viewer_socket = echo_server.path
    await put(api, bearer)
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect("/viewer/task-one", headers={**device, "Origin": "https://evil.example"})
    assert refused.value.status == 403
    async with api.ws_connect("/viewer/task-one", headers={**device, "Origin": f"http://127.0.0.1:{api.port}"}):
        pass


async def test_a_cookie_for_another_host_gives_no_socket(api, bearer, device, pool, echo_server):
    pool.viewer_socket = echo_server.path
    await put(api, bearer)
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect("/viewer/task-one", headers={**device, "Host": "elsewhere.example.com"})
    assert refused.value.status == 401


async def test_a_task_with_no_browser_to_show_is_503(api, bearer, device, pool):
    await put(api, bearer)
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect("/viewer/task-one", headers=device)
    assert refused.value.status == 503


async def test_a_screen_that_does_not_answer_is_502(api, bearer, device, pool, sockets):
    pool.viewer_socket = await gone_socket(sockets)
    await put(api, bearer)
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect("/viewer/task-one", headers=device)
    assert refused.value.status == 502
    assert ("viewer_closed", "task-one") in pool.calls, "a view that never opened is not counted as watching"


async def test_a_closed_task_takes_no_viewer(api, bearer, device, pool, store, echo_server):
    pool.viewer_socket = echo_server.path
    await put(api, bearer)
    store.result("task-one", 2, "done", None, "$5", [], 0.0, None)
    assert (await api.post("/v1/tasks/task-one/close", headers=bearer)).status == 200
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect("/viewer/task-one", headers=device)
    assert refused.value.status == 409
    probe = await api.get("/viewer/task-one", headers=device)
    assert probe.status == 409 and (await probe.json())["error"] == "task task-one is closed"
    assert ("viewer", "task-one") not in pool.calls and echo_server.received == []


async def test_an_unknown_task_has_no_viewer(api, device):
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect("/viewer/nothing-here", headers=device)
    assert refused.value.status == 404


# Asked without the upgrade: the console's probe after a socket failed

async def test_the_probe_of_an_open_browser_whose_screen_answers_is_200_and_keeps_no_connection(
        api, bearer, device, pool, echo_server):
    pool.viewer_socket = echo_server.path
    await put(api, bearer)
    response = await api.get("/viewer/task-one", headers=device)
    assert response.status == 200 and await response.json() == {"browser_open": True}
    await asyncio.wait_for(echo_server.closed.wait(), 2)
    assert not [call for call in pool.calls if call[0] in ("viewer", "viewer_closed")], "nothing opened, nobody watching"


async def test_the_probe_of_a_task_with_no_browser_yet_and_room_for_one_is_200_and_opens_none(
        api, bearer, device, pool, echo_server):
    pool.viewer_socket = echo_server.path
    pool.browser_open = False
    await put(api, bearer)
    response = await api.get("/viewer/task-one", headers=device)
    assert response.status == 200 and await response.json() == {"browser_open": False}
    assert ("viewer", "task-one") not in pool.calls and echo_server.received == []


async def test_the_probe_of_a_task_no_browser_can_be_opened_for_is_503(api, bearer, device, pool):
    await put(api, bearer)
    response = await api.get("/viewer/task-one", headers=device)
    assert response.status == 503
    assert await response.json() == {"error": "no browser can be opened for this task right now", "next": None}
    assert ("viewer", "task-one") not in pool.calls


async def test_the_probe_of_a_screen_that_does_not_answer_is_502(api, bearer, device, pool, sockets):
    pool.viewer_socket = await gone_socket(sockets)
    await put(api, bearer)
    response = await api.get("/viewer/task-one", headers=device)
    assert response.status == 502 and (await response.json())["error"] == "the browser's screen did not answer"


async def test_the_probe_of_a_screen_that_takes_the_connection_but_never_greets_is_502(api, bearer, device, pool,
                                                                                     sockets):
    held = []

    async def silent(reader, writer):
        held.append(writer)
        await reader.read()
        writer.close()

    server = await unix_server(silent, sockets)
    pool.viewer_socket = server.path
    await put(api, bearer)
    response = await api.get("/viewer/task-one", headers=device)
    assert response.status == 502 and len(held) == 1
    server.close()
    await server.wait_closed()
