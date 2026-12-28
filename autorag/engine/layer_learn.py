"""run-layer L3: meanings and everyday names, suggested by the local model AFTER a Build, one call per table.

The structure is published first and is usable at once. This job then asks the model (names, types, links and descriptions only:
no row, no value, no personal or hidden column) with TWO prompts per table, keeps the union of names that passes the code checks
and lets the model choose from it in one short call per entry: first all tables, then the figures, the most linked tables first.
What passed is published once, as suggestion items of the knowledge layer (origin AI, never more than doubtful). Broken off
(model stopped, app closed): what is finished is kept in one work file and the rest goes on at the next start.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import random
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from autorag.engine import answer_model as am
from autorag.engine import column_model
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_layer as kl
from autorag.engine import knowledge_model as km
from autorag.engine import language
from autorag.engine import plan_rules
from autorag.engine import rates
from autorag.engine import value_store as vs
from autorag.engine.ai_path import admin_choice

PENDING_FILE = "layer_pending.json"  # the work file of an unfinished run; empty after the publish
STATE_FILE = "layer_learn_state.json"
_SECTION = "layer_learn"
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_FIGURE_ROLES = (gm.R_AMOUNT, gm.R_QUANTITY, gm.R_PRICE, gm.R_SCORE, gm.R_STOCK)
_EVENT_ROLES = (gm.R_DATE, gm.R_AMOUNT)  # what a verb can mean: something happened on that day, or with that money
ROW = ""  # in "events": one row of the table itself ("sold", "ordered")
_AROUND = " .,;:\"'`[]{}"
_LOG = logging.getLogger(__name__)


# ------------------------------------------------------------------------------------------------ what is sent

def table_inputs(build: Any, snapshot: Any, hidden: Sequence[str] = ()) -> list[dict[str, Any]]:
    """One input per table of the catalogue: what is sent (`sent`), the column ids by name and the columns without a role."""
    infos = {am.physical_name(snapshot.dialect, t.schema_name, t.name): t for t in snapshot.tables}
    listed: dict[str, list[Any]] = {}
    for entry in build.entries:
        if entry.kind == gm.COLUMN and entry.role != gm.R_PERSONAL:
            listed.setdefault(entry.table, []).append(entry)

    def described(comment: str | None) -> str:  # the database's own words, never with a hidden name
        text = str(comment or "").strip()
        return "" if not text or (hidden and km.redact_hidden(text, tuple(hidden)) != text) else text

    def columns(table: str) -> list[dict[str, str]]:
        info = {c.name: c for c in infos[table].columns}
        out = []
        for e in listed.get(table, ()):
            line = {"name": e.column, "type": info[e.column].declared_type_name or info[e.column].type_name}
            if e.role != gm.R_UNKNOWN:
                line["role"] = e.role
            if described(info[e.column].comment):
                line["description"] = described(info[e.column].comment)
            out.append(line)
        return out

    sendable = {(t, e.column) for t, found in listed.items() for e in found}
    links = sorted({(s.child, s.child_column, s.parent, s.parent_column) for s in build.link_states
                    if s.state != am.L_REJECTED and s.why not in am.WEAK
                    and (s.child, s.child_column) in sendable and (s.parent, s.parent_column) in sendable})
    out = []
    for entry in build.entries:
        if entry.kind != gm.TABLE or entry.table not in infos:
            continue
        table = entry.table
        sent: dict[str, Any] = {"table": table, "columns": columns(table)}
        if described(infos[table].comment):
            sent["description"] = described(infos[table].comment)
        linked = [{"link": f"{a}.{b} -> {c}.{d}", "table": c if a == table else a, "columns": columns(c if a == table else a)}
                  for a, b, c, d in links if table in (a, c)]
        if linked:
            sent["linked_tables"] = linked
        # what it was learned from: this table's own structure and descriptions, not roles or decisions
        mark = km.sha256_hex(km.canonical_json([
            table, infos[table].comment or "", [[c["name"], c["type"], c.get("description", "")] for c in sent["columns"]]]))[:16]
        out.append({"table": table, "id": entry.id, "sent": sent, "mark": mark, "links": len(linked),
                    "columns": {e.column: e for e in listed.get(table, ())}})
    return out


def reply_schema(item: Mapping[str, Any], limits: Mapping[str, Any]) -> dict[str, Any]:
    text = {"type": "string", "minLength": 1, "maxLength": int(limits["max_meaning"])}
    words = lambda most: {"type": "array", "maxItems": int(most),  # noqa: E731
                          "items": {"type": "string", "minLength": 1, "maxLength": int(limits["max_length"])}}
    names = list(item["columns"])
    column = {"type": "object", "properties": {
        "column": {"type": "string", **({"enum": names} if names else {})}, "meaning": text,
        "everyday_names": words(limits["max_column_names"]), "asked_as": words(limits["max_verbs"])},
        "required": ["column", "meaning", "everyday_names", "asked_as"], "additionalProperties": False}
    properties: dict[str, Any] = {
        "table_is": text, "one_row_is": text, "table_names": words(limits["max_table_names"]),
        "columns": {"type": "array", "minItems": len(names), "maxItems": len(names), "items": column}}
    unknown = [n for n, e in item["columns"].items() if e.role == gm.R_UNKNOWN]
    if unknown:
        role = {"type": "object", "properties": {"column": {"type": "string", "enum": unknown},
                                                 "role": {"type": "string", "enum": list(limits["role_choices"])}},
                "required": ["column", "role"], "additionalProperties": False}
        properties["roles"] = {"type": "array", "maxItems": len(unknown), "items": role}
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def thing_input(item: Mapping[str, Any]) -> tuple[str, list[str]]:
    """The second prompt's view of the same columns (it asks for the thing, not the table) and its figure columns."""
    kinds = {**dict.fromkeys(_FIGURE_ROLES, "figure"), gm.R_DATE: "date", gm.R_GROUP: "group", gm.R_YESNO: "group"}

    def fields(columns: Sequence[Mapping[str, str]]) -> list[dict[str, str]]:
        return [{"name": c["name"], "type": c["type"], **({"kind": kinds[c["role"]]} if c.get("role") in kinds else {})}
                for c in columns]

    sent = item["sent"]
    body: dict[str, Any] = {"thing": sent["table"], "fields": fields(sent["columns"])}
    if event_columns(item):
        body["events"] = event_columns(item)
    if sent.get("linked_tables"):
        body["linked"] = [{"by": x["link"], "thing": x["table"], "fields": fields(x["columns"])} for x in sent["linked_tables"]]
    return (json.dumps(body, ensure_ascii=False),
            [n for n, e in item["columns"].items() if e.role in _FIGURE_ROLES])


def event_columns(item: Mapping[str, Any]) -> list[str]:
    """The dates and amounts of a table a verb may be learned for; none: the table is asked for no verb."""
    return [n for n, e in item["columns"].items() if e.role in _EVENT_ROLES]


def thing_schema(figures: Sequence[str], limits: Mapping[str, Any], events: Sequence[str] = ()) -> dict[str, Any]:
    def words(most: int, long: int) -> dict[str, Any]:
        return {"type": "array", "maxItems": int(most), "items": {"type": "string", "minLength": 1, "maxLength": int(long)}}

    most, long = limits["max_column_names"], limits["max_length"]
    properties: dict[str, Any] = {"one": words(most, long), "many": words(most, long)}
    if figures:
        row = {"type": "object", "properties": {"column": {"type": "string", "enum": list(figures)},
                                                "questions": words(3, limits["max_meaning"]), "words": words(most, long)},
               "required": ["column", "questions", "words"], "additionalProperties": False}
        properties["figures"] = {"type": "array", "minItems": len(figures), "maxItems": len(figures), "items": row}
    if events:
        event = {"type": "object", "properties": {"column": {"type": "string", "enum": [ROW, *events]},
                                                  "words": words(limits["max_verbs"], long)},
                 "required": ["column", "words"], "additionalProperties": False}
        properties["events"] = {"type": "array", "maxItems": len(events) + 1, "items": event}
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def rate_schema(limits: Mapping[str, Any]) -> dict[str, Any]:
    phrase = {"type": "string", "minLength": 2, "maxLength": int(limits["max_rate_length"])}
    return {"type": "object", "properties": {"asked_as": {"type": "array", "maxItems": int(limits["max_rate_phrases"]),
                                                          "items": phrase}},
            "required": ["asked_as"], "additionalProperties": False}


def rate_mark(entry: Any) -> str:
    return km.sha256_hex(km.canonical_json([entry.name, entry.rule]))[:16]


def rate_entries(build: Any) -> list[Any]:
    return [e for e in build.entries if e.kind == gm.RATE]


def states_schema(columns: Sequence[str], values: Sequence[str], limits: Mapping[str, Any]) -> dict[str, Any]:
    phrase = {"type": "string", "minLength": 2, "maxLength": int(limits["max_rate_length"])}
    row = {"type": "object", "properties": {
        "column": {"type": "string", "enum": list(columns)}, "value": {"type": "string", "enum": list(values)},
        "asked_as": {"type": "array", "maxItems": int(limits["max_rate_phrases"]), "items": phrase}},
        "required": ["column", "value", "asked_as"], "additionalProperties": False}
    return {"type": "object", "properties": {"phrases": {"type": "array", "maxItems": len(columns) * len(values), "items": row}},
            "required": ["phrases"], "additionalProperties": False}


def state_columns(item: Mapping[str, Any], info: Mapping[str, Any], allowed: Mapping[str, Sequence[str]],
                  whole: Sequence[str], most: int) -> list[dict[str, Any]]:
    """The columns of a table whose ways of asking are wanted: yes/no columns (a 0/1 number column is one), status columns
    with few values (only the values enough people hold, `allowed`) and number columns of a quantity (waiting, duration)."""
    out = []
    for name, entry in item["columns"].items():
        column = info.get(name)
        if column is None:
            continue
        flag = entry.role == gm.R_YESNO or (gm.base_type(column.type_name) in whole and column.share_of_one
                                             and (column.distinct_count or 0) <= 2 and entry.role != gm.R_ID)
        held = sorted(allowed.get(entry.id, ()))
        if flag:
            out.append({"column": name, "kind": "yes_no", "values": ["yes", "no"]})
        elif entry.role == gm.R_GROUP and held and (column.distinct_count or len(held)) <= most:
            out.append({"column": name, "kind": "status", "values": held})
        elif entry.role == gm.R_QUANTITY:
            out.append({"column": name, "kind": "quantity", "values": [""]})
    return out


def choice_schema(count: int) -> dict[str, Any]:
    number = {"type": "integer", "enum": list(range(1, count + 1))}
    return {"type": "object", "properties": {"numbers": {"type": "array", "maxItems": count, "items": number}},
            "required": ["numbers"], "additionalProperties": False}


# ------------------------------------------------------------------------------------------------ the checks

def _contains(text: str, phrase: str) -> bool:
    return bool(re.search(rf"(?<![\w-]){re.escape(phrase)}(?![\w-])", text, re.IGNORECASE))


class Checks:
    """What a name may not be. A refused name is dropped; it never refuses the rest of the reply."""

    def __init__(self, build: Any, *, config_service: Any, hidden: Sequence[str] = (),
                 stored: Sequence[str] = ()) -> None:
        self.limits = {k: config_service.engine_setting(_SECTION, k) for k in (
            "max_words", "max_length", "max_meaning", "max_table_names", "max_column_names", "max_verbs", "filler_words",
            "role_choices", "money_words", "max_rate_phrases", "max_rate_words", "max_rate_length",
            "phrase_ends")}
        settings = gm.Settings.read(config_service)
        words = config_service.engine_setting("answer", "question_plan_words")
        descriptive = {w.casefold() for w in words.get("figure_words", ())}  # "value", "amount": they name a figure
        blocked: list[str] = [*config_service.engine_setting("answer", "condition_words"), *language.load().months]
        for key in ("time", "rank", "rank_by_group", "split", "personal"):
            blocked.extend(words.get(key, ()))
        for key in ("numbers", "operations"):
            for found in words.get(key, {}).values():
                blocked.extend(found)
        self.blocked = tuple(dict.fromkeys(w for w in blocked if w.casefold() not in descriptive))
        self.hidden = tuple(hidden)
        self.stored = tuple({s.casefold() for s in (str(v).strip() for v in stored) if len(s) > 1})
        self.own: dict[str, set[str]] = {}  # entry id -> the names it has by itself
        for e in build.entries:
            found = {e.name, gm.spoken(e.column or e.table)}
            if e.kind == gm.TABLE:
                found.update(gm.table_forms(e.table.split(".")[-1], settings))
            self.own[e.id] = {" ".join(str(n).split()).casefold() for n in found if n}
        plain = language.load().filler_words
        self.empty = frozenset(w.casefold() for w in (*plain, *words.get("harmless", ()),
                                                      *config_service.engine_setting("answer", "pure_relationship_verbs")))
        self.never = frozenset(w.casefold() for w in (*self.blocked, *language.load().months))
        self.states = frozenset(w.casefold() for w in config_service.engine_setting("answer", "state_words"))
        self.personal = tuple({n for e in build.entries if e.role == gm.R_PERSONAL for n in self.own[e.id]})
        self.money = frozenset(self.one(str(w)) for w in self.limits["money_words"])
        self.own_one = {i: {self.one(n) for n in names} for i, names in self.own.items()}
        self.title = {e.id: frozenset(self._ones(gm.spoken(e.column or e.table.split(".")[-1]))) for e in build.entries}
        self.kinds: dict[str, frozenset[str]] = {}  # entry id -> the money kinds its own name or confirmed role says
        for e in build.entries:
            said = [*self.own[e.id], *([e.role.replace("_", " ")] if getattr(e, "state", "") == kl.CONFIRMED else [])]
            self.kinds[e.id] = frozenset(w for text in said for w in self._ones(text) if w in self.money)

    @staticmethod
    def _ones(text: str) -> list[str]:
        """The words of a name in one comparison form (never shown): singular and plural give the same, also "movie" /
        "movies" and "city" / "cities"."""
        out = []
        for word in _WORD.findall(text.casefold()):
            if len(word) > 2 and word.endswith("s") and not word.endswith("ss"):
                word = word[:-1]
                if word.endswith(("xe", "che", "she", "sse")):
                    word = word[:-1]
            out.append(word[:-2] + "y" if len(word) > 3 and word.endswith("ie") else word)
        return out

    def one(self, text: str) -> str:
        """The form two names are compared in: "Clients" and "client" are the same name."""
        return " ".join(self._ones(text))

    def name(self, subject: str, word: Any, *, drop_filler: bool = True) -> str:
        """The name as it is kept, or "" (refused)."""
        if not isinstance(word, str):
            return ""
        parts = word.strip(_AROUND).split()  # a model's reply may leave brackets or quotes around a word
        if drop_filler:
            filler = {f.casefold() for f in self.limits["filler_words"]}
            parts = [p for p in parts if p.casefold().strip(".,;:()") not in filler]
        clean = " ".join(parts).strip(_AROUND)
        tokens = _WORD.findall(clean)
        folded = clean.casefold()
        if (not tokens or len(tokens) > int(self.limits["max_words"]) or len(clean) > int(self.limits["max_length"])
                or any(c.isdigit() for c in clean) or folded in self.own.get(subject, ())
                or any(self.one(clean) in names for other, names in self.own_one.items() if other != subject)
                # learned (not typed by the admin): another kind of money than the entry is a wrong name
                or (drop_filler and {w for w in self._ones(clean) if w in self.money} - self.kinds.get(subject, frozenset()))
                or any(_contains(clean, bad) for bad in (*self.blocked, *self.personal))
                or any(value in folded and _contains(folded, value) for value in self.stored)
                or (self.hidden and km.redact_hidden(clean, self.hidden) != clean)):
            return ""
        return clean

    def rate_phrase(self, entry: Any, word: Any) -> str:
        """A way to ask for a typed rate, or "". The target is exact (the card shows the whole definition), so words of a
        condition may stand in it; a period, a value the definition does not name, a number it does not have, a personal
        or hidden word may not."""
        clean = " ".join(word.split()).strip(_AROUND) if isinstance(word, str) else ""
        tokens = _WORD.findall(clean.casefold())
        rule = f"{entry.rule} {entry.name} {entry.meaning}".casefold()
        if (not tokens or len(tokens) > int(self.limits["max_rate_words"]) or len(clean) > int(self.limits["max_rate_length"])
                or any(t not in _WORD.findall(rule) for t in tokens if t.isdigit())
                or any(_contains(clean, m) for m in language.load().months)
                or any(_contains(clean, bad) for bad in self.personal)
                or any(_contains(clean, v) and v not in rule for v in self.stored)
                or (self.hidden and km.redact_hidden(clean, self.hidden) != clean)):
            return ""
        return clean

    def state_phrase(self, word: Any) -> str:
        """A way to ask for a yes/no side, a status value or a duration, or "". A closing small word is dropped ("waited on"
        is kept as "waited"); a number, a month, a stored value, a personal or hidden word may not stand in it."""
        parts = word.strip(_AROUND).split() if isinstance(word, str) else []
        ends = {w.casefold() for w in self.limits["phrase_ends"]}
        while len(parts) > 1 and parts[-1].casefold() in ends:
            parts.pop()
        clean = " ".join(parts).strip(_AROUND)
        tokens = _WORD.findall(clean)
        if (not tokens or len(tokens) > int(self.limits["max_rate_words"]) or len(clean) > int(self.limits["max_rate_length"])
                or any(c.isdigit() for c in clean) or any(_contains(clean, m) for m in language.load().months)
                or any(_contains(clean, bad) for bad in self.personal) or clean.casefold() in self.stored
                or (self.hidden and km.redact_hidden(clean, self.hidden) != clean)):
            return ""
        return clean

    def verb(self, word: Any) -> str:
        """A verb as it is kept, or "": one or two plain words that are no value, no name, no hidden or personal word and
        none of the question words ("only", "last"). A state word ("paid") may be one: a stored value never is."""
        clean = " ".join(word.split()).strip(_AROUND).casefold() if isinstance(word, str) else ""
        tokens = clean.split()
        if (not tokens or len(tokens) > 2 or len(clean) > int(self.limits["max_length"])
                or not all(t.isalpha() and len(t) > 2 for t in tokens)
                or any(t in self.empty or (t in self.never and t not in self.states) for t in tokens)
                or any(self.one(clean) in names for names in self.own_one.values())
                or any(_contains(clean, bad) for bad in self.personal)
                or clean in self.stored
                or (self.hidden and km.redact_hidden(clean, self.hidden) != clean)):
            return ""
        return clean

    def verbs(self, item: Mapping[str, Any], reply: Any) -> dict[str, list[str]]:
        """Column ("" = one row of the table) -> its verbs. A verb that the name of ONE date column of the table says
        ("shipped" - shipped date) belongs to that date and to nothing else; its value of a state column changes nothing."""
        allowed = [ROW, *event_columns(item)]
        dates = {n: {plan_rules._verb_stem(w) for w in gm.words_of(n)} for n, e in item["columns"].items() if e.role == gm.R_DATE}
        out: dict[str, list[str]] = {}
        for row in reply if isinstance(reply, list) else ():
            if not isinstance(row, Mapping) or row.get("column") not in allowed or not isinstance(row.get("words"), list):
                continue
            for word in row["words"]:
                named = [n for n, stems in dates.items() if isinstance(word, str) and plan_rules._verb_stem(word.casefold()) in stems]
                column = named[0] if len(named) == 1 else row["column"]
                stored, self.stored = self.stored, () if len(named) == 1 else self.stored
                clean = self.verb(word)
                self.stored = stored
                if clean and clean not in out.setdefault(column, []) and len(out[column]) < int(self.limits["max_verbs"]):
                    out[column].append(clean)
        return {c: v for c, v in out.items() if v}

    def sentence(self, text: Any) -> str:
        clean = " ".join(text.split()) if isinstance(text, str) else ""
        if (not clean or len(clean) > int(self.limits["max_meaning"]) or _contains(clean, gm.R_UNKNOWN)
                or (self.hidden and km.redact_hidden(clean, self.hidden) != clean)):
            return ""
        return clean

    def names(self, subject: str, words: Any, most: int) -> list[str]:
        found: dict[str, str] = {}
        for word in words if isinstance(words, list) else ():
            clean = self.name(subject, word)
            if clean:
                found.setdefault(clean.casefold(), clean)
        return list(found.values())[:int(most)]

    def shared(self, found: Mapping[str, Mapping[str, Any]]) -> dict[str, str]:
        """A name (compared form) that more than one entry got -> the ONE entry that keeps it, "" on a real tie (no entry
        keeps it). `found`: entry id -> its names, row sentence ("one") and meaning. The fit, strongest first: the name's
        words in the entry's own name; the entry is the plain thing the others are named after ("film" before "film text");
        the name's words in its row sentence; in its meaning."""
        seen: dict[str, set[str]] = {}
        for subject, content in found.items():
            for word in content.get("names") or ():
                seen.setdefault(self.one(word), set()).add(subject)
        out = {}
        for word, subjects in seen.items():
            if len(subjects) < 2:
                continue
            said = set(word.split())

            def fit(subject: str) -> tuple[int, int, int, int]:
                title = self.title.get(subject, frozenset())
                others = [self.title.get(s, frozenset()) for s in subjects if s != subject]
                plain = bool(title) and any(title < o for o in others) and not any(o and o < title for o in others)
                content = found[subject]
                return (len(said & title), int(plain), len(said & set(self._ones(str(content.get("one") or "")))),
                        len(said & set(self._ones(str(content.get("meaning") or "")))))

            best = max(fit(s) for s in subjects)
            winners = [s for s in subjects if fit(s) == best]
            out[word] = winners[0] if len(winners) == 1 else ""
        return out

    def reply(self, reply: Any, item: Mapping[str, Any]) -> list[dict[str, Any]] | None:
        """The suggestions of one table (arguments of `knowledge_layer.suggestion_item`), None for a bad reply."""
        if not isinstance(reply, Mapping) or not isinstance(reply.get("columns"), list):
            return None
        rows = reply["columns"]
        if not all(isinstance(r, Mapping) and isinstance(r.get("column"), str) for r in rows) \
                or sorted(r["column"] for r in rows) != sorted(item["columns"]):
            return None
        table_is, one = self.sentence(reply.get("table_is")), self.sentence(reply.get("one_row_is"))
        if not table_is:
            return None
        roles = {r["column"]: r["role"] for r in reply.get("roles") or () if isinstance(r, Mapping)
                 and r.get("column") in item["columns"] and r.get("role") in self.limits["role_choices"]
                 and item["columns"][r["column"]].role == gm.R_UNKNOWN}
        out = [{"subject": item["id"], "meaning": table_is, "one": one, "role": "", "learned_from": item["mark"],
                "names": self.names(item["id"], reply.get("table_names"), self.limits["max_table_names"])}]
        for row in rows:
            entry = item["columns"][row["column"]]
            names = self.names(entry.id, row.get("everyday_names"), self.limits["max_column_names"])
            if entry.role in _FIGURE_ROLES:
                names += [n for n in self.names(entry.id, row.get("asked_as"), self.limits["max_verbs"]) if n not in names]
            out.append({"subject": entry.id, "meaning": self.sentence(row.get("meaning")), "one": "",
                        "role": roles.get(row["column"], ""), "names": names, "learned_from": item["mark"]})
        return out


def stored_values(store: Any, generation: int, source_id: str) -> tuple[str, ...]:
    """Every text value the generation holds for word search (never sent; only to refuse a name that is a value)."""
    try:
        if not (store.gen_dir(generation) / vs.VALUES_FILE).exists():
            return ()
        with store.reader_for(generation) as reader:
            held = vs.load(store, reader.read_file(vs.VALUES_FILE)).get(source_id) or {}
    except Exception:  # noqa: BLE001 - unreadable: the answers read the columns live then, too
        _LOG.warning("layer_learn_values_not_read", exc_info=True)
        return ()
    found: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, Mapping):
            for part in value.values():
                walk(part)
        elif isinstance(value, list):
            for part in value:
                walk(part)

    walk(held.get("columns") or {})
    return tuple(found)


# ------------------------------------------------------------------------------------------------ the job

class Learner:
    """One per app. `knowledge()` = the admin's view of the connected source (store, source_id, _pack) or None."""

    def __init__(self, knowledge: Callable[[], Any], ai: Any, config_service: Any) -> None:
        self._knowledge, self._ai, self._svc = knowledge, ai, config_service
        self._wake, self._stopped = threading.Event(), threading.Event()
        self._one = threading.Lock()
        self._again: set[str] = set()  # "Learn again": tables to ask although nothing changed
        self._again_all = False
        self._failed: set[str] = set()  # marks whose reply was bad; kept with the state, asked again by "Learn now"
        # kept beside the work file: paused, the failed marks, the replies of the unfinished table, seconds and number of calls
        self._memory: dict[str, Any] | None = None
        # person9: `collect()` = (dialect, tables with the open columns the model may be asked about); None = no source
        self.collect: Callable[[], Any] | None = None
        # `states()` = column id -> the values a model may be given (enough people hold each); None = no value is sent
        self.states: Callable[[], Mapping[str, Sequence[str]]] | None = None
        self._collected: tuple[str, Any] | None = None  # (structure, collect()) of the round that is not finished
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    # ---- running ----------------------------------------------------------------------------------------------------

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="layer-learner", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stopped.set()
        self._wake.set()

    def _run(self) -> None:
        while not self._stopped.is_set():
            self._wake.wait(float(self._svc.engine_setting(_SECTION, "check_seconds")))
            self._wake.clear()
            if self._stopped.is_set():
                return
            try:
                self.judge_columns()
                self.step()
            except Exception:  # noqa: BLE001 - meanings are never needed to answer; the next round tries again
                _LOG.warning("layer_learn_failed", exc_info=True)

    def ask_columns(self, prompt: str, system: str, schema: Mapping[str, Any], tokens: int) -> Any:
        """`column_model.judge_table`: one table's columns, asked like every other learning call. None = stop, people wait."""
        if self._stopped.is_set() or not self._ai.idle() or not self._may():
            return None
        began = getattr(self._ai, "gave_way", 0)
        reply = self._ai.learn_form(prompt, system_prompt=system, schema=schema, think=False,
                                    seconds=float(self._svc.engine_setting("generated_measures", "person_model_timeout_seconds")),
                                    max_tokens=tokens)
        if reply is None and getattr(self._ai, "gave_way", 0) != began:
            return None
        return reply if isinstance(reply, Mapping) else {}

    def judge_columns(self) -> None:
        """Each structure once: table by table the model is asked about the open columns. What it finds is listed for the
        admin at once, and closed at once when the admin's switch says so."""
        knowledge = self._knowledge()
        if knowledge is None:
            return
        self._apply_found(knowledge)
        generation = knowledge.store.active_generation()
        snapshot = None if generation is None else kb.read_structure(knowledge.store, generation, knowledge.source_id)
        if self.collect is None or snapshot is None or not column_model.ready(self._svc):
            return
        source = knowledge.source_id
        structure = hashlib.sha256(json.dumps(sorted(
            [t.schema_name, t.name, c.name, c.type_name] for t in snapshot.tables for c in t.columns)).encode("utf-8")).hexdigest()
        if column_model.judged(source, structure):
            return
        self._state(knowledge)
        if not (self._ai.idle() and self._may()):
            return
        if self._collected is None or self._collected[0] != structure:
            self._collected = (structure, self.collect())
        dialect, tables = self._collected[1]
        for item in tables:
            answers = column_model.judge_table(item, self._svc, self.ask_columns)
            if answers is None:
                return  # people first: the answered tables are kept
            held = column_model.found(source)
            table = am.physical_name(dialect, item["schema"], item["table"])
            for column, answer in answers.items():
                points = item["persons"] or bool(item["shared"])
                subject = f"{table}.{column}"
                if subject not in held and (answer == column_model.ONE_PERSON or answer == column_model.UNSURE and points):
                    column_model.note(source, subject, table=table, column=column, answer=answer, state=column_model.SUGGESTED)
            self._apply_found(knowledge)  # in force as soon as the table is judged
        column_model.set_judged(source, structure)
        self._collected = None

    def _apply_found(self, knowledge: Any) -> None:
        """With the admin's switch on, what is listed is closed by the ordinary "Keep hidden" decision."""
        if admin_choice(self._svc, "closes_columns") is not True:
            return
        waiting = [s for s, i in column_model.found(knowledge.source_id).items() if i.get("state") == column_model.SUGGESTED]
        generation = knowledge.store.active_generation()
        if not waiting or generation is None:
            return
        with knowledge.store.reader_for(generation) as reader:  # what a person has decided stays theirs
            held = {c.subject for c in kb.confirmations_from_items(reader.read_items())
                    if c.kind == gm.Q_MEASURE and c.choice not in (gm.WITHDRAWN, gm.TAKEN)}
        for subject in waiting:
            if subject not in held and knowledge.choose(
                    subject, gm.HIDDEN, by=column_model.BY_AI, name="", words=(), time_column="") == "saved":
                column_model.note(knowledge.source_id, subject, state=column_model.CLOSED)

    def learn_now(self, *, again: bool = False) -> None:
        """The page's "Learn now" / "Learn again"."""
        knowledge = self._knowledge()
        if knowledge is not None:
            self._state(knowledge)
            self._failed.clear()
            self._memory["paused"] = False
            self._save(knowledge)
        self._again_all = self._again_all or again
        getattr(self._ai, "learn_at_once", lambda: None)()
        self._wake.set()

    def pause(self) -> None:
        """The page's "Pause": kept over a restart until "Learn now"."""
        knowledge = self._knowledge()
        if knowledge is not None:
            self._state(knowledge)["paused"] = True
            self._save(knowledge)
        getattr(self._ai, "stop_learning", lambda: None)()

    # ---- the kept state ---------------------------------------------------------------------------------------------

    def _state(self, knowledge: Any) -> dict[str, Any]:
        with self._lock:
            if self._memory is None or self._memory.get("source") != knowledge.source_id:
                try:
                    held = json.loads((Path(knowledge.store.root) / STATE_FILE).read_text(encoding="utf-8"))
                    assert held["source"] == knowledge.source_id
                except (OSError, ValueError, KeyError, TypeError, AssertionError):
                    held = {}
                self._memory = {"source": knowledge.source_id, "paused": bool(held.get("paused")),
                                "calls": dict(held.get("calls") or {}), "seconds": float(held.get("seconds") or 0),
                                "count": int(held.get("count") or 0), "states": list(held.get("states") or ())}
                self._failed = set(held.get("failed") or ())
            return self._memory

    def _save(self, knowledge: Any) -> None:
        with self._lock:
            path = Path(knowledge.store.root) / STATE_FILE
            part = path.with_suffix(".part")
            part.write_text(json.dumps({**(self._memory or {}), "failed": sorted(self._failed)}, ensure_ascii=False),
                            encoding="utf-8")
            os.replace(part, path)

    def _wait(self) -> float:
        return float(getattr(self._ai, "learn_wait", lambda: 0)())

    def _may(self) -> bool:
        return not (self._memory or {}).get("paused") and not self._wait()

    # ---- reading ----------------------------------------------------------------------------------------------------

    def _source(self) -> tuple[Any, int, Any, Any, tuple[str, ...]] | None:
        knowledge = self._knowledge()
        if knowledge is None:
            return None
        store, source_id = knowledge.store, knowledge.source_id
        generation = store.active_generation()
        snapshot = None if generation is None else kb.read_structure(store, generation, source_id)
        if snapshot is None:
            return None
        how = store.layer_sources.get(source_id)
        extra = tuple(how.hidden()) if how is not None else ()
        hidden = tuple(sorted({*extra, *kb.read_hidden_names(store, generation)}))
        build = gm.current_build(store, source_id, config_service=self._svc, pack=getattr(knowledge, "_pack", None) or {},
                                 hidden_names=hidden)
        return (knowledge, generation, snapshot, build, hidden) if build is not None else None

    def _learned(self, store: Any, generation: int) -> dict[str, str]:
        """entry id -> mark of the input its published suggestion was learned from."""
        with store.reader_for(generation) as reader:
            items = reader.read_items()
        return {i.subject: str(i.content.get("learned_from") or "") for i in items
                if i.kind == kl.SUGGESTION_KIND and i.owner == "system" and i.content.get("origin") == kl.AI}

    def status(self) -> dict[str, Any]:
        """For the layer page: {"done", "total", "text"}."""
        found = self._source()
        done = total = left = 0
        if found is not None:
            knowledge, generation, snapshot, build, hidden = found
            items = table_inputs(build, snapshot, hidden)
            learned = self._learned(knowledge.store, generation)
            pending = self._held(knowledge)[0]
            total = len(items)
            for i in items:  # a table is learned when its figures are chosen too
                held = pending.get(i["table"], {})
                held = held if held.get("mark") == i["mark"] else {}
                done += (learned.get(i["id"]) == i["mark"] or bool(held)) and not held.get("figures")
                # calls still to come: two prompts and a choice per table, then one choice per figure
                if held.get("figures"):
                    left += len(held["figures"])
                elif not held and learned.get(i["id"]) != i["mark"]:
                    self._state(knowledge)
                    if i["mark"] not in self._failed:
                        left += 3 + len(thing_input(i)[1])
        key = "LAYER-MEANINGS-PROGRESS" if done else "LAYER-MEANINGS-NONE"
        out = {"done": done, "total": total, "text": str(self._svc.get_message(key, done=done, total=total))}
        state = "done"
        if left:
            memory = self._state(found[0])
            state = ("paused" if memory["paused"] else "no_model" if self._ready() is None
                     else "waiting" if self._wait() else "running")
        out["state"] = state
        if state in ("paused", "waiting", "running"):
            minutes = max(1, math.ceil(memory["seconds"] / memory["count"] * left / 60)) if memory["count"] else 0
            key = "LAYER-LEARN-" + state.upper() + ("-TIME" if minutes and state != "paused" else "")
            quiet = admin_choice(self._svc, "learn_quiet_minutes")
            out["text"] = str(self._svc.get_message(key, done=done, total=total, minutes=minutes, quiet=quiet))
        return out

    # ---- the work file ----------------------------------------------------------------------------------------------

    @staticmethod
    def _held(knowledge: Any) -> tuple[dict[str, Any], list[str]]:
        """(table -> what is learned and not yet published, with the figures still to choose; the shared names)."""
        try:
            held = json.loads((Path(knowledge.store.root) / PENDING_FILE).read_text(encoding="utf-8"))
            if held["source"] != knowledge.source_id:
                return {}, []
            return dict(held["tables"]), list(held.get("shared") or ())
        except (OSError, ValueError, KeyError, TypeError):
            return {}, []

    @staticmethod
    def _keep(knowledge: Any, tables: Mapping[str, Any], shared: Sequence[str]) -> None:
        path = Path(knowledge.store.root) / PENDING_FILE
        part = path.with_suffix(".part")
        part.write_text(json.dumps({"source": knowledge.source_id, "tables": dict(tables), "shared": sorted(shared)},
                                   ensure_ascii=False), encoding="utf-8")
        os.replace(part, path)

    # ---- one round --------------------------------------------------------------------------------------------------

    def _ready(self) -> Any:
        if str(self._svc.load().get("model.source")) != "local":
            return None
        return self._ai.ready_adapter()

    def _setting(self, key: str) -> Any:
        return self._svc.engine_setting(_SECTION, key)

    def step(self) -> int:
        """Ask every table that is not learned, then every figure still to choose, then publish once. Returns the number of
        tables published."""
        with self._one:
            found = self._source()
            if found is None:
                return 0
            knowledge, generation, snapshot, build, hidden = found
            self._state(knowledge)
            items = sorted(table_inputs(build, snapshot, hidden), key=lambda i: -i["links"])  # most linked first
            learned = self._learned(knowledge.store, generation)
            pending, shared = self._held(knowledge)
            if self._again_all:
                self._again_all = False
                self._again = {i["table"] for i in items}
                pending, shared = {}, []
                self._keep(knowledge, {}, [])
                self._memory["calls"] = {}
                self._memory["states"] = []
            pending = {t: v for t, v in pending.items()
                       if any(i["table"] == t and i["mark"] == v.get("mark") for i in items)}
            todo = [i for i in items if i["mark"] not in self._failed and i["table"] not in pending
                    and (learned.get(i["id"]) != i["mark"] or i["table"] in self._again)]
            checks = Checks(build, config_service=self._svc, hidden=hidden,
                            stored=stored_values(knowledge.store, generation, knowledge.source_id))
            asking = admin_choice(self._svc, "asking_words") is True
            if asking and self._may() and self._ready() is not None:
                self._rates(knowledge, checks, generation, build, learned)
                generation = knowledge.store.active_generation()
            if (todo or any(v.get("figures") for v in pending.values())) and self._may() and self._ready() is not None:
                going = all(self._table(knowledge, checks, item, pending, shared) for item in todo)
                for item in items if going else ():
                    if not self._figures(knowledge, checks, item, pending, shared):
                        break
            if (not self._ai.idle() or not self._may()) and self._ready() is not None \
                    and self._unfinished(items, learned, pending) \
                    and sum(bool(v.get("items")) for v in pending.values()) < int(self._setting("publish_tables")):
                return 0  # a question came: a few words would change the list every time; kept for a whole batch
            done = self._publish(knowledge, checks, pending, shared)
            if asking and self._may() and self._ready() is not None:
                self._states(knowledge, checks, snapshot, items)
            return done

    def _rates(self, knowledge: Any, checks: Checks, generation: int, build: Any, learned: Mapping[str, str]) -> None:
        """Every typed rate not asked about yet: the ways people ask for it, kept as AI names of that rate (doubtful until
        the admin's Yes). Two rates may get the same phrase: then both are offered."""
        for entry in rate_entries(build):
            mark = rate_mark(entry)
            if learned.get(entry.id) == mark or mark in self._failed:
                continue
            sent = {"name": entry.name, "also_called": [w for w, _, _ in entry.names if w != entry.name],
                    "definition": entry.meaning}
            going, reply = self._call(json.dumps(sent, ensure_ascii=False), self._svc.load_prompt("layer_rate_prompt"),
                                      rate_schema(checks.limits), int(self._setting("rate_tokens")))
            if not going:
                return
            found = reply.get("asked_as") if isinstance(reply, Mapping) else None
            if not isinstance(found, list):
                self._failed.add(mark)
                self._save(knowledge)
                continue
            typed = {w.casefold() for w, _, _ in entry.names}
            names = list(dict.fromkeys(p for p in (checks.rate_phrase(entry, w) for w in found)
                                       if p and p.casefold() not in typed))
            item = kl.suggestion_item(entry.id, names=names, meaning="", learned_from=mark)
            made = kb.republish(knowledge.store, generation, add_items=[item])
            knowledge.store.note_words_only(generation, made.gen_id)
            generation = made.gen_id

    def _states(self, knowledge: Any, checks: Checks, snapshot: Any, items: Sequence[Mapping[str, Any]]) -> None:
        """One short call per table with a yes/no, status or quantity column: how people ask for each side, value or
        duration. Kept as AI names of "column=value" (of the column for a quantity), doubtful until the admin's Yes."""
        allowed = self.states() if self.states is not None else {}
        infos = {am.physical_name(snapshot.dialect, t.schema_name, t.name): {c.name: c for c in t.columns}
                 for t in snapshot.tables}
        whole = gm.Settings.read(self._svc).integer_discount_types
        for item in items:
            columns = state_columns(item, infos.get(item["table"], {}), allowed, whole, int(self._setting("max_state_values")))
            if not columns:
                continue
            sent = json.dumps({"table": item["sent"]["table"], "columns": columns}, ensure_ascii=False)
            mark = hashlib.sha256(sent.encode("utf-8")).hexdigest()[:16]
            if mark in self._memory["states"] or mark in self._failed:
                continue
            wanted = {c["column"]: c for c in columns}
            schema = states_schema(list(wanted), list(dict.fromkeys(v for c in columns for v in c["values"])), checks.limits)
            going, reply = self._call(sent, self._svc.load_prompt("layer_states_prompt"), schema,
                                      int(self._setting("states_tokens")))
            if not going:
                return
            found = reply.get("phrases") if isinstance(reply, Mapping) else None
            if not isinstance(found, list):
                self._failed.add(mark)
                self._save(knowledge)
                continue
            said: dict[str, list[str]] = {}
            for row in found:
                column = wanted.get(row.get("column")) if isinstance(row, Mapping) else None
                if column is None or row.get("value") not in column["values"] or not isinstance(row.get("asked_as"), list):
                    continue
                entry = item["columns"][column["column"]]
                subject = f"{entry.id}={row['value']}" if row["value"] else entry.id
                names = said.setdefault(subject, [])
                names += [p for p in (checks.state_phrase(w) for w in row["asked_as"]) if p and p not in names]
            add = [kl.suggestion_item(subject, names=names, learned_from=mark,
                                      origin=kl.AI if "=" in subject else kl.LEARNED)  # never over the table's own item
                   for subject, names in said.items() if names]
            if add:
                generation = knowledge.store.active_generation()
                made = kb.republish(knowledge.store, generation, add_items=add)
                knowledge.store.note_words_only(generation, made.gen_id)
            self._memory["states"].append(mark)
            self._save(knowledge)

    def _unfinished(self, items: Sequence[Mapping[str, Any]], learned: Mapping[str, str],
                    pending: Mapping[str, Any]) -> bool:
        """A table still to ask or a figure still to choose."""
        return any(v.get("figures") for v in pending.values()) or any(
            i["mark"] not in self._failed and i["table"] not in pending and learned.get(i["id"]) != i["mark"] for i in items)

    def _call(self, text: str, system: str, schema: Mapping[str, Any], tokens: int) -> tuple[bool, Any]:
        """One call. (False, None): stop this round (no model, closing, or people are waiting for it)."""
        mark = hashlib.sha256(json.dumps([system, text, schema], sort_keys=True).encode("utf-8")).hexdigest()
        if mark in self._memory["calls"]:  # answered before the learning was stopped: not asked again
            return True, self._memory["calls"][mark]
        adapter = self._ready()
        if adapter is None or self._stopped.is_set() or not self._ai.idle() or not self._may():
            return False, None
        began = time.monotonic()
        gave_way = getattr(self._ai, "gave_way", 0)
        reply = self._ai.learn_form(text, system_prompt=system, schema=schema, think=bool(self._setting("think")),
                                    seconds=float(self._setting("seconds")), max_tokens=tokens)
        if reply is None and getattr(self._ai, "gave_way", 0) != gave_way:
            return False, None  # a question stopped the call: no bad reply, asked again later
        if self._ready() is not adapter:
            return False, None  # the model stopped or was replaced: asked again later
        if isinstance(reply, Mapping):
            self._memory["calls"][mark] = reply
            self._memory["seconds"] += time.monotonic() - began
            self._memory["count"] += 1
            self._save(self._knowledge())
        return True, reply

    def _choose(self, checks: Checks, subject: str, what: str, meaning: str, columns: Sequence[str],
                candidates: Sequence[str]) -> tuple[bool, list[str]]:
        """The model picks, from the candidates that passed the checks, the words for exactly this entry."""
        mixed = list({checks.one(w): w for w in sorted(candidates, key=len, reverse=True)}.values())  # "client", not "clients"
        if not mixed:
            return True, []
        random.Random(subject).shuffle(mixed)
        figure = what == "figure"
        text = "\n".join([f"Entry: {sorted(checks.own[subject], key=len)[-1]} ({self._setting('what_' + what)})",
                          f"Meaning: {meaning}", f"Its columns: {', '.join(columns)}",
                          str(self._setting("ask_figure" if figure else "ask_thing")),
                          *(f"{n}. {word}" for n, word in enumerate(mixed, 1))])
        tokens = int(self._setting("choose_tokens_base")) + int(self._setting("choose_tokens_per_word")) * len(mixed)
        going, reply = self._call(text, self._svc.load_prompt("layer_choose_prompt"), choice_schema(len(mixed)), tokens)
        numbers = reply.get("numbers") if isinstance(reply, Mapping) else None
        return going, [mixed[n - 1] for n in dict.fromkeys(numbers if isinstance(numbers, list) else ())
                       if isinstance(n, int) and 0 < n <= len(mixed)]

    def _table(self, knowledge: Any, checks: Checks, item: Mapping[str, Any], pending: dict[str, Any],
               shared: Sequence[str]) -> bool:
        """Both prompts for one table and the choice of its names; its figures wait for their turn."""
        tokens = min(int(self._setting("tokens_base")) + int(self._setting("tokens_per_column")) * len(item["columns"]),
                     int(self._setting("tokens_max")))
        going, reply = self._call(json.dumps(item["sent"], ensure_ascii=False),
                                  self._svc.load_prompt("layer_words_prompt"), reply_schema(item, checks.limits), tokens)
        if not going:
            return False
        suggestions = checks.reply(reply, item)
        if suggestions is None:
            _LOG.warning("layer_learn_bad_reply")
            self._failed.add(item["mark"])
            self._memory["calls"] = {}  # a bad reply is not used again
            self._save(knowledge)
            return True
        given, figures = thing_input(item)
        tokens = min(int(self._setting("thing_tokens_base")) + int(self._setting("thing_tokens_per_figure")) * len(figures),
                     int(self._setting("tokens_max")))
        events = event_columns(item)
        tokens = min(tokens + int(self._setting("thing_tokens_per_event")) * len(events), int(self._setting("tokens_max")))
        going, second = self._call(given, self._svc.load_prompt("layer_thing_prompt"),
                                   thing_schema(figures, checks.limits, events), tokens)
        if not going:
            return False
        second = second if isinstance(second, Mapping) else {}  # no usable reply: the first prompt's names stand alone
        table, columns = suggestions[0], [c["name"] for c in item["sent"]["columns"]]
        most = int(checks.limits["max_table_names"])
        said = [*table["names"], *checks.names(item["id"], [*(second.get("one") or ()), *(second.get("many") or ())], most)]
        going, table["names"] = self._choose(checks, item["id"], "thing", table["meaning"], columns, said)
        if not going:
            return False
        rows = {r.get("column"): r.get("words") for r in second.get("figures") or () if isinstance(r, Mapping)}
        verbs = checks.verbs(item, second.get("events"))
        table["verbs"] = verbs.get(ROW, [])
        for column, suggestion in zip([r["column"] for r in reply["columns"]], suggestions[1:]):
            suggestion["verbs"] = verbs.get(column, [])
        later, ready = {}, [table]
        for column, suggestion in zip([r["column"] for r in reply["columns"]], suggestions[1:]):
            if column in figures:
                extra = checks.names(suggestion["subject"], rows.get(column), int(checks.limits["max_column_names"]))
                later[column] = {**suggestion, "names": [*suggestion["names"], *extra]}
            else:
                ready.append(suggestion)
        pending[item["table"]] = {"mark": item["mark"], "items": ready, "figures": later}
        self._again.discard(item["table"])
        self._keep(knowledge, pending, shared)
        self._memory["calls"] = {}  # the table is kept in the work file now
        self._save(knowledge)
        return True

    def _figures(self, knowledge: Any, checks: Checks, item: Mapping[str, Any], pending: dict[str, Any],
                 shared: Sequence[str]) -> bool:
        held = pending.get(item["table"]) or {}
        columns = [c["name"] for c in item["sent"]["columns"]]
        for column, suggestion in list((held.get("figures") or {}).items()):
            going, names = self._choose(checks, suggestion["subject"], "figure", suggestion["meaning"], columns,
                                        suggestion["names"])
            if not going:
                return False
            held["items"].append({**suggestion, "names": names})
            del held["figures"][column]
            self._keep(knowledge, pending, shared)
        return True

    def _publish(self, knowledge: Any, checks: Checks, pending: Mapping[str, Any], shared: Sequence[str]) -> int:
        fresh = {s["subject"]: s for held in pending.values() for s in held.get("items") or ()}
        if not fresh or self._stopped.is_set():
            return 0
        generation = knowledge.store.active_generation()
        with knowledge.store.reader_for(generation) as reader:
            published = {i.subject: i.content for i in reader.read_items()
                         if i.kind == kl.SUGGESTION_KIND and i.owner == "system" and i.content.get("origin") == kl.AI}
        # one name, two entries: the one it fits best keeps it; a real tie (also an earlier one) drops it from all
        owner = {**checks.shared({**published, **fresh}), **{word: "" for word in shared}}

        def keeps(subject: str, word: str) -> bool:
            return owner.get(checks.one(word), subject) == subject

        published = {s: c for s, c in published.items() if not s.startswith(rates.PREFIX) and "=" not in s}  # phrases are kept
        for subject, content in published.items():
            if subject not in fresh and not all(keeps(subject, w) for w in content.get("names") or ()):
                fresh[subject] = {"subject": subject, "names": content["names"], "meaning": content.get("meaning", ""),
                                  "one": content.get("one", ""), "role": content.get("role", ""),
                                  "learned_from": content.get("learned_from", ""), "verbs": content.get("verbs", [])}
        items = [kl.suggestion_item(**{**s, "names": [w for w in s["names"] if keeps(subject, w)]})
                 for subject, s in fresh.items()]
        made = kb.republish(knowledge.store, generation, add_items=items)  # raced: kept, next round
        knowledge.store.note_words_only(generation, made.gen_id)
        tables = sum(bool(held.get("items")) for held in pending.values())
        self._keep(knowledge, {t: {**held, "items": []} for t, held in pending.items() if held.get("figures")},
                   [word for word, subject in owner.items() if not subject])
        return tables

    # ---- the admin's words, for the layer page ----------------------------------------------------------------------

    def add_name(self, subject: str, word: str, *, by: str) -> bool:
        """The admin's own word for one entry; False: refused (condition, value, other entry's name, personal ...)."""
        found = self._source()
        if found is None:
            return False
        knowledge, generation, _snapshot, build, hidden = found
        if not any(e.id == subject and e.role != gm.R_PERSONAL for e in build.entries):
            return False
        checks = Checks(build, config_service=self._svc, hidden=hidden,
                        stored=stored_values(knowledge.store, generation, knowledge.source_id))
        clean = checks.name(subject, word, drop_filler=False)
        if not clean:
            return False
        kb.save_confirmations(knowledge.store, [kl.name_decision(subject, clean, kl.NAME_USE, by=by)])
        return True

    def reject_name(self, subject: str, word: str, *, by: str) -> bool:
        """"Delete" on the page: this name never comes back by itself."""
        knowledge = self._knowledge()
        if knowledge is None or not word.strip():
            return False
        kb.save_confirmations(knowledge.store, [kl.name_decision(subject, word, kl.NAME_REJECT, by=by)])
        return True
