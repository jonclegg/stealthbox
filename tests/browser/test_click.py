"""What a click waits for and what it tells the model.

Measured on a Linux laptop (06.11.2026): every click waited four looks, about 1.1 s, for
a new tab, the same after a menu opening as after a page loading.
"""

from __future__ import annotations

from tests.support.scripted_model import reply

QUIET = """<button style="width:200px; height:60px" onclick="this.textContent = 'Open'">Menu</button>"""
# Fetches every 100 ms after the click, as a results list filling in does.
BUSY = """<button style="width:200px; height:60px"
  onclick="setInterval(() => fetch('/shop/?' + Math.random()).then((response) => response.text()), 100)">Filter</button>"""
COVERED = """<div style="height:150px"></div>
<button id="next" style="width:200px; height:60px" onclick="this.textContent = 'Clicked'">Next</button>
<div id="footer" style="position:fixed; left:0; right:0; top:170px; height:100px; background:#111"></div>"""
STYLED_CHECKBOX = """<label style="position:relative; display:block; width:200px; height:40px">
  <input id="agree" type="checkbox" style="position:absolute; left:0; top:0; width:200px; height:40px; opacity:0.01">
  <span style="position:absolute; left:0; top:0; width:200px; height:40px; background:#ccc"></span> I agree</label>"""
BACKDROP = """<button id="behind" style="width:200px; height:60px">Behind</button>
<div id="backdrop" onclick="this.remove()" style="position:fixed; inset:0; background:rgba(0,0,0,.4)"></div>"""
FIELD = """<input id="name" value="jordan" style="width:300px; height:40px">"""
# A date picker as a web component, open over a link of the page: its days are in its shadow root.
PICKER = """<a id="offer" href="#offer" style="display:block; width:300px; height:100px">Earn free nights</a>
<date-picker style="position:absolute; left:0; top:0; width:300px; height:100px; background:#fff"></date-picker>
<script>
  const root = document.querySelector('date-picker').attachShadow({mode: 'open'});
  root.innerHTML = '<div id="day" style="width:300px; height:100px" onclick="this.textContent = \\'picked\\'">5</div>';
</script>"""

# A consent overlay built as a web component over a page button: its backdrop is in its shadow root.
OVERLAY = """<button id="behind" style="width:200px; height:60px" onclick="this.textContent = 'Clicked'">Behind</button>
<consent-overlay style="position:fixed; inset:0"></consent-overlay>
<script>
  const overlay = document.querySelector('consent-overlay').attachShadow({mode: 'open'});
  overlay.innerHTML = '<div style="position:fixed; inset:0; background:rgba(0,0,0,.4)"></div>' +
    '<div style="position:fixed; left:0; right:0; bottom:0; height:100px; background:#fff">' +
    '<button style="width:200px; height:60px">Accept all</button></div>';
</script>"""


def clicked(harness, html, x=100, y=30, path="/"):
    harness.surface.time_scale, harness.surface.jump = 0, True
    page = harness.open(path)
    page.evaluate("(html) => { document.body.innerHTML = html; }", html)
    harness.run({"action": "click", "x": x, "y": y}, reply())
    return harness.steps[0]


def test_a_click_the_page_goes_quiet_after_ends_its_wait_early(harness):
    step = clicked(harness, QUIET)
    assert step.did == "click (100,30)"
    assert step.seconds["action"] <= 0.8


def test_a_click_that_loads_something_waits_the_full_time(harness):
    step = clicked(harness, BUSY)
    assert step.did == "click (100,30)"
    assert step.seconds["action"] >= 0.8


def test_a_click_on_something_covering_a_button_says_so(harness):
    step = clicked(harness, COVERED, y=200)
    assert step.did.startswith('click (100,200) landed on div#footer, which covers the button#next "Next"')
    assert harness.page.inner_text("#next") == "Next"


def test_the_sticky_footer_site_says_so_too(harness):
    harness.open("/sticky/")
    harness.page.evaluate("scrollTo(0, 60)")
    box = harness.page.locator("#next").bounding_box()
    harness.run({"action": "click", "x": round(box["x"] + 100), "y": round(box["y"] + 25)}, reply())
    assert "which covers the button#next" in harness.did()[0]


def test_a_styled_checkbox_and_a_backdrop_that_closes_are_not_called_covered(harness):
    assert "covers" not in clicked(harness, STYLED_CHECKBOX, y=20).did
    harness.steps.clear()
    assert "covers" not in clicked(harness, BACKDROP, y=20).did


def test_a_click_in_a_web_components_own_content_is_not_called_covered(harness):
    page = harness.open("/")
    page.set_content(PICKER)
    harness.surface.time_scale, harness.surface.jump = 0, True
    harness.run({"action": "click", "x": 100, "y": 30}, reply())
    assert harness.did()[0] == "click (100,30)"
    assert page.evaluate("document.querySelector('date-picker').shadowRoot.querySelector('#day').textContent") == "picked"


def test_an_overlay_built_as_a_web_component_over_a_button_is_called_covering_it(harness):
    page = harness.open("/")
    page.set_content(OVERLAY)
    harness.surface.time_scale, harness.surface.jump = 0, True
    harness.run({"action": "click", "x": 100, "y": 30}, reply())
    assert harness.did()[0].startswith('click (100,30) landed on consent-overlay, which covers the button#behind '
                                       '"Behind"'), harness.did()[0]
    assert page.inner_text("#behind") == "Behind"


def test_a_click_that_focuses_a_text_field_says_what_it_holds(harness):
    step = clicked(harness, FIELD, y=20)
    assert step.did == "click (100,20): a text field holding 'jordan' has focus; `type` replaces what it holds"


def test_a_password_field_click_never_shows_its_value(harness):
    step = clicked(harness, '<input type="password" value="hunter2" style="width:300px; height:40px">', y=20)
    assert "hunter2" not in step.did and step.did == "click (100,20)"


def test_a_text_field_labelled_password_never_shows_its_value(harness):
    for html in ('<input type="text" aria-label="Password" value="hunter2" style="width:300px; height:40px">',
                 '<input type="email" placeholder="Your password" value="hunter2" style="width:300px; height:40px">'):
        harness.steps.clear()
        step = clicked(harness, html, y=20)
        assert "hunter2" not in step.did
        assert step.did == "click (100,20): a text field holding a password (not shown) has focus; `type` replaces what it holds"
