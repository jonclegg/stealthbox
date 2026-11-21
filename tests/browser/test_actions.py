"""Each action, run by the loop against the local sites."""

from __future__ import annotations

import sys

import pytest

from stealthbox.agent import input as human_input
from stealthbox.agent.loop import work
from stealthbox.agent.types import DONE
from tests.support.scripted_model import at, click, hint, hints, reply, url_of

HOVER_MENU = """<title>Account</title><style>#menu { display:none } #account:hover #menu { display:block }</style>
<div id="account" style="width:200px"><span style="display:block; height:40px">Hello, Jonah</span>
  <div id="menu"><button id="out" onclick="document.title = 'signed out'" style="width:200px; height:40px">Sign out</button></div>
</div>"""


def test_click_adds_to_the_cart(harness):
    page = harness.open("/shop/")
    outcome = harness.run(lambda request: click(hint(request, text="Add Glass kettle")), reply("Added."))
    assert outcome.kind == DONE and outcome.text == "Added."
    assert harness.did()[0].startswith("click (")
    assert page.inner_text("#count") == "1"


def test_type_with_submit_runs_the_shop_search(harness):
    page = harness.open("/shop/")
    harness.run(lambda request: at(hint(request, label="Search the shop"), "type", text="steel", submit=True),
                reply())
    assert harness.did()[0] == "type 'steel' and Enter"
    assert "q=steel" in page.url and page.inner_text("#summary") == '2 results for "steel"'


def test_type_replaces_what_the_field_holds(harness):
    page = harness.open("/shop/?q=jordan")
    harness.run(lambda request: at(hint(request, label="Search the shop"), "type", text="kettle"), reply())
    assert page.input_value("[name=q]") == "kettle"


def test_type_into_no_field_is_refused(harness):
    harness.open("/shop/")
    harness.run({"action": "type", "x": 700, "y": 600, "text": "kettle"}, reply())
    assert harness.did()[0].startswith("type not done: the click at (700,600) did not focus a text field")


def test_press_sends_a_key(harness):
    page = harness.open("/shop/")
    harness.run(lambda request: at(hint(request, label="Search the shop"), "type", text="glass"),
                {"action": "press", "text": "Enter"}, reply())
    assert harness.did()[1] == "press Enter"
    assert "q=glass" in page.url


def test_select_picks_from_a_custom_dropdown(harness):
    page = harness.open("/form/")
    harness.run(lambda request: at(hint(request, label="Day"), "select", text="19"), reply())
    assert harness.did()[0] == "select '19'"
    assert page.inner_text("#day") == "19"


def test_hover_opens_a_menu_and_the_next_click_moves_steadily(harness, monkeypatch):
    clicks = []
    original = human_input.click
    monkeypatch.setattr(human_input, "click", lambda *args, **kwargs: clicks.append(kwargs.get("steady_hand"))
                        or original(*args, **kwargs))
    harness.page.set_content(HOVER_MENU)
    outcome = harness.run({"action": "hover", "x": 50, "y": 20},
                          lambda request: click(hint(request, text="Sign out")), reply())
    assert outcome.kind == DONE
    assert harness.did()[0] == "hover (50,20): the mouse stays there; click the item that opened"
    assert harness.page.title() == "signed out" and clicks == [True]


def test_hold_passes_a_press_and_hold_check(harness):
    page = harness.open("/checks/hold.html")
    harness.run(lambda request: at(hint(request, text="Press & Hold", tag="div"), "hold", hold_ms=8000), reply())
    assert harness.did()[0].startswith("hold (")
    assert page.title() == "Welcome"


def test_drag_passes_a_slider(harness):
    page = harness.open("/checks/slider.html")
    harness.run(lambda request: {**at(hint(request, label="slider handle"), "drag"), "x2": 300, "y2": hint(
        request, label="slider handle")["y"]}, reply())
    assert harness.did()[0].startswith("drag (")
    assert page.title() == "Welcome"


def test_scroll_loads_more_of_an_infinite_list_and_says_when_nothing_moved(harness):
    page = harness.open("/list/")
    harness.run({"action": "scroll", "amount": 2000}, {"action": "scroll", "amount": 3000}, reply())
    assert harness.did()[0] == "scroll 2000"
    assert page.locator(".row").count() > 12
    page.set_content("<title>Short</title><p>Nothing to scroll</p>")
    harness.steps.clear()
    harness.run({"action": "scroll"}, reply())
    assert harness.did()[0] == "scroll 600: the page did not move; `press` Home, End, PageUp or PageDown instead"


def test_wait_waits(harness):
    harness.open("/shop/")
    assert harness.run({"action": "wait"}, reply()).kind == DONE
    assert harness.did()[0] == "wait"


def test_back_goes_back(harness):
    page = harness.open("/shop/")
    harness.run(lambda request: click(hint(request, text="Teapot", tag="a")), {"action": "back"}, reply())
    assert harness.did()[1] == "back"
    assert page.url.endswith("/shop/")


def test_search_uses_bing_and_leaves_the_results(harness):
    page = harness.open("/shop/")
    harness.run({"action": "search", "text": "kettle reviews"}, reply())
    assert harness.did()[0].startswith(f"search kettle reviews -> {harness.sites.base}/bing/search?q=kettle")
    assert page.locator("#b_results li.b_algo").count() == 2
    assert harness.page.locator("#consent").count() == 0


def test_search_clears_bings_one_last_step_with_one_click(harness):
    harness.sites.cleared = False
    page = harness.open("/shop/")
    harness.run({"action": "search", "text": "kettle"}, reply(), search_url=f"{harness.sites.base}/bing/?challenge")
    assert harness.did()[0].endswith("cleared Bing's \"One last step\" check with one click")
    assert page.locator("#b_results li.b_algo").count() == 2


def test_open_loads_the_front_page_then_the_page_asked_for(harness):
    harness.open("/shop/")
    entered = []

    def enter_site(site, page):
        entered.append(site)
        return page, "[way out: direct] "
    job = harness.job({"action": "open", "text": f"{harness.sites.base}/shop/item.html?id=2"}, reply())
    job.enter_site = enter_site
    before = len(harness.sites.requests)
    work(job)
    assert entered == ["localhost"]
    assert harness.did()[0] == f"[way out: direct] open {harness.sites.base}/shop/item.html?id=2 -> " \
                               f"{harness.sites.base}/shop/item.html?id=2"
    loaded = [path for path in harness.sites.requests[before:] if path in ("/", "/shop/item.html")]
    assert loaded == ["/", "/shop/item.html"]


def test_goto_stays_on_the_site(harness):
    page = harness.open("/shop/")
    harness.run({"action": "goto", "text": f"{harness.sites.base}/shop/cart.html"},
                {"action": "goto", "text": f"{harness.sites.other}/shop/"}, reply())
    assert harness.did()[0] == f"goto {harness.sites.base}/shop/cart.html"
    assert harness.did()[1] == "goto refused: 127.0.0.1 is not the site you are on; enter it with open first"
    assert page.url.endswith("/shop/cart.html")


def test_open_and_goto_never_load_this_computer_or_another_scheme(harness):
    page = harness.open("/shop/")
    asked = ["file://localhost/etc/passwd", "chrome://settings", f"http://127.0.0.1:{harness.sites.port}/shop/",
             "http://localhost:8423/v1/status"]
    before = len(harness.sites.requests)
    harness.run(*({"action": "open", "text": url} for url in asked),
                {"action": "goto", "text": f"{harness.sites.base}/shop/cart.html"}, reply(), allow_local_sites=False)
    for did in harness.did()[:4]:
        assert did.startswith("open refused: "), did
    assert harness.did()[4].startswith("goto refused: "), harness.did()[4]
    assert page.url == f"{harness.sites.base}/shop/" and len(harness.sites.requests) == before


def test_read_shows_the_text_and_links_on_the_next_step_only(harness):
    harness.open("/shop/")
    harness.run({"action": "read"}, {"action": "wait"}, reply())
    assert harness.did()[0].startswith("read ")
    second, third = harness.requests[1].text, harness.requests[2].text
    assert "Text of the page from your last `read`:" in second and "Glass kettle -> " in second
    assert "Text of the page from your last `read`:" not in third


def test_save_images_keeps_the_gallery_once_each_at_its_largest(harness):
    harness.open("/images/item.html")
    outcome = harness.run({"action": "save_images", "text": "car 1", "x": 100, "y": 200}, reply())
    assert harness.did()[0] == "saved 3 images to car-1/"
    assert outcome.files == ("car-1/01.jpg", "car-1/02.jpg", "car-1/03.jpg")
    folder = harness.folder / "files" / "car-1"
    assert sorted(path.name for path in folder.iterdir()) == ["01.jpg", "02.jpg", "03.jpg"]


def test_save_images_takes_what_the_browser_has_and_loads_the_rest_in_the_page(harness):
    """Never fetched from outside the browser: a site must see one visitor, its own browser."""
    harness.open("/images/item.html")
    before = len(harness.sites.request_headers)
    harness.run({"action": "save_images", "text": "car 1", "x": 100, "y": 200}, reply())
    assert harness.did()[0] == "saved 3 images to car-1/"
    browser_agent = harness.page.evaluate("navigator.userAgent")
    fetched = [(path, headers) for path, headers in harness.sites.request_headers[before:]
               if path.startswith("/images/photo-")]
    # Only photo-3 at full size was not on the page yet; the browser loads it as an image.
    assert [path for path, _ in fetched] == ["/images/photo-3.jpg?w=800"]
    for _, headers in fetched:
        assert headers.get("Sec-Fetch-Dest") == "image" and headers.get("User-Agent") == browser_agent


def test_save_images_never_loads_this_computer_for_a_page(harness):
    harness.open("/images/item.html")
    before = len(harness.sites.request_headers)
    harness.run({"action": "save_images", "text": "car 1", "x": 100, "y": 200}, reply(), allow_local_sites=False)
    assert harness.did()[0] == "saved 0 images to car-1/"
    assert [path for path, _ in harness.sites.request_headers[before:] if path.startswith("/images/")] == []


def test_a_point_outside_the_page_is_refused(harness):
    harness.open("/shop/")
    harness.run({"action": "click", "x": 100, "y": 900}, reply())
    assert harness.did()[0] == ("click refused: (100, 900) is outside the page, which is 1280x720; "
                                "scroll to bring the target into view")


def test_the_whole_shop_errand(harness):
    harness.open("/shop/")
    outcome = harness.run(
        lambda request: at(hint(request, label="Search the shop"), "type", text="kettle", submit=True),
        lambda request: click(hint(request, label="electric", tag="input")),
        lambda request: at(hint(request, tag="select"), "select", text="Price: low to high"),
        lambda request: click(hint(request, text="Add Glass kettle")),
        lambda request: click(hint(request, text="Cart")),
        {"action": "read"},
        lambda request: reply("Glass kettle, $39, is in the cart." if "Total: $39" in request.text else "wrong"),
        message="Put the cheapest electric kettle in the cart")
    assert outcome.kind == DONE and outcome.text == "Glass kettle, $39, is in the cart."
    assert url_of(harness.requests[-1]).endswith("/shop/cart.html")
    if sys.platform != "darwin":  # a Mac's native list steps differently; Stealthbox's browser runs on Linux
        assert "select 'Price: low to high'" in harness.did()


@pytest.mark.skipif(sys.platform == "darwin", reason="on a Mac an arrow key on a closed <select> opens it "
                                                     "instead of stepping; Stealthbox's browser runs on Linux")
def test_select_steps_a_native_list(harness):
    page = harness.open("/form/")
    harness.run(lambda request: at(hint(request, tag="select"), "select", text="february"), reply())
    assert harness.did()[0] == "select 'February'"
    assert page.input_value("#month") == "February"


def test_clicks_reach_buttons_in_frames_and_open_shadow_roots(harness):
    page = harness.open("/frames/")
    outcome = harness.run(lambda request: click(hint(request, text="Shadow button")),
                          lambda request: click([found for found in hints(request) if found["text"] == "Today"][-1]),
                          reply())
    assert outcome.kind == DONE
    assert page.frame(name="other").inner_text("#today") == "Today: sunny"


OVERLAY = """<button id="open" style="width:120px; height:40px">Search</button>
<div id="overlay" style="display:none"><input id="q" style="width:300px; height:30px"></div>
<script>
  // A header search button opens an overlay whose field takes focus a moment later.
  document.getElementById('open').onclick = () => setTimeout(() => {
    document.getElementById('overlay').style.display = 'block'; document.getElementById('q').focus(); }, 600);
</script>"""


def test_type_waits_for_a_field_that_takes_focus_a_moment_after_the_click(harness):
    harness.page.set_content(OVERLAY)
    harness.run(lambda request: at(hint(request, text="Search"), "type", text="kettle"), reply())
    assert harness.did()[0] == "type 'kettle'"
    assert harness.page.input_value("#q") == "kettle"
