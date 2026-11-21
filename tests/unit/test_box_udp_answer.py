"""WebRTC behind a proxy, answered in the box: the STUN answer and the firewall rules."""

import asyncio
import ipaddress
import os
import socket
import struct

import pytest

from stealthbox.box import udp_answer


def binding_request(attributes=b"", transaction=b"t" * 12):
    return struct.pack("!HHI", 0x0001, len(attributes), udp_answer.STUN_COOKIE) + transaction + attributes


def attribute(kind, value):
    return struct.pack("!HH", kind, len(value)) + value + b"\0" * (-len(value) % 4)


def mapped_address(response):
    kind, length, cookie = struct.unpack_from("!HHI", response)
    assert (kind, cookie) == (0x0101, udp_answer.STUN_COOKIE)
    assert length == len(response) - 20
    attribute_kind, size, _, family, port, address = struct.unpack_from("!HHBBHI", response, 20)
    assert (attribute_kind, size, family) == (0x0020, 8, 1)
    return (str(ipaddress.IPv4Address(address ^ udp_answer.STUN_COOKIE)),
            port ^ (udp_answer.STUN_COOKIE >> 16))


def test_a_binding_request_is_answered_with_the_exit_address():
    request = binding_request(attribute(0x8028, b"\0\0\0\0"))
    response = udp_answer.stun_answer(request, "198.51.100.14", 51234)
    assert response[8:20] == b"t" * 12
    assert mapped_address(response) == ("198.51.100.14", 51234)


def test_an_ice_check_to_a_peer_gets_no_answer():
    assert udp_answer.stun_answer(binding_request(attribute(0x0006, b"ab:cd")), "198.51.100.14", 1) is None


@pytest.mark.parametrize("message", [
    b"",
    b"\x16\x03\x01" + b"\0" * 40,                                      # not STUN (a QUIC or TLS packet)
    struct.pack("!HHI", 0x0001, 0, 0x12345678) + b"t" * 12,            # no magic cookie
    struct.pack("!HHI", 0x0101, 0, udp_answer.STUN_COOKIE) + b"t" * 12,  # a response, not a request
    binding_request()[:-1],                                            # cut short
    struct.pack("!HHI", 0x0001, 8, udp_answer.STUN_COOKIE) + b"t" * 12 + struct.pack("!HH", 0x8028, 40) + b"\0" * 4,
])
def test_anything_else_gets_no_answer(message):
    assert udp_answer.stun_answer(message, "198.51.100.14", 1) is None


def test_the_rules_redirect_ipv4_udp_and_drop_what_else_leaves():
    rules = udp_answer.group_rules(42000, 3479, [("203.0.113.5", 1000)])
    lines = rules.strip().split("\n")
    assert lines[0] == ('add rule inet stealthbox_udp nat_out meta skgid 42000 meta nfproto ipv4 meta l4proto udp '
                        'oifname != "lo" redirect to :3479')
    assert lines[1:] == [
        'add rule inet stealthbox_udp filter_out meta skgid 42000 oifname "lo" accept',
        "add rule inet stealthbox_udp filter_out meta skgid 42000 ip daddr 127.0.0.1 udp dport 3479 accept",
        "add rule inet stealthbox_udp filter_out meta skgid 42000 ip daddr 203.0.113.5 tcp dport 1000 accept",
        "add rule inet stealthbox_udp filter_out meta skgid 42000 counter drop",
    ]


def test_the_local_relay_needs_no_rule_of_its_own():
    assert udp_answer.proxy_endpoints("http://127.0.0.1:41234") == []


def test_a_proxy_host_is_allowed_at_each_of_its_addresses():
    assert udp_answer.proxy_endpoints("http://203.0.113.5:1000") == [("203.0.113.5", 1000)]
    assert udp_answer.proxy_endpoints("socks5://[2001:db8::1]:1080") == [("2001:db8::1", 1080)]


def test_a_proxy_without_a_port_is_refused():
    with pytest.raises(ValueError):
        udp_answer.proxy_endpoints("http://203.0.113.5")


def test_the_responder_answers_and_keeps_a_port_per_socket():
    async def run():
        loop = asyncio.get_running_loop()
        transport, responder = await loop.create_datagram_endpoint(
            lambda: udp_answer.StunResponder("198.51.100.14"), local_addr=("127.0.0.1", 0))
        address = transport.get_extra_info("sockname")
        client = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        client.setblocking(False)
        answers = []
        try:
            for _ in range(2):
                client.sendto(binding_request(transaction=os.urandom(12)), address)
                answers.append(mapped_address(await asyncio.wait_for(loop.sock_recv(client, 2048), 2)))
            responder.exit_ip = "198.51.100.20"
            client.sendto(binding_request(), address)
            answers.append(mapped_address(await asyncio.wait_for(loop.sock_recv(client, 2048), 2)))
        finally:
            client.close()
            transport.close()
        return answers

    first, second, after_move = asyncio.run(run())
    assert first == second and first[0] == "198.51.100.14"
    assert after_move == ("198.51.100.20", first[1])


def test_the_answer_needs_an_ipv4_exit():
    answer = udp_answer.UdpAnswer("http://127.0.0.1:2")
    answer._responder = udp_answer.StunResponder(None)
    for exit_ip in (None, "2001:db8::1"):
        with pytest.raises(RuntimeError):
            answer.answer_with(exit_ip)
    assert answer.answer_with("198.51.100.14") == udp_answer.GROUP == 42000
    assert answer._responder.exit_ip == "198.51.100.14"


def test_nothing_is_answered_before_a_proxied_browser_has_an_exit():
    sent = []
    responder = udp_answer.StunResponder(None)
    responder.transport = type("Transport", (), {"sendto": lambda self, data, address: sent.append(data)})()
    responder.datagram_received(binding_request(), ("127.0.0.1", 5000))
    assert sent == []
    responder.exit_ip = "198.51.100.14"
    responder.datagram_received(binding_request(), ("127.0.0.1", 5000))
    assert mapped_address(sent[0])[0] == "198.51.100.14"


def test_the_rules_replace_any_a_previous_control_server_set():
    ruleset = udp_answer.base_ruleset()
    assert ruleset.startswith("table inet stealthbox_udp\ndelete table inet stealthbox_udp\n")


def test_starting_loads_the_rules_and_listens_on_the_fixed_port(monkeypatch):
    loaded = []
    monkeypatch.setattr(udp_answer, "run_nft", loaded.append)
    monkeypatch.setattr(udp_answer, "PORT", 0)

    async def run():
        answer = udp_answer.UdpAnswer("http://127.0.0.1:41234")
        await answer.start()
        answer.close()

    asyncio.run(run())
    assert "meta skgid 42000" in loaded[0] and loaded[0].startswith("table inet stealthbox_udp")
