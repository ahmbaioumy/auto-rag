"""stop11: two kinds of wrong figure, on four invented databases, every released number against own SQL.

1 "top N A by B": the group is the thing said right after "top N"/"which", B is only the figure, two buttons never give one list.
2 A word of the question that is not understood is never left out or swapped for a table, column or count of everything.
"""

from __future__ import annotations

import collections
import re
import sqlite3
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from autorag import app_main
from autorag.engine import generated_measures as gm
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm
from autorag.ui import understood_pages as up

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

# one shape, four vocabularies: group(of thing A) <- A (named) <- records -> B (named); records carry a kind, a quantity, a sum
_WORLDS = {
    "shop": ("categories", "category", "products", "product", "customers", "customer", "orders", "delivery_method",
             ("Courier", "Pickup", "Post"), "amount", "quantity"),
    "clinic": ("departments", "department", "doctors", "doctor", "patients", "patient", "visits", "visit_type",
               ("Remote", "Walkin", "Followup"), "fee_amount", "quantity"),
    "library": ("publishers", "publisher", "books", "book", "members", "member", "loans", "loan_channel",
                ("Desk", "Online", "Mobile"), "fine_amount", "quantity"),
    "transport": ("depots", "depot", "vehicles", "vehicle", "drivers", "driver", "trips", "trip_kind",
                  ("Night", "Express", "Charter"), "fare_amount", "quantity"),
}


def _make(path: Path, spec: tuple[Any, ...], seed: int) -> Path:
    groups, group, things, thing, others, other, records, kind, kinds, amount, qty = spec
    with sqlite3.connect(path) as conn:
        conn.execute(f"CREATE TABLE {groups} (id INTEGER PRIMARY KEY, {group}_name TEXT NOT NULL)")
        conn.executemany(f"INSERT INTO {groups} VALUES (?,?)", [(i, f"Grp{chr(64 + i)}") for i in range(1, 5)])
        conn.execute(f"CREATE TABLE {things} (id INTEGER PRIMARY KEY, {thing}_name TEXT NOT NULL, "
                     f"{group}_id INTEGER NOT NULL REFERENCES {groups}(id))")
        conn.executemany(f"INSERT INTO {things} VALUES (?,?,?)",
                         [(i, f"Alp{chr(64 + i)}", (i + seed) % 4 + 1) for i in range(1, 11)])
        conn.execute(f"CREATE TABLE {others} (id INTEGER PRIMARY KEY, {other}_name TEXT NOT NULL)")
        conn.executemany(f"INSERT INTO {others} VALUES (?,?)", [(i, f"Bet{chr(64 + i)}") for i in range(1, 16)])
        conn.execute(f"CREATE TABLE {records} (id INTEGER PRIMARY KEY, {thing}_id INTEGER NOT NULL REFERENCES {things}(id), "
                     f"{other}_id INTEGER NOT NULL REFERENCES {others}(id), {kind} TEXT NOT NULL, {qty} INTEGER NOT NULL, "
                     f"{amount} INTEGER NOT NULL)")
        conn.executemany(f"INSERT INTO {records} VALUES (?,?,?,?,?,?)",
                         [(i, (i * i + seed * i + i // 7) % 10 + 1, (i * (7 + seed) + i // 11) % 15 + 1, kinds[(i * 5 + i // 9) % 3],
                           (i * (5 + seed)) % 9 + 1, (i * (13 + seed)) % 97 + 1) for i in range(1, 281)])
    return path


def _sql(spec: tuple[Any, ...]) -> list[tuple[str, list[str] | None]]:
    """(question, the SQL of every meaning that may be shown; None: nothing but a refusal is right)."""
    groups, group, things, thing, others, other, records, kind, kinds, amount, qty = spec
    money, pieces = amount.replace("_", " "), qty
    a = f"{records} r JOIN {things} a ON a.id=r.{thing}_id"
    b = f"{records} r JOIN {others} b ON b.id=r.{other}_id"
    g = f"{a} JOIN {groups} g ON g.id=a.{group}_id"

    def top(label: str, key: str, value: str, source: str, n: int) -> str:
        return f"TOP {n} SELECT {label}, {value} FROM {source} GROUP BY {key} ORDER BY 2 DESC"

    def by(n: int, label: str, key: str, source: str, value: str) -> str:
        return top(label, key, value, source, n)

    of_a, of_b, of_g = (f"a.{thing}_name", "a.id"), (f"b.{other}_name", "b.id"), (f"g.{group}_name", "g.id")
    count, total, units = "COUNT(*)", f"SUM(r.{amount})", f"SUM(r.{qty})"
    first = kinds[0]
    return [
        (f"top 3 {things} by {money}", [by(3, *of_a, a, total)]),
        (f"top 3 {others} by {money}", [by(3, *of_b, b, total)]),
        (f"top 3 {things} by {pieces}", [by(3, *of_a, a, units)]),
        (f"top 3 {things} by {records}", [by(3, *of_a, a, count)]),
        (f"top 3 {others} by {records}", [by(3, *of_b, b, count)]),
        (f"top 3 {things} by {others}", [by(3, *of_a, a, f"COUNT(DISTINCT r.{other}_id)"), by(3, *of_a, a, count)]),
        (f"top 3 {others} by {things}", [by(3, *of_b, b, f"COUNT(DISTINCT r.{thing}_id)"), by(3, *of_b, b, count)]),
        (f"top 2 {groups} by {money}", [by(2, *of_g, g, total)]),
        (f"top 2 {groups} by {things}", [by(2, *of_g, f"{things} a JOIN {groups} g ON g.id=a.{group}_id", count)]),
        (f"Which {thing} has the most {records}?", [by(1, *of_a, a, count)]),
        (f"Which {other} has the most {money}?", [by(1, *of_b, b, total)]),
        (f"Which {group} has the most {records}?", [by(1, *of_g, g, count)]),
        (f"best 3 {things} by {others}", [by(3, *of_a, a, f"COUNT(DISTINCT r.{other}_id)"), by(3, *of_a, a, count)]),
        (f"top 3 gadgets by {money}", None),
        (f"top 3 gadgets by {things}", None),
        (f"top 3 gadgets by {others}", None),
        (f"which gadget has the most {things}?", None),
        (f"top 3 {records.rstrip('s')} {others} by {things}", None),
        (f"top 3 {things} by happiness", None),
        (f"How many {records}?", [f"SELECT COUNT(*) FROM {records}"]),
        (f"How many {first.lower()} {records}?", [f"SELECT COUNT(*) FROM {records} WHERE {kind}='{first}'"]),
        (f"How many drone {records}?", None),
        (f"How many {records} by drone?", None),
        (f"How many {records} were sent by pigeon?", None),
        (f"How many overnight {kind.split('_')[0]}s?", None),
        (f"How many priority {records} are there?", None),
        (f"What is the total {money} of gift {records}?", None),
        (f"Total {money} of {records} with drone {kind.replace('_', ' ')}", None),
        (f"How many {records} have {kind.replace('_', ' ')} teleport?", None),
        (f"top 3 {things} by urgent {records}", None),
        (f"Which {thing} has the most drone {records}?", None),
        (f"How many vintage {things}?", None),
        (f"How many {things} are wooden?", None),
        (f"Number of express {kind.split('_')[0]} {records}" if "Express" not in kinds else
         f"Number of drone {kind.split('_')[0]} {records}", None),
    ]


class _EagerAI:
    """A model that reads every unknown word as the records themselves and writes "count them all": the worst reader."""

    def __init__(self, records: str) -> None:
        self.records = records

    def count_tokens(self, text: str) -> int:
        return len(text) // 4

    def plan_form(self, question: str, principal_id: str, *, system_prompt: str, schema: Any, **_: Any) -> Any:
        if "number" in schema.get("properties", {}):  # one word: which entry of the list
            found = re.search(rf"^(\d+)\. {self.records}\b", system_prompt, re.IGNORECASE | re.MULTILINE)
            return {"number": int(found[1])} if found else None
        said = question.splitlines()[0]
        words = [w for w in re.findall(r"[a-z]+", said.casefold()) if w not in ("how", "many")]
        return {"operation": "rows", "column": self.records,
                "bindings": [{"words": w, "entry": self.records} for w in words]}


def _expected(db: Path, query: str) -> list[Any]:
    with sqlite3.connect(db) as conn:
        if not query.startswith("TOP "):
            return [int(conn.execute(query).fetchone()[0])]
        _, n, sql = query.split(" ", 2)
        rows = conn.execute(sql).fetchall()
    last = rows[min(int(n), len(rows)) - 1][1]
    return sorted((str(k), int(v)) for k, v in rows if v >= last)


def _shown(text: str) -> list[Any]:
    lines = [line for line in text.splitlines() if ": " in line]
    pairs = [(line.rpartition(": ")[0], line.rpartition(": ")[2].replace(",", "")) for line in lines]
    if len(pairs) == 1 and not pairs[0][0].startswith(("Alp", "Bet", "Grp")):
        return [int(float(pairs[0][1]))]
    return sorted((re.sub(r" \(no\. \d+\)$", "", k), int(float(v))) for k, v in pairs)


class Stop11(unittest.TestCase):
    """About 35 questions of the two kinds per database, the unknown words asked again with a model that guesses."""

    def test_shop(self) -> None:
        self._run("shop")

    def test_clinic(self) -> None:
        self._run("clinic")

    def test_library(self) -> None:
        self._run("library")

    def test_transport(self) -> None:
        self._run("transport")

    def _run(self, only: str) -> None:
        wrong, same, counts = [], [], collections.Counter()
        for seed, (name, spec) in enumerate(_WORLDS.items()):
            if name != only:
                continue
            with mock.patch.object(trm, "_db", lambda path, s=spec, k=seed: _make(path, s, k)):
                world = trm._World(self)  # noqa: SLF001
            world.hidden = ()
            auth = tr._auth(self)  # noqa: SLF001
            auth.grant_resource("analyst", [trm.SRC])
            world.build()
            admin = app_main.AdminKnowledge(world.store, trm.SRC, world.svc)
            gm.confirm_all_clear(world.store, world.model(), by="admin")
            for table in (spec[4], spec[2]):
                up.open_names(admin, "admin", f"{table}.*names")
            engine = world.engine(auth)
            for place, (question, meanings) in enumerate(_sql(spec)):
                conversation = f"c{place}"
                first = engine.answer(question, "ann", conversation_id=conversation)
                released = [("at once", first)] if not first.choices and not first.message_id and first.text else []
                for button in range(len(first.choices) - 1 if first.choices else 0):
                    card = engine.answer(question, "ann", conversation_id=conversation)
                    out = engine.answer(card.choices[button].value, "ann", conversation_id=conversation)
                    if not out.message_id and out.text:
                        released.append((card.choices[button].value, out))
                right = [_expected(world.db, q) for q in meanings or ()]
                lists = []
                for how, out in released:
                    got = _shown(out.text)
                    lists.append(got)
                    if got not in right:
                        wrong.append(f"{name} | {question} | {how} | {got[:4]}")
                    counts["right" if got in right else "wrong"] += 1
                if len(lists) != len({str(x) for x in lists}):
                    same.append(f"{name} | {question}")
                if not released:
                    counts["refused" if meanings is None else "lost"] += 1
                    if meanings is not None:
                        print("LOST", name, "|", question, "|", first.message_id, first.message[:120])
            for place, (question, meanings) in enumerate(_sql(spec)[15:]):
                conversation, ai = f"a{place}", _EagerAI(spec[6])
                engine._tls.planner, engine._tls.thinking = ai, None  # noqa: SLF001
                card = engine._plan_way.offer(question, "ann", conversation, "MSG-SEM-31")  # noqa: SLF001
                engine._tls.planner = None  # noqa: SLF001
                for choice in (card.choices[:-1] if card is not None else ()):
                    engine._tls.planner = ai  # noqa: SLF001
                    engine._plan_way.offer(question, "ann", conversation, "MSG-SEM-31")  # noqa: SLF001
                    engine._tls.planner = None  # noqa: SLF001
                    out = engine.answer(choice.value, "ann", conversation_id=conversation)
                    if not out.message_id and out.text:
                        got = _shown(out.text)
                        ok = got in [_expected(world.db, q) for q in meanings or ()]
                        counts["ai right" if ok else "ai wrong"] += 1
                        if not ok:
                            wrong.append(f"{name} | AI | {question} | {choice.value} | {got[:4]}")
        print("counts", dict(counts))
        print("\n".join(["WRONG", *wrong, "SAME", *same]))
        self.assertEqual((wrong, same), ([], []))


if __name__ == "__main__":
    unittest.main()
