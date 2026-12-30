"""Build deterministic, permission-aware examples from an approved SQL notation relation.

Wording forms and numeric budgets are supplied by the caller from the versioned settings/strings
layer. This module has no model, database, publication, or approval side effects.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import time
from typing import Any, Callable, Collection, Mapping, Sequence

from autorag.engine import sql_notation
from autorag.engine.config import SETTINGS_FILE
from autorag.tools.config_loader import shared_proof_config, shared_yaml

_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_ALLOWED_OPS = {
    "rows": "COUNT(*)",
    "different": "COUNT(DISTINCT {measure})",
    "sum": "SUM({measure})",
    "average": "AVG({measure})",
    "smallest": "MIN({measure})",
    "largest": "MAX({measure})",
}
_REQUIRED_SETTINGS = frozenset({"max_examples_per_build", "time_limit_seconds", "max_notation_chars",
                                "retrieval_minimum", "retrieval_limit"})
_TEXTS_FILE = Path(__file__).resolve().parents[1] / "ui" / "core_settings_texts.yaml"


def configured_inputs() -> tuple["ExampleSettings", Mapping[str, Sequence[str]]]:
    """Read recommended budgets and the shipped sentence forms from app-owned files."""
    defaults = shared_proof_config(SETTINGS_FILE)["build"]
    texts = shared_yaml(_TEXTS_FILE)["example_sentence_forms"]
    settings = ExampleSettings(defaults["example_max_per_layer"], defaults["example_time_seconds"],
                               defaults["example_notation_chars"], defaults["example_retrieval_minimum"],
                               defaults["example_retrieval_limit"])
    return settings, texts


def confirmed_metadata(relation: sql_notation.Relation, cards: Sequence[Mapping[str, Any]]) -> tuple[
        dict[str, str], dict[str, str], dict[str, tuple[str, ...]]]:
    """Project confirmed card text and units onto unambiguous relation columns.

    Resource ids are the relation's own table and column ids, which the live ACL checks directly.
    """
    named_cards: dict[str, list[Mapping[str, Any]]] = {}
    for card in cards:
        if card.get("kind") == "column" and isinstance(card.get("name"), str):
            named_cards.setdefault(card["name"], []).append(card)
    meanings: dict[str, str] = {}
    units: dict[str, str] = {}
    needed_rights: dict[str, tuple[str, ...]] = {}
    table = relation.table_id or relation.name
    needed_rights[table] = (table,)
    for column in relation.columns:
        matches = named_cards.get(column.name, ())
        if len(matches) == 1:
            card = matches[0]
            if isinstance(card.get("text"), str):
                meanings[column.id] = card["text"]
            if isinstance(card.get("unit"), str):
                units[column.id] = card["unit"]
        needed_rights[column.id] = (column.id,)
    return meanings, units, needed_rights


@dataclass(frozen=True)
class ExampleSettings:
    """Explicit build budgets. Values must be read from the application's setting service."""

    max_examples_per_build: int
    time_limit_seconds: float
    max_notation_chars: int
    retrieval_minimum: int
    retrieval_limit: int

    @classmethod
    def from_mapping(cls, values: Mapping[str, Any]) -> "ExampleSettings":
        if not _REQUIRED_SETTINGS <= values.keys():
            raise ValueError("missing example builder settings")
        settings = cls(*(values[key] for key in ("max_examples_per_build", "time_limit_seconds", "max_notation_chars",
                                                 "retrieval_minimum", "retrieval_limit")))
        if any(isinstance(value, bool) or not isinstance(value, int) or value < 1
               for value in (settings.max_examples_per_build, settings.max_notation_chars,
                             settings.retrieval_minimum, settings.retrieval_limit)):
            raise ValueError("example count and notation limits must be positive integers")
        if settings.retrieval_minimum > settings.retrieval_limit:
            raise ValueError("retrieval minimum cannot exceed its maximum")
        if isinstance(settings.time_limit_seconds, bool) or not isinstance(settings.time_limit_seconds, (int, float)) \
                or settings.time_limit_seconds <= 0:
            raise ValueError("example time limit must be positive")
        return settings


@dataclass(frozen=True)
class Example:
    pattern: str
    notation: str
    question: str
    tables: tuple[str, ...]
    columns: tuple[str, ...]
    meanings: tuple[tuple[str, str], ...]
    units: tuple[tuple[str, str], ...]
    layer_version: str
    needed_rights: tuple[str, ...]
    grain: str

    def as_record(self) -> dict[str, Any]:
        return {"pattern": self.pattern, "notation": self.notation, "question": self.question,
                "tables": self.tables, "columns": self.columns, "meanings": self.meanings,
                "units": self.units, "layer_version": self.layer_version,
                "needed_rights": self.needed_rights, "grain": self.grain}


@dataclass(frozen=True)
class BuildReport:
    examples: tuple[Example, ...]
    excluded: Mapping[str, int]
    exclusion_reasons: Mapping[str, str]
    timed_out: bool


def _quoted(name: str) -> str:
    return "[" + name.replace("]", "]]" ) + "]"


def _identifier(relation: sql_notation.Relation, column_id: str) -> str:
    """Render a relation-qualified physical name from the approved notation binding."""
    table, _, name = column_id.rpartition(".")
    if not table or not name:
        raise ValueError("approved column id must be relation-qualified")
    return f"{_quoted(table)}.{_quoted(name)}"


def _word_set(text: str) -> set[str]:
    return {word.casefold() for word in _WORD.findall(text)}


def _plan_dependencies(plan: Any, relation: sql_notation.Relation) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Resolve every translated PLAN identifier back to the approved relation metadata."""
    column_ids = {column.id for column in relation.columns}
    selected = {plan.column, *plan.split}
    selected.update(column for column, _value in plan.filters)
    if plan.date_column:
        selected.add(plan.date_column)
    if plan.per:
        selected.add(plan.per)
    selected.discard("year")
    selected.discard("month")
    if plan.operation == "rows" and plan.column in {relation.table_id, relation.name}:
        selected.discard(plan.column)
    if not selected <= column_ids:
        raise ValueError("notation checker returned a dependency outside the approved relation")
    products = {column.id: column.product_columns for column in relation.columns if column.product_columns}
    for identifier in tuple(selected):
        selected.update(products.get(identifier, ()))
    tables = {relation.table_id or relation.name}
    for identifier in selected:
        table, _, _name = identifier.rpartition(".")
        if table:
            tables.add(table)
    return tuple(sorted(tables)), tuple(sorted(selected))


def build_examples(
    relation: sql_notation.Relation,
    *,
    layer_version: str,
    meanings: Mapping[str, str],
    units: Mapping[str, str],
    sentence_forms: Mapping[str, Sequence[str]],
    settings: ExampleSettings,
    grain: str,
    needed_rights: Mapping[str, Collection[str]],
    now: Callable[[], float] = time.monotonic,
) -> BuildReport:
    """Generate stable examples only when the current notation checker accepts their PLAN.

    `sentence_forms` maps pattern names to format strings with `{measure}`, `{table}`, `{unit}` and
    optionally `{dimension}` placeholders. `meanings`, units and rights resource IDs are produced by
    the caller's confirmed layer adapter. The relation columns and links come from
    `Layer.relation()` in confirm_way.py; card names/aliases are produced by build_cards.py.
    """
    if not layer_version or not grain:
        raise ValueError("a confirmed layer version and approved grain are required")
    if not isinstance(relation, sql_notation.Relation) or not relation.row_grain:
        return BuildReport((), {"unapproved_grain": 1}, {"unapproved_grain": "the notation relation has no approved row grain"}, False)
    started = now()
    deadline = started + settings.time_limit_seconds
    excluded: dict[str, int] = {}
    reasons: dict[str, str] = {
        "ratio": "the notation checker has no ratio operation",
        "share": "the notation checker does not accept SHARE semantics",
        "ranking": "the notation checker does not preserve ranking and tie semantics",
        "period_comparison": "the notation checker does not accept period comparison",
    }

    def omit(pattern: str, reason: str) -> None:
        excluded[pattern] = excluded.get(pattern, 0) + 1
        reasons[pattern] = reason

    for unsupported in ("ratio", "share", "ranking", "period_comparison"):
        omit(unsupported, reasons[unsupported])

    table_sql = _quoted(relation.name)
    candidates: list[Example] = []
    operation_pairs = tuple(_ALLOWED_OPS.items())
    seen: set[tuple[str, str, str]] = set()
    columns = tuple(sorted(relation.columns, key=lambda column: column.id))
    root_name = relation.name.rsplit(".", 1)[-1].strip("[]`\"").casefold()

    def root_measure(column: sql_notation.Column) -> bool:
        if column.product_columns:
            return all(part.rpartition(".")[0].rsplit(".", 1)[-1].casefold() == root_name
                       for part in column.product_columns)
        return column.id.rpartition(".")[0].rsplit(".", 1)[-1].casefold() == root_name

    schema_patterns: list[tuple[str, str, str, str, str, str, str]] = []
    # (pattern, operation, measure id/name, notation, dimension id/name)
    for operation, aggregate in operation_pairs:
        if now() > deadline:
            return BuildReport((), dict(sorted(excluded.items())), dict(sorted(reasons.items())), True)
        eligible = [column for column in columns
                    if (operation == "rows" and column.id == relation.table_id)
                    or (operation == "different" and "different" in column.operations)
                    or (operation not in ("rows", "different") and operation in column.operations
                        and root_measure(column))]
        if operation == "rows" and not eligible and relation.table_id:
            # COUNT(*) names the approved table grain, which the Relation represents separately.
            eligible = [None]
        if not eligible:
            omit(operation, "no approved relation column/grain exposes this operation")
            continue
        for column in eligible:
            if now() > deadline:
                return BuildReport((), dict(sorted(excluded.items())), dict(sorted(reasons.items())), True)
            selected_id = relation.table_id if column is None else column.id
            selected_name = relation.name if column is None else column.name
            measure = "*" if column is None else (
                " * ".join(_identifier(relation, part) for part in column.product_columns)
                if column.product_columns else _identifier(relation, column.id))
            sql_measure = aggregate.format(measure=measure)
            schema_patterns.append((operation, operation, selected_id, selected_name,
                                    f"SELECT {sql_measure} FROM {table_sql}", "", ""))
            for dimension in columns:
                if now() > deadline:
                    return BuildReport((), dict(sorted(excluded.items())), dict(sorted(reasons.items())), True)
                if dimension.group:
                    dimension_sql = _identifier(relation, dimension.id)
                    grouped = f"SELECT {sql_measure}, {dimension_sql} FROM {table_sql} GROUP BY {dimension_sql}"
                    schema_patterns.append((f"{operation}_by_dimension", operation, selected_id, selected_name,
                                            grouped, dimension.id, dimension.name))
                if dimension.date:
                    dimension_sql = f"YEAR({_identifier(relation, dimension.id)})"
                    grouped = f"SELECT {sql_measure}, {dimension_sql} FROM {table_sql} GROUP BY {dimension_sql}"
                    schema_patterns.append((f"{operation}_by_year", operation, selected_id, selected_name,
                                            grouped, dimension.id, dimension.name))
                    month_sql = f"MONTH({_identifier(relation, dimension.id)})"
                    grouped_months = (f"SELECT {sql_measure}, {dimension_sql}, {month_sql} FROM {table_sql} "
                                      f"GROUP BY {dimension_sql}, {month_sql}")
                    schema_patterns.append((f"{operation}_by_month", operation, selected_id, selected_name,
                                            grouped_months, dimension.id, dimension.name))
            approved_links = tuple(sorted((link for link in relation.links
                                           if link.approved and link.many_to_one and link.complete),
                                          key=lambda link: (link.child_relation, link.child_column,
                                                            link.parent_relation, link.parent_column)))
            if relation.links and not approved_links:
                omit("over_link", "no link in the confirmed relation is complete, approved, and many-to-one")
            for link in approved_links:
                if now() > deadline:
                    return BuildReport((), dict(sorted(excluded.items())), dict(sorted(reasons.items())), True)
                parent_columns = tuple(column for column in columns
                                       if column.id.rpartition(".")[0].casefold() == link.parent_relation.casefold()
                                       and column.group)
                for dimension in parent_columns:
                    child_id = f"{link.child_relation or relation.name}.{link.child_column}"
                    parent_id = f"{link.parent_relation}.{link.parent_column}"
                    join = (f" JOIN {_quoted(link.parent_relation)} ON "
                            f"{_identifier(relation, child_id)} = {_identifier(relation, parent_id)}")
                    dimension_sql = _identifier(relation, dimension.id)
                    joined = (f"SELECT {sql_measure}, {dimension_sql} FROM {table_sql}{join} "
                              f"GROUP BY {dimension_sql}")
                    schema_patterns.append((f"{operation}_over_link", operation, selected_id, selected_name,
                                            joined, dimension.id, dimension.name))
            if not relation.links:
                omit("over_link", "the confirmed relation has no approved link to enumerate")

    entity_keys = tuple(column for column in columns
                        if column.identity and column.group and not column.nullable and root_measure(column))
    numeric_measures = tuple(column for column in columns if root_measure(column) and "sum" in column.operations)
    if not entity_keys:
        omit("per_entity", "no approved non-null identity column is available for entity-grain calculations")
    for key_column in entity_keys:
        if now() > deadline:
            return BuildReport((), dict(sorted(excluded.items())), dict(sorted(reasons.items())), True)
        key_sql = _identifier(relation, key_column.id)
        count_entities = (f"SELECT COUNT(*) FROM (SELECT {key_sql} FROM {table_sql} "
                          f"GROUP BY {key_sql}) AS per_rows")
        schema_patterns.append(("entities_count", "rows", relation.table_id or relation.name,
                                relation.name, count_entities, key_column.id, key_column.name))
        for measure_column in numeric_measures:
            if now() > deadline:
                return BuildReport((), dict(sorted(excluded.items())), dict(sorted(reasons.items())), True)
            measure_sql = (" * ".join(_identifier(relation, part) for part in measure_column.product_columns)
                           if measure_column.product_columns else _identifier(relation, measure_column.id))
            for outer_operation, outer_name in (("average", "AVG"), ("smallest", "MIN"), ("largest", "MAX")):
                per_sum = (f"SELECT {outer_name}(per_value) FROM (SELECT {key_sql}, "
                           f"SUM({measure_sql}) AS per_value FROM {table_sql} GROUP BY {key_sql}) AS per_rows")
                schema_patterns.append((f"{outer_operation}_per_entity", outer_operation, measure_column.id,
                                        measure_column.name, per_sum, key_column.id, key_column.name))

    for pattern, operation, selected_id, selected_name, notation, dimension_id, dimension_name in schema_patterns:
        if now() > deadline or len(candidates) >= settings.max_examples_per_build:
            break
        if dimension_id:
            group_phrase = dimension_name
            form_key = pattern
        else:
            group_phrase = ""
            form_key = operation
        forms = sentence_forms.get(form_key, ())
        if not forms:
            omit(pattern, "no sentence forms are configured for this pattern")
            continue
        translation = sql_notation.translate(notation, relation, max_chars=settings.max_notation_chars)
        if not translation.accepted:
            omit(pattern, f"notation checker refused generated form: {translation.refusal.code}")
            continue
        tables, dependencies = _plan_dependencies(translation.plan, relation)
        dependency_set = set(dependencies)
        if selected_id in {column.id for column in columns}:
            dependency_set.add(selected_id)
        if dimension_id:
            dependency_set.add(dimension_id)
        dependencies = tuple(sorted(dependency_set))
        tables = tuple(sorted(set(tables) | {identifier.rpartition(".")[0] for identifier in dependencies
                                             if identifier.rpartition(".")[0]}))
        if dimension_id and dimension_id not in dependencies:
            omit(pattern, "translated PLAN did not retain the approved grouping")
            continue
        semantic_ids = tuple(dict.fromkeys((*dependencies, *(identifier for identifier in (selected_id, dimension_id)
                                                               if identifier))))
        semantic = tuple((identifier, meanings.get(identifier, "")) for identifier in semantic_ids)
        unit_values = tuple((identifier, units.get(identifier, "")) for identifier in semantic_ids)
        for template in forms:
            if now() > deadline or len(candidates) >= settings.max_examples_per_build:
                break
            try:
                question = template.format(measure=selected_name, table=relation.name, dimension=group_phrase,
                                           meaning=meanings.get(selected_id, ""), unit=units.get(selected_id, ""))
            except (KeyError, ValueError) as error:
                raise ValueError(f"invalid configured sentence form for {form_key}") from error
            key = (pattern, notation, question)
            if key in seen:
                continue
            seen.add(key)
            rights = tuple(sorted({resource for dependency in (*tables, *dependencies)
                                   for resource in needed_rights.get(dependency, ())}))
            candidates.append(Example(pattern, notation, question, tables, dependencies, semantic, unit_values, layer_version,
                                      rights, grain))
    timed_out = now() > deadline
    if timed_out:
        return BuildReport((), dict(sorted(excluded.items())), dict(sorted(reasons.items())), True)
    return BuildReport(tuple(candidates), dict(sorted(excluded.items())), dict(sorted(reasons.items())), False)


def retrieve_examples(
    question: str,
    examples: Sequence[Example],
    *,
    layer_version: str,
    principal_id: str,
    can_access_all: Callable[[str, Sequence[str]], bool],
    minimum: int,
    limit: int,
) -> tuple[Example, ...]:
    """Return nearest authorized examples, diversified by calculation and grain.

    The caller passes the live ACL adapter; each candidate is checked over every table and
    column dependency on every retrieval. Smaller schema context is the selected dependencies.
    """
    asked = _word_set(question)
    scored: list[tuple[int, int, Example]] = []
    for position, example in enumerate(examples):
        if example.layer_version != layer_version:
            continue
        resources = tuple(sorted(set((*example.tables, *example.columns, *example.needed_rights))))
        if not resources or not can_access_all(principal_id, resources):
            continue
        semantic_text = " ".join(f"{identifier} {meaning}" for identifier, meaning in example.meanings)
        unit_text = " ".join(f"{identifier} {unit}" for identifier, unit in example.units)
        words = _word_set(f"{example.question} {semantic_text} {unit_text}")
        overlap = len(asked & words)
        if overlap:
            scored.append((-overlap, position, example))
    scored.sort(key=lambda item: (item[0], item[1]))
    chosen: list[Example] = []
    patterns: set[str] = set()
    remaining = [example for _score, _position, example in scored]
    while remaining and len(chosen) < limit:
        available = [example for example in remaining if example.pattern not in patterns]
        if not available:
            break
        unused_grain = [example for example in available if example.grain not in {item.grain for item in chosen}]
        example = (unused_grain or available)[0]
        chosen.append(example)
        patterns.add(example.pattern)
        remaining.remove(example)
    return tuple(chosen) if len(chosen) >= minimum else ()


def can_read_example(rights: Any, principal_id: str, example: Example) -> bool:
    """Fail closed unless the live AuthAcl check permits every table and column dependency."""
    resources = tuple(sorted(set((*example.tables, *example.columns, *example.needed_rights))))
    if not resources:
        return False
    try:
        snapshot = rights.check(principal_id, resources)
    except Exception:
        return False
    return bool(getattr(snapshot, "allowed", False))
