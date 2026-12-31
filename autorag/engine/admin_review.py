"""Typed, domain-neutral contract for a staged administrative review (POINT-24): a tick or a cross per value.

Nothing here saves. An adapter gives the rows as they are now, `read_form` reads what the admin chose against them,
and the adapter saves only when nothing changed since it was shown."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal, Mapping, Sequence

OUT, LATER, OWN = "__out", "__later", "__own"
SHOWN_KEPT = 60  # characters of a shown value that travel along, to say what changed


@dataclass(frozen=True)
class ReviewRow:
    item_id: str
    name: str
    value: str = ""  # the proposal as shown, or what stands there
    evidence: str = ""
    old_value: str = ""
    effect: str = ""
    choices: tuple[tuple[str, str], ...] = ()  # (id, label): opened by the cross, or shown where nothing is proposed
    proposal: str | None = None  # only a proposal with evidence gets a tick
    tick_reason: str = ""  # why the head tick skips this row: the admin's own look is needed
    source_revision: str = ""
    proposal_revision: str = ""
    former_answer_revision: str = ""
    details: tuple[str, ...] = ()
    text_label: str = ""  # an own text may be typed
    unused: bool = False  # "Do not use" is offered
    later: bool = False
    link: tuple[str, str] = ()  # (address, label): a row that has more to say on its own page
    done: str = ""  # what was saved for it earlier; the head leaves it alone

    @property
    def revision(self) -> str:
        return "~".join((self.source_revision, self.proposal_revision, self.former_answer_revision))

    @property
    def may_tick_from_head(self) -> bool:
        return self.proposal is not None and not self.tick_reason and not self.done

    @property
    def may_cross_from_head(self) -> bool:
        return self.proposal is not None and not self.done


@dataclass(frozen=True)
class ReviewDecision:
    kind: Literal["accepted", "corrected", "refused", "left_out", "later"]
    value: str = ""
    origin: Literal["hand", "head"] = "hand"
    revision: str = ""
    shown: str = ""


@dataclass(frozen=True)
class ReviewState:
    staged: dict[str, ReviewDecision]
    shown_ids: tuple[str, ...]
    changed: tuple[tuple[str, str, str], ...]  # (name, shown before, shown now)


COUNTS = ("accepted", "corrected", "refused", "left_out", "later", "open", "need_own_look")


def decision_counts(rows: Sequence[ReviewRow], staged: Mapping[str, ReviewDecision]) -> dict[str, int]:
    counts = dict.fromkeys(COUNTS, 0)
    for row in rows:
        decision = staged.get(row.item_id)
        if decision:
            counts[decision.kind] += 1
        elif not row.done:
            counts["need_own_look" if row.tick_reason else "open"] += 1
    return counts


def apply_head(rows: Sequence[ReviewRow], shown_ids: Sequence[str], action: str,
               staged: Mapping[str, ReviewDecision] | None = None) -> dict[str, ReviewDecision]:
    """The head tick or cross on the rows that are on the screen; a choice made by hand always wins."""
    if action not in {"accept", "cross"}:
        raise ValueError("unknown head action")
    by_id = {row.item_id: row for row in rows}
    result = dict(staged or {})
    for item_id in shown_ids:
        row = by_id[item_id]
        if item_id in result and result[item_id].origin == "hand":
            continue
        if row.may_tick_from_head if action == "accept" else row.may_cross_from_head:
            result[item_id] = ReviewDecision("accepted" if action == "accept" else "refused", "", "head",
                                             row.revision, row.value[:SHOWN_KEPT])
    return result


def undo_head(staged: Mapping[str, ReviewDecision], shown_ids: Sequence[str]) -> dict[str, ReviewDecision]:
    return {item_id: d for item_id, d in staged.items() if item_id not in set(shown_ids) or d.origin != "head"}


def _carried(text: str) -> dict[str, ReviewDecision]:
    """The choices of the pages that are not on the screen."""
    if not text:
        return {}
    found = json.loads(text)
    if not isinstance(found, dict):
        raise ValueError("malformed choices")
    result = {}
    for item_id, entry in found.items():
        kind, value, origin, revision, shown = (str(part) for part in entry)
        if kind not in ("accepted", "corrected", "refused", "left_out", "later") or origin not in ("hand", "head"):
            raise ValueError("malformed choices")
        result[item_id] = ReviewDecision(kind, value, origin, revision, shown)
    return result


def carried_text(staged: Mapping[str, ReviewDecision], shown_ids: Sequence[str]) -> str:
    shown = set(shown_ids)
    rest = {k: [d.kind, d.value, d.origin, d.revision, d.shown] for k, d in staged.items() if k not in shown}
    return json.dumps(rest, ensure_ascii=False, separators=(",", ":")) if rest else ""


def _chosen(item_id: str, form: Mapping[str, str]) -> ReviewDecision | None:
    mark, choice = form.get("d:" + item_id, ""), form.get("v:" + item_id, "")
    text = form.get("t:" + item_id, "").strip()
    origin = "head" if mark and form.get("h:" + item_id) == mark else "hand"
    revision, shown = form.get("r:" + item_id, ""), form.get("w:" + item_id, "")
    if mark not in ("", "accept", "cross"):
        raise ValueError("unknown mark")
    if mark == "accept":
        return ReviewDecision("accepted", "", origin, revision, shown)
    if choice or text:  # behind the cross, or where nothing is proposed
        if choice == OUT:
            return ReviewDecision("left_out", "", "hand", revision, shown)
        if choice == LATER:
            return ReviewDecision("later", "", "hand", revision, shown)
        if text:
            return ReviewDecision("corrected", OWN + text, "hand", revision, shown)
        return ReviewDecision("corrected", choice, "hand", revision, shown)
    return ReviewDecision("refused", "", origin, revision, shown) if mark == "cross" else None


def read_form(form: Mapping[str, str], rows: Sequence[ReviewRow]) -> ReviewState:
    """What the admin chose, checked against the rows as they are now. A row that changed or is gone is listed and its
    choice is dropped; a forged request is refused."""
    by_id = {row.item_id: row for row in rows}
    shown = [key[2:] for key in form if key.startswith("r:")]
    staged = _carried(form.get("staged", ""))
    for item_id in shown:
        staged.pop(item_id, None)
        decision = _chosen(item_id, form)
        if decision:
            staged[item_id] = decision
    changed = []
    for item_id in dict.fromkeys((*shown, *staged)):
        row = by_id.get(item_id)
        decision = staged.get(item_id)
        revision = decision.revision if decision else form.get("r:" + item_id, "")
        if row is None or row.revision != revision:
            before = decision.shown if decision else form.get("w:" + item_id, "")
            changed.append((row.name if row else item_id, before, row.done or row.value if row else ""))
            staged.pop(item_id, None)
            continue
        if decision:
            check(row, decision)
    return ReviewState(staged, tuple(i for i in shown if i in by_id), tuple(changed))


def check(row: ReviewRow, decision: ReviewDecision) -> None:
    if decision.kind == "accepted" and row.proposal is None:
        raise ValueError("nothing is proposed for this row")
    if decision.origin == "head":
        if decision.kind == "accepted" and not row.may_tick_from_head:
            raise ValueError("row needs its own look")
        if decision.kind not in ("accepted", "refused") or decision.kind == "refused" and not row.may_cross_from_head:
            raise ValueError("the head cannot choose this")
    if decision.kind == "corrected":
        if decision.value.startswith(OWN):
            if not row.text_label:
                raise ValueError("no own text for this row")
        elif decision.value not in {cid for cid, _label in row.choices}:
            raise ValueError("unknown choice")
    if decision.kind == "left_out" and not row.unused or decision.kind == "later" and not row.later:
        raise ValueError("not offered for this row")
