"""WO-G4 M1b: the measuring step of rule 7c. A pack field is bound to a column AUTOMATICALLY only when the data proves it.

1. Candidates per field: usable columns (rule 1) of a fitting type, ranked by name (id, hints, glossary), at most a setting.
2. Rules that can prove: only the pack's equations over named fields, a sum (with + and -) or a ratio, with their stated tolerance
   (", within N%"; none = exact), read by a strict parser. A part in brackets is left out, so the rule must hold WITHOUT it. Text that
   cannot be read exactly is not used and is reported; an inequality proves nothing and is only reported.
3. Measuring: read-only, one aggregate query per assignment through the connector and its SQL guard; no row is loaded. A row with
   NULL in a used column is checked but does not hold. A constant (also all-zero) column, or fewer informative rows than the
   setting, proves nothing.
4. Proof: exactly one assignment holds at `auto_build.rule_match_share`, all its columns in one table, and the names place every
   field (summands that can swap need a clear name each). Two or more = one doubt with the measured shares. A cap on assignments
   (setting): above it = one doubt, never a partial result.
Only names, counts and shares leave this module, never a data value.
5. R4: the proof records what it was measured on (`measured_on`: source, pack identity, per bound table its structure and content
   digests, the time). The answer model uses an entry only while pack and structure still fit; the refresh measures again or
   withdraws the entries of a table whose content changed.
"""

from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Collection, Mapping, Sequence

from sqlglot import expressions as exp

from autorag.engine import answer_model as am
from autorag.engine import discovery
from autorag.engine import metric_guards as mg
from autorag.engine.config import ConfigService
from autorag.engine.sql_connector import ConnectorSecurityError, ReadOnlySqlConnector

_SECTION = "answer_model"
_IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
_SUM = re.compile(rf"^\s*({_IDENT})((?:\s*[+-]\s*{_IDENT})*)\s*$")
_RATIO = re.compile(rf"^\s*({_IDENT})\s*/\s*({_IDENT})\s*$")
_TERM = re.compile(rf"([+-])\s*({_IDENT})")
_TOLERANCE = re.compile(r",\s*within\s+(\d+(?:\.\d+)?)\s*%\s*$")
_BRACKET = re.compile(r"\([^()]*\)")
_COMPARE = re.compile(r"[<>≤≥]")
_PERCENT = 100.0
_EXACT_EQUATION_ALLOWANCE = 1e-12
SUM, RATIO = "sum", "ratio"
R_RIVALS, R_NAMES, R_CAP, R_NONE, R_TABLES = "rival_assignments", "names_unclear", "cap_reached", am.R_NO_HOLDING, "no_single_table"
R_NO_CANDIDATE, R_NOT_NEEDED = "no_candidate", "summand_not_needed"


@dataclass(frozen=True)
class Equation:
    rule_id: str
    form: str  # "sum" or "ratio"
    total: str
    plus: tuple[str, ...]  # sum: added fields; ratio: (numerator,)
    minus: tuple[str, ...]  # sum: subtracted fields; ratio: (denominator,)
    tolerance: float  # relative share, 0.0 = exact

    @property
    def fields(self) -> tuple[str, ...]:
        return (self.total, *self.plus, *self.minus)


@dataclass(frozen=True)
class ProofResult:
    bound: tuple[am.AdminRecord, ...]  # kind binding, subject = field, evidence: table, column, rule_id, rows_checked, share, alternatives_tried
    doubts: tuple[am.AdminRecord, ...]  # one per question; subject = the fields of the question joined by ","
    readable: tuple[str, ...]  # rule ids read as equations
    inequalities: tuple[str, ...]  # rule ids that only compare (prove nothing)
    unreadable: tuple[str, ...]  # rule ids whose text could not be read exactly
    # what it was measured on: {"source", "pack", "at", "tables": {plan name: {"structure", "content"}}}; None = unknown (an older
    # proof): no automatic binding is taken from it
    measured_on: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class _Settings:
    candidates: int
    max_assignments: int
    min_rows: int
    share: float
    max_terms: int
    batch_size: int

    @classmethod
    def read(cls, service: ConfigService) -> "_Settings":
        cfg = service.load()
        return cls(int(service.engine_setting(_SECTION, "binding_candidates_per_field")),
                   int(service.engine_setting(_SECTION, "binding_max_assignments")),
                   int(service.engine_setting(_SECTION, "binding_min_informative_rows")),
                   float(cfg.get("auto_build.rule_match_share")), int(cfg.get("auto_build.max_rule_terms")),
                   int(service.engine_setting(_SECTION, "binding_measure_batch_size")))


def parse_rule(rule_id: str, text: str, fields: Collection[str], max_terms: int) -> Equation | str:
    """The equation of one rule text, or why it is not one: "inequality" or "unreadable"."""
    if _COMPARE.search(text):
        return "inequality"
    body = _BRACKET.sub(" ", text)  # "(+ other terminal outcomes)": the rule must hold without it
    tolerance = 0.0
    found = _TOLERANCE.search(body)
    if found:
        tolerance, body = float(found.group(1)) / _PERCENT, body[: found.start()]
    sides = body.split("=")
    if "(" in body or ")" in body or len(sides) != 2:
        return "unreadable"
    parsed = [_side(side) for side in sides]
    singles = [i for i, p in enumerate(parsed) if p is not None and p[0] == SUM and not p[2] and not p[3]]
    if len(singles) != 1 or any(p is None for p in parsed):
        return "unreadable"
    total = parsed[singles[0]][1]  # type: ignore[index]
    form, head, plus, minus = parsed[1 - singles[0]]  # type: ignore[misc]
    names = (total, head, *plus, *minus)
    if len(set(names)) != len(names) or not set(names) <= set(fields) or len(names) - 1 > max_terms:
        return "unreadable"
    if form == RATIO:
        return Equation(rule_id, RATIO, total, (head,), tuple(plus), tolerance)
    return Equation(rule_id, SUM, total, (head, *plus), tuple(minus), tolerance)


def _side(text: str) -> tuple[str, str, list[str], list[str]] | None:
    ratio = _RATIO.fullmatch(text)
    if ratio:
        return RATIO, ratio.group(1), [ratio.group(2)], []
    summed = _SUM.fullmatch(text)
    if summed is None:
        return None
    terms = _TERM.findall(summed.group(2))
    return SUM, summed.group(1), [n for s, n in terms if s == "+"], [n for s, n in terms if s == "-"]


def prove_bindings(connector: ReadOnlySqlConnector, snapshot: discovery.Snapshot, classes: Mapping[tuple[str, str, str], str],
                   pack: Mapping[str, Any], *, config_service: ConfigService, hidden_names: Collection[str] = (),
                   source_id: str = "") -> ProofResult:
    """`snapshot`: the scan the measuring runs on (with its statistics); its table digests are recorded in `measured_on`."""
    status = connector.test_connection()
    if not status.ok:
        failure = ConnectorSecurityError(status.message)
        failure.failure_kind = status.failure_kind or "unknown"
        raise failure
    settings = _Settings.read(config_service)
    fields = {str(k): v if isinstance(v, Mapping) else {} for k, v in (pack.get("standard_fields") or {}).items()}
    _, usable = am.usable_columns(snapshot, classes, hidden_names)
    readable, inequalities, unreadable, equations = [], [], [], []
    for rule in pack.get("validation_rules") or ():
        if not isinstance(rule, Mapping):
            continue
        out = parse_rule(str(rule.get("id")), str(rule.get("rule", "")), fields, settings.max_terms)
        bucket = readable if isinstance(out, Equation) else inequalities if out == "inequality" else unreadable
        bucket.append(str(rule.get("id")))
        if isinstance(out, Equation):
            equations.append(out)
    spelled = {f: am.field_spellings(pack, f) for f in fields}
    bound: dict[str, list[am.AdminRecord]] = {}
    doubts: list[am.AdminRecord] = []
    for equation in equations:
        found, rule_doubts = _prove(connector, equation, fields, spelled, usable, settings)
        doubts.extend(rule_doubts)
        for entry in found:
            bound.setdefault(entry.subject, []).append(entry)
    kept = []
    for field, entries in bound.items():  # two rules that place one field on different columns: neither is used
        places = {(dict(e.evidence)["table"], dict(e.evidence)["column"]) for e in entries}
        if len(places) == 1:
            kept.append(entries[0])
        else:
            doubts.append(am.AdminRecord(am.Q_BINDING, field, R_RIVALS, tuple(("rule_id", dict(e.evidence)["rule_id"]) for e in entries)))
    identities = am.table_identities(snapshot)
    used = {plan for (plan, _column) in usable}  # every table the measuring could read (bound entries and doubts alike)
    measured_on = {"source": str(source_id), "pack": am.pack_identity(pack), "at": datetime.now(timezone.utc).isoformat(),
                   "tables": {t: dict(identities[t]) for t in sorted(t for t in used if t in identities)}}
    return ProofResult(tuple(kept), tuple(doubts), tuple(readable), tuple(inequalities), tuple(unreadable), measured_on)


def _prove(connector: ReadOnlySqlConnector, eq: Equation, fields: Mapping[str, Mapping[str, Any]], spelled: Mapping[str, set[str]],
           usable: Mapping[tuple[str, str], discovery.ColumnInfo], settings: _Settings,
) -> tuple[list[am.AdminRecord], list[am.AdminRecord]]:
    subject = am._FIELD_JOIN.join(eq.fields)  # noqa: SLF001
    ranked: dict[str, list[tuple[str, str]]] = {}
    for field in eq.fields:
        fits = [(-am.name_score(spelled[field], c), t, c) for (t, c), info in usable.items()
                if am._type_fits(fields[field], info.type_name) and am.name_score(spelled[field], c) > 0]  # noqa: SLF001
        ranked[field] = [(t, c) for _, t, c in sorted(fits)[: settings.candidates]]
    missing = [field for field, places in ranked.items() if not places]
    if missing:
        return [], [am.AdminRecord(am.Q_BINDING, am._FIELD_JOIN.join(missing), R_NO_CANDIDATE,  # noqa: SLF001
                                  (("rule_id", eq.rule_id), ("candidate_count", "0")))]
    tables = set.intersection(*({t for t, _ in places} for places in ranked.values()))
    if not tables:  # one assignment never mixes tables (grain): only same-table assignments are tried
        return [], [am.AdminRecord(am.Q_BINDING, subject, R_TABLES, (("rule_id", eq.rule_id),))]
    size = sum(math.prod(sum(1 for t, _ in ranked[f] if t == table) for f in eq.fields) for table in tables)
    if size > settings.max_assignments:  # never a partial result
        return [], [am.AdminRecord(am.Q_BINDING, subject, R_CAP, (("rule_id", eq.rule_id), ("assignments", str(size))))]
    tried: dict[tuple, dict[str, str]] = {}
    for table in sorted(tables):
        for pick in itertools.product(*([c for t, c in ranked[f] if t == table] for f in eq.fields)):
            if len(set(pick)) != len(pick):
                continue
            plus, minus = pick[1: 1 + len(eq.plus)], pick[1 + len(eq.plus):]
            key = (table, pick[0], *(sorted(plus) if eq.form == SUM else plus), "-", *(sorted(minus) if eq.form == SUM else minus))
            tried.setdefault(key, dict(zip(eq.fields, pick)) | {"": table})
    mappings = list(tried.values())
    measured = []
    for offset in range(0, len(mappings), settings.batch_size):
        batch = mappings[offset:offset + settings.batch_size]
        measured.extend(zip(_measure_batch(connector, eq, batch[0][""], batch, settings), batch))
    holding = [(m, mapping) for m, mapping in measured if m[2]]
    shares = tuple((f"{mp['']}:{','.join(mp[f] for f in eq.fields)}", f"{m[1]:.4f}") for m, mp in measured)
    if len(holding) != 1:
        reason = R_NONE if not holding else R_RIVALS
        return [], [am.AdminRecord(am.Q_BINDING, subject, reason, (("rule_id", eq.rule_id), *shares))]
    (checked, share, _), mapping = holding[0]
    placed = _place_by_name(eq, mapping, spelled)
    if placed is None:
        return [], [am.AdminRecord(am.Q_BINDING, subject, R_NAMES, (("rule_id", eq.rule_id), *shares))]
    proof = (("rule_id", eq.rule_id), ("rows_checked", str(checked)), ("share", f"{share:.4f}"), ("alternatives_tried", str(len(measured) - 1)))
    exact_holds = _measure(connector, eq, mapping[""], mapping, settings, tolerance=0.0)[2]
    unnecessary = set()
    if eq.form == SUM:
        for field in (*eq.plus, *eq.minus):
            tolerance = 0.0 if exact_holds else eq.tolerance
            if _measure(connector, eq, mapping[""], mapping, settings, omitted=field, tolerance=tolerance)[2]:
                unnecessary.add(field)
    entries = [am.AdminRecord(am.Q_BINDING, f, "proven", (("table", mapping[""]), ("column", c), *proof))
               for f, c in placed.items() if f not in unnecessary]
    return entries, [am.AdminRecord(am.Q_BINDING, field, R_NOT_NEEDED, (("rule_id", eq.rule_id), ("column", mapping[field])))
                     for field in sorted(unnecessary)]


def _place_by_name(eq: Equation, mapping: Mapping[str, str], spelled: Mapping[str, set[str]]) -> dict[str, str] | None:
    """The data proves which columns play which ROLE; fields of one role (summands with the same sign) can swap without changing the
    rule, so each needs the strictly best name among that role's columns. Every column must also fit its own field at least as well
    as any other field of the rule, else the names contradict the data."""
    groups = [(eq.total,), eq.plus, eq.minus]
    placed: dict[str, str] = {}
    for group in groups:
        if eq.form == RATIO or len(group) <= 1:
            placed.update({f: mapping[f] for f in group})
            continue
        columns = [mapping[f] for f in group]
        for field in group:
            scores = sorted(((am.name_score(spelled[field], c), c) for c in columns), reverse=True)
            if scores[0][0] == 0 or (len(scores) > 1 and scores[0][0] == scores[1][0]) or scores[0][1] in placed.values():
                return None
            placed[field] = scores[0][1]
    for field, column in placed.items():
        if any(am.name_score(spelled[other], column) > am.name_score(spelled[field], column) for other in eq.fields):
            return None
    return placed


def _measure(connector: ReadOnlySqlConnector, eq: Equation, table: str, mapping: Mapping[str, str],
             settings: _Settings, *, omitted: str | None = None, tolerance: float | None = None) -> tuple[int, float, bool]:
    return _measure_batch(connector, eq, table, [mapping], settings, omitted=omitted, tolerance=tolerance)[0]


def _measure_batch(connector: ReadOnlySqlConnector, eq: Equation, table: str, mappings: Sequence[Mapping[str, str]],
                   settings: _Settings, *, omitted: str | None = None, tolerance: float | None = None) -> list[tuple[int, float, bool]]:
    """Measure a configured batch of assignments in one aggregate table scan."""
    def num(field: str) -> exp.Expression:
        return exp.Cast(this=exp.column(exp.to_identifier(field)), to=exp.DataType.build("DOUBLE"))

    parts = []
    for index, mapping in enumerate(mappings):
        def column(field: str) -> exp.Expression:
            return exp.column(exp.to_identifier(mapping[field]))
        if eq.form == RATIO:
            right = exp.Div(this=num(mapping[eq.plus[0]]), expression=exp.Nullif(this=num(mapping[eq.minus[0]]), expression=exp.Literal.number(0)))
        else:
            terms = [num(mapping[f]) for f in eq.plus if f != omitted]
            right = terms[0] if terms else exp.Literal.number(0)
            for term in terms[1:]:
                right = exp.Add(this=right, expression=term)
            for field in eq.minus:
                if field != omitted:
                    right = exp.Sub(this=right, expression=num(mapping[field]))
        total = num(mapping[eq.total])
        gap = exp.Abs(this=exp.Sub(this=total, expression=exp.Paren(this=right)))
        filled = [exp.Not(this=exp.Is(this=column(f), expression=exp.Null())) for f in eq.fields]
        allowed = eq.tolerance if tolerance is None else tolerance
        holds = exp.and_(*filled, exp.LTE(this=gap, expression=exp.Add(this=exp.Mul(this=exp.Literal.number(allowed), expression=exp.Abs(this=total)), expression=exp.Literal.number(_EXACT_EQUATION_ALLOWANCE))))
        active = exp.or_(*[exp.or_(exp.Is(this=column(f), expression=exp.Null()), exp.NEQ(this=column(f), expression=exp.Literal.number(0))) for f in eq.fields])
        def count(cond: exp.Expression) -> exp.Expression:
            return exp.Sum(this=exp.Case(ifs=[exp.If(this=cond, true=exp.Literal.number(1))], default=exp.Literal.number(0)))
        parts += [exp.alias_(count(active), f"n{index}"), exp.alias_(count(exp.and_(active, holds)), f"held{index}")]
        for field_index, field in enumerate(eq.fields):
            parts += [exp.alias_(exp.Min(this=num(mapping[field])), f"lo{index}_{field_index}"),
                      exp.alias_(exp.Max(this=num(mapping[field])), f"hi{index}_{field_index}")]
    plan = mg.Decision(True, plan=mg._quote_reserved(exp.select(*parts).from_(mg._table_node(table))), columns=())  # noqa: SLF001
    row = connector.execute_query(plan.sql(connector.dialect))[0]
    results = []
    for index in range(len(mappings)):
        checked, held = int(row[f"n{index}"] or 0), int(row[f"held{index}"] or 0)
        share = held / checked if checked else 0.0
        varied = all(row[f"lo{index}_{i}"] is not None and row[f"lo{index}_{i}"] != row[f"hi{index}_{i}"] for i in range(len(eq.fields)))
        results.append((checked, share, varied and checked >= settings.min_rows and share >= settings.share))
    return results


def measured_result(result: ProofResult, pack: Mapping[str, Any]) -> dict[str, float]:
    """For later runs per database: the fields named in a readable equation, how many were bound automatically, their share, and the
    number of doubts. Whether a binding is RIGHT is counted by the tester against a key, never here."""
    fields = set(pack.get("standard_fields") or {})
    provable = {f for rule in pack.get("validation_rules") or () if isinstance(rule, Mapping) and str(rule.get("id")) in result.readable
                for f in re.findall(_IDENT, _BRACKET.sub(" ", str(rule.get("rule", "")))) if f in fields}
    bound = {e.subject for e in result.bound}
    return {"fields_provable": len(provable), "fields_bound": len(bound), "share_bound": len(bound) / len(provable) if provable else 0.0,
            "doubts": len(result.doubts)}
