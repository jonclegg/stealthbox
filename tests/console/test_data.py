"""How the console reads and writes: only the long polls, no faster; deep links and the back
button; steps, screenshots, files and cost; a missing task; 412 with no model key."""

from __future__ import annotations

import re
import time

import pytest
from patchright.sync_api import expect

from stealthbox.tasks.log import USER
from tests.support.console_server import LONGEST_WAIT_SECONDS, jpeg

pytestmark = pytest.mark.browser


def test_only_the_long_polls_and_never_faster_than_they_return(console, server):
    server.create("task-idle", "Watch the price of a kettle")
    server.started("task-idle")
    page = console.sign_in("task-idle")
    seen = []
    page.on("request", lambda request: seen.append(request.url.split(server.url)[1]))
    seconds = 4 * LONGEST_WAIT_SECONDS
    started = time.monotonic()
    page.wait_for_timeout(seconds * 1000)
    elapsed = time.monotonic() - started
    kinds = {
        "changes": [url for url in seen if url.startswith("/v1/changes?")],
        "task": [url for url in seen if re.match(r"/v1/tasks/task-idle\?after=\d+&steps_after=\d+&wait=25$", url)],
    }
    assert sum(len(urls) for urls in kinds.values()) == len(seen), seen
    # Each long poll returns after the server's longest wait when nothing changes, and the
    # steps are asked for only when the task counts more than the console has.
    most = int(elapsed / LONGEST_WAIT_SECONDS) + 1
    for kind, urls in kinds.items():
        assert 1 <= len(urls) <= most, (kind, urls)


def test_the_address_follows_the_open_task_and_back_and_reload_work(console, server):
    for task_id, text in (("task-first", "First goal"), ("task-second", "Second goal")):
        server.create(task_id, text)
    page = console.sign_in()
    console.tap(page.locator('.row[href="#task-first"]'))
    expect(page).to_have_url(re.compile("#task-first$"))
    expect(page.locator("#task-message")).to_have_text("First goal")
    if console.phone:
        page.locator("#task-screen .back").tap()
    else:
        expect(page.locator('.row[href="#task-first"]')).to_have_attribute("aria-current", "page")
    console.tap(page.locator('.row[href="#task-second"]'))
    expect(page.locator("#task-message")).to_have_text("Second goal")
    page.go_back()
    if console.phone:
        expect(page.locator(".rail")).to_be_visible()
        page.go_back()
    expect(page).to_have_url(re.compile("#task-first$"))
    expect(page.locator("#task-message")).to_have_text("First goal")
    page.reload()
    expect(page.locator("#task-message")).to_have_text("First goal")
    page.goto("/console#/settings")
    expect(page.get_by_role("heading", name="Settings")).to_be_visible()
    page.go_back()
    expect(page.locator("#task-message")).to_have_text("First goal")


def test_steps_screenshots_files_and_cost(console, server):
    server.create("task-steps", "Download my statement")
    server.started("task-steps")
    server.step("task-steps", 'click (40,60) "Statements"', "The account page", "Statements are here.",
                shot=jpeg((20, 140, 60)))
    page = console.sign_in("task-steps")
    console.show_conversation()
    steps = page.locator("#thread details.steps")
    expect(steps.locator("summary")).to_have_text("1 step")
    expect(steps).to_have_attribute("open", "")
    step = steps.locator(".step").first
    expect(step).to_contain_text('click (40,60) "Statements"')
    expect(step).to_contain_text("Saw: The account page")
    expect(step).to_contain_text("Why: Statements are here.")
    expect(step.locator("img")).to_have_count(0)
    console.tap(step.get_by_role("button", name="Show screenshot"))
    image = step.locator("img")
    expect(image).to_be_visible()
    expect(image).to_have_attribute("src", "/v1/tasks/task-steps/shots/00001.jpg")
    page.wait_for_function("document.querySelector('.step img').naturalWidth === 1280")
    console.tap(step.get_by_role("button", name="Hide screenshot"))
    expect(image).to_be_hidden()

    server.step("task-steps", 'click (90,200) "Download PDF"', "The statement list", "The newest one.")
    server.finish("task-steps", "Saved your November statement.", files={"statement-november.pdf": b"%PDF-1.4 test"})
    expect(page.locator("#task-state")).to_have_text("Finished")
    expect(steps.locator("summary")).to_have_text("2 steps")
    link = page.get_by_role("link", name="statement-november.pdf")
    expect(link).to_have_attribute("href", "/v1/tasks/task-steps/files/statement-november.pdf")
    with page.expect_download() as download:
        link.click()
    assert download.value.suggested_filename == "statement-november.pdf"
    expect(page.locator("#thread .said .meta").last).to_have_text("Finished · 2 steps · $0.0100")
    expect(page.locator("#task-cost")).to_have_text("Cost $0.0100")


def test_a_message_sent_while_it_works_waits_its_turn(console, server):
    server.create("task-queue", "Find a kettle")
    server.started("task-queue")
    page = console.sign_in("task-queue")
    console.show_conversation()
    expect(page.locator("#composer-hint")).to_have_text("Queues behind what it is doing now.")
    page.get_by_label("Message to Stealthbox").fill("Only stainless steel, please.")
    console.tap(page.get_by_role("button", name="Send"))
    bubble = page.locator("#thread .said.from-user").last
    expect(bubble).to_contain_text("Only stainless steel, please.")
    expect(bubble.locator(".meta")).to_have_text("Starts when the run before it is done.")
    server.finish("task-queue", "Found three.")
    server.started("task-queue")
    expect(bubble.locator(".meta")).to_have_count(0)


def test_a_task_that_does_not_exist_says_so(console, server):
    console.allow(404)
    page = console.sign_in()
    page.goto("/console#task-nowhere")
    expect(page.get_by_role("heading", name="No such task")).to_be_visible()
    expect(page.locator("#missing-text")).to_have_text("Stealthbox has no task task-nowhere.")
    console.tap(page.get_by_role("link", name="Show all tasks"))
    expect(page).to_have_url(re.compile(r"/console#?$"))


def test_closing_a_task_asks_first_and_returns_to_the_list(console, server):
    server.create("task-close", "Find a kettle")
    server.started("task-close")
    server.finish("task-close", "Found one.")
    page = console.sign_in("task-close")
    console.tap(page.get_by_role("button", name="Close"))
    expect(page.locator("#close-confirm")).to_contain_text("Close this task? It leaves the list and gives up its browser.")
    expect(page.get_by_role("button", name="Cancel")).to_be_focused()
    console.tap(page.get_by_role("button", name="Cancel"))
    expect(page.locator("#close-confirm")).to_be_hidden()
    console.tap(page.get_by_role("button", name="Close"))
    console.tap(page.get_by_role("button", name="Close it"))
    expect(page).to_have_url(re.compile(r"/console#?$"))
    expect(page.locator('.row[href="#task-close"]')).to_have_count(0)
    assert ("close", "task-close") in server.pool.calls


def test_without_a_model_key_starting_and_answering_say_what_to_do(console, server):
    console.allow(412)
    server.create("task-key", "Download my bills")
    server.started("task-key")
    server.ask("task-key", USER, "Sign in, then press Done, carry on.")
    server.data.model_key.unlink()
    page = console.sign_in()
    page.get_by_label("Ask Stealthbox to do something").fill("Check my order status")
    console.tap(page.get_by_role("button", name="Start"))
    error = page.locator("#start-error")
    expect(error).to_have_text("The model key is not set. Run stealthbox key on the computer running Stealthbox.")
    expect(error.locator("code")).to_have_text("stealthbox key")
    expect(page).to_have_url(re.compile(r"/console$"))
    console.assert_fits()

    console.open_task("task-key")
    console.tap(page.get_by_role("button", name="Done, carry on"))
    expect(page.locator("#banner-error")).to_have_text(
        "The model key is not set. Run stealthbox key on the computer running Stealthbox.")
    expect(page.locator("#task-state")).to_have_text("Needs you")
    assert [entry["kind"] for entry in server.entries("task-key")][-1] == "question"


def test_settings_lists_devices_and_signs_one_out_after_asking(devices, server):
    mine, other = devices(), devices()
    other.allow(401)
    page = mine.sign_in()
    other.sign_in()
    page.goto("/console#/settings")
    items = page.locator("#devices .item")
    expect(items).to_have_count(2)
    expect(items.filter(has_text="This device")).to_have_count(1)
    expect(page.locator("#share-local")).to_be_visible()
    second = items.filter(has_not_text="This device")
    mine.tap(second.get_by_role("button", name="Sign out"))
    expect(second.locator(".confirm")).to_be_visible()
    mine.tap(second.locator(".confirm").get_by_role("button", name="Sign out"))
    expect(items).to_have_count(1)
    expect(page.locator("#devices-note")).to_contain_text("Signed out")
    expect(other.page.locator("#signed-out")).to_be_visible(timeout=8000)


def test_settings_says_what_is_set_up_and_gives_the_share_address(console, server):
    page = console.sign_in()
    page.goto("/console#/settings")
    setup = page.locator("#setup")
    expect(setup.locator(".item")).to_have_count(4)
    expect(setup.locator(".item").filter(has_text="Model key")).to_contain_text("Set")
    expect(setup.locator(".item").filter(has_text="Share link")).to_contain_text("Off")
    expect(page.locator("#share-local")).to_be_visible()
    address = server.share()
    page.reload()
    expect(setup.locator(".item").filter(has_text="Share link")).to_contain_text("On")
    expect(page.locator("#share-local")).to_be_hidden()
    expect(page.locator("#share-address")).to_have_text(f"{address}/console")


def test_sign_out_everywhere_asks_then_signs_this_device_out_too(console, server):
    console.allow(401)
    page = console.sign_in()
    page.goto("/console#/settings")
    console.tap(page.get_by_role("button", name="Sign out everywhere"))
    expect(page.locator("#sign-out-all-confirm")).to_contain_text("Sign out every device, this one too?")
    console.tap(page.locator("#sign-out-all-confirm").get_by_role("button", name="Sign out everywhere"))
    expect(page.locator("#signed-out")).to_be_visible()
    assert server.context.devices.listing(None) == []
