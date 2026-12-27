"""run-form3: the question read by a model (or by meaning) as ONE plan in the fixed form of `catalogue`, and what the core does
with it before anything is calculated: the list the model may choose from, the form, the checks, the sentence for the click.

Nothing here calls a model, reads a database or calculates. The model never writes SQL, a number or any text the user sees.
`entries` is always `catalogue.listing` cut by the rights of the asking person, so a hidden name never reaches the model."""
from __future__ import annotations

import datetime as _dt
import re
from typing import Any, Mapping, Sequence

from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import language
from autorag.engine.config import ConfigService, get_message


def listed(entries: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The entries a plan may name: personal columns and columns nothing may be done with are left out. A personal column
    that groups is one the admin OPENED (an unopened one is no group), so it is named like any other."""
    return [e for e in entries if (e["role"] != gm.R_PERSONAL or e["group"] is True) and (e["group"] or e["operations"] or e["waiting"])]


def list_text(entries: Sequence[Mapping[str, Any]]) -> str:
    lines = ["LIST (id | name | role | allowed operations | group | meaning)"]
    for e in listed(entries):
        lines.append(" | ".join((e["id"], e["name"], e["role"], " ".join((*e["operations"], *e["waiting"])),
                                 "group" if e["group"] else "-", e["meaning"])))
    return "\n".join(lines)


def schema(entries: Sequence[Mapping[str, Any]], limits: Mapping[str, int]) -> dict[str, Any]:
    """The form the reply is forced into. "none" is always allowed: a list of ids alone would force a choice.
    `limits`: year_first, year_last, most_filters, most_splits, most_unknown, value_length, top_most (settings)."""
    usable = listed(entries)
    groups = [e["id"] for e in usable if e["group"]]
    text = {"type": "string", "maxLength": limits["value_length"]}
    fields: dict[str, Any] = {
        "operation": {"type": "string", "enum": list(gm.OPERATIONS)},
        "column": {"type": "string", "enum": [e["id"] for e in usable] + [cg.NONE]},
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


# ----- what the core does with a plan before anything is calculated (no model, no database) -----

_WORDS_KEY = ("answer", "question_plan_words")
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d\d(?!\d)")


def words_of_the_app(service: ConfigService | None = None) -> Mapping[str, Any]:
    """The editable word lists: `operations` (words per operation), `split`, `rank`, `time`."""
    return (service or ConfigService()).engine_setting(*_WORDS_KEY)


def _months_named(question: str) -> list[int]:
    lang = language.load()
    text = question.casefold()
    return [number for number, name in enumerate(lang.months, 1)
            if re.search(rf"(?<![\w-]){name}(?![\w-])", text)]


def _forms(name: str) -> list[str]:
    """A name as written, its parts and the simple singular and plural of each."""
    plain = " ".join(gm.words_of(name.split(".")[-1]))
    found = [name, plain, *plain.split()]
    return [f for word in found for f in (word, word + "s", word.removesuffix("s"), word.removesuffix("y") + "ies") if len(f) > 1]


def _by_id(entries: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    return {e["id"]: e for e in entries}


def _named(form: Mapping[str, Any]) -> list[str]:
    return [i for i in (form["column"], *(f["column"] for f in form["filters"]), *form["split"], form.get("date", ""))
            if i not in (cg.NONE, cg.YEAR, cg.MONTH)]


TWO_QUESTIONS = "?"  # stands for "two questions in one": no reading


def unused(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
           words: Mapping[str, Any], explained: Sequence[str] = ()) -> tuple[str, ...]:
    """The words (and numbers) of the question that no part of the plan accounts for. THE one word rule of the app
    (`language.unused_words`); what the model says it used or did not understand plays no part."""
    known = _by_id(entries)
    names: list[str] = []
    for identifier in _named(form):
        entry = known.get(identifier)
        if entry is None:
            continue
        table = known.get(entry["table"], {})
        for text in (entry["name"], entry["table"], table.get("name", ""), *identifier.split(".", 1)[-1].split("*")):
            names += _forms(text) if text else []
    names += [f["value"] for f in form["filters"] if f["value"].casefold() in question.casefold()]
    names += words["operations"].get(form["operation"], [])
    if form["split"]:
        names += words["split"]
    if form["top"]:
        names += [*words["rank"], str(form["top"]), *words["numbers"].get(str(form["top"]), [])]
    if set(form["split"]) & {cg.YEAR, cg.MONTH}:
        names += words["time"]
    if form["year"] and str(form["year"]) in question:
        names += [str(form["year"]), *words["time"]]
    if form["month"] and form["month"] in _months_named(question):
        names.append(language.load().months[form["month"] - 1])
    from autorag.engine import plan_rules  # it imports this module

    names += plan_rules.learnt_verbs(question, form, entries)
    names += _data_words(entries, words)
    names += _row_words(question, form, entries, words)
    # "in the rental database" says where the data is, it is no condition: only words naming a table may stand in between
    tables = {f.casefold() for e in entries for f in _forms(e["table"])}
    holders = "|".join(re.escape(w) for w in words.get("containers", ()))
    if holders:
        for found in re.finditer(rf"\b(?:in|of) (?:the|our|this|my) ((?:\w+ )*?)(?:{holders})\b", question, re.IGNORECASE):
            if set(found[1].casefold().split()) <= tables:
                names.append(found[0])
    # THE word rule of the app: names only as they stand letter for letter; what is understood by meaning or harmless never
    # explains a condition word (`answer.condition_words`)
    rest = language.unused_words(question, used=language.phrase_spans(question, names, []),
                                 meant=[*explained, *words.get("harmless", ())])
    two = (TWO_QUESTIONS,) if rest.two else ()
    return tuple(dict.fromkeys((*two, *rest.words, *rest.numbers, *rest.signs)))


def _data_words(entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any]) -> list[str]:
    """The phrases that only say that something stands in the data. None whose word is also a name of the layer or a stored
    value the question says. What stands beside them ("not", a place, "yesterday") still has to be explained on its own."""
    from autorag.engine import plan_list  # it imports this module

    held = [n for e in entries for n, _ in plan_list.every_name(e)]
    held += [t for e in entries for t in (*e.get("said_values", ()), " ".join(gm.words_of(e.get("table", ""))))]
    taken = {s for text in held for s in plan_list.stems(text)}
    plain = set(language.load().filler_words)
    return [p for p in words.get("location_words", ())
            if not set(plan_list.stems(" ".join(w for w in p.split() if w not in plain))) & taken]


def _row_words(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
               words: Mapping[str, Any]) -> list[str]:
    """"order detail lines", "sales rows": a row word after the name of a table of the plan means its records. A table
    that is itself called so comes first; where a table has records below it, "lines" or "items" may mean those."""
    from autorag.engine import plan_list  # it imports this module

    tables = {e["table"]: e for e in entries if e.get("kind") == gm.TABLE}
    called = [plan_list.stems(e["name"]) for e in tables.values()]
    known = _by_id(entries)
    out: list[str] = []
    for table in {known[i]["table"] for i in _named(form) if i in known} & set(tables):
        below = any(table in e.get("many", {}) for e in tables.values())
        row_words = (*words.get("row_words", ()), *(() if below else words.get("part_row_words", ())))
        for name in (tables[table]["name"], " ".join(gm.words_of(table))):
            said = plan_list.found(question, name)
            out += [f"{said} {word}" for word in row_words if said and plan_list.stems(f"{said} {word}") not in called]
    return out


def checks(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
           words: Mapping[str, Any]) -> list[str]:
    """What speaks against a plan, from the question and the plan alone. Empty: nothing was found (not: the plan is right)."""
    found = []
    text = question.casefold()

    def said(group: Sequence[str]) -> bool:
        return any(re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", text) for w in group)

    if unused(question, form, entries, words):
        found.append("unused")
    known = _by_id(entries)
    # a word that is part of the column's or table's name ("Total") names no operation
    own = [f.casefold() for i in _named(form) if i in known for f in _forms(known[i]["name"])]
    rest = language.blank(text, language.phrase_spans(text, own, []))
    asked = [op for op, group in words["operations"].items()
             if any(re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", rest) for w in group)]
    if asked and form["operation"] not in asked:
        found.append("operation")
    years = [int(y) for y in _YEAR.findall(question)]
    months = _months_named(question)
    if (years[0] if years else 0) != form["year"] or (months[0] if months else 0) != form["month"]:
        found.append("period")
    if any(not re.search(rf"(?<![\w-]){re.escape(f['value'].casefold())}(?![\w-])", text)
           for f in form["filters"]):
        found.append("value")
    selected_date = known.get(form.get("date", ""))
    counted = known.get(form["column"])
    if form.get("date") and (selected_date is None or counted is None or selected_date["role"] != gm.R_DATE
                              or selected_date["table"] not in (counted["table"], *counted.get("parents", ()))):
        found.append("date")
    groups = set(form["split"]) - {cg.YEAR, cg.MONTH}
    asks_groups = said((*words["split"], *words["rank"], *words.get("rank_by_group", ()), *words.get("group_cues", ())))
    if said(words["split"]) and not form["split"] or groups and not form.get("per") and not asks_groups:
        found.append("split")  # groups nobody asked for: a part of the figure would stand for the figure
    if said(words["rank"]) and not form["top"] and form["operation"] not in (gm.OP_MIN, gm.OP_MAX):
        found.append("top")
    if form["column"] != cg.NONE and form["column"] not in _by_id(entries):
        found.append("column")
    return found


def piece_price(column: str, ids: Sequence[str]) -> bool:
    """A price that is multiplied by a quantity: it is the price of one piece and is said so."""
    return any(i.startswith(f"{column}*") for i in ids)


def plan_words(form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> str:
    """The plan in words, written by code: every part of the plan is in it. Never the model's text: names are the catalogue's
    (the administrator's words first), values are those the calculation would use."""
    known = _by_id(entries)

    def name(identifier: str) -> str:
        if identifier in (cg.YEAR, cg.MONTH):
            return get_message(f"PLAN-SAY-{identifier.upper()}")
        entry = known.get(identifier)
        if entry is None:
            return identifier
        if entry["kind"] == gm.TABLE:
            return entry["name"]
        table = known.get(entry["table"], {}).get("name", entry["table"])
        said = get_message("PLAN-SAY-OF", column=entry["name"], table=table)
        return get_message("PLAN-SAY-LESS", figure=said, discount=entry["less"]) if entry.get("less") else said

    operation = form["operation"].upper()
    said = name(form["column"])
    if piece_price(form["column"], [e["id"] for e in entries]):
        said = get_message("PLAN-SAY-PIECE", column=said)
    parts = [get_message(f"PLAN-SAY-{operation}", name=said)]
    if form.get("counts"):  # one of the two readings of a count over several rows per thing
        parts = [get_message(f"PLAN-SAY-{form['counts'].upper()}", thing=name(form["of"]), rows=name(form["column"]))]
    entry = known.get(form["column"], {})
    table = entry.get("table", "")
    if form.get("per"):  # two steps, said as two steps
        parts.append(get_message("PLAN-SAY-STEPS", thing=known.get(form["per"], {}).get("name", form["per"])))
    elif form["operation"] in (gm.OP_AVG, gm.OP_MIN, gm.OP_MAX) and entry.get("kind") != gm.TABLE \
            and entry.get("role") != gm.R_DATE:  # the grain: one value per record, never per whole order or invoice
        parts.append(get_message("PLAN-SAY-PER-LINE", table=known.get(table, {}).get("name", table)))
    parts += [get_message("PLAN-SAY-FILTER", column=name(f["column"]), value=f["value"]) for f in form["filters"]]
    parts += [get_message("PLAN-SAY-SPLIT", column=name(s)) for s in form["split"]]
    if form["month"]:
        month = language.load().months[form["month"] - 1].capitalize()
        parts.append(get_message("PLAN-SAY-IN-MONTH", month=month, year=form["year"]))
    elif form["year"]:
        parts.append(get_message("PLAN-SAY-IN-YEAR", year=form["year"]))
    else:
        parts.append(get_message("PLAN-SAY-ALL-DATES"))
    selected_date = known.get(form.get("date", ""), {})
    dated = selected_date.get("id", "").rsplit(".", 1)[-1] if selected_date else entry.get("date", "")
    if dated:  # the core counts rows up to today only, by this one date column
        if form.get("date") or len([e for e in entries if e["table"] == table and e["role"] == gm.R_DATE]) > 1:
            parts.append(get_message("PLAN-SAY-DATE-BY", column=selected_date.get("name", dated)))
        if not form["year"] or form["year"] >= _dt.date.today().year:
            parts.append(get_message("PLAN-SAY-UP-TO-TODAY"))
    if form["top"]:
        parts.append(get_message("PLAN-SAY-TOP", top=form["top"]))
    return ", ".join(parts)


def sentence(form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]], unused: Sequence[str] = ()) -> str:  # noqa: F811
    """The question for the click."""
    said = get_message("PLAN-SAY-READ", plan=plan_words(form, entries))
    if unused:
        said = f"{said} {get_message('PLAN-SAY-UNUSED', words=', '.join(unused))}"
    return said


def choices(question: str, ranked: Sequence[str], entries: Sequence[Mapping[str, Any]],
            words: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Plans written by code, for the columns that match the question best by meaning (`ranked`, best first): the second and
    third suggestion, and the only ones when no model runs. Operation, period, split and top come from the question's words;
    no filter is guessed (a value nothing accounts for then holds the plan back, see `unused`)."""
    known = _by_id(entries)
    text = question.casefold()

    def said(group: Sequence[str]) -> bool:
        return any(re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", text) for w in group)

    asked = next((op for op, group in words["operations"].items() if said(group)), "")
    years = [int(y) for y in _YEAR.findall(question)]
    months = _months_named(question)
    groups = [known[i] for i in ranked if i in known and known[i]["group"]]
    groups += [e for e in listed(entries) if e["group"] and e not in groups]
    split: list[str] = []
    if said(words["split"]) or said(words["rank"]):
        split = [next((g["id"] for g in groups if said([f.casefold() for f in _forms(g["name"])])), "")]
        split = [s for s in split if s]
        split += [unit for unit in (cg.YEAR, cg.MONTH) if re.search(rf"(?<![\w-]){unit}(?![\w-])", text)]
    top = 0
    if split and said(words["rank"]):
        top = next((int(n) for n, group in words["numbers"].items() if said([n, *group])), 1)
    out: list[dict[str, Any]] = []
    for identifier in ranked:
        entry = known.get(identifier)
        if entry is None or entry["role"] == gm.R_PERSONAL:
            continue
        allowed = (*entry["operations"], *entry["waiting"])
        operation = asked if asked in allowed else (gm.ROWS if gm.ROWS in allowed else (gm.OP_SUM if gm.OP_SUM in allowed else ""))
        if asked == gm.ROWS and operation != gm.ROWS:
            entry = known.get(entry["table"], entry)
            identifier, operation = entry["id"], gm.ROWS if gm.ROWS in entry["operations"] else ""
        form = {"operation": operation, "column": identifier, "filters": [], "split": [s for s in split if s != identifier],
                "year": years[0] if years else 0, "month": months[0] if months and years else 0, "top": top,
                "words_not_understood": [], "sure": "no"}
        if operation and form not in out:
            out.append(form)
    return out
