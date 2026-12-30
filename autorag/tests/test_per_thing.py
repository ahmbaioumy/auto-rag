"""PROOF for "first a figure for each thing, then over the things", on many small random databases of an invented club.

One Build; then the data is written anew again and again (missing amounts, repeated rows, things without any row, rows that
join many times, no row at all). The yardstick is plain Python over the raw rows, not SQL: every figure the app gives must be
exactly that figure, and every wrong variant of a statement must be refused.

Size: PROOF_DATABASES (how many databases), PROOF_SEED (the first one)."""
from __future__ import annotations

import collections
import operator
import os
import random
import re
import sqlite3
import sys
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import pytest

from autorag.engine import confirm_way

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "catalog"))

DATABASES = int(os.environ.get("PROOF_DATABASES", "3"))
SEED = int(os.environ.get("PROOF_SEED", "0"))
ITEMS = ("rope", "chalk", "net", "cone")
OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le, "=": operator.eq}


def _rows(rng: random.Random, small: bool = True) -> dict[str, list[tuple]]:
    members = [(i, f"member {i:02d}") for i in range(1, (rng.randrange(2, 9) if small else 40))]
    visits = [(i, rng.choice(members)[0], f"{rng.choice((2021, 2022))}-{rng.randrange(1, 13):02d}-{rng.randrange(1, 29):02d}")
              for i in range(1, (rng.randrange(1, 14) if small else 160))]
    uses, number = [], 0
    for visit, _member, _day in visits:
        for _ in range(rng.randrange(0 if small else 1, 4)):
            number += 1
            empty = small and rng.random() < 0.2
            uses.append((number, visit, rng.choice(ITEMS), None if empty else rng.randrange(0, 9)))
    return {"members": members, "visits": visits, "uses": uses}


def _write(path: Path, data: dict[str, list[tuple]]) -> None:
    with closing(sqlite3.connect(path)) as db:
        for table in ("uses", "visits", "members"):
            db.execute(f"DELETE FROM {table}")
        for table in ("members", "visits", "uses"):
            if data[table]:
                db.executemany(f"INSERT INTO {table} VALUES ({','.join('?' * len(data[table][0]))})", data[table])
        db.commit()


@pytest.fixture(scope="module")
def club(tmp_path_factory):
    import world as cat_world

    path = tmp_path_factory.mktemp("club") / "club.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE members (member_id INTEGER PRIMARY KEY, member_name TEXT NOT NULL)")
        db.execute("CREATE TABLE visits (visit_id INTEGER PRIMARY KEY, member_id INTEGER NOT NULL REFERENCES members, "
                   "visit_date DATE NOT NULL)")
        db.execute("CREATE TABLE uses (use_id INTEGER PRIMARY KEY, visit_id INTEGER NOT NULL REFERENCES visits, "
                   "item TEXT NOT NULL, minutes INTEGER)")
        db.commit()
    _write(path, _rows(random.Random(1), small=False))
    world, auth = cat_world.start(path)
    cat_world.confirm(world, everything=True)
    yield path, world.engine(auth), cat_world.USER
    world.close()


def _ran(club, statement: str):
    """(figure, "") of the statement, or (None, why not)."""
    return _figure(club, statement)


def _figure(club, statement: str):
    """The figure the app gives for the statement, or None when it gives none."""
    _path, engine, user = club
    way = engine._confirm_way  # noqa: SLF001
    catalogue = engine.catalogue_now()
    engine._tls.catalogue = catalogue  # noqa: SLF001
    layer = confirm_way.Layer(catalogue, way.way._listing(catalogue, user), "")  # noqa: SLF001
    made = way._read(layer, statement)  # noqa: SLF001
    if made[0] != "plan":
        return None, made[1]
    kind, statements = made[1], made[2]
    form, joins = statements[0]
    reading = confirm_way.Reading(form, tuple(joins), "", (), kind, tuple((f, tuple(j)) for f, j in statements))
    out, rows = way.figures(reading, user)
    if out.message_id:
        return None, out.message_id
    return Decimal(str(rows[0][1])), ""


def _yard(data: dict[str, list[tuple]], kind: str, year: int, op: str, number: int):
    """The same figure, worked out from the rows; None: there is nothing to work it out from."""
    visits = {v: (m, d) for v, m, d in data["visits"] if not year or d.startswith(str(year))}
    uses = [(v, item, minutes) for _i, v, item, minutes in data["uses"] if v in visits]
    groups: dict = collections.defaultdict(list)
    if kind in ("sum_per_visit", "sum_per_member", "members_with_uses", "visits_over_sum", "visits_over_items"):
        for visit, item, minutes in uses:
            key = visits[visit][0] if kind in ("sum_per_member", "members_with_uses") else visit
            groups[key].append((item, minutes))
    else:  # one row per visit, by member
        for member, _day in visits.values():
            groups[member].append(("", 1))
    if not groups:
        return None
    if kind == "members_with_uses":
        return Decimal(len(groups))
    if kind.endswith("_over_items"):
        return Decimal(sum(OPS[op](len({item for item, _ in rows}), number) for rows in groups.values()))
    if kind.startswith("members_over"):
        return Decimal(sum(OPS[op](len(rows), number) for rows in groups.values()))
    totals = [sum(x for _, x in rows if x is not None) if any(x is not None for _, x in rows) else None
              for rows in groups.values()]
    if kind == "visits_over_sum":
        return Decimal(sum(t is not None and OPS[op](t, number) for t in totals))
    known = [Decimal(t) for t in totals if t is not None]
    return known or None


FORMS = {
    "sum_per_visit": "SELECT {agg}(t) FROM (SELECT visit_id, SUM(minutes) AS t FROM uses GROUP BY visit_id) q",
    "sum_per_member": "SELECT {agg}(t) FROM (SELECT v.member_id, SUM(u.minutes) AS t FROM uses u JOIN visits v "
                      "ON u.visit_id = v.visit_id{where} GROUP BY v.member_id) q",
    "visits_per_member": "SELECT {agg}(t) FROM (SELECT member_id, COUNT(*) AS t FROM visits{where} GROUP BY member_id) q",
    "members_over_visits": "SELECT COUNT(*) FROM (SELECT member_id FROM visits{where} GROUP BY member_id "
                           "HAVING COUNT(*) {op} {n}) q",
    "members_with_uses": "SELECT COUNT(*) FROM (SELECT DISTINCT v.member_id FROM uses u JOIN visits v "
                         "ON u.visit_id = v.visit_id{where}) q",
    "visits_over_sum": "SELECT COUNT(*) FROM (SELECT visit_id FROM uses GROUP BY visit_id HAVING SUM(minutes) {op} {n}) q",
    "visits_over_items": "SELECT COUNT(*) FROM (SELECT visit_id, COUNT(DISTINCT item) FROM uses GROUP BY visit_id "
                         "HAVING COUNT(DISTINCT item) {op} {n}) q",
}
# a changed statement that means something else: it must give no figure
WRONG = (
    "SELECT AVG(t) FROM (SELECT visit_id, SUM(minutes) AS t FROM uses GROUP BY visit_id LIMIT 3) q",
    "SELECT AVG(t) FROM (SELECT visit_id, SUM(minutes) AS t FROM uses GROUP BY visit_id ORDER BY t) q",
    "SELECT AVG(t) FROM (SELECT visit_id, AVG(minutes) AS t FROM uses GROUP BY visit_id) q",
    "SELECT SUM(t) FROM (SELECT visit_id, SUM(minutes) AS t FROM uses GROUP BY visit_id) q",
    "SELECT AVG(t) FROM (SELECT visit_id, SUM(minutes) AS t FROM uses GROUP BY visit_id) q WHERE t > 2",
    "SELECT AVG(t) FROM (SELECT visit_id, SUM(minutes) AS t FROM uses GROUP BY visit_id HAVING SUM(minutes) > 2) q",
    "SELECT AVG(t) FROM (SELECT visit_id, item, SUM(minutes) AS t FROM uses GROUP BY visit_id, item) q",
    "SELECT COUNT(DISTINCT member_id) FROM (SELECT member_id FROM visits GROUP BY member_id HAVING COUNT(*) > 1) q",
    "SELECT COUNT(*) FROM (SELECT member_id FROM visits GROUP BY member_id HAVING COUNT(*) > 1 OR COUNT(*) = 0) q",
    "SELECT COUNT(*) FROM (SELECT member_id FROM visits GROUP BY member_id HAVING COUNT(*) > (SELECT 1)) q",
    "SELECT COUNT(*) FROM (SELECT member_id, COUNT(*) FROM visits GROUP BY member_id HAVING SUM(member_id) > 1) q",
    "SELECT COUNT(*) FROM (SELECT member_name FROM visits v JOIN members m ON v.member_id = m.member_id "
    "GROUP BY member_name) q",
)


def test_a_figure_per_thing_is_the_figure_of_the_rows(club):
    path, _engine, _user = club
    seen = collections.Counter()
    wrong: list[str] = []
    for at in range(SEED, SEED + DATABASES):
        rng = random.Random(1000 + at)
        data = _rows(rng)
        _write(path, data)
        for kind, text in FORMS.items():
            joined = kind in ("sum_per_member", "members_with_uses")
            year = rng.choice((0, 2021)) if "{where}" in text else 0
            column = "v.visit_date" if joined else "visit_date"
            op, number, agg = rng.choice(list(OPS)), rng.randrange(0, 5), rng.choice(("AVG", "MIN", "MAX"))
            statement = text.format(agg=agg, op=op, n=number, where=f" WHERE YEAR({column}) = {year}" if year else "")
            figure, why = _ran(club, statement)
            yard = _yard(data, kind, year, op, number)
            if isinstance(yard, list):
                yard = {"AVG": sum(yard) / len(yard), "MIN": min(yard), "MAX": max(yard)}[agg]
            if figure is None:
                seen[(kind, "none")] += 1
                if yard is not None and re.search(r"CAT-REFUSE|CONFIRM", why):
                    wrong.append(f"refused {statement}: {why} (db {at})")
                continue
            seen[(kind, "figure")] += 1
            if yard is None or abs(figure - yard) > Decimal("0.000001"):
                wrong.append(f"db {at}: {statement}: app {figure}, rows {yard}")
        if at % 5 == 0:
            for statement in WRONG:
                figure, _why = _ran(club, statement)
                if figure is not None:
                    wrong.append(f"a changed statement gave a figure: {statement}")
    assert not wrong, "\n".join(wrong[:20])
    assert all(seen[(kind, "figure")] for kind in FORMS), dict(seen)


class _Says:
    def __init__(self, statement: str) -> None:
        self.statement = statement

    def count_tokens(self, text: str) -> int:
        return len(text) // 4

    def plan_form(self, _question, _principal, **_more):
        return {"reply": self.statement}


def test_the_whole_turn_says_both_steps(club):
    """The person reads the thing, the figure and the threshold before a number; an unsaid threshold waits for a click."""
    path, engine, user = club
    _write(path, _rows(random.Random(7), small=False))
    way = engine._confirm_way  # noqa: SLF001
    statement = FORMS["members_over_visits"].format(where="", op=">", n=2)
    out = way.answer("How many members have more than 2 visits?", user, "turn-1", _Says(statement))
    said = f"{out.read_note} {out.message} {' '.join(c.label for c in out.choices or ())}"
    assert "how many different" in said and "> 2" in said, said
    out = way.answer("How many members have many visits?", user, "turn-2", _Says(statement))
    assert out.choices and "I assumed" in out.choices[0].label, out
    never = WITHOUT[0].format(inner="")
    out = way.answer("How many members have no visits?", user, "turn-3", _Says(never))
    said = f"{out.read_note} {out.message} {' '.join(c.label for c in out.choices or ())}"
    assert "without any" in said and "at least one" in said, said


WITHOUT = ("SELECT COUNT(*) FROM members m WHERE NOT EXISTS (SELECT 1 FROM visits v WHERE v.member_id = m.member_id{inner})",
           "SELECT COUNT(*) FROM members WHERE member_id NOT IN (SELECT member_id FROM visits{where})")
WITH_ONE = ("SELECT COUNT(*) FROM members m WHERE EXISTS (SELECT 1 FROM visits v WHERE v.member_id = m.member_id{inner})",
            "SELECT COUNT(*) FROM visits v WHERE EXISTS (SELECT 1 FROM uses u WHERE u.visit_id = v.visit_id AND u.item = 'net')")


def test_none_and_at_least_one_are_counted_once_each(club):
    path, _engine, _user = club
    seen = collections.Counter()
    wrong: list[str] = []
    for at in range(SEED, SEED + DATABASES):
        rng = random.Random(5000 + at)
        data = _rows(rng)
        _write(path, data)
        year = rng.choice((0, 2021))
        inner = f" AND YEAR(v.visit_date) = {year}" if year else ""
        visited = {m for _v, m, day in data["visits"] if not year or day.startswith(str(year))}
        where = f" WHERE YEAR(visit_date) = {year}" if year else ""
        with_net = {v for _i, v, item, _x in data["uses"] if item == "net"}
        cases = [(WITHOUT[0].format(inner=inner), len(data["members"]) - len(visited) if visited else None),
                 (WITHOUT[1].format(where=where), len(data["members"]) - len(visited) if visited else None),
                 (WITH_ONE[0].format(inner=inner), len(visited) if visited else None),
                 (WITH_ONE[1], len(with_net) if with_net else None)]
        member = rng.choice(data["members"])
        cases.append((f"SELECT member_id FROM members WHERE member_name = '{member[1]}' LIMIT 1", member[0]))
        cases.append(("SELECT member_id FROM members WHERE member_id > 0 LIMIT 1", None))  # "the first one" is not asked
        cases.append((f"SELECT member_id FROM members WHERE member_name = '{member[1]}'", member[0]))
        cases.append(("SELECT member_id FROM members WHERE member_id > 1", None))  # none or several: never one of them
        if len(data["members"]) == 2:
            cases.pop()
        for at_case, (statement, yard) in enumerate(cases):
            figure, why = _ran(club, statement)
            if figure is None:
                continue
            seen[at_case] += 1
            if yard is None or figure != yard:
                wrong.append(f"db {at}: {statement}: app {figure}, rows {yard}")
    assert not wrong, "\n".join(wrong[:20])
    assert all(seen[case] for case in range(4)), dict(seen)
