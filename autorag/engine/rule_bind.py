"""Evidence based binding of imported rule names to an approved topic group.

This module proposes bindings only. It never evaluates source code or calculates a measure.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import json
import re
from typing import Iterable

from sqlglot import exp, parse

from autorag.engine.rule_contract import RuleBundle, RuleHole, RuleUnit
from autorag.engine.source_package import Envelope
from autorag.engine.topic_group import GroupCard


@dataclass(frozen=True)
class Candidate:
    target_id: str
    display_name: str
    evidence: tuple[str, ...]


@dataclass(frozen=True)
class HoleBinding:
    name: str
    kind: str
    locator: str
    value: str | None
    value_state: str
    reason: str


@dataclass(frozen=True)
class UnitBinding:
    unit_id: str
    locator: str
    state: str
    reason: str
    tables: tuple[Candidate, ...]
    columns: tuple[Candidate, ...]
    holes: tuple[HoleBinding, ...]
    private: bool
    missing: tuple[str, ...] = ()  # names of the rule that are not in the data
    unclear: tuple[str, ...] = ()  # names of the rule with several or only similar candidates


@dataclass(frozen=True)
class RuleBinding:
    bundle_id: str
    report_revision: str
    group_id: str
    group_revision: int
    dependencies: tuple[tuple[str, str], ...]
    state: str
    reason: str
    units: tuple[UnitBinding, ...]
    conflicts: tuple["RuleConflict", ...]


@dataclass(frozen=True)
class ConflictSide:
    locator: str
    operation_names: tuple[str, ...]
    input_names: tuple[str, ...]
    plain_words: str
    calculation_evidence: str


@dataclass(frozen=True)
class RuleConflict:
    measure_name: str
    sides: tuple[ConflictSide, ...]
    reason: str


_REASON_EXACT = "exact_evidence_bound"
_REASON_QUESTION = "candidate_ambiguity_requires_admin"
_REASON_MISSING = "not_in_your_data"
_REASON_PRIVATE = "private_dependency_closed"
_REASON_CHANGED = "dependency_changed_check_again"
_REASON_UNSUPPORTED = "source_semantics_not_supported"
_REASON_HOLE = "parameter_answer_required"
_REASON_CELL_UNCAPTURED = "cell_value_not_captured"
_REASON_CONFLICT = "conflicting_calculations_require_admin"
_REASON_UNREADABLE = "part_of_the_report_unreadable"
_REASON_FORMULA_REPORT = "formula_over_report_cells"

# a part of the report that could not be read at all: it is named, never left out
_UNREADABLE = frozenset({"source_unreadable", "workbook_unreadable", "unreadable", "olevba_unavailable",
                         "project_password_protected", "module_unreadable", "project_unreadable", "workbook_encrypted",
                         "no_readable_vba", "source_type_unsupported"})
_MARK = re.compile(r"\{\{[^{}]*\}\}")


def _norm(value: str) -> str:
    return value.replace("[", "").replace("]", "").replace('"', "").replace("`", "").strip().casefold()


def _similar(left: str, right: str) -> bool:
    first = _norm(left)
    second = _norm(right)
    return bool(first and second and first != second and (first in second or second in first))


def _qualified_names(package: Envelope) -> tuple[str, ...]:
    table = package.payload.table
    names = [table.name]
    schema = getattr(package.payload, "schema_name", None) or table.locator.selector
    if schema:
        names.append(f"{schema}.{table.name}")
    if table.native_key:
        names.append(table.native_key)
    return tuple(dict.fromkeys(names))


def _group_targets(group: GroupCard, packages: tuple[Envelope, ...]):
    members = {member.table_id for member in group.members if member.state == "approved"}
    mapping_by_table: dict[str, dict[str, str]] = {}
    for mapping in group.mappings:
        if mapping.table_id in members and mapping.decision.state == "approved":
            mapping_by_table.setdefault(mapping.table_id, {})[mapping.source_column_id] = mapping.canonical_column_id
    table_targets = []
    column_targets: dict[str, list[tuple[str, str]]] = {}
    privacy: dict[str, bool] = {}
    for package in packages:
        if package.payload_kind != "TABLE":
            continue
        table_id = package.payload.table.id
        if table_id not in members:
            continue
        table_targets.append((table_id, package, mapping_by_table.get(table_id, {})))
        for column in package.payload.columns:
            canonical_id = mapping_by_table.get(table_id, {}).get(column.resource.id)
            if canonical_id:
                column_targets.setdefault(canonical_id, []).append((column.resource.id, column.resource.name))
                privacy[canonical_id] = privacy.get(canonical_id, False) or column.privacy != "public"
    canonical = {column.id: column for column in group.columns if column.decision.state == "approved"}
    for column_id, column in canonical.items():
        column_targets.setdefault(column_id, [])
        for alias in (column.name, *column.aliases):
            column_targets[column_id].append((column_id, alias))
    return table_targets, column_targets, privacy


def _table_candidates(name: str, targets) -> tuple[Candidate, ...]:
    wanted = _norm(name)
    found: list[Candidate] = []
    for table_id, package, _ in targets:
        qualified = _qualified_names(package)
        matched = [candidate for candidate in qualified if _norm(candidate) == wanted]
        if matched:
            found.append(Candidate(table_id, package.payload.table.name, tuple(f"exact_name:{item}" for item in matched)))
            continue
        leaf = wanted.rsplit(".", 1)[-1]
        if "." in wanted and _norm(package.payload.table.name) == leaf:
            if not package.payload.table.locator.selector:
                evidence = "qualified_name_schema_not_retained"
            else:
                evidence = f"other_schema_name:{package.payload.table.locator.selector}.{package.payload.table.name}"
            found.append(Candidate(table_id, package.payload.table.name, (evidence,)))
        elif any(_similar(leaf, candidate) for candidate in qualified):
            found.append(Candidate(table_id, package.payload.table.name, (f"similar_name:{package.payload.table.name}",)))
    exact = tuple(item for item in found if item.evidence[0].startswith("exact_name:"))
    # "schema.table" written in full means that table, not a table of the same name in another schema
    return exact if "." in wanted and exact else tuple(found)


def _column_candidates(name: str, targets) -> tuple[Candidate, ...]:
    wanted = _norm(name)
    exact: dict[str, Candidate] = {}
    similar: dict[str, Candidate] = {}
    for column_id, names in targets.items():
        matched = [candidate for _, candidate in names if _norm(candidate) == wanted]
        if matched:
            exact[column_id] = Candidate(column_id, names[0][1], tuple(f"exact_name:{item}" for item in matched))
            continue
        nearby = [candidate for _, candidate in names if _similar(wanted, candidate)]
        if nearby:
            similar[column_id] = Candidate(column_id, names[0][1], tuple(f"similar_name:{item}" for item in nearby))
    return tuple(exact.values()) if exact else tuple(similar.values())


def _parsed(evidence: str):
    """The one statement of a query as SQL Server writes it, every hole as NULL; None when it cannot be read."""
    try:
        statements = parse(_MARK.sub("NULL", evidence), read="tsql", error_level="RAISE")
    except Exception:
        return None
    if len(statements) != 1 or statements[0] is None:
        return None
    return statements[0]


def _sql_names(unit: RuleUnit):
    """(tables as written with their alias, columns as written with their qualifier, whether every column is read)."""
    tree = _parsed(unit.evidence) if unit.kind == "query" else None
    if tree is None:
        return (), (), False
    steps = {cte.alias.casefold() for cte in tree.find_all(exp.CTE)}
    tables = tuple(dict.fromkeys((f"{table.db}.{table.name}" if table.db else table.name, table.alias_or_name)
                                 for table in tree.find_all(exp.Table) if table.name.casefold() not in steps))
    named = {item.alias.casefold() for item in tree.find_all(exp.Alias) if item.alias}
    columns = []
    for column in tree.find_all(exp.Column):
        if not column.name or column.name == "*":
            continue
        if not column.table and column.name.casefold() in named and column.find_ancestor(exp.Order) is not None:
            continue  # ORDER BY the name of a figure
        columns.append((column.table, column.name))
    every = any(isinstance(item, exp.Star) or isinstance(item, exp.Column) and item.name == "*"
                for select in tree.find_all(exp.Select) for item in select.expressions)
    return tables, tuple(dict.fromkeys(columns)), every


def _table_columns(entry, columns) -> dict[str, tuple[tuple[str, str], ...]]:
    """canonical column id -> its names, for the columns one table has."""
    _, package, mapping = entry
    found: dict[str, list[tuple[str, str]]] = {}
    for column in package.payload.columns:
        canonical = mapping.get(column.resource.id)
        if canonical:
            found.setdefault(canonical, []).append((column.resource.id, column.resource.name))
    for canonical in found:
        found[canonical].extend(item for item in columns.get(canonical, ()) if item not in found[canonical])
    return {canonical: tuple(names) for canonical, names in found.items()}


def _projections(tree):
    select = tree.find(exp.Select) if tree is not None else None
    if select is None:
        return ()
    return tuple((projection.alias, projection) for projection in select.expressions
                 if projection.alias and projection.find(exp.AggFunc) is not None)


def _calculation(tree, projection) -> str:
    """What one figure is made of: the expression, the tables and the conditions that are not a period or a hole."""
    tables = sorted({_norm(table.name) for table in tree.find_all(exp.Table)})
    conditions = []
    for where in tree.find_all(exp.Where):
        parts = where.this.flatten() if isinstance(where.this, exp.And) else (where.this,)
        for part in parts:
            dated = any(isinstance(item, exp.Null) and not isinstance(part, exp.Is) or isinstance(item, exp.Literal)
                        and item.is_string and re.match(r"NULL$|\d{4}-\d{2}-\d{2}", item.this) for item in part.walk())
            if not dated:
                conditions.append(part.sql(dialect="tsql").casefold())
    return "|".join([projection.this.sql(dialect="tsql").casefold(), ",".join(tables), *sorted(conditions)])


def _hole_kind(hole: RuleHole, evidence: str) -> str:
    name = hole.name.casefold()
    marker = "{{cell:" + name + "}}"
    folded = evidence.casefold()
    position = folded.find(marker)
    if position < 0:
        context = name
    else:
        prefix = folded[:position]
        suffix = folded[position + len(marker):]
        separators = (",", " and ", " or ", " where ", " having ", " set ")
        start = max((prefix.rfind(separator) for separator in separators), default=-1)
        ends = [found for separator in separators if (found := suffix.find(separator)) >= 0]
        end = min(ends) if ends else len(suffix)
        context = prefix[start + len(next((separator for separator in separators
                                            if prefix.endswith(separator)), "")):]
        context += marker + suffix[:end]
    if any(term in name for term in ("date", "period", "month", "year")) or re.search(
            r"(?:date|period|month|year)\b", context):
        return "period"
    if any(term in name for term in ("limit", "threshold", "maximum", "minimum")):
        return "number_limit"
    if re.search(r"(?:=|<>|>=|<=|>|<)\s*['\"][^'\"]*\{\{cell:", context):
        return "free_text"
    if re.search(r"\bin\s*\([^)]*\{\{cell:", context) or any(
            term in name for term in ("code", "status", "type")) or re.search(r"\b(?:status|code)\b", context):
        return "code_list_value"
    if re.search(r"(?:>=|<=|<>|=|>|<)\s*\{\{cell:", context):
        return "number_limit"
    return "free_text"


def _holes(unit: RuleUnit, cell_values: dict[str, tuple[str, str]] | None = None) -> tuple[HoleBinding, ...]:
    cell_values = cell_values or {}
    result = []
    for hole in unit.holes:
        captured = cell_values.get(_norm(hole.name)) if hole.kind == "cell" else None
        result.append(HoleBinding(hole.name, _hole_kind(hole, unit.evidence), hole.locator,
                                  captured[1] if captured else None,
                                  f"today:{captured[0]}" if captured else "not_captured",
                                  _REASON_CELL_UNCAPTURED if not captured else _REASON_HOLE))
    return tuple(result)


def _unit_binding(unit: RuleUnit, targets, columns, privacy) -> UnitBinding:
    if unit.kind == "module":
        return UnitBinding(unit.id, unit.locator, "cannot_be_used", _REASON_UNREADABLE, (), (), (), False)
    if unit.kind == "formula":
        metadata = dict(unit.metadata)
        try:
            ranges = tuple(tuple(item) for item in json.loads(metadata.get("input_ranges", "[]")))
        except (TypeError, ValueError):
            ranges = ()
        if ranges:
            from openpyxl.utils.cell import range_boundaries

            def rows_in(item):
                try:
                    _min_column, min_row, _max_column, max_row = range_boundaries(str(item[1]).replace("$", ""))
                    return (max_row or min_row or 0) - (min_row or max_row or 0)
                except (TypeError, ValueError):
                    return 0

            if any(rows_in(item) for item in ranges):
                ranges = tuple(item for item in ranges if rows_in(item))
        if not ranges:
            return UnitBinding(unit.id, unit.locator, "needs_answer", _REASON_QUESTION, (), (), _holes(unit), False)
        try:
            listed = json.loads(metadata.get("list_headings", "{}"))  # every heading of the list a column belongs to
        except (TypeError, ValueError):
            listed = {}
        table_results: list[Candidate] = []
        column_results: list[Candidate] = []
        unresolved = False
        ambiguous = False
        for sheet_name, cell_range, headers in ranges:
            if not headers:
                unresolved = True
                continue
            matches = []
            for table_id, package, mapping in targets:
                available = []
                for column in package.payload.columns:
                    canonical_id = mapping.get(column.resource.id)
                    if canonical_id:
                        available.append((column.resource.name, canonical_id))
                mapped_ids = set(mapping.values())
                for canonical_id, names in columns.items():
                    if canonical_id not in mapped_ids:
                        continue
                    for _, display in names:
                        available.append((display, canonical_id))
                resolved_headers = []
                for header in headers:
                    found = {canonical_id for name, canonical_id in available if _norm(name) == _norm(header)}
                    if len(found) != 1:
                        break
                    resolved_headers.append(next(iter(found)))
                table_columns = {canonical_id for _, canonical_id in available}
                named = {_norm(name) for name, _ in available}
                whole_list = all(_norm(name) in named for name in listed.get(sheet_name, ()))
                if whole_list and len(resolved_headers) == len(headers) and len(set(resolved_headers)) == len(headers) \
                        and set(resolved_headers) <= table_columns:
                    sheet_match = _norm(package.payload.table.name) == _norm(sheet_name)
                    evidence = ("exact_sheet_and_header_set",) if sheet_match else ("same_column_set:" + ",".join(headers),)
                    matches.append((Candidate(table_id, package.payload.table.name, evidence),
                                    tuple(Candidate(item, next(name for name, target in available if target == item),
                                                    (f"exact_header:{headers[index]}",))
                                          for index, item in enumerate(resolved_headers))))
            if len(matches) != 1:
                unresolved = not matches
                ambiguous = ambiguous or len(matches) > 1
                for candidate, matched_columns in matches:
                    table_results.append(candidate)
                    column_results.extend(matched_columns)
            else:
                table_candidate, matched_columns = matches[0]
                table_results.append(table_candidate)
                column_results.extend(matched_columns)
                # the only table that holds every column of a list of two or more columns is that list's table
                ambiguous = ambiguous or not (table_candidate.evidence[0].startswith("exact_sheet")
                                              or len(listed.get(sheet_name, ())) > 1)
        private = any(privacy.get(item.target_id, False) for item in column_results)
        if private:
            return UnitBinding(unit.id, unit.locator, "bound_closed", _REASON_PRIVATE, (), (), (), True)
        if unresolved:
            return UnitBinding(unit.id, unit.locator, "needs_answer", _REASON_FORMULA_REPORT, tuple(table_results),
                               tuple(column_results), _holes(unit), False)
        if ambiguous:
            return UnitBinding(unit.id, unit.locator, "needs_answer", _REASON_QUESTION, tuple(table_results),
                               tuple(column_results), _holes(unit), False)
        return UnitBinding(unit.id, unit.locator, "bound", _REASON_EXACT, tuple(table_results),
                           tuple(column_results), _holes(unit), False)
    raw_tables, raw_columns, every = _sql_names(unit)
    if not raw_tables:
        return UnitBinding(unit.id, unit.locator, "cannot_be_used", _REASON_UNSUPPORTED, (), (), _holes(unit), False)
    table_results: list[Candidate] = []
    column_results: list[Candidate] = []
    missing: list[str] = []
    unclear: list[str] = []
    entries = {entry[0]: entry for entry in targets}
    by_alias: dict[str, list] = {}
    every_entry: list = []
    is_private = False
    for source_name, alias in raw_tables:
        found = _table_candidates(source_name, targets)
        table_results.extend(found)
        if not found:
            missing.append(source_name)
        elif len(found) > 1 or not all(e.startswith("exact_name:") for item in found for e in item.evidence):
            unclear.append(source_name)
        chosen = [entries[item.target_id] for item in found]
        by_alias.setdefault(_norm(alias), []).extend(chosen)
        by_alias.setdefault(_norm(source_name), []).extend(chosen)
        every_entry.extend(chosen)
    closed = {(entry[0], column.resource.id) for entry in every_entry for column in entry[1].payload.columns
              if getattr(column, "privacy", "public") != "public"} if every_entry and hasattr(
                  every_entry[0][1].payload, "columns") else set()
    if every:
        is_private = bool(closed)
    table_missing = bool(missing)
    for qualifier, source_name in raw_columns:
        scope = by_alias.get(_norm(qualifier), []) if qualifier else every_entry
        if not scope:
            continue  # the table itself is missing and is named
        names: dict[str, tuple] = {}
        for entry in scope:
            for canonical, items in _table_columns(entry, columns).items():
                names[canonical] = tuple(dict.fromkeys(names.get(canonical, ()) + items))
        found = _column_candidates(source_name, names)
        column_results.extend(found)
        hit = {item.target_id for item in found}
        for entry in scope:
            for resource_id, canonical in entry[2].items():
                if canonical in hit and ((entry[0], resource_id) in closed or privacy.get(canonical, False)):
                    is_private = True
        if not found:
            if not table_missing:
                missing.append(source_name)
        elif len(found) > 1 or not all(e.startswith("exact_name:") for item in found for e in item.evidence):
            unclear.append(source_name)
    unresolved, similar = bool(missing), bool(unclear)
    holes = _holes(unit)
    if unit.kind != "query":
        return UnitBinding(unit.id, unit.locator, "cannot_be_used", _REASON_UNSUPPORTED, tuple(table_results),
                           tuple(column_results), holes, is_private)
    if is_private:
        return UnitBinding(unit.id, unit.locator, "bound_closed", _REASON_PRIVATE, (), (), (), True)
    if unresolved:
        return UnitBinding(unit.id, unit.locator, "needs_answer", _REASON_MISSING, tuple(table_results),
                           tuple(column_results), holes, False, tuple(dict.fromkeys(missing)))
    if similar:
        return UnitBinding(unit.id, unit.locator, "needs_answer", _REASON_QUESTION, tuple(table_results),
                           tuple(column_results), holes, False, (), tuple(dict.fromkeys(unclear)))
    if holes:
        if unit.state != "resolved" and any(hole.kind not in {"cell", "parameter"} for hole in unit.holes):
            return UnitBinding(unit.id, unit.locator, "cannot_be_used", _REASON_UNSUPPORTED, tuple(table_results),
                               tuple(column_results), holes, False)
        return UnitBinding(unit.id, unit.locator, "needs_answer", _REASON_HOLE, tuple(table_results),
                           tuple(column_results), holes, False)
    if unit.state != "resolved":
        return UnitBinding(unit.id, unit.locator, "cannot_be_used", _REASON_UNSUPPORTED, tuple(table_results),
                           tuple(column_results), holes, False)
    return UnitBinding(unit.id, unit.locator, "bound", _REASON_EXACT, tuple(table_results), tuple(column_results), holes, False)


def _conflicts(units: tuple[RuleUnit, ...], bindings: tuple[UnitBinding, ...]) -> tuple[RuleConflict, ...]:
    by_measure: dict[str, list[tuple[RuleUnit, exp.Expression, str]]] = {}
    for unit, binding in zip(units, bindings):
        if unit.kind == "query" and not binding.private:
            tree = _parsed(unit.evidence)
            for name, projection in _projections(tree):
                by_measure.setdefault(name.casefold(), []).append((unit, projection, _calculation(tree, projection)))
    result = []
    for name, entries in by_measure.items():
        if len({signature for _, _, signature in entries}) > 1:
            sides = []
            for unit, projection, signature in entries:
                operations = tuple(dict.fromkeys(aggregate.key.upper() for aggregate in projection.find_all(exp.AggFunc)))
                inputs = tuple(dict.fromkeys(column.name for column in projection.find_all(exp.Column)))
                summary = ", ".join(f"{operation.casefold()} of {', '.join(inputs)}" for operation in operations)
                conditions = signature.split("|")[2:]
                if conditions:
                    summary += " where " + " and ".join(conditions)
                sides.append(ConflictSide(unit.locator, operations, inputs, summary or projection.sql(),
                                          projection.sql(dialect="tsql")))
            result.append(RuleConflict(name, tuple(sides), _REASON_CONFLICT))
    return tuple(result)


def _source_of(unit: RuleUnit) -> str:
    """The file a unit came from: the first part of its place."""
    return unit.locator.split("/")[0].split(":")[0]


def bind_rule(bundle: RuleBundle, group: GroupCard, packages: Iterable[Envelope], *,
              observed_dependencies: dict[str, str] | None = None,
              prior_binding: RuleBinding | None = None) -> RuleBinding:
    """Bind extracted names to approved package/group identities, returning questions explicitly."""
    package_tuple = tuple(packages)
    targets, columns, privacy = _group_targets(group, package_tuple)
    dependency_rows = [(dependency.id, dependency.revision) for dependency in group.dependencies]
    dependency_rows.extend((f"rule-edge:{edge.source_id}>{edge.target_id}:{edge.kind}:{edge.locator}", edge.state)
                           for edge in bundle.dependencies)
    dependency_rows.append((f"group:{group.id}", group.content_hash))
    dependency_rows.extend((package.package_id, package.content_fingerprint) for package in package_tuple)
    dependency_rows.append((f"rule-bundle:{bundle.bundle_id}", bundle.report_revision))
    dependency_rows.extend((f"rule-unit:{unit.id}", unit.evidence_hash) for unit in bundle.units)
    dependency_rows.extend((f"rule-source:{unit.module}", value)
                           for unit in bundle.units for key, value in unit.metadata
                           if key == "source_file_hash")
    changed = observed_dependencies is not None and any(
        observed_dependencies.get(key) != revision for key, revision in dependency_rows)
    changed |= prior_binding is not None and prior_binding.dependencies != tuple(dependency_rows)
    values_of: dict[str, dict[str, tuple[str, str]]] = {}
    for unit in bundle.units:
        for key, value in unit.metadata:
            if key == "cell_values":
                found: dict[str, tuple[str, str]] = {}
                bare: dict[str, list[tuple[str, str]]] = {}
                try:
                    for sheet, address, value_type, current in json.loads(value):
                        found[_norm(f"{sheet}!{address}")] = (value_type, current)
                        bare.setdefault(_norm(address), []).append((value_type, current))
                except (TypeError, ValueError):
                    pass
                found.update({address: values[0] for address, values in bare.items() if len(values) == 1})
                values_of[_source_of(unit)] = found
    rules = tuple(unit for unit in bundle.units
                  if unit.kind in {"query", "formula"}
                  or unit.kind == "module" and unit.state != "resolved" and _UNREADABLE & set(unit.limitations))
    by_id = {unit.id: unit for unit in rules}
    bindings = tuple(_unit_binding(unit, targets, columns, privacy) for unit in rules)
    bindings = tuple(item if item.private else replace(
        item, holes=_holes(by_id[item.unit_id], values_of.get(_source_of(by_id[item.unit_id]), {}))) for item in bindings)
    conflicts = _conflicts(rules, bindings)
    if group.decision.state != "approved":
        state, reason = "needs_answer", _REASON_QUESTION
    elif changed:
        state, reason = "needs_answer", _REASON_CHANGED
        bindings = tuple(replace(item, state="needs_answer", reason=_REASON_CHANGED) for item in bindings)
    elif conflicts:
        state, reason = "needs_answer", _REASON_CONFLICT
    elif any(item.state == "cannot_be_used" for item in bindings):
        state, reason = "cannot_be_used", _REASON_UNSUPPORTED
    elif any(item.state.startswith("needs_answer") for item in bindings):
        state, reason = "needs_answer", _REASON_QUESTION
    elif any(item.state == "bound_closed" for item in bindings):
        state, reason = "bound_closed", _REASON_PRIVATE
    else:
        state, reason = "bound", _REASON_EXACT
    return RuleBinding(bundle.bundle_id, bundle.report_revision, group.id, group.revision,
                       tuple(dependency_rows), state, reason, bindings, conflicts)
