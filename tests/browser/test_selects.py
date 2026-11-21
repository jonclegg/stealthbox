"""The select action in native and custom dropdowns.

The custom shapes are those seen on sign-up birthday fields on 16.11.2026: TikTok's
role=combobox div whose role=option rows sit in a short scrolling list next to it, and a
combobox that names its list with aria-controls, the list elsewhere in the page.
"""

from __future__ import annotations

import sys

import pytest

from tests.support.scripted_model import click, hint, reply

MAC = pytest.mark.skipif(sys.platform == "darwin", reason="on a Mac an arrow key on a closed <select> opens it "
                                                          "instead of stepping; Stealthbox's browser runs on Linux")

NATIVE = """<select style="position:absolute; left:20px; top:20px; width:160px; height:40px">
  <option>Month</option><option>January</option><option>February</option><option>March</option></select>"""
SCROLLING = """<style>
  #box {position:absolute; left:20px; top:20px; width:110px; height:40px; border:1px solid}
  #list {display:none; position:absolute; left:20px; top:64px; width:110px; height:300px; overflow-y:auto}
  #list.open {display:block}
  [role=option] {height:34px}
</style>
<div id="box" role="combobox" aria-haspopup="listbox" aria-label="Day">1</div>
<div id="list" role="listbox"></div>"""
SCROLLING_SCRIPT = """
  const box = document.getElementById('box'), list = document.getElementById('list');
  for (let day = 1; day <= 31; day++) {
    const row = document.createElement('div');
    row.setAttribute('role', 'option');
    row.textContent = day;
    row.onclick = () => { if (!window.stuck) box.textContent = day; list.classList.remove('open'); };
    list.append(row);
  }
  box.onclick = () => list.classList.toggle('open');"""
YEARS = ('<select style="position:absolute; left:20px; top:20px; width:160px; height:40px"><option>Year</option>'
         + "".join(f"<option>{year}</option>" for year in range(2026, 1904, -1)) + "</select>")
COUNTRIES = ('<select style="position:absolute; left:20px; top:20px; width:200px; height:40px"><option>Country</option>'
             '<option>United Arab Emirates</option><option>United Kingdom</option><option>United States</option></select>')
NAV_MENU = """<button id="account" aria-haspopup="true" style="position:absolute; left:20px; top:20px; width:100px; height:30px"
  onclick="document.getElementById('menu').style.display='block'">Account</button>
<ul id="menu" style="display:none; position:absolute; left:20px; top:52px"><li><a href="/business">Business</a></li></ul>"""
MODAL = """<div style="position:fixed; inset:0; background:rgba(0,0,0,.3)">
  <p style="position:absolute; left:20px; top:70px; margin:0">Modal text</p></div>"""


def selected(harness, html, x, y, text, script=""):
    page = harness.open("/")
    page.evaluate("([html, script]) => { document.body.innerHTML = html; if (script) new Function(script)(); }",
                  [html, script])
    harness.run({"action": "select", "x": x, "y": y, "text": text}, reply())
    return harness.did()[0], page


def form_select(harness, label, text):
    page = harness.open("/form/")
    harness.run(lambda request: {"action": "select", "text": text,
                                 **{key: value for key, value in hint(request, label=label).items() if key in "xy"}},
                reply())
    return harness.did()[0], page


@MAC
def test_a_native_list_still_steps_with_the_keyboard(harness):
    did, page = selected(harness, NATIVE, 60, 40, "february")
    assert did == "select 'February'"
    assert page.evaluate("document.querySelector('select').value") == "February"


def test_a_native_list_jumps_to_a_year_far_down_by_typing_it(harness):
    did, page = selected(harness, YEARS, 60, 40, "1992")
    assert did == "select '1992'"
    assert page.evaluate("document.querySelector('select').value") == "1992"


@MAC
def test_a_label_with_a_space_is_typed_to_the_space_and_finished_with_arrows(harness):
    did, _page = selected(harness, COUNTRIES, 60, 40, "United States")
    assert did == "select 'United States'"


def test_a_plain_list_the_click_opens_is_used_and_not_one_already_on_the_page(harness):
    did, page = form_select(harness, "code", "United States")
    assert did == "select 'United States +1'"
    assert page.inner_text("#code") == "United States +1"


def test_a_custom_list_scrolls_to_the_option_below_its_fold_and_clicks_it(harness):
    did, page = selected(harness, SCROLLING, 60, 40, "19", SCROLLING_SCRIPT)
    assert did == "select '19'"
    assert page.inner_text("#box") == "19"


def test_a_point_just_below_the_dropdown_still_finds_it(harness):
    did, page = selected(harness, SCROLLING, 60, 80, "19", SCROLLING_SCRIPT)
    assert did == "select '19' (the nearest dropdown, at 76,41)"
    assert page.inner_text("#box") == "19"


def test_a_dropdown_under_a_modal_is_not_taken_for_the_nearest(harness):
    did, _page = selected(harness, SCROLLING + MODAL, 60, 80, "19", SCROLLING_SCRIPT)
    assert did == "select: there is no dropdown list at or near (60,80)"


def test_a_day_of_1_picks_1_not_11(harness):
    did, _page = selected(harness, SCROLLING, 60, 40, "1", SCROLLING_SCRIPT)
    assert did == "select '1'"


def test_a_click_that_changes_nothing_is_not_taken_for_1_inside_21(harness):
    did, _page = selected(harness, SCROLLING.replace(">1</div>", ">21</div>"), 60, 40, "1",
                          "window.stuck = true;" + SCROLLING_SCRIPT)
    assert did == "select '1' did not take: the dropdown shows '21'"


def test_the_list_named_by_aria_controls_is_used(harness):
    did, page = form_select(harness, "Birth month", "Jun")
    assert did == "select 'June'"
    assert page.inner_text("#birth-month") == "June"


def test_an_option_the_list_lacks_is_reported_with_the_options(harness):
    did, _page = form_select(harness, "Birth month", "Smarch")
    assert did.startswith("select: no option like 'Smarch'; options: ['January'")


def test_a_menu_button_near_the_point_is_not_taken_for_a_dropdown(harness):
    did, page = selected(harness, NAV_MENU, 60, 75, "US")
    assert did.startswith("select: there is no dropdown list at or near (60,75)")


def test_the_date_picker_is_worked_with_clicks(harness):
    page = harness.open("/form/")
    harness.run(lambda request: click(hint(request, label="Pick a date")),
                lambda request: click(hint(request, text="24", tag="button")),
                reply())
    assert page.input_value("#arrival") == "2026-12-24"
