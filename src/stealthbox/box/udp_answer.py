"""WebRTC behind an HTTP proxy, answered in the box (STEALTHBOX_UDP_ANSWER=1).

An HTTP proxy carries no UDP. Left alone, WebRTC asks STUN straight from the
host and hands the page the datacenter's address next to the proxy's (the
detector saw WebRTC leave from 203.0.113.10 while the page came from
198.51.100.14). With UDP kept to the proxy (disable_non_proxied_udp) it gathers no
candidates at all, which home Chrome never does (the detector's bot finding
"WebRTC gathered no candidates at all").

So a proxy's browsers run under a group of their own, and nftables, by that
group (meta skgid):
- sends their IPv4 UDP leaving the box to a responder here, which answers a STUN
  binding request with the proxy's exit IP: a server-reflexive candidate on the
  address the page already sees, and nothing leaves the host;
- drops the rest of their traffic leaving the box: IPv6 (the exit has none),
  and TCP anywhere but the proxy (WebRTC's TCP candidates and TURN would
  connect from the host).
Their WebRTC then runs under Chrome's default policy (persona.set_webrtc_policy):
mDNS host candidates and one srflx, as at home.

Requests that carry USERNAME are ICE connectivity checks to a peer, not STUN
binding requests to a server; they get no answer, as from a network that drops
peer-to-peer UDP. The box needs NET_ADMIN (box/compose.yml).
"""

import asyncio
import ipaddress
import logging
import random
import socket
import struct
import subprocess
from urllib.parse import urlsplit

logger = logging.getLogger("stealthbox.box")

STUN_COOKIE = 0x2112A442
STUN_BINDING_REQUEST = 0x0001
STUN_BINDING_SUCCESS = 0x0101
STUN_USERNAME = 0x0006
STUN_XOR_MAPPED_ADDRESS = 0x0020
STUN_HEADER = struct.Struct("!HHI12s")

TABLE = "stealthbox_udp"
# The proxy's browsers run under this group, and their STUN goes to this port.
GROUP = 42000
PORT = 3479


def stun_attributes(message: bytes) -> list[int] | None:
    """The attribute types of a STUN binding request, or None if it is not one."""
    if len(message) < STUN_HEADER.size:
        return None
    kind, length, cookie, _ = STUN_HEADER.unpack_from(message)
    if kind != STUN_BINDING_REQUEST or cookie != STUN_COOKIE or STUN_HEADER.size + length != len(message):
        return None
    types, offset = [], STUN_HEADER.size
    while offset + 4 <= len(message):
        attribute, size = struct.unpack_from("!HH", message, offset)
        types.append(attribute)
        offset += 4 + size + (-size % 4)
    return types if offset == len(message) else None


def stun_answer(request: bytes, mapped_ip: str, mapped_port: int) -> bytes | None:
    """The binding success response a STUN server would send, with XOR-MAPPED-ADDRESS
    the given address; None for anything but a plain binding request."""
    attributes = stun_attributes(request)
    if attributes is None or STUN_USERNAME in attributes:
        return None
    transaction = request[8:20]
    address = int(ipaddress.IPv4Address(mapped_ip)) ^ STUN_COOKIE
    mapped = struct.pack("!HHBBHI", STUN_XOR_MAPPED_ADDRESS, 8, 0, 1, mapped_port ^ (STUN_COOKIE >> 16), address)
    return struct.pack("!HHI", STUN_BINDING_SUCCESS, len(mapped), STUN_COOKIE) + transaction + mapped


class StunResponder(asyncio.DatagramProtocol):
    """Answers one proxy's browsers. Each of their sockets keeps one mapped port,
    as a home router's NAT does."""

    def __init__(self, exit_ip: str | None):
        self.exit_ip = exit_ip
        self.transport: asyncio.DatagramTransport | None = None
        self._ports: dict[tuple, int] = {}

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, address):
        if self.exit_ip is None:
            # No proxied browser has started yet, so the exit is not known.
            return
        port = self._ports.setdefault(address, random.randrange(1024, 65536))
        answer = stun_answer(data, self.exit_ip, port)
        if answer is not None:
            self.transport.sendto(answer, address)


def base_ruleset() -> str:
    # Replace the table if a restart kept the network namespace.
    return (f"table inet {TABLE}\ndelete table inet {TABLE}\n"
            f"table inet {TABLE} {{\n"
            "  chain nat_out { type nat hook output priority dstnat; policy accept; }\n"
            "  chain filter_out { type filter hook output priority filter; policy accept; }\n"
            "}\n")


def group_rules(group: int, port: int, proxy_endpoints: list[tuple[str, int]]) -> str:
    """One proxy's rules: its IPv4 UDP leaving the box to the responder; then, for
    whatever is still leaving after that, TCP to the proxy only and nothing else."""
    # The filter chain sees a redirected packet with its new address but its old
    # interface, so the responder is let through by address and port.
    rules = [f"add rule inet {TABLE} nat_out meta skgid {group} meta nfproto ipv4 meta l4proto udp "
             f'oifname != "lo" redirect to :{port}',
             f'add rule inet {TABLE} filter_out meta skgid {group} oifname "lo" accept',
             f"add rule inet {TABLE} filter_out meta skgid {group} ip daddr 127.0.0.1 udp dport {port} accept"]
    for address, proxy_port in proxy_endpoints:
        family = "ip" if ipaddress.ip_address(address).version == 4 else "ip6"
        rules.append(f"add rule inet {TABLE} filter_out meta skgid {group} {family} daddr {address} "
                     f"tcp dport {proxy_port} accept")
    rules.append(f"add rule inet {TABLE} filter_out meta skgid {group} counter drop")
    return "\n".join(rules) + "\n"


def proxy_endpoints(chrome_proxy_server: str) -> list[tuple[str, int]]:
    """Where Chrome connects for --proxy-server: nothing to allow for the local relay
    (loopback is allowed), else each address of the proxy's host."""
    parts = urlsplit(chrome_proxy_server if "://" in chrome_proxy_server else f"http://{chrome_proxy_server}")
    if parts.port is None:
        raise ValueError("the proxy given to Chrome has no port")
    try:
        if ipaddress.ip_address(parts.hostname).is_loopback:
            return []
    except ValueError:
        pass
    addresses = {info[4][0] for info in socket.getaddrinfo(parts.hostname, parts.port, proto=socket.IPPROTO_TCP)}
    return [(address, parts.port) for address in sorted(addresses)]


def run_nft(ruleset: str) -> None:
    result = subprocess.run(["nft", "-f", "-"], input=ruleset, text=True, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(f"nft failed: {result.stderr.strip()}")


class UdpAnswer:
    """The proxy's group rules and its responder. Made when the control server starts,
    so a restarted one answers the browsers it left running; the rules replace any a
    previous one set."""

    def __init__(self, chrome_proxy_server: str):
        self._chrome_proxy_server = chrome_proxy_server
        self._responder: StunResponder | None = None

    async def start(self) -> None:
        endpoints = await asyncio.to_thread(proxy_endpoints, self._chrome_proxy_server)
        await asyncio.to_thread(run_nft, base_ruleset() + group_rules(GROUP, PORT, endpoints))
        _, self._responder = await asyncio.get_running_loop().create_datagram_endpoint(
            lambda: StunResponder(None), local_addr=("127.0.0.1", PORT))
        logger.info("WebRTC behind the proxy answered in the box (group %d, port %d)", GROUP, PORT)

    def answer_with(self, exit_ip: str | None) -> int:
        """Answer with this exit IP from now on (the address the latest launch resolved);
        the group to start a proxied browser under."""
        if exit_ip is None or ipaddress.ip_address(exit_ip).version != 4:
            raise RuntimeError(f"WebRTC needs the proxy's IPv4 exit address to answer with, not {exit_ip}")
        self._responder.exit_ip = exit_ip
        return GROUP

    def close(self) -> None:
        if self._responder is not None and self._responder.transport is not None:
            self._responder.transport.close()
        self._responder = None
