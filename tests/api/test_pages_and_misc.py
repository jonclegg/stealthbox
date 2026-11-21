"""Health, status, the document for bots, smoke, saved logins, the console's files, and error bodies."""

from __future__ import annotations

import ast
import logging
from dataclasses import replace
from pathlib import Path

import pytest
from aiohttp.test_utils import TestServer
from yarl import URL

from stealthbox import VERSION
from stealthbox import data as data_module
from stealthbox.api.app import create_app
from stealthbox.api.context import CONTEXT
from stealthbox.data import write_private
from stealthbox.tasks.log import DONE
from tests.api.conftest import sign_in
from tests.api.test_task_routes import put
from tests.support.fakes import SMOKE_RESULT

# Health and status

async def test_health_needs_nothing(api):
    response = await api.get("/v1/health")
    assert response.status == 200 and await response.json() == {"ok": True}


async def test_status_says_what_is_ready_and_what_is_set_up(api, bearer, data, pool):
    data.model_key.unlink()
    status = await (await api.get("/v1/status", headers=bearer)).json()
    assert status == {"ready": True, "browser": {"ready": True, "browsers": 0, "waiting": 0, "memory": 0.0},
                      "model_key_set": False, "console_password_set": False, "share_url": None,
                      "console_url": "http://127.0.0.1:8423/console", "version": VERSION}
    data.model_key.write_text("sk-or-v1-x\n")
    pool.ready = False
    await sign_in(api)
    status = await (await api.get("/v1/status", headers=bearer)).json()
    assert status["ready"] is False and status["model_key_set"] and status["console_password_set"]
    assert "sk-or-v1-x" not in str(status)


async def test_a_console_device_may_read_the_status_which_holds_no_secret(api, bearer, device, data):
    """Settings shows the share address and what is set up; nobody signed in gets nothing."""
    assert (await api.get("/v1/status")).status == 401
    response = await api.get("/v1/status", headers=device)
    assert response.status == 200
    status = await response.json()
    assert status == await (await api.get("/v1/status", headers=bearer)).json()
    for secret in (api.token, data.model_key.read_text().strip()):
        assert secret not in str(status)


# The document for bots

async def test_agents_md_is_public_and_is_the_repository_document(api):
    response = await api.get("/agents.md")
    assert response.status == 200 and response.content_type == "text/markdown"
    assert await response.text() == "# Stealthbox for bots\n"


async def test_agents_md_missing_is_a_clear_json_404(api, agents_document):
    agents_document.unlink()
    response = await api.get("/agents.md")
    assert response.status == 404 and (await response.json())["error"] == "this install has no AGENTS.md"


# Smoke

async def test_smoke_starts_and_reports(api, bearer, smoke, data):
    response = await api.post("/v1/smoke", json={"sites": ["Example.com", "https://shop.example.org/home"]},
                              headers=bearer)
    assert response.status == 202 and await response.json() == {"id": "smoke-1"}
    assert smoke.started == [["example.com", "shop.example.org"]]
    report = await api.get("/v1/smoke/smoke-1", headers=bearer)
    # With no host folder set, the screenshot's path is the data folder's own.
    screenshot = str(data.root / SMOKE_RESULT["screenshot"])
    assert await report.json() == {"id": "smoke-1", "state": "done", "results": [{**SMOKE_RESULT, "screenshot": screenshot}]}


async def test_paths_are_given_as_the_host_sees_the_data_folder(config, data, store, pool, share, logins, smoke,
                                                               key_checks, agents_document, clock, aiohttp_client,
                                                               monkeypatch):
    """The data folder is a folder on the host mounted into the box: a path inside the box
    means nothing to a caller, so files and screenshots are named where the host has them."""
    host = replace(config, host_data_dir="/home/owner/.stealthbox2/data")
    write_private(data.model_key, b"sk-or-v1-test\n")
    api = await aiohttp_client(TestServer(create_app(host, data, store, pool, share, logins, smoke,
                                                     validate_key=key_checks,
                                                     clock=clock)))
    bearer = {"Authorization": f"Bearer {data.api_token.read_text().strip()}"}
    task = await (await api.put("/v1/tasks/task-one", json={"message": "Find the price"}, headers=bearer)).json()
    assert task["files_folder"] == "/home/owner/.stealthbox2/data/tasks/task-one/files"
    listed = (await (await api.get("/v1/tasks", headers=bearer)).json())["tasks"][0]
    assert listed["files_folder"] == task["files_folder"]
    await api.post("/v1/smoke", json={"sites": ["example.com"]}, headers=bearer)
    write_private(data.folder("smoke", "1") / "example.com.jpg", b"jpeg")
    write_private(data.folder("tasks", "task-one", "files") / "report.csv", b"x\n")
    # As root with someone else's data folder, which is when files are handed over: when they
    # are written, never when a task or a smoke run is read.
    given = []
    monkeypatch.setattr(data_module.os, "geteuid", lambda: 0)
    monkeypatch.setattr(data_module.os, "chown", lambda path, uid, gid, **options: given.append(str(path)))
    report = await (await api.get("/v1/smoke/smoke-1", headers=bearer)).json()
    assert report["results"][0]["screenshot"] == "/home/owner/.stealthbox2/data/smoke/1/example.com.jpg"
    read = await (await api.get("/v1/tasks/task-one", headers=bearer)).json()
    assert read["files_folder"] == task["files_folder"]
    await api.get("/v1/tasks", headers=bearer)
    assert given == [], "reading changed owners on disk"


async def test_smoke_with_no_body_uses_the_default_sites(api, bearer, smoke):
    assert (await api.post("/v1/smoke", headers=bearer)).status == 202
    assert smoke.started == [[]]


async def test_an_unknown_smoke_is_404(api, bearer):
    assert (await api.get("/v1/smoke/smoke-9", headers=bearer)).status == 404


@pytest.mark.parametrize("sites", ["example.com", ["not a site"], [7], ["a.example.com"] * 21])
async def test_bad_smoke_sites_are_400(api, bearer, sites):
    assert (await api.post("/v1/smoke", json={"sites": sites}, headers=bearer)).status == 400


# Saved logins

async def test_saved_logins_are_listed_without_passwords_and_can_be_forgotten(api, bearer, device, logins):
    logins.save("example.com", "me@example.com", "hunter2")
    for headers in (device, bearer):
        listing = await (await api.get("/v1/logins", headers=headers)).json()
        assert listing == {"logins": [{"site": "example.com", "username": "me@example.com", "when": 1_700_000_000.0}]}
    assert "hunter2" not in await (await api.get("/v1/logins", headers=device)).text()
    forgotten = await api.delete("/v1/logins/example.com", headers=device)
    assert forgotten.status == 200 and await forgotten.json() == {"site": "example.com", "forgotten": True}
    assert (await (await api.get("/v1/logins", headers=device)).json())["logins"] == []
    again = await api.delete("/v1/logins/example.com", headers=device)
    assert again.status == 404 and (await again.json()).keys() == {"error", "next"}


# The console's files

async def test_the_console_page_is_the_app_for_a_signed_in_device_and_the_sign_in_page_for_anyone_else(api, device):
    app = await api.get("/console", headers=device)
    assert app.status == 200 and "Stealthbox console" in await app.text()
    page = await api.get("/console")
    text = await page.text()
    assert page.status == 200 and 'action="/console/sign-in"' in text and "Stealthbox console" not in text
    assert 'name="password"' in text and "<h1>Sign in to the console</h1>" in text


async def test_the_sign_in_page_after_a_wrong_password_says_so_and_escapes(api):
    api.app[CONTEXT].password.set("correct horse battery staple")
    response = await api.post("/console/sign-in", data={"password": "x", "task": "task-one"})
    text = await response.text()
    assert response.status == 401 and "Wrong password. 4 tries left" in text
    assert 'value="task-one"' in text


async def test_the_stylesheet_and_script_are_served_to_anyone_but_the_app_page_and_templates_are_not(api):
    css = await api.get("/console/style.css")
    assert css.status == 200 and css.content_type == "text/css"
    for path in ("/console/index.html", "/console/sign-in.html", "/console/pages/key.html",
                 "/console/pages/layout.html", "/console/nothing.js", "/console/pages", "/console/"):
        response = await api.get(path)
        assert response.status in (404, 405) and (await response.json()).keys() == {"error", "next"}, path


@pytest.mark.parametrize("encoded", ["..%2Fconfig.py", "%2E%2E%2Fapp.py", "..%2F..%2Fshare.py", "%2Fetc%2Fpasswd",
                                     "pages%2F..%2Findex.html", "x%00"])
async def test_the_console_files_cannot_be_climbed_out_of(api, encoded):
    response = await api.get(URL(f"/console/{encoded}", encoded=True))
    assert response.status == 404 and (await response.json()).keys() == {"error", "next"}


async def test_everything_is_marked_private_and_unframeable(api, bearer):
    for response in (await api.get("/v1/health"), await api.get("/console/style.css"), await api.get("/console"),
                     await api.get("/v1/status"), await api.get("/agents.md")):
        assert response.headers["Cache-Control"] == "no-store, private"
        assert response.headers["X-Frame-Options"] == "DENY"
        assert response.headers["X-Content-Type-Options"] == "nosniff"


# Errors

async def test_an_unhandled_error_is_a_json_500_with_no_details_and_is_logged(api, bearer, pool, caplog):
    def explode(task_id, message):
        raise RuntimeError("internal detail that must not leak")

    pool.run = explode
    with caplog.at_level(logging.ERROR, logger="stealthbox.api"):
        response = await api.put("/v1/tasks/task-one", json={"message": "hi"}, headers=bearer)
    body = await response.json()
    assert response.status == 500 and body.keys() == {"error", "next"}
    assert "internal detail" not in str(body) and "Traceback" not in str(body)
    record = next(record for record in caplog.records if record.name == "stealthbox.api")
    assert "PUT /v1/tasks/{id}" in record.getMessage() and record.exc_info


async def test_a_one_time_code_is_never_in_a_log_line(api, bearer, logins, caplog):
    made = await (await api.post("/v1/links", json={"kind": "login", "site": "example.com"}, headers=bearer)).json()
    code = made["url"].rsplit("/", 1)[1]

    def explode(site, username, password):
        raise RuntimeError("disk full")

    logins.save = explode
    with caplog.at_level(logging.DEBUG):
        response = await api.post(f"/link/{code}", data={"username": "me", "password": "hunter2"})
    assert response.status == 500
    assert all(code not in record.getMessage() and "hunter2" not in record.getMessage() for record in caplog.records)


async def test_every_failure_is_json_with_error_and_next(api, bearer, device):
    for response in (
            await api.get("/v1/nope"), await api.get("/v1/tasks"), await api.post("/v1/links", headers=device),
            await api.put("/v1/tasks/task-one", json={}, headers=bearer),
            await api.get("/v1/tasks/nothing-here", headers=bearer),
            await api.post("/v1/tasks/task-one/stop", headers={"Origin": "https://evil.example"}),
            await api.get("/v1/smoke/none", headers=bearer),
            await api.delete("/v1/logins/example.com", headers=bearer)):
        body = await response.json()
        assert response.status >= 400 and body.keys() == {"error", "next"}, body
        assert isinstance(body["error"], str) and body["error"]
        assert response.content_type == "application/json"


async def test_a_run_ended_by_the_pool_shows_through_the_api(api, bearer, device, pool):
    await put(api, bearer)
    pool.started("task-one")
    pool.finish("task-one", "The price is $5", outcome=DONE)
    task = await (await api.get("/v1/tasks/task-one", headers=device)).json()
    assert task["state"] == "stopped" and task["result"]["text"] == "The price is $5"


def test_every_next_the_api_sends_is_a_stealthbox_command_or_nothing():
    """A bot on the command line and a person at the console both read `next`: a command they
    can run where Stealthbox runs, or null. Never HTTP: neither of them speaks it."""
    source = Path(__file__).resolve().parents[2] / "src" / "stealthbox"
    checked = 0
    for path in [*(source / "api").rglob("*.py"), source / "share.py"]:
        for node in ast.walk(ast.parse(path.read_text())):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
                continue
            position = {"ApiError": 2, "failure": 2, "ShareFailed": 1}.get(node.func.id)
            if position is None or len(node.args) <= position:
                continue
            given = node.args[position]
            checked += 1
            if isinstance(given, ast.Constant):
                assert given.value is None or given.value.startswith("stealthbox "), f"{path.name}: {given.value}"
            else:
                # Passed on from an error that was itself made by one of these calls.
                assert ast.unparse(given) in ("error.next_step", "next_step"), f"{path.name}: {ast.unparse(given)}"
    assert checked > 20


def test_a_windows_hosts_data_folder_gives_windows_paths(config, data, store, pool, share, logins, smoke, key_checks,
                                                         agents_document, clock):
    for host, expected in (("C:\\Users\\Owner\\.stealthbox2\\data", "C:\\Users\\Owner\\.stealthbox2\\data\\tasks\\t-one1\\files"),
                           ("/home/owner/data", "/home/owner/data/tasks/t-one1/files")):
        app = create_app(replace(config, host_data_dir=host), data, store, pool, share, logins, smoke,
                         validate_key=key_checks, clock=clock)
        assert app[CONTEXT].files_folder("t-one1") == expected
