"""Every command that is not chat, in text and JSON, with its exit code."""


import pytest

from stealthbox.client import commands
from tests.support.fake_pool import browser_for

DONE = ("result", "stealthbox", {"message": 2, "outcome": "done", "why": None, "text": "ok", "files": [],
                                 "cost_usd": 0.5})
HELLO = ("message", "caller", {"id": "m1", "text": "hello"})
SEEDED_BROWSER = browser_for("browser-1")     # the browser the first seeded task works in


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


def test_close_task(run, api):
    api.seed("closetask", HELLO, DONE)
    result = run("close-task", "closetask", "--json")
    assert (result.code, result.json) == (0, {"ok": True, "task_id": "closetask", "closed": True})
    assert (api.requests[-1]["method"], api.requests[-1]["path"]) == ("POST", "/v1/tasks/closetask/close")
    assert run("close-task", "closetask").out == "Closed task closetask.\n"


# open, browsers, close ---------------------------------------------------------------------------------

def test_open_gives_the_browsers_id_and_how_to_drive_it(run, api):
    result = run("open", "--site", "example.com", "--json")
    assert result.code == 0
    browser = result.json["browser"]
    assert browser["id"] in api.pool.browsers and api.posted("/v1/browsers") == [{"site": "example.com"}]
    assert browser["cdp"] == f"http://127.0.0.1:9222/sessions/{browser['id']}"
    assert result.json["next"] == (
        f"Connect to it with Patchright: connect_over_cdp(\"http://127.0.0.1:9222/sessions/{browser['id']}\"); send "
        f"real input to http://127.0.0.1:9222/input with \"browser\": \"{browser['id']}\". When you are stuck run "
        f"`stealthbox chat --browser {browser['id']} --task <your-task-id> --message-id <your-message-id> \"<what you "
        f"need>\"`. When you are done run `stealthbox close {browser['id']}`.")
    text = run("open").out
    assert text.startswith("Browser b_") and "\nCDP: http://127.0.0.1:9222/sessions/b_" in text
    assert api.posted("/v1/browsers")[-1] == {}


def test_open_when_all_are_in_use_fails_and_says_to_close_one_of_your_own(run, api):
    api.pool.full = "all 3 browsers are in use"
    result = run("open", "--json")
    assert result.code == 1
    assert result.json == {"ok": False, "error": "all 3 browsers are in use",
                           "next": "stealthbox close <your browser's id>"}


def test_browsers_lists_the_open_ones(run, api):
    assert run("browsers").out == "No browsers are open.\nNext: open one with `stealthbox open`.\n"
    api.seed("helping", HELLO)
    body = run("browsers", "--json").json
    assert [(browser["id"], browser["helping"]) for browser in body["browsers"]] == [(SEEDED_BROWSER, "helping")]
    text = run("browsers").out
    assert SEEDED_BROWSER in text and "helping" in text


def test_close_closes_a_browser(run, api):
    browser = api.browser()
    result = run("close", browser, "--json")
    assert (result.code, result.json) == (0, {"ok": True, "browser_id": browser, "closed": True})
    assert browser not in api.pool.browsers
    again = run("close", browser, "--json")
    assert again.code == 1 and again.json["error"] == f"no browser {browser} is open"


# hand-over, take-back ----------------------------------------------------------------------------------

HAND_OVER_NEXT = (
    "Send the owner {url} in your message now and say what to do there: the link opens the console at your browser, "
    "where they have its mouse and keyboard. Do not drive your browser {browser} and send it no input (it is "
    "refused) until they tell you they are done, then run `stealthbox take-back {browser}`. The console cannot be "
    "opened without the console password, even on this computer: if `stealthbox status` shows "
    "`console_password_set` false, run `stealthbox password` and have the owner choose one first.")
HAND_OVER_LOCAL = (
    " The link opens only on the computer running Stealthbox; if the owner is elsewhere run `stealthbox share` first "
    "and do what its `next` says, then `stealthbox hand-over {browser}` again for a link that works anywhere.")


def test_hand_over_gives_the_owner_the_browser_and_the_bot_the_console_link(run, api):
    browser = api.browser()
    result = run("hand-over", browser, "--json")
    url = f"http://127.0.0.1:{api.port}/console#{browser}"
    assert result.code == 0 and api.pool.browsers[browser].held is True
    assert (api.requests[-1]["method"], api.requests[-1]["path"]) == ("POST", f"/v1/browsers/{browser}/hand-over")
    assert result.json == {"ok": True, "browser": api.pool.view(browser), "console_url": url,
                           "next": (HAND_OVER_NEXT + HAND_OVER_LOCAL).format(url=url, browser=browser)}
    assert result.json["browser"]["held"] is True
    again = run("hand-over", browser)
    assert again.code == 0 and again.out.startswith(
        f"Browser {browser} is handed over to the owner.\nConsole: {url}\n\nNext: Send the owner {url} ")


def test_hand_over_while_shared_gives_a_link_that_works_anywhere(run, api):
    browser = api.browser()
    run("share")
    body = run("hand-over", browser, "--json").json
    url = f"https://example.trycloudflare.com/console#{browser}"
    assert body["console_url"] == url and body["next"] == HAND_OVER_NEXT.format(url=url, browser=browser)


def test_take_back_makes_the_browser_the_bots_again(run, api):
    browser = api.browser()
    run("hand-over", browser)
    result = run("take-back", browser, "--json")
    assert result.code == 0 and api.pool.browsers[browser].held is False
    assert (api.requests[-1]["method"], api.requests[-1]["path"]) == ("POST", f"/v1/browsers/{browser}/take-back")
    assert result.json == {"ok": True, "browser": api.pool.view(browser),
                           "next": f"Your browser {browser} is yours again: carry on in it; the box takes your input "
                                   f"again."}
    again = run("take-back", browser)
    assert again.code == 0 and again.out.startswith(f"Browser {browser} is taken back from the owner.\n\nNext: ")


@pytest.mark.parametrize("command", ["hand-over", "take-back"])
def test_handing_over_or_taking_back_a_browser_that_is_not_open_fails_and_says_to_list_them(run, api, command):
    result = run(command, "b_" + "0" * 22, "--json")
    assert result.code == 1 and result.json == {"ok": False, "error": f"no browser b_{'0' * 22} is open",
                                               "next": "stealthbox browsers"}
    assert run(command, "--json").code == 2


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
    assert names == ["status", "open", "browsers", "hand-over", "take-back", "close", "chat", "wait", "task", "tasks",
                     "stop-task", "close-task", "share", "unshare", "key", "password", "smoke", "help"]
    assert all(command["description"] and "arguments" in command for command in body["commands"])
    assert body["launcher_commands"] == ["start", "stop", "update"]


def test_help_needs_no_token_and_no_data_folder(chat, run):
    assert run("help", environ={}).code == 0
    assert chat("--help", environ={}).code == 0


EVERY_COMMAND = [
    ["status"], ["open"], ["browsers"], ["close", SEEDED_BROWSER], ["chat", "--browser", SEEDED_BROWSER, "finish"],
    ["wait", "donetask", "--seconds", "0"], ["task", "donetask"], ["tasks"], ["stop-task", "donetask"],
    ["close-task", "donetask"], ["share"], ["unshare"], ["key"], ["password"], ["smoke", "example.com"], ["help"],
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
