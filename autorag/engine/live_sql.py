"""Compile a small approved live PLAN into one bound statement per database."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any


_SHAPES = frozenset({"count", "distinct_count", "sum", "average", "smallest", "largest", "date_range"})
_COMPARISONS = frozenset({"=", "<>", "<", "<=", ">", ">="})


def quote_identifier(name: str, dialect: str) -> str:
    if not isinstance(name, str) or not name or "\x00" in name:
        raise ValueError("invalid_identifier")
    quote = "[" if dialect == "tsql" else '"'
    if quote == "[":
        return "[" + name.replace("]", "]]" ) + "]"
    return '"' + name.replace('"', '""') + '"'


def quote_qualified(parts: str | tuple[str, ...], dialect: str) -> str:
    values = (parts,) if isinstance(parts, str) else parts
    if not values:
        raise ValueError("qualified_identifier_required")
    return ".".join(quote_identifier(item, dialect) for item in values)


@dataclass(frozen=True)
class LivePlan:
    shape: str
    measure_id: str | None = None
    dimensions: tuple[str, ...] = ()
    filters: tuple[tuple[str, str, Any], ...] = ()
    period_column_id: str | None = None
    start: Any = None
    end: Any = None
    result_scale: int | None = None


@dataclass(frozen=True)
class MemberProjection:
    member_id: str
    table_name: str | tuple[str, ...]
    row_id_column: str
    columns: dict[str, str]
    conversions: dict[str, tuple[str, ...]] = field(default_factory=dict)
    numeric_types: dict[str, tuple[str, int | None, int | None]] = field(default_factory=dict)
    identity_columns: tuple[str, ...] = ()
    precedence_columns: tuple[str, ...] = ()


@dataclass(frozen=True)
class LiveSourceMember:
    table_id: str
    database_id: str
    schema_name: str
    table_name: str
    columns: dict[str, str]
    column_types: dict[str, tuple[str, int | None, int | None]]
    column_nullable: dict[str, bool]
    unique_keys: tuple[tuple[str, ...], ...]

    @classmethod
    def from_package(cls, package: Any, *, database_id: str, schema_name: str) -> "LiveSourceMember":
        if getattr(package, "payload_kind", None) != "TABLE":
            raise ValueError("live_source_table_package_required")
        payload = package.payload
        names = {column.resource.id: str(column.resource.name) for column in payload.columns}
        types = {column.resource.id: (column.type.kind, column.type.precision, column.type.scale)
                 for column in payload.columns}
        nullable = {column.resource.id: column.nullable for column in payload.columns}
        keys = tuple(tuple(key.columns) for key in payload.keys
                     if key.validated and key.kind in ("primary", "unique"))
        return cls(str(payload.table.id), database_id, schema_name, str(payload.table.name), names, types, nullable, keys)


@dataclass(frozen=True)
class CompiledQuery:
    sql: str
    parameters: dict[str, Any]
    dependencies: tuple[str, ...]
    diagnostics: tuple[str, ...]


def register_sqlite_functions(connection: Any) -> None:
    """Install strict exact-conversion primitives on the private comparison connection."""
    class ExactAggregate:
        def __init__(self) -> None:
            self.mode = ""
            self.values: list[Decimal] = []

        def step(self, value: Any, mode: str, scale: int | None) -> None:
            if value is None:
                return
            self.mode = mode
            self.values.append(Decimal(str(value)))

        def finalize(self) -> int | str | None:
            if not self.values:
                return None
            digits = max(len(value.as_tuple().digits) - value.as_tuple().exponent for value in self.values)
            with localcontext() as context:
                context.prec = digits + len(str(len(self.values))) + 1
                if self.mode == "sum":
                    result = sum(self.values, Decimal(0))
                elif self.mode == "smallest":
                    result = min(self.values)
                else:
                    result = max(self.values)
            if result == result.to_integral_value():
                return int(result)
            return format(result, "f")

    def affine_decimal(value: Any, factor: str, offset: str) -> Decimal:
        number, multiplier, base = Decimal(str(value)), Decimal(factor), Decimal(offset)
        fractional = max(0, -number.as_tuple().exponent - multiplier.as_tuple().exponent,
                         -base.as_tuple().exponent)
        whole = max(1, number.adjusted() + multiplier.adjusted() + 2, base.adjusted() + 1)
        with localcontext() as context:
            context.prec = whole + fractional
            return number * multiplier + base

    def affine(value: Any, factor: str, offset: str, kind: str, precision: int | None, scale: int | None) -> str | None:
        if value is None:
            return None
        try:
            result = affine_decimal(value, factor, offset)
            if kind == "int":
                if result != result.to_integral_value():
                    return None
            elif kind == "decimal" and scale is not None:
                quantized = result.quantize(Decimal(1).scaleb(-scale))
                if quantized != result:
                    return None
                result = quantized
            else:
                return None
        except (InvalidOperation, ValueError):
            return None
        if not result.is_finite():
            return None
        return format(result, "f")

    def affine_valid(value: Any, factor: str, offset: str, kind: str, precision: int | None, scale: int | None) -> int:
        if value is None:
            return 1
        try:
            result = affine_decimal(value, factor, offset)
        except (InvalidOperation, ValueError):
            return 0
        if not result.is_finite():
            return 0
        if kind == "int":
            return int(result == result.to_integral_value())
        if kind != "decimal" or scale is None:
            return 0
        try:
            quantized = result.quantize(Decimal(1).scaleb(-scale))
        except InvalidOperation:
            return 0
        return int(quantized == result and len(quantized.as_tuple().digits) <= precision)

    connection.create_function("live_exact_affine", 6, affine, deterministic=True)
    connection.create_function("live_exact_affine_valid", 6, affine_valid, deterministic=True)

    def exact_div(total: Any, count: Any, scale: int) -> str | None:
        if total is None or count is None or count == 0:
            return None
        try:
            numerator, denominator = Decimal(str(total)), Decimal(str(count))
            with localcontext() as context:
                context.prec = len(numerator.as_tuple().digits) + len(denominator.as_tuple().digits) + scale + 2
                rounded = (numerator / denominator).quantize(Decimal(1).scaleb(-scale))
            return format(rounded, f".{scale}f")
        except (InvalidOperation, ValueError, ZeroDivisionError) as exc:
            raise ValueError("average_failed") from exc

    connection.create_function("live_exact_div", 3, exact_div, deterministic=True)
    connection.create_aggregate("live_exact_aggregate", 3, ExactAggregate)


def compile_approved_sql(plan: LivePlan, approved: Any, source_members: tuple[LiveSourceMember, ...], *,
                         database_id: str, dialect: str, max_result_rows: int | None = None,
                         exchange_distinct_keys: bool = False) -> CompiledQuery:
    """Resolve a canonical-ID live plan against one approved map and one source database."""
    execution = approved.map
    group = execution.group
    if (group.decision.state != "approved" or group.identity.decision.state != "approved"
            or group.correction.decision.state != "approved" or group.correction.mode != "none"
            or group.identity.namespace != "table"):
        raise ValueError("live_map_identity_or_correction_unsupported")
    if execution.delivery_policy.repeat_action != "keep_all":
        raise ValueError("live_repeat_policy_requires_staging")
    available = {column.id: column for column in group.columns}
    needed = set(plan.dimensions)
    needed.update(plan.filters and (column for column, _op, _value in plan.filters) or ())
    if plan.measure_id:
        needed.add(plan.measure_id)
    if plan.period_column_id:
        needed.add(plan.period_column_id)
    if not needed <= set(available):
        raise ValueError("live_plan_column_not_in_map")
    approved_ids = {member.table_id for member in group.members if member.state == "approved"}
    by_id = {item.table_id: item for item in source_members}
    if not approved_ids <= set(by_id):
        raise ValueError("live_member_binding_missing")
    source_by_id = {item.table_id: item for item in source_members if item.database_id == database_id}
    selected = [member for member in group.members if member.state == "approved" and member.table_id in source_by_id]
    if not selected:
        raise ValueError("live_database_has_no_approved_members")
    map_rows = {(item.table_id, item.canonical_column_id): item for item in group.mappings}
    projections: list[MemberProjection] = []
    for member in selected:
        source = source_by_id[member.table_id]
        required = needed | set(group.identity.canonical_key_ids)
        names: dict[str, str] = {}
        conversions: dict[str, tuple[str, ...]] = {}
        numeric_types: dict[str, tuple[str, int | None, int | None]] = {}
        identity_source_by_id: dict[str, str] = {}
        for column_id in required:
            mapping = map_rows.get((member.table_id, column_id))
            if mapping is None or mapping.decision.state != "approved":
                raise ValueError("live_member_mapping_missing")
            if mapping.effective_from is not None or mapping.effective_to is not None or mapping.codes:
                raise ValueError("period_code_mapping_requires_live_case_support")
            source_name = source.columns.get(mapping.source_column_id)
            if source_name is None:
                raise ValueError("live_source_column_missing")
            names[column_id] = source_name
            canonical_type = available[column_id].type
            numeric_types[column_id] = (canonical_type.kind, canonical_type.precision, canonical_type.scale)
            source_type = source.column_types.get(mapping.source_column_id)
            if source_type is None:
                raise ValueError("live_source_type_missing")
            source_kind, _source_precision, source_scale = source_type
            numeric_kind = canonical_type.kind in ("int", "decimal")
            if numeric_kind and source_kind == "text":
                raise ValueError("text_numeric_conversion_exactness_unproven")
            if (canonical_type.kind == "decimal" and source_kind == "decimal"
                    and source_scale is not None and canonical_type.scale is not None
                    and source_scale > canonical_type.scale):
                raise ValueError("source_scale_reduction_exactness_unproven")
            requires_numeric_cast = numeric_kind and (source_kind != canonical_type.kind
                                                      or source_type[1] != canonical_type.precision
                                                      or source_scale != canonical_type.scale)
            if source_kind == "float64" and plan.shape in ("sum", "average"):
                raise ValueError("floating_reduction_equality_unproven")
            if not numeric_kind and source_kind != canonical_type.kind:
                raise ValueError("source_target_type_conversion_unsupported")
            if mapping.scale != "1" or mapping.offset != "0" or requires_numeric_cast:
                conversions[column_id] = ("multiply", mapping.scale, mapping.offset)
            if column_id in group.identity.canonical_key_ids:
                if source.column_nullable.get(mapping.source_column_id, True):
                    raise ValueError("live_identity_nullable")
                identity_source_by_id[column_id] = mapping.source_column_id
        identity_sources = tuple(identity_source_by_id[column_id] for column_id in group.identity.canonical_key_ids)
        if identity_sources not in source.unique_keys:
            raise ValueError("live_identity_unique_key_unproven")
        row_id = names[group.identity.canonical_key_ids[0]]
        projections.append(MemberProjection(member.table_id, (source.schema_name, source.table_name), row_id,
                                            names, conversions, numeric_types, tuple(group.identity.canonical_key_ids)))
    return compile_sql(plan, projections, dialect=dialect, max_result_rows=max_result_rows,
                       exchange_distinct_keys=exchange_distinct_keys)


def _converted(column: str, conversion: tuple[str, ...], dialect: str, bind,
               numeric_type: tuple[str, int | None, int | None] | None) -> tuple[str, str | None]:
    op = conversion[0] if conversion else "identity"
    if op == "identity":
        return column, None
    if op == "multiply" and len(conversion) == 3:
        factor, offset = conversion[1:]
        if numeric_type is None:
            raise ValueError("canonical_numeric_type_required")
        kind, precision, scale = numeric_type
        if (kind == "decimal" and precision is not None and scale is not None and precision > 0
                and scale >= 0 and scale <= precision):
            target_type = f"decimal({precision},{scale})"
        elif kind == "int":
            target_type = "bigint"
        else:
            raise ValueError("exact_numeric_type_required")
        if dialect == "tsql":
            source = f"TRY_CONVERT({target_type}, {column})"
            expression = f"({source} * CONVERT({target_type}, {bind(factor)}) + CONVERT({target_type}, {bind(offset)}))"
            value = f"TRY_CONVERT({target_type}, {expression})"
            invalid = (f"CASE WHEN {column} IS NOT NULL AND ({source} IS NULL OR {value} IS NULL "
                       f"OR {value} <> {expression}) THEN 1 ELSE 0 END")
            return value, invalid
        value = f"live_exact_affine({column}, {bind(factor)}, {bind(offset)}, {bind(kind)}, {bind(precision)}, {bind(scale)})"
        invalid = f"CASE WHEN {column} IS NOT NULL AND live_exact_affine_valid({column}, {bind(factor)}, {bind(offset)}, {bind(kind)}, {bind(precision)}, {bind(scale)}) = 0 THEN 1 ELSE 0 END"
        return value, invalid
    raise ValueError("unsupported_conversion")


def compile_sql(plan: LivePlan, members: tuple[MemberProjection, ...] | list[MemberProjection], *, dialect: str,
                max_result_rows: int | None = None, exchange_distinct_keys: bool = False) -> CompiledQuery:
    if dialect not in ("sqlite", "tsql") or plan.shape not in _SHAPES or not members:
        raise ValueError("unsupported_live_plan_or_dialect")
    if plan.shape != "count" and plan.measure_id is None and plan.shape != "date_range":
        raise ValueError("measure_required")
    needed = set(plan.dimensions)
    if plan.measure_id:
        needed.add(plan.measure_id)
    if plan.period_column_id:
        needed.add(plan.period_column_id)
    needed.update(column for column, _op, _value in plan.filters)
    params: dict[str, Any] = {}

    def bind(value: Any) -> str:
        name = f"p{len(params)}"
        params[name] = value
        return ":" + name

    projections: list[str] = []
    diagnostics = {"_bad_" + column_id for column_id in needed
                   if any(member.conversions.get(column_id, ("identity",))[0] == "multiply" for member in members)}
    for member in members:
        absent = needed.difference(member.columns)
        if absent:
            raise ValueError("required_member_column_missing")
        row_col = quote_identifier(member.row_id_column, dialect)
        expressions = [f"{quote_identifier(member.member_id, dialect)} AS _member", f"{row_col} AS _row"]
        bad_expressions: dict[str, str] = {}
        for column_id in sorted(needed):
            physical = quote_identifier(member.columns[column_id], dialect)
            conversion = member.conversions.get(column_id, ("identity",))
            expr, invalid = _converted(physical, conversion, dialect, bind, member.numeric_types.get(column_id))
            expressions.append(f"{expr} AS {quote_identifier(column_id, dialect)}")
            if invalid is not None:
                bad_expressions[column_id] = invalid
        for diagnostic in sorted(diagnostics):
            column_id = diagnostic.removeprefix("_bad_")
            if member.conversions.get(column_id, ("identity",))[0] == "multiply":
                invalid = bad_expressions[column_id]
            else:
                invalid = "0"
            expressions.append(f"{invalid} AS {quote_identifier(diagnostic, dialect)}")
        source = quote_qualified(member.table_name, dialect)
        projections.append("SELECT " + ", ".join(expressions) + " FROM " + source)
    aligned = " UNION ALL ".join(projections)
    where: list[str] = []
    for column, op, value in plan.filters:
        if op not in _COMPARISONS:
            raise ValueError("unsupported_filter")
        where.append(f"{quote_identifier(column, dialect)} {op} {bind(value)}")
    if plan.period_column_id and plan.start is not None:
        where.append(f"{quote_identifier(plan.period_column_id, dialect)} >= {bind(plan.start)}")
    if plan.period_column_id and plan.end is not None:
        where.append(f"{quote_identifier(plan.period_column_id, dialect)} < {bind(plan.end)}")
    filtered = "SELECT * FROM (" + aligned + ") AS aligned"
    if where:
        filtered += " WHERE " + " AND ".join(where)
    group = ", ".join(quote_identifier(item, dialect) for item in plan.dimensions)
    if plan.shape == "count":
        aggregate = "COUNT_BIG(*)" if dialect == "tsql" else "COUNT(*)"
    elif plan.shape == "distinct_count":
        aggregate = f"COUNT(DISTINCT {quote_identifier(plan.measure_id, dialect)})"
    elif plan.shape == "sum":
        value = quote_identifier(plan.measure_id, dialect)
        aggregate = (f"live_exact_aggregate({value}, {bind('sum')}, NULL)" if dialect == "sqlite"
                     else f"SUM({value})")
    elif plan.shape == "average":
        if plan.result_scale is None or plan.result_scale < 0:
            raise ValueError("average_scale_required")
        value = quote_identifier(plan.measure_id, dialect)
        if dialect == "sqlite":
            aggregate = f"live_exact_div(SUM({value}), COUNT({value}), {bind(plan.result_scale)})"
        else:
            types = {member.numeric_types.get(plan.measure_id) for member in members}
            if len(types) != 1:
                raise ValueError("average_output_type_required")
            numeric_type = next(iter(types))
            if not numeric_type or numeric_type[0] != "decimal" or numeric_type[1] is None or plan.result_scale > numeric_type[1]:
                raise ValueError("average_output_type_required")
            target_type = f"decimal({numeric_type[1]},{plan.result_scale})"
            aggregate = f"TRY_CONVERT({target_type}, TRY_CONVERT({target_type}, SUM({value})) / NULLIF(COUNT({value}), 0))"
    elif plan.shape == "smallest":
        value = quote_identifier(plan.measure_id, dialect)
        aggregate = (f"live_exact_aggregate({value}, {bind('smallest')}, NULL)" if dialect == "sqlite"
                     else f"MIN({value})")
    elif plan.shape == "largest":
        value = quote_identifier(plan.measure_id, dialect)
        aggregate = (f"live_exact_aggregate({value}, {bind('largest')}, NULL)" if dialect == "sqlite"
                     else f"MAX({value})")
    else:
        if not plan.period_column_id:
            raise ValueError("date_column_required")
        aggregate = f"MIN({quote_identifier(plan.period_column_id, dialect)}), MAX({quote_identifier(plan.period_column_id, dialect)})"
    exchanging_keys = plan.shape == "distinct_count" and exchange_distinct_keys
    if exchanging_keys:
        selected_parts = [(group + ", " if group else "")
                          + quote_identifier(plan.measure_id, dialect) + " AS _key"]
    elif plan.shape == "date_range":
        date_column = quote_identifier(plan.period_column_id, dialect)
        selected_parts = [f"MIN({date_column}) AS _minimum, MAX({date_column}) AS _maximum"]
    else:
        selected_parts = [(group + ", " if group else "") + aggregate + " AS _value"]
        if plan.shape == "average":
            value = quote_identifier(plan.measure_id, dialect)
            selected_parts.extend((f"SUM({value}) AS _sum", f"COUNT({value}) AS _count"))
    selected = ", ".join(selected_parts)
    sql = "WITH aligned AS (" + aligned + "), issues AS (SELECT "
    if diagnostics:
        sql += ", ".join(f"COALESCE(SUM({quote_identifier(name, dialect)}), 0) AS {quote_identifier(name, dialect)}"
                         for name in sorted(diagnostics))
    else:
        sql += "0 AS _issue_marker"
    sql += " FROM aligned), filtered AS (SELECT * FROM aligned"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += "), results AS (SELECT "
    if exchanging_keys:
        sql += "DISTINCT " + selected + ", 1 AS _result_present FROM filtered WHERE "
        sql += quote_identifier(plan.measure_id, dialect) + " IS NOT NULL"
    else:
        sql += selected + ", 1 AS _result_present FROM filtered"
        if group:
            sql += " GROUP BY " + group
    sql += ") SELECT results.*, "
    sql += ", ".join(f"issues.{quote_identifier(name, dialect)}" for name in sorted(diagnostics)) if diagnostics else "issues._issue_marker"
    sql += " FROM issues LEFT JOIN results ON 1 = 1"
    if max_result_rows is not None:
        if max_result_rows <= 0:
            raise ValueError("invalid_result_limit")
        if dialect == "tsql":
            sql = sql.replace(" SELECT results.*", f" SELECT TOP ({bind(max_result_rows + 1)}) results.*")
        else:
            sql += f" LIMIT {bind(max_result_rows + 1)}"
    return CompiledQuery(sql, params, tuple(sorted(needed)), tuple(sorted(diagnostics)))

