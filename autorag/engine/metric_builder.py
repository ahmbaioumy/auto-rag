"""G4 metric builder: pack metrics and declared parameters into a guarded, typed plan with its plan certificate (R12).

The certificate's expectations (aggregations, period bounds, filters, row predicates) are derived from the REQUEST and the model
(formula tree, measure columns), never read back from the compiled plan; the plan is then checked against them, so a planner bug
that drops a predicate or reads another measure is not certified.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
from dataclasses import dataclass, replace
from typing import Any, Callable, Collection, Iterable, Mapping, Sequence

from sqlglot import exp

from autorag.engine import formula_ast as fa
from autorag.engine import metric_guards as mg
from autorag.engine.config import get_message

_SEPARATOR = "/"
_AGGREGATES = frozenset({"SUM", "AVG", "COUNT", "MIN", "MAX"})
_COUNT, _SUM = "COUNT", "SUM"
_DISTINCT_COUNT = "distinct_count"
_CONFIG_KEY = "answer.metric_ids"


@dataclass(frozen=True)
class MetricSpec:
    metric_id: str
    variant: str
    formula: str
    where: str | None
    aliases: tuple[str, ...]
    unit: str = ""
    name: str = ""  # the pack name shown beside the value


@dataclass(frozen=True)
class Built:
    decision: mg.Decision
    certificate: Mapping[str, Any]
    resources: tuple[str, ...] = ()  # every column the plan reads, as ACL paths
    row_limited: bool = False  # an ACL row predicate limits the rows this principal's number counts
    result_capped: bool = False  # the connector may have omitted rows at its configured outer-query cap


@dataclass(frozen=True)
class Dependencies:
    resources: tuple[str, ...]
    tables: tuple[str, ...]
    fact_tables: tuple[str, ...]


def _refuse_config(detail: str) -> ValueError:
    return ValueError(get_message("MSG-CFG-03", config_key=_CONFIG_KEY, detail=detail))


PACK_LIST_KEY = "answerable_metrics"  # the pack's own list of the measures that may be answered with a number
# the id of the admin note "this pack has no list of answerable measures"; only proposed (G4-PACK-LIST-PROPOSAL.md), so the kit has no
# text for it yet and the code carries the id alone (never a text)
MSG_NO_PACK_LIST = "MSG-SEM-17"


@dataclass(frozen=True)
class Answerable:
    ids: tuple[str, ...]  # the measures that may be answered with a number, in order
    notices: tuple[str, ...] = ()  # admin messages (an id the pack does not have, a pack without a list); never shown to users


def _notice(message_id: str, **fields: str) -> str:
    try:
        return get_message(message_id, **fields)
    except Exception:  # the id is only proposed (G4-PACK-LIST-PROPOSAL.md): no text is written in code
        return " ".join([message_id, *(f"{key}={value}" for key, value in fields.items())])  # the id and its fields; the text is not in the kit yet


def resolve_metric_ids(pack: Mapping[str, Any], override: Sequence[str] | None = ()) -> Answerable:
    """THE one place that decides which measures are answered: the admin's setting `answer.metric_ids` when it lists any, else the
    pack's own list (`answerable_metrics`). A pack without a list answers no number and says so in an admin notice (never all of the
    pack's KPIs). An id the pack does not have is left out and named in an admin notice; nothing crashes."""
    pack_id = str((pack.get("pack", {}) or {}).get("id", ""))
    if override:
        source, key = list(override), _CONFIG_KEY
    else:
        source, key = pack.get(PACK_LIST_KEY), f"{pack_id}:{PACK_LIST_KEY}"
        if not isinstance(source, (list, tuple)) or not source:
            return Answerable((), (_notice(MSG_NO_PACK_LIST, pack_id=pack_id, list_key=PACK_LIST_KEY),))
    have = {str(k.get("id")) for k in pack.get("kpis", ()) if isinstance(k, Mapping)}
    ids = tuple(dict.fromkeys(str(i) for i in source))
    notices = tuple(get_message("MSG-CFG-03", config_key=key, detail=i) for i in ids if i not in have)
    return Answerable(tuple(i for i in ids if i in have), notices)


def _glossary_aliases(pack: Mapping[str, Any], metric_id: str) -> list[str]:
    """The pack glossary's term and English synonyms written for this KPI."""
    out: list[str] = []
    for entry in pack.get("glossary", ()) or ():
        if isinstance(entry, Mapping) and entry.get("kpi") == metric_id:
            out += [str(entry.get("term", ""))] + [str(s) for s in entry.get("synonyms_en", ()) or ()]
    return [a.strip() for a in out if a and a.strip()]


def load_metrics(pack: Mapping[str, Any], metric_ids: Sequence[str]) -> tuple[MetricSpec, ...]:
    """The pack KPIs in `metric_ids` (from `resolve_metric_ids`), in that order, each with its active variant (or its single formula). An id the pack
    does not have, or a KPI without a formula, stops with a clear setting error. Aliases: the id, the id spoken, the name and the
    glossary term and synonyms for the KPI; an alias shared by two loaded metrics names neither."""
    kpis = {str(k.get("id")): k for k in pack.get("kpis", ()) if isinstance(k, Mapping)}
    specs = []
    for metric_id in metric_ids:
        kpi = kpis.get(metric_id)
        if kpi is None:
            raise _refuse_config(metric_id)
        variants = kpi.get("formula_variants")
        if variants:
            variant = kpi.get("active_variant")
            if variant not in variants or not variants[variant].get("formula"):
                raise _refuse_config(metric_id)
            formula = variants[variant]["formula"]
        elif kpi.get("formula"):
            variant, formula = "", kpi["formula"]
        else:
            raise _refuse_config(metric_id)
        name = re.sub(r"\s*\([^)]*\)", "", str(kpi.get("name", ""))).strip() or metric_id
        spoken = metric_id.replace("_", " ")
        written = (metric_id, spoken, name, *_glossary_aliases(pack, metric_id))
        aliases = tuple({a.casefold(): a for a in written if a}.values())
        specs.append(MetricSpec(metric_id, variant, formula, kpi.get("where"), aliases, str(kpi.get("unit", "")), name))
    owners: dict[str, int] = {}
    for spec in specs:
        for alias in spec.aliases:
            owners[alias.casefold()] = owners.get(alias.casefold(), 0) + 1
    return tuple(replace(s, aliases=tuple(a for a in s.aliases if owners[a.casefold()] == 1)) for s in specs)


def load_parameters(pack: Mapping[str, Any]) -> dict[str, object]:
    return {name: meta["default"] for name, meta in pack.get("parameters", {}).items()}


def _valid(value: object, default: object) -> bool:
    kinds = (int, float) if isinstance(default, float) else (int,)
    return type(value) in kinds and 0 <= value < float("inf")


def _full_name(table: exp.Table) -> str:
    return f"{table.db}.{table.name}" if table.db else table.name


def _resources(plan: exp.Expression, model: mg.Model, source_id: str) -> tuple[str, ...]:
    names = {t.name for t in model.tables}
    aliases = {t.alias_or_name: _full_name(t) for t in plan.find_all(exp.Table) if _full_name(t) in names}
    found = {
        _SEPARATOR.join((*((source_id,) if source_id else ()), *aliases[c.table].split("."), c.name))
        for c in plan.find_all(exp.Column) if c.table in aliases
    }
    return tuple(sorted(found))


def dependencies(spec: MetricSpec, model: mg.Model, *, source_id: str = "",
                 declared: Mapping[str, object] | None = None) -> Dependencies:
    """Model resources a measure can require, even when planning its requested period or route fails."""
    parameters = dict(declared or {})
    check = fa.check_formula(
        spec.formula,
        measures={measure.id for measure in model.measures},
        dimensions={dimension.id for dimension in model.dimensions},
        where=spec.where,
        parameters=parameters,
        parameter_values=parameters,
    )
    if not check.ok:
        return Dependencies((), (), ())

    measure_by_id = {measure.id: measure for measure in model.measures}
    dimension_by_id = {dimension.id: dimension for dimension in model.dimensions}
    referenced = set(check.referenced)
    used_measures = [measure_by_id[name] for name in referenced if name in measure_by_id]
    used_dimensions = [dimension_by_id[name] for name in referenced if name in dimension_by_id]
    roots = {measure.table for measure in used_measures} | {dimension.table for dimension in used_dimensions}
    used_tables = set(roots)
    used_links: set[int] = set()

    def distances(origin: str) -> dict[str, int]:
        found = {origin: 0}
        pending = [origin]
        while pending:
            table = pending.pop(0)
            for link in model.links:
                if table not in (link.child_table, link.parent_table):
                    continue
                other = link.parent_table if table == link.child_table else link.child_table
                if other not in found:
                    found[other] = found[table] + 1
                    pending.append(other)
        return found

    root_distances = {root: distances(root) for root in roots}
    root_list = sorted(roots)
    for index, start in enumerate(root_list):
        for target in root_list[index + 1:]:
            from_start = root_distances[start]
            from_target = root_distances[target]
            if target not in from_start:
                continue
            length = from_start[target]
            for link_index, link in enumerate(model.links):
                child_distance = from_start.get(link.child_table)
                parent_distance = from_start.get(link.parent_table)
                child_target = from_target.get(link.child_table)
                parent_target = from_target.get(link.parent_table)
                on_shortest_path = (
                    child_distance is not None and parent_target is not None and
                    child_distance + 1 + parent_target == length
                ) or (
                    parent_distance is not None and child_target is not None and
                    parent_distance + 1 + child_target == length
                )
                if on_shortest_path:
                    used_links.add(link_index)
                    used_tables.update((link.child_table, link.parent_table))

    prefix = f"{source_id}/" if source_id else ""

    def resource(table: str, column: str = "") -> str:
        path = f"{prefix}{table.replace('.', '/')}"
        return f"{path}/{column}" if column else path

    resources = {resource(table) for table in used_tables}
    resources.update(resource(measure.table, measure.column) for measure in used_measures)
    resources.update(resource(dimension.table, dimension.column) for dimension in used_dimensions)
    tables_by_name = {table.name: table for table in model.tables}
    fact_tables = {measure.table for measure in used_measures}
    for table_name in fact_tables:
        table = tables_by_name.get(table_name)
        if table is not None:
            resources.update(resource(table_name, column) for column in table.grain)
            if table.time_column:
                resources.add(resource(table_name, table.time_column))
    for link_index in used_links:
        link = model.links[link_index]
        resources.add(resource(link.child_table, link.child_column))
        resources.add(resource(link.parent_table, link.parent_column))
    return Dependencies(tuple(sorted(resources)), tuple(sorted(used_tables)), tuple(sorted(fact_tables)))


def _widened(plan: exp.Expression) -> list[str]:
    return sorted({
        column.name
        for total in plan.find_all(exp.Sum) for cast in total.find_all(exp.Cast) if cast.to.this == exp.DataType.Type.BIGINT
        for column in cast.find_all(exp.Column)
    })


def _shape(plan: exp.Expression) -> dict[str, Any]:
    """What the plan really does, read back from its tree (kept as a record; the expectations below are what is checked)."""
    divisions = list(plan.find_all(exp.Div))
    return {
        "tables": sorted({_full_name(t) for t in plan.find_all(exp.Table)}),
        "aggregations": sorted(f"{node.sql_name()}:{','.join(sorted({c.name for c in node.find_all(exp.Column)}))}"
                               for node in plan.find_all(exp.AggFunc)),
        "widened": _widened(plan),
        "guarded_divisions": sum(isinstance(d.expression, exp.Nullif) for d in divisions),
        "divisions": len(divisions),
        "predicates": sorted(node.sql() for node in plan.find_all(exp.GT, exp.GTE, exp.LT, exp.LTE, exp.EQ, exp.In)),
    }


def _narrow_sums(plan: exp.Expression, integer_columns: Collection[str]) -> bool:
    """True when a SUM reads an integer column that was not widened first."""
    for total in plan.find_all(exp.Sum):
        for column in total.find_all(exp.Column):
            parent = column.parent
            if column.name in integer_columns and not (isinstance(parent, exp.Cast) and parent.to.this == exp.DataType.Type.BIGINT):
                return True
    return False


# ---- expectations from the request (independent of the compiled plan) ------------------------------------------------------

def _children(node: Any) -> Iterable[Any]:
    return [a for a in node.get("a", []) if isinstance(a, dict)] if isinstance(node, dict) else []


def _is_aggregate(node: Any) -> bool:
    return isinstance(node, dict) and node.get("t") == "fn" and node.get("n") in _AGGREGATES


def _any(node: Any, test: Callable[[Any], bool]) -> bool:
    return isinstance(node, dict) and (test(node) or any(_any(child, test) for child in _children(node)))


def _measure_columns(node: Any, measures: Mapping[str, mg.Measure]) -> frozenset[str]:
    found: set[str] = set()

    def walk(item: Any) -> None:
        if isinstance(item, dict):
            if item.get("t") == "col" and item.get("n") in measures:
                found.add(measures[item["n"]].column)
            for child in _children(item):
                walk(child)

    walk(node)
    return frozenset(found)


def _expected_aggregations(tree: Any, measures: Mapping[str, mg.Measure]) -> set[tuple[str, frozenset[str]]]:
    """The semantic rule of the planner (SEMANTIC_CONTRACT: every measure sits inside an aggregate; a bare measure or a row-level
    piece without a division is summed, a distinct-count field is counted distinct, each side of a division is aggregated on its
    own), applied to the formula tree. A CASE is not walked: its aggregations are then missing and the plan is not certified."""
    out: set[tuple[str, frozenset[str]]] = set()

    def walk(node: Any) -> None:
        if not isinstance(node, dict) or node.get("t") in {"num", "str"}:
            return
        if _is_aggregate(node):
            columns = _measure_columns(node, measures)
            if columns:
                out.add((_COUNT if node.get("d") else str(node["n"]), columns))
            return
        if not _any(node, _is_aggregate):
            if node.get("t") == "col":
                measure = measures.get(node.get("n"))
                if measure is not None:
                    out.add((_COUNT if measure.aggregate == _DISTINCT_COUNT else _SUM, frozenset({measure.column})))
                return
            if not _any(node, lambda n: n.get("t") == "div"):
                columns = _measure_columns(node, measures)
                if columns:
                    out.add((_SUM, columns))
                return
        for child in _children(node):
            walk(child)

    walk(tree)
    return out


def _plain(node: exp.Expression) -> str:
    """SQL text with table qualifiers and identifier quotes removed, so a predicate is found wherever its table alias is."""
    copy = node.copy()
    for column in copy.find_all(exp.Column):
        column.set("table", None)
    for identifier in copy.find_all(exp.Identifier):
        identifier.set("quoted", False)
    return copy.sql()


def _expectations(spec: MetricSpec, model: mg.Model, request: mg.Request) -> dict[str, Any]:
    measures = {m.id: m for m in model.measures}
    dimensions = {d.id: d for d in model.dimensions}
    check = fa.check_formula(request.formula, measures=measures, dimensions=dimensions, where=request.where,
                             parameters=dict(request.parameters), parameter_values=dict(request.parameters))
    aggregations = sorted(f"{name}:{','.join(sorted(cols))}" for name, cols in _expected_aggregations(check.ast, measures))
    predicates: list[str] = []
    if request.period is not None:
        homes = {m.table for m in measures.values() if m.id in _measure_columns_ids(check.ast, measures)}
        for table in model.tables:
            if table.name in homes and table.time_column:
                column = exp.column(table.time_column)
                predicates.append(_plain(exp.GTE(this=column, expression=exp.Literal.string(request.period[0].isoformat()))))
                predicates.append(_plain(exp.LT(this=column.copy(), expression=exp.Literal.string(request.period[1].isoformat()))))
    for item in request.filters:
        dimension = dimensions.get(item.dimension)
        if dimension is not None:
            predicates.append(_plain(exp.EQ(this=exp.column(dimension.column), expression=exp.Literal.string(item.value))))
    return {
        "expected_aggregations": aggregations,
        "measure_columns": sorted({m.column for m in measures.values()}),
        "expected_predicates": sorted(set(predicates)),
        "expected_row_filters": sorted([table, _plain(predicate)] for table, predicate in request.row_filters),
        "formula_ok": bool(check.ok and check.ast is not None),
    }


def _measure_columns_ids(tree: Any, measures: Mapping[str, mg.Measure]) -> set[str]:
    found: set[str] = set()

    def walk(item: Any) -> None:
        if isinstance(item, dict):
            if item.get("t") == "col" and item.get("n") in measures:
                found.add(str(item["n"]))
            for child in _children(item):
                walk(child)

    walk(tree)
    return found


def _actual_aggregations(plan: exp.Expression, measure_columns: Collection[str]) -> list[str]:
    wanted = set(measure_columns)
    found = set()
    for node in plan.find_all(exp.AggFunc):
        columns = {c.name for c in node.find_all(exp.Column)} & wanted
        if columns:
            found.add(f"{node.sql_name()}:{','.join(sorted(columns))}")
    return sorted(found)


def certificate_matches(certificate: Mapping[str, Any], plan: exp.Expression) -> bool:
    """The plan does what the request asked: the expected aggregations exactly, every expected period / filter predicate and every
    ACL row predicate of a table the plan reads, no unwidened integer SUM, and the home facts are read."""
    if not certificate.get("formula_ok"):
        return False
    shape = _shape(plan)
    text = _plain(plan)
    read = set(shape["tables"])
    return (
        all(certificate.get(key) == value for key, value in shape.items())
        and _actual_aggregations(plan, certificate.get("measure_columns", ())) == list(certificate.get("expected_aggregations", ()))
        and all(predicate in text for predicate in certificate.get("expected_predicates", ()))
        and all(predicate in text for table, predicate in certificate.get("expected_row_filters", ()) if table in read)
        and set(certificate.get("home_facts", ())) <= read
        and not _narrow_sums(plan, certificate.get("integer_columns", ()))
    )


def _certificate(spec: MetricSpec, model: mg.Model, request: mg.Request, plan: exp.Expression) -> dict[str, Any]:
    """Home facts, integer columns and the expectations come from the model and the request; the shape is the plan's own record."""
    wanted = set(re.findall(r"[A-Za-z_]\w*", f"{spec.formula} {spec.where or ''}"))
    measures = [m for m in model.measures if m.id in wanted]
    certificate = {
        **_shape(plan),
        **_expectations(spec, model, request),
        "metric_id": spec.metric_id, "variant": spec.variant, "parameters": dict(request.parameters),
        "home_facts": sorted({m.table for m in measures}),
        "integer_columns": sorted({m.column for m in measures if mg.is_integer_type(m.column_type)}),
        "period": [d.isoformat() for d in request.period] if request.period else None,
        "group_by": list(request.group_by),
    }
    payload = json.dumps(certificate, sort_keys=True, default=str)
    certificate["certificate_id"] = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return certificate


def _refused(spec: MetricSpec, reason: str) -> Built:
    message = get_message(mg.MSG_CANNOT_PLAN, metric=spec.metric_id, why=get_message(mg.MSG_WHY_NOT_METRIC))
    return Built(mg.Decision(False, mg.MSG_CANNOT_PLAN, message, reason), {})


def build(spec: MetricSpec, model: mg.Model, *, declared: Mapping[str, object] | None = None,
          overrides: Mapping[str, object] | None = None, period: tuple[_dt.date, _dt.date] | None = None,
          group_by: tuple[str, ...] = (), filters: tuple[mg.Filter, ...] = (), source_id: str = "",
          row_filter: Callable[[str], exp.Expression | None] | None = None) -> Built:
    """`declared` are the pack's parameters; `overrides` may change only those, with a number of the declared type."""
    declared = declared or {}
    if any(name not in declared or not _valid(value, declared[name]) for name, value in (overrides or {}).items()):
        return _refused(spec, mg.REASON_UNKNOWN)
    rows = tuple((t.name, found) for t in model.tables for found in [row_filter(t.name) if row_filter else None] if found is not None)
    request = mg.Request(
        metric=spec.metric_id, formula=spec.formula, where=spec.where, period=period, group_by=group_by, filters=filters,
        parameters=tuple(sorted({**declared, **(overrides or {})}.items())), row_filters=rows, require_column_types=True,
    )
    decision = mg.plan_metric(model, request)
    if not decision.allowed or decision.plan is None:
        return Built(decision, {})
    certificate = _certificate(spec, model, request, decision.plan)
    if not certificate_matches(certificate, decision.plan):
        return _refused(spec, mg.REASON_CANNOT)
    return Built(decision, certificate, _resources(decision.plan, model, source_id), row_limited=bool(rows))


def visible_rows(model: mg.Model, table: str, *, period: tuple[_dt.date, _dt.date] | None = None,
                 row_filter: exp.Expression | None = None) -> mg.Decision:
    """`SELECT COUNT(*) AS value FROM <table>` for the asked period under the principal's row rule, WITHOUT the question's own
    filters: how many rows this principal may see at all (top PM ruling, major 4). Built like the plan's own period condition (an
    unambiguous day on SQL Server), identifiers quoted by the G3 function, and read through the read-only connector and its guard."""
    known = {t.name: t for t in model.tables}
    if table not in known:
        raise ValueError(table)  # unreachable: the table comes from a certified plan of this model
    select = exp.select(exp.alias_(exp.Count(this=exp.Star()), mg.VALUE_COLUMN)).from_(mg._table_node(table))
    time_column = known[table].time_column
    if period is not None and time_column is not None:
        start, end = period
        column = exp.column(exp.to_identifier(time_column))
        select = select.where(exp.GTE(this=column, expression=mg._day(start))).where(exp.LT(this=column.copy(), expression=mg._day(end)))
    if row_filter is not None:
        select = select.where(row_filter.copy())
    return mg.Decision(True, plan=mg._quote_reserved(select), columns=(mg.VALUE_COLUMN,))
