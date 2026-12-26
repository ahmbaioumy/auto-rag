"""read8: how the model is asked for the whole-sentence form. Four switches in settings section `answer`:
read_order (parts: the model takes the sentence apart before it chooses), read_hints (what the code already knows stands
before the question and narrows the form), read_instructions (fixed field explanations and examples of another firm),
read_think (one short thought first). Pure: nothing here reads a database or calls a model. No check of a plan is changed."""
from __future__ import annotations

import copy
import itertools
import json
import re
from typing import Any, Mapping, Sequence

from autorag.engine import generated_measures as gm
from autorag.engine import language
from autorag.engine import plan_list
from autorag.engine import question_plan as qp

PARTS = ("thing counted", "figure", "value", "time", "broken down by", "order or number of rows", "comparison", "filler",
         "not understood")
_VALUE, _TIME, _UNKNOWN = "value", "time", "not understood"
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d\d(?!\d)")
_ORDER = ("parts", "operation", "column", "filters", "year", "month", "top", "per", "split", "bindings",
          "words_not_understood")


def _said(text: str, words: Sequence[str]) -> list[str]:
    return [w for w in words if re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", text, re.IGNORECASE)]


def hints(question: str, seen: Sequence[Mapping[str, Any]], values: Sequence[tuple[str, str]],
          words: Mapping[str, Any], restricted: Any) -> dict[str, Any]:
    """What code knows about the question. Only columns of this person's list that are not personal; `restricted(text)` is
    true for a hidden name."""
    usable = qp.listed(seen)
    open_columns = {e["id"] for e in usable if e["role"] != gm.R_PERSONAL}
    found: dict[str, list[str]] = {}
    for column, value in values:
        if column in open_columns and not restricted(f"{column} {value}"):
            found.setdefault(value, [])
            if column not in found[value]:
                found[value].append(column)
    lang = language.load()
    years = sorted({int(y) for y in _YEAR.findall(question)})
    months = [n for n, name in enumerate(lang.months, 1) if _said(question, [name])]
    rest = _YEAR.sub(" ", question)
    number = None
    if _said(rest, words["rank"]) or rest.strip().casefold().startswith("which"):
        digits = re.findall(r"(?<![\w.,-])\d{1,3}(?![\w.,-])", rest)
        spelled = [int(n) for n, group in words["numbers"].items() if _said(rest, group)]
        number = int(digits[0]) if digits else spelled[0] if spelled else None
    # a said word that is also a word of the list's names ("price") or, with a period, the verb of a date column
    # ("shipped in 2005") may be no value at all: offered, never forced
    named = {s for e in usable for name, _ in plan_list.every_name(e) for s in plan_list.stems(name)}
    dates = {s for e in seen if e["role"] == gm.R_DATE for s in plan_list.stems(" ".join(gm.words_of(e["id"].split(".")[-1])))}
    soft = {v: c for v, c in found.items()
            if set(plan_list.stems(v)) <= named or ((years or months) and set(plan_list.stems(v)) & dates)}
    found = {v: c for v, c in found.items() if v not in soft}
    tables = [(plan_list.found(question, e["name"]), e["id"]) for e in usable if e["kind"] == gm.TABLE]
    operations = {op: said for op, group in words["operations"].items() if (said := _said(question, group))}
    units = "|".join(re.escape(w) for w in words["roles"].get("quantity", ()))
    how_many = bool(re.search(r"(?<![\w-])how\s+many(?![\w-])", question, re.IGNORECASE)
                    and not (units and re.search(rf"how\s+many\s+(?:{units})(?![\w-])", question, re.IGNORECASE)))
    return {"values": found, "soft": soft, "years": years, "months": months, "top": number,
            "tables": [(said, identifier) for said, identifier in tables if said], "operations": operations,
            "how_many": how_many}


def said(known: Mapping[str, Any]) -> str:
    """The block that stands right before the question."""
    lines = []
    if known["values"]:
        lines.append("FOUND IN THE DATA: " + "; ".join(f'"{v}" = {" or ".join(c)}' for v, c in known["values"].items()))
    if known.get("soft"):
        lines.append("MAYBE ONLY AN ORDINARY WORD: " + "; ".join(
            f'"{v}" = {" or ".join(c)}' for v, c in known["soft"].items()))
    if known["years"] or known["months"]:
        lines.append(f"PERIOD FOUND: year {known['years'] or 0} month {known['months'] or 0}")
    if known["top"] is not None:
        lines.append(f"NUMBER OF ROWS FOUND: {known['top']}")
    if known["tables"]:
        lines.append("TABLE NAMES MET: " + "; ".join(f'"{s}" = {i}' for s, i in known["tables"]))
    words = [f'"{w}" = {op}' for op, group in known["operations"].items() for w in group if not (known["how_many"] and op == gm.ROWS)]
    if known["how_many"]:
        words.insert(0, '"how many" = rows or different')
    if words:
        lines.append("OPERATION WORDS MET: " + "; ".join(words))
    return "\n".join(lines)


def narrowed(schema: Mapping[str, Any], known: Mapping[str, Any], most_filters: int) -> dict[str, Any]:
    """The same form with what is known written into it. A narrowing that would leave no table to choose is not made."""
    out = copy.deepcopy(dict(schema))
    branches = out["anyOf"]
    real = [b for b in branches if b["properties"]["column"]["enum"] != ["none"]]
    nothing = [b for b in branches if b["properties"]["column"]["enum"] == ["none"]]
    if known["how_many"]:
        kept = []
        for branch in real:
            operations = [o for o in branch["properties"]["operation"]["enum"] if o in (gm.ROWS, gm.DIFFERENT)]
            if operations:
                branch["properties"]["operation"]["enum"] = operations
                kept.append(branch)
        if kept:
            real = kept
            for branch in nothing:
                branch["properties"]["operation"]["enum"] = [gm.ROWS, gm.DIFFERENT]
    if known["values"] and len(known["values"]) <= most_filters:
        kept = []
        for branch in real:
            filters = branch["properties"]["filters"]
            groups = filters["items"]["properties"]["column"]["enum"] if filters.get("maxItems") else []
            choices = [[{"column": c, "value": value} for c in columns if c in groups]
                       for value, columns in known["values"].items()]
            if all(choices):
                every = [list(pick) for pick in itertools.islice(itertools.product(*choices), 12)]
                every = [pick for pick in every if len({f["column"] for f in pick}) == len(pick)]
                if every:
                    branch["properties"]["filters"] = {"enum": every}
                    kept.append(branch)
        if kept:
            real = kept
    for key, found in (("year", known["years"]), ("month", known["months"])):
        if len(found) <= 1:
            for branch in (*real, *nothing):
                branch["properties"][key] = {"type": "integer", "enum": [found[0] if found else 0]}
    out["anyOf"] = [*real, *nothing]
    return out


def value_lists(seen: Sequence[Mapping[str, Any]], members: Sequence[tuple[str, str]], most: int,
                restricted: Any) -> dict[str, list[str]]:
    """Columns that hold only a few different values, with these values as the data writes them. Only columns of this
    person's list that are not personal; a hidden name never appears."""
    open_columns = {e["id"] for e in qp.listed(seen) if e["group"] and e["role"] != gm.R_PERSONAL}
    held: dict[str, dict[str, None]] = {}
    for column, value in members:
        if column in open_columns:
            held.setdefault(column, {})[value] = None
    return {c: list(v) for c, v in held.items()
            if len(v) <= most and not any(restricted(f"{c} {value}") for value in v)}


def lists_said(lists: Mapping[str, Sequence[str]]) -> str:
    if not lists:
        return ""
    return "\n".join(["Columns with few values, with every value they hold (a filter on them uses exactly one of these):",
                      *(f"{c}: {' | '.join(v)}" for c, v in lists.items())])


def only_listed(schema: Mapping[str, Any], lists: Mapping[str, Sequence[str]]) -> dict[str, Any]:
    """A filter on such a column can only be written with a value the column holds."""
    out = copy.deepcopy(dict(schema))
    for branch in out["anyOf"]:
        filters = branch["properties"]["filters"]
        if not filters.get("maxItems"):
            continue
        item = filters["items"]
        columns = item["properties"]["column"]["enum"]
        few = [c for c in columns if c in lists]
        if not few:
            continue
        choices = [{**item, "properties": {"column": {"type": "string", "enum": [c]},
                                           "value": {"type": "string", "enum": list(lists[c])}}} for c in few]
        others = [c for c in columns if c not in lists]
        if others:
            choices.append({**item, "properties": {**item["properties"], "column": {"type": "string", "enum": others}}})
        filters["items"] = {"anyOf": choices}
    return out


def in_parts(schema: Mapping[str, Any], length: int, parts: bool = True) -> dict[str, Any]:
    """The fields in a fixed order, all of them written; with `parts` the form starts with the sentence taken apart."""
    out = copy.deepcopy(dict(schema))
    part = {"type": "object", "properties": {"phrase": {"type": "string", "maxLength": length},
                                             "job": {"type": "string", "enum": list(PARTS)}},
            "required": ["phrase", "job"], "additionalProperties": False}
    for branch in out["anyOf"]:
        fields = {**({"parts": {"type": "array", "maxItems": 14, "items": part}} if parts else {}), **branch["properties"]}
        ordered = [*(k for k in _ORDER if k in fields), *(k for k in fields if k not in _ORDER)]
        branch["properties"] = {k: fields[k] for k in ordered}
        branch["required"] = ordered
    if parts:
        out["required"] = ["parts", *out.get("required", ())]
    return out


def merged(form: Mapping[str, Any]) -> dict[str, Any]:
    """What the parts call not understood counts like the words the form lists as not understood."""
    if form.get("filters"):  # the same filter written twice is one filter
        form = {**form, "filters": [f for i, f in enumerate(form["filters"]) if f not in form["filters"][:i]]}
    unknown = [p.get("phrase", "") for p in form.get("parts", ()) or () if p.get("job") == _UNKNOWN]
    if not unknown:
        return dict(form)
    return {**form, "words_not_understood": list(dict.fromkeys([*form.get("words_not_understood", ()), *unknown]))}


def parts_against(form: Mapping[str, Any]) -> list[str]:
    """A value or a time the model itself named must be in the plan."""
    jobs = {p.get("job") for p in form.get("parts", ()) or ()}
    out = []
    if _VALUE in jobs and not form.get("filters"):
        out.append("value not filtered")
    if _TIME in jobs and not (form.get("year") or form.get("month")):
        out.append("time not set")
    return out


def fixed_examples(text: str, parts: bool) -> str:
    """The examples file: one JSON object {question, plan} per line; the plan is written in the order the form asks for."""
    lines = ["Examples (another firm; ids are examples only, use the ids of the list):"]
    for line in text.splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        plan = {k: item["plan"][k] for k in _ORDER if k in item["plan"] and (parts or k != "parts")}
        lines.append(f"QUESTION: {item['question']}\nPLAN: {json.dumps(plan, ensure_ascii=False, separators=(',', ':'))}")
    return "\n".join(lines)
