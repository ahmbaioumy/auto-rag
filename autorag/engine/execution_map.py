"""May an approved topic group be used for numbers, and for which columns and periods.

Nothing here guesses a meaning. Every member, column, mapping, identity, correction, link and coverage is either decided, or
it is named as the thing that blocks exactly the columns and periods that depend on it. A period nobody proved is not
complete: a column a month does not have, a missing table and a half recorded month are never counted as zero.
"""
from __future__ import annotations

import datetime as dt
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from autorag.engine.build_contract import ExecutionMap
from autorag.engine.config import ConfigService
from autorag.engine.source_package import Decision

ALL = "*"  # a block or a coverage that holds for every column
NUMERIC = ("int", "decimal", "float64")


def text(service: ConfigService, key: str, **values: object) -> str:
    """One sentence for the user, from the settings file."""
    return str(service.engine_setting("topic_table", "texts")[key]).format(**values)


@dataclass(frozen=True)
class LookupColumn:
    id: str
    name: str
    kind: str
    meaning: str


@dataclass(frozen=True)
class LookupTarget:
    """One linked list of one database: its key and the columns that come in over the link."""

    source_id: str
    table_id: str
    key_column_id: str
    value_column_ids: tuple[str, ...]
    more_keys: tuple[str, ...] = ()  # in the order of the rule's `more_via`

    @property
    def keys(self) -> tuple[str, ...]:
        return (self.key_column_id, *self.more_keys)


@dataclass(frozen=True)
class AmountRule:
    """What the admin said a line is worth. The app works it out once, exactly; a price is never added up as an amount."""

    id: str  # of the column it makes
    name: str
    price_column_id: str
    quantity_column_id: str | None  # only for price times quantity
    discount_column_id: str | None
    mode: str  # piece | product | line
    decision: Decision

    @property
    def inputs(self) -> tuple[str, ...]:
        if self.mode != "product":
            return (self.price_column_id,)
        return tuple(c for c in (self.price_column_id, self.quantity_column_id, self.discount_column_id) if c)


@dataclass(frozen=True)
class LookupRule:
    """A many-to-one link the admin approved. `columns` come into the one table beside each row; no row is ever multiplied."""

    via_column_id: str
    columns: tuple[LookupColumn, ...]
    targets: tuple[LookupTarget, ...]
    decision: Decision
    unmatched: str = "block"  # block | keep_empty
    more_via: tuple[str, ...] = ()  # a key of several columns: the whole key matches or nothing does
    target: str = ""  # the list's name: what one key stands for (an order, a customer, a product)
    # over several databases, is an equal key the same thing? yes | no | open (nobody said: never counted across them)
    shared: str = "yes"

    @property
    def vias(self) -> tuple[str, ...]:
        return (self.via_column_id, *self.more_via)


@dataclass(frozen=True)
class ApprovedMap:
    map: ExecutionMap
    lookups: tuple[LookupRule, ...] = ()
    table_name: str = ""  # the name of the one table; "" = the group's name
    accepted_code_gaps: frozenset[str] = frozenset()  # columns where the admin said differing code sets are expected
    confirmed_far: frozenset[str] = frozenset()  # columns whose far-looking conversion the admin confirmed a second time
    private: frozenset[str] = frozenset()  # columns held as one-way codes: only counted, never a card
    amounts: tuple[AmountRule, ...] = ()
    # a list of states (one row per thing and date): the column id sets that may name the thing, the most surely confirmed first
    things: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class Block:
    column_id: str  # a canonical column id, or ALL
    start: dt.date | None  # None = every period
    end: dt.date | None  # the first day after
    code: str
    reason: str


@dataclass
class Readiness:
    """What is proven per column (half-open day intervals), what blocks, and from when a code meaning exists."""

    date_column_id: str
    columns: dict[str, str]  # column id -> name shown to the user
    proven: dict[str, list[tuple[dt.date, dt.date]]] = field(default_factory=dict)
    blocks: list[Block] = field(default_factory=list)
    code_values: dict[tuple[str, str], list[tuple[dt.date, dt.date]]] = field(default_factory=dict)

    def block(self, column_id: str, span: tuple[dt.date, dt.date] | None, code: str, reason: str) -> None:
        item = Block(column_id, span[0] if span else None, span[1] if span else None, code, reason)
        if item not in self.blocks:
            self.blocks.append(item)

    def usable(self, column_id: str) -> list[tuple[dt.date, dt.date]]:
        """The periods in which this column may be used."""
        found = merge(self.proven.get(column_id, []))
        for item in self.blocks:
            if item.column_id in (column_id, ALL):
                found = [] if item.start is None else subtract(found, (item.start, item.end))
        return found


@dataclass(frozen=True)
class PeriodCheck:
    state: str  # complete | partial | not_possible
    possible: tuple[tuple[dt.date, dt.date], ...]  # what can be answered, half-open
    reasons: tuple[str, ...]


def merge(spans: Iterable[tuple[dt.date, dt.date]]) -> list[tuple[dt.date, dt.date]]:
    out: list[tuple[dt.date, dt.date]] = []
    for start, end in sorted(spans):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def intersect(left: Sequence[tuple[dt.date, dt.date]], right: Sequence[tuple[dt.date, dt.date]]) -> list[tuple[dt.date, dt.date]]:
    return merge((max(a, c), min(b, d)) for a, b in left for c, d in right if max(a, c) < min(b, d))


def subtract(spans: Sequence[tuple[dt.date, dt.date]], cut: tuple[dt.date, dt.date]) -> list[tuple[dt.date, dt.date]]:
    out: list[tuple[dt.date, dt.date]] = []
    for start, end in spans:
        if start < min(end, cut[0]):
            out.append((start, min(end, cut[0])))
        if max(start, cut[1]) < end:
            out.append((max(start, cut[1]), end))
    return out


def _approved(decision: Decision) -> bool:
    return decision.state == "approved"


def _member_span(member) -> tuple[dt.date, dt.date] | None:
    if member.period_start is None:
        return None
    return member.period_start.date(), member.period_end.date()


def check_map(approved: ApprovedMap, layout: Mapping[str, set[str]], service: ConfigService | None = None) -> Readiness:
    """`layout`: what the copy holds, table id -> source column ids. Values are checked while the table is built."""
    service = service or ConfigService()
    execution, group = approved.map, approved.map.group
    names = {column.id: str(column.name) for column in group.columns}
    names.update({column.id: column.name for rule in approved.lookups for column in rule.columns})
    names.update({rule.id: rule.name for rule in approved.amounts})
    date_id = execution.period_binding.canonical_date_column_id
    out = Readiness(date_column_id=date_id, columns=names)

    def say(key: str, **values: object) -> str:
        return text(service, key, **values)

    def block(column_id: str, span, key: str, **values: object) -> None:
        out.block(column_id, span, key, say(key, **values))

    if not _approved(group.decision):
        block(ALL, None, "group_open", group=str(group.name))
    state = group.grain.row_kind in ("snapshot", "cumulative")  # read on one date only; thing and date are proven on the rows
    if group.grain.state != "approved" or not (state or group.grain.row_kind == "event"):
        block(ALL, None, "grain_open", group=str(group.name))
    # lines that nothing replaces or joins need no number: each one is counted once, as it is
    as_they_are = execution.delivery_policy.repeat_action == "keep_all" and group.correction.mode == "none"
    if not state and not as_they_are and (not _approved(group.identity.decision) or not group.identity.canonical_key_ids):
        block(ALL, None, "identity_open", group=str(group.name))
    if not _approved(group.correction.decision):
        block(ALL, None, "correction_open", group=str(group.name))
    if date_id not in names or not execution.period_binding.decision_id:
        block(ALL, None, "date_open", group=str(group.name))

    encodings = {item.canonical_column_id for item in execution.numeric_encodings}
    for column in group.columns:
        if not _approved(column.decision):
            block(column.id, None, "column_open", column=names[column.id])
        if column.type.kind == "decimal" and column.id not in encodings:
            block(column.id, None, "encoding_open", column=names[column.id])

    mappings: dict[tuple[str, str], list] = {}
    for mapping in group.mappings:
        mappings.setdefault((mapping.table_id, mapping.canonical_column_id), []).append(mapping)
    presence = {(item.table_id, item.canonical_column_id): item.state for item in group.presence}
    rules: dict[tuple[str, str], list] = {}
    for rule in execution.coverage_rules:
        rules.setdefault((rule.member_id, rule.column_id), []).append(rule)

    for member in group.members:
        if member.state == "excluded":
            continue
        span = _member_span(member)
        month = span[0].isoformat() if span else member.table_id
        if span is None:
            block(ALL, None, "member_period_open", table=member.table_id)
            continue
        if member.state != "approved" or not _approved(member.decision):
            block(ALL, span, "member_open", table=member.table_id, start=month)
            continue
        if member.table_id not in layout:
            block(ALL, span, "table_missing", table=member.table_id, start=month)
            continue
        for column in group.columns:
            state = presence.get((member.table_id, column.id), "pending")
            proven = out.proven.setdefault(column.id, [])
            values = {"column": names[column.id], "start": month, "table": member.table_id}
            if state == "absent":
                block(column.id, span, "column_absent", **values)
                continue
            if state != "present":
                block(column.id, span, "presence_open", **values)
                continue
            found = mappings.get((member.table_id, column.id), [])
            if not found or any(not _approved(m.decision) or m.unknown_code != "block" for m in found):
                block(column.id, span, "mapping_open", **values)
                continue
            if any(m.source_column_id not in layout[member.table_id] for m in found):
                block(column.id, span, "source_column_missing", **values)
                continue
            covered = rules.get((member.table_id, column.id), [])
            known = [r for r in covered if r.state in ("complete", "partial") and r.interval_start and r.decision_id]
            if not known:
                block(column.id, span, "coverage_open", **values)
                continue
            proven.extend((r.interval_start.date(), r.interval_end.date()) for r in known)
            for mapping in found:
                for pair in mapping.codes:
                    out.code_values.setdefault((column.id, pair.target.lexical), []).append(span)

    spans = [(m.table_id, _member_span(m)) for m in group.members if m.state != "excluded" and _member_span(m)]
    for number, (first_id, first) in enumerate(spans):  # a month beside its quarter is never added to it
        for second_id, second in spans[number + 1:]:
            if first != second and first[0] < second[1] and second[0] < first[1]:
                block(ALL, (max(first[0], second[0]), min(first[1], second[1])), "periods_overlap",
                      table=first_id, other=second_id)

    sources: dict[str, list[tuple[dt.date, dt.date]]] = {}
    for member in group.members:
        if member.state == "approved" and _member_span(member):
            sources.setdefault(member.source_id, []).append(_member_span(member))
    for rule in approved.lookups:
        targets = {target.source_id: target for target in rule.targets}
        for place, column in enumerate(rule.columns):
            out.proven[column.id] = list(out.proven.get(rule.via_column_id, []))
            for via in rule.more_via:
                out.proven[column.id] = intersect(out.proven[column.id], out.proven.get(via, []))
            for item in list(out.blocks):
                if item.column_id in rule.vias:
                    out.block(column.id, (item.start, item.end) if item.start else None, item.code, item.reason)
            if not _approved(rule.decision):
                block(column.id, None, "link_open", column=column.name)
                continue
            for source_id, spans in sources.items():
                target = targets.get(source_id)
                held = layout.get(target.table_id, set()) if target else set()
                if not target or any(k not in held for k in target.keys) or target.value_column_ids[place] not in held:
                    for span in spans:
                        block(column.id, span, "link_list_missing", column=column.name, start=span[0].isoformat())
    for rule in approved.amounts:  # proven where every part is, blocked where any part is
        out.proven[rule.id] = list(out.proven.get(rule.price_column_id, []))
        for part in rule.inputs:
            out.proven[rule.id] = intersect(out.proven[rule.id], out.proven.get(part, []))
        for item in list(out.blocks):
            if item.column_id in rule.inputs:
                out.block(rule.id, (item.start, item.end) if item.start else None, item.code, item.reason)
        if not _approved(rule.decision):
            block(rule.id, None, "column_open", column=rule.name)
    return out


def check_period(ready: Readiness, columns: Sequence[str], first: dt.date, after: dt.date,
                 values: Sequence[tuple[str, str]] = (), service: ConfigService | None = None) -> PeriodCheck:
    """May a question about `columns` over [first, after) be answered? `values`: code meanings the question asks for."""
    service = service or ConfigService()
    reasons: list[str] = []
    asked = [(first, after)]
    wanted = list(dict.fromkeys((ready.date_column_id, *columns, *(column for column, _value in values))))
    possible = asked
    for column in wanted:
        if column not in ready.columns:
            return PeriodCheck("not_possible", (), (text(service, "column_not_in_table", column=column),))
        usable = ready.usable(column)
        possible = intersect(possible, usable)
        hit = [item for item in ready.blocks
               if item.column_id in (column, ALL) and (item.start is None or (item.start < after and first < item.end))]
        # "not recorded from X" is said once for months in a row, not once for every month table
        ends = {item.end for item in hit if item.code == "column_absent"}
        reasons += [item.reason for item in hit if item.code != "column_absent" or item.start not in ends]
    for column, value in values:
        if (column, value) in ready.code_values:
            known = merge(ready.code_values[(column, value)])
            if intersect(asked, known) != asked:
                reasons.append(text(service, "code_not_defined", value=value, column=ready.columns[column]))
            possible = intersect(possible, known)
    if possible == asked:
        return PeriodCheck("complete", tuple(possible), ())
    missing = asked  # the parts no list covers are named one by one
    for span in merge(ready.proven.get(ready.date_column_id, [])):
        missing = subtract(missing, span)
    if not reasons and not missing:
        missing = asked
    reasons += [text(service, "period_not_recorded", start=a.isoformat(), end=(b - dt.timedelta(1)).isoformat())
                for a, b in missing]
    return PeriodCheck("partial" if possible else "not_possible", tuple(possible), tuple(dict.fromkeys(reasons)))


# ---- the readiness as it is published with the table ----------------------------------------------------------------------

def write_readiness(connection: sqlite3.Connection, ready: Readiness, group_id: str = "") -> None:
    """Kept group by group: writing one group leaves the others as they are."""
    for name, definition in (("topic_ready_columns", "column_id TEXT,name TEXT,is_date INTEGER"),
                             ("topic_coverage", "column_id TEXT,start TEXT,after TEXT"),
                             ("topic_blocks", "column_id TEXT,start TEXT,after TEXT,code TEXT,reason TEXT"),
                             ("topic_code_coverage", "column_id TEXT,value TEXT,start TEXT,after TEXT")):
        connection.execute(f"CREATE TABLE IF NOT EXISTS {name} ({definition},group_id TEXT)")
        connection.execute(f"DELETE FROM {name} WHERE group_id=?", (group_id,))
    connection.executemany("INSERT INTO topic_ready_columns VALUES(?,?,?,?)",
                           [(key, name, int(key == ready.date_column_id), group_id) for key, name in ready.columns.items()])
    connection.executemany("INSERT INTO topic_coverage VALUES(?,?,?,?)", [
        (column, a.isoformat(), b.isoformat(), group_id) for column, spans in ready.proven.items() for a, b in merge(spans)])
    connection.executemany("INSERT INTO topic_blocks VALUES(?,?,?,?,?,?)", [
        (b.column_id, b.start and b.start.isoformat(), b.end and b.end.isoformat(), b.code, b.reason, group_id)
        for b in ready.blocks])
    connection.executemany("INSERT INTO topic_code_coverage VALUES(?,?,?,?,?)", [
        (column, value, a.isoformat(), b.isoformat(), group_id) for (column, value), spans in ready.code_values.items()
        for a, b in merge(spans)])


def read_readiness(connection: sqlite3.Connection, group_id: str | None = None) -> Readiness:
    """The readiness of one group. Without `group_id` the file must hold one group only."""
    day = dt.date.fromisoformat
    if group_id is None:
        found = [g for g, in connection.execute("SELECT DISTINCT group_id FROM topic_ready_columns")]
        if len(found) > 1:
            raise ValueError("readiness_of_several_groups")
        group_id = found[0] if found else ""
    wanted = (group_id,)
    rows = connection.execute("SELECT column_id,name,is_date FROM topic_ready_columns WHERE group_id=?", wanted).fetchall()
    out = Readiness(date_column_id=next((key for key, _n, is_date in rows if is_date), ""),
                    columns={key: name for key, name, _d in rows})
    for column, start, after in connection.execute(
            "SELECT column_id,start,after FROM topic_coverage WHERE group_id=?", wanted):
        out.proven.setdefault(column, []).append((day(start), day(after)))
    for column, start, after, code, reason in connection.execute(
            "SELECT column_id,start,after,code,reason FROM topic_blocks WHERE group_id=?", wanted):
        out.blocks.append(Block(column, start and day(start), after and day(after), code, reason))
    for column, value, start, after in connection.execute(
            "SELECT column_id,value,start,after FROM topic_code_coverage WHERE group_id=?", wanted):
        out.code_values.setdefault((column, value), []).append((day(start), day(after)))
    return out
