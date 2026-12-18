"""WO-G3-KNOW S4: knowledge resolver (SC 10.3 step 0, A4 steps 1-8, C4 scope-aware expiry, C5 admin items).

`resolve()` reads only from a pinned store generation (a `Reader`) and returns one `Resolution`. A refusal names a message id
(MSG-KNW-01..05); `render_message()` fills that message from strings.en.yaml. Nothing here is a hard-coded word: the authority
order comes from `knowledge.authority_order`.
"""

from __future__ import annotations

import datetime as _dt
import uuid
from dataclasses import dataclass, field
from typing import Collection, Protocol, Sequence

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
_MSG_COULD_NOT_ANSWER = "MSG-KNW-54"

_VALIDITY_RANGE = "MSG-KNW-02-RANGE"
_VALIDITY_OPEN = "MSG-KNW-02-OPEN"
_VALIDITY_UNTIL = "MSG-KNW-02-UNTIL"
_DRAFT = "model_draft"
_NOT_USABLE_TRUST = "not_usable"
MSG_CONFLICT_DEFINITION = "MSG-KNW-05-DEF"
_DEFINITION_SEPARATOR = " "
_SOURCE_SEPARATOR = ", "
_DEFINITION_JOIN = "\n  "  # raw line breaks only separate lines (values with one are quoted), so this keeps the text reversible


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
    definition: str
    definition_id: str
    item: km.KnowledgeItem = field(repr=False)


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
    return Side(
        item.item_id, item.source, item.effective_from, item.effective_to, item.authority, km.render_definition(item), km.definition_id(item), item,
    )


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


@km.owner_boundary(km.KnowledgeRefusedError, _MSG_COULD_NOT_ANSWER)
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
    item: km.KnowledgeItem, same_subject: Sequence[km.KnowledgeItem], day: _dt.date, settings: ResolveSettings, merged: dict[str, str],
) -> str:
    if item.admin_conflict:
        return ITEM_ADMIN_CONFLICT
    if not item.usable or item.trust_level == _NOT_USABLE_TRUST:
        return ITEM_NOT_USABLE
    if not item.covers_date(day):
        return ITEM_NOT_YET if _not_yet(item, day) else ITEM_EXPIRED
    if not item.traceable:
        return ITEM_UNTRACEABLE
    # A compatible merged scope can be refused even when this item wins alone;
    # surface that conflict/blocking warning before assigning its own-scope winner label.
    if item.item_id in merged:
        return merged[item.item_id]
    out = resolve(item.subject, item.scope, day, _Fixed(same_subject), settings)
    if item.item_id in out.winner_ids:
        return ITEM_CURRENT
    if out.reason == REASON_CONFLICT and item.item_id in {s.item_id for s in out.sides}:
        return ITEM_CONFLICT
    if out.reason == REASON_NEEDS_CONFIRMATION and item.authority == _DRAFT:
        return ITEM_DRAFT
    if out.reason in (REASON_UNTRACEABLE, REASON_NEEDS_CONFIRMATION):
        return ITEM_BLOCKED
    if out.reason == REASON_CONFLICT:
        return ITEM_BLOCKED
    return ITEM_OUTRANKED


def _scopes_compatible(a: km.KnowledgeItem, b: km.KnowledgeItem) -> bool:
    return all(b.scope.get(k, v) == v for k, v in a.scope.items())


def _overlap_day(a: km.KnowledgeItem, b: km.KnowledgeItem, day: _dt.date) -> _dt.date | None:
    """Return the report date only when both items are in effect on that date."""
    return day if a.covers_date(day) and b.covers_date(day) else None


def _merged_scope_statuses(same_subject: Sequence[km.KnowledgeItem], day: _dt.date, settings: ResolveSettings) -> dict[str, str]:
    """Set report-date statuses for compatible pairs whose merged scope refuses or conflicts."""
    live = [i for i in same_subject if not i.admin_conflict and i.usable and i.trust_level != _NOT_USABLE_TRUST]
    found: dict[str, str] = {}
    precedence = (ITEM_DRAFT, ITEM_BLOCKED, ITEM_CONFLICT)
    for n, a in enumerate(live):
        for b in live[n + 1:]:
            if a.scope == b.scope or not _scopes_compatible(a, b):
                continue
            when = _overlap_day(a, b, day)
            if when is None:
                continue
            out = resolve(a.subject, {**a.scope, **b.scope}, when, _Fixed(same_subject), settings)
            sides = {s.item_id for s in out.sides}
            if out.reason == REASON_CONFLICT and {a.item_id, b.item_id} <= sides:
                found.update({a.item_id: ITEM_CONFLICT, b.item_id: ITEM_CONFLICT})
            elif out.reason in (REASON_UNTRACEABLE, REASON_NEEDS_CONFIRMATION):
                for item in (a, b):
                    if item.traceable:
                        status = ITEM_DRAFT if item.authority == _DRAFT and out.reason == REASON_NEEDS_CONFIRMATION else ITEM_BLOCKED
                        previous = found.get(item.item_id)
                        if previous is None or precedence.index(status) > precedence.index(previous):
                            found[item.item_id] = status
    return found


def item_statuses(items: Sequence[km.KnowledgeItem], as_of: _dt.date, settings: ResolveSettings) -> list[str]:
    """Return one status per item: merged-scope refusals can mark own-scope winners conflict/blocked; otherwise resolver winners are current."""
    by_subject: dict[str, list[km.KnowledgeItem]] = {}
    for item in items:
        by_subject.setdefault(item.subject, []).append(item)
    merged = {subject: _merged_scope_statuses(group, as_of, settings) for subject, group in by_subject.items()}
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


def _definitions_words(sides: Sequence[Side], hidden_names: Collection[str], generated_ids: dict[str, str], forbidden_text: str) -> str:
    """One sentence per DISTINCT definition among ALL clashing sides (identical definitions are grouped, listing every source), each
    with its short ID. The definition text is redacted on its raw values before it is encoded (`km.render_definition`)."""
    groups: dict[str, list[Side]] = {}
    for side in sides:
        groups.setdefault(side.definition, []).append(side)
    words: list[str] = []
    for group in groups.values():
        sources = _SOURCE_SEPARATOR.join(_side_label(s) for s in group)
        definition = km.render_definition(group[0].item, hidden_names).replace("\n", _DEFINITION_JOIN)
        marker = f"__S5A_DEFINITION_ID_{uuid.uuid4().hex}__"
        while marker in sources or marker in definition or marker in forbidden_text:
            marker = f"__S5A_DEFINITION_ID_{uuid.uuid4().hex}__"
        generated_ids[marker] = group[0].definition_id
        words.append(get_message(MSG_CONFLICT_DEFINITION, sources=sources, definition=definition, definition_id=marker))
    return _DEFINITION_SEPARATOR.join(words)


def _redact_then_insert_ids(text: str, generated_ids: dict[str, str], hidden_names: Collection[str]) -> str:
    """Redact source-derived segments, then insert generated definition IDs unchanged."""
    output: list[str] = []
    cursor = 0
    while cursor < len(text):
        matches = [(text.find(marker, cursor), marker, identifier) for marker, identifier in generated_ids.items()]
        matches = [match for match in matches if match[0] >= 0]
        if not matches:
            output.append(km.redact_hidden(text[cursor:], hidden_names))
            break
        position, marker, identifier = min(matches, key=lambda match: match[0])
        output.append(km.redact_hidden(text[cursor:position], hidden_names))
        output.append(identifier)
        cursor = position + len(marker)
    return "".join(output)


@km.owner_boundary(km.KnowledgeRefusedError, _MSG_COULD_NOT_ANSWER)
def render_message(out: Resolution, *, hidden_names: Collection[str]) -> str:
    """The plain-words message for a refusal; an answered question has none (empty text). Every hidden name in it (subject, source
    labels) is redacted; `hidden_names` is required (an empty collection means none)."""
    if out.message_id is None:
        return ""
    if out.message_id == MSG_EXPIRED:
        text = get_message(MSG_EXPIRED, subject=out.subject, date=out.as_of.isoformat(), validity=_validity_words(out))
    elif out.message_id == MSG_CONFLICT:
        generated_ids: dict[str, str] = {}
        definitions = _definitions_words(out.sides, hidden_names, generated_ids, out.subject)
        text = get_message(MSG_CONFLICT, subject=out.subject, definitions=definitions)
        return _redact_then_insert_ids(text, generated_ids, hidden_names)
    else:
        text = get_message(out.message_id, subject=out.subject)
    return km.redact_hidden(text, hidden_names)
