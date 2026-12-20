"""The route table: every route in docs/architecture.md exists with its declared caller, the
caller is enforced for every kind of caller, and nothing undeclared is served."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from stealthbox.api.app import ROUTES
from tests.api.conftest import sign_in

# (method, path, who), exactly as docs/architecture.md gives them.
DOCUMENTED = {
    ("GET", "/v1/health", "none"),
    ("GET", "/v1/status", "device"),
    ("PUT", "/v1/tasks/{id}", "device"),
    ("POST", "/v1/tasks/{id}/messages", "device"),
    ("GET", "/v1/tasks/{id}", "device"),
    ("GET", "/v1/tasks", "device"),
    ("GET", "/v1/tasks/{id}/steps", "device"),
    ("GET", "/v1/tasks/{id}/shots/{name}", "device"),
    ("GET", "/v1/tasks/{id}/files/{path:.+}", "device"),
    ("POST", "/v1/tasks/{id}/stop", "device"),
    ("POST", "/v1/tasks/{id}/pause", "device"),
    ("POST", "/v1/tasks/{id}/resume", "device"),
    ("POST", "/v1/tasks/{id}/close", "device"),
    ("GET", "/v1/changes", "device"),
    ("POST", "/v1/browsers", "token"),
    ("POST", "/v1/console/browsers", "device"),
    ("GET", "/v1/proxies", "device"),
    ("GET", "/v1/browsers", "device"),
    ("GET", "/v1/browsers/{id}", "device"),
    ("POST", "/v1/browsers/{id}/close", "device"),
    ("POST", "/v1/browsers/{id}/take", "device"),
    ("POST", "/v1/browsers/{id}/give", "device"),
    ("GET", "/v1/browsers/{id}/shot", "device"),
    ("GET", "/viewer/{id}", "device"),
    ("POST", "/v1/links", "token"),
    ("GET", "/link/{code}", "code"),
    ("POST", "/link/{code}", "code"),
    ("POST", "/v1/share", "token"),
    ("DELETE", "/v1/share", "token"),
    ("POST", "/v1/smoke", "token"),
    ("GET", "/v1/smoke/{id}", "token"),
    ("GET", "/console", "none"),
    ("POST", "/console/sign-in", "none"),
    ("POST", "/console/sign-out", "none"),
    ("GET", "/v1/devices", "device"),
    ("POST", "/v1/devices/sign-out-all", "device"),
    ("POST", "/v1/devices/{id}/sign-out", "device"),
    ("POST", "/v1/password", "device"),
    ("POST", "/v1/key", "device"),
    ("GET", "/agents.md", "none"),
    # The console's own files (the application, its script and stylesheet).
    ("GET", "/console/{path:.+}", "none"),
}
SAMPLES = {"{id}": "task-one", "{name}": "step.jpg", "{path:.+}": "note.txt", "{site}": "example.com",
           "{code}": "no-such-code"}


def sample(path: str) -> str:
    for placeholder, value in SAMPLES.items():
        path = path.replace(placeholder, value)
    return path


def test_the_table_is_the_documented_routes():
    assert {(route.method, route.path, route.who) for route in ROUTES} == DOCUMENTED
    assert len(ROUTES) == len(DOCUMENTED)


def test_every_route_in_the_architecture_document_is_in_the_table():
    document = (Path(__file__).resolve().parents[2] / "docs" / "architecture.md").read_text()
    table = document.split("| Method and path | Who | What |")[1].split("\n\n")[0]
    served = {(route.method, route.path.split("{")[0].rstrip("/"), route.who) for route in ROUTES}
    for row in table.splitlines()[2:]:
        cells = row.split("|")
        who = cells[2].strip()
        for method, path in re.findall(r"`(GET|POST|PUT|DELETE) ([^`?]+)", cells[1]):
            if path.startswith("/viewer"):
                path = path.split("{")[0]
            assert (method, path.split("{")[0].rstrip("/"), who) in served, row


def test_the_router_serves_only_what_the_table_declares(api):
    declared = {(route.method, re.sub(r"\{(\w+):[^}]*\}", r"{\1}", route.path)) for route in ROUTES}
    served = {(route.method, route.resource.canonical) for route in api.app.router.routes()}
    assert served == declared


@pytest.mark.parametrize("path", ["/", "/v1", "/v1/runs", "/v1/sessions", "/mcp", "/v1/events", "/v1/chat",
                                  "/home", "/setup", "/favicon.ico", "/viewer", "/v1/tasks/task-one/extra"])
async def test_nothing_undeclared_is_served(api, bearer, path):
    response = await api.get(path, headers=bearer)
    assert response.status == 404
    assert (await response.json()).keys() == {"error", "next"}


async def test_a_wrong_method_is_a_json_405(api, bearer):
    response = await api.delete("/v1/tasks", headers=bearer)
    assert response.status == 405
    assert (await response.json()).keys() == {"error", "next"}


async def test_head_is_not_served_for_a_get_route(api, bearer):
    assert (await api.head("/v1/health")).status == 405


@pytest.mark.parametrize("route", ROUTES, ids=lambda route: f"{route.method} {route.path}")
async def test_each_route_lets_in_only_its_declared_callers(api, bearer, route):
    path = sample(route.path)
    device = await sign_in(api)
    forged = {"Authorization": "Bearer not-the-token"}

    async def status_for(headers):
        response = await api.request(route.method, path, headers=headers, allow_redirects=False)
        if route.who == "none" and response.status in (401, 403):
            # A wrong password is the page's own answer; a JSON refusal would be the guard's.
            assert response.content_type == "text/html"
            return 200
        return response.status

    if route.who == "none":
        for headers in ({}, device, bearer, forged):
            assert await status_for(headers) not in (401, 403)
    elif route.who == "code":
        for headers in ({}, device, bearer):
            assert await status_for(headers) == 410         # no such code: the same for everyone
    elif route.who == "token":
        assert await status_for({}) == 401
        assert await status_for(forged) == 401
        assert await status_for(device) == 403
        assert await status_for(bearer) not in (401, 403)
    else:
        assert await status_for({}) == 401
        assert await status_for(forged) == 401
        assert await status_for(device) not in (401, 403)
        assert await status_for(bearer) not in (401, 403)
