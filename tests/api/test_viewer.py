"""The viewer: a WebSocket bridged to a bot's browser's RFB server, on its unix socket, with the
device cookie as the credential."""

from __future__ import annotations

import asyncio
import shutil
import struct

import aiohttp
import pytest

from stealthbox.agent.types import SurfaceError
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
    pool.screen_socket = echo_server.path
    browser = pool.add_browser()
    async with api.ws_connect(f"/viewer/{browser}", headers=device, protocols=("binary",)) as socket:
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
    assert ("viewer", browser) in pool.calls
    # The watcher is let go once the view ends: a watched browser stays open.
    for _ in range(50):
        if ("viewer_closed", browser) in pool.calls:
            break
        await asyncio.sleep(0.02)
    assert ("viewer_closed", browser) in pool.calls



async def test_a_paste_leaves_the_clipboard_with_no_owner_before_it_reaches_the_screen(api, bearer, device, pool,
                                                                                    echo_server):
    """x11vnc kept owning the clipboard from one paste to the next, and the browser then pasted
    the first paste's text every time: each paste (RFB ClientCutText) is let through only once
    the clipboard has no owner."""
    pool.screen_socket = echo_server.path
    browser = pool.add_browser()
    key_event = struct.pack(">BBxxI", 4, 1, 0x61)
    cut_text = struct.pack(">BxxxI", 6, 5) + b"hello"
    async with api.ws_connect(f"/viewer/{browser}", headers=device, protocols=("binary",)) as socket:
        await socket.receive(timeout=2)                          # the greeting
        await socket.send_bytes(key_event)
        assert (await socket.receive(timeout=2)).data == key_event
        assert ("release_clipboard", browser) not in pool.calls
        await socket.send_bytes(cut_text)
        assert (await socket.receive(timeout=2)).data == cut_text
        releases = [call for call in pool.calls if call == ("release_clipboard", browser)]
        assert len(releases) == 1
    assert echo_server.received == [key_event, cut_text]



async def test_a_clipboard_that_cannot_be_released_still_lets_the_paste_through(api, bearer, device, pool,
                                                                                echo_server):
    """The release is a fix on top of pasting: when the display cannot be opened, the paste goes
    as it did before it, and the live view stays."""
    pool.screen_socket = echo_server.path
    pool.clipboard_error = SurfaceError("the display :100 could not be opened")
    browser = pool.add_browser()
    cut_text = struct.pack(">BxxxI", 6, 5) + b"hello"
    key_event = struct.pack(">BBxxI", 4, 1, 0x61)
    async with api.ws_connect(f"/viewer/{browser}", headers=device, protocols=("binary",)) as socket:
        await socket.receive(timeout=2)
        await socket.send_bytes(cut_text)
        assert (await socket.receive(timeout=2)).data == cut_text
        await socket.send_bytes(key_event)
        assert (await socket.receive(timeout=2)).data == key_event


async def test_the_screen_closing_closes_the_socket(api, bearer, device, pool, sockets):
    async def hang_up(reader, writer):
        writer.write(b"bye")
        await writer.drain()
        writer.close()

    server = await unix_server(hang_up, sockets)
    pool.screen_socket = server.path
    browser = pool.add_browser()
    async with api.ws_connect(f"/viewer/{browser}", headers=device) as socket:
        assert (await socket.receive(timeout=2)).data == b"bye"
        assert (await socket.receive(timeout=2)).type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED)
    server.close()


async def test_without_a_signed_in_device_there_is_no_socket(api, bearer, pool, echo_server, password_set):
    pool.screen_socket = echo_server.path
    browser = pool.add_browser()
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect(f"/viewer/{browser}")
    assert refused.value.status == 401
    assert echo_server.received == []


async def test_a_socket_from_another_website_is_refused_even_with_the_cookie(api, bearer, device, pool, echo_server):
    pool.screen_socket = echo_server.path
    browser = pool.add_browser()
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect(f"/viewer/{browser}", headers={**device, "Origin": "https://evil.example"})
    assert refused.value.status == 403
    async with api.ws_connect(f"/viewer/{browser}", headers={**device, "Origin": f"http://127.0.0.1:{api.port}"}):
        pass


async def test_a_cookie_for_another_host_gives_no_socket(api, bearer, device, pool, echo_server):
    pool.screen_socket = echo_server.path
    browser = pool.add_browser()
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect(f"/viewer/{browser}", headers={**device, "Host": "elsewhere.example.com"})
    assert refused.value.status == 401


async def test_a_screen_that_does_not_answer_is_502(api, bearer, device, pool, sockets):
    pool.screen_socket = await gone_socket(sockets)
    browser = pool.add_browser()
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect(f"/viewer/{browser}", headers=device)
    assert refused.value.status == 502
    assert ("viewer_closed", browser) in pool.calls, "a view that never opened is not counted as watching"


@pytest.mark.parametrize("name", ["nothing-here", "b_" + "0" * 22])
async def test_a_browser_that_is_not_open_has_no_viewer(api, device, pool, echo_server, name):
    pool.screen_socket = echo_server.path
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect(f"/viewer/{name}", headers=device)
    assert refused.value.status == 404
    probe = await api.get(f"/viewer/{name}", headers=device)
    assert probe.status == 404 and await probe.json() == {"error": f"no browser {name} is open",
                                                          "next": "stealthbox browsers"}
    assert echo_server.received == []


async def test_a_closed_browser_has_no_viewer(api, bearer, device, pool, echo_server):
    pool.screen_socket = echo_server.path
    browser = pool.add_browser()
    assert (await api.post(f"/v1/browsers/{browser}/close", headers=bearer)).status == 200
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        await api.ws_connect(f"/viewer/{browser}", headers=device)
    assert refused.value.status == 404 and ("viewer", browser) in pool.calls and echo_server.received == []


# Asked without the upgrade: the console's probe after a socket failed

async def test_the_probe_of_an_open_browser_whose_screen_answers_is_200_and_keeps_no_connection(
        api, bearer, device, pool, echo_server):
    pool.screen_socket = echo_server.path
    browser = pool.add_browser()
    response = await api.get(f"/viewer/{browser}", headers=device)
    assert response.status == 200 and await response.json() == {"browser_open": True}
    await asyncio.wait_for(echo_server.closed.wait(), 2)
    assert not [call for call in pool.calls if call[0] in ("viewer", "viewer_closed")], "nothing opened, nobody watching"


async def test_the_probe_of_a_screen_that_does_not_answer_is_502(api, bearer, device, pool, sockets):
    pool.screen_socket = await gone_socket(sockets)
    browser = pool.add_browser()
    response = await api.get(f"/viewer/{browser}", headers=device)
    assert response.status == 502 and (await response.json())["error"] == "the browser's screen did not answer"


async def test_the_probe_of_a_screen_that_takes_the_connection_but_never_greets_is_502(api, bearer, device, pool,
                                                                                     sockets):
    held = []

    async def silent(reader, writer):
        held.append(writer)
        await reader.read()
        writer.close()

    server = await unix_server(silent, sockets)
    pool.screen_socket = server.path
    browser = pool.add_browser()
    response = await api.get(f"/viewer/{browser}", headers=device)
    assert response.status == 502 and len(held) == 1
    server.close()
    await server.wait_closed()
