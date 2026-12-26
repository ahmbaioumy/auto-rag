"""read9: the offered readings of one question, as closed candidates; the model only selects ids.

What is offered comes from this person's part of the layer and from the values this person may see; code writes every
column, value, date and number. Nothing here reads a database or calls a model. `view`: {entries, values, members, words}
- entries: the rights-filtered list without hidden names; values: (column, stored value) the question says; members:
(column, stored value) of the group columns, read with the same rights."""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Mapping, Sequence

from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import language
from autorag.engine import plan_list
from autorag.engine import plan_rules
from autorag.engine import question_plan as qp

_TOKEN = re.compile(r"[^\W_]+(?:[-'&][^\W_]+)*", re.UNICODE)
_YEAR = re.compile(r"(?<![\w-])(?:19|20)\d\d(?![\w-])")
_SLOTS = ("measure", "filter", "time", "group", "order")
_ADDED = (gm.R_AMOUNT, gm.R_QUANTITY, gm.R_FIGURE)
_FLAG = {"true", "false", "yes", "no", "y", "n", "0", "1"}
_YES = {"true", "yes", "y", "1"}
_JOINERS = {"a", "the", "of", "to", "in", "is", "has", "with", "for", "available"}  # words of a column name that say nothing


def spans(question: str, words: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The words of the question, numbered, with their place in the original text."""
    filler = {s for w in language.load().filler_words for s in plan_list.stems(w)}
    return [{"id": f"w{n}", "start": m.start(), "end": m.end(), "text": m.group(),
             "role": "grammar" if set(plan_list.stems(m.group())) <= filler else "meaning"}
            for n, m in enumerate(_TOKEN.finditer(question), 1)]


def _spans_of(said: str, question: str, found: Sequence[Mapping[str, Any]]) -> list[str]:
    at = question.casefold().find(said.casefold()) if said else -1
    return [s["id"] for s in found if at >= 0 and s["start"] < at + len(said) and s["end"] > at]


def _said(question: str, group: Sequence[str]) -> str:
    for word in group:
        match = re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", question, re.IGNORECASE)
        if match:
            return match.group()
    return ""


def _name(entry: Mapping[str, Any]) -> str:
    return " ".join(gm.words_of(entry["id"].split(".")[-1].replace("*", " "))).casefold() or entry["id"]


def _joined(question: str, name: str) -> bool:
    """A name written in one word in the data and in two by the person, or the other way round."""
    wanted = "".join(plan_list.stems(name))
    typed = [s for m in _TOKEN.finditer(question) for s in plan_list.stems(m.group())]
    return len(wanted) > 5 and any("".join(typed[i:i + n]) == wanted for n in (1, 2, 3) for i in range(len(typed) - n + 1))


def _column_said(question: str, entry: Mapping[str, Any]) -> int:
    """How much of this column the question says: 3 a whole name, 2 a word of its name, 1 a word of its meaning."""
    if any(plan_list.found(question, name) or _joined(question, name) for name, _ in plan_list.every_name(entry)):
        return 3
    filler = {s for w in language.load().filler_words for s in plan_list.stems(w)}
    asked = set(plan_list.stems(question)) - filler
    if asked & set(plan_list.stems(_name(entry))):
        return 2
    return 1 if asked & (set(plan_list.stems(entry.get("meaning", ""))) - filler) else 0


def _is_flag(entry: Mapping[str, Any], held: Sequence[str]) -> bool:
    return entry["role"] == gm.R_YESNO or bool(held) and {v.strip().casefold() for v in held} <= _FLAG


def candidates(question: str, view: Mapping[str, Any], clock: dt.date | dt.datetime,
               most: Mapping[str, int] | None = None) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """(candidates, per slot how many the cap left out). `question`: as asked, with relative dates already written out."""
    if not {"entries", "values", "words"} <= set(view):
        raise ValueError("a rights-filtered product view is required")
    entries, words = list(view["entries"]), view["words"]
    most = dict(most or {})
    limits = {"measure": most.get("measure", 24), "filter": most.get("filter", 16), "time": most.get("time", 8),
              "group": most.get("group", 12), "order": most.get("order", 2)}
    usable = qp.listed(entries)
    known = {e["id"]: e for e in entries}
    tables = {e["table"]: e for e in usable if e["kind"] == gm.TABLE}
    found_spans = spans(question, words)
    asked = plan_rules.asked_operations(question, usable, words)
    table_said = {t: _column_said(question, e) for t, e in tables.items()}
    said = {e["id"]: _column_said(question, e) for e in usable}
    values = [(c, v) for c, v in view["values"] if c in known and any(u["id"] == c for u in usable)]
    held: dict[str, list[str]] = {}
    for column, value in view.get("members", ()):
        if any(u["id"] == column for u in usable):
            held.setdefault(column, []).append(value)
    years = sorted({int(y) for y in _YEAR.findall(question)})
    months = [n for n, name in enumerate(language.load().months, 1) if _said(question, [name])]
    out: list[tuple[float, dict[str, Any]]] = []

    def add(score: float, slot: str, payload: Mapping[str, Any], text: str, phrase: str, kind: str, column: str) -> None:
        if any(c["slot"] == slot and c["payload"] == payload for _, c in out):
            return
        out.append((score, {"id": "", "slot": slot, "spans": _spans_of(phrase, question, found_spans),
                            "payload": dict(payload), "needs": [], "sure": score >= 2, "text": text,
                            "evidence": {"kind": kind, "column": column, "said": phrase}}))

    # ---- filters -------------------------------------------------------------------------------------------------------
    verb_date = {plan_rules.date_choice(question, entries, e["id"])[0] for e in usable} - {""}
    verb_words = {s for d in verb_date for s in plan_list.stems(_name({"id": d}))}
    value_tables: set[str] = set()

    def add_filter(score: float, column: str, value: str, phrase: str, kind: str) -> None:
        # an event word that names the date of the period is not a restriction on a stored value as well
        if (years or months) and set(plan_list.stems(value)) & verb_words:
            return
        entry = known[column]
        add(score, "filter", {"column": column, "operator": "=", "value": value, "role": entry["table"]},
            f"only where {column} = {value}", phrase, kind, column)

    for column, value in values:
        add_filter(4 + said.get(column, 0) / 10, column, value, _said(question, [value]) or value, "exact_value")
        value_tables.add(known[column]["table"])
    filler = {s for w in language.load().filler_words for s in plan_list.stems(w)}
    for column, stored in held.items():
        entry = known[column]
        if _is_flag(entry, stored):
            own = set(plan_list.stems(_name(entry))) - _JOINERS - set(plan_list.stems(entry["table"]))
            typed = set(plan_list.stems(question))
            hit = {o for o in own if o in typed or any(len(t) >= 5 and o.startswith(t) for t in typed)}
            if hit:
                phrase = plan_list.found(question, sorted(hit)[0])
                for value in stored:
                    add_filter(2 + len(hit) + (value.strip().casefold() in _YES) / 10, column, value, phrase, "column_name")
            continue
        for value in stored:
            if len(value) > 2 and (len(stored) <= 5 or not set(plan_list.stems(value)) <= filler) \
                    and (phrase := plan_list.found(question, value)):
                add_filter(3.5, column, value, phrase, "exact_value")
                value_tables.add(entry["table"])
    focus = {t for t, s in table_said.items() if s >= 2} | value_tables
    for column, stored in held.items():  # very few values: the choice the person means may be a word the data does not use
        entry = known[column]
        if not _is_flag(entry, stored) and len(stored) <= 3 and entry["table"] in focus and entry["role"] != gm.R_DATE:
            for value in stored:
                add_filter(0.5, column, value, "", "column_name")

    # ---- measures ------------------------------------------------------------------------------------------------------
    how_many = bool(_said(question, ["how many", "number of", "count"]))
    measure_tables: set[str] = set()
    thing_stems = {t: set(plan_list.stems(_name({"id": t}))) for t in tables}
    per_named = [t for t in tables if (name := tables[t]["name"]) and re.search(
        rf"(?<![\w-])(?:per|each|every|an|a)\s+(?:\w+\s+)?{re.escape(plan_list.found(question, name) or chr(0))}(?![\w-])",
        question, re.IGNORECASE)]

    def add_measure(score: float, operation: str, entry: Mapping[str, Any], per: str = "") -> None:
        column = entry["id"]
        target = f"{entry['table']} records" if entry["kind"] == gm.TABLE else column
        label = {gm.ROWS: f"number of {target}", gm.DIFFERENT: f"number of different values of {column}",
                 gm.OP_SUM: f"total of {column}", gm.OP_AVG: f"average of {column} over single records",
                 gm.OP_MIN: f"smallest {column}", gm.OP_MAX: f"largest {column}", gm.OP_LAST: f"newest {column}",
                 gm.SHARE: f"percentage share of {target}"}.get(operation, f"{operation} of {target}")
        if per:
            label = f"first the total of {column} for each {per} record, then the {operation} of these totals"
        meaning = entry.get("meaning", "")
        if meaning and entry["kind"] != gm.TABLE:
            label += f" ({meaning[:60]})"
        phrase = next((plan_list.found(question, n) for n, _ in plan_list.every_name(entry)
                       if plan_list.found(question, n)), "")
        add(score, "measure", {"operation": operation, "column": column, "counts": target, "per": per or "record",
                               "first": gm.OP_SUM if per else None}, label, phrase, "column_name", column)

    for entry in usable:
        ready, click, _ = plan_list.operations_of(entry)
        operations = (*ready, *click)
        own, of_table = said[entry["id"]], table_said.get(entry["table"], 0)
        near = entry["table"] in value_tables
        if entry["kind"] == gm.TABLE:
            if gm.ROWS in operations and (how_many or gm.ROWS in asked or not asked):
                add_measure(of_table * 1.5 + near + (2 if how_many else 0), gm.ROWS, entry)
            continue
        if gm.DIFFERENT in operations and (how_many or gm.DIFFERENT in asked):
            linked = [t for t, stems_ in thing_stems.items()
                      if t != entry["table"] and table_said.get(t, 0) >= 2 and stems_ <= set(plan_list.stems(_name(entry)))]
            if linked or own >= 3 and entry["role"] != gm.R_ID:
                add_measure(2.5 + own / 2 + near + bool(linked) * 2, gm.DIFFERENT, entry)
        for operation in operations:
            if operation in (gm.ROWS, gm.DIFFERENT):
                continue
            if how_many and not (operation == gm.OP_SUM and entry["role"] in (gm.R_QUANTITY, gm.R_STOCK)):
                continue
            wanted = operation in asked or (how_many and operation == gm.OP_SUM)
            if asked and not wanted and own < 2 and not (operation == gm.OP_SUM and gm.OP_AVG not in asked and not how_many):
                continue
            score = own * 1.5 + of_table / 2 + near + (3 if wanted else 0) + (entry["role"] == gm.R_AMOUNT) / 2
            if operation not in asked and operation not in (gm.OP_SUM,) and not asked:
                score -= 2
            grain = [p for p in per_named if p in entry.get("parents", ()) and entry["role"] in _ADDED]
            if operation in (gm.OP_AVG, gm.OP_MIN, gm.OP_MAX) and grain:
                for parent in grain:  # "average ... of an order": the totals per order, never the single records
                    add_measure(score + 2, operation, entry, parent)
                if operation == gm.OP_AVG and not any(
                        re.search(rf"(?i){re.escape(plan_list.found(question, tables[p]['name']) or chr(0))}\s+line", question)
                        for p in grain):
                    continue
            add_measure(score, operation, entry)
    measure_tables = {known[c["payload"]["column"]]["table"] for _, c in out
                      if c["slot"] == "measure" and c["payload"]["column"] in known}

    # ---- time ----------------------------------------------------------------------------------------------------------
    if len(years) == 1 and len(months) <= 1:
        interval = cg.span(years[0], months[0] if months else 0)
        near = measure_tables | {p for t in measure_tables for p in tables.get(t, {}).get("parents", ())}
        usual = {e.get("usual_date", "") for e in entries if e["table"] in focus}
        for entry in entries:
            if entry["role"] != gm.R_DATE or entry["table"] not in near or interval is None:
                continue
            score = 1 + 3 * (entry["id"] in verb_date) + (entry["id"] in usual) + table_said.get(entry["table"], 0) / 2
            add(score, "time", {"date_column": entry["id"], "event": _name(entry), "from": interval[0].isoformat(),
                                "to": interval[1].isoformat()},
                f"period {interval[0]} to before {interval[1]}, by {entry['id']}", str(years[0]), "date_word", entry["id"])

    # ---- groups and order ------------------------------------------------------------------------------------------------
    rank = _said(question, words["rank"])
    splitting = rank or _said(question, words["split"]) or re.search(r"(?i)\b(?:which|each|every|per|by)\b", question)
    if splitting or _said(question, ["who"]):
        ranking = bool(rank or _said(question, ["who", "which"]))
        for entry in usable:
            own = said[entry["id"]]
            named = entry["kind"] == gm.TABLE and plan_list.name_column(usable, entry["table"])
            # a ranking may name the group by another word ("town"): the labels of the tables stay offered, ranked last
            loose = ranking and (named or entry["group"] and entry["table"] in focus | measure_tables)
            if not (entry["group"] or named) or own < 1 and not loose or entry["table"] in per_named and not rank:
                continue
            column = entry["id"]
            phrase = next((plan_list.found(question, n) for n, _ in plan_list.every_name(entry)
                           if plan_list.found(question, n)), "")
            add(own, "group", {"column": column}, f"one result for each {column}", phrase, "column_name", column)
        for unit in (cg.YEAR, cg.MONTH):
            if re.search(rf"(?i)\b(?:per|by|each|every)\s+{unit}\b", question):
                add(5, "group", {"time_step": unit}, f"one result for each {unit}", unit, "grammar_phrase", unit)
    if rank and not _said(question, ["least", "fewest", "lowest", "smallest"]):
        rest = _YEAR.sub(" ", question)
        digits = re.findall(r"(?<![\w.,-])\d{1,3}(?![\w.,-])", rest)
        spelled = [int(n) for n, group in words["numbers"].items() if _said(rest, group)]
        number = int(digits[0]) if digits else spelled[0] if spelled else 1
        add(3, "order", {"by": "measure", "direction": "descending", "limit": number},
            f"only the {number} with the most", rank, "grammar_phrase", "")

    result: list[dict[str, Any]] = []
    cut: dict[str, int] = {}
    for slot in _SLOTS:
        ranked = [c for _, c in sorted((x for x in out if x[1]["slot"] == slot), key=lambda x: -x[0])]
        if len(ranked) > limits[slot]:
            cut[slot] = len(ranked) - limits[slot]
        for index, candidate in enumerate(ranked[:limits[slot]], 1):
            candidate["id"] = f"{slot[0]}{index}"
            result.append(candidate)
    return result, cut


def response_schema(filter_ids: Sequence[str], time_ids: Sequence[str], measure_ids: Sequence[str], group_ids: Sequence[str],
                    order_ids: Sequence[str], span_ids: Sequence[str]) -> dict[str, Any]:
    def pick(ids: Sequence[str]) -> dict[str, Any]:
        return {"type": "string", "enum": ["none", *ids]}

    def many(ids: Sequence[str], most: int) -> dict[str, Any]:
        return {"type": "array", "maxItems": min(most, len(ids)),
                "items": {"type": "string", "enum": list(ids) or ["none"]}}

    fields = {"filters": many(filter_ids, 3), "time": pick(time_ids), "measure": pick(measure_ids),
              "groups": many(group_ids, 2), "order": pick(order_ids), "unresolved": many(span_ids, 4)}
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def expand(choice: Mapping[str, Any], offered: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Validate closed selections and return the calculator's plan form. ValueError: no reading (never a guess)."""
    if set(choice) != {"filters", "time", "measure", "groups", "order", "unresolved"}:
        raise ValueError("choice fields")
    ids = {c["id"]: c for c in offered}
    if len(ids) != len(offered):
        raise ValueError("duplicate offered ids")

    def picked(identifier: str, slot: str) -> Mapping[str, Any]:
        item = ids.get(identifier)
        if item is None or item["slot"] != slot:
            raise ValueError("foreign selection or wrong field")
        return item["payload"]

    if choice["unresolved"]:
        raise ValueError("unresolved spans")
    if choice["measure"] == "none":
        raise ValueError("missing measure")
    measure = picked(choice["measure"], "measure")
    filters = [picked(i, "filter") for i in dict.fromkeys(choice["filters"])]
    if len({f["column"] for f in filters}) != len(filters):
        raise ValueError("conflicting filters")
    groups = [picked(i, "group") for i in dict.fromkeys(choice["groups"])]
    order = {} if choice["order"] == "none" else picked(choice["order"], "order")
    time = {} if choice["time"] == "none" else picked(choice["time"], "time")
    if order and not groups:
        raise ValueError("order without a group")
    year = int(time["from"][:4]) if time else 0
    whole_year = bool(time) and time["from"][5:] == "01-01" and int(time["to"][:4]) == year + 1
    return {"operation": measure["operation"], "column": measure["column"],
            "filters": [{"column": f["column"], "value": f["value"]} for f in filters],
            "split": [g.get("column", g.get("time_step")) for g in groups],
            "year": year, "month": 0 if not time or whole_year else int(time["from"][5:7]),
            "top": order.get("limit", 0), "per": measure["per"] if measure.get("first") else "none",
            **({"date": time["date_column"]} if time else {})}


# ---- what code checks before a chosen reading may stand on a card, and again at the click --------------------------------

_COMPARE = re.compile(r"(?i)\b(?:more|less|fewer|greater|higher|lower)\s+than\b|\b(?:at\s+least|at\s+most)\b"
                      r"|\b(?:between|over|under|above|below|exceed\w*)\s+\$?\d")
_NEGATED = re.compile(r"(?i)\b(?:no|not|never|none|without|except|excluding|only|neither|nor)\b|n't\b")


def cannot(question: str) -> str:
    """The message id of what a chosen reading can not say at all; "" when it may be tried."""
    if _COMPARE.search(question):
        return "PLAN-SAY-NO-COMPARE"
    return "PLAN-SAY-READER-UNCLEAR" if _NEGATED.search(question) else ""


def has_content(question: str, words: Mapping[str, Any]) -> bool:
    """A sentence of fillers, dates and grammar words alone ("And in 2004?") names nothing to calculate."""
    dates = {s for m in language.load().months for s in plan_list.stems(m)}
    return any(s["role"] == "meaning" and not s["text"].isdigit() and not set(plan_list.stems(s["text"])) <= dates
               for s in spans(question, words))


def lost(question: str, form: Mapping[str, Any], view: Mapping[str, Any]) -> bool:
    """A year or a stored value the person said that the plan does not use."""
    years = {int(y) for y in _YEAR.findall(question)}
    if len(years) > 1 or years and form["year"] not in years:
        return True
    used = {f["value"].casefold() for f in form["filters"]}
    named = {s for e in view["entries"] for name, _ in plan_list.every_name(e) for s in plan_list.stems(name)}
    for _, value in view["values"]:
        stems = set(plan_list.stems(value))
        if value.casefold() not in used and not stems <= named and not any(value.casefold() in u for u in used):
            return True
    return False


def twins(question: str, form: Mapping[str, Any], view: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The readings this plan could as well mean, itself first: a said value (or a group such as "city") that several
    columns hold, while the question names none of their tables. More than two of them: the person has to be asked."""
    entries = {e["id"]: e for e in view["entries"]}
    tables = {e["table"]: e for e in view["entries"] if e["kind"] == gm.TABLE}

    def named(column: str) -> bool:
        table = entries.get(column, {}).get("table", "")
        return table in tables and _column_said(question, tables[table]) >= 2

    out = [dict(form)]
    for position, chosen in enumerate(form["filters"]):
        same = list(dict.fromkeys(c for c, v in view["values"] if v.casefold() == chosen["value"].casefold()))
        if len(same) < 2 or [c for c in same if named(c)] == [chosen["column"]]:
            continue
        for column in same:
            if column != chosen["column"]:
                filters = [dict(f) for f in form["filters"]]
                filters[position]["column"] = column
                out.append({**form, "filters": filters})
    for position, chosen in enumerate(form["split"]):
        if chosen not in entries:
            continue
        name = _name(entries[chosen])
        same = [e["id"] for e in qp.listed(view["entries"]) if e["group"] and _name(e) == name]
        if len(same) < 2 or [c for c in same if named(c)] == [chosen]:
            continue
        for column in same:
            if column != chosen:
                split = list(form["split"])
                split[position] = column
                out.append({**form, "split": split})
    return out


def asked_text(question: str, words: Mapping[str, Any], offered: Sequence[Mapping[str, Any]]) -> str:
    """The part of the prompt that depends on the question: it stands at the very end."""
    lines = [f"QUESTION: {question}", "WORDS: " + " ".join(f"{s['id']}={s['text']}" for s in spans(question, words))]
    for slot in _SLOTS:
        own = [c for c in offered if c["slot"] == slot]
        if own:
            lines.append(slot.upper())
            lines += [f" {c['id']}: {c['text']}" for c in own]
    return "\n".join(lines)
