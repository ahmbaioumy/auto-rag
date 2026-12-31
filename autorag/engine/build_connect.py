"""CONNECT: the same column over the members of a group. The app finds where something changes (name, type, unit,
codes, absence), the AI proposes what the change means, and nothing here is approved."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from statistics import median
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Protocol, Sequence

from autorag.engine.build_contract import ColumnReply, TextLinkReply, parse_reply, validate_work_items
from autorag.engine.build_prompts import schema
from autorag.engine.build_read import Statement, Work, _dump, checked_evidence, open_items
from autorag.engine.build_runner import Call
from autorag.engine.build_texts import dated_from, segments
from autorag.engine.build_periods import name_token
from autorag.engine.group_candidates import CandidateSettings, cryptic, detect_unit_jump
from autorag.engine.package_render import Item, Slice, _record, column_line, shown
from autorag.engine import generated_measures as gm
from autorag.engine.source_package import Envelope

_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class Facts(Protocol):
    """What the app counts itself, from the complete copy. None = not known."""
    def codes(self, table_id: str, column_id: str, limit: int) -> tuple[str, ...] | None: ...
    def numbers(self, table_id: str, column_id: str) -> tuple[float, ...]: ...
    def unique_share(self, table_id: str, column_id: str) -> float | None: ...
    def repeats(self, table_id: str, column_id: str, ignore: tuple[str, ...]) -> "Repeats | None": ...


@dataclass(frozen=True)
class Repeats:
    identical: int
    conflicting: int
    markers: tuple[tuple[str, str], ...] = ()  # (column id, value) found only on the later of two conflicting rows


class PackageFacts:
    """Only what the packages hold (samples); used while there is no complete copy."""

    def __init__(self, packages: Sequence[Envelope]):
        self.profiles = {(p.resource_id, profile.column_id): profile for p in packages if p.payload_kind == "TABLE"
                         for profile in p.payload.profiles}

    def codes(self, table_id, column_id, limit):
        profile = self.profiles.get((table_id, column_id))
        if profile is None or profile.distinct_count is None or profile.distinct_count > limit:
            return None
        return tuple(sorted({shown(value) for value in profile.examples}))

    def numbers(self, table_id, column_id):
        profile = self.profiles.get((table_id, column_id))
        return _numbers(tuple(shown(v) for v in profile.examples)) if profile else ()

    def unique_share(self, table_id, column_id):
        profile = self.profiles.get((table_id, column_id))
        if profile is None or profile.distinct_count is None or not profile.population_rows:
            return None
        return profile.distinct_count / profile.population_rows

    def repeats(self, table_id, column_id, ignore):
        return None


def _numbers(values: Sequence[str]) -> tuple[float, ...]:
    result = []
    for value in values:
        try:
            result.append(float(Decimal(value)))
        except (InvalidOperation, ValueError):
            return ()
    return tuple(result)


def _family(kind: str) -> str:
    if kind in ("int", "decimal", "float64", "bool"):
        return "number"
    return "date" if kind in ("date", "datetime", "time") else kind


@dataclass(frozen=True)
class Member:
    package: Envelope
    period: str | None
    held: str | None = None  # the days its rows hold, when its name does not prove the period (build_periods)

    @property
    def id(self) -> str:
        return self.package.resource_id

    @property
    def name(self) -> str:
        return self.package.payload.table.name


@dataclass(frozen=True)
class Change:
    kind: str  # rename | unit | codes | type | possible_rename
    before_table: str
    after_table: str
    before_column: str
    after_column: str
    before: str
    after: str
    factor: float | None = None  # unit: values from the later member times this give the earlier unit


@dataclass(frozen=True)
class Proposal:
    source_column_id: str
    relation: str
    meaning: str | None
    scale: str | None
    offset: str | None
    codes: tuple[tuple[str, str], ...]
    validation: str
    reason: str


@dataclass
class Canonical:
    id: str
    members: dict[str, Any] = field(default_factory=dict)  # table id -> column, in member order
    names: list[str] = field(default_factory=list)
    changes: list[Change] = field(default_factory=list)
    proposals: list[Proposal] = field(default_factory=list)
    private: bool = False
    codes: set[str] = field(default_factory=set)
    asked: set[tuple[str, str]] = field(default_factory=set)

    @property
    def name(self) -> str:
        return self.names[0]

    def last(self):
        table_id = next(reversed(self.members))
        return table_id, self.members[table_id]


@dataclass(frozen=True)
class ConnectedGroup:
    members: tuple[Member, ...]
    canonicals: tuple[Canonical, ...]
    # (canonical ids of the whole key, target table name, its column names), declared in the source
    links: tuple[tuple[tuple[str, ...], str, tuple[str, ...]], ...]
    identity: tuple[tuple[str, Repeats], ...]  # (canonical id, repeats counted by the app)
    side_tables: tuple[tuple[str, tuple[str, ...]], ...]  # (table name, ids) of lists that speak about these months
    text_links: tuple[dict, ...] = ()
    twins: int = 0  # lines equal in all but the record number, where no other column names an event
    equal: int = 0  # lines equal in every column, in lists whose database numbers no record
    doubtful: tuple[str, ...] = ()  # members that only resemble the others: each is asked before it counts

    @property
    def series(self) -> bool:
        """Lists of several periods: two names with a period, or rows of two different spans (the same list held twice
        over the same days is no series)."""
        return (sum(m.period is not None for m in self.members) >= 2
                or len({m.period or m.held for m in self.members} - {None}) >= 2)


def stated_meanings(code: str, text: str) -> str | None:
    """`B = business`, `B: business`, `B means business` in a comment or a passage."""
    match = re.search(rf"(?<![\w]){re.escape(code)}(?![\w])[\"']?\s*(?:=|:|\bmeans\b|\bstands for\b)\s*[\"']?([^,;.\"'\n]+)",
                      text)
    return match[1].strip() if match else None


def members_of(packages: Mapping[str, Envelope], ids: Sequence[str]) -> tuple[Member, ...]:
    found = [Member(packages[i], name_token(packages[i].payload.table.name)) for i in ids]
    return tuple(sorted(found, key=lambda m: (m.period is None, m.period or "", m.name, m.id)))


class _Connector:
    def __init__(self, work: Work, members: tuple[Member, ...], facts: Facts, claims: Mapping[str, Mapping[str, str]]):
        self.work, self.members, self.facts, self.claims = work, members, facts, claims
        self.by_id = {m.id: m for m in members}
        self.canonicals: list[Canonical] = []
        self.pending: list[tuple[str, Canonical | None, Any, tuple[Canonical, ...]]] = []
        self.calls = 0
        s = work.settings
        self.jump = CandidateSettings()
        self.max_codes = int(s["max_codes"])

    # ---- facts about one column
    def column_of(self, table_id: str, column_id: str):
        return next(c for c in self.by_id[table_id].package.payload.columns if c.resource.id == column_id)

    def is_key(self, table_id: str, column_id: str) -> bool:
        payload = self.by_id[table_id].package.payload
        return any(column_id in key.columns for key in payload.keys) or any(column_id in link.left_columns for link in payload.links)

    def codes_of(self, table_id: str, column) -> tuple[str, ...] | None:
        if column.privacy != "public" or column.type.kind != "text" or self.is_key(table_id, column.resource.id):
            return None
        return self.facts.codes(table_id, column.resource.id, self.max_codes)

    def described(self, table_id: str, column) -> str:
        profile = next((p for p in self.by_id[table_id].package.payload.profiles if p.column_id == column.resource.id), None)
        line = column_line(column, profile, int(self.work.settings["examples"]))
        codes = self.codes_of(table_id, column)
        if codes is not None:
            line += " | all values: " + "; ".join(json.dumps(v, ensure_ascii=False) for v in codes)
        meaning = self.claims.get(column.resource.id, {})
        if meaning:
            line += " | read as: " + "; ".join(f"{k} {json.dumps(v, ensure_ascii=False)}" for k, v in sorted(meaning.items()))
        return line

    def compatible(self, canonical: Canonical, table_id: str, column) -> bool:
        before_table, before = canonical.last()
        a, b = _family(before.type.kind), _family(column.type.kind)
        if a == b:
            return True
        if {a, b} == {"number", "text"}:
            text_side = (before_table, before) if a == "text" else (table_id, column)
            return bool(self.facts.numbers(text_side[0], text_side[1].resource.id))
        return {a, b} == {"date", "text"}

    # ---- walking the members
    def attach(self, canonical: Canonical, member: Member, column) -> list[Change]:
        found: list[Change] = []
        if canonical.members:
            before_table, before = canonical.last()
            args = (before_table, member.id, before.resource.id, column.resource.id)
            if column.resource.name.casefold() != before.resource.name.casefold() and column.resource.name not in canonical.names:
                found.append(Change("rename", *args, before.resource.name, column.resource.name))
            public = column.privacy == "public" and before.privacy == "public"
            if public and before.type.kind != column.type.kind and {before.type.kind, column.type.kind} != {"int", "decimal"}:
                found.append(Change("type", *args, before.type.kind, column.type.kind))
        codes = self.codes_of(member.id, column)
        if codes is not None:
            if canonical.codes and set(codes) - canonical.codes and member.period:
                before_table, before = canonical.last()
                found.append(Change("codes", before_table, member.id, before.resource.id, column.resource.id,
                                    ", ".join(sorted(canonical.codes)), ", ".join(codes)))
                canonical.codes = set(codes)
            else:
                canonical.codes |= set(codes)
        canonical.members[member.id] = column
        if column.resource.name not in canonical.names:
            canonical.names.append(column.resource.name)
        canonical.private = canonical.private or column.privacy != "public"
        canonical.changes += found
        return found

    def new(self, member: Member, column) -> Canonical:
        canonical = Canonical(f"canon:{column.resource.id}")
        self.canonicals.append(canonical)
        self.attach(canonical, member, column)
        return canonical

    def walk(self) -> None:
        gap = int(self.work.settings["rename_gap"])
        for number, member in enumerate(self.members):
            columns = sorted(member.package.payload.columns, key=lambda c: c.ordinal)
            present: set[str] = set()
            unmatched, changed = [], []
            for column in columns:
                name = column.resource.name.casefold()
                canonical = next((c for c in self.canonicals if c.id not in present
                                  and name in (n.casefold() for n in c.names)), None)
                if canonical is None:
                    unmatched.append(column)
                    continue
                present.add(canonical.id)
                before_table, before = canonical.last()
                for change in self.attach(canonical, member, column):
                    signature = (change.kind, column.type.kind)
                    if signature not in canonical.asked:  # the same kind of change is one comparison
                        canonical.asked.add(signature)
                        changed.append((before_table, before, column, canonical))
            recent = {m.id for m in self.members[max(0, number - gap):number]}
            renames = []
            for column in unmatched:
                candidates = tuple(c for c in self.canonicals if c.id not in present and recent & set(c.members)
                                   and self.compatible(c, member.id, column))[:int(self.work.settings["connect_variants"])]
                if candidates and column.privacy == "public":
                    renames.append((column, candidates))
                elif len(candidates) == 1 and number:
                    self.attach(candidates[0], member, column)  # a withheld column: names only, the admin is asked
                    present.add(candidates[0].id)
                else:
                    present.add(self.new(member, column).id)
            items = [(column, candidates, None) for column, candidates in renames]
            items += [(column, (canonical,), (before_table, before)) for before_table, before, column, canonical in changed]
            answers = self.compare(member, items)
            for column, candidates in renames:
                proposal, target = answers.get(column.resource.id, (None, None))
                chosen = next((c for c in candidates if c.id == target and c.id not in present), None)
                if chosen is None:
                    made = self.new(member, column)
                    present.add(made.id)
                    before_table, before = candidates[0].last()
                    competing = sum(candidates[0] in other for _column, other in renames)
                    # one column went and one came: asked whatever the AI says; several came: only those it left open
                    if len(candidates) == 1 and (competing == 1 or proposal is None):
                        candidates[0].changes.append(Change("possible_rename", before_table, member.id, before.resource.id,
                                                            column.resource.id, before.resource.name, column.resource.name))
                        if proposal is not None:
                            candidates[0].proposals.append(proposal)
                    continue
                present.add(chosen.id)
                self.attach(chosen, member, column)
                if proposal is not None:
                    chosen.proposals.append(proposal)
            for column, candidates, _before in items[len(renames):]:
                proposal, _target = answers.get(column.resource.id, (None, None))
                if proposal is not None:
                    candidates[0].proposals.append(proposal)

    def unit_size(self, columns) -> float | None:
        """The size of the unit the AI read for these (table, column) pairs, newest first; only listed units count."""
        sizes = {str(k).casefold(): float(v) for k, v in self.work.settings["unit_sizes"].items()}
        for _table, column in reversed(list(columns)):
            unit = self.claims.get(column.resource.id, {}).get("unit")
            if unit and unit.strip().casefold() in sizes:
                return sizes[unit.strip().casefold()]
        return None

    def numbers_of(self, columns) -> tuple[float, ...]:
        return tuple(v for t, c in columns if _family(c.type.kind) == "number"
                     for v in self.facts.numbers(t, c.resource.id))

    # ---- one column went, one came, and they are counted in another unit
    def join_by_unit(self) -> None:
        """Whatever the AI said: kept apart, the admin could confirm "the same thing" and no unit would be asked.
        So the app proposes the join itself; the join and the unit are both still asked."""
        order = [m.id for m in self.members]
        for canonical in tuple(self.canonicals):
            for change in tuple(canonical.changes):
                if change.kind != "possible_rename" or canonical not in self.canonicals:
                    continue
                other = next((c for c in self.canonicals if c is not canonical
                              and any(col.resource.id == change.after_column for col in c.members.values())), None)
                if other is None or canonical.private or other.private or set(canonical.members) & set(other.members):
                    continue
                left, right = self.unit_size(canonical.members.items()), self.unit_size(other.members.items())
                differ = left is not None and right is not None and left != right
                if not differ and not detect_unit_jump(self.numbers_of(canonical.members.items()),
                                                       self.numbers_of(other.members.items()), self.jump).flagged:
                    continue
                both = {**canonical.members, **other.members}
                canonical.members = {t: both[t] for t in order if t in both}
                canonical.names += [n for n in other.names if n not in canonical.names]
                canonical.changes = [replace(c, kind="rename") if c == change else c for c in canonical.changes] + other.changes
                canonical.proposals += other.proposals
                canonical.codes |= other.codes
                self.canonicals.remove(other)

    # ---- units
    def units(self) -> None:
        """A segment is a run of members with one column name; the values of the two sides of each boundary are
        compared as a whole. What the AI proposes as a factor is asked too when the values do not show it."""
        for canonical in self.canonicals:
            if canonical.private:
                continue
            segments: list[list[tuple[str, Any]]] = []
            for table_id, column in canonical.members.items():
                if _family(column.type.kind) != "number":
                    continue
                if not segments or segments[-1][-1][1].resource.name.casefold() != column.resource.name.casefold():
                    segments.append([])
                segments[-1].append((table_id, column))
            values = self.numbers_of
            changed: set[str] = set()
            for before, after in zip(segments, segments[1:]):
                flag = detect_unit_jump(values(before), values(after), self.jump)
                left, right = self.unit_size(before), self.unit_size(after)
                if left is not None and right is not None and left != right:  # the read units count before the sizes
                    changed.add(after[0][0])
                    typical = [f"{median(v):g}" if v else "?" for v in (values(before), values(after))]
                    canonical.changes.append(Change("unit", before[-1][0], after[0][0], before[-1][1].resource.id,
                                                    after[0][1].resource.id, *typical, right / left))
                elif flag.flagged:
                    changed.add(after[0][0])
                    canonical.changes.append(Change("unit", before[-1][0], after[0][0], before[-1][1].resource.id,
                                                    after[0][1].resource.id, f"{flag.left_median:g}",
                                                    f"{flag.right_median:g}", 1.0 / flag.factor))
            for segment in segments:  # the same name and suddenly another size
                for (left_table, left), (right_table, right) in zip(segment, segment[1:]):
                    flag = detect_unit_jump(values([(left_table, left)]), values([(right_table, right)]), self.jump)
                    if flag.flagged:
                        changed.add(right_table)
                        canonical.changes.append(Change("unit", left_table, right_table, left.resource.id,
                                                        right.resource.id, f"{flag.left_median:g}",
                                                        f"{flag.right_median:g}", 1.0 / flag.factor))
            order = list(canonical.members)
            for proposal in canonical.proposals:
                if proposal.scale in (None, "1") or float(proposal.scale) <= 0 or proposal.validation == "unsupported":
                    continue
                after_table = next((t for t, c in canonical.members.items() if c.resource.id == proposal.source_column_id), None)
                if after_table is None or after_table in changed or order.index(after_table) == 0:
                    continue
                before_table = order[order.index(after_table) - 1]
                changed.add(after_table)
                canonical.changes.append(Change("unit", before_table, after_table,
                                                canonical.members[before_table].resource.id, proposal.source_column_id,
                                                "not seen in the values", "as the AI reads it", float(proposal.scale)))

    # ---- what looks different although nothing explains it
    def looks(self, differs: Mapping[str, str]) -> None:
        """A column that was read again because its values look different, or a renamed one whose numbers jump by a
        factor that is no known unit: the admin is asked whether it still means the same."""
        ratio = float(self.work.settings["reread_ratio"])
        for canonical in self.canonicals:
            if canonical.private:
                continue
            explained = {c.after_table for c in canonical.changes if c.kind in ("unit", "codes", "type")}
            previous = None
            for table_id, column in canonical.members.items():
                why = differs.get(column.resource.id)
                if why is None and previous and previous[1].resource.name != column.resource.name:
                    old, new = self.numbers_of([previous]), self.numbers_of([(table_id, column)])
                    if old and new and median(old) > 0 and not 1 / ratio <= median(new) / median(old) <= ratio:
                        why = "size"
                if why and previous and table_id not in explained and not self.is_key(table_id, column.resource.id):
                    canonical.changes.append(Change("differs", previous[0], table_id, previous[1].resource.id,
                                                    column.resource.id, why, ""))
                    break
                previous = (table_id, column)

    # ---- the AI's comparison
    def compare(self, member: Member, items) -> dict[str, tuple[Proposal, str | None]]:
        result: dict[str, tuple[Proposal, str | None]] = {}
        size = int(self.work.settings["connect_items"])
        start = 0
        while start < len(items):
            count = min(size, len(items) - start)
            while True:
                part, detail = self.slice_for(member, items[start:start + count])
                if len(self.work.tokenizer(part.text)) <= int(self.work.settings["evidence_tokens"]):
                    break
                if count == 1:
                    self.work.stats.failed_units.append((f"CONNECT:{member.id}", "comparison_exceeds_size_limit"))
                    break
                count -= 1
            start += count
            self.ask(member, part, detail, result)
        return result

    def slice_for(self, member: Member, items) -> tuple[Slice, dict[str, tuple[str, tuple[str, ...]]]]:
        self.calls += 1
        subjects, evidence, lines, detail, entries = {}, {}, [], {}, []
        seen: dict[str, str] = {}

        def show(table_id: str, column, handle: str) -> None:
            if column.resource.id in seen:
                return
            seen[column.resource.id] = handle
            subjects[handle] = column.resource.id
            line = self.described(table_id, column)
            ref = f"E{len(evidence) + 1}"
            evidence[ref] = _record(self.by_id[table_id].package, column, line, False)
            where = self.by_id[table_id].period or self.by_id[table_id].name
            lines.append(f"{ref} {handle} ({where}): {line}")

        targets: dict[str, str] = {}
        for index, (column, candidates, _before) in enumerate(items, 1):
            item, source = f"I{index}", f"C{index}"
            show(member.id, column, source)
            names = []
            for canonical in candidates:
                if canonical.id not in targets:
                    targets[canonical.id] = f"K{len(targets) + 1}"
                    table_id, last = canonical.last()
                    if last.resource.id == column.resource.id:  # a change under the same name: show the member before it
                        table_id = list(canonical.members)[-2]
                        last = canonical.members[table_id]
                    show(table_id, last, targets[canonical.id])
                names.append(targets[canonical.id])
            detail[item] = (source, tuple(names))
            entries.append(Item(item, source, "compare"))
        lines.append("ITEMS:")
        lines += [f"{item} compare {source} with {' or '.join(names)}" for item, (source, names) in detail.items()]
        handle = f"S{self.calls}"
        ids = {short: canonical_id for canonical_id, short in targets.items()}
        return Slice(handle, "\n".join(lines), tuple(entries), {**subjects, **{f"id:{k}": v for k, v in ids.items()}},
                     evidence), detail

    def ask(self, member: Member, part: Slice, detail, result) -> None:
        handles = tuple(detail)
        ids = {key[3:]: value for key, value in part.subjects.items() if key.startswith("id:")}
        columns = {key: value for key, value in part.subjects.items() if not key.startswith("id:")}
        view = Slice(part.handle, part.text, part.items, columns, part.evidence)

        def cited(item, assertion, value) -> str:
            """A citation must belong to the source or to a candidate of this very item."""
            if value is None:
                return "unknown"
            allowed = {columns[h] for h in (detail[item.item][0], *detail[item.item][1]) if h in columns}
            records = [view.evidence.get(q.ref) for q in assertion.evidence]
            if not records or any(r is None or r.subject_id not in allowed for r in records):
                return "unsupported"
            states = [checked_evidence((q,), r.subject_id, "cited", "meaning", view)[0]
                      for q, r in zip(assertion.evidence, records)]
            return "unsupported" if "unsupported" in states else "unknown" if "unknown" in states else "supported"

        def make(open_handles):
            call = {"slice": part.handle, "items": open_handles, "evidence": tuple(part.evidence), "detail": detail}

            def validate(text):
                reply = parse_reply(ColumnReply, text)
                validate_work_items(reply, part.handle, open_handles)
                for item in reply.items:
                    source, targets = detail[item.item]
                    if item.source != source or (item.target is not None and item.target not in targets):
                        raise ValueError("source_or_target_outside_item")
                return reply
            return Call(open_items(part.text, open_handles), schema("connect_columns", call), validate)

        unit = f"CONNECT_COLUMNS:{member.package.package_id}:{part.handle}"
        data = self.work.unit(unit, "CONNECT_COLUMNS", "connect_columns", handles, make)
        for raw in data or ():
            for item in ColumnReply.model_validate_json(_dump(raw)).items:
                source = columns[detail[item.item][0]]
                meaning = item.meaning.value
                transform = item.transform.value
                states = [cited(item, item.meaning, meaning if meaning is None else str(meaning))]
                if transform is not None:
                    states.append(cited(item, item.transform, transform.scale))
                validation = "unsupported" if "unsupported" in states else "unknown" if "unknown" in states else "supported"
                said = " ".join(c.comment or "" for m in self.members for c in m.package.payload.columns
                                if c.resource.id in (columns.get(h) for h in (detail[item.item][0], *detail[item.item][1])))
                stated = tuple((c.source, c.target) for c in (transform.codes if transform else ())
                               if c.source == c.target or stated_meanings(c.source, said) == c.target)
                proposal = Proposal(source, item.relation, meaning if isinstance(meaning, str) else None,
                                    transform.scale if transform else None, transform.offset if transform else None,
                                    stated,
                                    validation, item.reason)
                target = ids.get(item.target) if item.target and validation != "unsupported" else None
                result[source] = (proposal, target)


def connect(work: Work, packages: Mapping[str, Envelope], group_ids: Sequence[str], facts: Facts,
            claims: Mapping[str, Mapping[str, str]], identity_claims: Mapping[str, tuple[str, ...]],
            differs: Mapping[str, str] | None = None) -> ConnectedGroup:
    """One group: every member is walked in the order of its period.

    `claims`: column id -> {field: supported text}; `identity_claims`: table id -> column ids the AI proposed."""
    members = members_of(packages, group_ids)
    walker = _Connector(work, members, facts, claims)
    walker.walk()
    walker.join_by_unit()
    walker.units()
    walker.looks(differs or {})
    canonicals = tuple(walker.canonicals)
    of_column = {column.resource.id: c for c in canonicals for column in c.members.values()}
    names = {p.resource_id: p.payload.table.name for p in packages.values()}

    owner = {column.resource.id: p.resource_id for p in packages.values() for column in p.payload.columns}
    column_names = {column.resource.id: column.resource.name for p in packages.values() for column in p.payload.columns}
    found = set()
    for member in members:
        for link in member.package.payload.links:
            # the whole key or nothing: one column of a key alone never gives a link
            if link.kind != "foreign_key" or any(left not in of_column for left in link.left_columns) \
                    or any(right not in owner for right in link.right_columns) \
                    or len({owner[right] for right in link.right_columns}) != 1:
                continue
            pairs = sorted((column_names[right], of_column[left].id)
                           for left, right in zip(link.left_columns, link.right_columns))
            found.add((tuple(via for _k, via in pairs), names[owner[link.right_columns[0]]], tuple(k for k, _v in pairs)))
    links = sorted(found)
    identity = _identity(work, walker, members, of_column, identity_claims, facts)
    return ConnectedGroup(members, canonicals, tuple(links), identity, _side_tables(packages, members, facts),
                          twins=0 if identity else _twins(members, facts),
                          equal=0 if identity else _equal(members, facts))


def _may_name(column, words) -> bool:
    """A record number is a text or a whole number called like one: never a time, a measure or a yes/no mark.
    `words` None: the names are not looked at."""
    kind = column.type.kind
    if kind in ("date", "datetime", "time", "float64", "decimal", "bool"):
        return False
    return kind != "int" or words is None or bool({w.casefold() for w in gm.words_of(column.resource.name)} & set(words))


def _identity(work, walker, members, of_column, identity_claims, facts) -> tuple[tuple[str, Repeats], ...]:
    """Which columns can name an event, and how often the app sees the same name twice."""
    share = float(work.settings["identity_unique_share"])
    primary = {c for m in members for key in m.package.payload.keys if key.kind == "primary" for c in key.columns}
    wanted: dict[str, int] = {}
    words = work.settings.get("identity_name_words")
    held = {column.resource.id: column for member in members for column in member.package.payload.columns}
    for member in members:
        for column_id in identity_claims.get(member.id, ()):
            if column_id in of_column and column_id not in primary and column_id in held \
                    and _may_name(held[column_id], words):
                wanted[of_column[column_id].id] = wanted.get(of_column[column_id].id, 0) + 2
        for column in member.package.payload.columns:
            countable = getattr(facts, "countable", None)
            open_to_count = column.privacy == "public" or bool(countable) and countable(column.resource.id)
            found = facts.unique_share(member.id, column.resource.id) if open_to_count else None
            if found is not None and found >= share and column.resource.id not in primary and _may_name(column, words):
                wanted[of_column[column.resource.id].id] = wanted.get(of_column[column.resource.id].id, 0) + 1
    result = []
    for canonical in sorted((c for c in walker.canonicals if c.id in wanted), key=lambda c: -wanted[c.id]):
        identical = conflicting = 0
        markers: set[tuple[str, str]] = set()
        for table_id, column in canonical.members.items():
            ignore = tuple(c for c in primary if c in {x.resource.id for x in walker.by_id[table_id].package.payload.columns})
            found = facts.repeats(table_id, column.resource.id, ignore)
            if found:
                identical, conflicting = identical + found.identical, conflicting + found.conflicting
                markers |= set(found.markers)
        if conflicting and not markers and _parts_of_one(canonical, facts, walker):
            continue  # not a record number: several lines of one thing, told apart by their number inside it
        result.append((canonical.id, Repeats(identical, conflicting, tuple(sorted(markers)))))
    return tuple(result)


def _parts_of_one(canonical, facts, walker) -> bool:
    """Whether a small whole number beside the column tells its repeated lines apart in every list (a leg of a call, a
    line of an order): then the column names the call or the order, not the line."""
    different = getattr(facts, "different", None)
    if different is None:
        return False
    for table_id, column in canonical.members.items():
        package = walker.by_id[table_id].package
        others = [x for x in package.payload.columns if x.type.kind == "int"
                  and x.resource.id != column.resource.id]
        found = [different(table_id, [column.resource.id, other.resource.id]) for other in others]
        if not any(f is not None and f[0] == f[1] for f in found):
            return False
    return True


def _twins(members, facts) -> int:
    """Only where the database numbers the records itself (a key of one column): a line told apart by nothing but that
    number may be a second import. A key of several columns already says what differs."""
    count = getattr(facts, "twins", None)
    if count is None:
        return 0
    total = 0
    for member in members:
        key = next((k for k in member.package.payload.keys if k.kind == "primary"), None)
        if key is not None and len(key.columns) == 1:
            total += count(member.id, key.columns) or 0
    return total


def _equal(members, facts) -> int:
    """Lines equal in every column where no list numbers its own records: counted twice or once, the admin says."""
    count = getattr(facts, "twins", None)
    if count is None:
        return 0
    return sum(count(m.id, ()) or 0 for m in members
               if not any(k.kind == "primary" for k in m.package.payload.keys))


def _side_tables(packages, members, facts) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Lists outside the group that have a column of months and speak about the group's months."""
    periods = {m.period for m in members if m.period}
    if len(periods) < 2:
        return ()
    inside = {m.id for m in members}
    found: dict[str, list[str]] = {}
    for table_id, package in packages.items():
        if table_id in inside:
            continue
        for column in package.payload.columns:
            if column.privacy != "public" or column.type.kind != "text":
                continue
            values = facts.codes(table_id, column.resource.id, 1000) or ()
            if values and all(_MONTH.match(v) for v in values) and periods & set(values):
                found.setdefault(package.payload.table.name, []).append(table_id)
                break
    return tuple(sorted((name, tuple(sorted(ids))) for name, ids in found.items()))


# the fields of a column a statement of a document can say something else about; codes and dated changes have their own way
_COMPARED = {"definition": "meaning", "unit": "unit", "formula": "formula"}
_CODE_SAID = re.compile(r"(?<!\w)\w{1,3}\s*=\s*\w")
_SMALL_WORDS = frozenset({"the", "and", "for", "per"})


def _words(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"\w+", text.casefold()) if len(w) > 2 and w not in _SMALL_WORDS}


def text_pairs(statements: Sequence[Statement], group: ConnectedGroup,
               claims: Mapping[str, Mapping[str, str]]) -> list[tuple[Statement, Any, str, str]]:
    """(statement, column, field, what the lists read it as): only where a contradiction is possible at all. The statement
    names the column in its own words, the app holds a reading of the column, and the statement repeats none of it."""
    columns = [c for c in group.canonicals if not c.private]
    every = [name for c in columns for name in c.names]
    pairs = []
    for statement in statements:
        field = _COMPARED.get(statement.kind)
        if (field is None or statement.validation != "supported" or statement.period is not None
                or dated_from(statement.text) is not None or _CODE_SAID.search(statement.text)):
            continue
        for canonical in columns:
            # another word for a name that speaks for itself changes no number; only a guessed reading is worth a question
            if field == "meaning" and not all(cryptic(n) for n in canonical.names):
                continue
            said = " ".join(segments(statement.text, canonical.names, [n for n in every if n not in canonical.names]))
            read = next((claims[c.resource.id][field] for c in canonical.members.values()
                         if claims.get(c.resource.id, {}).get(field)), None)
            if said and read and not _words(str(read)) & _words(said):
                pairs.append((statement, canonical, field, str(read)))
    return pairs


def connect_text(work: Work, statements: Sequence[Statement], group: ConnectedGroup,
                 claims: Mapping[str, Mapping[str, str]]) -> tuple[dict, ...]:
    """The AI says of each possible contradiction whether it is one; at most the configured pairs per call. Nothing is
    applied."""
    pairs = text_pairs(statements, group, claims)
    size = int(work.settings["text_link_pairs"])
    links: list[dict] = []
    for number, start in enumerate(range(0, len(pairs), size), 1):
        batch = pairs[start:start + size]
        subjects, evidence, detail, lines, items = {}, {}, {}, [], []
        for index, (statement, canonical, field, read) in enumerate(batch, 1):
            table_id, column = canonical.last()
            source, target, item = f"T{index}", f"C{index}", f"I{index}"
            subjects[source], subjects[target] = statement.id, column.resource.id
            member = next(m for m in group.members if m.id == table_id)
            for ref, record_id, subject, text in ((f"E{2 * index - 1}", statement.id, statement.id, statement.text),
                                                  (f"E{2 * index}", column.resource.id, column.resource.id,
                                                   f"{column_line(column, None, 0)} | {field} read as: {read}")):
                record = _record(member.package, column, text, False)
                evidence[ref] = type(record)(record_id, subject, text, record.artifact_hash, True, quote_required=False)
                lines.append(f"{ref} {source if subject == statement.id else target}: {text}")
            detail[item] = (source, target)
            items.append(Item(item, target, "link"))
        lines.append("ITEMS:")
        lines += [f"{item} statement {source} and column {target}" for item, (source, target) in detail.items()]
        part = Slice(f"S{number}", "\n".join(lines), tuple(items), subjects, evidence)

        def make(open_handles, part=part, detail=detail):
            call = {"slice": part.handle, "items": open_handles, "evidence": tuple(part.evidence), "detail": detail}

            def validate(text):
                reply = parse_reply(TextLinkReply, text)
                validate_work_items(reply, part.handle, open_handles)
                for item in reply.items:
                    if (item.statement, item.target) != detail[item.item]:
                        raise ValueError("pair_changed")
                return reply
            return Call(open_items(part.text, open_handles), schema("connect_text", call), validate)

        data = work.unit(f"CONNECT_TEXT:{group.members[0].id}:{part.handle}", "CONNECT_TEXT", "connect_text",
                         tuple(detail), make, "text_output_tokens")
        for raw in data or ():
            for item in TextLinkReply.model_validate_json(_dump(raw)).items:
                statement, canonical, field, _read = batch[int(item.item[1:]) - 1]
                links.append({"statement": statement.id, "canonical": canonical.id, "relation": item.relation,
                              "affected_field": field})
    return tuple(links)
