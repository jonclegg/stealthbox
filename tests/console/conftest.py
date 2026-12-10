"""The console in a real Chromium (Patchright's) against the real API application.

Each test gets its own API on a localhost port (tests/support/console_server.py), its own
fake screen for the live view (tests/support/fake_rfb.py), and a `console`: one browser
context, which is one device. Most tests run twice, on a phone (375x812, touch) and on a
desktop (1280x800).

Every console page records what went wrong in it (console errors, uncaught errors, failed
requests and error answers), and a test fails at the end if anything did that it did not
say it expected. Patchright does not pass console messages on, so the page records them
itself, from a script added before the console's own.
"""

from __future__ import annotations

import re

import pytest
from patchright.sync_api import Page, expect

from tests.support.console_server import PASSWORD, ConsoleServer
from tests.support.fake_rfb import FakeScreen

SIZES = {
    "phone": {"viewport": {"width": 375, "height": 812}, "is_mobile": True, "has_touch": True, "device_scale_factor": 2},
    "desktop": {"viewport": {"width": 1280, "height": 800}},
}

RECORD_PROBLEMS = """
window.__problems = [];
const original = console.error.bind(console);
console.error = (...parts) => { window.__problems.push('console.error: ' + parts.map(String).join(' ')); original(...parts); };
addEventListener('error', (event) => {
  window.__problems.push('error: ' + (event.message || (event.target && (event.target.src || event.target.href))));
}, true);
addEventListener('unhandledrejection', (event) => window.__problems.push('unhandled rejection: ' + event.reason));
"""

ELSEWHERE = "console.test"

# A long poll or a screenshot the console itself abandoned (it showed another browser, or the
# page navigated): not a failure.
ABANDONED = re.compile(r"(wait=\d+|/shot(\?at=\d+)?)$")


class Console:
    """One device with the console open."""

    def __init__(self, browser, server: ConsoleServer, size: str, color_scheme: str = "light", host: str | None = None):
        self.server = server
        self.size = size
        self.url = f"http://{host}:{server.port}" if host else server.url
        self.context = browser.new_context(**SIZES[size], color_scheme=color_scheme, base_url=self.url)
        # Patchright adds a script by rewriting the page as it loads, which fails the page's
        # first stylesheet and image on any host but 127.0.0.1 (a test-only effect, seen with
        # an empty script too). There, only requests and answers are watched.
        self.records_scripts = host is None
        if self.records_scripts:
            self.context.add_init_script(RECORD_PROBLEMS)
        self.page: Page = self.context.new_page()
        # The context's colour scheme reaches a page only through Patchright's default media
        # emulation, which Stealthbox's driver fixes (applied in CI as in the image) leave out.
        self.page.emulate_media(color_scheme=color_scheme)
        self.allowed: set[int] = set()
        self.network_may_fail = False
        self.failures: list[str] = []
        self.watch(self.page)

    def watch(self, page: Page) -> None:
        page.on("response", lambda response: self._answered(response))
        page.on("requestfailed", lambda request: self._failed(request))

    def _answered(self, response) -> None:
        if response.status >= 400 and response.status not in self.allowed:
            self.failures.append(f"{response.status} {response.request.method} {response.url}")

    def _failed(self, request) -> None:
        if request.failure == "net::ERR_ABORTED" and ABANDONED.search(request.url):
            return
        if self.network_may_fail:
            return
        self.failures.append(f"failed {request.method} {request.url}: {request.failure}")

    def allow(self, *statuses: int) -> None:
        """Answers this test expects the console to get and show."""
        self.allowed.update(statuses)

    def lose_network(self) -> None:
        """This test cuts the network or stops the server: requests failing on the way is expected."""
        self.network_may_fail = True

    @property
    def phone(self) -> bool:
        return self.size == "phone"

    def sign_in(self, browser: str | None = None, password: str = PASSWORD) -> Page:
        """Open the console (at `browser`, when given) and sign in."""
        page = self.page
        page.goto(f"/console#{browser}" if browser else "/console")
        expect(page.get_by_role("heading", name="Sign in to the console")).to_be_visible()
        page.get_by_label("Console password").fill(password)
        page.get_by_role("button", name="Sign in").click()
        self.wait_until_loaded()
        return page

    def wait_until_loaded(self) -> None:
        """The console has its script and its first answer: a browser, the empty screen, or the
        screen that says the browser asked for has closed."""
        expect(self.page.locator("#browser-screen:not([hidden]), #empty-screen:not([hidden]), "
                                 "#gone-screen:not([hidden])")).to_have_count(1)

    def pick(self, browser: str) -> None:
        """Show `browser` large, as the address does."""
        self.page.evaluate(f"location.hash = {browser!r}", isolated_context=False)
        expect(self.preview(browser)).to_have_attribute("aria-current", "page")

    def preview(self, browser: str):
        """The browser's preview in the strip."""
        return self.page.locator(f'#strip .preview[href="#{browser}"]')

    def tap(self, locator) -> None:
        """A tap on a phone, a click on a desktop."""
        if self.phone:
            locator.tap()
        else:
            locator.click()

    def problems(self) -> list[str]:
        recorded = []
        for page in self.context.pages:
            if self.records_scripts and not page.is_closed() and page.url.startswith(self.url):
                recorded += page.evaluate("window.__problems || []", isolated_context=False)
        return recorded + self.failures

    def assert_fits(self) -> None:
        """Nothing is wider than the screen: no sideways scrolling, of the page or any part of it
        but the strip of previews, which is made to scroll sideways. What a box that fits cuts off
        (the long address's site name) is not seen, so it does not count."""
        wide = self.page.evaluate("""() => {
            const root = document.documentElement;
            const out = [];
            const cutOff = (node) => {
              for (let box = node.parentElement; box; box = box.parentElement) {
                if (['hidden', 'clip'].includes(getComputedStyle(box).overflowX)
                    && box.getBoundingClientRect().right <= root.clientWidth + 1) return true;
              }
              return false;
            };
            if (root.scrollWidth > root.clientWidth) out.push(`page ${root.scrollWidth} > ${root.clientWidth}`);
            for (const node of document.querySelectorAll('body *')) {
              if (!node.getClientRects().length || node.closest('#strip')) continue;
              const style = getComputedStyle(node);
              if (['auto', 'scroll'].includes(style.overflowX) && node.scrollWidth > node.clientWidth + 1) {
                out.push(`${node.id || node.className} ${node.scrollWidth} > ${node.clientWidth}`);
              }
              const box = node.getBoundingClientRect();
              if (box.right > root.clientWidth + 1 && style.position !== 'fixed' && !cutOff(node)) {
                out.push(`${node.tagName}#${node.id}.${node.className} ends at ${box.right}`);
              }
            }
            return out;
        }""", isolated_context=False)
        assert wide == [], wide

    def close(self) -> None:
        self.context.close()


# Patchright serves a reloaded page through its own route to add the scripts above, and
# Chromium then counts the page as from outside this computer and blocks its WebSocket to
# 127.0.0.1 (ERR_BLOCKED_BY_LOCAL_NETWORK_ACCESS_CHECKS). A page the API serves itself is
# not affected; the check is off for the tests' browser only.
BROWSER_ARGUMENTS = ["--disable-features=LocalNetworkAccessChecks"]


@pytest.fixture(scope="session")
def browser(playwright):
    chromium = playwright.chromium.launch(args=BROWSER_ARGUMENTS)
    yield chromium
    chromium.close()


@pytest.fixture(scope="session")
def browser_elsewhere(playwright):
    """A Chromium that finds this computer by another name, as a phone finds it through a share."""
    chromium = playwright.chromium.launch(args=[*BROWSER_ARGUMENTS, f"--host-resolver-rules=MAP {ELSEWHERE} 127.0.0.1"])
    yield chromium
    chromium.close()


@pytest.fixture
def screen():
    fake = FakeScreen()
    yield fake
    fake.close()
    assert fake.errors == [], fake.errors


@pytest.fixture
def server(tmp_path, screen):
    api = ConsoleServer(tmp_path, screen.path)
    yield api
    api.stop()


@pytest.fixture(params=list(SIZES))
def size(request):
    return request.param


@pytest.fixture
def devices(browser, server, size):
    """Make consoles (devices); each is checked for problems when the test ends."""
    made: list[Console] = []

    def make(color_scheme: str = "light") -> Console:
        console = Console(browser, server, size, color_scheme)
        made.append(console)
        return console

    yield make
    problems = [problem for console in made for problem in console.problems()]
    for console in made:
        console.close()
    assert problems == [], problems


@pytest.fixture
def console(devices) -> Console:
    return devices()


@pytest.fixture
def elsewhere(browser_elsewhere, server, size):
    """A console opened at http://console.test:<port>, not at 127.0.0.1."""
    console = Console(browser_elsewhere, server, size, host=ELSEWHERE)
    yield console
    problems = console.problems()
    console.close()
    assert problems == [], problems
