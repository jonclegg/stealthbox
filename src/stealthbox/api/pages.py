"""Pages rendered from the templates in console/pages/ and console/.

A template holds `{{name}}` where a value goes. Values are escaped unless wrapped in
`Markup`, so a site name or an error message cannot add markup to a page.
"""

from __future__ import annotations

import html
import re
from functools import lru_cache
from pathlib import Path

CONSOLE = Path(__file__).resolve().parents[1] / "console"
PAGES = CONSOLE / "pages"
PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")


class Markup(str):
    """Text that is already HTML."""


@lru_cache
def template(path: Path) -> str:
    return path.read_text()


def render(path: Path, **values: str) -> str:
    text = template(path)
    return PLACEHOLDER.sub(lambda found: values[found.group(1)] if isinstance(values[found.group(1)], Markup)
                           else html.escape(str(values[found.group(1)])), text)


def page(title: str, name: str, **values: str) -> str:
    """A one-time page: the template `name` inside the shared layout."""
    return render(PAGES / "layout.html", title=title, body=Markup(render(PAGES / f"{name}.html", **values)))


def problem(text: str | None) -> Markup:
    """A line saying what went wrong, or nothing."""
    return Markup(f'<p class="bad" role="alert">{html.escape(text)}</p>' if text else "")
