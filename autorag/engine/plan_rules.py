"""Layer L5b: general rules of a reading that code applies to every plan, the model's too. Pure: nothing here reads a
database or calls a model. `entries` is `catalogue.listing` cut by the asking person's rights; a table entry carries `parents`
and `many` (parent table -> the column of this table by which several of its rows belong to one parent record)."""
from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import plan_list
from autorag.engine import question_plan as qp
from autorag.engine.config import get_engine_setting

THINGS, PIECES = "things", "pieces"
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d\d(?!\d)")


def _said(question: str, words: Sequence[str]) -> list[str]:
    return [w for w in words if re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", question, re.IGNORECASE)]


def _names_table(question: str, entry: Mapping[str, Any]) -> bool:
    return any(plan_list.found(question, name) for name, _ in plan_list.every_name(entry))


def name_column(entries: Sequence[Mapping[str, Any]], table: str) -> str:
    """The id of the one column that names a row of `table` and may be shown; "" when there is none or more than one (a
    person with a first and a last name)."""
    found = []
    of_table = set(plan_list.stems(" ".join(gm.words_of(table))))
    for entry in qp.listed(entries):
        if entry["table"] != table or entry["kind"] != gm.COLUMN or not entry["group"]:
            continue
        column = set(plan_list.stems(" ".join(gm.words_of(entry["id"].split(".")[-1]))))
        if column & {"name", "title"} and column <= of_table | {"name", "title"}:
            found.append(entry["id"])
    return found[0] if len(found) == 1 else ""


def completed(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
              words: Mapping[str, Any]) -> dict[str, Any]:
    """What the question says and a plan may not lose, written by code: the year and month, "the most" without a number is
    the first one, and a table named where a column is needed is its one name column."""
    form = dict(form)
    years = _YEAR.findall(question)
    if years and form.get("column") != cg.NONE:
        months = qp._months_named(question)  # noqa: SLF001
        form["year"], form["month"] = int(years[0]), months[0] if months else 0
    numbers = [w for n, group in words["numbers"].items() for w in (n, *group)]
    if form.get("split") and _said(question, words["rank"]) and not _said(question, numbers) \
            and not re.search(r"\d", _YEAR.sub(" ", question)):
        form["top"] = 1  # ties at the first place are all shown by the calculation
    tables = {e["id"] for e in entries if e["kind"] == gm.TABLE and not e["group"]}

    def column(identifier: str) -> str:
        return name_column(entries, identifier) or identifier if identifier in tables else identifier

    form["split"] = [column(s) for s in form.get("split", ())]
    form["filters"] = [{**f, "column": column(f["column"])} for f in form.get("filters", ())]
    return form


def undefined(question: str, entries: Sequence[Mapping[str, Any]], values: Sequence[str]) -> list[str]:
    """The words of the question that state a condition ("late", "active") for which neither a name of the layer nor a stored
    value the person may see stands: they are named, and no number is shown."""
    said = _said(question, get_engine_setting("answer", "state_words"))
    known = [name for e in entries for name, _ in plan_list.every_name(e)] + list(values)
    return [w for w in said if not any(plan_list.found(name, w) for name in known)]


def ordered(code: Sequence[Any], read: Sequence[Any]) -> list[Any]:
    """Code's plans and the model's (each (form, words)) in the order they are offered: when several figures fit and code
    reads the model's one too, the model does not choose which of them stands first."""
    figures = {form["column"] for form, _ in code}
    if read and len(figures) > 1 and read[0][0]["column"] in figures:
        return [*code, *read]
    return [*read, *code]


def _counted(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> tuple[str, str, str]:
    """(thing table, table of the pieces, column of the pieces that points at the thing) of a count over a table that holds
    several rows per thing; ("", "", "") for every other plan."""
    known = {e["id"]: e for e in entries}
    tables = {e["table"]: e for e in entries if e["kind"] == gm.TABLE}
    entry = known.get(form["column"])
    if entry is None:
        return "", "", ""
    used = [i.rsplit(".", 1)[0] if "." in i else i for i in (*form["split"], *(f["column"] for f in form["filters"]))
            if i not in (cg.YEAR, cg.MONTH)]
    if form["operation"] == gm.DIFFERENT:
        rows = tables.get(entry["table"], {})
        thing = [p for p, c in rows.get("many", {}).items() if c == entry["id"]]
        return (thing[0], entry["table"], entry["id"]) if thing else ("", "", "")
    if form["operation"] != gm.ROWS or entry["kind"] != gm.TABLE:
        return "", "", ""
    # the thing is counted through another table (split or filtered by what it does not belong to)
    own = plan_list.reach(entries, entry["table"], False)
    goal = next((t for t in used if t not in own), "")
    if goal:
        # only what stands above the pieces (books per branch): never turn a split by the pieces' own column into a reading
        through = [t for t, e in tables.items() if entry["table"] in e.get("many", {}) and t != goal and goal in e["parents"]]
        if len(through) == 1:
            return entry["table"], through[0], tables[through[0]]["many"][entry["table"]]
        return "", "", ""
    # the pieces are counted where the question names the thing ("customers" counted over orders)
    if _names_table(question, entry):
        return "", "", ""
    things = [(p, c) for p, c in entry.get("many", {}).items()
              if p in tables and p not in used and _names_table(question, tables[p])]
    return (things[0][0], entry["table"], things[0][1]) if len(things) == 1 else ("", "", "")


def counts_already(form: Mapping[str, Any], thing: str, entries: Sequence[Mapping[str, Any]]) -> bool:
    """This reading is the count of the records of `thing` itself."""
    return form["operation"] == gm.ROWS and any(e["id"] == form["column"] == thing and e["kind"] == gm.TABLE for e in entries)


def pieces(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
           words: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The readings of one plan: itself; or, for a count of a thing over a table with several rows per thing (copies, items,
    visits, orders of a customer), "different things" and "pieces" - both, never one alone, unless the question says
    "different" or the word for the piece."""
    thing, table, column = _counted(question, form, entries)
    if not thing:
        return [dict(form)]
    known = {e["id"]: e for e in entries}
    own = known[form["column"]]
    # a count of the thing's own table is already taken once per thing by the calculation
    things = dict(form) if own["kind"] == gm.TABLE and own["table"] == thing else \
        {**form, "operation": gm.DIFFERENT, "column": column}
    rows = next(e["id"] for e in entries if e["kind"] == gm.TABLE and e["table"] == table)
    of = next((e["id"] for e in entries if e["kind"] == gm.TABLE and e["table"] == thing), thing)
    things.update(counts=THINGS, of=of)
    each = {**form, "operation": gm.ROWS, "column": rows, "counts": PIECES, "of": of}
    if _said(question, words["operations"][gm.DIFFERENT]):
        return [things]
    if thing != table and _names_table(question, known[rows]):
        return [each]
    return [things, each]
