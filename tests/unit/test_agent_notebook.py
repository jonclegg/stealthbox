"""The notebook: shipped guidance, the model's notes, the run log, and lessons after trouble."""

from __future__ import annotations

import json

import pytest
import stealthbox_botcheck as botcheck

from stealthbox.agent.notebook import Notebook, lookup_names, note_site, reflect
from stealthbox.agent.types import ModelAnswer, ModelError
from stealthbox.data import Data


@pytest.fixture
def notebook(tmp_path):
    return Notebook(Data(tmp_path))


def run_entry(outcome="done", message="Find a kettle", blocks=()):
    return {"time": "2026-11-20T10:00:00", "task": "task-one", "message": message, "outcome": outcome,
            "reply": "x", "steps": 3, "cost_usd": 0.01, "blocks": list(blocks)}


def test_lookup_goes_from_the_host_up_to_its_site():
    assert lookup_names("example.com") == ["example.com"]
    assert lookup_names("m.shop.example.com") == ["m.shop.example.com", "shop.example.com", "example.com"]
    assert lookup_names("localhost") == ["localhost"]


def test_an_empty_notebook_still_ships_its_guidance(notebook):
    context = notebook.context_for("")
    assert context.startswith("Guidance that ships with Stealthbox:\n" + botcheck.general_guidance())
    assert "Site search, from the 300-site runs on 2026-10-10" in context


def test_notes_are_kept_per_site_and_only_the_last_ones_shown(notebook):
    for number in range(35):
        notebook.add_note("example.com", f"lesson  {number}\nwith a break", "task-one")
    shown = notebook.notes_for("example.com").splitlines()
    assert len(shown) == 30 and shown[-1].endswith("(task-one): lesson 34 with a break")
    assert (notebook.sites_dir / "example.com.md").stat().st_mode & 0o777 == 0o600


def test_the_context_has_each_part_in_order(notebook):
    notebook.add_note("general", "Cookie banners hide buttons.", "task-one")
    notebook.add_note("example.com", "Search is in the menu.", "task-one")
    notebook.log_run("example.com", run_entry("failed (stuck)", blocks=["press_and_hold"]))
    context = notebook.context_for("m.example.com")
    marks = ["Guidance that ships with Stealthbox:", "Your general notes:", "Your notes on example.com:",
             "Recent runs on m.example.com:\n- 2026-11-20T10:00 failed (stuck): 'Find a kettle' bot checks: press_and_hold"]
    positions = [context.index(mark) for mark in marks]
    assert positions == sorted(positions)


def test_shipped_guidance_for_a_site_and_its_subdomains(notebook):
    assert botcheck.site_guidance("shop.example")
    assert notebook.guidance_for("www2.shop.example") == botcheck.site_guidance("shop.example")
    assert "Guidance for shop.example:" in notebook.context_for("shop.example")
    assert notebook.guidance_for("unknown.example") == ""


def test_only_the_last_five_runs_are_shown(notebook):
    for number in range(8):
        notebook.log_run("example.com", run_entry(message=f"message {number}"))
    assert [run["message"] for run in notebook.runs_for("example.com")] == [f"message {n}" for n in range(3, 8)]


def test_a_site_name_that_is_not_one_is_refused(notebook):
    with pytest.raises(ValueError, match="not a site name"):
        notebook.add_note("../../etc", "x", "task-one")


@pytest.mark.parametrize(("site", "url", "expected"), [
    ("general", "https://a.example/", "general"),
    ("Shop.Example.com", "https://a.example/", "shop.example.com"),
    ("https://www.shop.example/x", "https://a.example/", "shop.example"),
    (None, "https://www.a.example/x", "a.example"),
    ("the shop", "https://www.a.example/x", "a.example"),
    ("../../etc", "https://a.example/", "a.example"),
    (None, "", "general"),
])
def test_a_note_goes_to_the_site_it_names_or_the_pages(site, url, expected):
    assert note_site(site, url) == expected


class Reflecting:
    def __init__(self, answer):
        self.answer = answer
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return ModelAnswer(content=self.answer, cost_usd=0.004)


def test_lessons_after_trouble_are_written_to_the_sites_they_name(notebook):
    notebook.add_note("shop.example", "Old lesson.", "task-zero")
    model = Reflecting(json.dumps({"notes": [{"site": "shop.example", "text": "The hold needs 9 s."},
                                             {"site": "general", "text": "Retry once."}, {"text": " "}, "junk"]}))
    cost = reflect(notebook, model, "deepseek/deepseek-v4.1-flash", "task-one", "Find a kettle", "failed (stuck): x",
                   [{"step": 1}], ["shop.example"])
    assert cost == 0.004
    assert notebook.notes_for("shop.example").endswith("(task-one): The hold needs 9 s.")
    assert notebook.notes_for("general").endswith("Retry once.")
    [request] = model.requests
    assert request.image_jpeg is None and "Old lesson." in request.text and "failed (stuck): x" in request.text


@pytest.mark.parametrize("answer", [ModelError("down"), "not json", '{"notes": "none"}'])
def test_lessons_that_cannot_be_had_cost_the_lessons_only(notebook, answer):
    cost = reflect(notebook, Reflecting(answer), "m", "task-one", "m", "failed", [], ["shop.example"])
    assert cost == (0.0 if isinstance(answer, Exception) else 0.004)
    assert notebook.notes_for("shop.example") == ""
