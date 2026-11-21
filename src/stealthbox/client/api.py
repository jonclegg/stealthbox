"""The HTTP side of the client. The network and the token file are where the outside world comes in."""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from pathlib import Path

from stealthbox.client.result import EXIT_OWNER, ClientError

# The API's one status for "the owner has to do something first" (no model key, no console password).
PRECONDITION_FAILED = 412
UNAUTHORIZED = 401


class Api:
    def __init__(self, base_url: str, token_path: Path, request_seconds: float):
        self.base_url = base_url
        self.token_path = token_path
        self.request_seconds = request_seconds
        self.token: str | None = None
        # A proxy in the environment must never sit between the client and its own box.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(self, path: str, timeout: float | None = None) -> dict:
        return self.request("GET", path, None, timeout or self.request_seconds)

    def put(self, path: str, body: dict) -> dict:
        return self.request("PUT", path, body, self.request_seconds)

    def post(self, path: str, body: dict | None = None, timeout: float | None = None) -> dict:
        return self.request("POST", path, body if body is not None else {}, timeout or self.request_seconds)

    def delete(self, path: str) -> dict:
        return self.request("DELETE", path, None, self.request_seconds)

    def request(self, method: str, path: str, body: dict | None, timeout: float) -> dict:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            self.base_url + path, data=data, method=method,
            headers={"Authorization": f"Bearer {self.read_token()}", "Content-Type": "application/json"})
        try:
            with self.opener.open(request, timeout=timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            raise self.refusal(error) from error
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as error:
            raise self.unreachable(error, timeout) from error
        return self.decode(raw)

    def read_token(self) -> str:
        if self.token is None:
            try:
                self.token = self.token_path.read_text().strip()
            except FileNotFoundError:
                self.token = ""
            if not self.token:
                raise ClientError(f"there is no API token at {self.token_path}", "stealthbox start")
        return self.token

    def refusal(self, error: urllib.error.HTTPError) -> ClientError:
        if error.code == UNAUTHORIZED:
            # The API's own words for a refused credential are about cookies and headers, which the client
            # has no say in: what it can say is that the token it read is not the running box's.
            return ClientError(f"the Stealthbox API did not accept the token in {self.token_path}", "stealthbox start")
        try:
            body = json.loads(error.read())
        except ValueError:
            body = None
        if isinstance(body, dict) and isinstance(body.get("error"), str):
            exit_code = EXIT_OWNER if error.code == PRECONDITION_FAILED else 1
            return ClientError(body["error"], body.get("next"), exit_code, status=error.code)
        return ClientError(f"the Stealthbox API answered HTTP {error.code} with no error message", None)

    def unreachable(self, error: Exception, timeout: float) -> ClientError:
        reason = getattr(error, "reason", error)
        if isinstance(reason, TimeoutError):
            return ClientError(f"the Stealthbox API at {self.base_url} did not answer within {timeout:g} seconds",
                               "stealthbox status")
        return ClientError(f"the Stealthbox API at {self.base_url} is not reachable ({reason})", "stealthbox start")

    def decode(self, raw: bytes) -> dict:
        if not raw:
            return {}
        try:
            body = json.loads(raw)
        except ValueError as error:
            raise ClientError("the Stealthbox API answered with something that is not JSON", None) from error
        if not isinstance(body, dict):
            raise ClientError("the Stealthbox API answered with JSON that is not an object", None)
        return body
