"""run-measures: THE BUILD MAKES THE MEASURES ITSELF (CARD 2 of run-model-link-design-top/final.txt, owner path steps 6, 7, 9).

Without a pack (or beside it) the answer model gets generated measures from the discovered model. Pure: reads no database and
calls no model. Same path as pack measures: each generated measure is an `mg.Measure` in the same model (same guards, same rights,
same hidden-name rule, because only `answer_model.usable_columns` enter) and each formula goes through `formula_ast.check_formula`.
A pack term always wins on a name clash.

What answers at once (G2): number of rows of a table, number of different values of a PROVEN key (a link column over an accepted
link), smallest / largest value of a date or number column. What waits for the administrator (G3): sum, average, last value; each
proposal carries a reason in words and is CLEAR (may be confirmed together) or DOUBTFUL (one by one). Ids, codes, years, phone and
postal numbers give no measure at all. The admin's decision is one `answer_model.Confirmation` of kind "measure" (the existing store
for admin decisions: admin items, carried by every rebuild and daily update; no second store).

Idea known from Cube's data-model generation (count + sum from the schema by column names); idea only, no code taken.
"""

from __future__ import annotations

import datetime as _dt
import os
import re
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any, Collection, Mapping, Sequence

from autorag.engine import discovery
from autorag.engine import formula_ast as fa
from autorag.engine import metric_guards as mg
from autorag.engine.config import ConfigService

_SECTION = "generated_measures"
Q_MEASURE = "measure"  # Confirmation.kind of one admin decision about a column's measures
# choices of the admin (Confirmation.choice); "" or WITHDRAWN = no decision (taken back)
SUM, AVG, LAST, HIDDEN, WITHDRAWN = "sum", "avg", "last", "hidden", "withdrawn"
CHOICES = (SUM, AVG, LAST, HIDDEN)
CLEAR, DOUBTFUL = "clear", "doubtful"
READY, WAITING = "ready", "waiting"
# proposal kinds (why a column is in the admin list)
P_AMOUNT, P_RATE, P_STOCK, P_UNKNOWN, P_FEW_VALUES, P_KIND_CHANGED = "amount", "rate", "stock", "unknown", "few_values", "kind_changed"
_FIGURE = "gf"  # figure (metric) ids: gf_...
_PREFIX = "gm"  # measure ids: gm_<table>_<column>[_<role>]; an identifier the formula check reads as a measure name
_ROLE_ROWS, _ROLE_KEYS, _ROLE_LAST = "rows", "keys", "last"
_ADDITIVE, _NON_ADDITIVE, _SEMI_LAST = "additive", "non_additive", mg._SEMI_PREFIX + mg._SEMI_LAST  # noqa: SLF001
_FEW_VALUES_REASON = "too_few_values"  # discovery's sensitive_reason of the privacy rule (min_value_check_rows), never lowered here
_SPLIT = re.compile(r"[^A-Za-z0-9]+|(?<=[a-z0-9])(?=[A-Z])")
_IDENT = re.compile(r"[^A-Za-z0-9_]+")
_OFFSET_TYPES = frozenset({"datetimeoffset"})


@dataclass(frozen=True)
class Settings:
    """`generated_measures` in g1_config.yaml (topic "Measures"; names in ui/settings.proposal.yaml)."""
    enabled: bool
    rate_words: frozenset[str]
    stock_words: frozenset[str]
    amount_words: frozenset[str]
    no_measure_words: frozenset[str]
    status_words: frozenset[str]
    time_types: frozenset[str]

    @classmethod
    def read(cls, service: ConfigService) -> "Settings":
        def words(key: str) -> frozenset[str]:
            return frozenset(str(w).casefold() for w in service.engine_setting(_SECTION, key) or ())

        return cls(bool(service.engine_setting(_SECTION, "enabled")), words("rate_words"), words("stock_words"),
                   words("amount_words"), words("no_measure_words"), words("status_words"),
                   frozenset(str(t).lower() for t in service.engine_setting("answer_model", "time_types")))


@dataclass(frozen=True)
class GeneratedSpec:
    """One generated figure: what the catalogue turns into a `metric_builder.MetricSpec` (READY) or a waiting word (WAITING)."""
    metric_id: str
    name: str
    formula: str
    aliases: tuple[str, ...]
    definition: str
    state: str
    table: str
    column: str


@dataclass(frozen=True)
class Proposal:
    """One line of the admin page: a column (subject "table.column") with the Build's proposal and the admin's decision."""
    subject: str
    table: str
    column: str
    kind: str  # P_*
    proposal: str  # SUM | AVG | LAST | "" (no preselection)
    certainty: str  # CLEAR | DOUBTFUL
    reason: str  # words
    allowed: tuple[str, ...]  # choices the page may offer
    name: str  # readable name proposed
    date_columns: tuple[str, ...] = ()  # several = the admin chooses the date column
    decision: str = ""  # the admin's stored choice ("" = none)
    decided_by: str = ""
    decided_at: str = ""


@dataclass(frozen=True)
class Generated:
    measures: tuple[mg.Measure, ...]
    specs: tuple[GeneratedSpec, ...]
    proposals: tuple[Proposal, ...]
    time_choices: Mapping[str, str]  # plan table name -> date column the admin chose through a measure decision


def _text(service: ConfigService, key: str, **values: Any) -> str:
    return str(service.get_message(key, **values))


def words_of(name: str) -> tuple[str, ...]:
    """The words of a column name: snake, camel and digits split; case kept for the name shown, folded for matching."""
    return tuple(w for w in _SPLIT.split(name) if w)


def _has(name: str, vocabulary: Collection[str]) -> bool:
    folded = {w.casefold() for w in words_of(name)} | {name.casefold()}
    return bool(folded & set(vocabulary))


def _ident(*parts: str) -> str:
    return _IDENT.sub("_", "_".join((_PREFIX, *parts))).strip("_").lower()


def base_type(declared: str | None) -> str:
    return mg._base_type(declared or "")  # noqa: SLF001


def _is_date(info: discovery.ColumnInfo, settings: Settings) -> bool:
    return base_type(info.type_name) in settings.time_types


def _is_number(info: discovery.ColumnInfo) -> bool:
    return mg.is_numeric_type(info.type_name)


def _value_evidence(info: discovery.ColumnInfo) -> bool:
    """Evidence from the KIND of values (never a value): a numeric declared type, checked, no mixed kinds, more than one value."""
    return (_is_number(info) and info.checked and not info.type_inference_mixed and not info.not_comparable
            and (info.distinct_count is None or info.distinct_count > 1))


def generate(names: Mapping[str, tuple[str, discovery.TableInfo]], usable: Mapping[tuple[str, str], discovery.ColumnInfo],
             keys: Mapping[str, list[tuple[str, ...]]], links: Sequence[mg.Link], decisions: Sequence[Any], taken: Collection[str],
             time_picks: Mapping[str, str], *, config_service: ConfigService, hidden_names: Collection[str] = ()) -> Generated:
    """`names`/`usable`/`keys`/`links`: as `answer_model.build_answer_model` computed them (only usable columns, hidden names out).
    `decisions`: the admin's Confirmations of kind "measure" (others are ignored). `taken`: normalised pack names (fields, KPI ids,
    KPI names and glossary words): a generated name or word equal to one is dropped (the pack wins). `time_picks`: plan table ->
    the admin's table-level date column choice."""
    settings = Settings.read(config_service)
    if not settings.enabled:
        return Generated((), (), (), {})
    chosen = {d.subject: d for d in decisions if getattr(d, "kind", "") == Q_MEASURE and d.choice not in ("", WITHDRAWN)}
    labels = {plan: info.name for plan, info in names.values()}
    keyed = {(t, c) for t, sets in keys.items() for k in sets for c in k}
    linked = {(l.child_table, l.child_column) for l in links} | {(l.parent_table, l.parent_column) for l in links}
    # a column name used by measure columns in two tables: names carry the table, the short name belongs to several figures
    candidates = [(t, c) for (t, c), i in usable.items() if (_is_number(i) or _is_date(i, settings)) and not i.not_comparable]
    shared = Counter(c.casefold() for _, c in candidates)
    measures: list[mg.Measure] = []
    specs: list[GeneratedSpec] = []
    proposals: list[Proposal] = []
    time_choices: dict[str, str] = {}
    for plan, info in names.values():
        table = labels[plan]
        dated = tuple(c.name for c in info.columns if (plan, c.name) in usable and _is_date(usable[(plan, c.name)], settings))
        for c in info.columns:
            decision = chosen.get(f"{plan}.{c.name}")
            if decision is not None and decision.time_column and decision.time_column in dated and plan not in time_picks:
                time_choices.setdefault(plan, decision.time_column)
        time = time_picks.get(plan) or time_choices.get(plan) or (dated[0] if len(dated) == 1 else None)
        date_words = _date_words(config_service, plan, time, dated, usable)
        status = next((c.name for c in info.columns if (plan, c.name) in usable and _has(c.name, settings.status_words)), None)
        row_column = _row_column(plan, info, usable, keys)
        if row_column is not None:  # G2: number of rows, answers at once
            ident = _ident(plan, _ROLE_ROWS)  # ids from the plan name: the same table name in two schemas never shares one
            definition = (_text(config_service, "MEA-DEF-ROWS-STATUS", table=table, status=status) if status
                          else _text(config_service, "MEA-DEF-ROWS", table=table)) + date_words
            measures.append(mg.Measure(ident, plan, row_column, additivity=_ADDITIVE, column_type=usable[(plan, row_column)].type_name))
            specs.append(GeneratedSpec(ident, _text(config_service, "MEA-NAME-ROWS", table=table), f"COUNT({ident})",
                                       (_text(config_service, "MEA-ALIAS-ROWS", table=table),), definition, READY, plan, row_column))
        for column in sorted({c for t, c in linked if t == plan and (t, c) in usable and (t, c) not in keyed}):
            ident = _ident(plan, column, _ROLE_KEYS)  # G2: different values of a PROVEN key (the child side of an accepted link)
            measures.append(mg.Measure(ident, plan, column, additivity=_NON_ADDITIVE, column_type=usable[(plan, column)].type_name))
            shown = _shown(config_service, "MEA-NAME-KEYS", column, table, shared)
            specs.append(GeneratedSpec(ident, shown[0], f"COUNT(DISTINCT {ident})", shown[1:],
                                       _text(config_service, "MEA-DEF-KEYS", column=column, table=table) + date_words, READY, plan, column))
        for c in info.columns:
            place = (plan, c.name)
            column_info = usable.get(place)
            if column_info is None or place in keyed or place in linked or column_info.not_comparable:
                continue
            if _has(c.name, settings.no_measure_words):
                continue  # ids, codes, years, phone and postal numbers: no measure
            date, number = _is_date(column_info, settings), _is_number(column_info)
            if not (date or number):
                continue
            subject = f"{plan}.{c.name}"
            decision = chosen.get(subject)
            if decision is not None and decision.choice == HIDDEN:
                proposals.append(_proposal(config_service, settings, plan, table, c.name, column_info, dated, shared, decision))
                continue
            base = _ident(plan, c.name)
            kind_ok = decision is None or not decision.column_kind or decision.column_kind == base_type(column_info.type_name)
            confirmed = decision.choice if decision is not None and kind_ok else ""
            allowed = _allowed(c.name, settings) if number else ()
            if confirmed and confirmed not in allowed:
                confirmed = ""  # a choice the rules forbid (sum of a rate) is never used, whatever is stored
            additivity = _ADDITIVE if confirmed == SUM else _NON_ADDITIVE
            measures.append(mg.Measure(base, plan, c.name, additivity=additivity, column_type=column_info.type_name))
            offset = base_type(column_info.type_name) in _OFFSET_TYPES
            extra = _text(config_service, "MEA-DEF-OFFSET", column=c.name) if offset else ""
            for role, key in (("MIN", "MEA-NAME-MIN-DATE" if date else "MEA-NAME-MIN"), ("MAX", "MEA-NAME-MAX-DATE" if date else "MEA-NAME-MAX")):
                shown = _shown(config_service, key, c.name, table, shared, decision)
                definition = _text(config_service, f"MEA-DEF-{role}", column=c.name, table=table) + extra
                specs.append(GeneratedSpec(f"{base}_{role.lower()}", shown[0], f"{role}({base})", shown[1:], definition, READY,
                                           plan, c.name))
            if not number:
                continue
            proposals.append(_proposal(config_service, settings, plan, table, c.name, column_info, dated, shared, decision, kind_ok))
            for choice, key, formula_of in ((SUM, "MEA-NAME-SUM", "SUM({})"), (AVG, "MEA-NAME-AVG", "AVG({})"),
                                            (LAST, "MEA-NAME-LAST", "SUM({})")):
                if choice not in allowed or (confirmed and confirmed != choice):
                    continue  # a choice the rules forbid is never offered; once decided, the other choices are not waiting
                ident = f"{base}_{_ROLE_LAST}" if choice == LAST else f"{base}_{choice}"
                state = READY if confirmed == choice else WAITING
                if choice == LAST and state == READY:
                    measures.append(mg.Measure(ident, plan, c.name, additivity=_SEMI_LAST, column_type=column_info.type_name))
                measure_name = ident if choice == LAST else base
                shown = _shown(config_service, key, c.name, table, shared, decision if confirmed == choice else None)
                definition = _text(config_service, f"MEA-DEF-{choice.upper()}", column=c.name, table=table) + date_words
                specs.append(GeneratedSpec(f"{base}_{choice}", shown[0], formula_of.format(measure_name), shown[1:], definition,
                                           state, plan, c.name))
        for c in info.columns:  # G8: hidden by the privacy rule "few values": a proposal, never used before the admin's review
            if ((plan, c.name) not in usable and c.sensitive and c.sensitive_reason == _FEW_VALUES_REASON
                    and not _hidden(c.name, hidden_names)):  # a hidden name is never named, not even in the admin list
                proposals.append(Proposal(f"{plan}.{c.name}", plan, c.name, P_FEW_VALUES, "", DOUBTFUL,
                                          _text(config_service, "MEA-WHY-FEW-VALUES"), (), c.name))
    specs = _drop_taken(specs, taken)
    measures = _checked(measures, specs)
    kept = {m.id for m in measures}
    specs = [replace(s, metric_id=_FIGURE + s.metric_id[len(_PREFIX):]) for s in specs
             if s.state == WAITING or _formula_names(s.formula) <= kept]  # figure ids never equal a measure id
    return Generated(tuple(measures), tuple(specs), tuple(sorted(proposals, key=lambda p: p.subject)), time_choices)


def _hidden(name: str, hidden_names: Collection[str]) -> bool:
    from autorag.engine import knowledge_model as km  # the one hidden-name rule (answer_model.usable_columns uses the same)

    hidden = tuple(hidden_names)
    return bool(hidden) and km.redact_hidden(name, hidden) != name


def _formula_names(formula: str) -> set[str]:
    return set(re.findall(rf"\b{_PREFIX}_[a-z0-9_]+\b", formula))


def _checked(measures: list[mg.Measure], specs: list[GeneratedSpec]) -> list[mg.Measure]:
    """Every formula through the existing formula check (the same as pack formulas); a measure only used by refused formulas goes."""
    by_id = {m.id: m for m in measures}
    good: set[str] = set()
    for spec in specs:
        if spec.state != READY:
            continue
        check = fa.check_formula(spec.formula, measures=by_id, dimensions={})
        if check.ok:
            good |= _formula_names(spec.formula)
    return [m for m in measures if m.id in good]


def _row_column(plan: str, info: discovery.TableInfo, usable: Mapping[tuple[str, str], discovery.ColumnInfo],
                keys: Mapping[str, list[tuple[str, ...]]]) -> str | None:
    """The column a row count counts: a column of the first proven key (never empty), else a usable column that is never empty."""
    for key in keys.get(plan, ()):
        for column in key:
            if (plan, column) in usable:
                return column
    for c in info.columns:
        if (plan, c.name) in usable and not usable[(plan, c.name)].not_comparable and (
                not c.nullable or (c.fill_rate is not None and c.fill_rate >= 1.0)):
            return c.name
    return None


def _date_words(service: ConfigService, plan: str, time: str | None, dated: Sequence[str],
                usable: Mapping[tuple[str, str], discovery.ColumnInfo]) -> str:
    """G5: the definition names the date column used; several without a choice = "all dates" (a period question is refused)."""
    if time:
        offset = base_type(usable[(plan, time)].type_name) in _OFFSET_TYPES if (plan, time) in usable else False
        return _text(service, "MEA-DEF-DATE", column=time) + (_text(service, "MEA-DEF-OFFSET", column=time) if offset else "")
    if len(dated) > 1:
        return _text(service, "MEA-DEF-ALL-DATES", columns=", ".join(dated))
    return ""


def _allowed(column: str, settings: Settings) -> tuple[str, ...]:
    """Rates, percentages, ratios, scores, prices: never a sum. Balances and stock: last value, never a sum over time."""
    if _has(column, settings.rate_words):
        return (AVG, HIDDEN)
    if _has(column, settings.stock_words):
        return (LAST, AVG, HIDDEN)
    return (SUM, AVG, LAST, HIDDEN)


def _proposal(service: ConfigService, settings: Settings, plan: str, table: str, column: str, info: discovery.ColumnInfo,
              dated: Sequence[str], shared: Counter[str], decision: Any = None, kind_ok: bool = True) -> Proposal:
    evidence = _value_evidence(info)
    if not kind_ok:
        kind, proposal, certainty, why = P_KIND_CHANGED, "", DOUBTFUL, "MEA-WHY-KIND-CHANGED"
    elif _has(column, settings.rate_words):
        kind, proposal, certainty, why = P_RATE, AVG, DOUBTFUL, "MEA-WHY-RATE"
    elif _has(column, settings.stock_words):
        kind, proposal = P_STOCK, LAST
        certainty, why = (CLEAR, "MEA-WHY-STOCK") if evidence and len(dated) == 1 else (DOUBTFUL, "MEA-WHY-STOCK-DATES")
    elif _has(column, settings.amount_words) and evidence:
        kind, proposal, certainty, why = P_AMOUNT, SUM, CLEAR, "MEA-WHY-AMOUNT"
    else:
        kind, proposal, certainty, why = P_UNKNOWN, "", DOUBTFUL, "MEA-WHY-UNKNOWN"
    name = column if shared[column.casefold()] == 1 else _text(service, "MEA-IN-TABLE", name=column, table=table)
    stored = decision.choice if decision is not None and decision.choice not in ("", WITHDRAWN) and kind_ok else ""
    return Proposal(f"{plan}.{column}", plan, column, kind, proposal, certainty, _text(service, why, column=column), _allowed(column, settings),
                    (decision.name if decision is not None and decision.name else name), tuple(dated) if len(dated) > 1 else (),
                    stored, getattr(decision, "by", "") if stored else "", getattr(decision, "at", "") if stored else "")


def _shown(service: ConfigService, key: str, column: str, table: str, shared: Counter[str], decision: Any = None) -> tuple[str, ...]:
    """(name, *other words) of a figure. Unique column name: the natural form ("total amount") plus the form with the table. A column
    name two tables share: the form with the table is the name; the short form is a word of several figures (ask back, never one)."""
    own = decision.name if decision is not None and getattr(decision, "name", "") else column
    short = _text(service, key, column=own)
    full = _text(service, "MEA-IN-TABLE", name=short, table=table)
    others = tuple(getattr(decision, "words", ()) or ()) if decision is not None else ()
    if shared[column.casefold()] > 1 and not (decision is not None and getattr(decision, "name", "")):
        return (full, short, *others)
    return (short, full, *others)


def _norm(text: str) -> str:
    return re.sub(r"\W+", "_", text.casefold()).strip("_")


def _drop_taken(specs: list[GeneratedSpec], taken: Collection[str]) -> list[GeneratedSpec]:
    """The pack wins: a generated figure whose NAME is a pack term goes; a generated other word equal to a pack term is dropped."""
    blocked = {_norm(t) for t in taken}
    out = []
    for spec in specs:
        if _norm(spec.name) in blocked or spec.metric_id in blocked:
            continue
        out.append(replace(spec, aliases=tuple(a for a in spec.aliases if _norm(a) not in blocked)))
    return out


# ---------------------------------------------------------------------------------------------------- functions for the page

def decision(subject: str, choice: str, *, by: str, table: str = "", column: str = "", column_type: str = "", name: str = "",
             words: Sequence[str] = (), time_column: str = "", now: _dt.datetime | None = None) -> Any:
    """One admin decision as the existing store's record (`answer_model.Confirmation`, kind "measure")."""
    from autorag.engine import answer_model as am  # late: answer_model imports this module

    if choice not in (*CHOICES, WITHDRAWN):
        raise ValueError(choice)
    at = (now or _dt.datetime.now(_dt.timezone.utc)).isoformat(timespec="seconds")
    return am.Confirmation(Q_MEASURE, subject, choice, table=table, column=column, name=name.strip(),
                           words=tuple(w.strip() for w in words if w and w.strip()), time_column=time_column,
                           column_kind=base_type(column_type), by=by, at=at)


def current_build(store: Any, source_id: str, *, config_service: ConfigService, pack: Mapping[str, Any] | None = None,
                  hidden_names: Sequence[str] = ()) -> Any:
    """The answer model of the active generation exactly as the answers build it (`answer_factory.GenerationModels`: structure
    snapshot, G5 tags with the admin's accepted review, stored admin decisions, binding proof, hidden names). None = no build yet."""
    from autorag.engine import answer_model as am  # late imports: these modules import this one
    from autorag.engine import knowledge_build as kb
    from autorag.engine import source_review as sr

    generation = store.active_generation()
    if generation is None:
        return None
    snapshot = kb.read_structure(store, generation, source_id)
    if snapshot is None:
        return None
    with store.reader_for(generation) as reader:
        items = reader.read_items()
    accepted = sr.accepted(items, source_id)
    review = sr.read_reviews(store, generation).get(source_id) or {}
    classes = sr.classes(store, generation, source_id, snapshot, accepted.get("columns"), new=frozenset(review.get(sr.NEW_KEY) or ()))
    hidden = tuple(sorted({*hidden_names, *kb.read_hidden_names(store, generation)}))
    return am.build_answer_model(items, snapshot, classes, pack or {}, (*sr.confirmations(accepted), *kb.confirmations_from_items(items)),
                                 config_service=config_service, hidden_names=hidden, proof=kb.read_proof(store, generation))


def list_proposals(build: Any) -> tuple[Proposal, ...]:
    """The admin page's list: `build` = `answer_model.build_answer_model(...)` of the active generation."""
    return tuple(getattr(build, "proposals", ()) or ())


def _save(store: Any, records: Sequence[Any], audit: Any, config_service: ConfigService | None, action: str, by: str) -> Any:
    from autorag.engine import knowledge_build as kb  # late import: the build module imports the answer model

    result = kb.save_confirmations(store, records)
    if audit is not None:
        service = config_service or ConfigService()
        audit.record_event(kind="measure_decision", rule_id=str(service.engine_setting(_SECTION, "audit_rule_id")), pid=os.getpid(),
                           protocol="SQLITE", remote_ip=str(service.safety_floor("network.engine_host")),
                           remote_port=int(service.engine_setting("audit", "sentinel_no_port")),
                           details={"action": action, "by": by, "subjects": [r.subject for r in records],
                                    "choices": [r.choice for r in records]})  # names and choices only, never a data value
    return result


def _column_type(build: Any, proposal: Proposal) -> str:
    for measure in getattr(build.model, "measures", ()):
        if (measure.table, measure.column) == (proposal.table, proposal.column) and measure.column_type:
            return measure.column_type
    return ""


def confirm_all_clear(store: Any, build: Any, *, by: str, audit: Any = None, config_service: ConfigService | None = None) -> tuple[str, ...]:
    """"Use the recommended choices": every CLEAR proposal without a decision gets its proposal. Doubtful ones stay one by one."""
    records = [decision(p.subject, p.proposal, by=by, table=p.table, column=p.column, column_type=_column_type(build, p),
                        time_column=p.date_columns[0] if len(p.date_columns) == 1 else "")
               for p in list_proposals(build) if p.certainty == CLEAR and p.proposal and not p.decision]
    if records:
        _save(store, records, audit, config_service, "confirm_all_clear", by)
    return tuple(r.subject for r in records)


def confirm_one(store: Any, build: Any, subject: str, choice: str, *, by: str, name: str = "", words: Sequence[str] = (),
                time_column: str = "", audit: Any = None, config_service: ConfigService | None = None) -> Any:
    """Confirm or change one column's decision (choice in sum / avg / last / hidden). A choice the rules forbid is refused."""
    found = next((p for p in list_proposals(build) if p.subject == subject), None)
    if found is None or (choice not in found.allowed and choice != HIDDEN):
        raise ValueError(subject)
    if found.date_columns and time_column and time_column not in found.date_columns:
        raise ValueError(time_column)
    record = decision(subject, choice, by=by, table=found.table, column=found.column, column_type=_column_type(build, found),
                      name=name, words=words, time_column=time_column)  # only a name the admin typed; else the Build's
    _save(store, [record], audit, config_service, "confirm_one", by)
    return record


change = confirm_one  # changing a decision = storing the new one under the same subject (same id = replaced)


def take_back(store: Any, subject: str, *, by: str, audit: Any = None, config_service: ConfigService | None = None) -> Any:
    """Take a decision back: stored as "withdrawn" (nothing is deleted); the column is proposed again, its figures wait."""
    record = decision(subject, WITHDRAWN, by=by)
    _save(store, [record], audit, config_service, "take_back", by)
    return record
