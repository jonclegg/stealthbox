"""The API token, the console password and its lockout, devices, and the Origin and Host rules."""

from __future__ import annotations

import json
import os
import stat
from dataclasses import replace

import pytest
from aiohttp.test_utils import TestServer

from stealthbox import data as data_module
from stealthbox.api.app import create_app
from stealthbox.api.auth import ApiToken, ConsolePassword, Devices, describe_device, origin_allowed
from stealthbox.box.guards import host_is_loopback
from stealthbox.api.context import CONTEXT
from tests.api.conftest import PASSWORD, sign_in

IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 "
          "Mobile/15E148 Safari/604.1")
SHARE_HOST = "quiet-river-here.trycloudflare.com"


def from_visitor(address: str, host: str = SHARE_HOST) -> dict:
    """Headers of a request through a Cloudflare share, as the edge reports the visitor's address."""
    return {"Host": host, "Cf-Connecting-Ip": address}


async def try_password(api, password: str, headers: dict | None = None):
    response = await api.post("/console/sign-in", data={"password": password}, headers=headers or {},
                              allow_redirects=False)
    api.session.cookie_jar.clear()       # tests send cookies explicitly
    return response


# The API token

def test_the_token_is_made_on_first_start_private_and_kept(data):
    first = ApiToken(data)
    mode = stat.S_IMODE(os.stat(data.api_token).st_mode)
    assert mode == 0o600 and len(first.value) >= 40
    assert ApiToken(data).value == first.value


def test_the_token_is_handed_to_the_data_folders_owner_on_every_start(data, monkeypatch):
    # On a Linux host the box runs as root in the owner's folder: the token stayed root's, so
    # a program of the owner's on that computer could not call the API it was told to call.
    given = []
    monkeypatch.setattr(data_module.os, "geteuid", lambda: 0)
    monkeypatch.setattr(data_module.os, "chown",
                        lambda path, uid, gid, *, follow_symlinks=True: given.append(str(path)))
    ApiToken(data)
    ApiToken(data)
    assert given == [str(data.api_token)] * 2


def test_a_token_the_system_will_not_hand_over_still_starts(data, monkeypatch, caplog):
    monkeypatch.setattr(data_module.os, "geteuid", lambda: 0)

    def refuse(path, uid, gid, *, follow_symlinks=True):
        raise PermissionError(1, "Operation not permitted", str(path))
    monkeypatch.setattr(data_module.os, "chown", refuse)
    assert ApiToken(data).value
    assert "Operation not permitted" in caplog.text


def test_an_empty_token_file_stops_the_start(data):
    data.api_token.write_text("\n")
    with pytest.raises(ValueError, match="empty"):
        ApiToken(data)


async def test_the_token_is_compared_exactly(api, bearer, password_set):
    assert (await api.get("/v1/status", headers=bearer)).status == 200
    for header in (f"Bearer {api.token}x", f"Bearer {api.token[:-1]}", f"bearer {api.token}", api.token,
                   "Bearer ", "Bearer", "Basic abc", "Bearer ünïcode", f"Token {api.token}"):
        response = await api.get("/v1/status", headers={"Authorization": header})
        assert response.status == 401, header
        assert (await response.json()).keys() == {"error", "next"}


async def test_an_authorization_header_with_odd_bytes_is_refused_not_a_crash(api, password_set):
    response = await api.get("/v1/status", headers={"Authorization": b"Bearer \xff\xfe".decode("latin-1")})
    assert response.status == 401


async def test_the_token_never_appears_in_an_error(api, bearer):
    for response in (await api.get("/v1/status", headers={"Authorization": f"Bearer {api.token}x"}),
                     await api.get("/v1/tasks/nothing-here", headers=bearer),
                     await api.put("/v1/tasks/task-one", data="{", headers=bearer)):
        assert api.token not in await response.text()


# The password rules

@pytest.mark.parametrize("password, expected", [
    ("short", 0), ("password1234", 0), ("stealthbox-2026!", 0), ("aaaaaaaaaaaa", 0), ("sunshinees7", 2),
    ("sunshinee", 1), ("correct horse battery staple", 4)])
def test_password_strength(password, expected):
    from stealthbox.api.auth import strength
    assert strength(password, 8)[0] == expected


# Signing in

async def test_with_no_password_the_console_opens_on_this_computer_without_one(api):
    for host in ("127.0.0.1:8423", "localhost:8423", "[::1]:8423"):
        page = await api.get("/console", headers={"Host": host})
        assert "Sign in to the console" not in await page.text() and 'id="settings"' in await page.text()
        assert (await api.get("/v1/tasks", headers={"Host": host})).status == 200
    # A sign-in form left open from before goes straight in, with no cookie to carry.
    response = await try_password(api, "anything", {"Host": "localhost:8423"})
    assert response.status == 303 and "Set-Cookie" not in response.headers
    devices = await (await api.get("/v1/devices", headers={"Host": "localhost:8423"})).json()
    assert devices == {"devices": []}


@pytest.mark.parametrize("headers", [{"Host": SHARE_HOST}, {"Host": "stealthbox.example.com"},
                                     {"Host": "127.0.0.1:8423", "X-Forwarded-For": "203.0.113.9"},
                                     {"Host": "localhost", "Forwarded": "for=203.0.113.9"},
                                     {"Host": "127.0.0.1:8423", "Cf-Connecting-Ip": "203.0.113.9"}])
async def test_with_no_password_nothing_from_elsewhere_gets_in(api, headers):
    response = await try_password(api, "anything", headers)
    assert response.status == 401 and "No console password yet" in await response.text()
    assert "Set-Cookie" not in response.headers
    assert "Sign in to the console" in await (await api.get("/console", headers=headers)).text()
    assert (await api.get("/v1/tasks", headers=headers)).status == 401


async def test_with_no_password_a_wrong_token_from_this_computer_is_still_refused_as_a_token(api):
    wrong = {"Host": "127.0.0.1:8423", "Authorization": "Bearer stale-token"}
    for method, path in (("GET", "/v1/status"), ("POST", "/v1/browsers")):
        response = await api.request(method, path, headers=wrong)
        assert (response.status, (await response.json())["error"]) == (401, "missing or wrong API token")


async def test_with_no_password_this_computer_needs_one_while_shared(api, bearer):
    assert (await api.post("/v1/share", headers=bearer)).status == 200
    assert (await api.get("/v1/tasks", headers={"Host": "127.0.0.1:8423"})).status == 401
    await api.delete("/v1/share", headers=bearer)
    assert (await api.get("/v1/tasks", headers={"Host": "127.0.0.1:8423"})).status == 200


async def test_with_no_password_this_computer_needs_one_behind_the_owners_address(config, data, store, pool, share,
                                                                                  smoke, clock, aiohttp_client):
    owner = replace(config, public_url="https://stealthbox.example.com")
    app = create_app(owner, data, store, pool, share, smoke, clock=clock)
    client = await aiohttp_client(TestServer(app))
    assert (await client.get("/v1/tasks", headers={"Host": "127.0.0.1:8423"})).status == 401


async def test_once_a_password_is_set_this_computer_signs_in_too(api, password_set):
    assert (await api.get("/v1/tasks", headers={"Host": "127.0.0.1:8423"})).status == 401
    assert "Sign in to the console" in await (await api.get("/console", headers={"Host": "localhost"})).text()


async def test_the_right_password_signs_in_with_a_cookie_that_lasts_thirty_days(api, config):
    api.app[CONTEXT].password.set(PASSWORD)
    response = await try_password(api, PASSWORD)
    assert response.status == 303 and response.headers["Location"] == "/console"
    cookie = response.cookies["stealthbox_console"]
    assert cookie["httponly"] and cookie["samesite"] == "Lax" and cookie["path"] == "/"
    assert int(cookie["max-age"]) == 30 * 24 * 3600 and not cookie["secure"]


async def test_the_task_link_in_the_sign_in_form_comes_back_through_the_redirect(api, config):
    api.app[CONTEXT].password.set(PASSWORD)
    response = await api.post("/console/sign-in", data={"password": PASSWORD, "task": "task-one"},
                              allow_redirects=False)
    assert response.headers["Location"] == "/console#task-one"
    response = await api.post("/console/sign-in", data={"password": PASSWORD, "task": "\"><script>"},
                              allow_redirects=False)
    assert response.headers["Location"] == "/console"


async def test_a_wrong_password_says_how_many_tries_are_left(api):
    api.app[CONTEXT].password.set(PASSWORD)
    response = await try_password(api, "wrong")
    text = await response.text()
    assert response.status == 401 and "4 tries left" in text and "15 minutes" in text
    assert "Set-Cookie" not in response.headers


@pytest.mark.parametrize("headers", [{"X-Forwarded-Proto": "https"}, {"Host": SHARE_HOST}])
async def test_the_cookie_is_secure_when_the_browser_came_over_https(api, headers):
    api.app[CONTEXT].password.set(PASSWORD)
    response = await try_password(api, PASSWORD, headers)
    assert response.cookies["stealthbox_console"]["secure"]


async def test_the_cookie_is_secure_on_the_owners_https_address(config, data, store, pool, share, smoke,
                                                                key_checks, agents_document, clock, aiohttp_client):
    owner = replace(config, public_url="https://stealthbox.example.com")
    app = create_app(owner, data, store, pool, share, smoke, validate_key=key_checks,
                     clock=clock)
    api = await aiohttp_client(TestServer(app))
    app[CONTEXT].password.set(PASSWORD)
    response = await try_password(api, PASSWORD, {"Host": "stealthbox.example.com"})
    assert response.cookies["stealthbox_console"]["secure"]
    # ...and a request from that address names it as its Origin.
    cookie = {"Cookie": f"stealthbox_console={response.cookies['stealthbox_console'].value}",
              "Host": "stealthbox.example.com", "Origin": "https://stealthbox.example.com"}
    assert (await api.post("/v1/tasks/task-one/stop", headers=cookie)).status == 404


# Lockout

async def test_five_wrong_tries_lock_that_visitor_for_fifteen_minutes(api, clock):
    api.app[CONTEXT].password.set(PASSWORD)
    stranger = from_visitor("203.0.113.9")
    for left in (4, 3, 2, 1):
        response = await try_password(api, "wrong", stranger)
        assert f"{left} {'try' if left == 1 else 'tries'} left" in await response.text()
    locked = await try_password(api, "wrong", stranger)
    assert locked.status == 429 and "locked for 15 minutes" in await locked.text()

    # Locked means locked: even the right password is refused, before it is looked at.
    refused = await try_password(api, PASSWORD, stranger)
    assert refused.status == 429 and "Try again in" in await refused.text()
    clock.advance(899)
    assert (await try_password(api, PASSWORD, stranger)).status == 429
    clock.advance(2)
    assert (await try_password(api, PASSWORD, stranger)).status == 303


async def test_a_strangers_guesses_lock_out_only_the_stranger(api):
    api.app[CONTEXT].password.set(PASSWORD)
    for _ in range(5):
        await try_password(api, "wrong", from_visitor("203.0.113.9"))
    assert (await try_password(api, PASSWORD, from_visitor("203.0.113.9"))).status == 429
    assert (await try_password(api, PASSWORD, from_visitor("198.51.100.4"))).status == 303


async def test_a_right_password_clears_that_visitors_count(api):
    api.app[CONTEXT].password.set(PASSWORD)
    owner = from_visitor("198.51.100.4")
    for _ in range(4):
        await try_password(api, "wrong", owner)
    assert (await try_password(api, PASSWORD, owner)).status == 303
    response = await try_password(api, "wrong", owner)
    assert "4 tries left" in await response.text()


async def test_thirty_wrong_tries_from_everywhere_lock_everyone_for_fifteen_minutes(api, clock):
    api.app[CONTEXT].password.set(PASSWORD)
    for visitor in range(29):
        await try_password(api, "wrong", from_visitor(f"10.0.0.{visitor}"))
    last = await try_password(api, "wrong", from_visitor("10.0.1.1"))
    assert last.status == 429 and "from everywhere" in await last.text()
    assert (await try_password(api, PASSWORD, from_visitor("198.51.100.4"))).status == 429
    clock.advance(901)
    assert (await try_password(api, PASSWORD, from_visitor("198.51.100.4"))).status == 303


async def test_wrong_tries_older_than_the_lockout_do_not_add_up_across_everyone(api, clock):
    api.app[CONTEXT].password.set(PASSWORD)
    for visitor in range(29):
        await try_password(api, "wrong", from_visitor(f"10.0.0.{visitor}"))
    clock.advance(901)
    response = await try_password(api, "wrong", from_visitor("10.0.1.1"))
    assert response.status == 401


async def test_a_new_password_lifts_every_lock(api):
    context = api.app[CONTEXT]
    context.password.set(PASSWORD)
    for _ in range(5):
        await try_password(api, "wrong", from_visitor("203.0.113.9"))
    context.password.set("another long passphrase")
    assert (await try_password(api, "another long passphrase", from_visitor("203.0.113.9"))).status == 303


def test_the_password_is_kept_only_as_a_private_scrypt_hash(data, config, clock):
    password = ConsolePassword(data, config, clock)
    assert not password.is_set()
    password.set(PASSWORD)
    assert stat.S_IMODE(os.stat(data.console_password).st_mode) == 0o600
    record = json.loads(data.console_password.read_text())
    assert record.keys() == {"scrypt_n", "salt", "hash"} and PASSWORD not in data.console_password.read_text()
    password.check(PASSWORD, "me")


# Devices

async def test_a_device_cookie_works_only_on_the_host_it_was_made_for(api):
    device = await sign_in(api)
    assert (await api.get("/v1/tasks", headers=device)).status == 200
    elsewhere = {**device, "Host": "another.example.com"}
    assert (await api.get("/v1/tasks", headers=elsewhere)).status == 401
    share = await sign_in(api, host=SHARE_HOST)
    assert (await api.get("/v1/tasks", headers=share)).status == 200
    assert (await api.get("/v1/tasks", headers={**share, "Host": "127.0.0.1:1"})).status == 401


async def test_a_device_lasts_thirty_days_and_then_is_signed_out(api, clock):
    device = await sign_in(api)
    clock.advance(30 * 24 * 3600 - 1)
    assert (await api.get("/v1/tasks", headers=device)).status == 200
    clock.advance(2)
    assert (await api.get("/v1/tasks", headers=device)).status == 401


async def test_devices_are_listed_with_a_label_and_the_current_one_marked(api, clock):
    phone = await sign_in(api, user_agent=IPHONE)
    clock.advance(5)
    laptop = await sign_in(api, user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X) Chrome/140 Safari/537")
    listing = (await (await api.get("/v1/devices", headers=laptop)).json())["devices"]
    assert [entry["label"] for entry in listing] == ["Mac · Chrome", "iPhone · Safari"]
    assert [entry["current"] for entry in listing] == [True, False]
    assert listing[0].keys() == {"id", "label", "host", "signed_in", "expires", "current"}
    assert listing[1]["expires"] - listing[1]["signed_in"] == 30 * 24 * 3600
    assert (await api.get("/v1/devices", headers=phone)).status == 200


def test_a_device_label_comes_from_the_user_agent():
    assert describe_device(IPHONE) == "iPhone · Safari"
    assert describe_device("Mozilla/5.0 (Windows NT 10.0) Edg/140") == "Windows · Edge"
    assert describe_device("Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Firefox/140.0") == "Linux · Firefox"
    assert describe_device(None) == "Unknown device · a browser"


async def test_one_device_can_be_signed_out_and_the_others_stay(api):
    phone = await sign_in(api, user_agent=IPHONE)
    laptop = await sign_in(api)
    phone_id = next(entry["id"] for entry in (await (await api.get("/v1/devices", headers=laptop)).json())["devices"]
                    if entry["label"].startswith("iPhone"))
    assert (await api.post(f"/v1/devices/{phone_id}/sign-out", headers=laptop)).status == 200
    assert (await api.get("/v1/tasks", headers=phone)).status == 401
    assert (await api.get("/v1/tasks", headers=laptop)).status == 200
    response = await api.post(f"/v1/devices/{phone_id}/sign-out", headers=laptop)
    assert response.status == 404 and (await response.json()).keys() == {"error", "next"}


async def test_sign_out_all_signs_every_device_out_including_the_callers(api, bearer):
    phone = await sign_in(api, user_agent=IPHONE)
    laptop = await sign_in(api)
    response = await api.post("/v1/devices/sign-out-all", headers=laptop)
    assert (response.status, await response.json()) == (200, {"signed_out": 2})
    assert (await api.get("/v1/tasks", headers=phone)).status == 401
    assert (await api.get("/v1/tasks", headers=laptop)).status == 401
    assert (await (await api.post("/v1/devices/sign-out-all", headers=bearer)).json()) == {"signed_out": 0}


async def test_signing_out_clears_this_device_only(api):
    mine = await sign_in(api)
    other = await sign_in(api)
    response = await api.post("/console/sign-out", headers=mine, allow_redirects=False)
    assert response.status == 303 and response.headers["Location"] == "/console"
    assert response.cookies["stealthbox_console"].value == ""
    assert (await api.get("/v1/tasks", headers=mine)).status == 401
    assert (await api.get("/v1/tasks", headers=other)).status == 200


def test_devices_outlive_a_restart_and_the_cookie_is_never_stored(data, config, clock):
    devices = Devices(data, config, clock)
    token = devices.sign_in("one.example.com", IPHONE)
    assert token not in data.devices.read_text()
    assert stat.S_IMODE(os.stat(data.devices).st_mode) == 0o600
    again = Devices(data, config, clock)
    assert again.find(token, "one.example.com")["label"] == "iPhone · Safari"
    assert again.find("not-a-token", "one.example.com") is None
    assert again.find("", "one.example.com") is None and again.find(None, "one.example.com") is None


def test_sign_out_one_host_or_everyone(data, config, clock):
    devices = Devices(data, config, clock)
    one = devices.sign_in("one.example.com", None)
    local = devices.sign_in("127.0.0.1:8423", None)
    assert devices.sign_out_host("one.example.com") == 1
    assert devices.find(one, "one.example.com") is None and devices.find(local, "127.0.0.1:8423")
    assert devices.sign_out_everyone() == 1 and devices.listing(None) == []


# Origin

async def test_a_post_from_another_website_is_refused_whatever_it_carries(api, bearer):
    device = await sign_in(api)
    host = f"127.0.0.1:{api.port}"
    for headers in (device, bearer, {}):
        for origin in ("https://evil.example", "null", f"http://127.0.0.1:{api.port + 1}", "http://localhost"):
            response = await api.post("/v1/tasks/task-one/stop", headers={**headers, "Origin": origin})
            assert response.status == 403, (headers, origin)
            assert (await response.json())["error"] == "this request came from another website"
    own = {**device, "Origin": f"http://{host}"}
    assert (await api.post("/v1/tasks/task-one/stop", headers=own)).status == 404


async def test_a_sign_in_form_from_another_website_is_refused(api):
    api.app[CONTEXT].password.set(PASSWORD)
    response = await try_password(api, PASSWORD, {"Origin": "https://evil.example"})
    assert response.status == 403 and "Set-Cookie" not in response.headers


async def test_a_get_with_a_foreign_origin_is_a_navigation_and_still_needs_its_cookie(api):
    device = await sign_in(api)
    assert (await api.get("/v1/tasks", headers={**device, "Origin": "https://evil.example"})).status == 200
    assert (await api.get("/v1/tasks", headers={"Origin": "https://evil.example"})).status == 401


def test_the_origin_rule():
    assert origin_allowed("127.0.0.1:8423", None, None)
    assert origin_allowed("127.0.0.1:8423", "http://127.0.0.1:8423", None)
    assert not origin_allowed("127.0.0.1:8423", "http://127.0.0.1:8424", None)
    assert not origin_allowed("127.0.0.1:8423", "null", None)
    assert origin_allowed("127.0.0.1:8423", "https://box.example.com", "https://box.example.com")
    assert not origin_allowed("127.0.0.1:8423", "https://box.example.com:444", "https://box.example.com")


@pytest.mark.parametrize("host, loopback", [("127.0.0.1", True), ("127.0.0.1:8423", True), ("localhost:8423", True),
                                           ("LOCALHOST", True), ("[::1]:8423", True), ("::1", False),
                                           ("localhost.evil.example", False), ("127.0.0.1.evil.example", False),
                                           ("evil.example:8423", False), ("", False), (None, False),
                                           ("[bad", False)])
def test_which_hosts_are_this_computer(host, loopback):
    assert host_is_loopback(host) is loopback


# Changing the password

async def change(api, headers, current=PASSWORD, password="another long passphrase", again=None):
    response = await api.post("/v1/password", headers=headers,
                              json={"current": current, "password": password, "again": again or password})
    api.session.cookie_jar.clear()
    return response


async def test_changing_the_password_needs_the_current_one_and_a_strong_new_one(api):
    device = await sign_in(api)
    wrong = await change(api, device, current="not it")
    assert wrong.status == 403 and "tries left" in (await wrong.json())["error"]
    mismatch = await change(api, device, again="something else entirely")
    assert mismatch.status == 400 and "don't match" in (await mismatch.json())["error"]
    weak = await change(api, device, password="sunshinee", again="sunshinee")
    assert weak.status == 400 and "too weak" in (await weak.json())["error"]
    assert (await api.get("/v1/tasks", headers=device)).status == 200


async def test_the_current_password_check_counts_toward_the_lockout(api):
    device = await sign_in(api)
    for _ in range(4):
        await change(api, device, current="not it")
    locked = await change(api, device, current="not it")
    assert locked.status == 429
    assert (await change(api, device)).status == 429


async def test_a_new_password_signs_every_device_out_and_this_one_gets_a_fresh_cookie(api):
    mine, other = await sign_in(api), await sign_in(api)
    response = await change(api, mine)
    assert response.status == 200 and await response.json() == {"saved": True}
    fresh = {"Cookie": f"stealthbox_console={response.cookies['stealthbox_console'].value}"}
    assert (await api.get("/v1/tasks", headers=mine)).status == 401
    assert (await api.get("/v1/tasks", headers=other)).status == 401
    assert (await api.get("/v1/tasks", headers=fresh)).status == 200
    assert (await try_password(api, "another long passphrase")).status == 303
    assert (await try_password(api, PASSWORD)).status == 401


async def test_changing_the_password_with_none_set_points_at_the_link(api, bearer):
    response = await api.post("/v1/password", headers=bearer, json={"current": "x", "password": "y", "again": "y"})
    assert response.status == 409 and "stealthbox password" in (await response.json())["next"]


async def test_this_computer_chooses_the_first_password_in_settings_and_is_signed_in(api):
    local = {"Host": "127.0.0.1:8423"}
    weak = await api.post("/v1/password", headers=local, json={"password": "short", "again": "short"})
    assert weak.status == 400 and not api.app[CONTEXT].password.is_set()
    response = await api.post("/v1/password", headers=local, json={"password": PASSWORD, "again": PASSWORD})
    assert response.status == 200 and api.app[CONTEXT].password.is_set()
    cookie = response.cookies["stealthbox_console"].value
    api.session.cookie_jar.clear()
    assert (await api.get("/v1/tasks", headers=local)).status == 401
    assert (await api.get("/v1/tasks", headers={**local, "Cookie": f"stealthbox_console={cookie}"})).status == 200
