"""Form 3: calculate every key plan with the core and compare with the SQL of the question. Usage: verify3.py [database ...]."""
from __future__ import annotations

import contextlib
import sqlite3
import sys

import common
import lists3

KEY = common.read(common.HERE / "key3.yaml")


def form_of(plan: dict) -> dict:
    """A key plan in the form of the app."""
    return {"operation": plan["o"], "column": plan["c"], "filters": [{"column": c, "value": str(v)} for c, v in plan.get("w", [])],
            "split": list(plan.get("s", [])), "year": plan.get("y", 0), "month": plan.get("m", 0), "top": plan.get("t", 0)}


def same(a, b) -> bool:
    try:
        return abs(float(a) - float(b)) <= max(0.051, abs(float(b)) * 1e-9)
    except (TypeError, ValueError):
        return str(a).strip().casefold() == str(b).strip().casefold()


def agrees(rows, expected) -> bool:
    """Every SQL row (labels, value) is among the calculated rows; a one-cell SQL value equals the one calculated value."""
    got = [(tuple(str(x) for x in group), value) for group, value in rows]
    if len(expected) == 1 and len(expected[0]) == 1:
        return len(got) == 1 and same(got[0][1], expected[0][0])
    for row in expected:
        cells = list(row)
        if not any(all(any(same(cell, x) for x in (*group, value)) for cell in cells) for group, value in got):
            return False
    return bool(expected)


if __name__ == "__main__":
    for name in sys.argv[1:] or (*common.DATABASES, *common.SECOND):
        made, engine, _entries = lists3.build(name)
        for number, question in enumerate(common.questions(name), 1):
            entry = KEY[name][number]
            if entry["class"] != "plan":
                continue
            with contextlib.closing(sqlite3.connect(common.database(name))) as db:
                expected = db.execute(question["sql"]).fetchall()
            for place, plan in enumerate(entry["plans"]):
                result = engine.calculate(form_of(plan), lists3.catalog_world.USER)
                if result.answer.message_id is not None:
                    print(name, number, place, "REFUSED", result.answer.message_id, result.answer.message[:160], flush=True)
                elif not agrees(result.rows, expected):
                    print(name, number, place, "DIFFERENT", result.rows[:4], "SQL", expected[:4], flush=True)
        made.close()
        print(name, "checked", flush=True)
