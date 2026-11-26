"""The quick tunnel, with a fake cloudflared, and where links start from."""

from __future__ import annotations

import asyncio
import os
from dataclasses import replace
from pathlib import Path

import pytest

from stealthbox.api.context import CONTEXT
from stealthbox.config import Config, ConfigError
from stealthbox.share import Share
from tests.api.conftest import sign_in
from tests.api.test_links import NEW_PASSWORD
from tests.support.fakes import SHARE_ADDRESS, fake_cloudflared

pytestmark = pytest.mark.usefixtures("password_set")


def arguments_of(share: Share) -> list[str]:
    path = f"{share.command[0]}.arguments"
    return open(path).read().splitlines() if os.path.exists(path) else []


async def test_starting_the_share_runs_cloudflared_at_the_api_and_reports_its_address(api, bearer, share, config):
    response = await api.post("/v1/share", headers=bearer)
    assert response.status == 200
    assert await response.json() == {"url": SHARE_ADDRESS, "console_url": f"{SHARE_ADDRESS}/console",
                                     "password_url": None}
    assert arguments_of(share) == [f"tunnel --url http://127.0.0.1:{config.api_port}"]


async def test_the_address_is_not_taken_from_cloudflareds_own_service_name(config, tmp_path):
    lines = ("ERR failed to request quick Tunnel: Post https://api.trycloudflare.com/tunnel", f"INF {SHARE_ADDRESS}")
    share = Share(config, command=[str(fake_cloudflared(tmp_path, lines))])
    assert await share.start() == SHARE_ADDRESS
    await share.stop()


async def test_the_status_reports_the_share_and_the_console_address_to_use(api, bearer):
    before = await (await api.get("/v1/status", headers=bearer)).json()
    assert before["share_url"] is None and before["console_url"] == "http://127.0.0.1:8423/console"
    await api.post("/v1/share", headers=bearer)
    after = await (await api.get("/v1/status", headers=bearer)).json()
    assert after["share_url"] == SHARE_ADDRESS and after["console_url"] == f"{SHARE_ADDRESS}/console"


async def test_starting_twice_runs_one_tunnel(api, bearer, share):
    first = await (await api.post("/v1/share", headers=bearer)).json()
    process = share.process
    second = await (await api.post("/v1/share", headers=bearer)).json()
    assert first == second and share.process is process
    assert len(arguments_of(share)) == 1


async def test_two_starts_at_once_run_one_tunnel_and_unshare_stops_it(api, bearer, share):
    """A bot that retries `stealthbox share` races itself: the second start waits for the
    first and gets its address, and stopping leaves no tunnel running."""
    first, second = await asyncio.gather(api.post("/v1/share", headers=bearer), api.post("/v1/share", headers=bearer))
    assert (await first.json()) == (await second.json())
    assert len(arguments_of(share)) == 1
    process = share.process
    stopped = await (await api.delete("/v1/share", headers=bearer)).json()
    assert stopped == {"stopped": True} and process.returncode is not None and share.url is None


def test_the_client_waits_longer_for_a_share_than_the_api_gives_cloudflared():
    """Else a client gives up and retries while the first start is still going."""
    config = Config(data_dir=Path("/nowhere"))
    assert config.share_request_seconds > config.share_start_seconds + config.share_stop_seconds
    with pytest.raises(ConfigError, match="share"):
        Config(data_dir=Path("/nowhere"), share_request_seconds=30.0).check()


async def test_stopping_the_share_ends_the_process_and_signs_out_the_devices_that_came_through_it(
        api, bearer, share):
    await api.post("/v1/share", headers=bearer)
    through_share = await sign_in(api, host=SHARE_ADDRESS.removeprefix("https://"))
    here = await sign_in(api)
    process = share.process
    response = await api.delete("/v1/share", headers=bearer)
    assert await response.json() == {"stopped": True}
    assert process.returncode is not None
    assert (await (await api.get("/v1/status", headers=bearer)).json())["share_url"] is None
    assert (await api.get("/v1/tasks", headers=through_share)).status == 401
    assert (await api.get("/v1/tasks", headers=here)).status == 200


async def test_stopping_when_there_is_no_share_says_so(api, bearer):
    assert await (await api.delete("/v1/share", headers=bearer)).json() == {"stopped": False}


async def test_a_share_that_died_on_its_own_is_not_reported(api, bearer, share):
    await api.post("/v1/share", headers=bearer)
    share.process.kill()
    await share.process.wait()
    assert (await (await api.get("/v1/status", headers=bearer)).json())["share_url"] is None
    assert share.base_url() == "http://127.0.0.1:8423"


async def test_the_share_needs_the_token(api, device):
    assert (await api.post("/v1/share", headers=device)).status == 403
    assert (await api.delete("/v1/share", headers=device)).status == 403
    assert (await api.post("/v1/share")).status == 401


async def test_without_cloudflared_the_answer_says_where_to_get_it(api, bearer, config, share):
    share.command = ("/nowhere/cloudflared",)
    response = await api.post("/v1/share", headers=bearer)
    body = await response.json()
    assert response.status == 502 and "not installed" in body["error"]
    assert "developers.cloudflare.com" in body["error"] and body["next"] is None


async def test_a_cloudflared_that_exits_without_an_address_is_a_502(api, bearer, share, tmp_path):
    script = fake_cloudflared(tmp_path, ("ERR no luck",))
    script.write_text(script.read_text().replace("time.sleep(60)", "sys.exit(3)"))
    share.command = (str(script),)
    response = await api.post("/v1/share", headers=bearer)
    body = await response.json()
    assert response.status == 502 and "exit code 3" in body["error"] and body["next"]
    assert share.url is None


async def test_a_cloudflared_that_never_gives_an_address_is_killed_after_the_time_allowed(
        api, bearer, config, tmp_path):
    slow = Share(replace(config, share_start_seconds=0.3), command=[str(fake_cloudflared(tmp_path, ("INF waiting",)))])
    api.app[CONTEXT].share = slow
    response = await api.post("/v1/share", headers=bearer)
    assert response.status == 502 and "no address in" in (await response.json())["error"]
    assert slow.url is None


def test_links_start_from_the_owners_address_else_the_share_else_this_computer(config):
    share = Share(config)
    assert share.base_url() == "http://127.0.0.1:8423"
    assert share.console_link("task-one") == "http://127.0.0.1:8423/console#task-one"
    share.address, share.process = SHARE_ADDRESS, type("Running", (), {"returncode": None})()
    assert share.base_url() == SHARE_ADDRESS
    assert share.console_link("task-one") == f"{SHARE_ADDRESS}/console#task-one"
    owner = Share(replace(config, public_url="https://box.example.com", api_port=9000))
    owner.address, owner.process = SHARE_ADDRESS, share.process
    assert owner.base_url() == "https://box.example.com"
    assert Share(replace(config, api_port=9000)).base_url() == "http://127.0.0.1:9000"


def test_links_on_this_computer_use_the_port_compose_publishes():
    # In the box the API listens on 8423; the owner moved the published port to 19423.
    published = Config.from_environment({"STEALTHBOX_DATA": "/data", "STEALTHBOX_API_PORT": "8423",
                                         "STEALTHBOX_HOST_API_PORT": "19423"})
    share = Share(published)
    assert share.base_url() == "http://127.0.0.1:19423"
    assert share.console_link("task-one") == "http://127.0.0.1:19423/console#task-one"


async def test_closing_the_app_stops_the_tunnel(api, bearer, share):
    await api.post("/v1/share", headers=bearer)
    process = share.process
    await api.close()
    assert process.returncode is not None


@pytest.mark.parametrize("started", [False, True])
async def test_stopping_twice_is_harmless(config, tmp_path, started):
    share = Share(config, command=[str(fake_cloudflared(tmp_path))])
    if started:
        await share.start()
        assert await share.stop() is True
    assert await share.stop() is False


async def test_sharing_without_a_console_password_gives_a_link_through_the_share_to_choose_one(
        api, bearer, share, data):
    """The owner away from the computer sets the password through the share; until then the
    share opens nothing, because with no password there is no way in."""
    data.console_password.unlink()
    response = await api.post("/v1/share", headers=bearer)
    assert response.status == 200
    shared = await response.json()
    assert shared["url"] == SHARE_ADDRESS and shared["console_url"] is None
    assert shared["password_url"].startswith(f"{SHARE_ADDRESS}/link/")
    host = {"Host": SHARE_ADDRESS.removeprefix("https://")}
    path = shared["password_url"].removeprefix(SHARE_ADDRESS)
    page = await api.get(path, headers=host)
    assert page.status == 200 and "Choose a console password" in await page.text()
    chosen = await api.post(path, headers=host, data={"password": NEW_PASSWORD, "again": NEW_PASSWORD})
    assert chosen.status == 200 and data.console_password.exists()
    again = await (await api.post("/v1/share", headers=bearer)).json()
    assert again == {"url": SHARE_ADDRESS, "console_url": f"{SHARE_ADDRESS}/console", "password_url": None}


async def test_a_question_for_the_owner_links_from_where_the_owner_is_now(api, bearer, device, pool):
    """Asked before the share started, the link was this computer's; read after, it is the share's."""
    browser = pool.add_browser()
    await api.put("/v1/tasks/task-one", json={"message": "Buy the shoes", "browser": browser}, headers=bearer)
    pool.started("task-one")
    pool.ask("task-one", "Sign in, please.", url=f"http://127.0.0.1:8423/console#{browser}")
    before = await (await api.get("/v1/tasks/task-one", headers=bearer)).json()
    assert before["waiting"]["url"] == f"http://127.0.0.1:8423/console#{browser}"
    await api.post("/v1/share", headers=bearer)
    after = await (await api.get("/v1/tasks/task-one?after=0", headers=bearer)).json()
    assert after["waiting"]["url"] == f"{SHARE_ADDRESS}/console#{browser}"
    # The log keeps what was said when it was asked.
    assert after["entries"][-1]["url"] == f"http://127.0.0.1:8423/console#{browser}"
    listed = (await (await api.get("/v1/tasks", headers=device)).json())["tasks"][0]
    assert listed["waiting"]["url"] == f"{SHARE_ADDRESS}/console#{browser}"


async def test_before_a_password_the_key_link_opens_through_the_share(api, bearer, data):
    """The owner away from the computer sets up everything through the share."""
    data.console_password.unlink()
    await api.post("/v1/share", headers=bearer)
    link = await (await api.post("/v1/links", json={"kind": "key"}, headers=bearer)).json()
    assert link["url"].startswith(f"{SHARE_ADDRESS}/link/")
    page = await api.get(link["url"].removeprefix(SHARE_ADDRESS), headers={"Host": SHARE_ADDRESS.removeprefix("https://")})
    assert page.status == 200
