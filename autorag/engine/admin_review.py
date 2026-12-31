"""Typed, domain-neutral contract for staged administrative review."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Mapping, Sequence


@dataclass(frozen=True)
class ReviewRow:
    item_id: str
    kind: str
    shown_value: str
    old_value: str
    evidence: str
    effect: str
    choices: tuple[str, ...]
    dependency: str
    may_tick_from_head: bool
    tick_reason: str
    may_cross_from_head: bool
    cross_reason: str
    source_revision: str
    proposal_revision: str
    former_answer_revision: str
    proposal: str | None


@dataclass(frozen=True)
class ReviewDecision:
    kind: Literal["accepted", "corrected", "kept_old", "refused", "open", "left_out", "later"]
    value: str | None = None
    source_revision: str = ""
    proposal_revision: str = ""
    former_answer_revision: str = ""
    origin: Literal["hand", "head"] = "hand"


def apply_head(rows: Sequence[ReviewRow], shown_ids: set[str], action: str,
               staged: Mapping[str, ReviewDecision] | None = None) -> dict[str, ReviewDecision]:
    """Apply an action to eligible shown rows only; retain hand decisions."""
    if action not in {"accept", "cross"}:
        raise ValueError("unknown head action")
    by_id = {row.item_id: row for row in rows}
    if not shown_ids <= by_id.keys():
        raise ValueError("shown ids do not belong to this review")
    result = dict(staged or {})
    for item_id in shown_ids:
        row = by_id[item_id]
        if item_id in result and result[item_id].origin == "hand":
            continue
        eligible = row.may_tick_from_head if action == "accept" else row.may_cross_from_head
        if not eligible:
            continue
        if action == "accept" and row.proposal is None:
            continue
        result[item_id] = ReviewDecision("accepted" if action == "accept" else "open",
                                         row.proposal if action == "accept" else None,
                                         row.source_revision, row.proposal_revision, row.former_answer_revision, "head")
    return result


def undo_head(staged: Mapping[str, ReviewDecision], shown_ids: set[str]) -> dict[str, ReviewDecision]:
    """Undo staged decisions for the currently shown rows."""
    return {item_id: decision for item_id, decision in staged.items()
            if item_id not in shown_ids or decision.origin != "head"}


def decision_counts(rows: Sequence[ReviewRow], staged: Mapping[str, ReviewDecision]) -> dict[str, int]:
    counts = {"accepted": 0, "corrected": 0, "kept_old": 0, "refused": 0, "open": 0,
              "left_out": 0, "later": 0, "need_own_look": 0}
    for row in rows:
        decision = staged.get(row.item_id)
        kind = decision.kind if decision else "open"
        if kind in counts:
            counts[kind] += 1
        if row.tick_reason and not decision:
            counts["need_own_look"] += 1
    return counts


def changed_rows(rows: Sequence[ReviewRow], current: Mapping[str, tuple[str, str, str]]) -> tuple[str, ...]:
    """Return IDs whose source, proposal or former answer revision changed."""
    changed = []
    for row in rows:
        if current.get(row.item_id) != (row.source_revision, row.proposal_revision, row.former_answer_revision):
            changed.append(row.item_id)
    return tuple(changed)


def validate_submitted(rows: Sequence[ReviewRow], shown_ids: set[str],
                       decisions: Mapping[str, ReviewDecision]) -> None:
    """Reject forged IDs, hidden rows, ineligible actions and stale revisions."""
    by_id = {row.item_id: row for row in rows}
    if not shown_ids <= by_id.keys() or not decisions.keys() <= shown_ids:
        raise ValueError("decision contains a row that was not shown")
    for item_id, decision in decisions.items():
        row = by_id[item_id]
        if (decision.source_revision, decision.proposal_revision, decision.former_answer_revision) != (
                row.source_revision, row.proposal_revision, row.former_answer_revision):
            raise ValueError("review revisions changed")
        if decision.kind == "accepted" and (row.proposal is None or decision.value != row.proposal):
            raise ValueError("proposal cannot be accepted")
        if decision.origin == "head" and decision.kind == "accepted" and not row.may_tick_from_head:
            raise ValueError("row needs its own review")
        if decision.origin == "head" and decision.kind == "open" and not row.may_cross_from_head:
            raise ValueError("row cannot be crossed from the head")
        if decision.kind == "corrected" and not decision.value:
            raise ValueError("empty correction remains open")
        if decision.kind == "kept_old" and decision.value not in {None, row.old_value}:
            raise ValueError("kept value differs from the shown former answer")

