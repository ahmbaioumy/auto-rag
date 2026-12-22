"""G4 metric builder: pack metrics and declared parameters into a guarded, typed plan with its plan certificate (R12)."""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
from dataclasses import dataclass, replace
from typing import Any, Callable, Collection, Mapping

from sqlglot import exp

from autorag.engine import metric_guards as mg
from autorag.engine.config import get_message

_SEPARATOR = "/"


@dataclass(frozen=True)
class MetricSpec:
    metric_id: str
    variant: str
    formula: str
    where: str | None
    aliases: tuple[str, ...]
    unit: str = ""


@dataclass(frozen=True)
class Built:
    decision: mg.Decision
    certificate: Mapping[str, Any]
    resources: tuple[str, ...] = ()  # every column the plan reads, as ACL paths


def load_metrics(pack: Mapping[str, Any]) -> tuple[MetricSpec, ...]:
    """The pack's metrics that declare variants, each with its active variant. Aliases are its id and name, as written."""
    specs = []
    for kpi in pack.get("kpis", ()):
        variants = kpi.get("formula_variants")
        if not variants:
            continue
        variant = kpi["active_variant"]
        name = re.sub(r"\s*\([^)]*\)", "", str(kpi.get("name", ""))).strip()
        spoken = kpi["id"].replace("_", " ")
        aliases = tuple({a.casefold(): a for a in (kpi["id"], spoken, name) if a}.values())
        specs.append(MetricSpec(kpi["id"], variant, variants[variant]["formula"], kpi.get("where"), aliases, str(kpi.get("unit", ""))))
    # an alias shared by several metrics names none of them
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


def _widened(plan: exp.Expression) -> list[str]:
    return sorted({
        column.name
        for total in plan.find_all(exp.Sum) for cast in total.find_all(exp.Cast) if cast.to.this == exp.DataType.Type.BIGINT
        for column in cast.find_all(exp.Column)
    })


def _shape(plan: exp.Expression) -> dict[str, Any]:
    """What the plan really does, read back from its tree."""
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


def certificate_matches(certificate: Mapping[str, Any], plan: exp.Expression) -> bool:
    shape = _shape(plan)
    return (
        all(certificate.get(key) == value for key, value in shape.items())
        and set(certificate.get("home_facts", ())) <= set(shape["tables"])
        and not _narrow_sums(plan, certificate.get("integer_columns", ()))
    )


def _certificate(spec: MetricSpec, model: mg.Model, request: mg.Request, plan: exp.Expression) -> dict[str, Any]:
    """Home facts and integer columns come from the model and formula, the rest from the tree; both must agree to be issued."""
    wanted = set(re.findall(r"[A-Za-z_]\w*", f"{spec.formula} {spec.where or ''}"))
    measures = [m for m in model.measures if m.id in wanted]
    certificate = {
        **_shape(plan),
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
    return Built(decision, certificate, _resources(decision.plan, model, source_id))
