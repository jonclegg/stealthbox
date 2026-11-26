"""How the console reads: only the long polls, no faster; the address follows the picked
browser, and back and reload work; the previews load and refresh."""

from __future__ import annotations

import re
import time

import pytest
from patchright.sync_api import expect

from stealthbox.api.pages import CONSOLE
from tests.support.console_server import LONGEST_WAIT_SECONDS, jpeg

pytestmark = pytest.mark.browser

# What a preview shows, read back from its picture: the colour in its middle.
PREVIEW_COLOUR = """(image) => {
    const canvas = document.createElement('canvas');
    canvas.width = image.naturalWidth;
    canvas.height = image.naturalHeight;
    const context = canvas.getContext('2d');
    context.drawImage(image, 0, 0);
    return [...context.getImageData(canvas.width / 2, canvas.height / 2, 1, 1).data.slice(0, 3)];
}"""


def close_to(colour, expected, slack=12) -> bool:
    return all(abs(got - want) <= slack for got, want in zip(colour, expected))


def test_only_the_long_polls_and_never_faster_than_they_return(console, server):
    server.open_browser("https://shop.example/", "Shop")
    page = console.sign_in()
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    seen = []
    page.on("request", lambda request: seen.append(request.url.split(server.url)[1]))
    seconds = 4 * LONGEST_WAIT_SECONDS
    started = time.monotonic()
    page.wait_for_timeout(seconds * 1000)
    elapsed = time.monotonic() - started
    # Nothing changed, so the list is not read again, and the previews refresh far less often.
    assert all(re.match(r"/v1/changes\?after=\d+&wait=25$", url) for url in seen), seen
    # Each long poll returns after the server's longest wait when nothing changes.
    most = int(elapsed / LONGEST_WAIT_SECONDS) + 1
    assert 1 <= len(seen) <= most, seen


def test_the_address_follows_the_picked_browser_and_back_and_reload_work(console, server):
    shop = server.open_browser("https://shop.example/", "Shop", opened=1_700_000_000)
    bank = server.open_browser("https://bank.example/", "Bank", opened=1_700_000_100)
    page = console.sign_in()
    expect(page.locator("#browser-title")).to_have_text("bank.example")
    console.tap(console.preview(shop))
    expect(page).to_have_url(re.compile(f"#{shop}$"))
    expect(page.locator("#browser-title")).to_have_text("shop.example")
    expect(page.locator("#browser-title")).to_be_focused()
    expect(console.preview(shop)).to_have_attribute("aria-current", "page")
    expect(console.preview(bank)).not_to_have_attribute("aria-current", "page")
    console.tap(console.preview(bank))
    expect(page).to_have_url(re.compile(f"#{bank}$"))
    expect(page.locator("#browser-title")).to_have_text("bank.example")
    page.go_back()
    expect(page).to_have_url(re.compile(f"#{shop}$"))
    expect(page.locator("#browser-title")).to_have_text("shop.example")
    page.reload()
    expect(page.locator("#browser-title")).to_have_text("shop.example")
    expect(page.locator("#view")).to_have_attribute("data-mode", "live")
    # Settings is a dialog over it: the address and the browser stay.
    console.tap(page.get_by_role("button", name="Settings"))
    expect(page.get_by_role("dialog", name="Settings")).to_be_visible()
    expect(page).to_have_url(re.compile(f"#{shop}$"))
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog", name="Settings")).to_be_hidden()
    expect(page.locator("#browser-title")).to_have_text("shop.example")
    expect(page.locator("#strip")).to_be_visible()
    # The brand goes to the newest.
    console.tap(page.locator(".brand"))
    expect(page.locator("#browser-title")).to_have_text("bank.example")


def test_previews_load_and_refresh(console, server):
    shop = server.open_browser("https://shop.example/", "Shop")
    server.shot(shop, jpeg((200, 30, 30), (640, 400)))
    # The previews refresh every ten seconds; here every second.
    module = (CONSOLE / "browsers.js").read_text()
    assert "const PREVIEW_SECONDS = 10;" in module
    console.context.route("**/console/browsers.js", lambda route: route.fulfill(
        body=module.replace("const PREVIEW_SECONDS = 10;", "const PREVIEW_SECONDS = 1;"),
        content_type="text/javascript"))
    page = console.sign_in()
    image = console.preview(shop).locator("img")
    expect(console.preview(shop)).to_have_attribute("data-loaded", "true")
    assert close_to(image.evaluate(PREVIEW_COLOUR), (200, 30, 30))
    # The poster under the live view is the same picture.
    expect(page.locator("#view-poster")).to_have_attribute("src", re.compile(rf"^/v1/browsers/{shop}/shot\?at=\d+$"))
    server.shot(shop, jpeg((30, 160, 60), (640, 400)))
    page.wait_for_function(f"""() => {{
        const image = document.querySelector('#strip .preview[href="#{shop}"] img');
        return image.src.includes('?at=') && image.complete;
    }}""")
    page.wait_for_function(f"""() => {{
        const image = document.querySelector('#strip .preview[href="#{shop}"] img');
        return ({PREVIEW_COLOUR})(image)[1] > 120;
    }}""")
    assert close_to(image.evaluate(PREVIEW_COLOUR), (30, 160, 60))
