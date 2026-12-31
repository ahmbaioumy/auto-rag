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
from autorag.engine.config import get_engine_setting, get_message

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
    shared_aliases: tuple[str, ...] = ()  # names other loaded metrics carry too (askback3): never routed, never answered
    definition: str = ""  # run-measures G2: the definition in words shown at the number (generated figures)
    rank: int = 0  # order in every list: the company's own figures first (0), generated counts after them, extremes last
    built_by_app: bool = False  # run-measures: the Build made this figure itself (it never goes over an unconfirmed found link)


@dataclass(frozen=True)
class Built:
    decision: mg.Decision
    certificate: Mapping[str, Any]
    resources: tuple[str, ...] = ()  # every column the plan reads, as ACL paths
    row_limited: bool = False  # an ACL row predicate limits the rows this principal's number counts
    result_capped: bool = False  # the connector may have omitted rows at its configured outer-query cap


@dataclass(frozen=True)
class PlanResources:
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
    return tuple(replace(s, aliases=tuple(a for a in s.aliases if owners[a.casefold()] == 1),
                         shared_aliases=tuple(a for a in s.aliases if owners[a.casefold()] > 1)) for s in specs)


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
    if any(isinstance(n.this, exp.Star) for n in plan.find_all(exp.Count)):  # counted rows name no column: the tables themselves
        found |= {_SEPARATOR.join((*((source_id,) if source_id else ()), *name.split("."))) for name in aliases.values()}
    return tuple(sorted(found))


def plan_resources(spec: MetricSpec, model: mg.Model, *, source_id: str = "",
                   declared: Mapping[str, object] | None = None) -> PlanResources:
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
        return PlanResources((), (), ())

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
            if table.date_via:
                column, parent, key, date = table.date_via
                resources.add(resource(table_name, column))
                if parent:  # "" = the table's own column of months, no other table is read
                    resources.update((resource(parent, key), resource(parent, date)))
                    used_tables.add(parent)
            elif table.time_column:
                resources.add(resource(table_name, table.time_column))
    for link_index in used_links:
        link = model.links[link_index]
        resources.add(resource(link.child_table, link.child_column))
        resources.add(resource(link.parent_table, link.parent_column))
    return PlanResources(tuple(sorted(resources)), tuple(sorted(used_tables)), tuple(sorted(fact_tables)))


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
        "predicates": sorted(node.sql() for node in plan.find_all(exp.GT, exp.GTE, exp.LT, exp.LTE, exp.EQ, exp.In, exp.Not)),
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
                named = [measures.get(n.get("n")) for n in node.get("a", ()) if isinstance(n, dict) and n.get("t") == "col"]
                if not node.get("d") and any(m is not None and m.aggregate == mg.ROW_COUNT for m in named):
                    return  # the rows are counted (COUNT of the star): no column is read, so none is expected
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
            predicates.append(_plain(mg.member_filter_predicate(exp.column(dimension.column), item)))
    return {
        "expected_aggregations": aggregations,
        # the columns whose aggregations must be exactly the expected ones: the company's measures and what this formula uses. A
        # figure the Build made over a key column does not count, or the plan's own link checks over that key look like extras
        "measure_columns": sorted({m.column for i, m in measures.items()
                                   if not m.generated or i in _measure_columns_ids(check.ast, measures)}),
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
          group_by: tuple[str, ...] = (), filters: tuple[mg.Filter, ...] = (),
          group_members: tuple[tuple[str, str, tuple[str, ...]], ...] = (), source_id: str = "",
          row_filter: Callable[[str], exp.Expression | None] | None = None) -> Built:
    """`declared` are the pack's parameters; `overrides` may change only those, with a number of the declared type."""
    declared = declared or {}
    if any(name not in declared or not _valid(value, declared[name]) for name, value in (overrides or {}).items()):
        return _refused(spec, mg.REASON_UNKNOWN)
    rows = tuple((t.name, found) for t in model.tables for found in [row_filter(t.name) if row_filter else None] if found is not None)
    request = mg.Request(
        metric=spec.metric_id, formula=spec.formula, where=spec.where, period=period, group_by=group_by, filters=filters,
        group_members=group_members,
        parameters=tuple(sorted({**declared, **(overrides or {})}.items())), row_filters=rows, require_column_types=True,
    )
    decision = mg.plan_metric(model, request)
    if not decision.allowed or decision.plan is None:
        return Built(decision, {})
    certificate = _certificate(spec, model, request, decision.plan)
    if not certificate_matches(certificate, decision.plan):
        return _refused(spec, mg.REASON_CANNOT)
    return Built(decision, certificate, _resources(decision.plan, model, source_id), row_limited=bool(rows))


@dataclass(frozen=True)
class Dependencies:
    """Everything one metric depends on (B2): the measure and dimension ids its checked formula and saved filter refer to, plus
    the question's filter and group-by dimensions (`names`), and every model table it may read (`tables`): the homes of those
    names (a table's time column belongs to it) and every table on any connection path between them (accepted links in both
    directions, an ambiguous way included). A link that waits for the admin adds no table: the homes of the names stay."""
    names: frozenset[str]
    tables: tuple[str, ...]


def dependencies(spec: MetricSpec, model: mg.Model, *, parameters: Mapping[str, object] | None = None,
                 filters: Sequence[mg.Filter] = (), group_by: Sequence[str] = (),
                 places: Mapping[str, str] | None = None, step_limit: int | None = None) -> Dependencies | None:
    """THE one function for "all dependencies of a metric" (B2), read from the CHECKED formula and filter tree (`formula_ast`), never
    from the text, so a string literal is never a reference. `places`: fields that are not in the model yet (a proposed binding that
    waits for the admin) with their proposed place "table.column"; they count as measures of that table. None when the formula or
    the filter does not pass the check, a name has no known home, or the path search reaches its limit (the planner's own
    `answer_model.route_step_limit`): the caller then refuses (fail closed)."""
    extra = {str(f): str(place).rpartition(".")[0] for f, place in (places or {}).items()}
    homes = {**{f: t for f, t in extra.items()}, **{m.id: m.table for m in model.measures}}
    dimension_homes = {d.id: d.table for d in model.dimensions}
    values = {name: value for name, value in (parameters or {}).items() if isinstance(value, (int, float)) and not isinstance(value, bool)}
    check = fa.check_formula(spec.formula, measures=homes, dimensions=dimension_homes, where=spec.where,
                             parameters=tuple(parameters or ()), parameter_values=values)
    if not check.ok:
        return None
    names = {*check.referenced, *(str(f.dimension) for f in filters), *(str(g) for g in group_by)}
    every = {**dimension_homes, **homes}
    if any(not every.get(name) for name in names):
        return None
    tables = {every[name] for name in names}
    if len(tables) < 2:
        return Dependencies(frozenset(names), tuple(sorted(tables)))
    neighbours: dict[str, set[str]] = {}
    for link in model.links:
        if not link.accepted:  # a link that waits for the admin is never joined over: nothing on its way is read
            continue
        neighbours.setdefault(link.child_table, set()).add(link.parent_table)
        neighbours.setdefault(link.parent_table, set()).add(link.child_table)
    budget = int(step_limit if step_limit is not None else get_engine_setting("answer_model", "route_step_limit"))
    on_paths: set[str] = set()
    for start in sorted(tables):
        stack: list[tuple[str, tuple[str, ...]]] = [(start, (start,))]
        while stack:  # every simple path from `start` to another table it depends on, within the planner's step limit
            here, path = stack.pop()
            if here != start and here in tables:
                on_paths.update(path)
                continue
            for nxt in sorted(neighbours.get(here, ())):
                if nxt in path:
                    continue
                budget -= 1
                if budget < 0:
                    return None  # limit reached: the dependencies are not known, so nothing may rely on them
                stack.append((nxt, (*path, nxt)))
    return Dependencies(frozenset(names), tuple(sorted(tables | on_paths)))


def rows_without_parent(child: str, child_column: str, parent: str, parent_column: str) -> mg.Decision:
    """How many rows of `child` name no row of `parent` NOW (empty counts): an inner join over the link would drop them."""
    def column(table: str, name: str) -> exp.Column:
        return exp.column(exp.to_identifier(name), table=table)

    pairs = list(zip(child_column.split(","), parent_column.split(",")))  # a link over several columns: "a,b"
    on = exp.and_(*(exp.EQ(this=column("c", c), expression=column("p", p)) for c, p in pairs))
    select = exp.select(exp.alias_(exp.Count(this=exp.Star()), mg.VALUE_COLUMN)).from_(
        exp.alias_(mg._table_node(child), "c", table=True)).join(
        exp.alias_(mg._table_node(parent), "p", table=True), on=on, join_type="left"
    ).where(exp.Is(this=column("p", pairs[0][1]), expression=exp.null()))
    return mg.Decision(True, plan=mg._quote_reserved(select), columns=(mg.VALUE_COLUMN,))


def table_paths(tables: Iterable[str], source_id: str) -> tuple[str, ...]:
    """ACL paths (source/schema/table) of model tables."""
    return tuple(sorted(_SEPARATOR.join((*((source_id,) if source_id else ()), *table.split("."))) for table in tables if table))


def dependency_paths(found: Dependencies, model: mg.Model, source_id: str, places: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """n11 K1: the ACL paths of every table AND column a metric depends on: the homes of its names (a waiting field at its proposed
    place "table.column"), the time column of every table, and the tables themselves."""
    homes = {**{d.id: (d.table, d.column) for d in model.dimensions}, **{m.id: (m.table, m.column) for m in model.measures}}
    homes.update({str(f): (str(p).rpartition(".")[0], str(p).rpartition(".")[2]) for f, p in (places or {}).items() if p})
    times = {t.name: t.time_column for t in model.tables if t.time_column}
    columns = [homes[name] for name in found.names if name in homes] + [(t, times[t]) for t in found.tables if t in times]
    paths = set(table_paths(found.tables, source_id))
    paths.update(f"{path}/{column}" for table, column in columns for path in table_paths((table,), source_id))
    return tuple(sorted(paths))


def probes(spec: MetricSpec, model: mg.Model, *, declared: Mapping[str, object] | None = None,
           overrides: Mapping[str, object] | None = None, period: tuple[_dt.date, _dt.date] | None = None,
           filters: tuple[mg.Filter, ...] = (), group_by: tuple[str, ...] = (),
           group_members: tuple[tuple[str, str, tuple[str, ...]], ...] = (),
           row_filter: Callable[[str], exp.Expression | None] | None = None) -> tuple[mg.ProbeSource, ...] | None:
    """n9 point 6: the rows the CERTIFIED plan of the same request reads, one source per fact block (two fact tables and filters on
    a dimension table included). None = no certified plan for it: the caller can not check and must say so, never "no data"."""
    declared = declared or {}
    if any(name not in declared or not _valid(value, declared[name]) for name, value in (overrides or {}).items()):
        return None
    rows = tuple((t.name, found) for t in model.tables for found in [row_filter(t.name) if row_filter else None] if found is not None)
    request = mg.Request(
        metric=spec.metric_id, formula=spec.formula, where=spec.where, period=period, filters=filters, group_by=group_by,
        group_members=group_members,
        parameters=tuple(sorted({**declared, **(overrides or {})}.items())), row_filters=rows, require_column_types=True,
    )
    decision, sources = mg.plan_probes(model, request)
    if not decision.allowed or decision.plan is None or not sources:
        return None
    if not certificate_matches(_certificate(spec, model, request, decision.plan), decision.plan):
        return None
    return sources


def visible_rows(model: mg.Model, table: str, *, period: tuple[_dt.date, _dt.date] | None = None,
                 row_filter: exp.Expression | None = None) -> mg.Decision:
    """`SELECT COUNT(*) AS value FROM <table>` for the asked period under the principal's row rule, WITHOUT the question's own
    filters: how many rows this principal may see at all (top PM ruling, major 4). Built like the plan's own period condition (an
    unambiguous day on SQL Server), identifiers quoted by the G3 function, and read through the read-only connector and its guard."""
    known = {t.name: t for t in model.tables}
    if table not in known:
        raise ValueError(table)  # unreachable: the table comes from a certified plan of this model
    source = mg.dated_source(known[table], table.split(".")[-1]) if known[table].date_via \
        else mg.derived_source(known[table], table.split(".")[-1]) if known[table].parts or known[table].gaps else mg._table_node(table)
    select = exp.select(exp.alias_(exp.Count(this=exp.Star()), mg.VALUE_COLUMN)).from_(source)
    time_column = known[table].time_column
    if period is not None and time_column is not None:
        start, end = period
        column = exp.column(exp.to_identifier(time_column))
        select = select.where(exp.GTE(this=column, expression=mg._day(start))).where(exp.LT(this=column.copy(), expression=mg._day(end)))
    if row_filter is not None:
        select = select.where(row_filter.copy())
    return mg.Decision(True, plan=mg._quote_reserved(select), columns=(mg.VALUE_COLUMN,))
