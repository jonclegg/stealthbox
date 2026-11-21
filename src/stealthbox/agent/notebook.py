"""The notebook: what Stealthbox knows about each site.

Guidance ships with Stealthbox: general tips in agent/guidance/general.md, and how bot
checks look and what beats them, with guidance for single sites, from the bot-check
module. Both are read-only.

What Stealthbox learns itself is kept between tasks, under <data>/notes/:

    general.md          lessons that are not about one site
    sites/<site>.md     lessons the model wrote ("the photo gallery opens from the main image")
    sites/<site>.jsonl  a line per message that touched the site: what was asked, how it
                        ended, the bot checks seen, steps, cost

Lookup is by exact domain: the browser's current host names the site, so there is nothing
to search. A subdomain (m.example.com) also gets its parent site's entries.
"""

from __future__ import annotations

import json
import re
import threading
import time
from importlib import resources
from pathlib import Path

import stealthbox_botcheck as botcheck

from stealthbox.agent.model import parse_answer
from stealthbox.agent.page import site_of
from stealthbox.agent.types import Model, ModelError, ModelRequest
from stealthbox.data import Data, append_private_line

NOTES_SHOWN = 30
GENERAL_SHOWN = 15
RUNS_SHOWN = 5
SITE_NAME = re.compile(r"[a-z0-9.-]+")
REFLECT_MAX_TOKENS = 4000


def lookup_names(site: str) -> list[str]:
    """example.com for example.com; m.example.com, then example.com."""
    labels = site.split(".")
    return [".".join(labels[index:]) for index in range(len(labels) - 1)] or [site]


class Notebook:
    """Safe across threads: every task's run writes here."""

    def __init__(self, data: Data):
        self.root = data.notes
        self.sites_dir = data.folder("notes", "sites")
        self.lock = threading.Lock()
        self.general_guidance = (botcheck.general_guidance() + "\n"
                                 + resources.files("stealthbox.agent").joinpath("guidance/general.md").read_text().strip())

    def _path(self, site: str, suffix: str) -> Path:
        if site == "general":
            return self.root / "general.md"
        if not SITE_NAME.fullmatch(site):
            raise ValueError(f"not a site name: {site!r}")
        return self.sites_dir / (site + suffix)

    def add_note(self, site: str, text: str, task_id: str) -> None:
        line = f"- {time.strftime('%Y-%m-%d')} ({task_id}): {' '.join(text.split())}"
        with self.lock:
            append_private_line(self._path(site, ".md"), line)

    def log_run(self, site: str, entry: dict) -> None:
        with self.lock:
            append_private_line(self._path(site, ".jsonl"), json.dumps(entry, ensure_ascii=False))

    def notes_for(self, site: str, limit: int = NOTES_SHOWN) -> str:
        path = self._path(site, ".md")
        with self.lock:
            if not path.exists():
                return ""
            return "\n".join(path.read_text().splitlines()[-limit:]).strip()

    def runs_for(self, site: str, limit: int = RUNS_SHOWN) -> list[dict]:
        path = self._path(site, ".jsonl")
        with self.lock:
            if not path.exists():
                return []
            return [json.loads(line) for line in path.read_text().splitlines()[-limit:]]

    def guidance_for(self, site: str) -> str:
        """The shipped guidance for the site, or for its parent."""
        for name in lookup_names(site):
            guidance = botcheck.site_guidance(name)
            if guidance:
                return guidance
        return ""

    def _learned_site(self, site: str) -> str:
        """The name learned entries are filed under: the site, or a parent with entries."""
        for name in lookup_names(site):
            if self._path(name, ".md").exists() or self._path(name, ".jsonl").exists():
                return name
        return site

    def context_for(self, site: str) -> str:
        """The notebook section of the prompt, for the site the browser is on ("" for none)."""
        parts = [f"Guidance that ships with Stealthbox:\n{self.general_guidance}"]
        general = self.notes_for("general", GENERAL_SHOWN)
        if general:
            parts.append(f"Your general notes:\n{general}")
        if site:
            guidance = self.guidance_for(site)
            if guidance:
                parts.append(f"Guidance for {site}:\n{guidance}")
            learned = self._learned_site(site)
            notes = self.notes_for(learned)
            if notes:
                parts.append(f"Your notes on {learned}:\n{notes}")
            runs = self.runs_for(learned)
            if runs:
                lines = [f"- {run['time'][:16]} {run['outcome']}: {run['message'][:80]!r}"
                         + (f" bot checks: {', '.join(run['blocks'])}" if run["blocks"] else "") for run in runs]
                parts.append(f"Recent runs on {site}:\n" + "\n".join(lines))
        return "\n\n".join(parts)


def note_site(site: str | None, url: str) -> str:
    """Where a note goes: "general", or the domain it names (a URL or a bare domain), else
    the page's: the model writes the name, and one that is not a domain is not a file name."""
    name = (site or "").strip().lower()
    if name == "general":
        return "general"
    named = site_of(name if "://" in name else "https://" + name) if name else ""
    if SITE_NAME.fullmatch(named) and "." in named:
        return named
    return site_of(url) or "general"


def reflect(notebook: Notebook, model: Model, model_name: str, task_id: str, message: str, ending: str,
            steps: list[dict], sites: list[str]) -> float:
    """After a message that hit trouble, ask the model what to remember next time; the cost.

    The model writes notes as it goes, but under pressure it often does not. One text-only
    call at the end turns the step log into a lesson per site. A model that cannot be
    reached costs the lesson, never the message's outcome.
    """
    existing = "\n\n".join(f"{site}:\n{notebook.notes_for(site) or '(none)'}" for site in sites)
    text = (
        "You are Stealthbox reviewing your own browser run, to keep notes for next time.\n"
        f"The message: {message}\nHow it ended: {ending}\n"
        f"Steps:\n{json.dumps(steps, ensure_ascii=False)}\n\nNotes you already have:\n{existing}\n\n"
        "Write only lessons that are new and would save time on a future run: a bot check and what "
        "cleared it (or that nothing did), a page that misbehaved, where a feature lives on the site. "
        'One short sentence each. Return {"notes": [{"site": "<domain>", "text": "..."}]}, or '
        '{"notes": []} if there is nothing new.')
    try:
        answer = model.complete(ModelRequest(model=model_name, text=text, image_jpeg=None,
                                             max_tokens=REFLECT_MAX_TOKENS))
    except ModelError:
        return 0.0
    found = parse_answer(answer.content) or {}
    for note in found.get("notes") or []:
        if isinstance(note, dict) and isinstance(note.get("text"), str) and note["text"].strip():
            notebook.add_note(note_site(note.get("site"), ""), note["text"].strip(), task_id)
    return answer.cost_usd
