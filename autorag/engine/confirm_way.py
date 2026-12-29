"""The chat on top of the layer, with confirmation (`answer.confirm_way`, admin page, default off).

One turn: the model gets the cards of the layer that fit the question and writes one SELECT as a notation; the program turns it
into the PLAN. Before a figure the app says its own reading, built from the PLAN and never from the model's words. Every part of
the plan the question does not carry is marked "I assumed" and waits for a click; where the layer allows two readings both are
buttons. A plan that is carried whole is calculated at once and the sentence stands beside the figure.

"Carried" is decided by the names and values of the layer alone (a name of a table or column, a stored value, a number, a month
of the calendar): there is no list of words here."""
from __future__ import annotations

import collections
import datetime as _dt
import re
from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Sequence

from autorag.engine import answer_router as ar
from autorag.engine import ask_back, language, plan_list, plan_way, sql_notation
from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import metric_builder as mb
from autorag.engine import question_plan as qp
from autorag.engine import value_store as vs
from autorag.engine.config import get_message

STATUSES = ("CLARIFY", "MISSING", "UNSUPPORTED", "ANSWER")
_SCHEMA = {"type": "object", "properties": {"reply": {"type": "string", "maxLength": 1500}}, "required": ["reply"],
           "additionalProperties": False}
_TOKEN = re.compile(r"[^\W_]+")
_YES_NO = frozenset({"0", "1", "true", "false", "y", "n", "yes", "no", "t", "f"})
_ADDING = frozenset({gm.OP_AVG, gm.OP_MIN, gm.OP_MAX})


def stem(word: str) -> str:
    """One form of a word and its plural or past ("emails" and "email", "shipped" and "ship")."""
    w = word.casefold()
    for end, put in (("ies", "y"), ("sses", "ss"), ("ing", ""), ("ed", ""), ("s", "")):
        if w.endswith(end) and len(w) - len(end) >= 3 and not (end == "s" and w.endswith("ss")):
            w = w[: -len(end)] + put
            break
    if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "aeiouls":
        w = w[:-1]
    return w[:-1] if len(w) > 3 and w.endswith("e") else w


def name_stems(name: str) -> tuple[str, ...]:
    return tuple(stem(part) for word in gm.words_of(str(name).split(".")[-1]) for part in _TOKEN.findall(word))


@dataclass(frozen=True)
class Link:
    child: str  # table id
    column: str
    parent: str
    parent_column: str
    whole: bool


class Layer:
    """What the person may see of the layer: tables, columns, links; and which of their names a question says."""

    def __init__(self, catalogue: Any, entries: Sequence[Mapping[str, Any]], question: str,
                 values: Sequence[tuple[str, str]] = ()) -> None:
        self.catalogue, self.entries, self.question, self.values = catalogue, entries, question, list(values)
        self.raw = {e.id: e for e in catalogue.entries}
        self.shown = {e["id"]: e for e in entries}
        self.tables = {e["id"]: e for e in entries if e["kind"] == gm.TABLE}
        self.links = [Link(k.child_table, k.child_column, k.parent_table, k.parent_column,
                           not k.orphans and not k.noted)
                      for k in catalogue.model.links
                      if k.accepted and not k.private and k.child_table in self.tables and k.parent_table in self.tables]
        words = [stem(w) for w in _TOKEN.findall(question)]
        self.said = set(words) | {a + b for a, b in zip(words, words[1:])}
        self.numbers = set(re.findall(r"\d+(?:\.\d+)?", question))
        self.table_compacts = {t: "".join(name_stems(t)) for t in self.tables}

    def table_of(self, identifier: str) -> str:
        entry = self.raw.get(identifier)
        return entry.table if entry is not None else identifier

    def title(self, table: str) -> str:
        entry = self.tables.get(table)
        return str(entry["name"]) if entry else str(table).split(".")[-1]

    def one(self, table: str) -> str:
        entry = self.raw.get(table)
        return (entry.row or entry.one or self.title(table)) if entry is not None else self.title(table)

    def _everyday(self, identifier: str) -> list[str]:
        entry = self.raw.get(identifier)
        return [word for word, _origin, state in (entry.names if entry is not None else ()) if state != "rejected"]

    def says(self, phrase: str) -> bool:
        stems = [stem(w) for w in _TOKEN.findall(phrase)]
        return bool(stems) and (all(s in self.said for s in stems) or "".join(stems) in self.said)

    def names_table(self, table: str) -> bool:
        parts = name_stems(table)
        if not parts:
            return False
        compact = "".join(parts)
        if compact in self.said or all(p in self.said for p in parts):
            return True
        if any(self.says(word) for word in self._everyday(table)):
            return True
        others = set(self.table_compacts.values())
        # a name written in one piece: its last part names it ("...brand"), unless that part is another table
        return any(len(w) >= 4 and w != compact and compact.endswith(w) and w not in others for w in self.said)

    def own_words(self, identifier: str) -> tuple[str, ...]:
        """The words of a column's name that are not only its table's name or a key sign."""
        entry = self.raw.get(identifier)
        if entry is None:
            return ()
        column = entry.column if entry.kind == gm.COLUMN else entry.name
        table = set(name_stems(entry.table))
        return tuple(w for w in name_stems(column) if w not in table and len(w) >= 3)

    def names_column(self, identifier: str) -> bool:
        entry = self.raw.get(identifier)
        if entry is None:
            return False
        if entry.kind == gm.PRODUCT:
            return any(self.names_column(f"{entry.table}.{c}") for c, _ in entry.parts) \
                or any(self.says(w) for w in self._everyday(identifier))
        if any(self.says(w) for w in self._everyday(identifier)):
            return True
        own = self.own_words(identifier)
        if own:
            return any(w in self.said for w in own)
        return bool(name_stems(entry.column)) and all(w in self.said for w in name_stems(entry.column))

    def parents(self, table: str) -> list[Link]:
        return [k for k in self.links if k.child == table]

    def line_links(self, table: str) -> list[Link]:
        """The links that make a row of `table` one LINE: its key is made of several columns, this one among them."""
        keys = [e for e in self.catalogue.entries if e.table == table and e.kind == gm.COLUMN and e.key_member
                and e.role != gm.R_DATE]
        if len(keys) < 2:
            return []
        members = {e.column for e in keys}
        return [k for k in self.parents(table) if k.column in members]

    def row_words(self, table: str) -> str:
        lines = self.line_links(table)
        if len(lines) == 1:
            return get_message("CONFIRM-ROW-OF", table=self.title(table), one=self.one(table),
                               parent=self.one(lines[0].parent))
        if lines:
            return get_message("CONFIRM-ROW-LINE", table=self.title(table),
                               parents=" + ".join(self.one(k.parent) for k in lines))
        return get_message("CONFIRM-ROW-ONE", table=self.title(table), one=self.one(table))

    # ---- the card of one table, and the relation the notation is read against ---------------------------------------------

    def columns(self, table: str) -> list[str]:
        found = [e["id"] for e in self.entries if e["kind"] == gm.COLUMN and e["table"] == table]
        for link in self.links:  # also a key the layer hides (few values): joined over, never shown, grouped or counted
            for end, column in ((link.child, link.column), (link.parent, link.parent_column)):
                identifier = f"{end}.{column}"
                if end == table and identifier not in found:
                    found.append(identifier)
        return found

    def relation(self, name: str) -> sql_notation.Relation:
        short = name.rsplit(".", 1)[-1].strip("[]`\"").casefold()
        found = [t for t in self.tables if t.rsplit(".", 1)[-1].strip("[]`\"").casefold() == short]
        if len(found) != 1:
            return sql_notation.Relation(name, ())
        columns: list[sql_notation.Column] = []
        for table in self.tables:
            for identifier in self.columns(table):
                entry = self.raw.get(identifier)
                shown = self.shown.get(identifier)
                if entry is None or shown is None:  # only the end of a link
                    columns.append(sql_notation.Column(identifier, identifier[len(table) + 1:], "", True, frozenset()))
                    continue
                operations = frozenset(shown["operations"])
                # a total of a state is the newest day's, never SQL's SUM; one row per thing: adding over things is it
                if entry.role == gm.R_STOCK and entry.holds != "single":
                    operations -= {gm.OP_SUM}
                key = cg._naming_key(self.catalogue, self.raw, table)  # noqa: SLF001
                columns.append(sql_notation.Column(
                    id=identifier, name=entry.column, type=entry.column_type, nullable=entry.nullable,
                    operations=operations, group=bool(shown["group"]), date=entry.role == gm.R_DATE,
                    identity=entry.role == gm.R_ID and not entry.nullable,
                    entity_key=key.id if key is not None and key.id != identifier else ""))
        for entry in self.catalogue.entries:
            if entry.kind == gm.PRODUCT and entry.id in self.shown and len(entry.parts) == 2:
                columns.append(sql_notation.Column(
                    id=entry.id, name=entry.name, type=entry.column_type or entry.parts[0][1], nullable=False,
                    operations=frozenset(self.shown[entry.id]["operations"]),
                    product_columns=tuple(f"{entry.table}.{c}" for c, _ in entry.parts)))
        columns = self._named(columns)
        links = tuple(sql_notation.ApprovedLink(k.column, k.parent, k.parent_column, True, True, k.whole, k.child)
                      for k in self.links)

        def grain(table: str) -> str:
            shown = self.tables[table]
            return self.one(table) if "rows" in shown["operations"] else ""

        others = tuple((t, t, grain(t)) for t in self.tables if t != found[0])
        return sql_notation.Relation(found[0], tuple(columns), grain(found[0]), links, found[0], others)

    def _named(self, columns: list[sql_notation.Column]) -> list[sql_notation.Column]:
        """A key, or a column that points at one, is grouped by the NAME of its thing (the engine keeps equal names
        apart by the key); a thing without a name column by its number."""
        said: dict[str, str] = {}  # table -> what "for each row of it" is said with
        for table, shown in self.tables.items():
            own = [c for c in columns if c.id.startswith(f"{table}.") and c.group]
            single = [c for c in own if cg._names_a_row(table, [c.name])]  # noqa: SLF001
            if single:
                said[table] = single[0].id
            elif self.raw[table].numbered and shown["group"]:
                said[table] = table
        keys: dict[str, str] = {}
        for table, name in said.items():
            key = cg._naming_key(self.catalogue, self.raw, table)  # noqa: SLF001
            if key is None:
                continue
            keys[key.id] = name
            for link in self.links:
                if link.parent == table and link.whole and f"{table}.{link.parent_column}" == key.id:
                    keys[f"{link.child}.{link.column}"] = name
        return [replace(c, named_by=keys[c.id]) if c.id in keys and keys[c.id] != c.id else c for c in columns]

    def card(self, table: str, examples: Mapping[str, Sequence[str]], periods: Mapping[str, str]) -> str:
        parts = []
        for identifier in self.columns(table):
            entry = self.raw.get(identifier)
            column = identifier[len(table) + 1:]
            if entry is None or identifier not in self.shown:
                parts.append(f'"{column}"')
                continue
            said = f'"{column}" {str(entry.column_type or "TEXT").upper()}'
            if entry.unit:
                said += f" [{entry.unit}]"
            if entry.meaning and entry.meaning_from in ("database", "ai", "learned", "admin"):
                said += f" -- {entry.meaning[:90]}"
            if examples.get(identifier):
                said += " (values " + ", ".join("'" + v.replace("'", "''") + "'" for v in examples[identifier]) + ")"
            parts.append(said)
        head = f'TABLE "{table.split(".")[-1]}" (one row = {self.row_words(table)}'
        entry = self.raw.get(table)
        if entry is not None and entry.meaning and entry.meaning_from in ("database", "ai", "learned", "admin"):
            head += f"; {entry.meaning[:120]}"
        if periods.get(table):
            head += f"; {periods[table]}"
        return head + "): " + ", ".join(parts)

    def cards(self, count: Any, budget: int, periods: Mapping[str, str]) -> str:
        """The tables that fit the question first (the app's own search), their linked tables next, up to the budget."""
        examples: dict[str, list[str]] = {}
        names = {d.id: f"{d.table}.{d.column}" for d in self.catalogue.model.dimensions}
        for dimension, value in self.values:
            found = examples.setdefault(names.get(dimension, dimension), [])
            if len(value) <= 30 and len(found) < 4:
                found.append(value)
        score = {t: 0.0 for t in self.tables}
        for entry in self.entries:
            if entry["table"] in score:
                score[entry["table"]] = max(score[entry["table"]], plan_list.relevance(self.question, entry))
        for table in score:
            score[table] += 100 if self.names_table(table) else 0
        best = sorted(score, key=lambda t: -score[t])
        order = dict.fromkeys(best[:2])
        for table in list(order):
            order.update(dict.fromkeys(e for k in self.links for e in (k.child, k.parent) if table in (k.child, k.parent)))
        order.update(dict.fromkeys(best))
        chosen: list[str] = []
        blocks: dict[str, str] = {}
        for table in order:
            block = self.card(table, examples, periods)
            if chosen and count("\n".join([*(blocks[t] for t in chosen), block])) > budget:
                continue
            chosen.append(table)
            blocks[table] = block
        chosen = [t for t in self.tables if t in blocks]  # the layer's own order: the same start for the model's cache
        links = [f'"{k.child.split(".")[-1]}"."{k.column}" = "{k.parent.split(".")[-1]}"."{k.parent_column}"'
                 for k in self.links if k.child in blocks and k.parent in blocks]
        return "\n".join([*(blocks[t] for t in chosen), "LINKS:", *dict.fromkeys(links)])


# ---- what the question carries, and the other readings the layer allows ---------------------------------------------------

def _form(plan: Any) -> dict[str, Any]:
    compare = dict(plan.compare)
    form: dict[str, Any] = {
        "operation": plan.operation, "column": plan.column,
        "filters": [{"column": c, "value": v, "op": compare.get(c, "=")} for c, v in plan.filters],
        "split": list(plan.split), "year": plan.year, "month": plan.month, "top": plan.top}
    if plan.per:
        form["per"] = plan.per
    if plan.date_column:
        form["date"] = plan.date_column
    if plan.days:
        first, end = plan.days
        if first.day == 1 and end.day == 1:
            form["from"], form["to"] = first.isoformat()[:7], _month_before(end)
        else:
            form["from"], form["to"] = first.isoformat(), (end - _dt.timedelta(1)).isoformat()
    if plan.low:
        form["low"] = True
    return form


def _day_said(layer: Layer, text: str) -> bool:
    """A day of the plan, "2019-04-15": written so, or its number, month and year each in the question."""
    return text in layer.question or (_period_said(layer, int(text[:4]), int(text[5:7]))
                                      and bool({str(int(text[8:])), text[8:]} & layer.numbers))


def _month_before(end: Any) -> str:
    year, month = (end.year, end.month - 1) if end.month > 1 else (end.year - 1, 12)
    return f"{year:04d}-{month:02d}"


def _says_value(layer: Layer, value: str) -> bool:
    return bool(language.phrase_spans(layer.question, [value]))


def _period_said(layer: Layer, year: int, month: int) -> bool:
    if year and str(year) not in layer.numbers:
        return False
    if month:
        name = language.load().months[month - 1]
        return bool(re.search(rf"(?<![\w-]){name}(?![\w-])", layer.question, re.IGNORECASE)) \
            or f"{year}-{month:02d}" in layer.question
    return True


def used_tables(layer: Layer, form: Mapping[str, Any]) -> set[str]:
    named = [form["column"], *(f["column"] for f in form["filters"]), *form["split"], form.get("per", "")]
    used = {layer.table_of(i) for i in named if i and i not in (cg.YEAR, cg.MONTH)}
    for link in layer.links:  # a key of a linked table is that table named
        if f"{link.child}.{link.column}" in named:
            used.add(link.parent)
    return used


def assumed(layer: Layer, form: Mapping[str, Any], confirmed: Mapping[str, Any] | None = None) -> list[str]:
    """Every part of the plan the question does not carry, and every name or value of the question the plan does not use."""
    marks: list[str] = []
    entry = layer.raw.get(form["column"])
    if entry is None:
        return [get_message("CONFIRM-M-COUNTED", name=form["column"])]
    table = entry.table
    kept = confirmed if confirmed and layer.table_of(confirmed["column"]) == table else {}

    def title(identifier: str) -> str:
        if identifier in (cg.YEAR, cg.MONTH):
            return get_message(f"PLAN-SAY-{identifier.upper()}")
        shown = layer.shown.get(identifier)
        return str(shown["name"]) if shown else identifier.split(".")[-1]

    same_figure = kept and (kept["column"], kept["operation"]) == (form["column"], form["operation"])
    if not same_figure:
        if form["operation"] == gm.ROWS:
            if not layer.names_table(table):
                marks.append(get_message("CONFIRM-M-COUNTED", name=layer.title(table)))
        elif form["operation"] == gm.DIFFERENT:
            pointed = [k.parent for k in layer.parents(table) if f"{table}.{k.column}" == form["column"]]
            if not (layer.names_column(form["column"]) or any(layer.names_table(p) for p in pointed)
                    or (entry.key_member and layer.names_table(table))):
                marks.append(get_message("CONFIRM-M-COUNTED", name=title(form["column"])))
        elif not layer.names_column(form["column"]):
            marks.append(get_message("CONFIRM-M-FIGURE", name=title(form["column"])))
    earlier = {(f["column"], f["value"], f.get("op", "=")) for f in kept.get("filters", ())}
    for item in form["filters"]:
        column, value = item["column"], item["value"]
        if (column, value, item.get("op", "=")) in earlier:
            continue
        if value.casefold() in _YES_NO:
            said = layer.names_column(column)
        elif _says_value(layer, value) or value in layer.numbers:
            said = True
        else:
            said = False
        if not said:
            marks.append(get_message("CONFIRM-M-FILTER", column=title(column),
                                     value=cg.shown(value, item.get("op", "="))))
    same_period = kept and all(kept.get(k) == form.get(k) for k in ("year", "month", "from", "to"))
    if not same_period:
        if form["year"] and not _period_said(layer, form["year"], form["month"]):
            marks.append(get_message("CONFIRM-M-PERIOD", period=f"{form['year']}-{form['month']:02d}"
                                     if form["month"] else str(form["year"])))
        if form.get("from"):
            if not all(_day_said(layer, v) if len(v) > 7 else _period_said(layer, int(v[:4]), int(v[5:7]))
                       for v in (form["from"], form["to"])):
                marks.append(get_message("CONFIRM-M-PERIOD", period=f"{form['from']} .. {form['to']}"))
    for split in form["split"]:
        if split in kept.get("split", ()):
            continue
        if split in (cg.YEAR, cg.MONTH):
            said = layer.says(get_message(f"PLAN-SAY-{split.upper()}")) \
                or any(w.startswith(stem(get_message(f"PLAN-SAY-{split.upper()}"))) for w in layer.said)
        else:
            home = layer.table_of(split)
            said = layer.names_column(split) or (home != table and layer.names_table(home))
        if not said:
            marks.append(get_message("CONFIRM-M-GROUP", column=title(split)))
    if form["top"] > 1 and str(form["top"]) not in layer.numbers and form["top"] != kept.get("top"):
        marks.append(get_message("CONFIRM-M-TOP", top=form["top"]))
    return marks + [get_message("CONFIRM-M-UNUSED", word=word) for word, *_ in unused(layer, form)]


def unused(layer: Layer, form: Mapping[str, Any]) -> list[tuple[str, str, Any]]:
    """What the question names in the layer and the plan leaves out: (the name, "value"|"column"|"table"|"number", what)."""
    found: list[tuple[str, str, Any]] = []
    named = [form["column"], *(f["column"] for f in form["filters"]), *form["split"], form.get("per", ""),
             form.get("date", "")]
    entry = layer.raw.get(form["column"])
    if entry is not None and entry.kind == gm.PRODUCT:
        named += [f"{entry.table}.{c}" for c, _ in entry.parts]
    used = used_tables(layer, form)
    taken = {w for i in named if i and i not in (cg.YEAR, cg.MONTH) for w in (*name_stems(i), *layer.own_words(i))}
    taken |= {w for t in used for w in name_stems(t)}
    values = {f["value"].casefold() for f in form["filters"]}
    columns_of = {d.id: f"{d.table}.{d.column}" for d in layer.catalogue.model.dimensions}
    seen: set[str] = set()
    for dimension, value in layer.values:
        column = columns_of.get(dimension, dimension)
        low = value.casefold()
        if low in values or low in seen or value.casefold() in _YES_NO or value.isdigit() or len(value) < 2:
            continue
        stems = {stem(w) for w in _TOKEN.findall(value)}
        if stems & taken or not _says_value(layer, value) or column not in layer.shown:
            continue
        seen.add(low)
        found.append((value, "value", column))
    spoken_values = {stem(w) for value in (*values, *seen) for w in _TOKEN.findall(value)}
    compacts = [layer.table_compacts[t] for t in used if t in layer.table_compacts]

    def part_of_used(word: str) -> bool:
        return any(word in compact for compact in compacts)

    for table in layer.tables:
        if table not in used and layer.names_table(table) and not set(name_stems(table)) & (taken | spoken_values) \
                and not part_of_used(layer.table_compacts[table]):
            found.append((layer.title(table), "table", table))
    reachable = set(used)
    for table in used:
        reachable |= {k.parent for k in layer.parents(table)}
    holders = collections.Counter(w for i in layer.shown if i in layer.raw and layer.raw[i].kind == gm.COLUMN
                                  for w in set(layer.own_words(i)))
    tables = {w for t in layer.tables for w in name_stems(t)}
    for identifier, shown in layer.shown.items():
        if shown["kind"] != gm.COLUMN or shown["table"] not in reachable or identifier in named:
            continue
        for word in layer.own_words(identifier):
            if len(word) >= 4 and word in layer.said and holders[word] <= 2 and word not in taken | tables | spoken_values \
                    and not part_of_used(word):
                found.append((str(shown["name"]), "column", identifier))
                taken.add(word)
                break
    used_numbers = {f["value"] for f in form["filters"]} | {str(form["year"]), str(form["top"])}
    used_numbers |= {v[:4] for v in (form.get("from", ""), form.get("to", "")) if v}
    # the parts of the plan's own days, and of a month written as 2019-04: no other small number is a period's
    ends = [v for v in (form.get("from", ""), form.get("to", "")) if v]
    if form["month"]:
        ends.append(f"{form['year']}-{form['month']:02d}")
    for end in ends:
        if len(end) > 7:
            used_numbers |= {end[8:], str(int(end[8:]))}
        if len(end) > 7 or end in layer.question:
            used_numbers |= {end[5:7], str(int(end[5:7]))}
    for number in sorted(layer.numbers - used_numbers):
        if not any(number in f["value"] for f in form["filters"]):
            found.append((number, "number", number))
    return found


def _day_reading(layer: Layer, form: Mapping[str, Any], number: str) -> dict[str, Any] | None:
    """A number left over beside a year or month of the plan may be the day: of the calendar month the question names."""
    if not form["year"] or not number.isdigit() or len(number) > 2:
        return None
    named = [at for at, name in enumerate(language.load().months, 1)
             if re.search(rf"(?<![\w-]){name}(?![\w-])", layer.question, re.IGNORECASE)]
    month = named[0] if len(named) == 1 else form["month"]
    try:
        day = _dt.date(form["year"], month, int(number)).isoformat()
    except ValueError:  # no month, or no such day in it
        return None
    return {**form, "year": 0, "month": 0, "from": day, "to": day}


def readings(layer: Layer, form: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The model's plan and the other plans the layer allows for the same question, the likeliest first."""
    first = dict(form)
    others: list[dict[str, Any]] = []
    lead: list[dict[str, Any]] = []
    entry = layer.raw.get(form["column"])
    if entry is None:
        return [first]
    table = entry.table
    said = layer.names_table(table)
    lines = layer.line_links(table)
    operation = form["operation"]
    if operation == gm.ROWS:
        for link in layer.parents(table):
            # a table named beside the counted one and used by no condition: it may be what is to be counted
            parent = layer.names_table(link.parent) and link.parent not in used_tables(layer, {**form, "column": table}) \
                and layer.table_compacts[link.parent] not in layer.table_compacts[table]
            if (link in lines and not said) or parent:
                other = {**form, "operation": gm.DIFFERENT, "column": f"{table}.{link.column}"}
                (lead if parent else others).append(other)
    elif operation == gm.DIFFERENT:
        for link in layer.parents(table):
            if f"{table}.{link.column}" == form["column"] and not said and not form["filters"] \
                    and not form["split"] and not form["year"]:
                others.append({**form, "operation": gm.ROWS, "column": link.parent})
    elif operation in _ADDING and not form.get("per") and not said:
        for link in lines:
            other = {**form, "per": link.parent}
            (lead if layer.names_table(link.parent) else others).append(other)
    marks_columns = {f["column"] for f in form["filters"]
                     if not (_says_value(layer, f["value"]) or f["value"] in layer.numbers
                             or layer.names_column(f["column"]))}
    if marks_columns:
        others.append({**form, "filters": [f for f in form["filters"] if f["column"] not in marks_columns]})
    if form["year"] and not _period_said(layer, form["year"], form["month"]):
        others.append({**form, "year": 0, "month": 0})
    columns_of = {d.id: f"{d.table}.{d.column}" for d in layer.catalogue.model.dimensions}
    for place, item in enumerate(form["filters"]):  # the same value stored in another column
        if layer.names_column(item["column"]):
            continue
        chosen = layer.table_of(item["column"])
        for dimension, value in layer.values:
            column = columns_of.get(dimension, dimension)
            if value.casefold() == item["value"].casefold() and column != item["column"] and column in layer.shown \
                    and not (layer.names_table(chosen) and not layer.names_table(layer.table_of(column))):
                filters = [dict(f) for f in form["filters"]]
                filters[place]["column"] = column
                others.append({**form, "filters": filters})
    for _word, kind, what in unused(layer, form):
        if kind == "number":
            day = _day_reading(layer, form, what)
            if day is not None:
                lead.append(day)
        elif kind == "value":
            value = _word
            if what not in {f["column"] for f in form["filters"]}:
                lead.append({**form, "filters": [*form["filters"], {"column": what, "value": value, "op": "="}]})
        elif kind == "column":
            found = layer.raw.get(what)
            if found is not None and str(found.column_type).split("(")[0].strip().lower() in ("bit", "bool", "boolean"):
                lead.append({**form, "filters": [*form["filters"], {"column": what, "value": "1", "op": "="}]})
        elif kind == "table" and operation == gm.ROWS:
            for link in layer.parents(what):
                if link.parent == table:
                    others.append({**form, "operation": gm.DIFFERENT, "column": f"{what}.{link.column}"})
    out: list[dict[str, Any]] = []
    for item in (*lead, first, *others):
        if item not in out:
            out.append(item)
    return out


@dataclass(frozen=True)
class Reading:
    form: dict[str, Any]
    joins: tuple[tuple[str, str, str, str], ...]
    sentence: str
    marks: tuple[str, ...]


@dataclass
class _Pending:
    question: str
    access: Any
    mark: str
    shown: dict[str, Reading] = field(default_factory=dict)  # button text -> reading
    sql: str = ""


class ConfirmWay:
    def __init__(self, engine: Any, way: plan_way.PlanWay) -> None:
        self.engine, self.way = engine, way
        self._pending: collections.OrderedDict[tuple[str, str], _Pending] = collections.OrderedDict()
        self._confirmed: collections.OrderedDict[tuple[str, str], tuple[str, str, dict[str, Any]]] = collections.OrderedDict()
        self._periods: dict[tuple[str, str], dict[str, str]] = {}
        self.last: dict[tuple[str, str], dict[str, Any]] = {}  # what the last turn read (tests and measurement)

    def on(self) -> bool:
        return str(self.way._ai("confirm_way", "confirm_way")) == "on"  # noqa: SLF001

    def forget(self, principal_id: str, conversation_id: str) -> None:
        self._pending.pop((principal_id, conversation_id), None)
        self._confirmed.pop((principal_id, conversation_id), None)

    def _keep(self, store: "collections.OrderedDict[Any, Any]", key: Any, value: Any) -> None:
        store[key] = value
        while len(store) > int(self.engine._service.engine_setting("app_main", "release_records_max")):  # noqa: SLF001
            store.popitem(last=False)

    def _set(self, key: str) -> int:
        return int(self.way._set(key))  # noqa: SLF001

    # ---- a click --------------------------------------------------------------------------------------------------------

    def clicked(self, question: str, principal_id: str, conversation_id: str) -> Any:
        key = (principal_id, conversation_id)
        pending = self._pending.pop(key, None)
        word = question.strip()
        if pending is None:
            return None
        if word == get_message("CONFIRM-NONE"):
            return self._refuse(principal_id, "CONFIRM-NONE-REPLY")
        reading = pending.shown.get(word)
        if reading is None:
            return None
        e = self.engine
        if pending.access != e._ask_back._access(principal_id):  # noqa: SLF001 - rights changed: the buttons are gone
            return None
        if pending.mark != plan_way._mark(e.catalogue_now()):  # noqa: SLF001 - the layer changed: read anew, no number
            return self._refuse(principal_id, "PLAN-SAY-CHANGED")
        e._tls.asked = pending.question  # noqa: SLF001
        return self._figure(principal_id, key, pending.question, reading, pending.sql)

    def _figure(self, principal_id: str, key: tuple[str, str], question: str, reading: Reading, sql: str) -> Any:
        e = self.engine
        e._tls.catalogue = None  # noqa: SLF001
        calculation = e.calculate(reading.form, principal_id, reading.joins)
        out = calculation.answer
        self.last[key] = {**self.last.get(key, {}), "form": reading.form, "rows": calculation.rows, "sentence": reading.sentence}
        if out.message_id is None:
            self._keep(self._confirmed, key, (question, sql, reading.form))
            return replace(out, read_note=reading.sentence)
        return out

    def _refuse(self, principal_id: str, message_id: str, **fields: str) -> Any:
        from autorag.engine.answer_engine import Answer, _Call

        e = self.engine
        out = e._worded(Answer(ar.REFUSAL, message_id=message_id, message=get_message(message_id, **fields)))  # noqa: SLF001
        e._record(principal_id, out, _Call())  # noqa: SLF001
        return out

    # ---- a question -----------------------------------------------------------------------------------------------------

    def _periods_of(self, catalogue: Any, entries: Sequence[Mapping[str, Any]], principal_id: str) -> dict[str, str]:
        key = (plan_way._mark(catalogue), principal_id)  # noqa: SLF001
        found = self._periods.get(key)
        if found is not None:
            return found
        e, found = self.engine, {}
        ready = getattr(catalogue.topic, "ready", None) if catalogue.topic is not None else None
        for entry in entries:
            if entry["kind"] != gm.TABLE or not entry.get("usual_date", entry.get("date")):
                continue
            date = str(entry.get("usual_date") or entry.get("date"))
            date = date if date.startswith(f"{entry['id']}.") else f"{entry['id']}.{date}"
            days = []
            if ready is not None:
                spans = ready.proven.get(ready.date_column_id, ())
                days = [min(s for s, _ in spans).isoformat(), max(x for _, x in spans).isoformat()] if spans else []
            else:
                e._tls.quiet = True  # noqa: SLF001 - a fact for the card, no answer to the person
                try:
                    for operation in (gm.OP_MIN, gm.OP_MAX):
                        e._tls.catalogue = None  # noqa: SLF001
                        got = e.calculate({"operation": operation, "column": date, "filters": [], "split": [],
                                           "year": 0, "month": 0, "top": 0}, principal_id)
                        if not got.answer.message_id and got.rows:
                            days.append(str(got.rows[0][1])[:10])
                finally:
                    e._tls.quiet = False  # noqa: SLF001
            if len(days) == 2:
                found[entry["id"]] = f"dates {days[0]} to {days[1]}"
        self._periods = {k: v for k, v in self._periods.items() if k[0] == key[0]}
        self._periods[key] = found
        return found

    def answer(self, question: str, principal_id: str, conversation_id: str, ai: Any) -> Any:
        """None: this way has nothing to say (no layer); the app's other way answers."""
        e, key = self.engine, (principal_id, conversation_id)
        self._pending.pop(key, None)
        self.last.pop(key, None)
        catalogue = e.catalogue_now()
        if not catalogue.entries:
            return None
        e._tls.catalogue, e._tls.ask_members = catalogue, None  # noqa: SLF001
        entries = self.way._listing(catalogue, principal_id)  # noqa: SLF001
        today = e._wall().date()  # noqa: SLF001
        dated = plan_way.dated(question, today, first=True)
        values = self.way._values(catalogue, entries, dated, principal_id)  # noqa: SLF001
        marker = vs.QUESTION.set(dated)
        try:
            members = e._ask_back._members(principal_id)  # noqa: SLF001
        finally:
            vs.QUESTION.reset(marker)
        said = list(values)  # already (column id, value)
        layer = Layer(catalogue, entries, dated, said)
        if not layer.tables:
            return None
        periods = self._periods_of(catalogue, entries, principal_id)
        e._tls.catalogue = catalogue  # noqa: SLF001
        cards = Layer(catalogue, entries, dated, members).cards(ai.count_tokens, self._set("confirm_card_tokens"), periods)
        system = e._service.load_prompt("chat_notation_prompt") + "\n\nSCHEMA\n" + cards  # noqa: SLF001
        earlier = self._confirmed.get(key)
        lines = [f"EARLIER QUESTION: {earlier[0]}", f"EARLIER STATEMENT: {earlier[1]}"] if earlier else []
        lines.append(f"QUESTION: {dated}")
        if said:
            lines.append("STORED VALUES IN THE QUESTION: " + "; ".join(f"'{v}' = {c}" for c, v in said))
        user = "\n".join(lines)
        reply = self._ask(ai, user, principal_id, system)
        if reply is None:
            return None
        made = self._read(layer, reply)
        first = (reply, made[1] if made[0] == "refused" else "")
        for _again in range(self._set("confirm_repairs")):
            if made[0] != "refused":
                break
            again = self._ask(ai, f"{user}\nYOUR STATEMENT: {reply}\nThe program cannot calculate it: {made[1]}\n"
                                  "Write a corrected statement that keeps every condition of the question.",
                              principal_id, system)
            if again is None:
                break
            reply = again
            made = self._read(layer, reply)
        self.last[key] = {"reply": reply, "status": made[0], "first": first[0], "first_why": first[1]}
        if made[0] == "plan":
            return self._offer(layer, question, principal_id, key, made[1], made[2], reply,
                               earlier[2] if earlier else None)
        if made[0] == "CLARIFY":
            return self._ask_which(layer, question, principal_id, key)
        if made[0] == "MISSING":
            return self._refuse(principal_id, "CONFIRM-MISSING")
        return self._refuse(principal_id, "CONFIRM-UNSUPPORTED", reason=made[1])

    def _ask(self, ai: Any, user: str, principal_id: str, system: str) -> str | None:
        got = ai.plan_form(user, principal_id, system_prompt=system, schema=_SCHEMA, think=False,
                           seconds=self._set("confirm_model_seconds"), max_tokens=self._set("confirm_out_tokens"),
                           schema_name="statement", free_text="reply")
        return str(got["reply"]) if got and got.get("reply") else None

    def _read(self, layer: Layer, reply: str) -> tuple[str, Any, Any]:
        """("plan", form, joins) | ("refused", why, "") | (a status of the model, "", "")."""
        text = re.sub(r"<think>.*?</think>", " ", reply, flags=re.DOTALL).strip().strip("`").strip()
        status = re.match(rf"({'|'.join(STATUSES)})\s*:", text, re.IGNORECASE)
        if status:
            return status.group(1).upper(), "", ""
        start = re.search(r"\bSELECT\b", text, re.IGNORECASE)
        if not start:
            return "refused", get_message("CONFIRM-NO-STATEMENT"), ""
        sql = text[start.start():].split("```")[0].split(";")[0].strip()
        table = re.search(r"\bFROM\s+((?:\"[^\"]+\"|\[[^\]]+\]|`[^`]+`|[\w.]+))", sql, re.IGNORECASE)
        card = layer.relation(table.group(1) if table else "")
        translated = sql_notation.translate(sql, card, max_chars=len(sql))
        if not translated.accepted:
            return "refused", translated.refusal.sentence, ""
        return "plan", _form(translated.plan), translated.joins

    def _reading(self, layer: Layer, form: dict[str, Any], joins: Any, confirmed: Mapping[str, Any] | None,
                 principal_id: str) -> Reading | None:
        """None: the layer or the person's rights do not allow this plan; it is then never offered."""
        e = self.engine
        e._tls.catalogue = layer.catalogue  # noqa: SLF001
        try:
            plan = cg.read_plan(form)
            e._plan_rights(layer.catalogue, plan, principal_id)  # noqa: SLF001
            cg.prepare(layer.catalogue, plan, operation_words=plan.operation)
        except cg.Refused:
            return None
        marks = tuple(assumed(layer, form, confirmed))
        sentence = f"{qp.plan_words(form, layer.entries)} ({layer.row_words(layer.table_of(form['column']))})"
        if marks:
            sentence = f"{sentence}. {get_message('CONFIRM-ASSUMED', what='; '.join(marks))}"
        return Reading(form, tuple(joins), sentence, marks)

    def _offer(self, layer: Layer, question: str, principal_id: str, key: tuple[str, str], form: dict[str, Any],
               joins: Any, reply: str, confirmed: Mapping[str, Any] | None) -> Any:
        found = [r for r in (self._reading(layer, f, joins, confirmed, principal_id) for f in readings(layer, form))
                 if r is not None]
        if not any(r.form == form for r in found):  # the model's own plan is refused: say the true reason, no substitute
            e = self.engine
            e._tls.catalogue = None  # noqa: SLF001
            out = e.calculate(form, principal_id, joins).answer
            if out.message_id:
                return out
        if not found:
            return self._refuse(principal_id, "CONFIRM-UNSURE")
        if len(found) == 1 and not found[0].marks:
            return self._figure(principal_id, key, question, found[0], reply)
        return self._buttons(principal_id, key, question, found[: self._set("confirm_choices")], reply,
                             get_message("CONFIRM-ASK"))

    def _ask_which(self, layer: Layer, question: str, principal_id: str, key: tuple[str, str]) -> Any:
        """The model cannot tell what is meant: up to three calculations out of the layer that the question names."""
        note = get_message("CONFIRM-M-UNSURE")
        forms: list[dict[str, Any]] = []
        blank = {"filters": [], "split": [], "year": 0, "month": 0, "top": 0}
        for identifier, shown in layer.shown.items():
            if shown["kind"] == gm.COLUMN and gm.OP_SUM in shown["operations"] and layer.names_column(identifier):
                forms.append({"operation": gm.OP_SUM, "column": identifier, **blank})
        forms += [{"operation": gm.ROWS, "column": t, **blank} for t in layer.tables if layer.names_table(t)]
        narrowed = []
        for form in forms:
            home = layer.table_of(form["column"])
            near = {home, *(k.parent for k in layer.parents(home))}
            for column, value in layer.values:
                if column in layer.shown and layer.table_of(column) in near:
                    narrowed.append({**form, "filters": [{"column": column, "value": value, "op": "="}]})
        found = [r for r in (self._reading(layer, f, (), None, principal_id) for f in [*narrowed, *forms])
                 if r is not None]
        found = [r if r.marks else replace(r, marks=(note,), sentence=f"{r.sentence}. {get_message('CONFIRM-ASSUMED', what=note)}")
                 for r in found]
        if not found:
            return self._refuse(principal_id, "CONFIRM-UNSURE")
        return self._buttons(principal_id, key, question, found[: self._set("confirm_choices")], "",
                             get_message("CONFIRM-CLARIFY"))

    def _buttons(self, principal_id: str, key: tuple[str, str], question: str, found: Sequence[Reading], sql: str,
                 text: str) -> Any:
        from autorag.engine.answer_engine import Answer, _Call

        e = self.engine
        catalogue = e.catalogue_now()
        pending = _Pending(question, e._ask_back._access(principal_id), plan_way._mark(catalogue),  # noqa: SLF001
                           {r.sentence: r for r in found}, sql)
        self._keep(self._pending, key, pending)
        none = get_message("CONFIRM-NONE")
        buttons = tuple(ask_back.Choice(s, s) for s in pending.shown) + (ask_back.Choice(none, none),)
        resources = []
        for reading in found:
            names = cg.named_columns(catalogue, cg.read_plan(reading.form))
            resources += [p + (f"/{c}" if c else "") for t, c in names for p in mb.table_paths((t,), catalogue.source_id)]
        out = Answer(ar.METRIC, message_id=plan_way.ASK, message=text, choices=buttons,
                     resources=tuple(dict.fromkeys(resources)))
        self.last[key] = {**self.last.get(key, {}), "offered": list(pending.shown.values())}
        e._record(principal_id, out, _Call(), {"plan_shown": True})  # noqa: SLF001
        return e._hidden_now_pass(out)  # noqa: SLF001
