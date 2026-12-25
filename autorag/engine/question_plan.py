"""run-form3: the question read by a model (or by meaning) as ONE plan in the fixed form of `catalogue`, and what the core does
with it before anything is calculated: the list the model may choose from, the form, the checks, the sentence for the click.

Nothing here calls a model, reads a database or calculates. The model never writes SQL, a number or any text the user sees.
`entries` is always `catalogue.listing` cut by the rights of the asking person, so a hidden name never reaches the model."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm


def offered(entries: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The entries a plan may name: personal columns and columns nothing may be done with are left out."""
    return [e for e in entries if e["role"] != gm.R_PERSONAL and (e["group"] or e["operations"] or e["waiting"])]


def list_text(entries: Sequence[Mapping[str, Any]]) -> str:
    lines = ["LIST (id | name | role | allowed operations | group | meaning)"]
    for e in offered(entries):
        lines.append(" | ".join((e["id"], e["name"], e["role"], " ".join((*e["operations"], *e["waiting"])),
                                 "group" if e["group"] else "-", e["meaning"])))
    return "\n".join(lines)


def schema(entries: Sequence[Mapping[str, Any]], limits: Mapping[str, int]) -> dict[str, Any]:
    """The form the reply is forced into. "none" is always allowed: a list of ids alone would force a choice.
    `limits`: year_first, year_last, most_filters, most_splits, most_unknown, value_length, top_most (settings)."""
    listed = offered(entries)
    groups = [e["id"] for e in listed if e["group"]]
    text = {"type": "string", "maxLength": limits["value_length"]}
    fields: dict[str, Any] = {
        "operation": {"type": "string", "enum": list(gm.OPERATIONS)},
        "column": {"type": "string", "enum": [e["id"] for e in listed] + [cg.NONE]},
        "filters": {"type": "array", "maxItems": limits["most_filters"] if groups else 0, "items": {
            "type": "object", "properties": {"column": {"type": "string", "enum": groups or [cg.NONE]}, "value": text},
            "required": ["column", "value"], "additionalProperties": False}},
        "split": {"type": "array", "maxItems": limits["most_splits"],
                  "items": {"type": "string", "enum": groups + [cg.YEAR, cg.MONTH]}},
        "year": {"type": "integer", "enum": [0, *range(limits["year_first"], limits["year_last"] + 1)]},
        "month": {"type": "integer", "enum": list(range(13))},
        "top": {"type": "integer", "minimum": 0, "maximum": limits["top_most"]},
        "words_not_understood": {"type": "array", "maxItems": limits["most_unknown"], "items": text},
        "sure": {"type": "string", "enum": ["yes", "no"]},
    }
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}
