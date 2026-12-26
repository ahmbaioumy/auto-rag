"""Layer L5: what the chat and the model take from the knowledge layer - the names of an entry, the list the model may choose
from, the form of its reply and the check of which words of the question stand for which entry.

Pure: nothing here reads a database or calls a model. `entries` is always `catalogue.listing` cut by the asking person's rights,
so nothing a person may not see can be named, listed or bound."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import language
from autorag.engine import question_plan as qp
from autorag.engine.config import get_engine_setting

_SURE = ("sure", "confirmed")
_LEARNED = ("ai", "learned", "admin")  # names somebody taught, beside the ones made from the column's own name
_SUMS = (gm.OP_SUM, gm.SHARE)


def stems(text: str) -> tuple[str, ...]:
    out = []
    for word in re.findall(r"[^\W_]+", text.casefold()):
        if word.endswith("ies") and len(word) > 4:
            word = word[:-3] + "y"
        elif word.endswith("s") and not word.endswith("ss") and len(word) > 2:
            word = word[:-1]
        out.append(word)
    return tuple(out)


def found(question: str, name: str) -> str:
    """The words of the question that are this name (singular and plural alike), as typed; else ""."""
    wanted = stems(name)
    typed = list(re.finditer(r"[^\W_]+", question))
    for at in range(len(typed) - len(wanted) + 1 if wanted else 0):
        part = typed[at:at + len(wanted)]
        if tuple(s for m in part for s in stems(m.group())) == wanted:
            return question[part[0].start():part[-1].end()]
    return ""


def mentions(question: str, entry: Mapping[str, Any]) -> list[tuple[str, str]]:
    """(the person's words, state) for every taught name of this entry that the question says."""
    out = []
    for word, origin, state in entry.get("names", ()):
        said = found(question, word) if origin in _LEARNED else ""
        if said:
            out.append((said, state))
    return out


def every_name(entry: Mapping[str, Any]) -> list[tuple[str, str]]:
    """(name, state) of all names of an entry, the ones made from its own name included."""
    own = [(entry.get("name", ""), "sure"), (" ".join(gm.words_of(entry["id"].split(".")[-1].replace("*", " "))), "sure")]
    return [(n, s) for n, s in (*own, *((w, state) for w, _, state in entry.get("names", ()))) if n]


def reach(entries: Sequence[Mapping[str, Any]], table: str, rows: bool) -> set[str]:
    """The tables whose columns may split a figure of `table`: itself and what it belongs to by usable links; a count of rows
    also what shares a link table with it (films per actor)."""
    parents = {e["table"]: tuple(e.get("parents", ())) for e in entries}
    seen: set[str] = set()

    def up(name: str) -> None:
        if name not in seen:
            seen.add(name)
            for parent in parents.get(name, ()):
                up(parent)

    up(table)
    if rows:
        for child, over in parents.items():
            if table in over:
                for other in over:
                    up(other)
    return seen


def operations_of(entry: Mapping[str, Any]) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """(ready, only with a click, needs the admin's Yes) - kept apart, never merged in the list the model reads."""
    if "ready" in entry:
        return tuple(entry["ready"]), tuple(entry["click"]), tuple(entry["needs_yes"])
    return tuple(entry["operations"]), (), tuple(entry["waiting"])


def schema(entries: Sequence[Mapping[str, Any]], shown: Sequence[Mapping[str, Any]],
           limits: Mapping[str, int]) -> dict[str, Any]:
    """The form of the reply, so that the wrong plan can not be written: per table and operation the columns that operation may
    take (a sum only over figures that may be summed) and the splits that can be reached from that table. "none" is always
    allowed. `shown`: the entries of the list the model got."""
    usable = qp.listed(shown)
    text = {"type": "string", "maxLength": limits["value_length"]}
    every = [e["id"] for e in usable]
    binding = {"type": "object", "properties": {"words": text, "entry": {"type": "string", "enum": every or [cg.NONE]}},
               "required": ["words", "entry"], "additionalProperties": False}
    common = {
        "year": {"type": "integer", "enum": [0, *range(limits["year_first"], limits["year_last"] + 1)]},
        "month": {"type": "integer", "enum": list(range(13))},
        "top": {"type": "integer", "minimum": 0, "maximum": limits["top_most"]},
        "bindings": {"type": "array", "maxItems": limits["most_bindings"], "items": binding},
        "words_not_understood": {"type": "array", "maxItems": limits["most_unknown"], "items": text},
        "sure": {"type": "string", "enum": ["yes", "no"]},
    }

    def branch(operations: Sequence[str], columns: Sequence[str], groups: Sequence[str], units: Sequence[str]) -> dict[str, Any]:
        filters = {"type": "array", "maxItems": limits["most_filters"] if groups else 0, "items": {
            "type": "object", "properties": {"column": {"type": "string", "enum": list(groups) or [cg.NONE]}, "value": text},
            "required": ["column", "value"], "additionalProperties": False}}
        splits = [*groups, *units]
        fields = {"operation": {"type": "string", "enum": list(operations)},
                  "column": {"type": "string", "enum": list(columns)}, "filters": filters,
                  "split": {"type": "array", "maxItems": limits["most_splits"] if splits else 0,
                            "items": {"type": "string", "enum": splits or [cg.NONE]}}, **common}
        return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}

    branches = []
    for table in dict.fromkeys(e["table"] for e in usable):
        own = [e for e in usable if e["table"] == table]
        dated = any(e.get("date") for e in own)
        units = [cg.YEAR, cg.MONTH] if dated or any(e.get("usual_date") for e in own) else []
        taken: dict[tuple[tuple[str, ...], bool], list[str]] = {}
        for operation in gm.OPERATIONS:
            columns = []
            for entry in own:
                ready, click, _ = operations_of(entry)
                if operation in (*ready, *click):
                    columns.append(entry["id"])
            if columns:
                taken.setdefault((tuple(columns), operation == gm.ROWS), []).append(operation)
        for (columns, rows), operations in taken.items():
            tables = reach(entries, table, rows)
            groups = [e["id"] for e in usable if e["group"] and e["table"] in tables and not (rows and e["id"] == table)]
            branches.append(branch(operations, columns, groups, units))
    none = branch(list(gm.OPERATIONS), [cg.NONE], [], [])
    required = list(none["properties"])
    return {"anyOf": [*branches, none], "required": required}


def _line(entry: Mapping[str, Any]) -> str:
    names = ", ".join(w for w, origin, _ in entry.get("names", ()) if origin in _LEARNED)
    ready, click, needs = operations_of(entry)
    parts = [entry["id"], entry["name"]]
    if entry["kind"] == gm.TABLE:
        parts.append(f"one row is: {entry.get('row') or entry['name']}")
    else:
        parts += [entry["role"], entry.get("meaning", "")]
    if names:
        parts.append(f"also called: {names}")
    for label, operations in (("ready", ready), ("with click", click), ("needs Yes", needs)):
        if operations:
            parts.append(f"{label}: {' '.join(operations)}")
    if entry["group"]:
        parts.append("group")
    if entry.get("usual_date") and operations_of(entry)[0]:
        parts.append(f"date: {entry['usual_date']}")
    if entry.get("parents") and entry["kind"] == gm.TABLE:
        parts.append(f"belongs to: {' '.join(entry['parents'])}")
    return " | ".join(p for p in parts if p)


def relevance(question: str, entry: Mapping[str, Any]) -> int:
    """2: the question says a name of this entry; 1: a word of its name or meaning; 0: nothing."""
    if any(found(question, name) for name, _ in every_name(entry)):
        return 2
    asked = set(stems(question)) - set(stems(" ".join(language.load().filler_words)))
    about = set(stems(" ".join((entry.get("meaning", ""), " ".join(n for n, _ in every_name(entry))))))
    return 1 if asked & about else 0


def fit(question: str, entries: Sequence[Mapping[str, Any]], count: Callable[[str], int],
        limit: int) -> tuple[str, list[Mapping[str, Any]]] | None:
    """The list for the model within the token limit, the part that fits the question first. None: what the question names
    does not fit - the person is asked, nothing is cut silently."""
    usable = qp.listed(entries)
    by_id = {e["id"]: e for e in usable}
    score = {e["id"]: relevance(question, e) for e in usable}
    named = [e for e in usable if score[e["id"]] == 2]
    needed = dict.fromkeys(e["id"] for e in named)
    for entry in named:
        needed.update(dict.fromkeys(i for i in (entry["table"], entry.get("usual_date", "")) if i in by_id))
    tables = {by_id[i]["table"] for i in needed}
    rest = sorted((e["id"] for e in usable if e["id"] not in needed),
                  key=lambda i: (-score[i], by_id[i]["table"] not in tables))
    header = "LIST (id | name | meaning | what may be done | group | date)"
    used, lines = count(header), {}
    for identifier in (*needed, *rest):
        line = _line(by_id[identifier])
        size = count(line)
        if used + size > limit:
            if identifier in needed:
                return None
            continue
        used += size
        lines[identifier] = line
    shown = [e for e in usable if e["id"] in lines]
    return "\n".join([header, *(lines[e["id"]] for e in shown)]), shown


@dataclass(frozen=True)
class Bound:
    words: tuple[str, ...]  # the words the bindings account for
    ask: tuple[tuple[str, str], ...]  # (words, entry id) that only the model ties together: the sentence says it
    also: tuple[tuple[str, str], ...]  # (words, entry id) of other entries those words name as well: offered too


def bound(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> Bound:
    """The model's bindings, each checked: the words stand in the question, hold no number and no condition word, and stand for
    one part of the plan. Words that no name of that entry covers count once per entry, never for a table the plan does not name
    itself, and never when they are a place (capitalised, or after "in", "from" ...): such a word would be read away."""
    by_id = {e["id"]: e for e in entries}
    used = [i for i in (form.get("column", ""), *(f["column"] for f in form.get("filters", ())), *form.get("split", ()),
                        form.get("per", "")) if i in by_id]
    tables = [by_id[i]["table"] for i in used if by_id[i]["table"] not in used]
    places = {w.casefold() for w in get_engine_setting("answer", "place_prepositions")}
    taken: set[str] = set()
    conditions = set(stems(" ".join(get_engine_setting("answer", "condition_words"))))
    words: list[str] = []
    ask: list[tuple[str, str]] = []
    also: list[tuple[str, str]] = []
    for item in form.get("bindings", ()) or ():
        said = found(question, str(item.get("words", "")))
        identifier = item.get("entry", "")
        if not said or identifier not in (*used, *tables) or set(stems(said)) & conditions or re.search(r"\d", said):
            continue
        wanted = stems(said)
        names = every_name(by_id[identifier])
        known = any(stems(name) == wanted and state in _SURE for name, state in names)
        if not any(stems(name) == wanted for name, _ in names):
            at = question.find(said)
            before = question[:at].split()
            proper = any(w[:1].isupper() for w in said.split()[0 if at else 1:])
            if identifier in tables or identifier in taken or proper or set(said.casefold().split()) & places \
                    or (before and before[-1].casefold() in places):
                continue
        words.append(said)
        taken.add(identifier)
        if not known:
            ask.append((said, identifier))
        also += [(said, e["id"]) for e in qp.listed(entries)
                 if e["id"] != identifier and e["id"] not in used
                 and any(stems(name) == wanted for name, _ in every_name(e))]
    return Bound(tuple(words), tuple(dict.fromkeys(ask)), tuple(dict.fromkeys(also)))
