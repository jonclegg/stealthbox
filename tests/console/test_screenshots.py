"""Every main screen at both sizes, light and dark: each must fit, and each is photographed.

The pictures go to a temporary folder; with STEALTHBOX_CONSOLE_SCREENSHOTS=1 they go to
docs/images/console/ instead, to be looked at and committed. The live view shows the fake
screen with a picture of a simple made-up page, not a real browser.
"""

from __future__ import annotations

import io
import os
from pathlib import Path

import pytest
from patchright.sync_api import expect
from PIL import Image

from stealthbox.api.links import PASSWORD
from stealthbox.tasks.log import USER
from tests.console.conftest import Console
from tests.support.console_server import ConsoleServer, jpeg
from tests.support.fake_rfb import FakeScreen

pytestmark = pytest.mark.browser

DOCS = Path(__file__).resolve().parents[2] / "docs" / "images" / "console"

SHOP = """<!doctype html><html><body style="margin:0;font:16px system-ui;background:#fff;color:#1d2b24">
<header style="background:#1d5e45;color:#fff;padding:18px 40px;display:flex;align-items:center;gap:40px">
<b style="font-size:28px">Northgate Power &amp; Water</b><span>Outages</span><span>Start or stop service</span><span>Help</span></header>
<main style="display:flex;gap:40px;padding:60px 40px;background:#eef3f0;height:660px;box-sizing:border-box">
<section style="background:#fff;padding:32px;border-radius:8px;width:420px;box-shadow:0 2px 8px #0002">
<h1 style="margin:0 0 8px;font-size:26px">Sign in to My Account</h1><p style="color:#555">Manage your account, pay your bill, view usage.</p>
<p>Email</p><div style="border:1px solid #999;height:40px;border-radius:4px"></div>
<p>Password</p><div style="border:1px solid #999;height:40px;border-radius:4px"></div>
<div style="background:#1d5e45;color:#fff;text-align:center;padding:12px;border-radius:4px;margin-top:24px">Sign in</div>
</section><section style="padding:20px"><h2 style="font-size:28px">Pay your bill, see your usage, and go paperless.</h2>
<p style="color:#555">Quick, easy access to the services you need.</p></section></main></body></html>"""


@pytest.fixture
def photographed(browser, tmp_path):
    """A fake screen showing a made-up sign-in page, and an API with one task in each main state."""
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    page.set_content(SHOP)
    picture = Image.open(io.BytesIO(page.screenshot(type="png")))
    page.close()
    screen = FakeScreen(image=picture)
    server = ConsoleServer(tmp_path, screen.address)
    shot = jpeg(image=picture)
    server.create("task-coffee", "Find a 12-cup coffee maker under $50 with good reviews")
    server.started("task-coffee")
    for did, saw, why in (('open kettlebrook.example', "A new tab", "Go to the shop."),
                          ('type "12 cup coffee maker" + Enter', "The shop's front page, with a search box",
                           "Search the store for it."),
                          ('click (45,355) "Under $50"', "48 results; filters on the left", "Only makers under $50.")):
        server.step("task-coffee", did, saw, why, shot=shot)
    server.create("task-bills", "Download my last 12 power bills as PDFs.")
    server.started("task-bills")
    server.step("task-bills", 'click (1180,40) "Sign in"', "Northgate's front page", "The bills are behind the sign-in.",
                shot=shot)
    server.ask("task-bills", USER, "Northgate wants you to sign in. Sign in on the page, or save your login at "
                                   f"{server.url}/link/a1b2c3, then press Done, carry on.", site="northgate.example")
    server.create("task-library", "Renew my library books that are due this week")
    server.started("task-library")
    server.finish("task-library", "Renewed 3 books. They are now due December 4.", site="maplecountylibrary.example",
                  files={"renewal-receipt.pdf": b"%PDF-1.4"})
    server.logins.save("northgate.example", "amy@example.com", "x")
    yield server
    server.stop()
    screen.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_every_main_screen_fits_and_is_photographed(browser, photographed, size, scheme, tmp_path):
    server = photographed
    folder = DOCS if os.environ.get("STEALTHBOX_CONSOLE_SCREENSHOTS") == "1" else tmp_path / "shots"
    folder.mkdir(parents=True, exist_ok=True)
    console = Console(browser, server, size, scheme)
    page = console.page

    def photograph(name: str) -> None:
        console.assert_fits()
        page.wait_for_timeout(300)
        page.screenshot(path=folder / f"{name}-{size}-{scheme}.jpg", type="jpeg", quality=85, animations="disabled",
                        caret="hide")

    page.goto("/console")
    page.wait_for_timeout(300)
    photograph("sign-in")
    console.sign_in()
    photograph("list")
    console.open_task("task-coffee")
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    page.locator("#task-title").blur()
    photograph("task-working")
    console.open_task("task-bills")
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    page.locator("#task-title").blur()
    photograph("task-needs-you")
    console.open_task("task-coffee")
    console.tap(page.get_by_role("button", name="Take over"))
    expect(page.locator("#view-tag")).to_have_text("You have control")
    photograph("task-taken-over")
    console.open_task("task-library")
    console.show_conversation()
    page.locator("#task-title").blur()
    photograph("task-finished-conversation")
    page.goto("/console#/settings")
    expect(page.locator("#devices .item")).to_have_count(1)
    photograph("settings")
    link = server.context.links.issue(PASSWORD, None)
    page.goto(f"/link/{link.code}")
    page.get_by_label("New password").fill("Blue-Kettle-9")
    photograph("one-time-password")
    problems = console.problems()
    console.close()
    assert problems == [], problems
