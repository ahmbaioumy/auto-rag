"""WO-G3-KNOW S4: knowledge resolver (SC 10.3 step 0, A4 steps 1-8, C4 scope-aware expiry, C5 admin items).

`resolve()` reads only from a pinned store generation (a `Reader`) and returns one `Resolution`. A refusal names a message id
(MSG-KNW-01..05); `render_message()` fills that message from strings.en.yaml. Nothing here is a hard-coded word: the authority
order comes from `knowledge.authority_order`.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from typing import Protocol, Sequence

from autorag.engine import knowledge_model as km
from autorag.engine.config import ConfigService, get_message

STATUS_RESOLVED = "resolved"
STATUS_UNKNOWN = "unknown"
STATUS_EXPIRED = "expired_or_not_yet_effective"
STATUS_REFUSED = "refused"
REASON_UNTRACEABLE = "untraceable"
REASON_NEEDS_CONFIRMATION = "needs_confirmation"
REASON_CONFLICT = "conflict"

VALIDITY_EXPIRED = "expired"
VALIDITY_NOT_YET = "not_yet_effective"

MSG_UNKNOWN = "MSG-KNW-01"
MSG_EXPIRED = "MSG-KNW-02"
MSG_UNTRACEABLE = "MSG-KNW-03"
MSG_NEEDS_CONFIRMATION = "MSG-KNW-04"
MSG_CONFLICT = "MSG-KNW-05"

_VALIDITY_RANGE = "MSG-KNW-02-RANGE"
_VALIDITY_OPEN = "MSG-KNW-02-OPEN"
_VALIDITY_UNTIL = "MSG-KNW-02-UNTIL"
_DRAFT = "model_draft"
_NOT_USABLE_TRUST = "not_usable"


class _ItemReader(Protocol):
    def read_items(self) -> list[km.KnowledgeItem]: ...


@dataclass(frozen=True)
class ResolveSettings:
    authority_order: tuple[str, ...]

    @classmethod
    def from_config(cls, service: ConfigService | None = None) -> "ResolveSettings":
        cfg = (service or ConfigService()).load()
        return cls(authority_order=tuple(str(x) for x in cfg.get("knowledge.authority_order")))

    def rank(self, authority: str) -> int:
        return self.authority_order.index(authority)


@dataclass(frozen=True)
class Side:
    item_id: str
    source: km.ItemSource | None
    effective_from: _dt.date | None
    effective_to: _dt.date | None
    authority: str


@dataclass(frozen=True)
class Resolution:
    status: str
    subject: str
    as_of: _dt.date
    message_id: str | None = None
    reason: str | None = None
    winner_ids: tuple[str, ...] = ()
    ignored_ids: tuple[str, ...] = ()
    admin_conflict_ids: tuple[str, ...] = ()
    same_content: bool = False
    sides: tuple[Side, ...] = ()
    validity: str | None = None
    deciding_date: _dt.date | None = None
    deciding_from: _dt.date | None = None
    deciding_to: _dt.date | None = None

    @property
    def also_ids(self) -> tuple[str, ...]:
        return self.winner_ids[1:]


def _side(item: km.KnowledgeItem) -> Side:
    return Side(item.item_id, item.source, item.effective_from, item.effective_to, item.authority)


def _covers_scope(item: km.KnowledgeItem, scope: dict[str, str]) -> bool:
    return all(scope.get(k) == v for k, v in item.scope.items())


def _scope_key(item: km.KnowledgeItem) -> tuple[tuple[str, str], ...]:
    return tuple(sorted(item.scope.items()))


def _not_yet(item: km.KnowledgeItem, day: _dt.date) -> bool:
    return item.effective_from is not None and day < item.effective_from


def _refuse(status: str, message_id: str, subject: str, day: _dt.date, admin_ids: tuple[str, ...], **more: object) -> Resolution:
    return Resolution(status=status, subject=subject, as_of=day, message_id=message_id, admin_conflict_ids=admin_ids, **more)  # type: ignore[arg-type]


def _no(reason: str, message_id: str, subject: str, day: _dt.date, admin_ids: tuple[str, ...], **more: object) -> Resolution:
    return _refuse(STATUS_REFUSED, message_id, subject, day, admin_ids, reason=reason, **more)


def _expired(scope_items: Sequence[km.KnowledgeItem], subject: str, day: _dt.date, admin_ids: tuple[str, ...]) -> Resolution:
    """C4: only items that cover the asked scope decide whether the answer is expired or not yet effective."""
    waiting = sorted((i for i in scope_items if _not_yet(i, day)), key=lambda i: (i.effective_from, i.item_id))  # type: ignore[type-var, return-value]
    if waiting:
        deciding, validity, when = waiting[0], VALIDITY_NOT_YET, waiting[0].effective_from
    else:
        ended = sorted(scope_items, key=lambda i: (i.effective_to or _dt.date.max, i.item_id))
        deciding, validity, when = ended[-1], VALIDITY_EXPIRED, ended[-1].effective_to
    return _refuse(
        STATUS_EXPIRED, MSG_EXPIRED, subject, day, admin_ids, validity=validity, deciding_date=when,
        deciding_from=deciding.effective_from, deciding_to=deciding.effective_to,
    )


def resolve(subject: str, scope: dict[str, str], as_of: _dt.date, store_reader: _ItemReader, settings: ResolveSettings) -> Resolution:
    stored = [i for i in store_reader.read_items() if i.subject == subject]
    admin_ids = tuple(sorted(i.item_id for i in stored if i.admin_conflict))
    pool = [i for i in stored if not i.admin_conflict and i.usable and i.trust_level != _NOT_USABLE_TRUST]
    scope_items = [i for i in pool if _covers_scope(i, scope)]
    possible = [i for i in scope_items if i.covers_date(as_of)]
    if not possible:
        if scope_items:
            return _expired(scope_items, subject, as_of, admin_ids)
        return _refuse(STATUS_UNKNOWN, MSG_UNKNOWN, subject, as_of, admin_ids)
    traceable = [i for i in possible if i.traceable]
    if not traceable:
        return _no(REASON_UNTRACEABLE, MSG_UNTRACEABLE, subject, as_of, admin_ids)
    best = min(settings.rank(i.authority) for i in traceable)
    if any(not i.traceable and settings.rank(i.authority) <= best for i in possible):
        return _no(REASON_UNTRACEABLE, MSG_UNTRACEABLE, subject, as_of, admin_ids)
    top = [i for i in traceable if settings.rank(i.authority) == best]
    if top[0].authority == _DRAFT:
        return _no(REASON_NEEDS_CONFIRMATION, MSG_NEEDS_CONFIRMATION, subject, as_of, admin_ids)
    maximal = [i for i in top if not any(set(j.scope.items()) > set(i.scope.items()) for j in top if j is not i)]
    if len({_scope_key(i) for i in maximal}) > 1 or len({km.definition_sha256(i) for i in maximal}) > 1:
        sides = tuple(sorted((_side(i) for i in maximal), key=lambda s: s.item_id))
        return _no(REASON_CONFLICT, MSG_CONFLICT, subject, as_of, admin_ids, sides=sides)
    ignored = tuple(sorted(i.item_id for i in possible if not i.traceable and settings.rank(i.authority) > best))
    winners = tuple(sorted(i.item_id for i in maximal))
    return Resolution(
        status=STATUS_RESOLVED, subject=subject, as_of=as_of, winner_ids=winners, ignored_ids=ignored,
        admin_conflict_ids=admin_ids, same_content=len(winners) > 1,
    )


ITEM_CURRENT = "current"
ITEM_ADMIN_CONFLICT = "admin_conflict"
ITEM_NOT_USABLE = "not_usable"
ITEM_EXPIRED = "expired"
ITEM_NOT_YET = "not_yet_effective"
ITEM_UNTRACEABLE = "untraceable"
ITEM_CONFLICT = "conflict"
ITEM_DRAFT = "needs_confirmation"
ITEM_BLOCKED = "blocked"
ITEM_OUTRANKED = "outranked"
ITEM_STATUSES: tuple[str, ...] = (
    ITEM_CURRENT, ITEM_ADMIN_CONFLICT, ITEM_NOT_USABLE, ITEM_EXPIRED, ITEM_NOT_YET, ITEM_UNTRACEABLE, ITEM_CONFLICT, ITEM_DRAFT,
    ITEM_BLOCKED, ITEM_OUTRANKED,
)


class _Fixed:
    def __init__(self, items: Sequence[km.KnowledgeItem]) -> None:
        self._items = list(items)

    def read_items(self) -> list[km.KnowledgeItem]:
        return list(self._items)


def _item_status(
    item: km.KnowledgeItem, same_subject: Sequence[km.KnowledgeItem], day: _dt.date, settings: ResolveSettings, merged: frozenset[str],
) -> str:
    if item.admin_conflict:
        return ITEM_ADMIN_CONFLICT
    if not item.usable or item.trust_level == _NOT_USABLE_TRUST:
        return ITEM_NOT_USABLE
    if not item.covers_date(day):
        return ITEM_NOT_YET if _not_yet(item, day) else ITEM_EXPIRED
    if not item.traceable:
        return ITEM_UNTRACEABLE
    if item.item_id in merged:
        return ITEM_CONFLICT
    out = resolve(item.subject, item.scope, day, _Fixed(same_subject), settings)
    if item.item_id in out.winner_ids:
        return ITEM_CURRENT
    if out.reason == REASON_CONFLICT and item.item_id in {s.item_id for s in out.sides}:
        return ITEM_CONFLICT
    if out.reason == REASON_NEEDS_CONFIRMATION and item.authority == _DRAFT:
        return ITEM_DRAFT
    if out.reason == REASON_UNTRACEABLE:
        return ITEM_BLOCKED
    return ITEM_OUTRANKED


def _scopes_compatible(a: km.KnowledgeItem, b: km.KnowledgeItem) -> bool:
    return all(b.scope.get(k, v) == v for k, v in a.scope.items())


def _overlap_day(a: km.KnowledgeItem, b: km.KnowledgeItem, day: _dt.date) -> _dt.date | None:
    """A date on which both items are in effect: the report date when it is inside the overlap, otherwise the day the later one starts
    (or the last day before the earlier one ends); None when the two date ranges never overlap."""
    start = max((d for d in (a.effective_from, b.effective_from) if d is not None), default=None)
    end = min((d for d in (a.effective_to, b.effective_to) if d is not None), default=None)
    if start is not None and end is not None and start >= end:
        return None
    if a.covers_date(day) and b.covers_date(day):
        return day
    return start if start is not None else end - _dt.timedelta(days=1)  # type: ignore[operator]


def _merged_scope_conflicts(same_subject: Sequence[km.KnowledgeItem], day: _dt.date, settings: ResolveSettings) -> set[str]:
    """Items whose scopes can apply together (no key with two values) and whose dates overlap are also resolved at the merged scope
    on an overlap date; when that is a conflict naming both items, both are in the returned set."""
    live = [i for i in same_subject if not i.admin_conflict and i.usable and i.trust_level != _NOT_USABLE_TRUST and i.traceable]
    found: set[str] = set()
    for n, a in enumerate(live):
        for b in live[n + 1:]:
            if a.scope == b.scope or not _scopes_compatible(a, b):
                continue
            when = _overlap_day(a, b, day)
            if when is None:
                continue
            out = resolve(a.subject, {**a.scope, **b.scope}, when, _Fixed(same_subject), settings)
            if out.reason == REASON_CONFLICT and {a.item_id, b.item_id} <= {s.item_id for s in out.sides}:
                found.update((a.item_id, b.item_id))
    return found


def item_statuses(items: Sequence[km.KnowledgeItem], as_of: _dt.date, settings: ResolveSettings) -> list[str]:
    """One status per item, in the same order, decided by the same `resolve()` rules: `current` only for an item resolve() would pick,
    and never for an item that conflicts with another at a scope both can apply to."""
    by_subject: dict[str, list[km.KnowledgeItem]] = {}
    for item in items:
        by_subject.setdefault(item.subject, []).append(item)
    merged = {subject: frozenset(_merged_scope_conflicts(group, as_of, settings)) for subject, group in by_subject.items()}
    return [_item_status(i, by_subject[i.subject], as_of, settings, merged[i.subject]) for i in items]


def _validity_words(out: Resolution) -> str:
    start, end = out.deciding_from, out.deciding_to
    if start is None and end is not None:
        return get_message(_VALIDITY_UNTIL, end=end.isoformat())
    if start is not None and end is not None:
        return get_message(_VALIDITY_RANGE, start=start.isoformat(), end=end.isoformat())
    return get_message(_VALIDITY_OPEN, start=start.isoformat() if start else "")


def _side_label(side: Side) -> str:
    return side.source.locator if side.source is not None else side.item_id


def render_message(out: Resolution) -> str:
    """The plain-words message for a refusal; an answered question has none (empty text)."""
    if out.message_id is None:
        return ""
    if out.message_id == MSG_EXPIRED:
        return get_message(MSG_EXPIRED, subject=out.subject, date=out.as_of.isoformat(), validity=_validity_words(out))
    if out.message_id == MSG_CONFLICT:
        labels = [_side_label(s) for s in out.sides]
        return get_message(MSG_CONFLICT, subject=out.subject, source_a=labels[0], source_b=labels[1])
    return get_message(out.message_id, subject=out.subject)
