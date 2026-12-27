"""Saved meanings (WP4): what a phrase means for one user, or, after an admin published it, for everyone.

One small table: owner, phrase, target (an entry, a column = value, or a whole reading), layer version, personal or
published. A meaning is a reading of words, never a number and never a right. ONE rule (`PlanWay._visible`): an entry is
shown, offered or used only when the person looking may NOW see everything in it (tables, columns, the rows its values
come from), and their own entry only while their rights are those of the Yes; else it is left out whole. An entry that a
new Build changed is unfit and not used. A saved word only ever leads to a card; a
published whole question answers without one only when the question is the same one.

Idea known from verified query repositories (Snowflake Cortex Analyst, Databricks Genie); idea only, no code taken.
Code reused: `question_plan.sentence`, `catalogue.listing`, the card and the calculation of `plan_way`."""

from __future__ import annotations

import hashlib
import itertools
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Mapping, Sequence

from autorag.engine import generated_measures as gm
from autorag.engine import language
from autorag.engine import question_plan as qp

FILE_NAME = "meanings.sqlite"
PERSONAL, PUBLISHED, REFUSED = "personal", "published", "refused"
READING, WORD = "reading", "word"
IN_USE, UNFIT = "in_use", "unfit"
_EVERYONE = ""  # the owner of what is published or refused


def normal(text: str) -> str:
    """The same question: letters, spaces and a closing mark aside. Signs inside (">", "-") stay: they change a question."""
    return " ".join(str(text).casefold().split()).rstrip(" .?!")


class Store:
    """The table. One file beside the knowledge store; it outlives every Build."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _open(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE IF NOT EXISTS meanings (id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, "
                     "phrase TEXT NOT NULL, kind TEXT NOT NULL, target TEXT NOT NULL, version TEXT NOT NULL, "
                     "status TEXT NOT NULL, saved_by TEXT NOT NULL, rights TEXT NOT NULL DEFAULT '', "
                     "UNIQUE (owner, phrase, status))")
        if "rights" not in {r["name"] for r in conn.execute("PRAGMA table_info(meanings)")}:  # an older file
            conn.execute("ALTER TABLE meanings ADD COLUMN rights TEXT NOT NULL DEFAULT ''")
        return conn

    def save(self, owner: str, phrase: str, kind: str, target: Mapping[str, Any], version: Mapping[str, str], *,
             rights: str, status: str = PERSONAL, by: str = "", most: int = 0) -> int | None:
        """The same owner and phrase again: the newest Yes stands. None: nothing to save, or the owner's list is full.
        `rights`: the mark of the saver's rights at this Yes; an entry without one is never seen."""
        owner = owner if status == PERSONAL else _EVERYONE
        key = normal(phrase)
        if not key or status == PERSONAL and not owner:
            return None
        with closing(self._open()) as conn, conn:
            if most and status == PERSONAL and conn.execute(
                    "SELECT COUNT(*) FROM meanings WHERE owner = ? AND status = ? AND phrase != ?",
                    (owner, status, key)).fetchone()[0] >= most:
                return None
            conn.execute("DELETE FROM meanings WHERE owner = ? AND phrase = ? AND status = ?", (owner, key, status))
            return conn.execute("INSERT INTO meanings (owner, phrase, kind, target, version, status, saved_by, rights) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (owner, key, kind, json.dumps(target, sort_keys=True),
                                                                json.dumps(dict(version), sort_keys=True), status,
                                                                by or owner, rights)).lastrowid

    def rows(self, query: str, values: Sequence[Any]) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        with closing(self._open()) as conn:
            found = conn.execute(query, tuple(values)).fetchall()
        return [{**dict(r), "target": json.loads(r["target"]), "version": json.loads(r["version"])} for r in found]

    def for_person(self, principal_id: str) -> list[dict[str, Any]]:
        """What counts for this person: their own and what was published."""
        return self.rows("SELECT * FROM meanings WHERE (owner = ? AND status = ?) OR status = ? ORDER BY id",
                         (principal_id, PERSONAL, PUBLISHED))

    def own(self, principal_id: str) -> list[dict[str, Any]]:
        return self.rows("SELECT * FROM meanings WHERE owner = ? AND status = ? ORDER BY id", (principal_id, PERSONAL))

    def shared(self) -> list[dict[str, Any]]:
        return self.rows("SELECT * FROM meanings WHERE status IN (?, ?) ORDER BY id", (PUBLISHED, REFUSED))

    def _delete(self, query: str, values: Sequence[Any]) -> bool:
        if not self.path.is_file():
            return False
        with closing(self._open()) as conn, conn:
            return conn.execute(query, tuple(values)).rowcount > 0

    def forget(self, principal_id: str, ident: int) -> bool:
        """A person's own saved word; nobody else's."""
        return self._delete("DELETE FROM meanings WHERE id = ? AND owner = ? AND status = ?", (ident, principal_id, PERSONAL))

    def unpublish(self, ident: int) -> bool:
        return self._delete("DELETE FROM meanings WHERE id = ? AND status IN (?, ?)", (ident, PUBLISHED, REFUSED))


# ---- what a meaning rests on ------------------------------------------------------------------------------------------

def refs(target: Mapping[str, Any]) -> list[str]:
    """Every entry a meaning names."""
    form = target.get("form")
    if form is None:
        return [target["entry"]]
    named = [form["column"], *form.get("split", ()), *(f["column"] for f in form.get("filters", ()))]
    return list(dict.fromkeys([*named, *(form[k] for k in ("per", "date") if form.get(k))]))


def signature(entry: Mapping[str, Any]) -> str:
    seen = [entry.get(k) or "" for k in ("id", "kind", "table", "role", "fingerprint")]
    return hashlib.sha256(json.dumps(seen).encode("utf-8")).hexdigest()[:16]


def version_of(target: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    known = {e["id"]: e for e in entries}
    return {i: signature(known[i]) for i in refs(target) if i in known}


def fits(row: Mapping[str, Any], everything: Sequence[Mapping[str, Any]]) -> bool:
    """The data still has what the meaning names, unchanged."""
    return version_of(row["target"], everything) == row["version"] and set(row["version"]) == set(refs(row["target"]))


def open_to(row: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> bool:
    """`entries` are cut by this person's rights: every entry named must be among them."""
    return set(refs(row["target"])) <= {e["id"] for e in entries}


def said_values(target: Mapping[str, Any]) -> list[tuple[str, str]]:
    """(column id, value) of every value a meaning holds."""
    if "value" in target:
        return [(target["entry"], target["value"])]
    return [(f["column"], f["value"]) for f in target.get("form", {}).get("filters", ())]


# ---- a reading, without its dates -----------------------------------------------------------------------------------

def reading_target(question: str, asked: str, form: Mapping[str, Any]) -> dict[str, Any]:
    """`asked`: the question with its relative dates made real. A date said as "last year" is kept as that, never as a year."""
    plain = {k: v for k, v in form.items() if k not in ("words_not_understood", "sure", "bindings")}
    if normal(question) == normal(asked):
        return {"form": plain}
    return {"form": {**plain, "year": 0, "month": 0}, "relative": True}


def form_now(row: Mapping[str, Any], asked: str) -> dict[str, Any] | None:
    """The reading for today. None: its relative date can not be worked out from the question, so it is not used."""
    form = dict(row["target"]["form"])
    if not row["target"].get("relative"):
        return form
    years = {int(y) for y in re.findall(r"(?<!\d)(?:19|20)\d\d(?!\d)", asked)}
    months = [n for n, name in enumerate(language.load().months, 1)
              if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", asked, re.IGNORECASE)]
    if len(years) != 1 or len(months) > 1:
        return None
    return {**form, "year": years.pop(), "month": months[0] if months else 0}


# ---- words ------------------------------------------------------------------------------------------------------------

def may_be_saved(phrase: str, conditions: Sequence[str]) -> bool:
    """A word can stand for an entry or a value. A condition, a negation or a number never does: it would be read away."""
    words = re.findall(r"[^\W_]+", phrase.casefold())
    closed = {c.casefold() for c in conditions}
    return bool(words) and not any(w in closed or any(c.isdigit() for c in w) for w in words)


def says(question: str, phrase: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(phrase)}(?![\w-])", " ".join(question.casefold().split())) is not None


def put(question: str, phrase: str, value: str) -> str:
    return re.sub(rf"(?<![\w-]){re.escape(phrase)}(?![\w-])", lambda _m: value, question, flags=re.IGNORECASE)


def readings(rows: Sequence[Mapping[str, Any]], most: int) -> list[dict[str, str]]:
    """phrase -> entry. A phrase with two meanings gives two readings, so both are offered and neither is taken alone."""
    said: dict[str, list[str]] = {}
    for row in rows:
        found = said.setdefault(row["phrase"], [])
        if row["target"]["entry"] not in found:
            found.append(row["target"]["entry"])
    if not said:
        return []
    return [dict(zip(said, picked)) for picked in itertools.islice(itertools.product(*said.values()), max(most, 1))]


# ---- draft pairs after a Build --------------------------------------------------------------------------------------

_OPERATION = (gm.OP_SUM, gm.OP_AVG, gm.ROWS)


def drafts(entries: Sequence[Mapping[str, Any]], wordings: Mapping[str, Sequence[str]], most: int
           ) -> list[dict[str, Any]]:
    """(question, reading) pairs written by code from figures that need no further Yes, in varied everyday wording. Plain
    totals and counts first, then the same split by one group of the same table."""
    listed = [e for e in qp.listed(entries) if e["role"] != gm.R_PERSONAL and not e.get("protected")]
    figures = [(e, op) for op in _OPERATION for e in listed if op in e["operations"]
               and (op == gm.ROWS) == (e["kind"] == gm.TABLE)]
    figures.sort(key=lambda pair: pair[1] == gm.OP_AVG)  # averages last
    out: list[dict[str, Any]] = []
    plain = {"filters": [], "split": [], "year": 0, "month": 0, "top": 0}

    def add(kind: str, form: dict[str, Any], **names: str) -> None:
        said = wordings.get(kind) or ()
        if not said:
            return
        number = sum(d["kind"] == kind for d in out)
        question = str(said[number % len(said)]).format(**{k: v.lower() for k, v in names.items()})
        if all(normal(question) != normal(d["question"]) for d in out):
            key = hashlib.sha256(json.dumps([normal(question), form], sort_keys=True).encode("utf-8")).hexdigest()[:16]
            out.append({"key": key, "kind": kind, "question": question, "form": form})

    for entry, operation in figures:
        add(operation, {"operation": operation, "column": entry["id"], **plain}, name=entry["name"])
    for entry, operation in figures:
        group = next((g for g in listed if g["group"] and g["kind"] != gm.TABLE and g["table"] == entry["table"]
                      and g["id"] != entry["id"]), None)
        if group is not None and operation != gm.OP_AVG:
            add("split_" + operation, {"operation": operation, "column": entry["id"], **plain, "split": [group["id"]]},
                name=entry["name"], group=group["name"])
    return out[:max(most, 0)]


def same_conditions(wording: str, draft: str, conditions: Sequence[str]) -> bool:
    """An admin's own wording says the same numbers, months and conditions as the draft it replaces."""
    closed = {c.casefold() for c in conditions} | {m.casefold() for m in language.load().months}

    def held(text: str) -> list[str]:
        return sorted(w for w in re.findall(r"[^\W_]+|[<>=%]", text.casefold())
                      if w in closed or not w.isalpha() and (any(c.isdigit() for c in w) or w in "<>=%"))

    return held(wording) == held(draft)
