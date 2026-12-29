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
from autorag.engine.build_prompts import texts
from autorag.engine.package_render import column_line
from autorag.engine.source_package import Dependency, Evidence

_MONTHS = ("January February March April May June July August September October November December").split()


def _month(period: str | None, fallback: str) -> str:
    return f"{_MONTHS[int(period[5:]) - 1]} {period[:4]}" if period else fallback


def _t(key: str, **values: Any) -> str:
    return texts()[key].format(**values)


def _s(value: str) -> StringValue:
    return StringValue(kind="string", value=value)


def _months(periods: Sequence[str]) -> str:
    return ", ".join(_month(p, p) for p in sorted(periods))


class _Builder:
    def __init__(self, examples: int):
        self.examples = examples
        self.questions: list[Question] = []

    def span(self, subjects: Sequence[str], periods: Sequence[str]) -> QuestionScope:
        start = end = None
        if periods:
            first, last = min(periods), max(periods)
            start = dt.datetime(int(first[:4]), int(first[5:]), 1, tzinfo=dt.timezone.utc)
            year, month = int(last[:4]) + int(last[5:]) // 12, int(last[5:]) % 12 + 1
            end = dt.datetime(year, month, 1, tzinfo=dt.timezone.utc)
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
            after: Sequence[Question] = ()) -> Question:
        """choices: (id, label key, consequence, effect kind, targets, values)."""
        made = [Choice(id=cid, label=_t(label), consequence=consequence,
                       effect=ChoiceEffect(kind=effect, target_ids=tuple(targets), values=tuple(values)))
                for cid, label, consequence, effect, targets, values in choices]
        made.append(Choice(id="other", label=_t("BUILD-A-OTHER"), consequence=_t("BUILD-C-OTHER"),
                           effect=ChoiceEffect(kind="other", target_ids=(), values=())))
        made.append(Choice(id="dont_know", label=_t("BUILD-A-UNKNOWN"), consequence=_t("BUILD-C-UNKNOWN"),
                           effect=ChoiceEffect(kind="defer", target_ids=(), values=())))
        identity = hashlib.sha256(json.dumps([kind, *key]).encode("utf-8")).hexdigest()[:16]
        proposal = hashlib.sha256(json.dumps([kind, wording, [c.model_dump(mode="json") for c in made],
                                              [e.quote for e in evidence]], sort_keys=True).encode("utf-8")).hexdigest()
        question = Question(id=f"q:{kind}:{identity}", kind=kind, proposal_hash=proposal, subject_ids=scope.subject_ids,
                            scope=scope, choices=tuple(made), evidence=evidence, wording=wording, state="open",
                            dependencies=tuple(Dependency(kind="decision", id=q.id, revision=q.proposal_hash) for q in after))
        self.questions.append(question)
        return question


def make_questions(groups: Sequence[ConnectedGroup], claims: Mapping[str, Mapping[str, str]],
                   settings: Mapping[str, Any]) -> tuple[Question, ...]:
    """Questions in the order of section 5. `claims`: resource id -> {field: supported text}."""
    size = lambda g: sum(len(m.package.payload.columns) for m in g.members)  # sixty tiny lists are not the main topic
    groups = tuple(sorted(groups, key=lambda g: (not g.series, -size(g), g.members[0].name)))
    if not groups:
        return ()
    build = _Builder(int(settings["examples"]))
    periods_of = {m.id: m.period for g in groups for m in g.members}

    def group_line(group: ConnectedGroup) -> str:
        names = sorted({m.name for m in group.members})
        periods = sorted(m.period for m in group.members if m.period)
        if group.series and periods:
            return f"{names[0]} … {names[-1]}: " + _t("BUILD-M-MONTHS", first=_month(periods[0], ""),
                                                      last=_month(periods[-1], ""), count=len(group.members))
        return f"{', '.join(names)} ({len(group.members)})"

    many = tuple(g for g in groups if len(g.members) > 1)
    review = None
    if many:
        tables = tuple(m.id for g in many for m in g.members)
        review = build.add("membership", tables, _t("BUILD-Q-MEMBERS", groups="\n".join(group_line(g) for g in many)),
                           build.span(tables, [periods_of[t] for t in tables if periods_of[t]]),
                           (("yes", "BUILD-A-YES", _t("BUILD-C-MEMBERS"), "select_members", tables, ()),
                            ("separate", "BUILD-A-SEPARATE", _t("BUILD-C-SEPARATE"), "reject", tables, ())))
    base = (review,) if review else ()

    # grain, identity, repeats and corrections: the largest group and every series in which the app saw repeats
    identity_of: dict[int, Question] = {}
    detailed = [(n, g) for n, g in enumerate(groups)
                if g.series and (n == 0 or any(r.identical or r.conflicting for _c, r in g.identity))]
    for number, group in detailed:
        tables = tuple(m.id for m in group.members)
        scope = build.span(tables, [m.period for m in group.members if m.period])
        kinds = Counter(claims.get(t, {}).get("row_kind") for t in tables)
        kinds.pop(None, None)
        proposed = ", ".join(f"{k} {n}" for k, n in kinds.most_common())
        build.add("grain", tables, _t("BUILD-Q-GRAIN") + (f" ({proposed})" if proposed else ""), scope,
                  (("event", "BUILD-A-EVENT", _t("BUILD-C-GRAIN"), "set_grain", tables, (_s("event"),)),
                   ("snapshot", "BUILD-A-SNAPSHOT", _t("BUILD-C-GRAIN"), "set_grain", tables, (_s("snapshot"),)),
                   ("cumulative", "BUILD-A-CUMULATIVE", _t("BUILD-C-GRAIN"), "set_grain", tables, (_s("cumulative"),))),
                  after=base)
        if not group.identity:
            continue
        canonicals = {c.id: c for c in group.canonicals}
        best, repeats = max(group.identity, key=lambda item: item[1].identical + item[1].conflicting > 0)
        column = canonicals[best]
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
            build.add("correction", ("later", *ids),
                      _t("BUILD-Q-CORRECTION", count=repeats.conflicting, column=column.name, marker=marker),
                      build.span(ids, scope_periods(column, periods_of)),
                      (("replace", "BUILD-A-REPLACE", _t("BUILD-C-REPLACE"), "set_correction_rule", ids + marker_ids, (_s("later_replaces"),)),
                       ("both", "BUILD-A-KEEP-BOTH", _t("BUILD-C-KEEP-BOTH"), "set_correction_rule", ids, (_s("keep_all"),))),
                      after=(identity,))

    markers = {column_id for g in groups for _c, r in g.identity for column_id, _v in r.markers}

    # the clear matches of all groups as one list
    clear, lines = [], []
    for group in groups:
        found = []
        for canonical in group.canonicals:
            ids = [c.resource.id for c in canonical.members.values()]
            if len(canonical.members) > 1 and len(canonical.names) == 1 and not canonical.changes and not set(ids) & markers:
                clear += ids
                found.append(f'"{canonical.name}" ({len(canonical.members)}/{len(group.members)})')
        if found:
            lines.append(f"{group.members[0].name}: " + ", ".join(found))
    if clear:
        build.add("mapping", clear, _t("BUILD-Q-CLEAR", list="\n".join(lines)), build.span(clear, []),
                  (("yes", "BUILD-A-YES", _t("BUILD-C-MAPPING"), "set_mapping", clear, ()),
                   ("no", "BUILD-A-NO", _t("BUILD-C-APART"), "reject", clear, ())), after=base)

    # renamed, then units, codes and types of each column
    family_question: dict[str, Question] = {}
    for group in groups:
        for canonical in group.canonicals:
            _renamed(build, group, canonical, periods_of, base, family_question)
    for group in groups:
        for canonical in group.canonicals:
            _changes(build, group, canonical, periods_of, family_question.get(canonical.id), base)

    seen: set[tuple[str, str]] = set()
    for group in groups:
        by_id = {c.id: c for c in group.canonicals}
        for canonical_id, target in group.links:
            canonical = by_id[canonical_id]
            if (canonical.name, target) in seen:
                continue
            seen.add((canonical.name, target))
            ids = tuple(c.resource.id for c in canonical.members.values())
            build.add("relationship", (canonical.name, target), _t("BUILD-Q-LINK", column=canonical.name, target=target),
                      build.span(ids, scope_periods(canonical, periods_of)),
                      (("yes", "BUILD-A-YES", _t("BUILD-C-LINK"), "set_relationship", ids, (_s(target),)),
                       ("no", "BUILD-A-NO", _t("BUILD-C-NO-LINK"), "reject", ids, (_s(target),))),
                      build.evidence(group, list(canonical.members.items())[:1]), after=base)
    documents: dict[str, set[str]] = {}
    for group in groups:
        for name, ids in group.side_tables:
            documents.setdefault(name, set()).update(ids)
    for name, ids in sorted(documents.items()):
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
                       _t("BUILD-Q-MISSING", column=canonical.name, periods=_months(periods) or ", ".join(m.name for m in absent)))
            family = family_question.get(canonical.id)
            build.add("coverage", ("absent", canonical.id), wording, build.span(ids, periods),
                      (("keep", "BUILD-A-UNAVAILABLE", _t("BUILD-C-UNAVAILABLE"), "set_coverage", ids, (_s("unavailable"),)),
                       ("exclude", "BUILD-A-EXCLUDE", _t("BUILD-C-EXCLUDE"), "set_coverage", ids, (_s("excluded"),))),
                      after=(family,) if family else base)
    return tuple(build.questions)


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
        shown = "\n".join(f'"{column.resource.name}" ({_month(periods_of[t], tables[t].name)})' for t, column in pairs)
        return build.add("mapping", key, _t("BUILD-Q-RENAME", names=shown),
                         build.span(ids, scope_periods(canonical, periods_of)),
                         (("yes", "BUILD-A-YES", _t("BUILD-C-MAPPING"), "set_mapping", ids, ()),
                          ("no", "BUILD-A-NO", _t("BUILD-C-APART"), "reject", ids, ())),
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


def _changes(build, group, canonical: Canonical, periods_of, family, base) -> None:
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
        elif change.kind == "codes":
            values = (StringListValue(kind="string_list", value=tuple(change.before.split(", "))),
                      StringListValue(kind="string_list", value=tuple(change.after.split(", "))))
            build.add("codes", (canonical.id, change.after_table),
                      _t("BUILD-Q-CODES", column=canonical.name, period=when, before=change.before, after=change.after),
                      build.span(later, [periods_of[change.after_table]] if periods_of[change.after_table] else []),
                      (("changed", "BUILD-A-CHANGED", _t("BUILD-C-CODES"), "set_codes", later, values),
                       ("same", "BUILD-A-SAME-MEANING", _t("BUILD-C-MAPPING"), "set_mapping", ids, values)),
                      shown(change), after=after)

    types = [c for c in canonical.changes if c.kind == "type"]
    if types:  # one question for the column, however often its type goes back and forth
        common = Counter(c.type.kind for c in canonical.members.values()).most_common(1)[0][0]
        other: dict[str, list[str]] = {}
        for table_id, column in canonical.members.items():
            if column.type.kind != common:
                other.setdefault(column.type.kind, []).append(table_id)
        detail = "; ".join(f"{kind}: {_months([periods_of[t] for t in found if periods_of[t]]) or len(found)}"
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
