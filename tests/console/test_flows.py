"""The flows that must be flawless, (a) to (k), each on a phone and on a desktop."""

from __future__ import annotations

import json
import re

import pytest
from patchright.sync_api import expect

from stealthbox.api.links import LOGIN
from stealthbox.tasks.log import CALLER, USER
from tests.support.console_server import PASSWORD

pytestmark = pytest.mark.browser

NEW_PASSWORD = "Blue-Kettle-Morning-42"


def waiting_for_user(server, task_id="task-sign-in", text=None):
    server.create(task_id, "Download my last 12 power bills as PDFs.")
    server.started(task_id)
    server.step(task_id, 'click (120,80) "Sign in"', "The utility's front page", "Bills are behind the sign-in.")
    link = server.context.links.issue(LOGIN, "example.com")
    address = f"{server.url}/link/{link.code}"
    server.ask(task_id, USER, text or f"No login for example.com is saved. Save it at {address}, then press "
                                      "Done, carry on.")
    return address


def question_seq(server, task_id):
    return server.store.state(task_id).waiting.seq


# (a) Open a link to a task, sign in, land on that exact task.

def test_a_a_link_to_a_task_signs_in_and_lands_on_that_task(console, server):
    server.create("task-other", "Check my order status")
    waiting_for_user(server)
    page = console.page
    page.goto("/console#task-sign-in")
    expect(page.get_by_role("heading", name="Sign in to the console")).to_be_visible()
    expect(page.locator("#task")).to_have_value("task-sign-in")
    page.get_by_label("Console password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(re.compile(r"/console#task-sign-in$"))
    expect(page.locator("#task-title")).to_have_text("example.com")
    expect(page.locator("#task-state")).to_have_text("Needs you")
    expect(page.locator("#task-message")).to_have_text("Download my last 12 power bills as PDFs.")
    console.assert_fits()


# (b) See why it needs you, tap the link in the banner, come back, press Done, carry on,
# and watch it go back to work.

def test_b_needs_you_the_banner_link_then_done_carry_on(console, server):
    address = waiting_for_user(server)
    page = console.sign_in("task-sign-in")
    banner = page.locator("#banner")
    expect(banner).to_contain_text("Stealthbox needs you")
    link = banner.get_by_role("link", name=address)
    expect(link).to_have_attribute("href", address)
    expect(link).to_have_attribute("target", "_blank")
    console.assert_fits()

    with console.context.expect_page() as opened:
        console.tap(link)
    login_page = opened.value
    console.watch(login_page)
    expect(login_page.get_by_role("heading", name="Save your example.com login")).to_be_visible()
    login_page.get_by_label("Email or mobile number").fill("amy@example.com")
    login_page.get_by_label("Password").fill("hunter22-not-real")
    login_page.get_by_role("button", name="Save login").click()
    expect(login_page.get_by_role("heading", name="Saved")).to_be_visible()
    expect(login_page.locator("body")).to_contain_text("Done, carry on")
    assert server.logins.get("example.com")[0] == "amy@example.com"
    login_page.close()

    page.bring_to_front()
    seq = question_seq(server, "task-sign-in")
    console.tap(page.get_by_role("button", name="Done, carry on"))
    expect(page.locator("#task-state")).to_have_text("Working")
    expect(banner).to_be_hidden()
    answers = [entry for entry in server.entries("task-sign-in") if entry["kind"] == "message" and entry.get("answers")]
    assert [(entry["from"], entry["text"], entry["answers"]) for entry in answers] == [(USER, "I’m done, carry on", seq)]
    assert server.pool.runs("task-sign-in")[-1] == answers[0]["seq"]

    server.started("task-sign-in")
    server.step("task-sign-in", 'click (300,400) "Bills"', "Signed in: the account page", "The bills are listed here.")
    expect(page.locator("#task-now")).to_have_text(re.compile(r'^Step 2: click \(300,400\) "Bills"$'), timeout=8000)


# (c) Take over, type and paste into the remote browser, hand back.

def test_c_take_over_type_and_paste_then_hand_back(console, server, screen):
    server.create("task-drive", "Find a coffee maker under $50")
    server.started("task-drive")
    page = console.sign_in("task-drive")
    view = page.locator("#view")
    expect(view).to_have_attribute("data-mode", "live")
    expect(page.locator("#view-tag")).to_have_text("View only. Take over to use it.")
    canvas = view.locator("canvas")
    console.tap(canvas)
    page.wait_for_timeout(400)
    assert screen.clicks() == [] and screen.keys() == [], "view only sent input"
    expect(page.get_by_role("button", name="Paste")).to_be_hidden()

    console.tap(page.get_by_role("button", name="Take over"))
    expect(page.locator("#task-state")).to_have_text("Paused")
    expect(page.locator("#view-tag")).to_have_text("You have control")
    assert ("pause", "task-drive") in server.pool.calls
    samples = []
    for _ in range(10):
        samples.append(canvas.bounding_box())
        page.wait_for_timeout(100)
    box = canvas.bounding_box()
    console.tap(canvas)
    x, y = screen.wait_for(screen.clicks)[-1]
    DIAGNOSTIC = page.evaluate("[...document.querySelectorAll('body *')].filter(n=>n.getBoundingClientRect().height>0).map(n=>n.tagName+'#'+n.id+' '+n.className+' '+Math.round(n.getBoundingClientRect().top)+'+'+Math.round(n.getBoundingClientRect().height)+' '+(n.children.length?'':n.textContent.slice(0,40))).slice(0,80)", isolated_context=False)
    # The middle of the canvas is the middle of the remote screen, whatever the scale.
    assert abs(x - 640) <= 8 and abs(y - 400) <= 8, (x, y, box, samples, DIAGNOSTIC)

    if console.phone:
        page.get_by_role("button", name="Keyboard").tap()
        expect(page.locator("#view-keys")).to_be_focused()
    page.keyboard.type("Hi there")
    page.keyboard.press("Backspace")
    screen.wait_for(lambda: "Hi there" in screen.typed())
    assert (True, 0xff08) in screen.keys(), "Backspace was not sent"

    console.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=console.server.url)
    page.evaluate("navigator.clipboard.writeText('code 481516')", isolated_context=False)
    console.tap(page.get_by_role("button", name="Paste"))
    assert screen.wait_for(screen.clipboard) == ["code 481516"]
    expect(page.locator("#view-note")).to_have_text("Pasted into the browser.")
    # Then Ctrl+V on the remote browser, which runs on Linux.
    screen.wait_for(lambda: (True, 0x76) in screen.keys())
    keys = screen.keys()
    assert keys.index((True, 0xffe3)) < keys.index((True, 0x76)) < keys.index((False, 0xffe3))

    console.tap(page.get_by_role("button", name="Hand back"))
    expect(page.locator("#task-state")).to_have_text("Working")
    expect(page.locator("#view-tag")).to_have_text("View only. Take over to use it.")
    assert ("resume", "task-drive") in server.pool.calls
    screen.forget()
    console.tap(canvas)
    page.wait_for_timeout(400)
    assert screen.clicks() == [], "view only sent input after handing back"


# (d) Stop a task.

def test_d_stop_a_task(console, server):
    server.create("task-stop", "Book a table for two on Friday")
    server.started("task-stop")
    page = console.sign_in("task-stop")
    expect(page.locator("#task-state")).to_have_text("Working")
    console.tap(page.get_by_role("button", name="Stop"))
    expect(page.locator("#task-state")).to_have_text("Stopped")
    expect(page.locator("#task-now")).to_have_text("Stopped.")
    expect(page.get_by_role("button", name="Stop")).to_be_hidden()
    expect(page.get_by_role("button", name="Close")).to_be_visible()
    assert ("stop", "task-stop") in server.pool.calls
    console.show_conversation()
    expect(page.locator("#thread")).to_contain_text("You stopped it.")
    expect(page.locator("#thread .meta").last).to_contain_text("Stopped")


# (e) Get signed out, be told why, sign in again and land where you were.

def test_e_signed_out_told_why_and_back_where_you_were(console, server):
    console.allow(401)
    server.create("task-here", "Renew my library books")
    page = console.sign_in("task-here")
    expect(page.locator("#task-message")).to_have_text("Renew my library books")
    server.context.devices.sign_out_everyone()
    expect(page.get_by_role("heading", name="Sign in to the console")).to_be_visible(timeout=8000)
    expect(page.locator("#signed-out")).to_have_text(
        "You were signed out of the console. Sign in again to go back to where you were.")
    expect(page.locator("#task")).to_have_value("task-here")
    page.get_by_label("Console password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(re.compile(r"/console#task-here$"))
    expect(page.locator("#task-message")).to_have_text("Renew my library books")


# (f) Lose the connection or have the server restart mid-task, and recover without a blank
# screen or a duplicate action.

def test_f_a_restart_mid_task_recovers_without_a_blank_screen(console, server):
    server.create("task-restart", "Compare three coffee makers")
    server.started("task-restart")
    server.step("task-restart", 'type "coffee maker"', "The shop's search box", "Search for it.")
    console.lose_network()
    page = console.sign_in("task-restart")
    console.show_conversation()
    expect(page.locator("#thread")).to_contain_text('type "coffee maker"')
    server.stop()
    expect(page.locator("#connection")).to_have_text("Reconnecting…", timeout=8000)
    expect(page.locator("#thread")).to_contain_text('type "coffee maker"')
    expect(page.locator("#task-title")).to_have_text("No site yet")
    server.start()
    expect(page.locator("#connection")).to_be_hidden(timeout=20000)
    expect(page.locator("#task-state")).to_have_text("Failed")
    expect(page.locator("#task-now")).to_have_text("Failed: Stealthbox restarted while it was working.")
    expect(page.locator("#thread")).to_contain_text("Stealthbox restarted while this was in progress")
    assert page.locator("#thread .said").count() >= 2


def test_f_done_pressed_while_offline_is_sent_once_when_back(console, server):
    console.lose_network()
    waiting_for_user(server, text="Sign in to example.com in the browser, then press Done, carry on.")
    page = console.sign_in("task-sign-in")
    sent = []
    page.on("request", lambda request: sent.append(json.loads(request.post_data)) if request.method == "POST"
            and request.url.endswith("/messages") else None)
    console.context.set_offline(True)
    console.tap(page.get_by_role("button", name="Done, carry on"))
    expect(page.locator("#banner-error")).to_contain_text("Could not reach Stealthbox.")
    expect(page.locator("#connection")).to_be_visible(timeout=8000)
    expect(page.locator("#banner")).to_be_visible()
    console.context.set_offline(False)
    expect(page.locator("#connection")).to_be_hidden(timeout=20000)
    console.tap(page.get_by_role("button", name="Done, carry on"))
    expect(page.locator("#task-state")).to_have_text("Working")
    messages = [entry for entry in server.entries("task-sign-in") if entry["kind"] == "message"]
    assert len(messages) == 2, "the Done was logged more than once"
    # Both presses sent the same message, so had the first arrived, the second would have been a repeat.
    ids = {body["id"] for body in sent}
    assert len(ids) == 1 and messages[1]["id"] in ids


# (g) Start a task from the console.

def test_g_start_a_task_from_the_console(console, server):
    page = console.sign_in()
    expect(page.locator("#list-empty")).to_have_text("No tasks yet.")
    box = page.get_by_label("Ask Stealthbox to do something")
    box.fill("Check my order status on example.com")
    console.tap(page.get_by_role("button", name="Start"))
    expect(page).to_have_url(re.compile(r"/console#task-[a-z0-9]+$"))
    task_id = page.url.split("#")[1]
    expect(page.locator("#task-message")).to_have_text("Check my order status on example.com")
    expect(page.locator("#task-state")).to_have_text("Working")
    entries = server.entries(task_id)
    assert [(entry["kind"], entry["from"]) for entry in entries] == [("created", USER), ("message", USER)]
    assert server.pool.runs(task_id) == [2]
    console.show_conversation()
    expect(page.locator("#thread .said.from-user")).to_have_text(re.compile("You.*Check my order status"))
    if console.phone:
        page.locator("#task-screen .back").tap()
    expect(page.locator(f'.row[href="#{task_id}"]')).to_contain_text("Check my order status on example.com")


# (h) Answer a question meant for the caller.

def test_h_answer_a_question_meant_for_the_caller(console, server):
    server.create("task-caller", "Find flights to Lisbon in May")
    server.started("task-caller")
    server.ask("task-caller", CALLER, "Which dates in May? The cheapest are the 6th to the 13th.", site="flights.example")
    seq = question_seq(server, "task-caller")
    page = console.sign_in("task-caller")
    expect(page.locator("#task-state")).to_have_text("Waiting for the agent that asked")
    expect(page.locator("#banner")).to_contain_text("The agent that asked is being asked. You can answer here instead.")
    expect(page.get_by_role("button", name="Done, carry on")).to_be_hidden()
    console.tap(page.get_by_role("button", name="Answer here"))
    composer = page.get_by_label("Message to Stealthbox")
    expect(composer).to_be_focused()
    composer.fill("The 6th to the 13th is fine.")
    console.tap(page.get_by_role("button", name="Send"))
    expect(page.locator("#task-state")).to_have_text("Working")
    answer = [entry for entry in server.entries("task-caller") if entry["kind"] == "message"][-1]
    assert (answer["from"], answer["text"], answer["answers"]) == (USER, "The 6th to the 13th is fine.", seq)
    expect(page.locator("#thread .said.from-user").last).to_contain_text("The 6th to the 13th is fine.")
    expect(composer).to_have_value("")


# (i) Two devices press Done at once: one wins, the other is told who answered.

def test_i_two_devices_press_done_at_once(devices, server):
    waiting_for_user(server, text="Approve the payment in the browser, then press Done, carry on.")
    first, second = devices(), devices()
    for device in (first, second):
        device.allow(409)
        device.sign_in("task-sign-in")
        expect(device.page.get_by_role("button", name="Done, carry on")).to_be_visible()
    first.page.get_by_role("button", name="Done, carry on").dispatch_event("click")
    second.page.get_by_role("button", name="Done, carry on").dispatch_event("click")
    for device in (first, second):
        expect(device.page.locator("#task-state")).to_have_text("Working")
    told = "This was already answered from the console on another device: “I’m done, carry on”."
    # The losing device's page shows Working as soon as its poll sees the winner's answer, which can
    # be before its own refused press comes back with the note, so the notes get a moment to settle.
    for _ in range(100):
        notes = [device.page.locator("#task-note").text_content() for device in (first, second)]
        if sorted(notes) == ["", told]:
            break
        first.page.wait_for_timeout(50)
    assert sorted(notes) == ["", told], notes
    answers = [entry for entry in server.entries("task-sign-in") if entry["kind"] == "message" and entry.get("answers")]
    assert len(answers) == 1


def test_i_the_caller_answered_first(console, server):
    console.allow(409)
    waiting_for_user(server, text="Approve the payment in the browser, then press Done, carry on.")
    page = console.sign_in("task-sign-in")
    expect(page.get_by_role("button", name="Done, carry on")).to_be_visible()
    # The caller's answer lands between the console's last look and its press: the task's
    # long poll is held (the one under way returns first), so the console cannot see it.
    held = []
    polls = re.compile(r"/v1/tasks/task-sign-in\?.*&wait=")
    page.route(polls, hold := lambda route: held.append(route))
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(50)
    assert held, "the console's poll came back"
    server.message("task-sign-in", "caller-answer", "I approved it myself.", CALLER, question_seq(server, "task-sign-in"))
    page.get_by_role("button", name="Done, carry on").dispatch_event("click")
    expect(page.locator("#task-note")).to_have_text(
        "This was already answered by the agent that asked: “I approved it myself.”.")
    # Taking the route away lets the held polls go on.
    page.unroute(polls, hold)
    expect(page.locator("#task-state")).to_have_text("Working")


# (j) Change the password and see other devices signed out.

def test_j_change_the_password_and_other_devices_are_signed_out(devices, server):
    mine, other = devices(), devices()
    other.allow(401)
    page = mine.sign_in()
    other.sign_in()
    page.goto("/console#/settings")
    expect(page.get_by_role("heading", name="Settings")).to_be_visible()
    button = page.get_by_role("button", name="Change password")
    expect(button).to_be_disabled()
    page.get_by_label("Current password").fill(PASSWORD)
    page.get_by_label("New password").fill("short")
    expect(page.locator("#new-password-verdict")).to_have_text("Too short")
    expect(button).to_be_disabled()
    page.get_by_label("New password").fill(NEW_PASSWORD)
    expect(page.locator("#new-password-verdict")).to_have_text(re.compile("Strong|Very strong"))
    page.get_by_label("Confirm password").fill(NEW_PASSWORD + "x")
    page.get_by_label("Confirm password").blur()
    expect(page.locator("#again-password-error")).to_have_text("Doesn’t match the password above")
    expect(button).to_be_disabled()
    page.get_by_label("Confirm password").fill(NEW_PASSWORD)
    expect(button).to_be_enabled()
    mine.tap(button)
    expect(page.locator("#password-note")).to_have_text("Password changed. Every other device is signed out.")
    expect(page.locator("#devices .item")).to_have_count(1)
    expect(page.locator("#devices .item")).to_contain_text("This device")

    expect(other.page.locator("#signed-out")).to_be_visible(timeout=8000)
    other.page.get_by_label("Console password").fill(NEW_PASSWORD)
    other.page.get_by_role("button", name="Sign in").click()
    expect(other.page.locator("#app")).to_be_visible()

    # This device is still signed in: the list still follows the tasks.
    server.create("task-after", "Still here?")
    expect(page.locator('.row[href="#task-after"]')).to_have_count(1, timeout=8000)


# (k) Save a login from a one-time link, and see it in Settings.

def test_k_save_a_login_from_a_link_and_see_it_in_settings(console, server):
    link = server.context.links.issue(LOGIN, "shop.example")
    page = console.page
    page.goto(f"/link/{link.code}")
    expect(page.get_by_role("heading", name="Save your shop.example login")).to_be_visible()
    console.assert_fits()
    page.get_by_label("Email or mobile number").fill("amy@example.com")
    page.get_by_label("Password").fill("not-a-real-one-9")
    page.get_by_role("button", name="Save login").click()
    expect(page.get_by_role("heading", name="Saved")).to_be_visible()
    expect(page.locator("body")).to_contain_text("Stealthbox will sign in to shop.example with this login.")

    console.sign_in()
    page.goto("/console#/settings")
    logins = page.locator("#logins")
    expect(logins.locator(".item")).to_have_count(1)
    expect(logins).to_contain_text("shop.example")
    expect(logins).to_contain_text("amy@example.com")
    assert "not-a-real-one-9" not in page.content()
    console.assert_fits()
    console.tap(logins.get_by_role("button", name="Forget"))
    expect(logins).to_contain_text("Forget the login for shop.example?")
    console.tap(logins.locator(".confirm").get_by_role("button", name="Forget"))
    expect(page.locator("#logins-note")).to_have_text("Forgot the login for shop.example.")
    expect(logins.locator(".item")).to_have_count(0)
    assert server.logins.list() == []
