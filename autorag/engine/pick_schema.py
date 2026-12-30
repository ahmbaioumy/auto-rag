"""Small, rights-filtered choice schemas for deterministic calculation planning."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping, Sequence

from autorag.engine import generated_measures as gm

NOT_CLEAR = "not_clear"
NOT_IN_DATA = "not_in_data"
CHOICE_SENTINELS = (NOT_CLEAR, NOT_IN_DATA)
TEMPLATES = (
    "total", "count_of_lines", "count_of_things", "average_per_line", "average_per_thing",
    "share", "ratio_of_sums", "smallest", "largest", "ranking", "per_period",
    "compare_two_periods", "threshold_per_thing", "none_of_another_table", "at_least_one_of_another_table",
    "one_stored_value_of_one_thing", "difference_of_two_dates", "compare_two_dates", "distinct_over_several_tables",
)
AVAILABLE_TEMPLATES = frozenset({"total", "count_of_lines", "count_of_things", "average_per_line",
                                "smallest", "largest", "ranking", "per_period", "compare_two_periods"})


def _enum(values: Sequence[str]) -> dict[str, Any]:
    return {"type": "string", "enum": [*dict.fromkeys(values), *CHOICE_SENTINELS]}


def _visible_entries(layer: Any, table_ids: Sequence[str] | None) -> list[Mapping[str, Any]]:
    allowed = set(table_ids) if table_ids is not None else None
    known_tables = set(layer.tables)
    if allowed is not None and not allowed <= known_tables:
        raise ValueError("table selection is outside this person's visible layer")
    return [entry for entry in layer.entries if entry["table"] in known_tables
            and (allowed is None or entry["table"] in allowed)]


def make_schema(layer: Any, question: str, today: str, *, count_tokens: Callable[[str], int],
                token_budget: int, table_ids: Sequence[str] | None = None) -> dict[str, Any]:
    """Build stage one (tables) or stage two (details). `layer` must already be rights-filtered."""
    if not isinstance(today, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", today):
        raise ValueError("today must be an ISO calendar date")
    entries = _visible_entries(layer, table_ids)
    tables = sorted({entry["table"] for entry in entries})
    if table_ids is None:
        payload = {"stage": "tables", "today": today, "tables": _enum(tables)}
    else:
        columns = [entry for entry in entries if entry.get("kind") == gm.COLUMN]
        measures = [entry for entry in entries if entry.get("kind") in (gm.COLUMN, gm.PRODUCT)]
        ids = lambda items: [str(entry["id"]) for entry in items]
        filter_ids = [str(entry["id"]) for entry in columns]
        group_ids = [str(entry["id"]) for entry in columns if entry.get("group")]
        date_ids = [str(entry["id"]) for entry in columns
                    if layer.raw[str(entry["id"])].role == gm.R_DATE]
        values = {identifier: layer.stored(identifier) for identifier in filter_ids}
        properties: dict[str, Any] = {
            "thing_counted": _enum([*tables, *ids(columns)]), "population": _enum(tables),
            "measure": _enum(ids(measures)), "date_role": _enum(date_ids),
            "period_kind": _enum(["all", "year", "month", "relative_days"]),
            "period_value": {"type": "string"},
            "filters": {"type": "array", "items": {"type": "object", "properties": {
                "column": _enum(filter_ids), "comparison": _enum(["=", "!=", "<", "<=", ">", ">="]),
                "value": {"type": "string"}, "question_words": {"type": "string"}},
                "required": ["column", "comparison", "value", "question_words"], "additionalProperties": False}},
            "grouping": _enum(group_ids), "order": _enum(["ascending", "descending"]),
            "limit": {"type": "integer"}, "template": _enum(sorted(AVAILABLE_TEMPLATES)),
            "second_period_kind": _enum(["year", "month"]), "second_period_value": {"type": "string"},
        }
        visible = {str(entry["id"]): {"name": str(entry.get("name", entry["id"])),
                   "unit": str(entry.get("unit", "")), "meaning": str(entry.get("meaning", ""))[:120]}
                   for entry in entries if entry.get("kind") in (gm.COLUMN, gm.PRODUCT)}
        payload = {"stage": "details", "today": today, "question": question, "visible": visible,
                   "not_available": [name for name in TEMPLATES if name not in AVAILABLE_TEMPLATES],
                   "stored_values": values, "schema": {"type": "object", "properties": properties,
                       "required": list(properties), "additionalProperties": False}}
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if count_tokens(encoded) > token_budget:
        payload["over_budget"] = True
    return payload


def question_words(question: str, accounted: Sequence[str]) -> list[str]:
    """Return question tokens not covered by the selected evidence phrases."""
    tokens = re.findall(r"[^\W_]+|[^\w\s]", question.casefold(), re.UNICODE)
    covered = {part.casefold() for phrase in accounted for part in re.findall(r"[^\W_]+|[^\w\s]", phrase,
                                                                               re.UNICODE)}
    return [token for token in tokens if token not in covered]
