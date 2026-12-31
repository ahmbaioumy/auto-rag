"""Escaped, keyboard-accessible shared review list renderer."""
from __future__ import annotations

from html import escape
from typing import Callable, Mapping, Sequence

from autorag.engine.admin_review import ReviewDecision, ReviewRow, decision_counts


def _e(value: object) -> str:
    return escape("" if value is None else str(value), quote=True)


def render_review(rows: Sequence[ReviewRow], shown_ids: set[str], staged: Mapping[str, ReviewDecision],
                  page: int, save_label: str, tick_label: str, cross_label: str,
                  t: Callable[[str], str] | None = None, csrf: str = "") -> str:
    """Render only caller-supplied shown rows, carrying staged choices across pages."""
    counts = decision_counts(rows, staged)
    say = t or (lambda key: key)
    summary = " ".join("{}: {}".format(_e(say("ADMIN-REVIEW-COUNT-" + name.upper())), count)
                       for name, count in counts.items())
    head = ('<div class="admin-review-head"><button type="submit" name="head_action" value="accept" '
            'form="admin-review-form" aria-label="{}">✓</button><button type="submit" name="head_action" '
            'value="cross" form="admin-review-form" aria-label="{}">X</button>'
            '<button type="submit" name="undo_head" value="yes" form="admin-review-form">{}</button></div>').format(
                _e(tick_label), _e(cross_label), _e(say("ADMIN-REVIEW-UNDO")))
    rendered = []
    for row in rows:
        if row.item_id not in shown_ids:
            continue
        decision = staged.get(row.item_id)
        own = '<p class="admin-review-own-look">{}: {}</p>'.format(
            _e(say("ADMIN-REVIEW-OWN-LOOK")), _e(row.tick_reason)) if row.tick_reason else ""
        cross_reason = '<p class="admin-review-own-look">{}: {}</p>'.format(
            _e(say("ADMIN-REVIEW-CROSS-REASON")), _e(row.cross_reason)) if row.cross_reason else ""
        details = '<p><strong>{}</strong> {}</p><p><strong>{}</strong> {}</p>' \
                  '<p><strong>{}</strong> {}</p><p><strong>{}</strong> {}</p>' \
                  '<p><strong>{}</strong> {}</p><p><strong>{}</strong> {}</p>'.format(
            _e(say("ADMIN-REVIEW-KIND")), _e(row.kind), _e(say("ADMIN-REVIEW-SHOWN")), _e(row.shown_value),
            _e(say("ADMIN-REVIEW-OLD")), _e(row.old_value), _e(say("ADMIN-REVIEW-EVIDENCE")), _e(row.evidence),
            _e(say("ADMIN-REVIEW-EFFECT")), _e(row.effect), _e(say("ADMIN-REVIEW-DEPENDENCY")), _e(row.dependency))
        revision = '<input type="hidden" name="revision:{}" value="{}|{}|{}">'.format(
            _e(row.item_id), _e(row.source_revision), _e(row.proposal_revision), _e(row.former_answer_revision))
        field = ""
        if decision and decision.kind == "open":
            field = '<label>{} <input name="correction:{}" value=""></label>'.format(
                _e(say("ADMIN-REVIEW-CORRECTION")), _e(row.item_id))
            if row.choices:
                field += '<label>{} <select name="choice:{}"><option value="">{}</option>{}</select></label>'.format(
                    _e(say("ADMIN-REVIEW-CHOICE")), _e(row.item_id), _e(say("ADMIN-REVIEW-UNKNOWN")),
                    "".join('<option value="{}">{}</option>'.format(_e(value), _e(value)) for value in row.choices))
        if row.proposal is not None:
            tick = '<button type="submit" name="row_action:{}" value="accept" aria-label="{}">✓</button>'.format(
                _e(row.item_id), _e(tick_label))
        else:
            tick = '<span class="admin-review-no-proposal">{}</span>'.format(_e(say("ADMIN-REVIEW-NO-PROPOSAL")))
        rendered.append('<li data-review-id="{}" data-may-tick-from-head="{}" data-may-cross-from-head="{}">'
                        '{}{}{}{}{}{}<button type="submit" name="row_action:{}" value="cross" aria-label="{}">X</button>{}</li>'.format(
                            _e(row.item_id), str(row.may_tick_from_head).lower(), str(row.may_cross_from_head).lower(),
                            details, own, cross_reason, revision, "", tick, _e(row.item_id), _e(cross_label), field))
    hidden = "".join('<input type="hidden" name="staged:{}" value="{}:{}" data-origin="{}">'.format(
        _e(item_id), _e(decision.kind), _e(decision.value or ""), _e(decision.origin)) for item_id, decision in staged.items())
    return ('<section class="admin-review"><p class="admin-review-counts" aria-live="polite">{}</p>{}'
            '<form id="admin-review-form" method="post"><input type="hidden" name="csrf_token" value="{}">'
            '<input type="hidden" name="page" value="{}">{}'
            '<ol>{}</ol><button class="admin-review-save" type="submit">{}: {}</button></form>'
            '<script src="/static/admin-review.js" defer></script></section>').format(
                summary, head, _e(csrf), _e(page), hidden, "".join(rendered), _e(save_label), summary)

