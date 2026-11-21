"""One-time links: all three kinds, expiry, one use under a race, voiding, and the key page's host rule."""

from __future__ import annotations

import asyncio
import html
import json
import re
import shutil
import stat
import subprocess
import threading
from dataclasses import replace
from urllib.parse import urlsplit

import pytest
from aiohttp.test_utils import TestServer

from stealthbox.api.app import create_app
from stealthbox.api.auth import GUESSABLE, strength
from stealthbox.api.context import CONTEXT
from stealthbox.api.links import KEY, LOGIN, PASSWORD, Links
from tests.api.conftest import sign_in
from tests.support.fakes import SHARE_ADDRESS

NEW_PASSWORD = "another long passphrase"


async def make(api, bearer, kind, site=None, status=201):
    body = {"kind": kind, **({"site": site} if site else {})}
    response = await api.post("/v1/links", json=body, headers=bearer)
    assert response.status == status, await response.text()
    return await response.json()


def path_of(made: dict) -> str:
    return urlsplit(made["url"]).path


# Making links

async def test_a_link_is_a_url_good_for_fifteen_minutes(api, bearer):
    made = await make(api, bearer, KEY)
    assert made["kind"] == KEY and made["site"] is None and made["expires_in_seconds"] == 900
    assert made["url"].startswith("http://127.0.0.1:8423/link/")


@pytest.mark.parametrize("body", [{}, {"kind": "wallet"}, {"kind": "login"}, {"kind": "login", "site": "not a site"},
                                  {"kind": "login", "site": 7}, {"kind": "login", "site": "localhost"}])
async def test_a_bad_link_request_is_400(api, bearer, body):
    response = await api.post("/v1/links", json=body, headers=bearer)
    assert response.status == 400 and (await response.json()).keys() == {"error", "next"}


async def test_a_login_link_is_for_one_site_named_plainly(api, bearer):
    for given in ("Example.com", "https://EXAMPLE.com/sign-in?x=1", "http://example.com:8080/"):
        assert (await make(api, bearer, LOGIN, given))["site"] == "example.com"


async def test_a_link_of_the_other_kinds_ignores_a_site(api, bearer):
    assert (await make(api, bearer, PASSWORD, "example.com"))["site"] is None


async def test_the_console_cannot_make_links(api, device):
    response = await api.post("/v1/links", json={"kind": "key"}, headers=device)
    assert response.status == 403


async def test_links_are_made_from_the_owners_address_else_the_share_else_this_computer(
        api, password_set, bearer, config, data, store, pool, share, logins, smoke, key_checks, agents_document, clock,
        aiohttp_client):
    assert (await make(api, bearer, PASSWORD))["url"].startswith("http://127.0.0.1:8423/link/")
    assert (await api.post("/v1/share", headers=bearer)).status == 200
    assert (await make(api, bearer, PASSWORD))["url"].startswith(f"{SHARE_ADDRESS}/link/")
    owner = replace(config, public_url="https://box.example.com")
    share.config = owner
    assert (await make(api, bearer, PASSWORD))["url"].startswith("https://box.example.com/link/")


# The pages

async def test_the_key_page_asks_for_the_key_and_uses_the_shared_stylesheet(api, bearer):
    page = await (await api.get(path_of(await make(api, bearer, KEY)))).text()
    assert "<h1>Set up Stealthbox</h1>" in page and 'name="key"' in page and "sk-or-v1-..." in page
    assert '<link rel="stylesheet" href="/console/style.css">' in page
    assert "<style" not in page


async def test_the_pages_cannot_be_framed_or_cached(api, bearer):
    response = await api.get(path_of(await make(api, bearer, KEY)))
    assert response.headers["Cache-Control"] == "no-store, private"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Content-Security-Policy"] == "frame-ancestors 'none'"
    assert response.headers["Referrer-Policy"] == "same-origin"


async def test_the_key_page_says_what_is_true_on_every_host_about_where_the_key_is_kept(api, bearer):
    page = await (await api.get(path_of(await make(api, bearer, KEY)))).text()
    assert "It keeps the key on this computer and does not show it again." in page
    assert "only you can read" not in page


async def test_a_good_key_is_checked_saved_privately_and_the_page_says_go_back_to_the_console(
        api, bearer, data, key_checks):
    path = path_of(await make(api, bearer, KEY))
    response = await api.post(path, data={"key": "sk-or-v1-good"})
    page = await response.text()
    assert response.status == 200 and "OpenRouter accepted the key." in page
    assert "If a task is waiting on you, go back to the console and press “Done, carry on”." in page
    assert "tell your agent" not in page.lower() and "tell the agent" not in page.lower()
    assert key_checks.asked == ["sk-or-v1-good"]
    assert data.model_key.read_text() == "sk-or-v1-good\n"
    assert stat.S_IMODE(data.model_key.stat().st_mode) == 0o600
    assert "sk-or-v1-good" not in page


async def test_a_key_openrouter_refuses_is_not_saved_and_the_link_still_works(api, bearer, data, key_checks):
    data.model_key.unlink()
    path = path_of(await make(api, bearer, KEY))
    response = await api.post(path, data={"key": "bad-key"})
    assert response.status == 400 and "OpenRouter does not recognise that key." in await response.text()
    assert not data.model_key.exists()
    assert (await api.post(path, data={"key": "sk-or-v1-good"})).status == 200
    assert data.model_key.exists()


async def test_an_empty_key_is_asked_for_again(api, bearer, data):
    path = path_of(await make(api, bearer, KEY))
    response = await api.post(path, data={"key": "  "})
    assert response.status == 400 and "Paste the OpenRouter key." in await response.text()


async def test_the_key_page_opens_only_on_this_computer_or_through_the_links_own_address(
        api, password_set, bearer, share):
    path = path_of(await make(api, bearer, KEY))
    for host in ("127.0.0.1:8423", "localhost:8423", "[::1]:8423"):
        assert (await api.get(path, headers={"Host": host})).status == 200, host
    for host in ("evil.example.com", "localhost.evil.example.com", "evil.example.com:8423"):
        response = await api.get(path, headers={"Host": host})
        assert response.status == 403, host
        assert (await response.json()).keys() == {"error", "next"}
        assert (await api.post(path, data={"key": "sk-or-v1-good"}, headers={"Host": host})).status == 403
    await api.post("/v1/share", headers=bearer)
    assert (await api.get(path, headers={"Host": urlsplit(SHARE_ADDRESS).netloc})).status == 200


async def test_the_key_page_opens_on_the_owners_address(config, data, store, pool, share, logins, smoke, key_checks,
                                                        agents_document, clock, aiohttp_client):
    owner = replace(config, public_url="https://box.example.com")
    app = create_app(owner, data, store, pool, share, logins, smoke, validate_key=key_checks,
                     clock=clock)
    api = await aiohttp_client(TestServer(app))
    link = app[CONTEXT].links.issue(KEY, None)
    assert (await api.get(f"/link/{link.code}", headers={"Host": "box.example.com"})).status == 200
    assert (await api.get(f"/link/{link.code}", headers={"Host": "other.example.com"})).status == 403


async def test_the_other_pages_open_through_a_share(api, bearer):
    for made in (await make(api, bearer, PASSWORD), await make(api, bearer, LOGIN, "example.com")):
        assert (await api.get(path_of(made), headers={"Host": "quiet-river.trycloudflare.com"})).status == 200


async def test_the_login_page_names_the_site_and_never_echoes_a_password(api, bearer, logins):
    path = path_of(await make(api, bearer, LOGIN, "example.com"))
    page = await (await api.get(path)).text()
    assert "<h1>Save your example.com login</h1>" in page and "Email or mobile number" in page
    blank = await api.post(path, data={"username": "me@example.com", "password": ""})
    text = await blank.text()
    assert blank.status == 400 and "Both the username and the password are needed." in text
    assert 'value="me@example.com"' in text
    assert logins.list() == []
    saved = await api.post(path, data={"username": "me@example.com", "password": "hunter2 and more"})
    assert saved.status == 200
    page = await saved.text()
    assert "Stealthbox will sign in to example.com with this login." in page and "If a task is waiting on you" in page
    assert "hunter2" not in page
    assert logins.get("example.com") == ("me@example.com", "hunter2 and more")


async def test_the_site_a_login_link_was_made_for_is_the_site_saved_whatever_the_form_says(api, bearer, logins):
    path = path_of(await make(api, bearer, LOGIN, "example.com"))
    await api.post(path, data={"username": "me", "password": "pw", "site": "evil.example.com"})
    assert [login["site"] for login in logins.list()] == ["example.com"]


async def test_markup_in_a_site_or_message_is_escaped(api, bearer, logins):
    path = path_of(await make(api, bearer, LOGIN, "example.com"))
    page = await (await api.post(path, data={"username": '"><script>x</script>', "password": ""})).text()
    assert "<script>x</script>" not in page and "&lt;script&gt;" in page


async def test_a_password_link_sets_the_first_password_and_signs_this_browser_in(api, bearer, data):
    path = path_of(await make(api, bearer, PASSWORD))
    page = await (await api.get(path)).text()
    assert "Choose a console password" in page and "Saving it signs in this browser for 30 days." in page
    response = await api.post(path, data={"password": NEW_PASSWORD, "again": NEW_PASSWORD})
    assert response.status == 200 and "Password saved." in await response.text()
    cookie = response.cookies["stealthbox_console"].value
    assert stat.S_IMODE(data.console_password.stat().st_mode) == 0o600
    signed_in = await api.get("/v1/tasks", headers={"Cookie": f"stealthbox_console={cookie}"})
    assert signed_in.status == 200


async def test_a_password_link_refuses_a_weak_or_mismatched_password_and_stays_good(api, bearer, data):
    path = path_of(await make(api, bearer, PASSWORD))
    weak = await api.post(path, data={"password": "sunshinee", "again": "sunshinee"})
    assert weak.status == 400 and "too weak" in await weak.text()
    mismatch = await api.post(path, data={"password": NEW_PASSWORD, "again": NEW_PASSWORD + "x"})
    assert mismatch.status == 400 and "don't match" in html.unescape(await mismatch.text())
    assert not data.console_password.exists()
    assert (await api.post(path, data={"password": NEW_PASSWORD, "again": NEW_PASSWORD})).status == 200


async def test_resetting_the_password_says_it_signs_every_device_out(api, bearer):
    await sign_in(api)
    page = await (await api.get(path_of(await make(api, bearer, PASSWORD)))).text()
    assert "Choose a new console password" in page and "signs out every device" in page


async def test_a_new_password_signs_every_device_out_and_voids_every_outstanding_link(api, bearer, logins, data):
    device = await sign_in(api)
    reset = path_of(await make(api, bearer, PASSWORD))
    another_reset = path_of(await make(api, bearer, PASSWORD))
    key = path_of(await make(api, bearer, KEY))
    login = path_of(await make(api, bearer, LOGIN, "example.com"))
    assert (await api.post(reset, data={"password": NEW_PASSWORD, "again": NEW_PASSWORD})).status == 200
    api.session.cookie_jar.clear()      # the reset signed this browser in; the test sends cookies explicitly
    assert (await api.get("/v1/tasks", headers=device)).status == 401
    for path in (another_reset, key, login):
        response = await api.get(path)
        assert response.status == 410, path
        assert (await api.post(path, data={"username": "a", "password": "b", "key": "k"})).status == 410
    assert logins.list() == []


# Expiry and single use

async def test_a_link_expires_after_fifteen_minutes_with_a_page_that_says_so(api, bearer, clock):
    path = path_of(await make(api, bearer, LOGIN, "example.com"))
    clock.advance(899)
    assert (await api.get(path)).status == 200
    clock.advance(2)
    response = await api.get(path)
    assert response.status == 410 and response.content_type == "text/html"
    page = await response.text()
    assert "This link has expired" in page and "last 15 minutes" in page
    assert (await api.post(path, data={"username": "a", "password": "b"})).status == 410


async def test_a_link_works_once(api, bearer, logins):
    path = path_of(await make(api, bearer, LOGIN, "example.com"))
    assert (await api.post(path, data={"username": "a", "password": "b"})).status == 200
    assert (await api.post(path, data={"username": "c", "password": "d"})).status == 410
    assert (await api.get(path)).status == 410
    assert logins.get("example.com")[0] == "a"


async def test_a_link_that_never_existed_is_expired_too(api):
    response = await api.get("/link/never-made")
    assert response.status == 410 and "This link has expired" in await response.text()


async def test_requests_racing_over_http_for_one_link_get_one_winner(api, bearer, logins):
    path = path_of(await make(api, bearer, LOGIN, "example.com"))
    responses = await asyncio.gather(*[api.post(path, data={"username": f"user-{n}", "password": "pw"})
                                       for n in range(20)])
    assert sorted(response.status for response in responses) == [200] + [410] * 19
    assert logins.get("example.com")[0] in {f"user-{n}" for n in range(20)}


def test_threads_racing_for_one_link_get_one_winner(clock):
    links = Links(900, clock)
    code = links.issue(KEY, None).code
    start = threading.Barrier(32)
    winners = []

    def race():
        start.wait()
        if links.take(code) is not None:
            winners.append(1)

    threads = [threading.Thread(target=race) for _ in range(32)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(winners) == 1


def test_looking_at_a_link_does_not_use_it_up_and_expired_ones_are_forgotten(clock):
    links = Links(900, clock)
    link = links.issue(LOGIN, "example.com")
    assert links.peek(link.code) == link and links.peek(link.code) == link
    clock.advance(901)
    assert links.peek(link.code) is None and links.take(link.code) is None and links.links == {}


def test_a_link_kind_and_its_site_must_agree(clock):
    links = Links(900, clock)
    with pytest.raises(ValueError):
        links.issue(LOGIN, None)
    with pytest.raises(ValueError):
        links.issue(KEY, "example.com")
    with pytest.raises(ValueError):
        links.issue("wallet", None)


async def test_a_link_form_from_another_website_is_refused_and_the_link_survives(api, bearer, logins):
    path = path_of(await make(api, bearer, LOGIN, "example.com"))
    response = await api.post(path, data={"username": "a", "password": "b"}, headers={"Origin": "https://evil.example"})
    assert response.status == 403 and logins.list() == []
    assert (await api.post(path, data={"username": "a", "password": "b"})).status == 200


# The password page's meter is the server's rule

SAMPLES = ["", "short", "abcdefghij", "aaaaaaaaaaaa", "MyPassword123", "stealthbox-2026!", "sunshinees7",
           "sunshinee", "Summer2024!", "correct horse battery staple", "Tr0ub4dor&3xyz", "ñandú-über-straße"]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to run the page's script")
async def test_the_password_page_scores_passwords_exactly_as_the_server_does(api, bearer):
    page = await (await api.get(path_of(await make(api, bearer, PASSWORD)))).text()
    script = re.search(r"<script>(.*)</script>", page, re.S).group(1)
    rules = script[:script.index("  const password = document")]
    program = (rules.replace("(() => {", "", 1)
               + f"\nconsole.log(JSON.stringify({json.dumps(SAMPLES)}.map(strength)));")
    result = subprocess.run(["node", "-e", program], capture_output=True, text=True, check=True)
    assert json.loads(result.stdout) == [list(strength(sample, 8)) for sample in SAMPLES]
    assert json.dumps(list(GUESSABLE)) in script
