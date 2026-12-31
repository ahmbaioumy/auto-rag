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
import difflib
import logging
import os
import re
import time
from decimal import Decimal
from pathlib import Path
from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Sequence

import sqlglot
from sqlglot import exp

from autorag.engine import answer_router as ar
from autorag.engine import answer_verifier as av
from autorag.engine import condition_basis as basis
from autorag.engine import reading_order
from autorag.engine import ask_back, build_examples, compound, language, plan_list, plan_way, sql_notation
from autorag.engine import catalogue as cg
from autorag.engine import shown_units
from autorag.engine import generated_measures as gm
from autorag.engine import policy_gate as pg
from autorag.engine import shapes
from autorag.engine import metric_builder as mb
from autorag.engine import question_plan as qp
from autorag.engine import value_store as vs
from autorag.engine.config import SETTINGS_FILE, get_message
from autorag.tools.config_loader import shared_yaml

_EXAMPLE_TEXTS = Path(__file__).resolve().parents[1] / "ui" / "core_settings_texts.yaml"
STATUSES = ("CLARIFY", "MISSING", "UNSUPPORTED", "ANSWER")
_SCHEMA = {"type": "object", "properties": {"reply": {"type": "string", "maxLength": 1500}}, "required": ["reply"],
           "additionalProperties": False}
_TOKEN = re.compile(r"[^\W_]+")
_YES_NO = frozenset({"0", "1", "true", "false", "y", "n", "yes", "no", "t", "f"})
_ADDING = frozenset({gm.OP_AVG, gm.OP_MIN, gm.OP_MAX})
# a statement refused for one of these asks for a right the layer does not give or a calculation the app does not have:
# another try of the model cannot bring either. Every other refusal is a fault of writing or naming and is tried again.
_NO_RETRY = frozenset({"operation_not_approved", "nullable_count", "bad_type", "empty_link", "empty_dates", "open_month",
                       "over_parts"})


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


def _log_refused(statement: str, code: str) -> None:
    """A statement the notation refused: its reason and the kinds of its parts, so the cause can be read. No words, no names."""
    try:
        nodes = list(sqlglot.parse_one(statement, read="sqlite").walk())
        parts = " ".join(sorted({type(node).__name__ for node in nodes}))
        # a function the notation does not know is only "Anonymous": its name says which one the AI wrote
        calls = " ".join(sorted({str(node.this)[:30] for node in nodes if isinstance(node, exp.Anonymous)}))
    except sqlglot.errors.SqlglotError:
        parts, calls = "unreadable", ""
    logging.getLogger(__name__).warning("statement_refused code=%s parts=%s calls=%s", code, parts, calls)


class Layer:
    """What the person may see of the layer: tables, columns, links; and which of their names a question says."""

    def __init__(self, catalogue: Any, entries: Sequence[Mapping[str, Any]], question: str,
                 values: Sequence[tuple[str, str]] = (), members: Sequence[tuple[str, str]] = ()) -> None:
        self.catalogue, self.entries, self.question, self.values = catalogue, entries, question, list(values)
        self.members = list(members)  # every stored value the person may see (not only those the question holds)
        self.raw = {e.id: e for e in catalogue.entries}
        self.shown = {e["id"]: e for e in entries}
        self.tables = {e["id"]: e for e in entries if e["kind"] == gm.TABLE}
        self.links = [Link(k.child_table, k.child_column, k.parent_table, k.parent_column,
                           not k.orphans and not k.noted)
                      for k in catalogue.model.links
                      if k.accepted and not k.private and k.child_table in self.tables and k.parent_table in self.tables]
        self.composites = [k for k in catalogue.model.composites
                           if k.child_table in self.tables and k.parent_table in self.tables]
        words = [stem(w) for w in _TOKEN.findall(question)]
        self.said = set(words) | {a + b for a, b in zip(words, words[1:])}
        self.numbers = set(re.findall(r"\d+(?:\.\d+)?", question))
        lang = language.load()  # numbers written as words, of the app's own language file ("one" is also no number)
        for word in (w.casefold() for w in _TOKEN.findall(question)):
            if word in lang.units[2:]:
                self.numbers.add(str(lang.units.index(word)))
            elif word in lang.tens:
                self.numbers.add(str((lang.tens.index(word) + 2) * 10))
        self.table_compacts = {t: "".join(name_stems(t)) for t in self.tables}

    def kept_in_parts(self) -> dict[str, list[str]]:
        """Tables with the same columns and a common word of their names are one table kept in parts: name -> table ids."""
        alike: dict[frozenset, list[str]] = {}
        for table in self.tables:
            columns = frozenset((e.column, str(e.column_type).lower()) for e in self.catalogue.entries
                                if e.table == table and e.kind == gm.COLUMN)
            if len(columns) >= 3:
                alike.setdefault(columns, []).append(table)
        out: dict[str, list[str]] = {}
        shorts = {t.rsplit(".", 1)[-1].casefold() for t in self.tables}
        for members in alike.values():
            if len(members) < 2:
                continue
            words = [[w.casefold() for w in gm.words_of(t.rsplit(".", 1)[-1])] for t in members]
            name = "_".join(w for w in words[0] if all(w in other for other in words[1:]))
            if name and name not in shorts:
                out[name] = members
        return out

    def stored(self, column: str) -> list[str]:
        """The stored values of one column that the person may see."""
        columns_of = {d.id: f"{d.table}.{d.column}" for d in self.catalogue.model.dimensions}
        return list(dict.fromkeys(v for d, v in (*self.members, *self.values) if columns_of.get(d, d) == column))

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
        ends = [(end, column) for k in self.composites for c, p in k.pairs()
                for end, column in ((k.child_table, c), (k.parent_table, p))]
        for link in self.links:  # also a key the layer hides (few values): joined over, never shown, grouped or counted
            ends += [(link.child, link.column), (link.parent, link.parent_column)]
        for end, column in ends:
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
                    entity_key=key.id if key is not None and key.id != identifier
                    and not any(k.parent_table == table for k in self.composites) else ""))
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
        several = tuple((k.child_table, tuple(c for c, _ in k.pairs()), k.parent_table, tuple(p for _, p in k.pairs()))
                        for k in self.composites)
        return sql_notation.Relation(found[0], tuple(columns), grain(found[0]), links, found[0], others, several)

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
        topic = getattr(self.catalogue, "topic", None)
        for c in columns:  # an id of the published table with an approved list of names
            entry = self.raw.get(c.id)
            found = cg.name_column(self.catalogue, self.raw, entry) if entry is not None and topic is not None else None
            if found is not None and found.id in self.shown:
                keys[c.id] = found.id
        pointing = {f"{link.child}.{link.column}" for link in self.links}
        for table, name in said.items():
            key = cg._naming_key(self.catalogue, self.raw, table)  # noqa: SLF001
            if key is None or key.id in pointing:  # a number that points at another thing names that thing, not this row
                continue
            keys[key.id] = name
            for link in self.links:
                if link.parent == table and link.whole and f"{table}.{link.parent_column}" == key.id:
                    keys[f"{link.child}.{link.column}"] = name
        return [replace(c, named_by=keys[c.id]) if c.id in keys and keys[c.id] != c.id else c for c in columns]

    def card(self, table: str, examples: Mapping[str, Sequence[str]], periods: Mapping[str, str],
             turned: bool = False) -> str:
        parts = []
        columns = list(self.columns(table))
        for identifier in columns[::-1] if turned else columns:
            entry = self.raw.get(identifier)
            column = identifier[len(table) + 1:]
            if entry is None or identifier not in self.shown:
                parts.append(f'"{column}"')
                continue
            said = f'"{column}" {str(entry.column_type or "TEXT").upper()}'
            if entry.unit:
                said += f" [{entry.unit}]"
            if entry.meaning and entry.meaning_from in ("database", "ai", "learned", "admin"):
                said += f" -- {entry.meaning[:60]}"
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

    def cards(self, count: Any, budget: int, periods: Mapping[str, str], turned: bool = False,
              only: Any = None) -> str:
        """The tables that fit the question first (the app's own search), their linked tables next, up to the budget."""
        examples: dict[str, list[str]] = {}
        names = {d.id: f"{d.table}.{d.column}" for d in self.catalogue.model.dimensions}
        for dimension, value in self.values:
            if len(value) <= 30:
                examples.setdefault(names.get(dimension, dimension), []).append(value)
        examples = {column: sorted(set(found))[:4] for column, found in examples.items()}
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
        parts = self.kept_in_parts()
        later = {t for members in parts.values() for t in members[1:]}
        whole_of = {members[0]: (name, members) for name, members in parts.items()}
        order = dict.fromkeys(next((m[0] for m in parts.values() if t in m), t) for t in order)
        chosen: list[str] = []
        blocks: dict[str, str] = {}
        if only:
            order = dict.fromkeys(t for t in order if set(whole_of.get(t, ("", [t]))[1]) & only)
        for table in order:
            block = self.card(table, examples, periods, turned)
            if table in whole_of:
                name, members = whole_of[table]
                said = ", ".join(f'"{m.split(".")[-1]}"' for m in members)
                block = block.replace(f'TABLE "{table.split(".")[-1]}" (', f'TABLE "{name}" (all rows of {said} together; '
                                      "one of these names instead selects that part alone; ", 1)
            if chosen and count("\n".join([*(blocks[t] for t in chosen), block])) > budget:
                continue
            chosen.append(table)
            blocks[table] = block
        chosen = [t for t in self.tables if t in blocks]  # the layer's own order: the same start for the model's cache
        called = {t: (whole_of[t][0] if t in whole_of else t.split(".")[-1]) for t in blocks}
        links = [f'"{called[k.child]}"."{k.column}" = "{called[k.parent]}"."{k.parent_column}"'
                 for k in self.links if k.child in blocks and k.parent in blocks and k.child not in later
                 and k.parent not in later]
        links += [" AND ".join(f'"{called[k.child_table]}"."{c}" = "{called[k.parent_table]}"."{p}"' for c, p in k.pairs())
                  for k in self.composites if k.child_table in blocks and k.parent_table in blocks]
        if turned:  # the second reading: the same tables and links in another order
            chosen.reverse()
            links.reverse()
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
    if plan.things:
        form["things"] = True
    if plan.having:
        form["having"] = list(plan.having)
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
    """The value in the question, also in the other number ("cans" for Can, "plane" for Planes)."""
    forms = [value, f"{value}s", f"{value}es"]
    if len(value) >= 5 and value.casefold().endswith("s"):
        forms.append(value[:-1])
    return bool(language.phrase_spans(layer.question, forms))


def _near(one: str, other: str) -> bool:
    return difflib.SequenceMatcher(None, one.casefold(), other.casefold()).ratio() >= 0.9


def _slipped(layer: Layer, column: str, value: str) -> bool:
    """The question holds the value with a slip of the pen, and no other stored value of the column is as near."""
    words = _TOKEN.findall(layer.question)
    size = len(_TOKEN.findall(value))
    stored = layer.stored(column)
    if len(value) < 5 or not size or value.casefold() not in {v.casefold() for v in stored}:
        return False
    windows = [" ".join(words[at:at + size]) for at in range(len(words) - size + 1)]
    others = [v for v in stored if v.casefold() != value.casefold()]
    return any(_near(w, value) and not any(_near(w, v) for v in others) for w in windows)


def _meant(layer: Layer, column: str, value: str) -> str:
    """The stored value a filter value that is NOT stored is a slip for; "" when it is stored or nothing is near enough."""
    stored = layer.stored(column)
    if not stored or value.casefold() in {v.casefold() for v in stored}:
        return ""
    found = [v for v in stored if _near(v, value)]
    return found[0] if len(found) == 1 else ""


def _month_word(layer: Layer, value: str, form: Mapping[str, Any]) -> bool:
    """The value is the month the plan's period already stands for: one word cannot be both."""
    return bool(form.get("year") or form.get("from")) and value.casefold() in {m.casefold() for m in language.load().months} \
        and len(language.phrase_spans(layer.question, [value])) < 2


def _period_said(layer: Layer, year: int, month: int) -> bool:
    if year and str(year) not in layer.numbers:
        return False
    if month:
        name = language.load().months[month - 1]
        return bool(re.search(rf"(?<![\w-]){name}(?![\w-])", layer.question, re.IGNORECASE)) \
            or f"{year}-{month:02d}" in layer.question
    return True


def _condition_said(layer: Layer, form: Mapping[str, Any], item: Mapping[str, Any]) -> bool:
    """The question carries this condition: its value (also with a slip), its number, or the flag by its column."""
    column, value = item["column"], item["value"]
    if value.casefold() in _YES_NO and _is_yes_no(layer, column):
        return layer.names_column(column)
    if _month_word(layer, value, form):
        return False
    return _says_value(layer, value) or value in layer.numbers or _slipped(layer, column, value)


def _period_carried(layer: Layer, form: Mapping[str, Any]) -> bool:
    """The question carries the period of the plan (a plan without one carries it too)."""
    if form["year"] and not _period_said(layer, form["year"], form["month"]):
        return False
    return not form.get("from") or all(
        _day_said(layer, v) if len(v) > 7 else _period_said(layer, int(v[:4]), int(v[5:7]))
        for v in (form["from"], form["to"]))


def _limiting(layer: Layer, item: Mapping[str, Any]) -> tuple[str, ...]:
    """What may tie a condition to the question although its value is not said: it limits or denies ("not", "over"), or a
    word of the question starts like the column or the value ("alcohol" and alcoholic). Such a condition is never taken
    away for the first button."""
    op, value = item.get("op", "="), item["value"].casefold()
    if op != "=" or value in ("0", "false", "f", "n", "no"):
        return (f"{op} {value}",)
    names = (*layer.own_words(item["column"]), *(stem(w) for w in _TOKEN.findall(value)))
    return tuple(word for word in layer.said if any(len(os.path.commonprefix((word, name))) >= 5 for name in names))


def cleaned(layer: Layer, form: Mapping[str, Any], confirmed: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    """The plan without the conditions and the period that have no basis in the question or in what was confirmed before.
    None: everything has a basis, or one without is tied to words of the question and may not be taken away."""
    kept = confirmed or {}
    earlier = {(f["column"], f["value"], f.get("op", "=")) for f in kept.get("filters", ())}
    question = layer.question

    def evidence_of(target: str, said: bool) -> Any:
        return basis.Evidence.question_words(question, 0, len(question), target) if said else None

    conditions = tuple(basis.make_condition(
        item["column"], item.get("op", "="), item["value"],
        evidence_of(item["column"], (item["column"], item["value"], item.get("op", "=")) in earlier
                    or _condition_said(layer, form, item)), _limiting(layer, item)) for item in form["filters"])
    periods = ()
    if form["year"] or form.get("from"):
        said = _period_carried(layer, form) or all(kept.get(k) == form.get(k) for k in _PERIOD)
        periods = (basis.make_period_endpoint("span", period_words(form), evidence_of("period.span", said)),)
    result = basis.clean_unbased_conditions(basis.make_reading_facts(question, conditions, periods))
    if not result.cleaned or (len(result.facts.conditions), len(result.facts.periods)) == (len(conditions), len(periods)):
        return None
    left = {(c.target, c.operator, c.value) for c in result.facts.conditions}
    out = {**form, "filters": [f for f in form["filters"] if (f["column"], f.get("op", "="), f["value"]) in left]}
    if periods and not result.facts.periods:
        out.update(year=0, month=0)
        out.pop("from", None)
        out.pop("to", None)
    return out


def used_tables(layer: Layer, form: Mapping[str, Any]) -> set[str]:
    """The tables a plan reads or whose things it names (the key it groups by names the table above it)."""
    named = [form["column"], *(f["column"] for f in form["filters"]), *form["split"], form.get("per", "")]
    used = {layer.table_of(i) for i in named if i and i not in (cg.YEAR, cg.MONTH)}
    for link in layer.links:  # a key of a linked table is that table named
        if f"{link.child}.{link.column}" in named:
            used.add(link.parent)
    return used


def _is_yes_no(layer: Layer, column: str) -> bool:
    """A flag, whose "1" is said by naming the column. In any other column 0 or 1 is a number the question must hold."""
    entry = layer.raw.get(column)
    stored = layer.stored(column)
    return (entry is not None and entry.role == gm.R_YESNO) or bool(stored) and {v.casefold() for v in stored} <= _YES_NO


def assumed(layer: Layer, form: Mapping[str, Any], confirmed: Mapping[str, Any] | None = None,
            left_out: bool = True) -> list[str]:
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
    per = layer.raw.get(form.get("per", ""))
    if per is not None and per.kind == gm.COLUMN and form.get("per") != kept.get("per"):  # the things: named or said
        above = [k.parent for k in layer.parents(per.table) if k.column == per.column]
        if not (layer.names_column(per.id) or any(layer.names_table(p) for p in above)
                or (per.key_member and layer.names_table(per.table))):
            marks.append(get_message("CONFIRM-M-GROUP", column=title(per.id)))
    if form.get("having") and form["having"][1] not in layer.numbers and form["having"] != kept.get("having"):
        marks.append(get_message("CONFIRM-M-FILTER", column=title(per.id if per is not None else table),
                                 value=cg.shown(form["having"][1], form["having"][0])))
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
    when = form.get("date", "")  # the thing has a date of its own AND dated records point at it: which date is meant is open
    if (form["year"] or form.get("from")) and when != kept.get("date") and layer.table_of(when) == table \
            and not set(name_stems(when)) & set(name_stems(table)) and not layer.names_column(when) and any(
                e.role == gm.R_DATE and e.kind == gm.COLUMN and e.id in layer.shown
                for k in layer.links if k.parent == table and k.child != table
                for e in layer.catalogue.entries if e.table == k.child):
        marks.append(get_message("CONFIRM-M-DATE", name=title(when)))
    earlier = {(f["column"], f["value"], f.get("op", "=")) for f in kept.get("filters", ())}
    for item in form["filters"]:
        column, value = item["column"], item["value"]
        if (column, value, item.get("op", "=")) in earlier:
            continue
        if not _condition_said(layer, form, item):
            marks.append(get_message("CONFIRM-M-FILTER", column=title(column),
                                     value=cg.shown(value, item.get("op", "="))))
    same_period = kept and all(kept.get(k) == form.get(k) for k in ("year", "month", "from", "to"))
    if not same_period and not _period_carried(layer, form):
        marks.append(get_message("CONFIRM-M-PERIOD", period=f"{form['from']} .. {form['to']}" if form.get("from")
                                 else f"{form['year']}-{form['month']:02d}" if form["month"] else str(form["year"])))
    if form["operation"] in _ADDING and not form.get("per"):  # "per job" asked, taken over its single lines
        used = used_tables(layer, form)
        marks += [get_message("CONFIRM-M-UNUSED", word=layer.one(k.parent)) for k in layer.line_links(table)
                  if layer.names_table(k.parent) and k.parent not in used]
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
    if not left_out:
        return marks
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
        if stems & taken or not _says_value(layer, value) or column not in layer.shown or _month_word(layer, value, form):
            continue
        seen.add(low)
        found.append((value, "value", column))
    spoken_values = {stem(w) for value in (*values, *seen) for w in _TOKEN.findall(value)}
    compacts = [layer.table_compacts[t] for t in used if t in layer.table_compacts]

    def part_of_used(word: str) -> bool:
        return any(word in compact for compact in compacts)

    whole_parents = {k.parent for k in layer.links if k.whole and k.child == layer.table_of(form["column"])}
    spread = form["operation"] in (gm.OP_SUM, gm.OP_AVG, gm.OP_MIN, gm.OP_MAX)
    for table in layer.tables:
        if table not in used and not (spread and table in whole_parents) and layer.names_table(table) and not set(name_stems(table)) & (taken | spoken_values) \
                and not part_of_used(layer.table_compacts[table]):
            found.append((layer.title(table), "table", table))
    # a list of the source that is not in the layer and is named: what stands in the layer cannot be what was asked about
    for table in getattr(layer.catalogue, "absent_tables", ()):
        parts = name_stems(table.rsplit(".", 1)[-1])
        if parts and layer.names_table(table.rsplit(".", 1)[-1]) and not set(parts) & (taken | spoken_values) \
                and not part_of_used("".join(parts)):
            found.append((table.rsplit(".", 1)[-1], "table", table))
    reachable = set(used)
    for table in used:
        reachable |= {k.parent for k in layer.parents(table)}
    columns = [i for i, s in layer.shown.items() if s["kind"] == gm.COLUMN and i in layer.raw
               and layer.raw[i].kind == gm.COLUMN]
    # a column that a lookup copies into several tables ("zone label") is one name, not several
    holders = collections.Counter(w for w, _name in {(w, i.split(".", 1)[-1]) for i in columns for w in layer.own_words(i)})
    # the whole name of another column is said ("returned units"), of any table, and the plan reads something else
    for identifier in columns:
        parts = set(name_stems(layer.raw[identifier].column))
        if identifier not in named and len(parts) > 1 and parts <= layer.said and not parts <= taken \
                and not parts & spoken_values:
            found.append((str(layer.shown[identifier]["name"]), "column", identifier))
            taken |= parts
    tables = {w for t in layer.tables for w in name_stems(t)}
    # four letters of the word as it is written: the stem of "zone" is shorter than the word
    long = {stem(w) for w in _TOKEN.findall(layer.question) if len(w) >= 4}
    for identifier, shown in layer.shown.items():
        if shown["kind"] != gm.COLUMN or shown["table"] not in reachable or identifier in named:
            continue
        for word in layer.own_words(identifier):
            if (len(word) >= 4 or word in long) and word in layer.said and holders[word] <= 2 and word not in taken | tables | spoken_values \
                    and not part_of_used(word):
                found.append((str(shown["name"]), "column", identifier))
                taken.add(word)
                break
    used_numbers = {f["value"] for f in form["filters"]} | {str(form["year"]), str(form["top"])}
    used_numbers |= {str(v) for v in form.get("having", ())[1:]}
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


def _distances(layer: Layer, table: str) -> dict[str, int]:
    """How many links up each table stands from the counted one; a table that is not above it is not listed."""
    found = {table: 0}
    edge = [table]
    while edge:
        here = edge.pop(0)
        for link in layer.parents(here):
            if link.parent not in found:
                found[link.parent] = found[here] + 1
                edge.append(link.parent)
    return found


def day_readings(layer: Layer, form: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The plan with the day the question says and the statement left out."""
    found = [_day_reading(layer, form, what) for _w, kind, what in unused(layer, form) if kind == "number"]
    return [f for f in found if f is not None]


def readings(layer: Layer, form: Mapping[str, Any],
             confirmed: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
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
    # things with lines are counted while the lines are named: the lines may be what is meant
    of_things = form.get("per", "") if form.get("things") and not form.get("having") else \
        form["column"] if operation == gm.DIFFERENT else ""
    for link in lines:
        if f"{table}.{link.column}" == of_things and said and not form["split"] \
                and layer.table_compacts[table] not in layer.table_compacts[link.parent] \
                and layer.table_compacts[link.parent] not in layer.table_compacts[table]:
            other = {k: v for k, v in form.items() if k not in ("per", "things")}
            other.update(operation=gm.ROWS, column=table)
            asked = [stem(w) for w in _TOKEN.findall(layer.question)]
            first_at = [min((at for at, w in enumerate(asked) if w in name_stems(t)), default=len(asked))
                        for t in (table, link.parent)]
            (lead if first_at[0] < first_at[1] else others).append(other)
    if form.get("things"):
        pass  # a number of things has no other reading of this kind
    elif operation == gm.ROWS:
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
    elif operation in _ADDING and not form.get("per"):
        for link in lines:
            other = {**form, "per": link.parent}
            if layer.names_table(link.parent) and link.parent not in used_tables(layer, form):
                lead.append(other)
            elif not said:
                others.append(other)
    marks_columns = {f["column"] for f in form["filters"]
                     if not (_says_value(layer, f["value"]) or f["value"] in layer.numbers
                             or layer.names_column(f["column"]) or _slipped(layer, f["column"], f["value"]))}
    for place, item in enumerate(form["filters"]):  # a value that is not stored and one stored value is a slip away
        meant = _meant(layer, item["column"], item["value"])
        if meant:
            filters = [dict(f) for f in form["filters"]]
            filters[place]["value"] = meant
            lead.append({**form, "filters": filters})
    for product in layer.catalogue.entries:  # the price of one piece: also times how many pieces
        if product.kind == gm.PRODUCT and product.id in layer.shown and len(product.parts) == 2 \
                and product.table == table and form["column"] == f"{table}.{product.parts[0][0]}":
            others.append({**form, "column": product.id})
    if marks_columns:
        others.append({**form, "filters": [f for f in form["filters"] if f["column"] not in marks_columns]})
    if form["year"] and not _period_said(layer, form["year"], form["month"]):
        others.append({**form, "year": 0, "month": 0})
    columns_of = {d.id: f"{d.table}.{d.column}" for d in layer.catalogue.model.dimensions}
    for place, item in enumerate(form["filters"]):  # the same value stored in another column
        if layer.names_column(item["column"]):
            continue
        chosen = layer.table_of(item["column"])
        near = _distances(layer, table)
        for dimension, value in layer.values:
            column = columns_of.get(dimension, dimension)
            if value.casefold() == item["value"].casefold() and column != item["column"] and column in layer.shown \
                    and near.get(layer.table_of(column), 99) <= near.get(chosen, 99) \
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
            if found is not None and found.role == gm.R_DATE and (form["year"] or form.get("from")):
                lead.append({**form, "date": what})  # the date the question names, not the one the model took
            if found is not None and str(found.column_type).split("(")[0].strip().lower() in ("bit", "bool", "boolean"):
                lead.append({**form, "filters": [*form["filters"], {"column": what, "value": "1", "op": "="}]})
        elif kind == "table" and operation == gm.ROWS:
            for link in layer.parents(what):
                if link.parent == table:
                    others.append({**form, "operation": gm.DIFFERENT, "column": f"{what}.{link.column}"})
    bare = cleaned(layer, form, confirmed)
    if bare is not None:
        others.append(bare)
    out: list[dict[str, Any]] = []
    for item in (*lead, first, *others):
        if item not in out:
            out.append(item)
    return out


def _may_hold(layer: Layer, form: Mapping[str, Any]) -> bool:
    """False: a value the plan asks for is not stored in that column of this part, so the part adds nothing."""
    for item in form["filters"]:
        stored = layer.stored(item["column"])
        if item.get("op", "=") == "=" and stored and item["value"].casefold() not in {v.casefold() for v in stored}:
            return False
    return True


def _all_named(layer: Layer) -> bool:
    """Every word of the question is a name of a table or column, or a stored value."""
    words = [w for w in _TOKEN.findall(layer.question) if len(w) >= 3]
    names = {s for t in layer.tables for s in name_stems(t)}
    names |= {s for i in layer.shown if i in layer.raw and layer.raw[i].kind == gm.COLUMN for s in layer.own_words(i)}
    names |= {stem(w) for _d, value in layer.values for w in _TOKEN.findall(value)}
    return bool(words) and len(words) <= 4 and all(stem(w) in names for w in words)


def _explained(layer: Layer, statements: Sequence[tuple[Mapping[str, Any], Any]], closed: Sequence[str]) -> bool:
    """Every word of the question that also names protected information is a word of an open table or column that the
    plan really uses (the thing counted, a condition, a group), or of the one row of such a table."""
    said: set[str] = set()
    for form, _joins in statements:
        named = [form["column"], *(f["column"] for f in form["filters"]), *form["split"], form.get("per", "")]
        tables = used_tables(layer, form)
        tables |= {k.parent for t in tuple(tables) for k in layer.parents(t)}
        for table in tables:
            said |= set(name_stems(table)) | {stem(w) for w in _TOKEN.findall(layer.row_words(table))}
        for identifier in named:
            if identifier in layer.raw:
                said |= set(name_stems(identifier))
                said |= {stem(w) for w in _TOKEN.findall(str(layer.shown.get(identifier, {}).get("name", "")))}
        said |= {stem(w) for f in form["filters"] for w in _TOKEN.findall(f["value"])}
    compacts = [layer.table_compacts[t] for form, _ in statements for t in used_tables(layer, form)
                if t in layer.table_compacts]
    return all(stem(word) in said or (len(stem(word)) >= 4 and any(stem(word) in c for c in compacts)) for word in closed)


def _reseated(layer: Layer, statement: str) -> str:
    """A column written for a table that does not hold it: taken from the one table above, over its link."""
    columns = {t.rsplit(".", 1)[-1]: {c[len(t) + 1:] for c in layer.columns(t)} for t in layer.tables}
    links = [(k.child.rsplit(".", 1)[-1], k.column, k.parent.rsplit(".", 1)[-1], k.parent_column) for k in layer.links]
    return compound.reseated(statement, columns, links)


def _priced(layer: Layer, statement: str) -> str:
    """A price of one piece added up: written as the price times how many, which the layer holds as one figure. The
    question does not say "times": the reading is marked and waits for a click."""
    for product in layer.catalogue.entries:
        if product.kind == gm.PRODUCT and product.id in layer.shown and len(product.parts) == 2:
            one, two = (name for name, _ in product.parts)
            found = re.search(rf"\bSUM\(\s*(\w+\.)?\"?{re.escape(one)}\"?\s*\)", statement, re.IGNORECASE)
            if found:
                alias = found.group(1) or ""
                return f'{statement[:found.start()]}SUM({alias}"{one}" * {alias}"{two}"){statement[found.end():]}'
    return ""


@dataclass(frozen=True)
class Reading:
    form: dict[str, Any]
    joins: tuple[tuple[str, str, str, str], ...]
    sentence: str
    marks: tuple[str, ...]
    kind: str = compound.ONE
    parts: tuple[tuple[dict[str, Any], tuple], ...] = ()  # (plan, joins) of each statement of the other kinds
    top: int = 0
    low: bool = False
    plain: str = ""  # the first line a person reads; "" = only the full sentence says it safely


_PERIOD = ("year", "month", "from", "to")


def plain_line(layer: Layer, form: Mapping[str, Any], marks: Sequence[str]) -> str:
    """`question_plan.plain_words` where nothing beside the sentence could change the number: every name of the question
    is used, the date is not in doubt, and a list whose rows are not things is not counted or averaged."""
    date_in_doubt = get_message("CONFIRM-M-DATE", name="\x00").partition("\x00")[0]
    if unused(layer, form) or any(m.startswith(date_in_doubt) for m in marks):
        return ""
    table = layer.table_of(form["column"])
    if form["operation"] in (gm.ROWS, gm.OP_AVG, gm.DIFFERENT) \
            and layer.row_words(table) != get_message("CONFIRM-ROW-ONE", table=layer.title(table), one=layer.one(table)):
        return ""
    return qp.plain_words(form, layer.entries)


# ---- the order of the buttons -----------------------------------------------------------------------------------------------

def evidence(layer: Layer, reading: Reading) -> tuple[int, int]:
    """Less is better: names of the question the reading leaves unused, then parts it assumes."""
    return len(unused(layer, reading.form)), len(reading.marks)


def other_date(layer: Layer, form: Mapping[str, Any]) -> bool:
    """The question names a date column and the period of the plan is read from another one."""
    if not (form["year"] or form.get("from")):
        return False
    return any(kind == "column" and what in layer.raw and layer.raw[what].role == gm.R_DATE
               for _word, kind, what in unused(layer, form))


def ordered(layer: Layer, found: Sequence[Reading], form: Mapping[str, Any],
            read: Sequence[Reading] = ()) -> tuple[list[Reading], bool]:
    """(the buttons in order, whether the first of them may stand first). `form`: the plan of the first reading; `read`:
    what the two readings gave, one entry twice = they agree. Two readings that differ are both asked about and neither
    stands first. The same reading twice stands first, unless the layer puts another one before it that carries the
    question at least as well: with less left open that one stands first, with as much nothing does."""
    out, first_ok = list(found), True
    if len(read) == 2 and read[0].form != read[1].form:
        out, first_ok = [*read, *(r for r in found if r not in read)], False
    elif len(read) == 2:
        mine = read[0]
        if out[0].form != form and evidence(layer, out[0]) <= evidence(layer, mine):
            first_ok = evidence(layer, out[0]) < evidence(layer, mine)
        else:
            out = [mine, *(r for r in found if r != mine)]
    return out, first_ok and bool(out) and not other_date(layer, out[0].form)


def _described(layer: Layer, reading: Reading, unbased: bool) -> reading_order.Reading:
    """One reading for the rule of the first button: what it calculates, its conditions and period, and what of the
    question it leaves out."""
    form = reading.form
    dated = bool(form["year"] or form.get("from")) and (not unbased or _period_carried(layer, form))
    conditions = [reading_order.make_condition_description(
        f["column"], f.get("op", "="), f["value"], not unbased or _condition_said(layer, form, f))
        for f in form["filters"]]
    if form["year"] or form.get("from"):
        conditions.append(reading_order.make_condition_description(
            "period", "=", period_words(form), not unbased or _period_carried(layer, form)))
    return reading_order.make_reading(
        reading.sentence, form["operation"], form["column"], str(form.get("per", "")),
        date=str(form.get("date", "")) if dated else "", conditions=tuple(conditions),  # a period nobody said has no date
        groups=(*form["split"], str(form["top"]), str(form.get("low", "")), str(form.get("having", ""))),
        contradictions=tuple(word for word, _kind, _what in unused(layer, form)),
        unbased_conditions=tuple(c.target for c in conditions if not c.has_basis))


def _parts(form: Mapping[str, Any]) -> int:
    """How many conditions a plan holds, its period counted as one."""
    return len(form["filters"]) + bool(form["year"] or form.get("from"))


def beyond(layer: Layer, form: Mapping[str, Any], calculation_words: Sequence[str] = ()) -> list[str]:
    """Words of the question that no part of this reading explains: not a word of the language file, not a word for a
    calculation, not the name of a table, column or value the reading uses. Something said may be missing from it."""
    named = [form["column"], *(f["column"] for f in form["filters"]), *form["split"], form.get("per", ""),
             form.get("date", "")]
    said = [str(f["value"]) for f in form["filters"]]
    for table in used_tables(layer, form):
        said += [" ".join(name_stems(table)), layer.row_words(table), layer.title(table)]
    for identifier in named:
        if identifier in layer.raw:
            said += [identifier.rsplit(".", 1)[-1].replace("_", " "), str(layer.shown.get(identifier, {}).get("name", ""))]
            said += list(layer.own_words(identifier))
    taken = {stem(w) for phrase in said for w in _TOKEN.findall(phrase)}
    left = language.unused_words(layer.question, names=calculation_words).words
    return [w for w in left if stem(w) not in taken]


def first_rule(layer: Layer, found: Sequence[Reading], form: Mapping[str, Any],
               confirmed: Mapping[str, Any] | None = None,
               calculation_words: Sequence[str] = ()) -> tuple[list[Reading], bool, str]:
    """(the buttons in order, whether the first may stand first, why). The model's reading `form` gives way only when it
    stands first and (1) it holds exactly ONE condition or period nobody said and the same reading without it is
    allowed (several such parts: the model did not understand the question, and taking all of them away would show a total
    the person did not ask for), or (2) it leaves words of the
    question out and exactly one other reading is carried whole. Several such readings: a tie, none stands first."""
    out = list(found)
    model = next((r for r in out if r.form == form), None)
    if model is None or out[0] is not model:
        return out, True, "a reading of the app that takes up words of the question stands before the model's"
    bare_form = cleaned(layer, form, confirmed)
    bare = next((r for r in out if r.form == bare_form), None)
    if bare is not None and _parts(form) - _parts(bare.form) == 1 and len(unused(layer, bare.form)) <= len(unused(layer, form)):
        chosen = reading_order.choose_first((_described(layer, model, True), _described(layer, bare, False)))
        if chosen.first is not None and chosen.first.label == bare.sentence:
            if beyond(layer, bare.form, calculation_words):  # a word nothing explains: the condition may stand for it
                return out, False, "a word of the question stands for nothing without the condition"
            return [bare, *(r for r in out if r is not bare)], True, chosen.reason
    if unused(layer, form):
        whole = [r for r in out if r is not model and not r.marks and not unused(layer, r.form)]
        if whole:
            chosen = reading_order.choose_first([_described(layer, r, False) for r in (model, *whole)])
            if chosen.first is None:
                return out, False, chosen.reason
            first = next(r for r in (model, *whole) if r.sentence == chosen.first.label)
            return [first, *(r for r in out if r is not first)], True, chosen.reason
    return out, True, "the model's reading: nothing in the question or the layer speaks against it"


def difference_words(found: Sequence[Reading]) -> str:
    """What the first two readings differ in, in the app's words."""
    if len(found) < 2:
        return get_message("CONFIRM-D-DATE")
    one, two = found[0].form, found[1].form
    groups = (("CONFIRM-D-FIGURE", ("operation", "column", "things")), ("CONFIRM-D-FILTER", ("filters",)),
              ("CONFIRM-D-PERIOD", _PERIOD), ("CONFIRM-D-GROUP", ("per", "split", "having", "top", "low")))
    said = [get_message(message) for message, keys in groups if any(one.get(k) != two.get(k) for k in keys)]
    return ", ".join(said) or get_message("CONFIRM-D-FIGURE")


def period_words(form: Mapping[str, Any]) -> str:
    months = language.load().months

    def one(text: str) -> str:
        year, month, *day = text.split("-")
        return " ".join([*(str(int(d)) for d in day), months[int(month) - 1].capitalize(), year])

    if form.get("from"):
        first, last = one(form["from"]), one(form["to"])
        return first if first == last else f"{first} - {last}"
    if form["month"]:
        return one(f"{form['year']:04d}-{form['month']:02d}")
    return str(form["year"] or "")


def _start(form: Mapping[str, Any]) -> str:
    return str(form.get("from") or f"{form['year']:04d}-{form['month'] or 1:02d}")


def _per_row(layer: Any, sql: str) -> str:
    """Why the statement adds up or averages a column that is itself a result per row ("" = it does not): said as it is,
    the reader of statements only knows "not allowed"."""
    blocked: dict[tuple[str, str], Any] = {}
    for table in layer.tables:
        for identifier in layer.columns(table):
            entry = layer.raw.get(identifier)
            if entry is not None and entry.per_row:
                blocked[(table.split(".")[-1].casefold(), entry.column.casefold())] = entry
    if not blocked:
        return ""
    try:
        tree = sqlglot.parse_one(sql, read="sqlite")
    except sqlglot.errors.SqlglotError:
        return ""
    tables = {t.name.casefold() for t in tree.find_all(exp.Table)}
    for total in tree.find_all(exp.Sum, exp.Avg):
        value = total.this
        while isinstance(value, (exp.Cast, exp.Paren, exp.Distinct, exp.Case)):
            if isinstance(value, exp.Case):
                value = value.args["ifs"][0].args.get("true")
            elif isinstance(value, exp.Distinct):
                value = value.expressions[0]
            else:
                value = value.this
        if not isinstance(value, exp.Column):
            continue
        for (table, column), entry in blocked.items():
            if column == value.name.casefold() and table in tables:
                operation = dict(entry.operations)
                if isinstance(total, exp.Avg) and operation.get(gm.OP_AVG):
                    continue
                return cg.PER_ROW_BASE if entry.base else cg.PER_ROW
    return ""


def differences(one: Mapping[str, Any], two: Mapping[str, Any]) -> tuple[str, str] | None:
    """What the two plans of a comparison are called: their periods, or the one value they differ in. None: they differ in
    more, or in nothing."""
    rest = [{k: v for k, v in f.items() if k not in (*_PERIOD, "filters")} for f in (one, two)]
    if rest[0] != rest[1] or one.get("top"):
        return None
    periods = [tuple(f.get(k) for k in _PERIOD) for f in (one, two)]
    if periods[0] != periods[1]:
        if one["filters"] != two["filters"] or not all(f.get("from") or f["year"] for f in (one, two)):
            return None
        return period_words(one), period_words(two)
    changed = [(a, b) for a, b in zip(one["filters"], two["filters"]) if a != b]
    if len(one["filters"]) != len(two["filters"]) or len(changed) != 1 or changed[0][0]["column"] != changed[0][1]["column"]:
        return None
    return changed[0][0]["value"], changed[0][1]["value"]


@dataclass
class _Pending:
    question: str
    access: Any
    mark: str
    shown: dict[str, Reading] = field(default_factory=dict)  # button text -> reading
    sql: str = ""


def _names_a_time(form: Mapping[str, Any]) -> bool:
    return bool(form.get("year") or form.get("month")
                or any(re.match(r"\d{4}-\d\d", str(f.get("value"))) for f in form.get("filters", ())))


class ConfirmWay:
    def __init__(self, engine: Any, way: plan_way.PlanWay) -> None:
        self.engine, self.way = engine, way
        self._pending: collections.OrderedDict[tuple[str, str], _Pending] = collections.OrderedDict()
        self._confirmed: collections.OrderedDict[tuple[str, str], tuple[str, str, dict[str, Any]]] = collections.OrderedDict()
        self._periods: dict[tuple[str, str], dict[str, str]] = {}
        self._proven_before: collections.OrderedDict[tuple[str, str], str] = collections.OrderedDict()
        self._examples: collections.OrderedDict[tuple, tuple] = collections.OrderedDict()
        self.last: dict[tuple[str, str], dict[str, Any]] = {}  # what the last turn read (tests and measurement)

    def on(self) -> bool:
        return str(self.way._ai("confirm_way", "confirm_way")) == "on"  # noqa: SLF001

    def forget(self, principal_id: str, conversation_id: str) -> None:
        self._pending.pop((principal_id, conversation_id), None)
        self._confirmed.pop((principal_id, conversation_id), None)
        self._proven_before.pop((principal_id, conversation_id), None)

    def follows(self, key: tuple[str, str]) -> bool:
        """This conversation stands on a reading of this way: the next words may continue it."""
        return key in self._confirmed or key in self._pending

    def answered_without(self, key: tuple[str, str], question: str) -> None:
        self._keep(self._proven_before, key, question)

    def _keep(self, store: "collections.OrderedDict[Any, Any]", key: Any, value: Any) -> None:
        store[key] = value
        while len(store) > int(self.engine._service.engine_setting("app_main", "release_records_max")):  # noqa: SLF001
            store.popitem(last=False)

    def _set(self, key: str) -> int:
        return int(self.way._set(key))  # noqa: SLF001

    # ---- the examples of this layer and the grammar of the notation ---------------------------------------------------------

    def _on(self, choice: str) -> bool:
        return str(self.way._ai(choice, choice)) == "on"  # noqa: SLF001

    def examples(self, catalogue: Any, entries: Sequence[Mapping[str, Any]], members: Sequence[tuple[str, str]],
                 periods: Mapping[str, str], principal_id: str) -> tuple:
        """The example questions of the published layer for one person: made once for a layer and its rights. A change of
        the layer (a meaning confirmed or withdrawn) or of the rights makes them anew; nothing of the old ones stays."""
        layer = Layer(catalogue, entries, "", members, members)
        key = (plan_way._mark(catalogue), principal_id, repr(self.engine._ask_back._access(principal_id)),  # noqa: SLF001
               repr(sorted(periods.items())), repr(members))
        found = self._examples.get(key)
        if found is None:
            texts = shared_yaml(_EXAMPLE_TEXTS)["example_sentence_forms"]
            found, _left = build_examples.build(
                layer, periods, texts, language.load().months, lambda sql: self._allowed(layer, sql, principal_id),
                maximum=self._set("confirm_examples_max"), seconds=self._set("confirm_examples_seconds"))
            self._keep(self._examples, key, found)
        return found

    def _allowed(self, layer: Layer, sql: str, principal_id: str) -> bool:
        """The app's own reader, this person's rights and the layer's permissions take the statement as it is written."""
        made = self._read(layer, sql)
        if made[0] != "plan":
            return False
        e = self.engine
        try:
            for form, _joins in made[2]:
                e._tls.catalogue = layer.catalogue  # noqa: SLF001
                plan = cg.read_plan({k: v for k, v in form.items() if k != "low"} | ({"low": True} if form.get("low") else {}))
                e._plan_rights(layer.catalogue, plan, principal_id)  # noqa: SLF001
                cg.prepare(layer.catalogue, plan, operation_words=plan.operation)
        except cg.Refused:
            return False
        finally:
            e._tls.catalogue = None  # noqa: SLF001
        return True

    @staticmethod
    def _grammar(layer: Layer) -> str:
        """The names of this person's layer as the only names the model can write."""
        parts = layer.kept_in_parts()
        tables = [t.split(".")[-1] for t in layer.tables] + list(parts)
        columns = [i[len(t) + 1:] for t in layer.tables for i in layer.columns(t)]
        return build_examples.grammar(tables, columns, STATUSES)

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
        out, rows = self.figures(reading, principal_id)
        self.last[key] = {**self.last.get(key, {}), "form": reading.form, "rows": rows, "sentence": reading.sentence}
        if out.message_id is None:
            self._keep(self._confirmed, key, (question, sql, reading.form))
            self._proven_before.pop(key, None)
            return replace(out, read_note=reading.sentence, read_plain=reading.plain)
        return out

    def figures(self, reading: Reading, principal_id: str) -> tuple[Any, tuple]:
        """(the answer, its rows) of one reading; every figure goes through the engine's guarded calculation."""
        e = self.engine
        e._tls.catalogue = None  # noqa: SLF001
        if reading.kind == compound.ONE:
            calculation = e.calculate(reading.form, principal_id, reading.joins)
            return calculation.answer, calculation.rows
        from autorag.engine import answer_engine as ae

        access = e._ask_back._access(principal_id)  # noqa: SLF001
        before = e._store.active_generation()  # noqa: SLF001
        parts = list(reading.parts)
        if reading.kind == compound.WITHOUT and not self._all_seen(principal_id, parts):
            return self._refuse(principal_id, "CONFIRM-NOT-ALL-SEEN"), ()
        if reading.kind == compound.PARTS and reading.form["operation"] == gm.OP_AVG:  # each average is weighed by its rows
            tables = {entry.id: entry.table for entry in e.catalogue_now().entries}
            parts += [({**form, "operation": gm.ROWS, "column": tables[form["column"]]}, joins) for form, joins in reading.parts]
        found = []
        for form, joins in parts:
            e._tls.catalogue = None  # noqa: SLF001
            got = e.calculate(form, principal_id, joins)
            if got.answer.message_id and not (got.answer.message_id == ae.MSG_NO_DATA and reading.kind != compound.COMPARE):
                return got.answer, ()
            if any(note.kind == "group_rows_limited" for note in got.answer.answer_notes):
                return self._refuse(principal_id, "CAT-REFUSE-TOO-MANY"), ()
            found.append(got)
        after = e._store.active_generation()  # noqa: SLF001
        if access != e._ask_back._access(principal_id) or (before != after  # noqa: SLF001
                                                          and not e._store.only_words_since(before, after)):  # noqa: SLF001
            return self._refuse(principal_id, "PLAN-SAY-CHANGED"), ()
        good = [f for f in found if not f.answer.message_id]
        if not good:
            return found[0].answer, ()
        settings = av.VerifierSettings.from_config(e._config)  # noqa: SLF001
        exact = [{labels: av.exact_number(value) for labels, value in f.rows} for f in found]
        note = None
        unit = shown_units.same(f.answer.unit for f in good)  # of figures that are added, taken apart or listed together
        if reading.kind == compound.PARTS and reading.form["operation"] == gm.OP_AVG:
            unit = shown_units.same(f.answer.unit for f in good[:len(reading.parts)])  # the rest are counts of rows
        if reading.kind == compound.SHARE:
            part, whole = exact
            shares = [(labels, part.get(labels, Decimal(0)) / total) for labels, total in whole.items() if total]
            if not shares:
                return self._refuse(principal_id, "CONFIRM-SHARE-NOTHING"), ()
            rows = ae.cg_top(shares, reading.top, lambda row: row[1], reading.low)
            shown = e._combined(good[-1].answer, [(labels, value * 100) for labels, value in rows], percent=True)  # noqa: SLF001
            if len(rows) == 1:
                labels = rows[0][0]
                note = ae.AnswerNote("share_of", (("part", shown_units.beside(av.number_text(part.get(labels, Decimal(0)), settings, None), unit)),
                                                  ("whole", shown_units.beside(av.number_text(whole[labels], settings, None), unit))),
                                     "CONFIRM-NOTE-SHARE")
        elif reading.kind == compound.WITHOUT:  # all things less those that have a row
            whole, part = exact
            if not part.get(()):  # not one has a row (in the period): the rows may just be missing from the data
                return self._refuse(principal_id, "CONFIRM-NONE-AT-ALL"), ()
            rows = [((), whole.get((), Decimal(0)) - part.get((), Decimal(0)))]
            shown = e._combined(good[-1].answer, rows, 0)  # noqa: SLF001
        elif reading.kind == compound.LOOKUP:
            count, value = exact
            if count.get(()) != 1:
                return self._refuse(principal_id, "CONFIRM-NOT-ONE-ROW"), ()
            rows = list(value.items())
            shown = good[-1].answer
        elif reading.kind == compound.COMPARE:
            one, two = (f for f, _ in reading.parts)
            names = differences(one, two)
            order = [0, 1]
            if any(one.get(k) != two.get(k) for k in _PERIOD):  # the earlier period first
                order.sort(key=lambda at: _start(reading.parts[at][0]))
            rows = [((*labels, names[at]), value) for at in order for labels, value in exact[at].items()]
            shown = e._combined(good[-1].answer, rows)  # noqa: SLF001
            if len(rows) == 2:
                first, second = rows[0][1], rows[1][1]
                percent = f" ({av.number_text((second - first) * 100 / abs(first), settings, settings.display_percent_decimals)}%)" \
                    if first else " " + get_message("CONFIRM-NO-PERCENT")
                note = ae.AnswerNote("change", (("first", names[order[0]]), ("second", names[order[1]]),
                                                ("change", shown_units.beside(av.number_text(second - first, settings, None), unit)),
                                                ("percent", percent)),
                                     "CONFIRM-NOTE-CHANGE")
        else:  # one table kept in parts
            operation = reading.form["operation"]
            if operation == gm.OP_AVG:
                half = len(exact) // 2
                sums: dict[tuple, Decimal] = {}
                counts: dict[tuple, Decimal] = {}
                for averages, rows_of in zip(exact[:half], exact[half:]):
                    for labels, value in averages.items():
                        sums[labels] = sums.get(labels, Decimal(0)) + value * rows_of[labels]
                        counts[labels] = counts.get(labels, Decimal(0)) + rows_of[labels]
                exact = [{labels: total / counts[labels] for labels, total in sums.items() if counts[labels]}]
            joined: dict[tuple, Decimal] = {}
            take = {gm.OP_MIN: min, gm.OP_MAX: max}.get(operation, lambda a, b: a + b)
            for values in exact:
                for labels, value in values.items():
                    joined[labels] = take(joined[labels], value) if labels in joined else value
            rows = ae.cg_top(list(joined.items()), reading.top, lambda row: row[1], reading.low)
            shown = e._combined(good[-1].answer, rows)  # noqa: SLF001
        if note is not None:
            shown = ae._noted(shown, note)  # noqa: SLF001
        if reading.kind in (compound.COMPARE, compound.PARTS):  # a share and a count of rows have no unit of the column
            shown = replace(shown, unit=unit)
        return shown, tuple(rows)

    def _all_seen(self, principal_id: str, parts: Sequence[tuple[Mapping[str, Any], Any]]) -> bool:
        """"Without any" is only true when the person sees every row: no row rule on a table of the calculation, and no
        published layer whose periods may be incomplete."""
        e = self.engine
        catalogue = e.catalogue_now()
        if catalogue.topic is not None:
            return False
        entries = {entry.id: entry.table for entry in catalogue.entries}
        tables = {entries.get(i, i) for form, _ in parts
                  for i in (form["column"], form.get("per", ""), *(f["column"] for f in form["filters"])) if i}
        for table in tables:
            rule = e._gate.row_filter(principal_id, f"{catalogue.source_id}/{table.replace('.', '/')}")  # noqa: SLF001
            if rule is not None and not pg.lets_every_row(rule):
                return False
        return True

    def _refuse(self, principal_id: str, message_id: str, **fields: str) -> Any:
        from autorag.engine.answer_engine import Answer, _Call

        e = self.engine
        # no usable reply, or out of time: the app's own reading of the words is offered as it would be without the AI
        where = {"CONFIRM-UNSUPPORTED": "instead", "CONFIRM-AI-EMPTY": "silent", "CONFIRM-AI-LATE": "silent"}.get(message_id)
        instead = getattr(e._tls, where, None) if where else None  # noqa: SLF001
        got = instead() if instead is not None else None
        if got is not None:
            return got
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
        topic = catalogue.topic
        for entry in entries:
            if entry["kind"] != gm.TABLE or not entry.get("usual_date", entry.get("date")):
                continue
            date = str(entry.get("usual_date") or entry.get("date"))
            date = date if date.startswith(f"{entry['id']}.") else f"{entry['id']}.{date}"
            days = []
            one = topic.of(entry["id"]) if topic is not None else None
            ready = getattr(one, "ready", None)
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

    def beginnings(self, principal_id: str, ai: Any) -> list[str]:
        """The system text this person's next questions start with (the whole layer fits), for the advance reading."""
        e = self.engine
        e._tls.catalogue = None  # noqa: SLF001
        try:
            catalogue = e.catalogue_now()
            if not catalogue.entries:
                return []
            e._tls.catalogue, e._tls.ask_members = catalogue, None  # noqa: SLF001
            entries = self.way._listing(catalogue, principal_id)  # noqa: SLF001
            members = e._ask_back._members(principal_id)  # noqa: SLF001
            layer = Layer(catalogue, entries, "", members)
            if not layer.tables:
                return []
            periods = self._periods_of(catalogue, entries, principal_id)
            e._tls.catalogue = catalogue  # noqa: SLF001
            cards = layer.cards(ai.count_tokens, self._set("confirm_card_tokens"), periods)
            return [e._service.load_prompt("chat_notation_prompt") + "\n\nSCHEMA\n" + cards]  # noqa: SLF001
        finally:
            e._tls.catalogue = None  # noqa: SLF001

    def _unused_list(self, layer: Layer, principal_id: str) -> Any:
        """The question names a list of the source that the layer does not hold, and no list, column or value of the layer
        carries that name: the true reason, never a figure of another list. A person who may not see the list, and a
        hidden name, get the reply to a name that does not exist. None: no such list is named."""
        e, catalogue = self.engine, layer.catalogue
        held = {w for t in layer.tables for w in name_stems(t)}
        held |= {w for i in layer.shown if i in layer.raw for w in name_stems(i)}
        held |= {stem(w) for _, value in layer.values for w in _TOKEN.findall(value)}
        for table in getattr(catalogue, "absent_tables", ()):
            short = table.rsplit(".", 1)[-1]
            parts = name_stems(short)
            if not parts or set(parts) & held or not layer.names_table(short):
                continue
            hidden = {n.casefold() for n in e._hidden()}  # noqa: SLF001
            if short.casefold() in hidden or table.casefold() in hidden \
                    or not e._gate.check(principal_id, mb.table_paths((table,), catalogue.source_id)).allowed:  # noqa: SLF001
                return e._refusal(cg.Refused(cg.UNKNOWN, name=short), principal_id)  # noqa: SLF001
            return self._refuse(principal_id, "CONFIRM-LIST-UNUSED", name=short)
        return None

    def answer(self, question: str, principal_id: str, conversation_id: str, ai: Any,
               closed: Sequence[str] = ()) -> Any:
        """None: this way has nothing to say (no layer); the app's other way answers. `closed`: words of the question that
        name protected information; the figure is given only when the plan's own open columns and tables explain them."""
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
        layer = Layer(catalogue, entries, dated, said, members)
        if not layer.tables:
            return None
        unused_list = self._unused_list(layer, principal_id)
        if unused_list is not None:
            return unused_list
        periods = self._periods_of(catalogue, entries, principal_id)
        near: tuple = ()
        if self._on("confirm_examples"):
            made_of_layer = self.examples(catalogue, entries, members, periods, principal_id)
            near = build_examples.retrieve(layer, made_of_layer, lambda text: {stem(w) for w in _TOKEN.findall(text)},
                                           self._set("confirm_examples_count"))
        only = build_examples.near_tables(layer, near) if near else None
        grammar = self._grammar(layer) if self._on("confirm_grammar") else ""
        e._tls.catalogue = catalogue  # noqa: SLF001
        prompt = e._service.load_prompt("chat_notation_prompt")  # noqa: SLF001
        shown = []
        if near:  # near examples of this data stand instead of the general ones of another database
            prompt = prompt.split("\nEXAMPLES on another database")[0].rstrip()
            shown = [shared_yaml(_EXAMPLE_TEXTS)["example_heading"],
                     *(f"QUESTION: {x.question}\n{x.sql}" for x in reversed(near))]  # the nearest last
        cards = Layer(catalogue, entries, dated, members).cards(ai.count_tokens, self._set("confirm_card_tokens"), periods,
                                                                only=only)
        system = prompt + "\n\nSCHEMA\n" + cards
        earlier = self._confirmed.get(key)
        lines = [f"EARLIER QUESTION: {earlier[0]}", f"EARLIER STATEMENT: {earlier[1]}"] if earlier else []
        if not earlier and key in self._proven_before:  # the app's own reading answered the turn before
            lines = [f"EARLIER QUESTION: {self._proven_before[key]}"]
        lines = [*shown, *lines, f"QUESTION: {dated}"]
        if said:
            lines.append("STORED VALUES IN THE QUESTION: " + "; ".join(f"'{v}' = {c}" for c, v in said))
        user = "\n".join(lines)
        seconds = self._set("confirm_model_seconds")  # ONE limit for the question: the try and every new try share it
        read = getattr(ai, "has_read", None)
        if read is not None and not read(system):  # first question on this text: the model reads it all first
            seconds = max(seconds, self._set("confirm_first_read_seconds"))
        deadline = time.monotonic() + seconds
        reply = self._ask(ai, user, principal_id, system, deadline, grammar)
        if reply is None:
            if not self._ready(ai):
                return None  # no model to ask: the app's other way answers
            # the model was asked and gave nothing: asking it again on another way would only make the person wait longer
            late = time.monotonic() >= deadline - 1
            return self._refuse(principal_id, "CONFIRM-AI-LATE" if late else "CONFIRM-AI-EMPTY")
        made = self._read(layer, reply)
        first = (reply, made[1] if made[0] == "refused" else "")

        def read_again() -> tuple | None:
            """(form, joins) of the same question read with the cards in another order; None: no plan of one statement."""
            if str(self.way._ai("confirm_two_readings", "confirm_two_readings")) != "on":  # noqa: SLF001
                return None
            other = Layer(catalogue, entries, dated, members).cards(ai.count_tokens, self._set("confirm_card_tokens"),
                                                                    periods, turned=True,
                                                                    only=only)
            began = time.monotonic()
            e._tls.catalogue = catalogue  # noqa: SLF001
            second = self._ask(ai, user, principal_id,
                               prompt + "\n\nSCHEMA\n" + other, deadline, grammar)
            got = self._read(layer, second) if second is not None else ("",)
            self.last[key] = {**self.last.get(key, {}), "second_reply": second or "",
                              "second_seconds": round(time.monotonic() - began, 2)}
            return got[2][0] if got[0] == "plan" and got[1] == compound.ONE else None
        for _again in range(self._set("confirm_repairs")):
            if made[0] != "refused" or made[2] in _NO_RETRY \
                    or made[1] in (get_message(cg.PER_ROW), get_message(cg.PER_ROW_BASE)):
                break  # no other statement makes a right figure of these
            again = self._ask(ai, f"{user}\nYOUR STATEMENT: {reply}\nThe program cannot calculate it: {made[1]}\n"
                                  "Write a corrected statement that keeps every condition of the question.",
                              principal_id, system, deadline, grammar)
            if again is None:
                break
            reply = again
            made = self._read(layer, reply)
        self.last[key] = {"reply": reply, "status": made[0], "first": first[0], "first_why": first[1],
                          "why": made[1] if made[0] == "refused" else "",
                          "plan": [form for form, _ in made[2]] if made[0] == "plan" else [],
                          "examples": [x.question for x in near]}
        if closed and (made[0] != "plan" or not _explained(layer, made[2], closed)):
            return self._refuse(principal_id, cg.PROTECTED)
        if made[0] == "plan":
            if language.load().asks_for_latest(question) and not any(_names_a_time(form) for form, _ in made[2]):
                # the latest value was asked: a figure over all dates is another one and is not offered
                return self._refuse(principal_id, "CONFIRM-UNSUPPORTED", reason="")
            kind, statements, group = made[1], made[2], made[3]
            if kind != compound.ONE:
                return self._offer_several(layer, question, principal_id, key, kind, statements, group, reply,
                                           earlier[2] if earlier else None)
            return self._offer(layer, question, principal_id, key, statements[0][0], statements[0][1], reply,
                               earlier[2] if earlier else None, read_again)
        if made[0] == "UNSUPPORTED" and _all_named(layer):  # a few words that are all names or values: which of these?
            return self._ask_which(layer, question, principal_id, key)
        if made[0] == "CLARIFY":
            return self._ask_which(layer, question, principal_id, key)
        if made[0] == "MISSING":
            return self._refuse(principal_id, "CONFIRM-MISSING")
        return self._refuse(principal_id, "CONFIRM-UNSUPPORTED", reason=made[1])

    @staticmethod
    def _ready(ai: Any) -> bool:
        ready = getattr(ai, "ready_adapter", None)
        return callable(ready) and ready() is not None and ai.enabled()

    def _ask(self, ai: Any, user: str, principal_id: str, system: str, deadline: float, grammar: str = "") -> str | None:
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            return None
        got = ai.plan_form(user, principal_id, system_prompt=system, schema=_SCHEMA, think=False,
                           seconds=seconds, deadline=deadline, max_tokens=self._set("confirm_out_tokens"),
                           schema_name="statement", free_text="reply", **({"grammar": grammar} if grammar else {}))
        return str(got["reply"]) if got and got.get("reply") else None

    def _read(self, layer: Layer, reply: str) -> tuple:
        """("plan", kind, [(form, joins)], group) | ("refused", why, "") | (a status of the model, "", "")."""
        text = re.sub(r"<think>.*?</think>", " ", reply, flags=re.DOTALL).strip().strip("`").strip()
        status = re.match(rf"({'|'.join(STATUSES)})\s*:", text, re.IGNORECASE)
        if status:
            return status.group(1).upper(), "", ""
        start = re.search(r"\bSELECT\b", text, re.IGNORECASE)
        if not start:
            return "refused", get_message("CONFIRM-NO-STATEMENT"), ""
        sql, _, after = text[start.start():].split("```")[0].partition(";")
        if re.search(r"\bSELECT\b", after, re.IGNORECASE):  # a second statement would be dropped without a word
            return "refused", get_message("CONFIRM-ONE-STATEMENT"), ""
        sql = shapes.marked(sql.strip())
        if why := _per_row(layer, sql):
            return "refused", get_message(why), ""
        groups = layer.kept_in_parts()
        flags = {c.rsplit(".", 1)[-1] for c in layer.shown if (found := layer.stored(c)) and {v for v in found} <= {"0", "1"}}
        taken = compound.take(sql, {name: [t.split(".")[-1] for t in members] for name, members in groups.items()}, flags)
        found = []
        for statement in taken.statements:
            translated = self._translate(layer, statement)
            if not translated.accepted:
                _log_refused(statement, translated.refusal.code)
                return "refused", translated.refusal.sentence, translated.refusal.code
            found.append((_form(translated.plan), translated.joins))
        if taken.kind == compound.PARTS and shapes.needs_together(found[0][0]):
            made = shapes.one_form([part for part in found if _may_hold(layer, part[0])] or found, layer.table_of)
            if made is None:
                return "refused", get_message("CONFIRM-NOT-OVER-PARTS"), ""
            return "plan", compound.ONE, [made], ""
        if taken.kind not in (compound.ONE, compound.WITHOUT) and any(form.get("per") for form, _ in found):
            return "refused", get_message("CONFIRM-NOT-OVER-PARTS"), "over_parts"  # a thing may stand in two parts
        if taken.kind == compound.COMPARE and differences(found[0][0], found[1][0]) is None:
            return "refused", get_message("CONFIRM-NOT-TOGETHER"), ""
        if taken.kind == compound.PARTS:
            found = [part for part in found if _may_hold(layer, part[0])] or found
            if len(found) == 1:  # the condition stands in one part only: that table, asked like any other
                return "plan", compound.ONE, found, ""
            operation, entry = found[0][0]["operation"], layer.raw.get(found[0][0]["column"])
            if operation not in (gm.ROWS, gm.OP_SUM, gm.OP_MIN, gm.OP_MAX) \
                    and not (operation == gm.OP_AVG and entry is not None and not entry.nullable):
                return "refused", get_message("CONFIRM-NOT-OVER-PARTS"), "over_parts"
        group = next((name for name, members in groups.items() if len(found) == len(members)
                      and layer.table_of(found[0][0]["column"]) in members), "") if taken.kind == compound.PARTS else ""
        return "plan", taken.kind, found, group

    def _translate(self, layer: Layer, statement: str) -> Any:
        def made(sql: str) -> Any:
            table = re.search(r"\bFROM\s+((?:\"[^\"]+\"|\[[^\]]+\]|`[^`]+`|[\w.]+))", sql, re.IGNORECASE)
            card = layer.relation(table.group(1) if table else "")
            got = sql_notation.translate(sql, card, max_chars=len(sql))
            if got.refusal is not None and not card.columns:  # no such table: a naming fault, not a right that is refused
                return replace(got, refusal=replace(got.refusal, code="unknown_relation"))
            return got

        translated = made(statement)
        if translated.accepted:
            return translated
        for repair in (_reseated, _priced):
            other = repair(layer, statement)
            if other and other != statement:
                again = made(other)
                if again.accepted:
                    return again
        return translated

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
        return Reading(form, tuple(joins), sentence, marks, plain=plain_line(layer, form, marks))

    def _offer(self, layer: Layer, question: str, principal_id: str, key: tuple[str, str], form: dict[str, Any],
               joins: Any, reply: str, confirmed: Mapping[str, Any] | None, read_again: Any = None) -> Any:
        if shapes.is_shape(form):
            return shapes.offer(self, layer, question, principal_id, key, form, joins, reply, confirmed)
        found = [r for r in (self._reading(layer, f, joins, confirmed, principal_id) for f in readings(layer, form, confirmed))
                 if r is not None]
        if not any(r.form == form for r in found):  # the model's own plan is refused: say the true reason, no substitute
            e = self.engine
            e._tls.catalogue = None  # noqa: SLF001
            out = e.calculate(form, principal_id, joins).answer
            if out.message_id:
                return out
        if not found:
            return self._refuse(principal_id, "CONFIRM-UNSURE")
        # one reading carried whole and every other one with an "I assumed": nothing to choose when it is the plan of the
        # statement itself, or that plan with the day the question says
        whole = not found[0].marks and all(r.marks for r in found[1:]) \
            and (found[0].form == form or found[0].form in day_readings(layer, form))
        if self._on("confirm_at_once") and (whole or (len(found) == 1 and not found[0].marks)):
            return self._figure(principal_id, key, question, found[0], reply)
        choices = self._set("confirm_choices")
        both, read = list(found), []
        second = read_again() if read_again is not None else None
        if second is not None:
            mine = next((r for r in found if r.form == form), None)
            theirs = next((r for r in found if r.form == second[0]), None) \
                or self._reading(layer, second[0], second[1], confirmed, principal_id)
            if mine is not None and theirs is not None:
                if theirs not in both:
                    both.append(theirs)
                read = [mine, theirs]
        shown, first_ok = ordered(layer, both, form, read)
        why = "the two readings of the model differ"
        if not read:  # one reading of the model: the app's rule says which button is first
            operations = qp.words_of_the_app(self.engine._service)["operations"]  # noqa: SLF001
            shown, ruled, why = first_rule(layer, shown, form, confirmed,
                                           [phrase for group in operations.values() for phrase in group])
            first_ok = ruled and not other_date(layer, shown[0].form)
            if ruled and not first_ok:
                why = "the question names another date than the one of the first reading"
        self.last[key] = {**self.last.get(key, {}), "first_reason": why,
                          "readings": [{"form": r.form, "marks": list(r.marks)} for r in shown]}
        # what one reading alone would show: kept for the measurement, not for the person
        self.last[key] = {**self.last.get(key, {}), "variants": {"one": (found[:choices], True)}}
        return self._buttons(principal_id, key, question, shown[:choices], reply, get_message("CONFIRM-ASK"), first_ok)

    def _offer_several(self, layer: Layer, question: str, principal_id: str, key: tuple[str, str], kind: str,
                       statements: Sequence[tuple[dict[str, Any], Any]], group: str, reply: str,
                       confirmed: Mapping[str, Any] | None) -> Any:
        e = self.engine
        top, low = statements[0][0].get("top", 0), bool(statements[0][0].get("low"))
        forms = [{k: v for k, v in form.items() if k != "low"} for form, _ in statements]
        if kind != compound.COMPARE:  # the first n are taken after the figures are put together
            forms = [{**form, "top": 0} for form in forms]
        for form, (_, joins) in zip(forms, statements):
            e._tls.catalogue = layer.catalogue  # noqa: SLF001
            try:
                plan = cg.read_plan(form)
                e._plan_rights(layer.catalogue, plan, principal_id)  # noqa: SLF001
                cg.prepare(layer.catalogue, plan, operation_words=plan.operation)
            except cg.Refused:
                e._tls.catalogue = None  # noqa: SLF001
                return e.calculate(form, principal_id, joins).answer  # the true reason
        checked = forms if kind in (compound.COMPARE, compound.WITHOUT) else forms[:1]
        marks = [m for form in checked for m in assumed(layer, form, confirmed, left_out=False)]
        lost = [{(word, what) for word, _kind, what in unused(layer, form)} for form in checked]
        same = lost[0].intersection(*lost[1:])
        members = layer.kept_in_parts().get(group, ())
        marks += [get_message("CONFIRM-M-UNUSED", word=word) for word, what in sorted(same, key=str) if what not in members]
        if top > 1 and str(top) not in layer.numbers:
            marks.append(get_message("CONFIRM-M-TOP", top=top))
        said = [qp.plan_words(form, layer.entries) for form in forms]
        if kind == compound.COMPARE:
            sentence = get_message("CONFIRM-COMPARE", first=said[0], second=said[1])
        elif kind == compound.SHARE:
            sentence = get_message("CONFIRM-SHARE", part=said[0], whole=said[1])
        elif kind == compound.WITHOUT:
            sentence = get_message("CONFIRM-WITHOUT", whole=said[0], part=said[1])
        elif kind == compound.LOOKUP:  # the value of the one row: said as the value, not as "the largest"
            sentence = get_message("CONFIRM-LOOKUP", value=said[1], count=said[0])
        else:
            table = layer.table_of(forms[0]["column"])
            names = ", ".join(layer.title(m) for m in members or [layer.table_of(f["column"]) for f in forms])
            sentence = get_message("CONFIRM-PARTS", reading=said[0].replace(layer.title(table), group or layer.title(table)),
                                   parts=names)
        if top:
            sentence += ", " + get_message("PLAN-SAY-BOTTOM" if low else "PLAN-SAY-TOP", top=top)
        sentence += f" ({layer.row_words(layer.table_of(forms[0]['column']))})"
        marks = tuple(dict.fromkeys(marks))
        if marks:
            sentence = f"{sentence}. {get_message('CONFIRM-ASSUMED', what='; '.join(marks))}"
        reading = Reading(forms[0], tuple(statements[0][1]), sentence, marks, kind,
                          tuple((form, tuple(joins)) for form, (_, joins) in zip(forms, statements)), top, low)
        if not marks and self._on("confirm_at_once"):
            return self._figure(principal_id, key, question, reading, reply)
        return self._buttons(principal_id, key, question, [reading], reply, get_message("CONFIRM-ASK"),
                             not other_date(layer, reading.form))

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
        for identifier in layer.shown:  # a yes/no column the question names: the rows that say yes
            found_entry = layer.raw.get(identifier)
            if found_entry is None or found_entry.kind != gm.COLUMN or not layer.names_column(identifier):
                continue
            stored = layer.stored(identifier)
            says_yes = bool(stored) and {v.casefold() for v in stored} <= _YES_NO
            if found_entry.role != gm.R_YESNO and not says_yes:
                continue
            yes = next((v for v in stored if v.casefold() in ("1", "true", "y", "yes", "t")), "1")
            narrowed.append({"operation": gm.ROWS, "column": found_entry.table, **blank,
                             "filters": [{"column": identifier, "value": yes, "op": "="}]})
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
        found = [replace(r, plain="") for r in found]  # guesses: the whole sentence
        if not found:
            return self._refuse(principal_id, "CONFIRM-UNSURE")
        # guesses out of the layer: where the first two carry the question equally, none of them stands first
        first_ok = len(found) < 2 or evidence(layer, found[0]) != evidence(layer, found[1])
        return self._buttons(principal_id, key, question, found[: self._set("confirm_choices")], "",
                             get_message("CONFIRM-CLARIFY"), first_ok)

    def _buttons(self, principal_id: str, key: tuple[str, str], question: str, found: Sequence[Reading], sql: str,
                 text: str, first_ok: bool = True) -> Any:
        from autorag.engine.answer_engine import Answer, _Call

        e = self.engine
        catalogue = e.catalogue_now()
        pending = _Pending(question, e._ask_back._access(principal_id), plan_way._mark(catalogue),  # noqa: SLF001
                           {r.sentence: r for r in found}, sql)
        self._keep(self._pending, key, pending)
        none = get_message("CONFIRM-NONE")
        plains = [r.plain for r in pending.shown.values()]  # two readings with one short line are both said in full
        buttons = tuple(ask_back.Choice(s, s, r.plain if plains.count(r.plain) == 1 else "")
                        for s, r in pending.shown.items())
        if first_ok:
            buttons += (ask_back.Choice(none, none),)
        else:  # nothing in the question decides: no reading stands first, and the text says what differs
            buttons = (ask_back.Choice(none, none), *buttons)
            text = get_message("CONFIRM-EQUAL", what=difference_words(found))
        resources = []
        for reading in found:
            forms = [reading.form, *(form for form, _ in reading.parts)]
            names = tuple(dict.fromkeys(n for form in forms for n in cg.named_columns(catalogue, cg.read_plan(form))))
            resources += [p + (f"/{c}" if c else "") for t, c in names for p in mb.table_paths((t,), catalogue.source_id)]
        out = Answer(ar.METRIC, message_id=plan_way.ASK, message=text, choices=buttons,
                     resources=tuple(dict.fromkeys(resources)))
        self.last[key] = {**self.last.get(key, {}), "offered": list(pending.shown.values())}
        e._record(principal_id, out, _Call(), {"plan_shown": True})  # noqa: SLF001
        return e._hidden_now_pass(out)  # noqa: SLF001
