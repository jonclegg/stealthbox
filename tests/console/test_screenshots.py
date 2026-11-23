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
from tests.console.conftest import Console
from tests.support.console_server import FRONT_TAB, SECOND_TAB, ConsoleServer, tab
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
    """A fake screen showing a made-up sign-in page, an API with tabs open in the main browser
    and one task with a browser of its own."""
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    page.set_content(SHOP)
    picture = Image.open(io.BytesIO(page.screenshot(type="png")))
    page.close()
    screen = FakeScreen(image=picture)
    server = ConsoleServer(tmp_path, screen.path)
    server.tabs(tab(FRONT_TAB, "https://northgate.example/account/sign-in", "Sign in to My Account"),
                tab(SECOND_TAB, "https://www.kettlebrook.example/coffee-makers?under=50", "12 cup coffee makers"),
                tab("c9d8e7f6", "https://maplecountylibrary.example/renew", "Renew items"))
    server.create("task-coffee", "Find a 12-cup coffee maker under $50 with good reviews")
    server.started("task-coffee", site="kettlebrook.example")
    server.browsers("task-coffee")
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
    photograph("open")
    console.open_browser(f"tab/{FRONT_TAB}")
    page.locator("#browser-title").blur()
    photograph("tab")
    console.open_browser("task-coffee")
    page.locator("#browser-title").blur()
    photograph("task")
    console.tap(page.get_by_role("button", name="Full screen"))
    expect(page.locator("#app")).to_have_attribute("data-full", "")
    photograph("full-screen")
    page.keyboard.press("Escape")
    page.goto("/console#/settings")
    expect(page.locator("#devices .item")).to_have_count(1)
    photograph("settings")
    server.tabs()
    server.browsers()
    page.goto("/console")
    expect(page.locator("#open-list")).to_contain_text("Nothing open")
    photograph("nothing-open")
    link = server.context.links.issue(PASSWORD, None)
    page.goto(f"/link/{link.code}")
    page.get_by_label("New password").fill("Blue-Kettle-9")
    photograph("one-time-password")
    problems = console.problems()
    console.close()
    assert problems == [], problems
