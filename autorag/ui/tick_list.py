"""A list the admin decides row by row: a tick and an X at each row, the same two in the head for all shown rows.

Plain radio buttons, so every row works with the keyboard and without the script; tick-list.js adds the two head
buttons, the counts and keeps Save closed while a row is open. Nothing is saved before Save."""
from __future__ import annotations

from html import escape
from typing import Callable, Mapping

SCRIPT = '<script src="/static/tick-list.js" defer></script>'
_SIGNS = {"ok": "&#10003;", "no": "&#10007;"}


def icons(key: str, chosen: str, place: str, t: Callable[..., str]) -> str:
    """The tick and the X of one row; `place` names the row for a screen reader."""
    return '<span class="marks">{}</span>'.format("".join(
        '<label class="mark mark-{0}" title="{1}"><input type="radio" name="mark:{2}" value="{0}"{3} '
        'aria-label="{1}: {4}"><span aria-hidden="true">{5}</span></label>'.format(
            mark, escape(t(text), quote=True), escape(key, quote=True), " checked" if chosen == mark else "",
            escape(place, quote=True), _SIGNS[mark])
        for mark, text in (("ok", "TICK-RIGHT"), ("no", "TICK-WRONG"))))


def head(t: Callable[..., str]) -> str:
    """The two icons for all shown rows. Shown by the script only."""
    return '<p class="tick-head" hidden>{}</p>'.format(" ".join(
        '<button type="button" class="secondary" data-all="{}" aria-pressed="false"><span aria-hidden="true">{}</span> {}'
        '</button>'.format(mark, _SIGNS[mark], escape(t(text), quote=True))
        for mark, text in (("ok", "TICK-ALL-RIGHT"), ("no", "TICK-ALL-WRONG"))))


def counts(found: Mapping[str, int], t: Callable[..., str]) -> str:
    """Right, not right, typed or chosen, left out, open, and of those the ones that need the admin's own look."""
    return '<p class="tick-counts" role="status" aria-live="polite">{}</p>'.format(" &middot; ".join(
        '{} <strong data-count="{}">{}</strong>'.format(escape(t("TICK-COUNT-" + name.upper()), quote=True), name,
                                                        found.get(name, 0))
        for name in ("ok", "no", "own", "skip", "open", "look")))
