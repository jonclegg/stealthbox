"""Every command that is not chat, in text and JSON, with its exit code."""


import pytest

from stealthbox.client import commands

DONE = ("result", "stealthbox", {"message": 2, "outcome": "done", "why": None, "text": "ok", "files": [],
                                 "cost_usd": 0.5})
HELLO = ("message", "caller", {"id": "m1", "text": "hello"})


@pytest.fixture(autouse=True)
def quick_polls(monkeypatch):
    monkeypatch.setattr(commands, "POLL_SECONDS", 0.05)


# status ------------------------------------------------------------------------------------------------

def test_status_reads_the_apis_names_for_what_is_set_up(run, api):
    api.set_console_password(False)
    text = run("status").out
    assert "Model key: set\n" in text and "Console password: not set (run: stealthbox password)\n" in text
    body = run("status", "--json").json
    assert (body["model_key_set"], body["console_password_set"]) == (True, False)


def test_status_ready(run, api):
    result = run("status", "--json")
    assert result.code == 0
    assert result.json == {"ok": True, **api.ready_status, "next": None}


def test_status_text_ready(run, api):
    result = run("status")
    assert result.code == 0
    assert "Ready: yes" in result.out


def test_status_not_ready_exits_1(run, api):
    api.pool.ready = False
    result = run("status", "--json")
    assert result.code == 1
    body = result.json
    assert body["ok"] is False and body["error"] == "Stealthbox is not ready"
    assert "stealthbox start" in body["next"]
    assert run("status").code == 1


def test_status_without_a_model_key_exits_4(run, api):
    api.set_model_key(False)
    result = run("status", "--json")
    assert result.code == 4
    assert result.json["error"] == "the model key is not set" and result.json["next"] == "stealthbox key"


def test_status_without_a_console_password_still_exits_0_and_says_what_to_do(run, api):
    api.set_console_password(False)
    result = run("status", "--json")
    assert result.code == 0
    assert "stealthbox password" in result.json["next"]
    assert "cannot be opened without one, even on this computer" in result.json["next"]


# tasks, stop, close ------------------------------------------------------------------------------------

def test_tasks_lists_newest_first(run, api):
    api.seed("firsttask", HELLO, DONE)
    api.seed("secondtask", HELLO)
    body = run("tasks", "--json").json
    assert [task["id"] for task in body["tasks"]] == ["secondtask", "firsttask"]
    text = run("tasks").out.splitlines()
    assert text[0].startswith("ID") and text[1].startswith("secondtask") and "working" in text[1]
    assert text[2].startswith("firsttask") and "done" in text[2]


def test_tasks_with_none(run, api):
    assert run("tasks", "--json").json == {"ok": True, "tasks": []}
    assert run("tasks").out.startswith("No tasks.")


def test_a_long_first_message_is_shortened_in_the_list(run, api):
    api.seed("longtask", ("message", "caller", {"id": "m1", "text": "word " * 40}))
    line = run("tasks").out.splitlines()[1]
    assert "..." in line and len(line) < 150


def test_stop_task(run, api):
    api.seed("stoptask", HELLO)
    result = run("stop-task", "stoptask", "--json")
    assert (result.code, result.json) == (0, {"ok": True, "task_id": "stoptask", "stopped": True})
    assert (api.requests[-1]["method"], api.requests[-1]["path"]) == ("POST", "/v1/tasks/stoptask/stop")
    assert run("stop-task", "stoptask").out == "Stopped the run of task stoptask.\n"


def test_close(run, api):
    api.seed("closetask", HELLO, DONE)
    result = run("close", "closetask", "--json")
    assert (result.code, result.json) == (0, {"ok": True, "task_id": "closetask", "closed": True})
    assert (api.requests[-1]["method"], api.requests[-1]["path"]) == ("POST", "/v1/tasks/closetask/close")
    assert run("close", "closetask").out == "Closed task closetask.\n"


# share -------------------------------------------------------------------------------------------------

def test_share_prints_the_console_link_and_carries_both_addresses(run, api):
    result = run("share", "--json")
    body = result.json
    assert (result.code, body["ok"]) == (0, True)
    assert (body["url"], body["console_url"]) == ("https://example.trycloudflare.com",
                                                  "https://example.trycloudflare.com/console")
    assert "Send the owner https://example.trycloudflare.com/console" in body["next"]
    assert "https://example.trycloudflare.com/console" in run("share").out


def test_share_without_a_console_password_gives_the_owner_a_link_through_it_to_choose_one(run, api):
    """The owner is usually away from the computer: the share starts, and the password is chosen through it."""
    api.set_console_password(False)
    result = run("share", "--json")
    assert result.code == 0
    body = result.json
    assert body["console_url"] is None and body["password_url"].startswith("https://example.trycloudflare.com/link/")
    assert body["next"].startswith(f"Send the owner {body['password_url']} in your message now")
    assert "run `stealthbox share` again for the console's address" in body["next"]
    assert api.share.url is not None
    text = run("share").out
    assert "has no password yet" in text and "Give the owner this link to choose it: https://example.trycloudflare.com/link/" in text


def test_a_login_link_says_how_to_get_one_through_the_share(run, api):
    assert "then `stealthbox login-link shop.example.com` again" in run("login-link", "shop.example.com", "--json").json["next"]


def test_unshare(run, api):
    """The client answers `shared: false` whatever the API said; the API's own `stopped` is in tests/api/test_share.py."""
    result = run("unshare", "--json")
    assert (result.code, result.json) == (0, {"ok": True, "shared": False})
    assert (api.requests[-1]["method"], api.requests[-1]["path"]) == ("DELETE", "/v1/share")
    assert run("unshare").out == "Stopped sharing. The old link no longer works.\n"


# one-time links ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("command, kind, secret", [("key", "key", "model key"),
                                                   ("password", "password", "console password")])
def test_key_and_password_print_a_link_and_forbid_asking_in_chat(run, api, command, kind, secret):
    result = run(command, "--json")
    body = result.json
    assert result.code == 0
    assert api.link_requests == [{"kind": kind}]
    assert body["url"].startswith(f"http://127.0.0.1:{api.port}/link/")
    assert f"never ask for the {secret} in chat" in body["next"]
    assert "Give the owner this link now" in body["next"]
    # A 127.0.0.1 link opens only here: the bot is told exactly how to get one through the share.
    assert (f"if the owner is elsewhere run `stealthbox share` (it works before there is a console password), then "
            f"`stealthbox {command}` again, and give the owner the new link, which opens through the share") in body["next"]
    assert run(command).out.startswith(f"Give the owner this link: http://127.0.0.1:{api.port}/link/")


def test_a_link_that_works_anywhere_has_no_share_hint(run, api):
    run("share")
    body = run("key", "--json").json
    assert body["url"].startswith("https://example.trycloudflare.com/link/")
    assert "stealthbox share" not in body["next"]


def test_key_has_no_wait_one_way_to_check_is_status(run, api):
    result = run("key", "--wait", "5", "--json")
    assert result.code == 2 and "--wait" in result.json["error"]
    assert "stealthbox status" in run("key", "--json").json["next"]


def test_login_link(run, api):
    result = run("login-link", "shop.example.com", "--json")
    assert api.link_requests == [{"kind": "login", "site": "shop.example.com"}]
    assert "never ask for the password in chat" in result.json["next"]


def test_logins(run, api):
    body = run("logins", "--json").json
    assert body["logins"] == [{"site": "example.com", "username": "amy@example.com", "when": 1_700_000_000.0}]
    assert "password" not in str(body)
    assert "example.com  amy@example.com  saved 2023-11-14 22:13 UTC" in run("logins").out
    api.logins.forget("example.com")
    assert run("logins").out.startswith("No saved logins.")


def test_forgetting_a_login_that_is_not_saved_passes_the_apis_refusal_through(run, api):
    result = run("forget-login", "nowhere.example.com", "--json")
    assert result.code == 1
    assert result.json == {"ok": False, "error": "no login is saved for nowhere.example.com",
                           "next": "stealthbox logins"}


def test_forget_login(run, api):
    result = run("forget-login", "example.com", "--json")
    assert (result.code, result.json) == (0, {"ok": True, "site": "example.com", "forgotten": True})
    assert api.logins.list() == []
    api.logins.save("example.com", "amy@example.com", "never shown")
    assert run("forget-login", "example.com").out == "Forgot the saved login for example.com.\n"


# smoke -------------------------------------------------------------------------------------------------

def test_smoke_reached(run, api):
    result = run("smoke", "example.com", "--json")
    assert result.code == 0
    body = result.json
    assert body["state"] == "done" and body["results"][0]["screenshot"] == "/Users/owner/.stealthbox2/data/smoke/1/example.com.jpg"
    assert api.requests[0]["body"] == {"sites": ["example.com"]}
    assert "Reached 1 of 1 sites." in run("smoke", "example.com").out


def test_smoke_waits_for_a_run_that_is_going(run, api):
    api.smoke.polls_before_done = 2
    result = run("smoke", "example.com", "--json")
    assert result.json["state"] == "done"
    assert len([request for request in api.requests if request["method"] == "GET"]) == 3


def test_smoke_missing_a_site_exits_1(run, api):
    api.smoke.results = [{"site": "a.com", "reached": True, "screenshot": "smoke/1/a.jpg", "error": None},
                         {"site": "b.com", "reached": False, "screenshot": None, "error": "blocked by a bot check"}]
    result = run("smoke", "a.com", "b.com", "--json")
    assert result.code == 1
    assert result.json["error"] == "reached 1 of 2 sites, missed: b.com"
    assert "b.com  blocked by a bot check" in run("smoke", "a.com", "b.com").out


def test_smoke_still_running_when_time_is_up(run, api):
    api.smoke.polls_before_done = 1000
    result = run("smoke", "example.com", "--seconds", "0.2", "--json")
    assert result.code == 0
    body = result.json
    assert body["state"] == "running" and body["next"] == "Run `stealthbox smoke --run smoke-1` to keep waiting."
    api.smoke.polls_before_done = 0
    assert run("smoke", "--run", "smoke-1", "--json").json["state"] == "done"


# help --------------------------------------------------------------------------------------------------

def test_help_json_lists_every_command(run):
    body = run("help", "--json").json
    names = [command["name"] for command in body["commands"]]
    assert names == ["status", "chat", "wait", "task", "tasks", "stop-task", "close", "share", "unshare", "key",
                     "password", "logins", "login-link", "forget-login", "smoke", "help"]
    assert all(command["description"] and "arguments" in command for command in body["commands"])
    assert body["launcher_commands"] == ["start", "stop", "update"]


def test_help_needs_no_token_and_no_data_folder(run):
    assert run("help", environ={}).code == 0
    assert run("chat", "--help", environ={}).code == 0


EVERY_COMMAND = [
    ["status"], ["chat", "finish"], ["wait", "donetask", "--seconds", "0"], ["task", "donetask"], ["tasks"],
    ["stop-task", "donetask"], ["close", "donetask"], ["share"], ["unshare"], ["key"], ["password"], ["logins"],
    ["login-link", "example.com"], ["forget-login", "example.com"], ["smoke", "example.com"], ["help"],
]


@pytest.mark.parametrize("arguments", EVERY_COMMAND, ids=lambda arguments: arguments[0])
def test_every_command_in_a_real_process_prints_one_json_object_and_nothing_else(run_process, api, arguments):
    api.seed("donetask", HELLO, DONE)
    result = run_process(*arguments, "--json")
    assert result.code == 0 and result.err == ""
    assert result.json["ok"] is True


@pytest.mark.parametrize("arguments", EVERY_COMMAND, ids=lambda arguments: arguments[0])
def test_text_output_has_no_colour_codes(run, api, arguments):
    api.seed("donetask", HELLO, DONE)
    result = run(*arguments)
    assert "\x1b" not in result.out + result.err
