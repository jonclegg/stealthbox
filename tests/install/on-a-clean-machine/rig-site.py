"""Serves the repository for a clean-machine test where a bot installs it, inside the machine.

    http://127.0.0.1:8080/                    the repository's files (the address the bot is given)
    https://raw.githubusercontent.com/jonclegg/stealthbox/main/<file>
                                              the same files, so the install command AGENTS.md
                                              gives works as written (the machine's hosts file points
                                              that name here, and its trust store holds the rig's CA)

Run as root by rig.sh: python3 rig-site.py <site folder> <certificate> <key>
"""

import functools
import http.server
import ssl
import sys
import threading

site, certificate, key = sys.argv[1:4]
PREFIX = "/jonclegg/stealthbox/main/"


class Raw(http.server.SimpleHTTPRequestHandler):
    def translate_path(self, path):
        if not path.startswith(PREFIX):
            return "/nonexistent"
        return super().translate_path("/" + path[len(PREFIX):])


plain = http.server.ThreadingHTTPServer(("127.0.0.1", 8080), functools.partial(http.server.SimpleHTTPRequestHandler, directory=site))
secure = http.server.ThreadingHTTPServer(("127.0.0.1", 443), functools.partial(Raw, directory=site))
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(certificate, key)
secure.socket = context.wrap_socket(secure.socket, server_side=True)
threading.Thread(target=plain.serve_forever, daemon=True).start()
secure.serve_forever()
