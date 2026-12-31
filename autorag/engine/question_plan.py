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
from autorag.engine import wording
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
        for text in (entry["name"], entry["table"], table.get("name", ""), *identifier.rsplit(".", 1)[-1].split("*")):
            names += _forms(text) if text else []
    names += [f["value"] for f in form["filters"] if f["value"].casefold() in question.casefold()]
    names += [w for f in form["filters"] for w in f.get("said", ())]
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
           for f in form["filters"] if not f.get("said")):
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
    (the administrator's words first), values are those the calculation would use. It is what a button SENDS; what a person
    reads comes from `effective` (the plan after the calculation's own changes)."""
    return _reading(form, entries, form["operation"], None, False)


def _reading(form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]], done: str,
             used: tuple[str, str] | None, edge: bool, daily: bool = False, listed_in: list[str] | None = None) -> str:
    """The parts of a plan as a list. `done`: the operation that is calculated; `used`: the (table, column) of the date it
    reads, None = the usual one; `edge`: the first or last day of a date column, days after today included."""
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

    operation = done.upper()
    said = name(form["column"])
    if piece_price(form["column"], [e["id"] for e in entries]):
        said = get_message("PLAN-SAY-PIECE", column=said)
    parts = [get_message(f"PLAN-SAY-{operation}", name=said)]
    if form.get("counts"):  # one of the two readings of a count over several rows per thing
        parts = [get_message(f"PLAN-SAY-{form['counts'].upper()}", thing=name(form["of"]), rows=name(form["column"]))]
    entry = known.get(form["column"], {})
    table = entry.get("table", "")
    if daily:
        parts.append(get_message("PLAN-SAY-DAILY-TOTALS"))
    elif form.get("per"):  # two steps, said as two steps
        thing = name(form["per"])
        if form.get("things"):
            figure = parts[0]
            parts = [get_message("PLAN-SAY-THINGS", thing=thing, rows=name(form["column"]))]
            if form.get("having"):
                op, value = form["having"]
                parts.append(get_message("PLAN-SAY-HAVING", figure=figure, condition=f"{cg.COMPARISONS[op]} {value}"))
        else:
            step = "PLAN-SAY-STEPS-COUNT" if entry.get("kind") == gm.TABLE else "PLAN-SAY-STEPS"
            parts.append(get_message(step, thing=thing))
    elif form["operation"] in (gm.OP_AVG, gm.OP_MIN, gm.OP_MAX) and entry.get("kind") != gm.TABLE \
            and entry.get("role") != gm.R_DATE:  # the grain: one value per record, never per whole order or invoice
        parts.append(get_message("PLAN-SAY-PER-LINE", table=known.get(table, {}).get("name", table)))
    parts += [get_message("PLAN-SAY-FILTER", column=name(f["column"]), value=cg.shown(f["value"], f.get("op", "=")))
              for f in form["filters"]]
    parts += [get_message("PLAN-SAY-SPLIT", column=name(s)) for s in form["split"]]
    if form.get("from"):
        first, last = str(form["from"]), str(form.get("to", ""))
        parts.append(get_message("PLAN-SAY-FROM-TO", first=first, last=last) if first != last
                     else get_message("PLAN-SAY-ON-DAY", day=first))
    elif form["month"]:
        month = language.load().months[form["month"] - 1].capitalize()
        parts.append(get_message("PLAN-SAY-IN-MONTH", month=month, year=form["year"]))
    elif form["year"]:
        parts.append(get_message("PLAN-SAY-IN-YEAR", year=form["year"]))
    else:
        parts.append(get_message("PLAN-SAY-ALL-DATES"))
    selected_date = known.get(form.get("date", ""), {})
    at = used[0] if used else table
    dated = used[1] if used else selected_date.get("id", "").rsplit(".", 1)[-1] if selected_date else entry.get("date", "")
    if dated:
        if form.get("date") or edge or len([e for e in entries if e["table"] == table and e["role"] == gm.R_DATE]) > 1:
            said_date = known.get(f"{at}.{dated}") if used else selected_date
            parts.append(get_message("PLAN-SAY-DATE-BY", column=(said_date or {}).get("name", dated)))
        if _up_to_today(form, edge) and not form.get("from"):
            parts.append(get_message("PLAN-SAY-UP-TO-TODAY"))
    if form["top"]:
        parts.append(get_message("PLAN-SAY-BOTTOM" if form.get("low") else "PLAN-SAY-TOP", top=form["top"]))
    if listed_in is not None:
        listed_in.extend(parts)
    return ", ".join(parts)


def plain_words(form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> str:
    """The first line a person reads ("Units of shipment in March 2025"): made from the same parts as `plan_words`, so no
    condition, group, period or "only the largest" can be missing. Left away are only the way of saying the figure and the
    date column where the list has no other one. "" = not sure: then the full text stays."""
    if form["operation"] == gm.SHARE or any(form.get(k) for k in ("per", "things", "counts", "having", "of")):
        return ""
    known = _by_id(entries)
    entry = known.get(form["column"])
    if entry is None:
        return ""
    named = [form["column"], *(f["column"] for f in form["filters"]), *form["split"]]
    table_name = lambda e: e["name"] if e["kind"] == gm.TABLE else known.get(e["table"], {}).get("name", e["table"])
    said_as = [(e["kind"], table_name(e), e["name"]) for e in entries]
    for identifier in named:  # two things with one name: the short line could not tell them apart
        e = known.get(identifier)
        if e is not None and said_as.count((e["kind"], table_name(e), e["name"])) > 1:
            return ""
    parts: list[str] = []
    _reading(form, entries, form["operation"], None, False, listed_in=parts)
    operation = form["operation"].upper()
    before, _mark, after = get_message(f"PLAN-SAY-{operation}", name="\x00").partition("\x00")
    name, rest = parts[0][len(before):len(parts[0]) - len(after)], parts[1:]
    head = get_message(f"CONFIRM-PLAIN-{operation}", name=name)
    table = entry["table"]
    per_line = get_message("PLAN-SAY-PER-LINE", table=known.get(table, {}).get("name", table))
    if per_line in rest:
        rest.remove(per_line)
        head = get_message("CONFIRM-PLAIN-PER", figure=head, table=known.get(table, {}).get("name", table))
    dates = [e for e in entries if e["table"] == table and e["role"] == gm.R_DATE]
    chosen = known.get(form.get("date", ""))
    if len(dates) == 1 and (chosen is None or chosen["id"] == dates[0]["id"]):
        dated_by = get_message("PLAN-SAY-DATE-BY", column="\x00").partition("\x00")[0]
        rest = [part for part in rest if not part.startswith(dated_by)]
    line = f"{head} {rest[0]}" if len(rest) == 1 else ", ".join([head, *rest])
    return line[:1].upper() + line[1:]


# ----- the two lines a person reads; `plan_words` above stays the plan's identity (what a button sends) -----


def _up_to_today(form: Mapping[str, Any], edge: bool) -> bool:
    """The core counts rows up to today only; the first or last day of a date column is the one exception."""
    return not edge and (not form["year"] or form["year"] >= _dt.date.today().year)


def effective(form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) \
        -> tuple[str, tuple[str, str] | None, bool, Any]:
    """The one place where a sentence learns what is calculated: (operation, date (table, column), edge, prepared), after
    every change the calculation makes to the plan. prepared None = entries without a catalogue; raises `cg.Refused`."""
    operation = form["operation"]
    catalogue = getattr(entries, "catalogue", None)
    if catalogue is None:
        entry = _by_id(entries).get(form["column"], {})
        return operation, None, entry.get("role") == gm.R_DATE and operation in (gm.OP_MIN, gm.OP_MAX), None
    prepared = cg.prepare(catalogue, cg.read_plan(form))
    if operation == gm.OP_SUM and getattr(prepared, "operation", "") == gm.OP_LAST:  # a state is never added over days
        operation = gm.OP_LAST
    return operation, cg.date_read(catalogue, prepared), bool(getattr(prepared, "edge", False)), prepared


def bare_facts(form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> str:
    """For a kind with no true sentence: what is calculated, as a list. A plan the catalogue refuses: as it was asked."""
    try:
        operation, used, edge, prepared = effective(form, entries)
    except cg.Refused:
        return plan_words(form, entries)
    if prepared is not None and used is None:
        used = ("", "")  # the calculation reads no date
    said = _reading(form, entries, operation, used, edge, getattr(prepared, "daily", "") == "days")
    return f"{said}; {get_message('ASK-TIES')}" if form["top"] else said

_LONG_NAME = 4  # words; a longer name, or one with signs, stands in quotation marks


def _small(name: str) -> str:
    """A name inside a sentence: small letters (abbreviations stay), quotation marks when it does not fit."""
    said = " ".join(w if len(w) > 1 and w.isupper() else w.lower() for w in name.split())
    fits = len(said.split()) <= _LONG_NAME and re.fullmatch(r"[^\W_]+(?:[ '-][^\W_]+)*", said)
    return said if fits else f'"{name}"'


def thing_of(identifier: str, entries: Sequence[Mapping[str, Any]], asked: Sequence[str] = (),
             counted: bool = False) -> str:
    """The table a column may be called by: it is that thing's key (or, unless its values are `counted`, its name), and no
    other column of its table or of the question reads the same. "" else: the full name stays."""
    known = _by_id(entries)
    column = known[identifier]
    if column.get("kind") == gm.TABLE or column.get("role") not in (gm.R_ID, gm.R_LINK, gm.R_GROUP, gm.R_NAME):
        return ""
    service = ConfigService()
    ends = [*service.engine_setting("generated_measures", "key_words"),
            *(() if counted else service.engine_setting("generated_measures", "name_words"))]
    tables = {e["name"]: e["id"] for e in entries if e.get("kind") == gm.TABLE}
    others = [e["name"] for e in entries if e.get("kind") != gm.TABLE and e["id"] != identifier
              and (e["table"] == column["table"] or e["id"] in asked)]
    return tables.get(wording.pointed(column["name"], list(tables), others, ends, *wording.words(service)), "")


def lines(form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
          told: bool = False, tied: int = 0) -> tuple[str, tuple[str, ...]]:
    """Line 1 (a question; `told`: the statement above an answer) and the labelled facts of line 2: everything that decides
    the number is in one of them. A kind with no good sentence: the whole reading as one line, no facts. `tied`: how many
    rows share the first place, so that one of them is never announced as the one with the most."""
    known = _by_id(entries)
    split, top = list(form["split"]), form["top"]

    def as_list() -> tuple[str, tuple[str, ...]]:
        return get_message("PLAN-SAY-READ-AS" if told else "PLAN-SAY-READ", plan=bare_facts(form, entries)), ()

    try:
        operation, used, edge, prepared = effective(form, entries)
    except cg.Refused:
        return as_list()
    entry = known.get(form["column"])
    home = known.get(entry["table"]) if entry else None
    named = [*split, *(f["column"] for f in form["filters"])]
    if entry is None or home is None or form.get("per") or operation == gm.SHARE or getattr(prepared, "daily", "") \
            or any(i not in known and i not in (cg.YEAR, cg.MONTH) for i in named) \
            or top and (len(split) != 1 or operation not in (gm.ROWS, gm.DIFFERENT, gm.OP_SUM, gm.OP_AVG, gm.OP_MAX,
                                                             gm.OP_LAST)):
        return as_list()
    forms = wording.words(ConfigService())

    def one(table: str) -> str:
        return _small(wording.one(known[table]["name"], *forms) if table in known else table)

    def things(table: str) -> str:
        return _small(wording.many(wording.one(known[table]["name"], *forms), *forms))

    asked = [i for i in (form["column"], *named) if i in known]

    def linked(column: Mapping[str, Any], counted: bool = False) -> str:
        return thing_of(column["id"], entries, asked, counted)

    def short(identifier: str) -> str:
        """A column to filter or split by; another table's column says whose it is."""
        if identifier in (cg.YEAR, cg.MONTH):
            return get_message(f"PLAN-SAY-{identifier.upper()}")
        found = known[identifier]
        if found.get("kind") == gm.TABLE:
            return one(found["table"])
        if linked(found):
            return one(linked(found))
        name = _small(found["name"])
        if found["table"] == entry["table"] or name == one(found["table"]) or name.startswith(one(found["table"]) + " "):
            return name
        return f"{one(found['table'])} {name}"

    def column(identifier: str) -> str:
        """`short`, unless another column of the question would read the same."""
        said = short(identifier)
        if identifier not in known or all(i == identifier or i not in known or short(i) != said for i in named):
            return said
        found = known[identifier]
        return get_message("PLAN-SAY-OF", column=_small(found["name"]), table=one(found["table"]))

    table = entry["table"]
    filters = [(column(f["column"]), f["value"] if re.fullmatch(r"[^\W_]+(?:[ '.-][^\W_]+)*", f["value"])
                else f'"{f["value"]}"') for f in form["filters"]]
    tail = get_message("ASK-WITH", column=filters[0][0], value=filters[0][1]) if len(filters) == 1 else ""
    if split and not top:
        tail += get_message("ASK-PER", columns=get_message("ASK-AND").join(column(s) for s in split))
    facts, fields, kind = [], {"tail": tail, "things": things(table), "one": one(table)}, operation.upper()
    if form.get("counts"):
        of = known.get(form["of"], entry)
        thing = linked(of, True) or of["table"]
        kind = form["counts"].upper()
        fields.update(thing=one(thing), many=things(thing))
        if kind == "PIECES":
            facts.append(get_message("ASK-SEVERAL", one=one(thing), many=things(table)))
    elif operation == gm.DIFFERENT and entry.get("kind") != gm.TABLE:
        thing = linked(entry, True)
        kind = "THINGS"
        fields["many"] = things(thing) if thing else _small(wording.many(entry["name"], *forms))
        if thing == table:
            kind, fields["things"] = "ROWS", get_message("ASK-DIFFERENT", many=fields["many"])
    elif entry.get("kind") != gm.TABLE:
        fields["x"] = _small(entry["name"])
        if entry.get("kind") == gm.PRODUCT:
            price, quantity, *discount = entry.get("parts") or form["column"].rsplit(".", 1)[-1].split("*")
            if entry["name"] == get_message("CAT-PRODUCT-NAME", price=price, quantity=quantity) and not any(
                    e["table"] == table and _small(e["name"]) == get_message("ASK-AMOUNT") for e in entries):
                fields["x"] = get_message("ASK-AMOUNT")
            start = get_message("CAT-PRODUCT-LEFT-OUT", columns="\0").split("\0")[0]
            left = entry["meaning"].partition(start)[2].partition(".")[0]
            how = get_message("ASK-CALCULATED", price=price, quantity=quantity)
            how += get_message("ASK-LESS", discount=discount[0]) if discount else ""
            facts.append(how + (get_message("ASK-LEFT-OUT", columns=left) if left else ""))
        if kind == "SUM" and get_message("ASK-TOTAL-WORD") in fields["x"].split():
            kind, fields["x"] = "SUM-TOTALS", _small(wording.many(f"{one(table)} {entry['name']}", *forms))
        fields["an"] = get_message("ASK-AN" if fields["one"][:1] in "aeiou" else "ASK-A")
        if kind != "SUM-TOTALS" and entry.get("kind") != gm.PRODUCT and piece_price(form["column"], list(known)):
            fields["x"] = get_message("ASK-PIECE", column=fields["x"])
    elif operation != gm.ROWS:
        return as_list()
    say = "TOLD" if told else "ASK"
    if top:
        by = column(split[0])
        fields["group"] = by if top == 1 else _small(wording.many(by, *forms))
        fields["count"] = "" if top == 1 else f"{top} "
        measure = get_message(f"ASK-TOP-{kind}", **fields)
        line = get_message(f"{say}-TOP-ONE" if top == 1 else f"{say}-TOP", measure=measure, **fields)
        if told and top == 1 and tied > 1:
            line = get_message("TOLD-TOP-TIED", rows=tied, groups=_small(wording.many(by, *forms)), measure=measure, **fields)
    else:
        line = get_message(f"{say}-{kind}", **fields)

    if prepared is not None:  # the date the calculation reads, never the usual one of the table
        at, dated = used or (table, "")
    else:  # entries without a catalogue: the same order as `catalogue.prepare`
        at, selected = table, known.get(form.get("date", ""), {})
        dated = selected.get("name") or entry.get("date", "") or home.get("date", "")
        if edge:
            dated = entry["name"]
    dated = next((e["name"] for e in entries if e["id"] == f"{at}.{dated}"), "") or gm.spoken(dated) if dated else ""
    month = language.load().months[form["month"] - 1].capitalize() if form["month"] else ""
    period = f"{month} {form['year']}".strip() if form["year"] else get_message("ASK-ALL-DATES")
    if dated and _up_to_today(form, edge):
        period = f"{period} {get_message('PLAN-SAY-UP-TO-TODAY')}"
    by_date = get_message("ASK-BY-DATE", column=_small(dated)) if dated else ""
    facts.insert(0, get_message("ASK-PERIOD", period=period + by_date))
    if top:  # the calculation keeps every group that equals the last one of the first `top`
        facts.append(get_message("ASK-TIES"))
    if len(filters) > 1:
        facts.insert(1, get_message("ASK-FILTER", filters=", ".join(
            get_message("ASK-IS", column=c, value=v) for c, v in filters)))
    return line, tuple(facts)


def said_name(identifier: str, entries: Sequence[Mapping[str, Any]]) -> str:
    """A column as a note on a card names it: an identifying one by the things it points to."""
    known = _by_id(entries)
    column = known[identifier]
    pointed = thing_of(identifier, entries)
    return _small(known[pointed]["name"]) if pointed else column["name"]


def took(words: str, name: str) -> str:
    """The note on a card about a word read as a name; nothing when it is that name."""
    same = words.casefold() == name.casefold()
    return "" if same else "\n" + get_message("PLAN-SAY-TOOK", words=words, column=name)


def two_lines(line: str, facts: Sequence[str]) -> str:
    return f"{line}\n{'; '.join(facts)}" if facts else line


def buttons(forms: Mapping[str, Mapping[str, Any]], entries: Sequence[Mapping[str, Any]]) -> tuple[list[str], str]:
    """What the buttons of one card show (by what each sends) and the facts all of them share. A button shows line 1, and in
    brackets what differs; two that would still read alike show the whole reading."""
    said = [lines(form, entries) for form in forms.values()]
    told = [facts for _, facts in said if facts]
    common = [f for f in told[0] if all(f in facts for facts in told)] if told else []
    labels = []
    for form, (line, facts) in zip(forms.values(), said):
        own = [f for f in facts if f not in common]
        labels.append(f"{line} ({'; '.join(own)})" if own else line if facts else bare_facts(form, entries))
    labels = [value if labels.count(label) > 1 else label for value, label in zip(forms, labels)]
    return labels, "; ".join(common)


def sentence(form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]], unused: Sequence[str] = ()) -> str:  # noqa: F811
    """The question for the click."""
    said = two_lines(*lines(form, entries))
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
