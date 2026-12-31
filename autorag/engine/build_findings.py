"""What the app finds out about the main topic from the data itself, before it asks: what a code stands for (only where a
list, a comment or a document says so), which date counts, how far a month is recorded, months without a list, lists that
hold the same events again, and what a linked list can bring in. Nothing here is approved."""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from autorag.engine import build_links, build_texts
from autorag.engine.metadata_compare import code_map
from autorag.engine.build_periods import gaps, name_token, span as month_span
from autorag.engine.build_copies import same_data
from autorag.engine.build_connect import Canonical, ConnectedGroup, stated_meanings
from autorag.engine.source_package import Envelope

_MONTH = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
LIST_USED = 0.5  # of the entries of a list, the share a code column has to use before the list explains it


@dataclass(frozen=True)
class Support:
    """Where a meaning stands in the data: a row of a list, a comment or a passage."""
    resource_id: str
    line: str


@dataclass
class CodePage:
    canonical_id: str
    meanings: dict[str, dict[str, str | None]]  # table id -> {written code: meaning or None}
    counts: dict[str, dict[str, int]]
    support: dict[tuple[str, str], Support]  # (code, meaning)
    changed: bool  # other codes, or another meaning of one code, over the months
    list_name: str | None = None
    shifted: dict[str, str] = field(default_factory=dict)  # code -> the table from which it is much more or less frequent

    @property
    def complete(self) -> bool:
        return all(meaning is not None for codes in self.meanings.values() for meaning in codes.values())


@dataclass(frozen=True)
class Partial:
    table_id: str
    period: str
    day: dt.date  # the last recorded day, as far as the data or a list says
    declared: str | None  # the line of a list that says so


@dataclass(frozen=True)
class Overlap:
    member_ids: tuple[str, ...]
    names: str
    column: str
    shared: int
    rows: int


@dataclass(frozen=True)
class Brought:
    via: str  # canonical id
    target: str  # list name
    columns: tuple[str, ...]  # column names in that list
    names: tuple[str, ...]  # the names they get in the one table
    more_via: tuple[str, ...] = ()  # the other columns of a key of several
    keys: tuple[str, ...] = ()  # the column names of the key in that list
    rows: int | None = None  # lines with the key filled; None = not counted
    matched: int = 0  # of those, with an entry in the list

    @property
    def vias(self) -> tuple[str, ...]:
        return (self.via, *self.more_via)


@dataclass
class Findings:
    topic: ConnectedGroup | None = None
    date_columns: tuple[str, ...] = ()  # canonical ids that can say when an event was
    code_pages: dict[str, CodePage] = field(default_factory=dict)
    partial: tuple[Partial, ...] = ()
    missing_months: tuple[str, ...] = ()  # days no list covers: months, or first/after (build_periods)
    periods: tuple = ()  # lists whose period is not proven (`build_periods.Unsure`)
    overlaps: tuple[Overlap, ...] = ()
    brought: tuple[Brought, ...] = ()
    amounts: tuple = ()  # `build_links.Amount`: price columns whose meaning for a sale is asked
    links_not_examined: int = 0
    refused_links: tuple = ()  # (canonical ids, list name): the key stands twice in the list, never joined over
    taken: int = 0  # columns not read by the AI again, because they are demonstrably the same as a read one
    used_lists: set[str] = field(default_factory=set)  # names of lists whose content stands on a page
    support: dict[str, list] = field(default_factory=dict)  # canonical id -> passages of documents that name it
    dated: list = field(default_factory=list)  # changes a document dates (`build_texts.DatedChange`)
    disagreements: list = field(default_factory=list)  # a document says something else than the lists
    missing_lists: tuple[tuple[str, str], ...] = ()  # (source, numbered lists that are not there)
    unproven: dict = field(default_factory=dict)  # column id -> (name, meaning, unit) read without evidence
    copies: tuple = ()  # lists that hold the same lines twice (`build_copies.Copy`)
    link_targets: frozenset = frozenset()  # names of the lists these lines point to
    vague: tuple[str, ...] = ()  # column ids whose unit the AI could only call by a general word


_PADDED = re.compile(r"0\d+")


def padded_codes(members: Mapping[str, Any], facts: Any) -> bool:
    """One field that is a number in one source and text with leading zeros in another: it is a code, "01" is never 1."""
    kinds = {table_id: column.type.kind for table_id, column in members.items()}
    if not hasattr(facts, "values") or "text" not in kinds.values() or not set(kinds.values()) & {"int", "decimal", "float64"}:
        return False
    return any(value is not None and _PADDED.fullmatch(value)
               for table_id, column in members.items() if kinds[table_id] == "text"
               for value in facts.values(table_id, column.resource.id) or ())


def ordered(groups: Sequence[ConnectedGroup]) -> tuple[ConnectedGroup, ...]:
    """The main topic first: a series over time with the most columns; many tiny lists are not it."""
    size = lambda g: sum(len(m.package.payload.columns) for m in g.members)
    return tuple(sorted(groups, key=lambda g: (not g.series, -size(g), g.members[0].name)))


def identity_of(group: ConnectedGroup):
    """(canonical, repeats) the app asks about, or None."""
    if not group.identity:
        return None
    canonicals = {c.id: c for c in group.canonicals}
    best, repeats = max(group.identity, key=lambda item: item[1].identical + item[1].conflicting > 0)
    return canonicals[best], repeats


def survey(groups: Sequence[ConnectedGroup], claims: Mapping[str, Mapping[str, str]], packages: Mapping[str, Envelope],
           facts: Any, settings: Mapping[str, Any], statements: Sequence[Any] = (),
           passages: Sequence[Any] = (), links: Sequence[Mapping[str, Any]] = (),
           told: Mapping[str, Mapping[str, str]] | None = None) -> Findings:
    found = Findings()
    if not groups or facts is None:
        return found
    topic, *others = ordered(groups)
    found.topic = topic
    inside = {m.id for m in topic.members}
    identity = identity_of(topic)
    markers = {column for _c, r in ([identity] if identity else []) for column, _v in r.markers}
    lists = _Lists(packages, inside, facts, settings)
    found.date_columns = _dates(topic, facts, markers)
    proposed, found.links_not_examined = build_links.undeclared(topic, packages, facts, settings) \
        if hasattr(facts, "tuples") else ([], 0)
    keyed_links = [build_links.Link(vias, target, keys, build_links.measure(topic, vias, target, keys, packages, facts,
                                                                      int(settings["link_rows"])))
             for vias, target, keys in topic.links] + proposed
    # a key that stands twice in its list is many-to-many: refused, however the source declared it
    found.refused_links = tuple((link.vias, link.target) for link in keyed_links if link.measure and not link.measure.unique)
    keyed_links = [link for link in keyed_links if (link.vias, link.target) not in found.refused_links]
    found.link_targets = frozenset(link.target for link in keyed_links)
    keyed = {via for link in keyed_links for via in link.vias}  # a part of a key is a key, not a code to be spelled out
    for canonical in topic.canonicals:
        ids = {c.resource.id for c in canonical.members.values()}
        if ids & markers or canonical.id in found.date_columns or canonical.id in keyed:
            continue
        page = _code_page(topic, canonical, facts, lists, settings, statements, passages, found.date_columns, told or {})
        if page is not None:
            found.code_pages[canonical.id] = page
            if page.list_name:
                found.used_lists.add(page.list_name)
    # a list not yet decided counts with its rows' days and with its name's: no gap is claimed where it may stand
    said = lambda m: [p for p in ((m.period,) if m.period else (m.held, m.held and name_token(m.name))) if p]
    covered = [p for m in topic.members if m.id not in topic.doubtful for p in said(m)]
    days = lambda p: (month_span(p)[1] - month_span(p)[0]).days
    longest = max(map(days, covered), default=0)  # a year beside months is another kind of list, it widens nothing
    outer = [p for m in topic.members if m.id in topic.doubtful for p in said(m) if days(p) <= longest]
    found.missing_months = tuple(gaps(covered, outer))
    if len(found.date_columns) == 1:
        found.partial = _partial(topic, found.date_columns[0], facts, lists, settings, found.used_lists)
    if identity:
        found.overlaps = _overlaps(identity[0], topic, others, facts)
    found.brought = _brought(topic, packages, keyed_links)
    found.amounts = tuple(build_links.amounts(topic, packages, facts, keyed_links, settings))
    found.missing_lists = build_texts.missing_lists(topic)
    build_texts.text_findings(found, claims, passages, facts, links, statements, settings)
    found.unproven = _unproven(topic, claims, passages)
    for column_id, fields in (told or {}).items():  # what the admin said needs no second yes
        if column_id in found.unproven:
            name, meaning, unit = found.unproven.pop(column_id)
            meaning, unit = "" if "meaning" in fields else meaning, "" if "unit" in fields else unit
            if meaning or unit:
                found.unproven[column_id] = (name, meaning, unit)
    found.copies = same_data(topic, facts, float(settings["same_data_share"]))
    return found


_DATE_WORDS = frozenset({"date", "day", "time", "week", "month", "year", "when", "timestamp"})


def _words_of(text: str) -> list[str]:
    return [w.casefold() for w in re.findall(r"[A-Z]+(?![a-z])|[^\W\d_A-Z]+|[A-Z][a-z]+", text)]


def _names_it(name: str, reading: str) -> bool:
    """A word of the name stands in the reading, in full, by its stem or shortened (hrs in hours, prj in project)."""
    said = _words_of(reading)
    for part in _words_of(name):
        for word in said:
            letters = iter(word)
            if len(part) > 1 and word[:1] == part[:1] and (word[:4] == part[:4] or all(c in letters for c in part)):
                return True
    return False


def _unproven(topic, claims: Mapping[str, Mapping[str, str]], passages: Sequence[Any]) -> dict[str, tuple[str, str, str]]:
    """Meanings and units that neither a document or comment nor the name together with the values shows."""
    result = {}
    for canonical in topic.canonicals:
        if canonical.private or any(c.comment for c in canonical.members.values()) or any(
                build_texts.mention(name, passage.text) is not None for name in canonical.names for passage in passages):
            continue
        dates = all(c.type.kind in ("date", "datetime") for c in canonical.members.values())
        for column in canonical.members.values():
            found = claims.get(column.resource.id, {})
            meaning, unit = found.get("meaning", ""), found.get("unit", "")
            if meaning and (not any(_names_it(n, meaning) for n in canonical.names)
                            or dates and not _DATE_WORDS & set(_words_of(meaning))):
                pass
            else:
                meaning = ""
            if unit and any(_names_it(n, unit) for n in canonical.names):
                unit = ""
            if meaning or unit:
                result[column.resource.id] = (canonical.name, meaning, unit)
    return result


def _dates(topic: ConnectedGroup, facts, markers) -> tuple[str, ...]:
    """A column that is there in every month with days inside that month; lists whose names say no month (weekly
    ones) only have to hold days in it."""
    result = []
    sure = [m for m in topic.members if m.id not in topic.doubtful]
    dated = [m for m in sure if m.period]
    for canonical in topic.canonicals:
        if canonical.private or any(m.id not in canonical.members for m in sure):
            continue
        if any(c.type.kind not in ("date", "datetime", "text") for c in canonical.members.values()):
            continue
        with_days = False
        for member in dated or sure:
            column = canonical.members[member.id].resource.id
            span = facts.date_range(member.id, column)
            if span is None:
                if facts.rows(member.id, (column,), 0) == []:  # an emptied month says nothing about the column
                    continue
                break
            if member.period and member.held is None and not (month_span(member.period)[0] <= span[0] and span[1] < month_span(member.period)[1]):
                break
            with_days = True
        else:
            if with_days:
                result.append(canonical.id)
    return tuple(result)


class _Lists:
    """The small tables outside the topic, read once."""

    def __init__(self, packages: Mapping[str, Envelope], inside: set[str], facts, settings):
        self.found: list[tuple[str, str, list[str], list[tuple]]] = []  # table id, name, column names, rows
        self.source_of = {table_id: package.source_id for table_id, package in packages.items()}
        for table_id, package in sorted(packages.items(), key=lambda item: (item[1].payload.table.name, item[0])):
            columns = [c for c in package.payload.columns if c.privacy == "public"]
            if table_id in inside or len(columns) < 2 or len(columns) > int(settings["list_columns"]):
                continue
            rows = facts.rows(table_id, [c.resource.id for c in columns], int(settings["list_rows"]))
            if rows:
                self.found.append((table_id, package.payload.table.name, [c.resource.name for c in columns], rows))


def _month_column(rows: list[tuple], width: int) -> int | None:
    return next((i for i in range(width) if all(r[i] is not None and _MONTH.fullmatch(r[i]) for r in rows)), None)


def _by_source(seen, periods, lists: _Lists):
    """Each database explains its own codes: its lists for its tables, when one list for all of them does not fit."""
    groups: dict[str, list] = {}
    for table_id in seen:
        groups.setdefault(lists.source_of[table_id], []).append(table_id)
    if len(groups) < 2:
        return None
    telling, meanings, support, name = 0, {}, {}, None
    for source, ids in groups.items():
        own = _Lists.__new__(_Lists)
        own.found = [item for item in lists.found if lists.source_of[item[0]] == source]
        own.source_of = lists.source_of
        found = _from_lists({t: seen[t] for t in ids}, periods, own, False) if own.found else None
        if found is None or (name is not None and found[3] != name):
            return None
        telling, name = telling + found[0], found[3]
        meanings.update(found[1])
        support.update(found[2])
    return telling, meanings, support, name


_NUMBER_OR_DAY = re.compile(r"\d{4}-\d\d-\d\d([ T][\d:.+]*)?|-?\d+(\.\d+)?")


def _kind_column(rows: list[tuple], at: int) -> bool:
    """A column that can say which part of a list explains a column is written in words. Numbers and days (an amount, a
    record number, a date) pick a few lines of a list of records by chance, and they would then pass for a code list."""
    return any(not _NUMBER_OR_DAY.fullmatch(str(row[at]).strip()) for _table, row in rows if row[at] is not None)


def _from_lists(seen: Mapping[str, set[str]], periods: Mapping[str, str | None], lists: _Lists, per_source: bool = True):
    """A list whose rows give every written code of every month exactly one meaning, and two codes two meanings."""
    best = None
    by_name: dict[tuple, list] = {}
    for table_id, name, columns, rows in lists.found:  # the same list in several databases is one list
        by_name.setdefault((name, tuple(columns)), []).append((table_id, rows))
    for (name, columns), tables in by_name.items():
        rows = [(table_id, row) for table_id, found in tables for row in found]
        width = len(columns)
        month = _month_column([r for _t, r in rows], width)
        others = [i for i in range(width) if i != month]
        for key in others:
            for text in others:
                if key == text:
                    continue
                filters = [None] + [(d, v) for d in others if d not in (key, text) and _kind_column(rows, d)
                                    for v in sorted({r[d] for _t, r in rows if r[d] is not None})]
                once = {d: _listed_once(rows, month, key, d) for d in {None if f is None else f[0] for f in filters}}
                for only in filters:
                    if not once[None if only is None else only[0]]:
                        continue
                    matched = _match(seen, periods, rows, month, key, text, only)
                    if matched is None:
                        continue
                    telling = sum(code != meaning for found in matched[0].values() for code, meaning in found.items())
                    if best is None or telling > best[0]:
                        lines = {pair: Support(table_id, " | ".join(f"{c}: {v}" for c, v in zip(columns, row)))
                                 for pair, (table_id, row) in matched[1].items()}
                        best = (telling, matched[0], lines, name)
                    break
    return best if best is not None or not per_source else _by_source(seen, periods, lists)


def _listed_once(rows: list[tuple], month: int | None, key: int, kind: int | None) -> bool:
    """A list of codes says each code once (per database, month and kind): a list of records says it again and again,
    and a few of its lines would pass for a code list by chance."""
    held = [(table_id, None if month is None else row[month], None if kind is None else row[kind], row[key])
            for table_id, row in rows if row[key] is not None]
    return len(held) == len(set(held))


def readable(value: str) -> bool:
    """A text a person can read as a description: no number, identifier, amount or date."""
    value = value.strip()
    if sum(c.isalpha() for c in value) < 2:
        return False
    return len(value.split()) > 1 or not any(c.isdigit() for c in value)


def _match(seen, periods, rows, month, key, text, only):
    meanings: dict[str, dict[str, str]] = {}
    used: dict[tuple[str, str], tuple] = {}
    for table_id, codes in seen.items():
        given: dict[str, set[str]] = {}
        where: dict[tuple[str, str], tuple] = {}
        for owner, row in rows:
            if (month is not None and row[month] != periods[table_id]) or (only and row[only[0]] != only[1]):
                continue
            if row[key] in codes and row[text] is not None:
                given.setdefault(row[key], set()).add(row[text])
                where.setdefault((row[key], row[text]), (owner, row))
        if set(given) != codes or any(len(found) != 1 for found in given.values()):
            return None
        if not all(readable(t) for found in given.values() for t in found):
            return None
        # the list belongs to the column only when the column also uses a good part of the list
        offered = {row[key] for _o, row in rows if row[key] is not None and (month is None or row[month] == periods[table_id])
                   and (only is None or row[only[0]] == only[1])}
        if len(codes) < float(LIST_USED) * len(offered):
            return None
        meanings[table_id] = {code: next(iter(found)) for code, found in given.items()}
        if len(set(meanings[table_id].values())) != len(codes):
            return None
        used.update(where)
    return meanings, used


def _said_in_documents(topic, canonical: Canonical, passages, code: str) -> list[tuple]:
    """(meaning, document, sentence, the day from which) of one code, only where a passage speaks about this column."""
    others = [n for c in topic.canonicals if c.id != canonical.id for n in c.names]
    said = []
    for passage in passages:
        for part in build_texts.segments(passage.text, canonical.names, others):
            for sentence in build_texts.sentences(part):
                value = stated_meanings(code, sentence)
                if value is not None:  # "K = one and M = other": the next pair is not part of the first meaning
                    value = re.split(r"\s+(?:and|or)\s+(?=[^\s=:]{1,3}\s*(?:=|:|means\b))", value)[0]
                    said.append((value, passage.document_id, sentence, build_texts.dated_from(sentence)))
    return said


def _code_page(topic, canonical: Canonical, facts, lists, settings, statements, passages=(),
               date_ids=(), told: Mapping[str, Mapping[str, str]] | None = None) -> CodePage | None:
    if canonical.private or any(c.privacy != "public" for c in canonical.members.values()):
        return None
    mixed = padded_codes(canonical.members, facts)
    if not mixed and any(c.type.kind != "text" for c in canonical.members.values()):
        return None
    limit = int(settings["max_codes"])
    keys = {c for m in topic.members for key in m.package.payload.keys for c in key.columns}
    keys |= {c for m in topic.members for link in m.package.payload.links for c in link.left_columns}
    counts: dict[str, dict[str, int]] = {}
    for table_id, column in canonical.members.items():
        found = None if column.resource.id in keys else facts.value_counts(table_id, column.resource.id, limit)
        if found is None:
            return None
        counts[table_id] = found
    seen = {table_id: set(found) for table_id, found in counts.items() if found}
    every = set().union(*seen.values()) if seen else set()
    if not every or len(every) > limit:
        return None
    periods = {m.id: m.period for m in topic.members}
    changed = any(change.kind == "codes" for change in canonical.changes)
    short = all(len(code) <= int(settings["code_length"]) for code in every)
    # the lists of one month or one name, from several sources, are one step in time
    steps: dict[tuple, list[str]] = {}
    for member in sorted(topic.members, key=lambda m: (m.period or "", _natural(m.name), m.id)):
        if member.id in seen:
            steps.setdefault((member.period or "", member.period and "" or member.name), []).append(member.id)
    together: dict[str, dict[str, int]] = {}
    for ids in steps.values():
        for table_id in ids:
            for code, count in counts[table_id].items():
                held = together.setdefault(ids[0], {})
                held[code] = held.get(code, 0) + count
    shifted = build_texts.shifted_codes(together, list(together), float(settings["code_share_points"]),
                                        float(settings["code_share_times"]))
    written: dict[str, dict[str, str]] = {table_id: {code: code for code in codes} for table_id, codes in seen.items()}
    if mixed:  # a number is read as the padded code only where a list explains the padded form
        pads = {int(code): code for table_id, codes in seen.items() if canonical.members[table_id].type.kind == "text"
                for code in codes if _PADDED.fullmatch(code)}
        written = {table_id: {code: pads.get(int(code), code) if canonical.members[table_id].type.kind != "text"
                              and code.isdigit() else code for code in codes} for table_id, codes in seen.items()}
        changed = True
    listed = _from_lists({table_id: set(found.values()) for table_id, found in written.items()}, periods, lists)
    telling = listed is not None and listed[0] > 0
    own: dict[str, str] = {}
    for column in canonical.members.values():
        own.update(code_map((told or {}).get(column.resource.id, {}).get("code", "")))
    if not (changed or short or telling or shifted or own):
        return None
    meanings: dict[str, dict[str, str | None]] = {t: {code: None for code in codes} for t, codes in seen.items()}
    support: dict[tuple[str, str], Support] = {}
    name = None
    if listed is not None:
        _telling, found, support, name = listed
        meanings = {t: {code: found[t].get(written[t][code]) for code in seen[t]} for t in seen}
    else:
        texts = [(c.resource.id, c.comment) for c in canonical.members.values() if c.comment]
        # a statement of the AI counts only where its passage names this column
        texts += [(s.document_id, s.text) for s in statements if s.validation == "supported" and s.kind == "code"
                  and (not s.passage or any(build_texts.mention(n, s.passage) is not None for n in canonical.names))]
        date_column = next((c for c in topic.canonicals if c.id in date_ids), None)
        by_member = {m.id: m for m in topic.members}
        for code in every:
            said = [(value, resource, line, None) for resource, line in texts
                    if (value := stated_meanings(code, line)) is not None]
            said += _said_in_documents(topic, canonical, passages, code)
            for table_id, codes in meanings.items():
                if code not in codes:
                    continue
                # what a document dates holds from that day; without a date it holds for everything else
                days = sorted({d for *_x, d in said if d is not None})
                sides = {d: build_texts.side_of(by_member[table_id], date_column, facts, d,
                                                float(settings["text_change_share"])) for d in days}
                if "inside" in sides.values():
                    continue
                day = max((d for d, side in sides.items() if side == "after"), default=None)
                at = sorted({(value, resource, line) for value, resource, line, d in said if d == day})
                if len({value for value, _r, _l in at}) == 1:  # two different statements: the admin decides
                    value, resource, line = at[0]
                    support[(code, value)] = Support(resource, line)
                    codes[code] = value
    if any(m is None for codes in meanings.values() for m in codes.values()) and not support:
        support = _example_rows(topic, canonical, facts)
    if own:  # the admin's list overrides what the app read
        meanings = {t: {code: own.get(code, meaning) for code, meaning in codes.items()} for t, codes in meanings.items()}
    by_code: dict[str, set] = {}
    for codes in meanings.values():
        for code, meaning in codes.items():
            by_code.setdefault(code, set()).add(meaning)
    changed = changed or any(len(found) > 1 for found in by_code.values())
    return CodePage(canonical.id, meanings, counts, support, changed, name, shifted)


def _example_rows(topic, canonical: Canonical, facts) -> dict[tuple[str, str], Support]:
    """Three lines of the data, so that an open code can be recognised; one field written two ways shows both."""
    firsts = {column.type.kind: (table_id, column) for table_id, column in reversed(canonical.members.items())}
    found: dict[tuple[str, str], Support] = {}
    for table_id, column in (firsts.values() if "text" in firsts and len(firsts) > 1
                             else (next(iter(canonical.members.items())),)):
        found.update(_rows_of(topic, table_id, column, facts))
    return found


def _rows_of(topic, table_id, column, facts) -> dict[tuple[str, str], Support]:
    package = next(m.package for m in topic.members if m.id == table_id)
    others = [c for c in package.payload.columns if c.privacy == "public" and c.resource.id != column.resource.id]
    shown = [column, *others][:6]
    rows = facts.rows(table_id, [c.resource.id for c in shown], 1000) or ()
    picked: dict[str, tuple] = {}
    for row in rows:
        if row[0] is not None and row[0] not in picked:
            picked[row[0]] = row
    return {(code, ""): Support(table_id, " | ".join(f"{c.resource.name}: {v}" for c, v in zip(shown, row)))
            for code, row in list(picked.items())[:3]}


def _natural(name: str) -> tuple:
    return tuple(int(p) if p.isdigit() else p for p in re.split(r"(\d+)", name))


def _partial(topic, date_id, facts, lists, settings, used: set[str]) -> tuple[Partial, ...]:
    canonical = next(c for c in topic.canonicals if c.id == date_id)
    gap = dt.timedelta(int(settings["partial_gap_days"]))
    result = []
    for member in topic.members:
        if not member.period:
            continue
        first, after = month_span(member.period)
        column = canonical.members.get(member.id)  # a list not confirmed as belonging may lack the date field
        span = None if column is None else facts.date_range(member.id, column.resource.id)
        if span is None:
            continue
        declared = None
        for _table_id, name, columns, rows in lists.found:
            month = _month_column(rows, len(columns))
            if month is None:
                continue
            for row in rows:
                if row[month] != member.period:
                    continue
                for place, value in enumerate(row):
                    if place != month and value and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) and value[:7] == member.period:
                        declared = (dt.date.fromisoformat(value), " | ".join(f"{c}: {v}" for c, v in zip(columns, row)), name)
        last = after - dt.timedelta(1)
        if declared and declared[0] < last:
            used.add(declared[2])
            result.append(Partial(member.id, member.period, declared[0], declared[1]))
        elif span[1] < last - gap:
            result.append(Partial(member.id, member.period, span[1], None))
    return tuple(result)


def _overlaps(canonical: Canonical, topic, others, facts) -> tuple[Overlap, ...]:
    mine: set[str] = set()
    for table_id, column in canonical.members.items():
        mine.update(v for v in facts.values(table_id, column.resource.id) or () if v is not None)
    names = {name.casefold() for name in canonical.names}
    result = []
    for group in others:
        shared = rows = 0
        for member in group.members:
            column = next((c for c in member.package.payload.columns if c.resource.name.casefold() in names
                           and (c.privacy == "public" or c.resource.id in getattr(facts, "coded", ()))), None)
            values = facts.values(member.id, column.resource.id) if column else None
            if values:
                rows += len(values)
                shared += sum(v in mine for v in values)
        if shared:
            result.append(Overlap(tuple(m.id for m in group.members), ", ".join(sorted({m.name for m in group.members})),
                                  canonical.name, shared, rows))
    return tuple(result)


def _brought(topic, packages, links) -> tuple[Brought, ...]:
    taken = {c.name.casefold() for c in topic.canonicals}
    result = []
    for link in links:
        target = link.target
        lists = [p for p in packages.values() if p.payload.table.name == target]
        if not lists or any(b.vias == link.vias and b.target == target for b in result):
            continue
        payload = lists[0].payload
        own = {n.casefold() for c in topic.canonicals if c.id in link.vias for n in c.names}
        own |= {k.casefold() for k in link.keys}
        keys = {c for key in payload.keys for c in key.columns}
        keys |= {c.resource.id for c in payload.columns if c.resource.name.casefold() in own}
        columns = tuple(c.resource.name for c in payload.columns if c.privacy == "public" and c.resource.id not in keys)
        if not columns:
            continue
        names = tuple(n if n.casefold() not in taken else f"{target}_{n}" for n in columns)
        taken.update(n.casefold() for n in names)
        counted = link.measure
        result.append(Brought(link.vias[0], target, columns, names, link.vias[1:], link.keys,
                              counted.rows if counted else None, counted.matched if counted else 0))
    return tuple(result)
