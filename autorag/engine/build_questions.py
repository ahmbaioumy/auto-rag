"""The admin's questions (section 5): plain words, fixed choices, evidence side by side, a typed change of the map.

No choice is preselected, "I don't know" holds back only what depends on the question, and nothing here approves."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from collections import Counter
from typing import Any, Mapping, Sequence

from autorag.engine.build_contract import (
    Choice, ChoiceEffect, DecimalValue, Question, QuestionScope, StringListValue, StringValue,
)
from autorag.engine.build_connect import Canonical, ConnectedGroup
from autorag.engine.build_findings import CodePage, Findings, identity_of as chosen_identity, ordered
from autorag.engine.build_periods import is_month, is_token, label, overlaps, span as period_span, year_starts
from autorag.engine.build_prompts import texts
from autorag.engine.group_candidates import cryptic, not_english, stem
from autorag.engine.package_render import column_line
from autorag.engine.source_package import Dependency, Evidence

_MONTHS = ("January February March April May June July August September October November December").split()
_SHOWN = 12  # periods named one by one in a question; more are counted


def _month(period: str | None, fallback: str) -> str:
    if not period:
        return fallback  # a list without a period is called by its name
    if not is_token(period):
        return period  # already a name
    return label(period, _MONTHS)


def _t(key: str, **values: Any) -> str:
    return texts()[key].format(**values)


def _s(value: str) -> StringValue:
    return StringValue(kind="string", value=value)


def _months(periods: Sequence[str]) -> str:
    shown = sorted(periods, key=period_span)
    named = ", ".join(_month(p, p) for p in shown[:_SHOWN])
    return named if len(shown) <= _SHOWN else _t("BUILD-M-MORE", named=named, count=len(shown) - _SHOWN)


def _kind(canonical: Canonical) -> str:
    kind = next(iter(canonical.members.values())).type.kind
    if kind in ("int", "decimal", "float64"):
        return "NUMBER"
    return "DATE" if kind in ("date", "time", "datetime") else "TEXT"


def _grouped(name: str, lists: int, found: Sequence[tuple[str, int, str]]) -> str:
    """One line per kind of field and number of lists that hold it; the fields of the most lists first."""
    lines = [_t("BUILD-M-CLEAR-OF", name=name, total=lists)]
    for kind, present in sorted({(k, n) for k, n, _ in found}, key=lambda key: (-key[1], key[0])):
        fields = sorted((f for k, n, f in found if (k, n) == (kind, present)), key=str.casefold)
        where = _t("BUILD-M-CLEAR-ALL") if present == lists else _t("BUILD-M-CLEAR-SOME", found=present, total=lists)
        lines.append(f"- {_t(f'BUILD-M-KIND-{kind}')}, {where} ({len(fields)}): " + ", ".join(fields))
    return "\n".join(lines)


class _Builder:
    def __init__(self, examples: int):
        self.examples = examples
        self.questions: list[Question] = []
        self.passages: dict[str, list[Evidence]] = {}  # column id -> passages of documents that name it

    def span(self, subjects: Sequence[str], periods: Sequence[str]) -> QuestionScope:
        start = end = None
        if periods:
            spans = [period_span(p) for p in periods]
            start = dt.datetime.combine(min(a for a, _b in spans), dt.time(), tzinfo=dt.timezone.utc)
            end = dt.datetime.combine(max(b for _a, b in spans), dt.time(), tzinfo=dt.timezone.utc)
        return QuestionScope(subject_ids=tuple(dict.fromkeys(subjects)), period_start=start, period_end=end)

    def evidence(self, group: ConnectedGroup, pairs: Sequence[tuple[str, Any]]) -> tuple[Evidence, ...]:
        """One line per (table, column): period, table, column and three permitted values."""
        by_id = {m.id: m for m in group.members}
        found = []
        for table_id, column in pairs:
            member = by_id[table_id]
            profile = next((p for p in member.package.payload.profiles if p.column_id == column.resource.id), None)
            line = f"{_month(member.period, member.name)} | {member.name} | {column_line(column, profile, self.examples)}"
            found.append(Evidence(content_id=column.resource.id, content_hash=member.package.package_hash,
                                  locator=column.resource.locator, quote=line))
        return tuple(found)

    def add(self, kind: str, key: Sequence[str], wording: str, scope: QuestionScope,
            choices: Sequence[tuple[str, str, str, str, tuple, tuple]], evidence: tuple[Evidence, ...] = (),
            after: Sequence[Question] = (), other: tuple = ((), ())) -> Question:
        """choices: (id, label key or the label itself, consequence, effect kind, targets, values)."""
        made = [Choice(id=cid, label=texts().get(label, label), consequence=consequence,
                       effect=ChoiceEffect(kind=effect, target_ids=tuple(targets), values=tuple(values)))
                for cid, label, consequence, effect, targets, values in choices]
        made.append(Choice(id="other", label=_t("BUILD-A-OTHER"), consequence=_t("BUILD-C-OTHER"),
                           effect=ChoiceEffect(kind="other", target_ids=tuple(other[0]), values=tuple(other[1]))))
        made.append(Choice(id="dont_know", label=_t("BUILD-A-UNKNOWN"), consequence=_t("BUILD-C-UNKNOWN"),
                           effect=ChoiceEffect(kind="defer", target_ids=(), values=())))
        identity = hashlib.sha256(json.dumps([kind, *key]).encode("utf-8")).hexdigest()[:16]
        if kind in ("unit", "codes", "conflict"):  # a document that names the column is shown with its question
            said = {e.quote: e for subject in scope.subject_ids for e in self.passages.get(subject, ())}
            evidence = (*evidence, *[e for q, e in said.items() if q not in {x.quote for x in evidence}][:2])
        proposal = hashlib.sha256(json.dumps([kind, wording, [c.model_dump(mode="json") for c in made],
                                              [e.quote for e in evidence]], sort_keys=True).encode("utf-8")).hexdigest()
        question = Question(id=f"q:{kind}:{identity}", kind=kind, proposal_hash=proposal, subject_ids=scope.subject_ids,
                            scope=scope, choices=tuple(made), evidence=evidence, wording=wording, state="open",
                            dependencies=tuple(Dependency(kind="decision", id=q.id, revision=q.proposal_hash) for q in after))
        self.questions.append(question)
        return question


def _scan_pages(build: _Builder, cells: Sequence[Mapping[str, Any]]) -> None:
    """One review question per scanned document, split by the page size; a confirmation covers only its shown cells."""
    files: dict[str, list[Mapping[str, Any]]] = {}
    kept: dict[str, int] = {}  # decided before and unchanged: not asked again
    for cell in cells:
        if "held" in cell:
            kept[cell["file"]] = kept.get(cell["file"], 0) + 1
        elif not cell.get("mixed"):
            files.setdefault(cell["file"], []).append(cell)
    for file, held in files.items():
        page_size = int(held[0].get("review_page_size", len(held) or 1))
        chunks = [held[start:start + page_size] for start in range(0, len(held), page_size)]
        for part, chunk in enumerate(chunks, start=1):
            columns = tuple(dict.fromkeys(cell["column_id"] for cell in chunk))
            values = tuple(StringListValue(kind="string_list", value=(
                cell["table_id"], cell["column_id"], str(cell["row"]), cell["read"], cell["column"])) for cell in chunk)
            again = "\n" + _t("BUILD-M-SCAN-AGAIN") if any(cell.get("weak") for cell in chunk) else ""
            if kept.get(file):
                again += "\n" + _t("BUILD-M-SCAN-KEPT" + ("-ONE" if kept[file] == 1 else ""), count=kept[file])
            # the picture is part of what is asked: the same reading over another picture is a new question
            build.add("scan", (file, str(part), *(f"{c['page']}:{c['column_id']}:{c['row']}:{c['read']}" + (
                ":" + hashlib.sha256("".join(c["crops"]).encode()).hexdigest()[:16] if c.get("crops") else "") for c in chunk)),
                      _t("BUILD-Q-SCAN" + ("-ONE" if len(chunk) == 1 else ""), file=file, count=len(chunk), part=part, parts=len(chunks)) + again,
                      build.span(columns, []),
                      (("right", "BUILD-A-SCAN-RIGHT", _t("BUILD-C-SCAN-RIGHT"), "set_scan_values", columns, values),),
                      other=(columns, values))


def make_questions(groups: Sequence[ConnectedGroup], claims: Mapping[str, Mapping[str, str]],
                   settings: Mapping[str, Any], findings: Findings | None = None,
                   scan_cells: Sequence[Mapping[str, Any]] = ()) -> tuple[Question, ...]:
    """Questions in the order of section 5. `claims`: resource id -> {field: supported text}."""
    groups = ordered(groups)
    findings = findings or Findings()
    build = _Builder(int(settings["examples"]))
    _scan_pages(build, scan_cells)  # first: what was not read for certain
    for group in groups:
        for canonical in group.canonicals:
            for column in canonical.members.values():
                build.passages[column.resource.id] = findings.support.get(canonical.id, [])
    periods_of = {m.id: m.period for g in groups for m in g.members}

    def group_line(group: ConnectedGroup) -> str:
        sure = [m for m in group.members if m.id not in group.doubtful]
        names = sorted({m.name for m in sure})
        periods = sorted((m.period for m in sure if m.period), key=period_span)
        if len(periods) >= 2:
            key = "BUILD-M-MONTHS" if all(map(is_month, periods)) else "BUILD-M-PERIODS"
            return f"{names[0]} … {names[-1]}: " + _t(key, first=_month(periods[0], ""),
                                                      last=_month(periods[-1], ""), count=len(sure))
        return f"{', '.join(names)} ({len(sure)})"

    many = tuple(g for g in groups if len(g.members) > 1)
    review = None
    if many:
        monthly = any(m.period for g in many for m in g.members if m.id not in g.doubtful)
        tables = tuple(m.id for g in many for m in g.members if m.id not in g.doubtful)
        review = build.add("membership", tables, _t("BUILD-Q-MEMBERS" if monthly else "BUILD-Q-MEMBERS-LISTS", groups="\n".join(group_line(g) for g in many)),
                           build.span(tables, [periods_of[t] for t in tables if periods_of[t]]),
                           (("yes", "BUILD-A-YES", _t("BUILD-C-MEMBERS"), "select_members", tables, ()),
                            ("separate", "BUILD-A-SEPARATE", _t("BUILD-C-SEPARATE"), "reject", tables, ())))
    base = (review,) if review else ()
    for group in groups:
        _left_out(build, group, periods_of, base)

    # grain, identity, repeats and corrections: the largest group and every series in which the app saw repeats (one list held
    # in several databases is no series: the answers of a further group are read by nobody, so it is not asked)
    identity_of: dict[int, Question] = {}
    detailed = [(n, g) for n, g in enumerate(groups)
                if n == 0 or g.series and len({m.name.casefold() for m in g.members}) > 1
                and (g.twins or g.equal or any(r.identical or r.conflicting for _c, r in g.identity))]
    for number, group in detailed:
        tables = tuple(m.id for m in group.members)
        scope = build.span(tables, [m.period for m in group.members if m.period])
        kinds = Counter(claims.get(t, {}).get("row_kind") for t in tables)
        kinds.pop(None, None)
        rows = {"event": "BUILD-A-EVENT", "snapshot": "BUILD-A-SNAPSHOT", "cumulative": "BUILD-A-CUMULATIVE"}
        proposed = ", ".join(_t("BUILD-M-PROPOSED", kind=_t(rows[k]), count=n) for k, n in kinds.most_common() if k in rows)
        dated = ""
        if number == 0 and len(findings.date_columns) == 1:
            dated = _t("BUILD-M-DATE", column=next(c.name for c in group.canonicals if c.id == findings.date_columns[0]))
        names = list(dict.fromkeys(m.name for m in group.members))
        which = "\n" + _t("BUILD-M-GRAIN-LISTS", names=", ".join(names[:3]) + (" …" if len(names) > 3 else ""))
        build.add("grain", tables, _t("BUILD-Q-GRAIN") + which + (f"\n{proposed}" if proposed else "") + dated, scope,
                  (("event", "BUILD-A-EVENT", _t("BUILD-C-GRAIN"), "set_grain", tables, (_s("event"),)),
                   ("snapshot", "BUILD-A-SNAPSHOT", _t("BUILD-C-GRAIN"), "set_grain", tables, (_s("snapshot"),)),
                   ("cumulative", "BUILD-A-CUMULATIVE", _t("BUILD-C-GRAIN"), "set_grain", tables, (_s("cumulative"),))),
                  after=base)
        if group.twins:  # the same line under two record numbers: two events, or one list loaded twice
            build.add("correction", ("twins", *tables), _t("BUILD-Q-TWINS", count=group.twins), scope,
                      (("separate", "BUILD-A-TWINS-SEPARATE", _t("BUILD-C-TWINS-SEPARATE"), "set_duplicate_rule", tables,
                        (_s("keep_all"),)),
                       ("copies", "BUILD-A-TWINS-COPIES", _t("BUILD-C-TWINS-COPIES"), "set_duplicate_rule", tables,
                        (_s("copies"),))), after=base)
        if group.equal:
            build.add("correction", ("equal", *tables), _t("BUILD-Q-EQUAL", count=group.equal), scope,
                      (("both", "BUILD-A-EQUAL-BOTH", _t("BUILD-C-TWO"), "set_duplicate_rule", tables, (_s("keep_all"),)),
                       ("one", "BUILD-A-EQUAL-ONE", _t("BUILD-C-ONE"), "set_duplicate_rule", tables,
                        (_s("collapse_equal_same_identity"),))), after=base)
        if not group.identity:
            continue
        column, repeats = chosen_identity(group)
        ids = tuple(x.resource.id for x in column.members.values())
        identity = build.add("identity", ids, _t("BUILD-Q-IDENTITY", column=column.name), build.span(ids, scope_periods(column, periods_of)),
                             (("yes", "BUILD-A-YES", _t("BUILD-C-IDENTITY"), "set_identity", ids, ()),
                              ("no", "BUILD-A-NO", _t("BUILD-C-NO-IDENTITY"), "reject", ids, ())),
                             build.evidence(group, list(column.members.items())[:3]), after=base)
        identity_of[number] = identity
        if repeats.identical:
            build.add("correction", ("copies", *ids), _t("BUILD-Q-DUPLICATE", count=repeats.identical, column=column.name),
                      build.span(ids, scope_periods(column, periods_of)),
                      (("one", "BUILD-A-ONE", _t("BUILD-C-ONE"), "set_duplicate_rule", ids, (_s("collapse_equal_same_identity"),)),
                       ("two", "BUILD-A-TWO", _t("BUILD-C-TWO"), "set_duplicate_rule", ids, (_s("keep_all"),))),
                      after=(identity,))
        if repeats.conflicting:
            markers = sorted({value for _column, value in repeats.markers})
            marker_ids = tuple(sorted({column_id for column_id, _value in repeats.markers}))
            marker = f' ("{", ".join(markers)}")' if markers else ""
            values = tuple(sorted({value for _column, value in repeats.markers}))
            build.add("correction", ("later", *ids),
                      _t("BUILD-Q-CORRECTION", count=repeats.conflicting, column=column.name, marker=marker),
                      build.span(ids, scope_periods(column, periods_of)),
                      (("replace", "BUILD-A-REPLACE", _t("BUILD-C-REPLACE"), "set_correction_rule", ids + marker_ids,
                        (_s("later_replaces"), StringListValue(kind="string_list", value=values))),
                       ("both", "BUILD-A-KEEP-BOTH", _t("BUILD-C-KEEP-BOTH"), "set_correction_rule", ids, (_s("keep_all"),))),
                      after=(identity,))

    markers = {column_id for g in groups if (found := chosen_identity(g)) for column_id, _v in found[1].markers}
    topic = findings.topic
    if topic is not None and len(findings.date_columns) > 1:
        dates = [c for c in topic.canonicals if c.id in findings.date_columns]
        ids = tuple(x.resource.id for c in dates for x in c.members.values())
        build.add("grain", ("date", *ids), _t("BUILD-Q-DATE"), build.span(ids, []),
                  tuple((f"date:{n}", c.name, _t("BUILD-C-GRAIN"), "set_period",
                         tuple(x.resource.id for x in c.members.values()), ()) for n, c in enumerate(dates)), after=base)

    # the clear matches of all groups as one list
    clear, lines, listed = [], [], []
    held, only_new = set(settings.get("held_columns") or ()), True
    for group in groups:
        single = len(group.members) == 1  # no other month to differ from: only a column an update found new is asked
        found, kinds = [], []
        for canonical in group.canonicals:
            ids = [c.resource.id for c in canonical.members.values()]
            if ((held & set(ids) if single else len(canonical.members) > 1) and len(canonical.names) == 1 and not canonical.changes and not set(ids) & markers
                    and canonical.id not in findings.code_pages):
                clear += ids
                # one entry of the list the admin can take out: its name, the lists it stands in, its columns
                listed.append(StringListValue(kind="string_list", value=(group.members[0].name, canonical.name, *ids)))
                mark = f" {_t('BUILD-M-PRIVATE-MARK')}" if canonical.private else ""
                found.append(f'"{canonical.name}" ({len(canonical.members)}/{len(group.members)}){mark}')
                kinds.append((_kind(canonical), len(canonical.members), f'"{canonical.name}"{mark}'))
        only_new = only_new and (single or not found)
        if not single and len(found) >= int(settings["clear_list_group_from"]):
            lines.append(_grouped(group.members[0].name, len(group.members), kinds))
        elif found:
            lines.append(f"{group.members[0].name}: " + ", ".join(found))
    readings = _readings(findings.unproven)
    if clear:
        taken = _t("BUILD-M-TAKEN", count=findings.taken) if findings.taken else ""
        without = ((("without", "BUILD-A-WITHOUT", _t("BUILD-C-WITHOUT"), "set_mapping", clear, tuple(listed)),)
                   if readings else ())
        build.add("mapping", clear, _t("BUILD-Q-NEW" if only_new else "BUILD-Q-CLEAR", list="\n".join(lines)) + taken + readings, build.span(clear, []),
                  (("yes", "BUILD-A-YES", _t("BUILD-C-MAPPING"), "set_mapping", clear, tuple(listed)), *without,
                   ("no", "BUILD-A-NO", _t("BUILD-C-APART"), "reject", clear, ())), after=base)

    if readings and not clear:
        ids = tuple(findings.unproven)
        build.add("mapping", ("readings", *ids), readings.strip(), build.span(ids, []),
                  (("yes", "BUILD-A-YES", _t("BUILD-C-MAPPING"), "other", ids, ()),
                   ("without", "BUILD-A-WITHOUT", _t("BUILD-C-WITHOUT"), "reject", ids, ())), after=base)

    # renamed, then units, codes and types of each column
    family_question: dict[str, Question] = {}
    for group in groups:
        for canonical in group.canonicals:
            _renamed(build, group, canonical, periods_of, base, family_question)
    for group in groups:
        for canonical in group.canonicals:
            page = findings.code_pages.get(canonical.id)
            _changes(build, group, canonical, periods_of, family_question.get(canonical.id), base, page is not None,
                     group is groups[0])
            if page is not None:
                _codes(build, group, canonical, page, periods_of, family_question.get(canonical.id), base)

    seen: set[tuple[str, str]] = set()
    for group in groups:
        by_id = {c.id: c for c in group.canonicals}
        proposed = [b for b in findings.brought if findings.topic is group]
        # also the links the app found itself (none are declared for them)
        links = [*((b.vias, b.target) for b in proposed), *((vias, target) for vias, target, _keys in group.links)]
        for vias, target in links:
            canonicals = [by_id[v] for v in vias]
            column = " + ".join(c.name for c in canonicals)
            if (column, target) in seen or (findings.topic is group and (tuple(vias), target) in findings.refused_links):
                continue
            seen.add((column, target))
            ids = tuple(c.resource.id for canonical in canonicals for c in canonical.members.values())
            brought = next((b for b in proposed if b.vias == tuple(vias) and b.target == target), None)
            values = (_s(target),)
            if brought is None:
                wording = _t("BUILD-Q-LINK", column=column, target=target)
            else:
                wording = _t("BUILD-Q-BRING", column=column, target=target, names=", ".join(
                    _t("BUILD-M-BRING" if c != n else "BUILD-M-BRING-SAME", column=c, name=n)
                    for c, n in zip(brought.columns, brought.names)))
                values += (StringListValue(kind="string_list", value=brought.columns),
                           StringListValue(kind="string_list", value=brought.names))
                if brought.rows is not None:  # the proof: one entry per key, and how many lines find none
                    missing = brought.rows - brought.matched
                    wording += "\n" + _t("BUILD-M-LINK-MISSING" if missing else "BUILD-M-LINK-ALL", target=target,
                                         matched=brought.matched, rows=brought.rows, missing=missing)
            periods = [p for canonical in canonicals for p in scope_periods(canonical, periods_of)]
            link = ("set_relationship", ids, values)
            if brought is not None and len({m.package.source_id for m in group.members}) > 1:
                # over several databases an equal key counts as one only when the admin says so, here and without a click more
                agreed = (("yes", "BUILD-A-SHARED-YES", _t("BUILD-C-LINK") + " " + _t("BUILD-C-SHARED"), *link),
                          ("apart", "BUILD-A-SHARED-APART", _t("BUILD-C-LINK") + " " + _t("BUILD-C-NOT-SHARED"), *link))
            else:
                agreed = (("yes", "BUILD-A-YES", _t("BUILD-C-LINK"), *link),)
            build.add("relationship", (column, target), wording, build.span(ids, periods),
                      (*agreed, ("no", "BUILD-A-NO", _t("BUILD-C-NO-LINK"), "reject", ids, (_s(target),))),
                      build.evidence(group, list(canonicals[0].members.items())[:1]), after=base, other=(ids, values))
    _sale_amounts(build, findings, periods_of, base)
    documents: dict[str, set[str]] = {}
    for group in groups:
        for name, ids in group.side_tables:
            documents.setdefault(name, set()).update(ids)
    for name, ids in sorted(documents.items()):
        if name in findings.used_lists:  # what it says is shown and asked where it is used
            continue
        ids = tuple(sorted(ids))
        build.add("document_rule", (name,), _t("BUILD-Q-DOCUMENT", table=name), build.span(ids, []),
                  (("yes", "BUILD-A-YES", _t("BUILD-C-DOCUMENT"), "set_document_rule", ids, ()),
                   ("no", "BUILD-A-NO", _t("BUILD-C-NO-DOCUMENT"), "reject", ids, ())), after=base)

    # months in which a column of a series is not there
    for group in groups:
        if not group.series:
            continue
        for canonical in group.canonicals:
            absent = [m for m in group.members if m.id not in canonical.members]
            if not absent or {c.resource.id for c in canonical.members.values()} & markers:
                continue
            ids = tuple(c.resource.id for c in canonical.members.values())
            periods = sorted({m.period for m in absent if m.period})
            first_present = min((periods_of[t] for t in canonical.members if periods_of[t]), default=None)
            new = bool(periods) and first_present is not None and periods[-1] < first_present
            wording = (_t("BUILD-Q-NEW", column=canonical.name, period=_month(first_present, "")) if new else
                       _t("BUILD-Q-MISSING", column=canonical.name, periods=_months(periods) or ", ".join(dict.fromkeys(m.name for m in absent))))
            family = family_question.get(canonical.id)
            build.add("coverage", ("absent", canonical.id), wording, build.span(ids, periods),
                      (("keep", "BUILD-A-UNAVAILABLE", _t("BUILD-C-UNAVAILABLE"), "set_coverage", ids, (_s("unavailable"),)),
                       ("exclude", "BUILD-A-EXCLUDE", _t("BUILD-C-EXCLUDE"), "set_coverage", ids, (_s("excluded"),))),
                      after=(family,) if family else base)

    if topic is None:
        return tuple(build.questions)
    _unread(build, claims, topic, periods_of, base)
    _documents(build, findings, topic, periods_of, base)
    for source, names in findings.missing_lists:
        ids = tuple(m.id for m in topic.members)
        build.add("coverage", ("lists", source, names), _t("BUILD-Q-MISSING-LISTS", source=source, names=names),
                  build.span(ids, []),
                  (("keep", "BUILD-A-UNAVAILABLE", _t("BUILD-C-UNAVAILABLE"), "set_coverage", ids, (_s("unavailable"),)),),
                  after=base)
    by_member = {m.id: m for m in topic.members}
    for partial in findings.partial:
        month, day = _month(partial.period, ""), f"{partial.day.day} {_MONTHS[partial.day.month - 1]} {partial.day.year}"
        key = "BUILD-Q-PARTIAL-LIST" if partial.declared else "BUILD-Q-PARTIAL"
        evidence = ()
        if partial.declared:
            member = by_member[partial.table_id]
            column = member.package.payload.columns[0]
            evidence = (Evidence(content_id=column.resource.id, content_hash=member.package.package_hash,
                                 locator=column.resource.locator, quote=partial.declared),)
        value = (_s(partial.day.isoformat()),)
        build.add("coverage", ("partial", partial.table_id), _t(key, month=month, day=day),
                  build.span((partial.table_id,), [partial.period]),
                  (("through", "BUILD-A-THROUGH", _t("BUILD-C-THROUGH"), "set_coverage", (partial.table_id,), value),
                   ("complete", "BUILD-A-COMPLETE", _t("BUILD-C-COMPLETE"), "set_coverage", (partial.table_id,), ())),
                  evidence, after=base, other=((partial.table_id,), ()))
    if findings.missing_months:
        months = _months(findings.missing_months)
        key = "BUILD-Q-GAP" if all(map(is_month, findings.missing_months)) else "BUILD-Q-GAP-DAYS"
        build.add("coverage", ("gap", *findings.missing_months), _t(key, months=months),
                  build.span(tuple(by_member), findings.missing_months),
                  (("keep", "BUILD-A-UNAVAILABLE", _t("BUILD-C-UNAVAILABLE"), "set_coverage", tuple(by_member),
                    (_s("unavailable"),)),), after=base)
    _periods(build, findings, topic, base)
    for copy in findings.copies:
        names = {m.id: (m.name if sum(x.name == m.name for x in topic.members) == 1 else
                        f"{m.name} ({m.package.original_locator.uri.rsplit('/', 1)[-1] or m.package.source_id})")
                 for m in topic.members}
        build.add("membership", ("copy", copy.first, copy.second),
                  _t("BUILD-Q-COPY", first=names[copy.first], second=names[copy.second], shared=copy.shared,
                     rows=copy.lines, only=copy.only_second, examples="\n".join(copy.examples)),
                  build.span((copy.first, copy.second), []),
                  (("copy", "BUILD-A-COPY", _t("BUILD-C-COPY"), "select_members", (copy.second,), (_s("excluded"),)),
                   ("both", "BUILD-A-BOTH-REAL", _t("BUILD-C-BOTH-REAL"), "reject", (copy.second,), ())), after=base)
    for overlap in findings.overlaps:
        build.add("membership", ("overlap", *overlap.member_ids),
                  _t("BUILD-Q-OVERLAP", shared=overlap.shared, rows=overlap.rows, tables=overlap.names,
                     column=overlap.column), build.span(overlap.member_ids, []),
                  (("out", "BUILD-A-OUT", _t("BUILD-C-OUT"), "select_members", overlap.member_ids, (_s("excluded"),)),
                   ("more", "BUILD-A-MORE", _t("BUILD-C-MORE"), "reject", overlap.member_ids, ())), after=base)
    return tuple(build.questions)


def _periods(build, findings: Findings, topic: ConnectedGroup, base) -> None:
    """Lists whose name and rows do not prove a period: one question (the business year: one of its own). Lists whose days
    overlap lists of another period: which of the two is counted, never both."""
    by_member = {m.id: m for m in topic.members}
    unsure = [item for item in findings.periods if item.table_id in by_member]

    def effect(periods: Mapping[str, str]) -> tuple:
        return tuple(StringListValue(kind="string_list", value=(table_id, period)) for table_id, period in periods.items())

    def lines(found) -> str:
        said = []
        for item in found[:_SHOWN]:
            said.append(_t(f"BUILD-L-PERIOD-{item.why}", name=item.name, named=_month(item.named, ""),
                           rows=_month(item.rows, "")) if item.rows else _t("BUILD-L-PERIOD-empty", name=item.name))
        more = [_t("BUILD-M-MORE-LISTS", count=len(found) - _SHOWN)] if len(found) > _SHOWN else []
        return "\n".join([*dict.fromkeys(said), *more])

    fiscal = [item for item in unsure if item.why == "fiscal"]
    starts = year_starts(fiscal)
    if fiscal:
        ids = tuple(item.table_id for item in fiscal)
        choices = tuple((f"start-{start}", _MONTHS[start - 1], _t("BUILD-C-YEAR-START", month=_MONTHS[start - 1],
                         first=_month(min(found.values(), key=period_span), ""),
                         last=_month(max(found.values(), key=period_span), "")), "set_coverage", ids, effect(found))
                        for start, found in starts)
        build.add("coverage", ("year-start", *ids), _t("BUILD-Q-YEAR-START", lists=lines(fiscal)), build.span(ids, []),
                  choices, after=base, other=(ids, ()))
    other = [item for item in unsure if item.why != "fiscal"]
    if other:
        ids = tuple(item.table_id for item in other)
        rows = {item.table_id: item.rows for item in other if item.rows}
        named = {item.table_id: item.named for item in other if item.named}
        choices = []
        if rows:
            choices.append(("rows", "BUILD-A-ROWS", _t("BUILD-C-ROWS"), "set_coverage", ids, effect(rows)))
        if len(named) == len(other):
            choices.append(("names", "BUILD-A-NAMES", _t("BUILD-C-NAMES"), "set_coverage", ids, effect(named)))
        build.add("coverage", ("periods", *ids), _t("BUILD-Q-PERIODS", lists=lines(other)), build.span(ids, []),
                  tuple(choices), after=base, other=(ids, ()))
    held = {m.id: m.period or m.held for m in topic.members if m.id not in topic.doubtful}
    longer, shorter = overlaps(held)
    if longer:
        ids = (*longer, *shorter)
        names = lambda found: ", ".join(f'"{by_member[t].name}"' for t in found[:_SHOWN])
        out = lambda found: (_s("excluded"), *(_s(t) for t in found))
        build.add("membership", ("periods-overlap", *ids),
                  _t("BUILD-Q-PERIOD-OVERLAP", longer=names(longer), shorter=names(shorter)), build.span(ids, []),
                  (("shorter", "BUILD-A-SHORTER", _t("BUILD-C-SHORTER"), "select_members", tuple(longer), out(longer)),
                   ("longer", "BUILD-A-LONGER", _t("BUILD-C-LONGER"), "select_members", tuple(shorter), out(shorter))),
                  after=base)


def _left_out(build, group, periods_of, base) -> None:
    """A list that looks like these lists but was not joined by name and fields: never silently left out."""
    sure = [m for m in group.members if m.id not in group.doubtful]
    if not group.doubtful or not sure:
        return
    by_stem: dict[str, list] = {}
    for member in group.members:
        if member.id in group.doubtful:
            by_stem.setdefault(stem(member.name), []).append(member)
    columns = lambda m: [c.resource.name for c in sorted(m.package.payload.columns, key=lambda c: c.ordinal)]
    for key, found in sorted(by_stem.items()):
        theirs, ours = columns(found[0]), columns(sure[0])
        folded = lambda names: [n.casefold() for n in names]
        reasons = []
        if key not in {stem(m.name) for m in sure}:
            reasons.append(_t("BUILD-M-LEFT-NAME"))
        other = [n for n in theirs if n.casefold() not in folded(ours)]
        if other:
            reasons.append(_t("BUILD-M-LEFT-FIELDS", names=", ".join(f'"{n}"' for n in other)))
        elif folded(theirs) != folded(ours):
            reasons.append(_t("BUILD-M-LEFT-ORDER"))
        ids = tuple(m.id for m in found)
        names = ", ".join(sorted({m.name for m in found}))
        build.add("membership", ("left", *ids),
                  _t("BUILD-Q-LEFT-OUT", names=names, main=", ".join(sorted({m.name for m in sure})[:3]),
                     reason="; ".join(reasons) or _t("BUILD-M-LEFT-OTHER")),
                  build.span(ids, [periods_of[t] for t in ids if periods_of[t]]),
                  (("belongs", "BUILD-A-BELONGS", _t("BUILD-C-BELONGS"), "select_members", ids, ()),
                   ("out", "BUILD-A-SOMETHING-ELSE", _t("BUILD-C-SOMETHING-ELSE"), "select_members", ids, (_s("excluded"),))),
                  build.evidence(group, [(m.id, m.package.payload.columns[0]) for m in found[:3]]), after=base)


def _readings(unproven: Mapping[str, tuple[str, str, str]]) -> str:
    """What the AI reads without evidence, one line per field name, shown inside one question."""
    lines = dict.fromkeys(_t("BUILD-L-READING", name=name, reading=", ".join(x for x in (meaning, unit) if x))
                          for name, meaning, unit in unproven.values())
    if not lines:
        return ""
    more = [_t("BUILD-M-MORE-LISTS", count=len(lines) - _SHOWN)] if len(lines) > _SHOWN else []
    return "\n" + _t("BUILD-M-READS", lines="\n".join([*list(lines)[:_SHOWN], *more]))


def _unread(build, claims, topic, periods_of, base) -> None:
    """Fields whose name says nothing to a reader of English and for which nothing else gave a meaning."""
    unread = [c for c in topic.canonicals if not c.private and all(not_english(n) or cryptic(n) for n in c.names)
              and not any(claims.get(x.resource.id, {}).get("meaning") for x in c.members.values())]
    if not unread:
        return
    ids = tuple(x.resource.id for c in unread for x in c.members.values())
    build.add("mapping", ("unread", *ids), _t("BUILD-Q-UNREAD", names=", ".join(f'"{c.name}"' for c in unread)),
              build.span(ids, []), (("leave", "BUILD-A-KEEP-NAMES", _t("BUILD-C-KEEP-NAMES"), "other", ids, ()),),
              after=base, other=(ids, ()))


def _day(day: dt.date) -> str:
    return f"{day.day} {_MONTHS[day.month - 1]} {day.year}"


def _documents(build, findings: Findings, topic: ConnectedGroup, periods_of, base) -> None:
    """Questions only a document can raise: a change it dates, and where it says something else than the lists."""
    canonicals = {c.id: c for c in topic.canonicals}
    for change in findings.dated:
        canonical = canonicals[change.canonical_id]
        if any(c.kind == "unit" for c in canonical.changes):
            continue  # the values showed it: that question is asked, with this passage
        column_of = {t: c.resource.id for t, c in canonical.members.items()}
        after = tuple(column_of[t] for t in change.after)
        later = after + tuple(column_of[t] for t in change.inside)
        choices = []
        if after and not change.inside:
            lists = ", ".join(change.names)
            choices += [(f"times_{number}", _t("BUILD-A-TIMES", factor=factor),
                         _t("BUILD-C-TIMES", lists=lists, factor=factor), "set_unit", after,
                         (DecimalValue(kind="decimal", value=factor),)) for number, factor in enumerate(change.factors, 1)]
        choices.append(("same", "BUILD-A-SAME-UNIT", _t("BUILD-C-SAME-UNIT"), "set_unit", later,
                        (DecimalValue(kind="decimal", value="1"),)))
        key = "BUILD-Q-TEXT-INSIDE" if change.inside else "BUILD-Q-TEXT-CHANGE"
        build.add("unit", ("text", canonical.id, change.day.isoformat()),
                  _t(key, quote=change.quote, column=canonical.name, day=_day(change.day), lists=", ".join(change.names)),
                  build.span(later, []), tuple(choices), (change.passage.evidence(change.quote),), after=base,
                  other=(after or later, ()))
    for found in findings.disagreements:
        canonical = canonicals[found.canonical_id]
        ids = tuple(c.resource.id for c in canonical.members.values())
        build.add("conflict", ("text", canonical.id),
                  _t("BUILD-Q-TEXT-DIFFERS", quote=found.quote, column=canonical.name, unit=found.unit),
                  build.span(ids, scope_periods(canonical, periods_of)),
                  (("yes", "BUILD-A-LISTS-RIGHT", _t("BUILD-C-LISTS-RIGHT"), "set_mapping", ids, ()),
                   ("no", "BUILD-A-DOCUMENT-RIGHT", _t("BUILD-C-DOCUMENT-RIGHT"), "reject", ids, ())),
                  (found.passage.evidence(found.quote),), after=base)
    asked = {c.canonical_id for c in findings.dated}
    for canonical in topic.canonicals:
        ids = tuple(c.resource.id for c in canonical.members.values())
        if (canonical.private or canonical.id in asked or not set(ids) & set(findings.vague)
                or any(c.kind == "unit" for c in canonical.changes)):
            continue
        build.add("unit", ("vague", canonical.id), _t("BUILD-Q-UNIT-UNKNOWN", column=canonical.name),
                  build.span(ids, scope_periods(canonical, periods_of)),
                  (("same", "BUILD-A-ONE-UNIT", _t("BUILD-C-SAME-UNIT"), "set_unit", ids,
                    (DecimalValue(kind="decimal", value="1"),)),), after=base, other=(ids, ()))


def _codes(build, group, canonical: Canonical, page: CodePage, periods_of, family, base) -> None:
    """All written values of one column on one page: what each means, from when to when, how often."""
    entries: dict[tuple[str, str | None], list[tuple[str, int]]] = {}
    values, tables = [], {m.id: m for m in group.members}
    for table_id, codes in page.meanings.items():
        for code, meaning in sorted(codes.items()):
            count = page.counts[table_id][code]
            entries.setdefault((code, meaning), []).append((periods_of[table_id] or tables[table_id].name, count))
            values.append(StringListValue(kind="string_list", value=(table_id, code, meaning or "", str(count))))
    by_meaning: dict[str | None, list[str]] = {}
    for (code, meaning), found in sorted(entries.items(), key=lambda item: (min(item[1])[0], item[0][0])):
        months = sorted(p for p, _c in found)
        span = _month(months[0], months[0]) if len(months) == 1 else _t(
            "BUILD-M-SPAN", first=_month(months[0], months[0]), last=_month(months[-1], months[-1]))
        by_meaning.setdefault(meaning, []).append(_t("BUILD-L-CODE", code=code, months=span,
                                                     count=sum(c for _p, c in found)))
    lines = "\n".join(_t("BUILD-L-MEANS", meaning=meaning, codes="; ".join(found)) if meaning is not None else
                      _t("BUILD-L-UNKNOWN", codes="; ".join(found)) for meaning, found in by_meaning.items())
    for code, table_id in sorted(page.shifted.items()):
        lines += "\n" + _t("BUILD-L-SHIFT", code=code, when=_month(periods_of[table_id], tables[table_id].name))
    ids = tuple(c.resource.id for c in canonical.members.values())
    unknown = sorted({code for code, meaning in entries if meaning is None})
    if unknown:
        wording = _t("BUILD-Q-CODE-ASK", column=canonical.name, codes=", ".join(f'"{c}"' for c in unknown), lines=lines)
    elif page.list_name:
        wording = _t("BUILD-Q-CODEPAGE", column=canonical.name, list=page.list_name, lines=lines)
    else:
        wording = _t("BUILD-Q-CODEPAGE-STATED", column=canonical.name, lines=lines)
    choices = []
    if not unknown:
        choices.append(("right", "BUILD-A-RIGHT", _t("BUILD-C-RIGHT"), "set_codes", ids, tuple(values)))
    if not page.changed:
        choices.append(("leave", "BUILD-A-LEAVE", _t("BUILD-C-LEAVE"), "set_mapping", ids, ()))
    evidence = tuple(Evidence(content_id=found.resource_id, content_hash=tables[next(iter(canonical.members))].package.package_hash,
                              locator=canonical.members[next(iter(canonical.members))].resource.locator, quote=found.line)
                     for _pair, found in sorted(page.support.items()))
    periods = scope_periods(canonical, periods_of)
    build.add("codes", ("page", canonical.id), wording, build.span(ids, periods), tuple(choices), evidence,
              after=(family,) if family else base, other=(ids, tuple(values)))


def _sale_amounts(build, findings: Findings, periods_of, base) -> None:
    """One question per price column, with three lines as they stand: what a line is worth. Nothing is chosen for him."""
    topic = findings.topic
    if topic is None:
        return
    by_id = {c.id: c for c in topic.canonicals}
    for amount in findings.amounts:
        used = [by_id[i] for i in (amount.price, amount.quantity, amount.discount) if i]
        price = by_id[amount.price]
        names = {"price": price.name, "quantity": by_id[amount.quantity].name if amount.quantity else "",
                 "discount": by_id[amount.discount].name if amount.discount else ""}
        lines = []
        for value, count, off in amount.examples:
            line = _t("BUILD-M-LINE", column=price.name, value=value)
            if amount.quantity:
                line += ", " + _t("BUILD-M-LINE", column=names["quantity"], value=count)
            if amount.discount:
                line += ", " + _t("BUILD-M-LINE", column=names["discount"], value=off or "-")
            lines.append(line)
        wording = _t("BUILD-Q-AMOUNT", **names) + "\n" + "\n".join(lines)
        if amount.fits:
            wording += "\n" + _t("BUILD-M-AMOUNT-FITS", column=amount.fits)
        if amount.returns:
            wording += "\n" + _t("BUILD-M-AMOUNT-RETURNS")
        ids = tuple(c.resource.id for canonical in used for c in canonical.members.values())
        # the columns in their places: the price, the quantity, the discount ("" where there is none)
        parts = StringListValue(kind="string_list", value=tuple(
            next(iter(by_id[i].members.values())).resource.id if i else "" for i in
            (amount.price, amount.quantity, amount.discount)))
        by_mode = {"piece": ("piece", "BUILD-A-PIECE", _t("BUILD-C-PIECE", **names), "set_amount", ids, (_s("piece"), parts)),
                   "line": ("line", "BUILD-A-LINE", _t("BUILD-C-LINE", **names), "set_amount", ids, (_s("line"), parts))}
        if amount.quantity:
            key = "BUILD-C-PRODUCT-DISCOUNT" if amount.discount else "BUILD-C-PRODUCT"
            by_mode["product"] = ("product", "BUILD-A-PRODUCT", _t(key, **names), "set_amount", ids, (_s("product"), parts))
        choices = [by_mode.pop(amount.proposal), *by_mode.values()]  # what the data suggests stands first
        build.add("amount", (price.id,), wording, build.span(ids, scope_periods(price, periods_of)), tuple(choices),
                  after=base)


def scope_periods(canonical: Canonical, periods_of: Mapping[str, str | None]) -> list[str]:
    return [periods_of[t] for t in canonical.members if periods_of[t]]


def _renamed(build, group, canonical: Canonical, periods_of, base, family_question) -> None:
    """One question for the names already joined; one more for each name that only may belong to them."""
    renames = [c for c in canonical.changes if c.kind in ("rename", "possible_rename")]
    if not renames:
        return
    tables = {m.id: m for m in group.members}
    joined = [next((t, c) for t, c in canonical.members.items() if c.resource.name == name) for name in canonical.names]

    def ask(key, pairs, extra=(), after=base):
        ids = tuple(dict.fromkeys([c.resource.id for c in canonical.members.values()] + [c.resource.id for _t, c in extra]))
        extras = tuple(_s(column.resource.id) for _table, column in extra)  # the fields that only may belong
        shown = "\n".join(f'"{column.resource.name}" ({_month(periods_of[t], tables[t].name)})' for t, column in pairs)
        return build.add("mapping", key, _t("BUILD-Q-RENAME", names=shown),
                         build.span(ids, scope_periods(canonical, periods_of)),
                         (("yes", "BUILD-A-YES", _t("BUILD-C-MAPPING"), "set_mapping", ids, ()),
                          ("no", "BUILD-A-NO", _t("BUILD-C-APART"), "reject", ids, (_s("rename"), *extras))),
                         build.evidence(group, pairs), after=after)

    if len(joined) > 1:
        family_question[canonical.id] = ask(("renamed", canonical.id), joined)
    for change in renames:
        if change.kind != "possible_rename":
            continue
        column = next(c for c in tables[change.after_table].package.payload.columns if c.resource.id == change.after_column)
        pair = (change.after_table, column)
        family = family_question.get(canonical.id)
        question = ask(("possible", canonical.id, column.resource.id), joined + [pair], (pair,),
                       (family,) if family else base)
        family_question.setdefault(canonical.id, question)


def _changes(build, group, canonical: Canonical, periods_of, family, base, paged: bool = False, main: bool = False) -> None:
    after = (family,) if family else base
    tables = {m.id: m for m in group.members}
    ids = tuple(c.resource.id for c in canonical.members.values())

    def shown(change):
        return build.evidence(group, [(change.before_table, canonical.members[change.before_table]),
                                      (change.after_table, canonical.members[change.after_table])])

    for change in canonical.changes:
        when = _month(periods_of[change.after_table], tables[change.after_table].name)
        later = tuple(c.resource.id for t, c in canonical.members.items()
                      if (periods_of[t] or "") >= (periods_of[change.after_table] or ""))
        if change.kind == "unit":
            factor = format(round(change.factor, 9), "g")  # what the app saw in the values counts before what the AI says
            before = canonical.members[change.before_table].resource.name
            build.add("unit", (canonical.id, change.after_table),
                      _t("BUILD-Q-UNIT", column=canonical.members[change.after_table].resource.name, period=when,
                         before=f'"{before}" ~ {change.before}', after=change.after),
                      build.span(later, [periods_of[change.after_table]] if periods_of[change.after_table] else []),
                      (("yes", "BUILD-A-YES", _t("BUILD-C-UNIT", period=when, factor=factor), "set_unit", later,
                        (DecimalValue(kind="decimal", value=factor),)),
                       ("same", "BUILD-A-SAME-UNIT", _t("BUILD-C-SAME-UNIT"), "set_unit", later,
                        (DecimalValue(kind="decimal", value="1"),))), shown(change), after=after)
        elif change.kind == "codes" and not paged:
            values = (StringListValue(kind="string_list", value=tuple(change.before.split(", "))),
                      StringListValue(kind="string_list", value=tuple(change.after.split(", "))))
            build.add("codes", (canonical.id, change.after_table),
                      _t("BUILD-Q-CODES", column=canonical.name, period=when, before=change.before, after=change.after),
                      build.span(later, [periods_of[change.after_table]] if periods_of[change.after_table] else []),
                      (("changed", "BUILD-A-CHANGED", _t("BUILD-C-CODES"), "set_codes", later, values),
                       ("same", "BUILD-A-SAME-MEANING", _t("BUILD-C-MAPPING"), "set_mapping", ids, values)),
                      shown(change), after=after)

    for change in canonical.changes:
        if change.kind != "differs" or not main:  # the other lists are not counted with these months
            continue
        when = _month(periods_of[change.after_table], tables[change.after_table].name)
        later = tuple(c.resource.id for t, c in canonical.members.items()
                      if (periods_of[t] or "") >= (periods_of[change.after_table] or ""))
        build.add("conflict", ("differs", canonical.id, change.after_table),
                  _t("BUILD-Q-DIFFERS", column=canonical.members[change.after_table].resource.name, period=when,
                     what=_t(f"BUILD-M-DIFFERS-{change.before.upper()}")), build.span(later, []),
                  (("yes", "BUILD-A-YES", _t("BUILD-C-MAPPING"), "set_mapping", ids, ()),
                   ("no", "BUILD-A-NO", _t("BUILD-C-TYPE-NO"), "reject", later, ())),
                  shown(change), after=after)

    types = [c for c in canonical.changes if c.kind == "type"]
    if types:  # one question for the column, however often its type goes back and forth
        common = Counter(c.type.kind for c in canonical.members.values()).most_common(1)[0][0]
        other: dict[str, list[str]] = {}
        for table_id, column in canonical.members.items():
            if column.type.kind != common:
                other.setdefault(column.type.kind, []).append(table_id)
        detail = "; ".join(_t("BUILD-M-TYPE", kind=_t("BUILD-K-" + kind.upper()),
                              months=_months([periods_of[t] for t in found if periods_of[t]]) or len(found))
                           for kind, found in other.items())
        odd = tuple(canonical.members[t].resource.id for found in other.values() for t in found)
        pairs = [next((t, c) for t, c in canonical.members.items() if c.type.kind == kind) for kind in (common, *other)]
        build.add("conflict", ("type", canonical.id), _t("BUILD-Q-TYPE", column=canonical.name, detail=detail),
                  build.span(odd, [periods_of[t] for found in other.values() for t in found if periods_of[t]]),
                  (("yes", "BUILD-A-YES", _t("BUILD-C-TYPE"), "set_mapping", ids, (_s("exact_cast"),)),
                   ("no", "BUILD-A-NO", _t("BUILD-C-TYPE-NO"), "reject", odd, ())),
                  build.evidence(group, pairs), after=after)


_REFUSING = {"reject", "defer"}


def question_states(questions: Sequence[Question], answers: Mapping[str, str]) -> dict[str, str]:
    """answered | open | deferred | waiting (a needed answer is missing) | not_needed (what it depends on was refused).

    Only what depends on an unanswered or unknown question is held back."""
    by_id = {q.id: q for q in questions}
    result: dict[str, str] = {}
    for question in questions:  # prerequisites come first in the list
        needed = [(by_id[d.id], result[d.id]) for d in question.dependencies]
        refused = any(state == "not_needed" or (state == "answered" and next(
            c.effect.kind for c in q.choices if c.id == answers[q.id]) == "reject") for q, state in needed)
        choice = answers.get(question.id)
        if refused:
            result[question.id] = "not_needed"
        elif any(state != "answered" for _q, state in needed):
            result[question.id] = "waiting"
        elif choice == "dont_know":
            result[question.id] = "deferred"
        else:
            result[question.id] = "answered" if choice else "open"
    return result


def count_clicks(questions: Sequence[Question], answers: Mapping[str, str]) -> int:
    """Decisions the admin submits; "Something else" counts twice (the typed answer is shown and confirmed)."""
    states = question_states(questions, answers)
    return sum(2 if answers.get(q.id) == "other" else 1 for q in questions if states[q.id] in ("answered", "deferred"))
