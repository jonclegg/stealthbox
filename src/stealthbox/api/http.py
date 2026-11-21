"""What every handler shares: errors that become JSON, reading a request, the caller."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from aiohttp import web

from stealthbox.api.context import CONTEXT, Context
from stealthbox.api.links import Link

SITE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")

# Who a request came from, after its credential was checked.
TOKEN, DEVICE, ANYONE, LINK = "token", "device", "anyone", "link"


@dataclass(frozen=True)
class Caller:
    kind: str
    device: dict | None = None
    link: Link | None = None


CALLER_KEY = web.RequestKey("caller", Caller)


class ApiError(Exception):
    """A request that cannot be done. Becomes `{"error", "next"}` with the status."""

    def __init__(self, status: int, error: str, next_step: str | None = None):
        super().__init__(error)
        self.status = status
        self.error = error
        self.next_step = next_step


class LinkGone(Exception):
    """A one-time link that was used, has expired or never existed."""


def context_of(request: web.Request) -> Context:
    return request.app[CONTEXT]


def reply(payload: dict, status: int = 200) -> web.Response:
    return web.Response(status=status, text=json.dumps(payload), content_type="application/json")


def failure(status: int, error: str, next_step: str | None) -> web.Response:
    return reply({"error": error, "next": next_step}, status)


async def read_object(request: web.Request) -> dict:
    try:
        body = await request.json()
    except json.JSONDecodeError as error:
        raise ApiError(400, "the body is not JSON", "Send a JSON object") from error
    if not isinstance(body, dict):
        raise ApiError(400, "the body must be a JSON object", None)
    return body


def text_field(body: dict, name: str) -> str:
    value = body.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ApiError(400, f'"{name}" is needed and must be text', None)
    return value


def number_query(request: web.Request, name: str, default: float, whole: bool = False) -> float:
    raw = request.query.get(name)
    if raw is None:
        return default
    try:
        value = int(raw) if whole else float(raw)
    except ValueError as error:
        raise ApiError(400, f"{name} must be a number", None) from error
    if value < 0 or value != value or value == float("inf"):
        raise ApiError(400, f"{name} must be 0 or more", None)
    return value


def site_of(value: object) -> str:
    """A site's name from what the caller gave: `example.com`, or an address on it."""
    if not isinstance(value, str):
        raise ApiError(400, "a site name is needed, such as example.com", None)
    site = value.strip().lower()
    if "://" in site:
        site = site.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0]
    if not SITE.match(site):
        raise ApiError(400, f"{value!r} is not a site name, such as example.com", None)
    return site


def file_inside(folder: Path, relative: str) -> Path:
    """The file at `relative` under `folder`, never one outside it: a `..`, an absolute path
    and a link that leads out all end as no such file."""
    if "\0" in relative:
        raise ApiError(404, "no such file", None)
    root = folder.resolve()
    candidate = (root / relative).resolve()
    if not candidate.is_relative_to(root) or not candidate.is_file():
        raise ApiError(404, "no such file", None)
    return candidate
