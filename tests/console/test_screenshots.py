"""Every main screen at both sizes, light and dark: each must fit, and each is photographed.

The pictures go to a temporary folder; with STEALTHBOX_CONSOLE_SCREENSHOTS=1 they go to
docs/images/console/ instead, to be looked at and committed. The live view shows the fake
screen with a picture of a simple made-up page, not a real browser, and the previews are
pictures of made-up pages too.
"""

from __future__ import annotations

import io
import os
from pathlib import Path

import pytest
from patchright.sync_api import expect
from PIL import Image

from stealthbox.api.links import PASSWORD
from tests.console.conftest import SIZES, Console
from tests.support.console_server import ConsoleServer, jpeg
from tests.support.fake_rfb import FakeScreen

pytestmark = pytest.mark.browser

DOCS = Path(__file__).resolve().parents[2] / "docs" / "images" / "console"

PAGE = """<!doctype html><html><body style="margin:0;font:16px system-ui;background:#fff;color:#1d2b24">
<header style="background:{colour};color:#fff;padding:18px 40px;display:flex;align-items:center;gap:40px">
<b style="font-size:28px">{name}</b>{links}</header>
<main style="display:flex;gap:40px;padding:60px 40px;background:{wash};height:660px;box-sizing:border-box">
<section style="background:#fff;padding:32px;border-radius:8px;width:420px;box-shadow:0 2px 8px #0002">
<h1 style="margin:0 0 8px;font-size:26px">{heading}</h1><p style="color:#555">{line}</p>
<p>Email</p><div style="border:1px solid #999;height:40px;border-radius:4px"></div>
<p>Password</p><div style="border:1px solid #999;height:40px;border-radius:4px"></div>
<div style="background:{colour};color:#fff;text-align:center;padding:12px;border-radius:4px;margin-top:24px">{button}</div>
</section><section style="padding:20px"><h2 style="font-size:28px">{pitch}</h2>
<p style="color:#555">Quick, easy access to the services you need.</p></section></main></body></html>"""

# Made-up sites, oldest first: (address, title, page).
SITES = [
    ("https://www.maplecountylibrary.example/account/loans", "Your loans", dict(
        colour="#5b3a8c", wash="#f2eef8", name="Maple County Library", links="<span>Catalog</span><span>Events</span>",
        heading="Your loans", line="3 items due this week.", button="Renew all", pitch="Borrow e-books and audiobooks.")),
    ("https://kettlebrook.example/search?q=12+cup+coffee+maker", "12 cup coffee maker", dict(
        colour="#a4471c", wash="#fbf1ea", name="Kettlebrook", links="<span>Deals</span><span>Kitchen</span>",
        heading="Sign in to check out", line="Your cart has 1 item.", button="Continue", pitch="Coffee makers under $50.")),
    ("https://my.northgate.example/sign-in?return=/billing", "Sign in", dict(
        colour="#1d5e45", wash="#eef3f0", name="Northgate Power &amp; Water",
        links="<span>Outages</span><span>Start or stop service</span><span>Help</span>",
        heading="Sign in to My Account", line="Manage your account, pay your bill, view usage.", button="Sign in",
        pitch="Pay your bill, see your usage, and go paperless.")),
]


def picture_of(browser, html: str) -> Image.Image:
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    page.set_content(html)
    picture = Image.open(io.BytesIO(page.screenshot(type="png")))
    page.close()
    return picture


@pytest.fixture
def photographed(browser, tmp_path):
    """Three bots' browsers on made-up sites; the newest is on the fake screen, and Stealthbox's
    agent helps in the middle one."""
    pictures = [picture_of(browser, PAGE.format(**page)) for _, _, page in SITES]
    screen = FakeScreen(image=pictures[-1])
    server = ConsoleServer(tmp_path, screen.path)
    ids = []
    for number, ((url, title, _), picture) in enumerate(zip(SITES, pictures)):
        ids.append(server.open_browser(url, title, opened=1_700_000_000 + number))
        server.shot(ids[-1], jpeg(image=picture.resize((640, 400))))
    server.create("task-coffee", "Get past the check on the shop", browser=ids[1])
    server.started("task-coffee")
    yield server, ids
    server.stop()
    screen.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_every_main_screen_fits_and_is_photographed(browser, photographed, size, scheme, tmp_path):
    server, ids = photographed
    folder = DOCS if os.environ.get("STEALTHBOX_CONSOLE_SCREENSHOTS") == "1" else Path(os.environ.get("STEALTHBOX_CONSOLE_SHOTS_TO", tmp_path / "shots"))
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
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    expect(page.locator("#strip .preview[data-loaded]")).to_have_count(3)
    photograph("browser")
    console.tap(page.get_by_role("button", name="Take over"))
    expect(page.locator("#view-tag")).to_have_text("You have control")
    page.get_by_role("button", name="Hand back").blur()
    photograph("taken-over")
    if console.phone:
        # The same phone on its side.
        page.set_viewport_size({"width": 812, "height": 375})
        photograph("taken-over-landscape")
        page.set_viewport_size(SIZES["phone"]["viewport"])
    console.tap(page.get_by_role("button", name="Hand back"))
    expect(page.locator("#view-tag")).to_have_text("Live")
    console.tap(page.get_by_role("button", name="Full screen"))
    expect(page.get_by_role("button", name="Exit full screen")).to_be_visible()
    page.get_by_role("button", name="Exit full screen").blur()
    photograph("full-screen")
    console.tap(page.get_by_role("button", name="Exit full screen"))
    expect(page.get_by_role("button", name="Full screen")).to_be_visible()
    console.tap(page.get_by_role("button", name="Settings"))
    expect(page.locator("#devices .item")).to_have_count(1)
    expect(page.locator("#version")).not_to_be_empty()
    page.get_by_role("button", name="Settings").blur()
    photograph("settings")
    console.tap(page.get_by_role("button", name="Change…"))
    page.get_by_label("Current password").blur()
    photograph("settings-password")
    page.keyboard.press("Escape")
    page.goto("/console")
    for browser_id in ids:
        server.close_browser(browser_id)
    expect(page.get_by_role("heading", name="No browsers open")).to_be_visible()
    photograph("empty")
    link = server.context.links.issue(PASSWORD)
    page.goto(f"/link/{link.code}")
    page.get_by_label("New password").fill("Blue-Kettle-9")
    photograph("one-time-password")
    problems = console.problems()
    console.close()
    assert problems == [], problems
