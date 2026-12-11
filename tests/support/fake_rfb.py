"""A fake RFB (VNC) server for the console's live view: it completes the handshake with no
authentication, answers the first screen request with one picture (a solid colour, or an
image), and records the pointer, key and clipboard messages it receives. It listens on a
unix socket, as the box's RFB servers do.

    screen = FakeScreen(width=1280, height=800)
    pool.screen_socket = screen.path        # every browser's screen
    ...
    assert screen.pointer_events() and not screen.keys()
"""

from __future__ import annotations

import shutil
import socket
import socketserver
import struct
import tempfile
import threading
import time
from pathlib import Path

from PIL import Image

SECURITY_NONE = 1
CONTROL_L, CONTROL_R, LETTER_C = 0xFFE3, 0xFFE4, 0x63
RAW, RRE = 0, 2


def socket_folder() -> Path:
    """A folder for unix sockets with a short path: macOS allows 104 bytes in one, and a
    test's own folder is longer than that. The caller removes it."""
    return Path(tempfile.mkdtemp(prefix="sb-", dir="/tmp"))


class FakeScreen:
    def __init__(self, width: int = 1280, height: int = 800, colour: tuple[int, int, int] = (40, 120, 200),
                 image: Image.Image | None = None):
        self.width, self.height = width, height
        self.colour = colour
        self.image = image.convert("RGB").resize((width, height)) if image is not None else None
        self.events: list[tuple] = []
        # What a Ctrl+C copies: sent back as the server's cut text, as x11vnc does when the
        # remote browser's clipboard changes.
        self.copies = "Copied in the browser"
        self.copy_delay = 0.0    # seconds before that text is sent, as a slow remote clipboard
        self.errors: list[str] = []             # what went wrong serving a connection, for the test to see
        self.connections = 0
        self.lock = threading.Lock()
        screen = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                with screen.lock:
                    screen.connections += 1
                try:
                    screen._serve(self.request)
                except (ConnectionError, OSError, EOFError):
                    return
                except Exception as error:
                    with screen.lock:
                        screen.errors.append(f"{type(error).__name__}: {error}")

        self.folder = socket_folder()
        self.server = socketserver.ThreadingUnixStreamServer(str(self.folder / "screen"), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def path(self) -> str:
        return str(self.folder / "screen")

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.folder)

    # What tests read

    def pointer_events(self) -> list[tuple[int, int, int]]:
        with self.lock:
            return [event[1:] for event in self.events if event[0] == "pointer"]

    def clicks(self) -> list[tuple[int, int]]:
        """Where a button went down."""
        return [(x, y) for mask, x, y in self.pointer_events() if mask & 1]

    def keys(self) -> list[tuple[bool, int]]:
        with self.lock:
            return [event[1:] for event in self.events if event[0] == "key"]

    def typed(self) -> str:
        """The printable characters pressed down, in order."""
        return "".join(chr(keysym) for down, keysym in self.keys() if down and 0x20 <= keysym <= 0xff)

    def clipboard(self) -> list[str]:
        with self.lock:
            return [event[1] for event in self.events if event[0] == "cut"]

    def forget(self) -> None:
        with self.lock:
            self.events.clear()

    def wait_for(self, check, seconds: float = 5.0):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            value = check()
            if value:
                return value
            time.sleep(0.05)
        raise AssertionError(f"the fake screen never saw what was expected; it saw {self.events}")

    # The protocol

    def _serve(self, connection: socket.socket) -> None:
        connection.sendall(b"RFB 003.008\n")
        _read(connection, 12)
        connection.sendall(bytes([1, SECURITY_NONE]))
        _read(connection, 1)
        connection.sendall(struct.pack(">I", 0))
        _read(connection, 1)                                          # ClientInit: shared
        name = b"Fake browser"
        pixel_format = struct.pack(">BBBBHHHBBB3x", 32, 24, 0, 1, 255, 255, 255, 16, 8, 0)
        connection.sendall(struct.pack(">HH", self.width, self.height) + pixel_format + struct.pack(">I", len(name)) + name)
        shifts = (16, 8, 0)
        sent = False
        control = False
        sent_copy = None
        while True:
            kind = _read(connection, 1)[0]
            if kind == 0:                                             # SetPixelFormat
                body = _read(connection, 19)
                shifts = body[13], body[14], body[15]
            elif kind == 2:                                           # SetEncodings
                _, count = struct.unpack(">BH", _read(connection, 3))
                _read(connection, 4 * count)
            elif kind == 3:                                           # FramebufferUpdateRequest
                _read(connection, 9)
                if not sent:
                    connection.sendall(self._picture(shifts))
                    sent = True
            elif kind == 4:                                           # KeyEvent
                down, key = struct.unpack(">B2xI", _read(connection, 7))
                self._record(("key", bool(down), key))
                if key in (CONTROL_L, CONTROL_R):
                    control = bool(down)
                elif down and control and key == LETTER_C and self.copies != sent_copy:
                    # Like x11vnc, only a change: a copy of the same text again sends nothing.
                    sent_copy = self.copies
                    text = self.copies.encode("latin-1")
                    message = struct.pack(">B3xI", 3, len(text)) + text                 # ServerCutText
                    if self.copy_delay:
                        threading.Timer(self.copy_delay, _send_if_open, (connection, message)).start()
                    else:
                        connection.sendall(message)
            elif kind == 5:                                           # PointerEvent
                mask, x, y = struct.unpack(">BHH", _read(connection, 5))
                self._record(("pointer", mask, x, y))
            elif kind == 6:                                           # ClientCutText
                (length,) = struct.unpack(">3xi", _read(connection, 7))
                self._record(("cut", _read(connection, abs(length)).decode("latin-1")))
            else:
                raise AssertionError(f"the console sent an RFB message the fake does not know: {kind}")

    def _record(self, event: tuple) -> None:
        with self.lock:
            self.events.append(event)

    def _picture(self, shifts: tuple[int, int, int]) -> bytes:
        header = struct.pack(">BxH", 0, 1)

        def pixel(red: int, green: int, blue: int) -> bytes:
            return struct.pack("<I", (red << shifts[0]) | (green << shifts[1]) | (blue << shifts[2]))

        if self.image is None:
            rectangle = struct.pack(">HHHHi", 0, 0, self.width, self.height, RRE)
            return header + rectangle + struct.pack(">I", 0) + pixel(*self.colour)
        rectangle = struct.pack(">HHHHi", 0, 0, self.width, self.height, RAW)
        red_shift, green_shift, blue_shift = shifts
        if (red_shift, green_shift, blue_shift) == (0, 8, 16):
            rgba = self.image.convert("RGBA").tobytes()
        else:
            rgba = b"".join(pixel(*self.image.getpixel((x, y))) for y in range(self.height) for x in range(self.width))
        return header + rectangle + rgba


def _send_if_open(connection: socket.socket, message: bytes) -> None:
    """A delayed send: the console may have gone by then."""
    try:
        connection.sendall(message)
    except OSError:
        pass


def _read(connection: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = connection.recv(size - len(data))
        if not chunk:
            raise EOFError
        data += chunk
    return data
