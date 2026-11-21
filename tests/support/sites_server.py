"""The local test sites: the pages under tests/support/sites, and a few answers made per request.

One server on 127.0.0.1, reached under several names so the browser treats them as
different sites: http://localhost:<port> is the sites' own address, http://127.0.0.1:<port>
another site (a cross-origin frame), and http://challenge.example.localhost:<port>
Cloudflare's challenge frame, which Chromium resolves to this machine and, being another
site, runs out of process as it runs Cloudflare's own. "{{PORT}}" in a page is the port.

`Sites(tls=True)` serves the same pages over HTTPS with a certificate of its own, for a
browser started with `--ignore-certificate-errors` and `host_rules()`: then any
https://<name>.test/ is this server, as a real site's front page is https://<site>/, and
https://<kind>.check.test/ is a front page showing that kind of bot check.
"""

from __future__ import annotations

import datetime
import http.server
import io
import ssl
import tempfile
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from PIL import Image

PAGES = Path(__file__).resolve().parent / "sites"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css"}

# A page for each kind of bot check the bot-check module recognises: its wording, or its widget.
CHECK_KINDS = {
    "press_and_hold": "<p>Press &amp; Hold to confirm you are a human (and not a bot).</p>",
    "image_captcha": "<p>Select all images with traffic lights</p>",
    "slider": "<p>Slide to verify</p>",
    "robot_or_human": "<h1>Robot or human?</h1>",
    "access_denied": "<h1>Access Denied</h1><p>Reference #18.2f1d3e17.1700000000</p>",
    "human_verification": "<h1>Human verification</h1>",
    "access_restricted": "<p>Access is temporarily restricted</p>",
    "device_check": "<p>Verifying the device...</p>",
    "too_many_requests": '<pre>{"message": "Too Many Requests", "ip": "203.0.113.9"}</pre>',
    "error_page": "<p>Something went wrong on our end</p>",
    "interstitial": "<title>Just a moment...</title><p>Checking your browser</p>",
    "cloudflare_challenge": '<div id="challenge-widget" style="width:300px; height:65px; background:#eee"></div>',
    "cloudflare_turnstile": '<div class="vendor-widget" style="width:300px; height:65px; background:#eee"></div>',
    "a captcha": '<div class="vendor-widget" style="width:304px; height:78px; background:#eee"></div>',
    "a captcha": '<div class="vendor-widget" style="width:304px; height:78px; background:#eee"></div>',
    "a vendor": '<div id="vendor-captcha" style="width:300px; height:100px; background:#eee"></div>',
    "a captcha": '<div class="vendor-widget" style="width:300px; height:100px; background:#eee"></div>',
    "a vendor": '<div id="datadome-captcha" style="width:300px; height:100px; background:#eee"></div>',
    "aws_waf": '<awswaf-captcha style="display:block; width:300px; height:100px; background:#eee"></awswaf-captcha>',
}
RESULTS = [("Kettle reviews 2026", "https://localhost/reviews"), ("Buy a kettle", "https://localhost/shop/")]


class Handler(http.server.BaseHTTPRequestHandler):
    server: "Sites"

    def log_message(self, *_args) -> None:
        pass

    def _send(self, status: int, body: bytes, content_type: str, headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _html(self, html: str) -> None:
        self._send(200, html.replace("{{PORT}}", str(self.server.port)).encode(), TYPES[".html"])

    def do_GET(self) -> None:  # noqa: N802 - http.server's name
        url = urlparse(self.path)
        query = parse_qs(url.query)
        path = url.path
        self.server.requests.append(path)
        self.server.request_headers.append((self.path, dict(self.headers)))
        host = (self.headers.get("Host") or "").split(":")[0]
        if path == "/" and host.endswith(".check.test"):
            kind = host.removesuffix(".check.test").replace("-", "_")
            self._html(f"<title>A shop</title><body>{CHECK_KINDS[kind]}<p>Welcome to the shop.</p></body>")
            return
        if path == "/" and host.endswith(".test"):
            # A site's own search, as a real front page has: callers are told to use it.
            self._html(f"<title>{host}</title><h1>Welcome to {host}</h1><p>The front page.</p>"
                       f'<form action="/shop/"><input type="search" name="q" aria-label="Search {host}"></form>')
            return
        if path == "/never":
            # Answers nothing until the server stops: a page that never loads.
            self.server.stopping.wait()
            return
        if path == "/download/report.csv":
            self._send(200, b"date,total\n2026-11-20,42\n", "text/csv",
                       {"Content-Disposition": 'attachment; filename="report.csv"'})
            return
        if path.startswith("/images/photo-") and path.endswith(".jpg"):
            width = int(query.get("w", ["800"])[0])
            number = int(path.removeprefix("/images/photo-").removesuffix(".jpg"))
            image = Image.new("RGB", (width, width * 3 // 4), (40 * number % 255, 90, 160))
            out = io.BytesIO()
            image.save(out, "JPEG", quality=80)
            self._send(200, out.getvalue(), "image/jpeg")
            return
        if path.startswith("/checks/kind/"):
            kind = path.removeprefix("/checks/kind/")
            self._html(f"<title>A shop</title><body>{CHECK_KINDS[kind]}<p>Welcome to the shop.</p></body>")
            return
        if path == "/bing/search":
            words = query.get("q", [""])[0]
            if query.get("challenge") and not self.server.cleared:
                self._html((PAGES / "bing" / "challenge.html").read_text().replace("{{QUERY}}", words))
                return
            items = "".join(f'<li class="b_algo"><h2><a href="{href}">{title}</a></h2><cite>{href}</cite></li>'
                            for title, href in RESULTS)
            self._html(f"<title>{words} - Search</title><ol id='b_results'>{items}</ol>")
            return
        if path == "/bing/cleared":
            self.server.cleared = True
            self._send(204, b"", "text/plain")
            return
        file = (PAGES / path.lstrip("/")).resolve()
        if file.is_dir():
            file = file / "index.html"
        if not file.is_relative_to(PAGES) or not file.is_file():
            self._send(404, b"<title>Not found</title><p>Not found</p>", TYPES[".html"])
            return
        if file.suffix == ".html":
            self._html(file.read_text())
        else:
            self._send(200, file.read_bytes(), TYPES.get(file.suffix, "application/octet-stream"))


class Sites(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, tls: bool = False) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.port = self.server_address[1]
        if tls:
            self.socket = certified().wrap_socket(self.socket, server_side=True)
        self.stopping = threading.Event()
        self.requests: list[str] = []
        self.request_headers: list[tuple[str, dict]] = []    # (path and query, headers) of each GET
        self.cleared = False
        threading.Thread(target=self.serve_forever, name="sites", daemon=True).start()

    @property
    def base(self) -> str:
        return f"http://localhost:{self.port}"

    @property
    def other(self) -> str:
        """The same server as another site."""
        return f"http://127.0.0.1:{self.port}"

    def host_rules(self) -> str:
        """Chromium's switch that sends every *.test name to this server."""
        return f"--host-resolver-rules=MAP *.test 127.0.0.1:{self.port}"

    def stop(self) -> None:
        self.stopping.set()
        self.shutdown()


def certified() -> ssl.SSLContext:
    """A server context with a self-signed certificate made now."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test sites")])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                   .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
                   .not_valid_after(now + datetime.timedelta(days=7)).sign(key, hashes.SHA256()))
    folder = Path(tempfile.mkdtemp(prefix="sites-tls-"))
    (folder / "certificate.pem").write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    (folder / "key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                       serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(folder / "certificate.pem", folder / "key.pem")
    return context
