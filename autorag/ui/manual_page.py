"""Render the shipped English help text in the regular app frame."""

from __future__ import annotations

import re
from html import escape
from pathlib import Path


_MANUAL = Path(__file__).with_name("manual.en.md")
_LINK = re.compile(r"\[([^\]]+)\]\(#([a-z0-9-]+)\)")
# the "?" of an admin page (/admin/<name>...) leads to this section
HELP_SECTIONS = {"": "administration", "model": "choose-the-ai-model", "sources": "connect-data", "data": "confirm-data",
                 "users": "users-and-rights", "roles": "users-and-rights", "rights": "users-and-rights",
                 "update": "daily-update", "rates": "rates"}


def help_section(path: str) -> str:
    parts = path.split("/")
    return HELP_SECTIONS.get(parts[2] if len(parts) > 2 else "", HELP_SECTIONS[""])


def _inline(value: str) -> str:
    safe = escape(value, quote=True)
    return _LINK.sub(r'<a href="#\2">\1</a>', safe)


def render_manual() -> str:
    """Render headings, short paragraphs, and bullets from the one English text file."""
    source = _MANUAL.read_text(encoding="utf-8")
    output: list[str] = []
    paragraph: list[str] = []
    bullets: list[str] = []
    in_section = False

    def flush_paragraph() -> None:
        if paragraph:
            output.append("<p>{}</p>".format(_inline(" ".join(paragraph))))
            paragraph.clear()

    def flush_bullets() -> None:
        if bullets:
            output.append("<ul>{}</ul>".format("".join("<li>{}</li>".format(_inline(item)) for item in bullets)))
            bullets.clear()

    for line in source.splitlines():
        if line.startswith("<!-- JOINER:"):
            continue
        if line.startswith("# "):
            flush_paragraph()
            flush_bullets()
            output.append("<h1>{}</h1>".format(escape(line[2:].strip())))
        elif line.startswith("## "):
            flush_paragraph()
            flush_bullets()
            if in_section:
                output.append("</section>")
            title = line[3:].strip()
            ident = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")
            output.append('<section id="{}"><h2>{}</h2>'.format(escape(ident, quote=True), escape(title)))
            in_section = True
        elif line.startswith("### "):
            flush_paragraph()
            flush_bullets()
            output.append("<h3>{}</h3>".format(escape(line[4:].strip())))
        elif line.startswith("- "):
            flush_paragraph()
            bullets.append(line[2:].strip())
        elif line.strip():
            flush_bullets()
            paragraph.append(line.strip())
        else:
            flush_paragraph()
            flush_bullets()
    flush_paragraph()
    flush_bullets()
    if in_section:
        output.append("</section>")
    return '<article class="help-page">{}</article>'.format("".join(output))
