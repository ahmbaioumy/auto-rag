"""Which columns the AI has to read, and which are taken over from a column already read.

The same name alone proves nothing: type, comment and how the values look over all rows must agree too (a column that
jumps in size, gets new codes, is written another way or at other hours is read again and shown to the admin). What
cannot be seen in any row: a code that stays but means something else, or a unit changed without a change in the numbers."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from autorag.engine.build_contract import Claim, StringListValue
from autorag.engine.group_candidates import parse_period
from autorag.engine.source_package import Envelope

SHOWN = ("size", "format", "written", "hours", "empty")  # differences the admin is asked about


@dataclass
class Take:
    read: frozenset[str] = frozenset()  # column ids the AI reads
    table_level: bool = True
    table_from: str | None = None  # the table whose statements about the whole table are taken
    taken: dict[str, str] = field(default_factory=dict)  # column id -> the read column it takes from
    differs: dict[str, str] = field(default_factory=dict)  # column id -> why it was read again


def difference(before, old, after, new, ratio: float, empty_gap: float) -> str | None:
    """None when `after` is demonstrably the same column as `before`."""
    numbers = ("int", "decimal", "float64")
    # numbers written as text in some months are the same column, when every value there reads as a number
    written_as_text = ({before.type.kind, after.type.kind} - {"text"} <= set(numbers) and before.type.kind != after.type.kind
                       and "text" in (before.type.kind, after.type.kind) and old is not None and new is not None
                       and old.typical is not None and new.typical is not None)
    if before.type.kind != after.type.kind and not written_as_text:
        return "type"
    if before.comment != after.comment or before.privacy != after.privacy:
        return "comment"
    if after.privacy != "public":
        return None
    if old is None or new is None:
        return "unknown"
    if abs(old.empty - new.empty) > empty_gap:
        return "empty"
    if (old.typical is None) != (new.typical is None):
        return "written"
    if old.typical is not None:
        if (old.negative != new.negative) or (old.fractions != new.fractions):
            return "format"
        if old.typical and new.typical and not 1 / ratio <= new.typical / old.typical <= ratio:
            return "size"
    if old.hour is not None and new.hour is not None and abs(old.hour - new.hour) >= 1:
        return "hours"
    if old.codes is not None:
        return None if new.codes is not None and new.codes <= old.codes else "codes"
    if old.shapes is not None and (new.shapes is None or not new.shapes <= old.shapes):
        return "written"
    return None


def _order(package: Envelope) -> tuple:
    name = package.payload.table.name
    return (parse_period(name).value or "", name, package.resource_id)


def plan(tables: Mapping[str, Envelope], facts: Any, settings: Mapping[str, Any]) -> dict[str, Take]:
    rows, few, ratio = int(settings["profile_rows"]), int(settings["profile_values"]), float(settings["reread_ratio"])
    empty_gap = float(settings["reread_empty_share"])
    read: dict[str, list[tuple]] = {}  # column name -> (column, profile, family) as read
    families: dict[str, tuple[str, set[str]]] = {}
    result: dict[str, Take] = {}
    for package in sorted(tables.values(), key=_order):
        table_id, name = package.resource_id, package.payload.table.name
        token = parse_period(name).token
        family = (name.replace(token, "") if token else name).casefold()
        take, wanted = Take(), []
        columns = sorted(package.payload.columns, key=lambda c: c.ordinal)
        for column in columns:
            profile = facts.profile(table_id, column.resource.id, rows, few) if column.privacy == "public" else None
            before = read.get(column.resource.name.casefold(), [])
            reasons = []
            for reference, old, of in before:
                why = difference(reference, old, column, profile, ratio, empty_gap)
                if why is None:
                    take.taken[column.resource.id] = reference.resource.id
                    break
                if of == family:  # a difference to show is one between tables of the same list
                    reasons.append(why)
            else:
                wanted.append(column.resource.id)
                read.setdefault(column.resource.name.casefold(), []).append((column, profile, family))
                if reasons:
                    take.differs[column.resource.id] = reasons[-1]
        take.read = frozenset(wanted)
        if family in families:  # the same list in another month or database: what one row is was asked once
            take.table_level, take.table_from = False, families[family][0]
        else:
            families[family] = (table_id, set())
        result[table_id] = take
    return result


def read_again(take: Take, claims: list[Claim], retried: dict[str, str]) -> None:
    """Nothing can be taken from a reading that failed: the next table that would take it reads it itself (once; what
    then fails too stays unknown). `retried`: column that failed -> the column that was read instead."""
    have = {claim.subject_ids[0] for claim in claims}
    for column_id, source in list(take.taken.items()):
        other = retried.get(source)
        if source in have:
            continue
        if other is None:
            retried[source] = column_id
            del take.taken[column_id]
            take.read |= {column_id}
        elif other in have:
            take.taken[column_id] = other
    if take.table_from and take.table_from not in have and take.table_from not in retried:
        retried[take.table_from] = ""
        take.table_level, take.table_from = True, None


def taken_claims(run_id: str, table_id: str, take: Take, claims: list[Claim],
                 tables: Mapping[str, Envelope]) -> list[Claim]:
    """The statements about what was not read again, marked as taken over (`check_ids`)."""
    by_subject: dict[str, list[Claim]] = {}
    for claim in claims:
        by_subject.setdefault(claim.subject_ids[0], []).append(claim)

    def copy(claim: Claim, subject: str, value=None) -> Claim:
        update = {"id": f"{run_id}:taken:{subject}:{claim.field}", "subject_ids": (subject,),
                  "check_ids": ("taken_over", claim.subject_ids[0])}
        if value is not None:
            update["value"] = value
        return claim.model_copy(update=update)

    made = [copy(claim, column_id) for column_id, source in take.taken.items() for claim in by_subject.get(source, ())]
    if take.table_from:
        names = {c.resource.id: c.resource.name for c in tables[take.table_from].payload.columns}
        mine = {c.resource.name: c.resource.id for c in tables[table_id].payload.columns}
        for claim in by_subject.get(take.table_from, ()):
            value = None
            if claim.field == "identity" and claim.value is not None:
                found = tuple(mine.get(names.get(i, "")) for i in claim.value.value)
                if not all(found):
                    continue
                value = StringListValue(kind="string_list", value=found)
            made.append(copy(claim, table_id, value))
    return made
