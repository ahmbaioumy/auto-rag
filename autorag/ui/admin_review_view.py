"""The one review list (POINT-24): a table with a tick and a cross at every row, one red Save button.

It works without script (the marks are radio fields; the head icons and the pages send the form); the small script
only spares the reload."""
from __future__ import annotations

from html import escape
from typing import Any, Callable, Mapping, Sequence

from autorag.engine.admin_review import (COUNTS, LATER, OUT, OWN, SHOWN_KEPT, ReviewDecision, ReviewRow, carried_text,
                                         decision_counts)

_ALWAYS = ("accepted", "refused", "open", "need_own_look")


def _e(value: Any) -> str:
    return escape("" if value is None else str(value), quote=True)


def counts_text(counts: Mapping[str, int], t: Callable[..., str]) -> str:
    return ", ".join("{} {}".format(t("ADMIN-REVIEW-COUNT-" + name.upper()), counts[name])
                     for name in COUNTS if counts[name] or name in _ALWAYS)


def _radio(name: str, value: str, label: str, checked: bool, shown: str = "") -> str:
    return '<label class="ar-choice"><input type="radio" name="{}" value="{}"{}{}> {}</label>'.format(
        _e(name), _e(value), " checked" if checked else "", ' aria-label="{}"'.format(_e(shown)) if shown else "",
        _e(label))


def _icon(row: ReviewRow, value: str, sign: str, label: str, checked: bool) -> str:
    return ('<label class="ar-i ar-{0}" title="{1}"><input type="radio" name="d:{2}" value="{0}" aria-label="{1}: {3}"{4}>'
            '<span aria-hidden="true">{5}</span></label>').format(
        value, _e(label), _e(row.item_id), _e(row.name), " checked" if checked else "", sign)


def _row(row: ReviewRow, decision: ReviewDecision | None, t: Callable[..., str]) -> str:
    ident = row.item_id
    mark = "" if decision is None else {"accepted": "accept", "refused": "cross"}.get(
        decision.kind, "cross" if row.proposal is not None else "")
    picked = "" if decision is None else (OUT if decision.kind == "left_out" else LATER if decision.kind == "later"
                                          else decision.value if decision.kind == "corrected" else "")
    name = '<th scope="row">{}{}{}</th>'.format(
        _e(row.name),
        '<span class="ar-note ar-own">{}: {}</span>'.format(_e(t("ADMIN-REVIEW-OWN-LOOK")), _e(row.tick_reason))
        if row.tick_reason else "",
        '<span class="ar-note">{}</span>'.format(_e(row.done)) if row.done else "")

    fix = "".join(_radio("v:" + ident, cid, label, picked == cid) for cid, label in row.choices)
    if row.unused:
        fix += _radio("v:" + ident, OUT, t("ADMIN-REVIEW-OUT"), picked == OUT)
    if row.later:
        fix += _radio("v:" + ident, LATER, t("ADMIN-REVIEW-LATER"), picked == LATER)
    if row.text_label:
        fix += '<label class="ar-text">{} <input type="text" name="t:{}" value="{}" dir="auto"></label>'.format(
            _e(row.text_label), _e(ident), _e(picked[len(OWN):] if picked.startswith(OWN) else ""))
    if fix:
        fix = '<fieldset class="ar-fix{}"><legend class="sr-only">{}</legend>{}</fieldset>'.format(
            " ar-behind" if row.proposal is not None else "", _e(row.name), fix)
    under = " · ".join(filter(None, ("{}: {}".format(t("ADMIN-REVIEW-OLD"), row.old_value) if row.old_value else "",
                                     row.effect)))
    value = '<td data-label="{}">{}{}{}</td>'.format(
        _e(t("ADMIN-REVIEW-SHOWN")),
        '<div class="ar-line" title="{0}">{0}</div>'.format(_e(row.value)) if row.value else "",
        '<div class="ar-line ar-note" title="{0}">{0}</div>'.format(_e(under)) if under else "", fix)

    lines = [row.evidence, under, *row.details] if row.details else []
    fold = ""
    if lines or row.link or len(row.evidence) > SHOWN_KEPT:
        inside = "".join("<p>{}</p>".format(_e(line)) for line in (lines or [row.evidence]) if line)
        if row.link:
            inside += '<p><a href="{}">{}</a></p>'.format(_e(row.link[0]), _e(row.link[1]))
        if row.proposal is not None:  # the way back to open without script
            inside += _radio("d:" + ident, "", t("ADMIN-REVIEW-LEAVE-OPEN"), False,
                             t("ADMIN-REVIEW-LEAVE-OPEN") + ": " + row.name)
        fold = '<details><summary aria-label="{}: {}">{}</summary>{}</details>'.format(
            _e(t("ADMIN-REVIEW-MORE")), _e(row.name), _e(t("ADMIN-REVIEW-MORE")), inside)
    evidence = '<td data-label="{}"><div class="ar-evidence"><span class="ar-line">{}</span>{}</div></td>'.format(
        _e(t("ADMIN-REVIEW-EVIDENCE")), _e(row.evidence), fold)

    icons = ""
    if row.proposal is not None:
        icons = (_icon(row, "accept", "✓", t("ADMIN-REVIEW-TICK"), mark == "accept")
                 + _icon(row, "cross", "✗", t("ADMIN-REVIEW-CROSS"), mark == "cross"))
    hidden = ('<input type="hidden" name="r:{0}" value="{1}"><input type="hidden" name="w:{0}" value="{2}">'
              '<input type="hidden" name="h:{0}" value="{3}">').format(
        _e(ident), _e(row.revision), _e(row.value[:SHOWN_KEPT]),
        mark if decision and decision.origin == "head" else "")
    return '<tr data-row="{}" data-tick="{}" data-cross="{}" data-done="{}">{}{}{}<td class="ar-marks">{}{}</td></tr>'.format(
        _e(ident), int(row.may_tick_from_head), int(row.may_cross_from_head), int(bool(row.done)), name, value,
        evidence, icons, hidden)


def render_review(rows: Sequence[ReviewRow], shown_ids: Sequence[str], staged: Mapping[str, ReviewDecision], *,
                  action: str, csrf: str, t: Callable[..., str], page: int = 1, pages: int = 1,
                  changed: Sequence[tuple[str, str, str]] = (), hidden: Mapping[str, str] | None = None) -> str:
    """`rows`: all rows of the review; only `shown_ids` are drawn, the choices of the others travel along."""
    by_id = {row.item_id: row for row in rows}
    shown = [by_id[i] for i in shown_ids]
    counts = decision_counts(rows, staged)
    on_page = {row.item_id for row in shown}
    elsewhere = decision_counts([r for r in rows if r.item_id not in on_page], staged)
    difference = ""
    if changed:
        difference = '<section class="notice" role="alert"><p>{}</p><ul>{}</ul></section>'.format(
            _e(t("ADMIN-REVIEW-CHANGED")), "".join("<li>{}</li>".format(_e(t(
                "ADMIN-REVIEW-CHANGED-ROW", name=name, before=before, now=now))) for name, before, now in changed))
    head = ""
    if any(row.may_cross_from_head for row in shown):
        head = "".join(
            '<button type="submit" name="head" value="{0}" class="secondary ar-i ar-{0}" title="{1}" '
            'aria-label="{1}">{2}</button>'.format(value, _e(label), sign) for value, sign, label in (
                ("accept", "✓", t("ADMIN-REVIEW-TICK-ALL")), ("cross", "✗", t("ADMIN-REVIEW-CROSS-ALL"))))
    columns = "".join('<th scope="col">{}</th>'.format(_e(t("ADMIN-REVIEW-" + key)))
                      for key in ("NAME", "SHOWN", "EVIDENCE"))
    pager = ""
    if pages > 1:
        pager = '<nav class="ar-pages" aria-label="{}">{}</nav>'.format(_e(t("ADMIN-REVIEW-PAGES")), "".join(
            '<button type="submit" name="go" value="{0}" class="secondary"{1}>{0}</button>'.format(
                n, ' aria-current="page"' if n == page else "") for n in range(1, pages + 1)))
    words = {name: t("ADMIN-REVIEW-COUNT-" + name.upper()) for name in COUNTS}
    data = "".join(' data-word-{0}="{1}" data-other-{0}="{2}"'.format(
        name.replace("_", "-"), _e(words[name]), elsewhere[name]) for name in COUNTS)
    extra = "".join('<input type="hidden" name="{}" value="{}">'.format(_e(k), _e(v)) for k, v in (hidden or {}).items())
    undo = '<button type="submit" name="head" value="undo" class="secondary">{}</button>'.format(
        _e(t("ADMIN-REVIEW-UNDO"))) if head else ""
    return ('<section class="admin-review">{}<form id="admin-review-form" method="post" action="{}" autocomplete="off">'
            '<button type="submit" name="go" value="{}" class="secondary sr-only" tabindex="-1" aria-hidden="true">'
            '</button><input type="hidden" name="csrf_token" value="{}"><input type="hidden" name="page" value="{}">{}'
            '<input type="hidden" name="staged" value="{}">{}<table><thead><tr>{}<th scope="col" class="ar-marks">'
            '<span class="sr-only">{}</span>{}</th></tr></thead><tbody>{}</tbody></table><p class="ar-actions">'
            '<button type="submit" name="save" value="yes" class="ar-save" data-save="{}"{}>{}: {}</button>{}</p>{}'
            '</form><script src="/static/admin-review.js" defer></script></section>').format(
        difference, _e(action), _e(page), _e(csrf), _e(page), extra,
        _e(carried_text(staged, [r.item_id for r in shown])), pager, columns, _e(t("ADMIN-REVIEW-MARKS")), head,
        "".join(_row(row, staged.get(row.item_id), t) for row in shown), _e(t("ADMIN-REVIEW-SAVE")), data,
        _e(t("ADMIN-REVIEW-SAVE")), _e(counts_text(counts, t)), undo, pager)
