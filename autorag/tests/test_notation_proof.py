"""PROOF BY COMPARISON for the strict SQL notation (tests only). Random queries inside the allowed subset run on random,
invented SQLite databases: the original SQL is the yardstick, the translated PLAN goes through `AnswerEngine.calculate`.
Every accepted query must give the same figures; everything else must be refused. Then each query is changed in one part:
the PLAN must change or be refused.

The yardstick declares its text columns COLLATE NOCASE (as SQL Server compares by default; the calculation does the same).
All dates lie in the past: the calculation never counts rows dated after today, and says so.

Joins go up one or two approved links (sales -> shops -> brands), written from any of the tables. In some databases a row
without its parent is added AFTER the Build: every joined query must then be refused when the figure is made.

Size by environment: NOTATION_SHARD / NOTATION_SHARDS, NOTATION_DATABASES and NOTATION_QUERIES (per database).
"""
from __future__ import annotations

import collections
import contextlib
import datetime as _dt
import importlib.util
import json
import math
import os
import random
import re
import sqlite3
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any

from autorag.engine import sql_notation as notation
from autorag.engine.config import get_message

ROOT = Path(__file__).resolve().parents[2]
SHARD = int(os.environ.get("NOTATION_SHARD", "0"))
SHARDS = int(os.environ.get("NOTATION_SHARDS", "1"))
DATABASES = int(os.environ.get("NOTATION_DATABASES", "2"))
QUERIES = int(os.environ.get("NOTATION_QUERIES", "60"))
OUT = os.environ.get("NOTATION_OUT", "")

REGIONS = ("North", "South", "East", "West")
TIERS = ("Gold", "Silver", "Basic")
CHANNELS = ("Web", "Shop", "Téléphone", "Ünit 7", "Phone order")
NAMES = ("Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot", "Golf", "Hotel", "India", "Juliet")
YEARS = (2023, 2024)  # a split by month is calculated month by month (about a second each)


def _module(name: str, path: Path) -> Any:
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _checker() -> Any:
    return _module("autorag_notation_check", ROOT / "scripts" / "bench" / "notation_check.py")


# ----- the invented databases -----------------------------------------------------------------------------------------

def shape(number: int) -> dict[str, Any]:
    """What differs between the databases; every value of every part occurs within six databases."""
    return {"link": ("strict", "strict", "nulls", "strict", "orphans", "strict")[number % 6],
            "dates": ("date", "datetime", "date", "empty", "datetime", "date")[number % 6],
            "amount_empty": number % 3 == 1,
            "negative": number % 2 == 0,
            "same_names": number % 4 == 2,
            "region_empty": number % 5 == 3,
            "two_links": number % 6 == 3,
            "late_orphan": number % 6 == 5}


def make_database(path: Path, seed: int, form: dict[str, Any]) -> None:
    rng = random.Random(seed)
    empty_link = form["link"] == "nulls"
    shops = []
    for number in range(1, 11):
        name = NAMES[(number - 1) % (6 if form["same_names"] else 10)]
        shops.append((number, name, rng.choice(REGIONS), f"{rng.choice(YEARS) - 3}-{rng.randint(1, 12):02d}-15",
                      rng.randint(1, 40)))
    second = ", backup_shop_id INTEGER NOT NULL REFERENCES shops(id)" if form["two_links"] else ""
    with contextlib.closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE brands (id INTEGER PRIMARY KEY, tier TEXT NOT NULL COLLATE NOCASE)")
        conn.executemany("INSERT INTO brands VALUES (?, ?)", [(n, TIERS[(n - 1) % len(TIERS)]) for n in range(1, 41)])
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE, "
                     "region TEXT NOT NULL COLLATE NOCASE, opened_date DATE NOT NULL, "
                     "brand_id INTEGER NOT NULL REFERENCES brands(id))")
        conn.executemany("INSERT INTO shops VALUES (?, ?, ?, ?, ?)", shops)
        conn.execute(
            "CREATE TABLE sales (id INTEGER PRIMARY KEY, "
            f"shop_id INTEGER {'' if empty_link else 'NOT NULL'} REFERENCES shops(id){second}, "
            f"amount INTEGER {'' if form['amount_empty'] else 'NOT NULL'}, quantity INTEGER NOT NULL, "
            "unit_price REAL NOT NULL, \"montant été\" INTEGER NOT NULL, "
            f"region TEXT {'' if form['region_empty'] else 'NOT NULL'} COLLATE NOCASE, "
            "channel TEXT NOT NULL COLLATE NOCASE, "
            f"sold_date {'DATETIME' if form['dates'] == 'datetime' else 'DATE'} {'' if form['dates'] == 'empty' else 'NOT NULL'}, "
            "delivery_date DATE NOT NULL)")
        rows = []
        for number in range(1, 221):
            shop: Any = rng.randint(1, 10)
            if empty_link and rng.random() < 0.08:
                shop = None
            if form["link"] == "orphans" and number % 97 == 0:
                shop = 900 + number
            amount: Any = rng.randint(-40 if form["negative"] else 1, 500)
            if form["amount_empty"] and rng.random() < 0.1:
                amount = None
            day = _dt.date(rng.choice(YEARS), rng.randint(1, 12), rng.choice((1, 2, 14, 27, 28)))
            if number % 31 == 0:
                day = _dt.date(day.year, 12, 31)
            sold: Any = day.isoformat()
            if form["dates"] == "datetime":
                sold = f"{sold} {rng.choice(('00:00:00', '09:30:00', '23:59:59'))}"
            if form["dates"] == "empty" and rng.random() < 0.08:
                sold = None
            region: Any = rng.choice(REGIONS)
            if form["region_empty"] and rng.random() < 0.08:
                region = None
            row = [number, shop, *([rng.randint(1, 10)] if form["two_links"] else []), amount, rng.randint(1, 9),
                   rng.randint(2, 80) / 2, rng.randint(1, 90), region, rng.choice(CHANNELS), sold,
                   (day + _dt.timedelta(days=rng.randint(0, 20))).isoformat()]
            rows.append(row)
        conn.executemany(f"INSERT INTO sales VALUES ({', '.join('?' * len(rows[0]))})", rows)
        conn.commit()


# ----- the queries ----------------------------------------------------------------------------------------------------

def _value(text: str, rng: random.Random) -> str:
    if text.isascii() and rng.random() < 0.15:
        text = rng.choice((text.upper(), text.lower()))
    return "'" + text + "'"


def _name(text: str, rng: random.Random) -> str:
    if " " in text:
        return rng.choice((f"[{text}]", f'"{text}"', f"`{text}`"))
    text = rng.choice((text, text, text.upper(), text.capitalize()))
    return rng.choice((text, text, text, f"[{text}]", f'"{text}"'))


def make_query(rng: random.Random) -> dict[str, Any]:
    """The parts of one query; `write` puts them into SQL. A change of one part is a changed query."""
    join = rng.choice((0, 0, 0, 0, 0, 1, 1, 2))  # how many links up
    figure = rng.choice((*("COUNT(*)", "SUM", "AVG") * 4, "SUM", "MIN", "MAX", "MIN", "MAX", "COUNT", "COUNT",
                         "PRODUCT", "PRODUCT", "DISTINCT"))
    column = rng.choice(("amount", "amount", "quantity", "unit_price", "montant été"))
    if figure == "COUNT":
        column = rng.choice(("quantity", "amount", "channel"))
    if figure == "DISTINCT":
        column = rng.choice(("channel", "region", "shop_id", "shop_id"))
        if join and rng.random() < 0.4:
            column = rng.choice(("sh.id", "sh.id", "sh.name", "br.id") if join == 2 else ("sh.id", "sh.id", "sh.name"))
    conditions: list[tuple[str, str, str]] = []  # (left, comparison, right)
    year = rng.choice(YEARS)
    period = rng.choice((*("none",) * 8, *("year", "month", "bounds_year", "bounds_month") * 4, "bounds_odd",
                         "month_only", "two_years", "both", "other_date", "literal_left"))
    month = rng.randint(1, 12)
    following = f"{year + month // 12}-{month % 12 + 1:02d}-01"
    if period in ("year", "month", "two_years", "both", "other_date"):
        conditions.append(("YEAR(sold_date)", "=", str(year)))
    if period in ("month", "month_only", "both"):
        conditions.append(("MONTH(sold_date)", "=", str(month)))
    if period == "two_years":
        conditions.append(("YEAR(sold_date)", "=", str(rng.choice(YEARS))))
    if period == "other_date":
        conditions.append(("MONTH(delivery_date)", "=", str(month)))
    if period == "literal_left":
        conditions.append((str(year), "=", "YEAR(sold_date)"))
    if period in ("bounds_year", "both"):
        conditions += [("sold_date", ">=", f"'{year}-01-01'"), ("sold_date", "<", f"'{year + 1}-01-01'")]
    if period == "bounds_month":
        conditions += [("sold_date", ">=", f"'{year}-{month:02d}-01'"), ("sold_date", "<", f"'{following}'")]
    if period == "bounds_odd":
        conditions += rng.choice(([("sold_date", ">=", f"'{year}-01-02'"), ("sold_date", "<", f"'{year + 1}-01-01'")],
                                  [("sold_date", ">=", f"'{year}-01-01'"), ("sold_date", "<=", f"'{year}-12-31'")],
                                  [("sold_date", ">=", f"'{year}-01-01'")],
                                  [("sold_date", ">=", f"'{year}-01-01'"), ("sold_date", ">=", f"'{year}-01-01'"),
                                   ("sold_date", "<", f"'{year + 1}-01-01'")]))
    for _ in range(rng.choice((0, 0, 1, 1, 2))):
        kind = rng.choice(("number", "number", "region", "channel", "shop_region", "shop_name"))
        if kind == "number":
            target = rng.choice(("amount", "quantity", "unit_price", "montant été", "shop_id"))
            number = rng.choice(("0", "1", "3", "5", "10", "40", "100", "250", "7.5", "-5"))
            conditions.append((target, rng.choice(("=", "<>", "!=", "<", "<=", ">", ">=")), number))
        elif kind == "region":
            conditions.append(("region", rng.choice(("=", "=", "<>")), _value(rng.choice((*REGIONS, "Nowhere")), rng)))
        elif kind == "channel":
            conditions.append(("channel", "=", _value(rng.choice(CHANNELS), rng)))
        elif join and kind == "shop_region":
            conditions.append(("sh.region", rng.choice(("=", "=", "<>")), _value(rng.choice(REGIONS), rng)))
        elif join == 2 and rng.random() < 0.6:
            conditions.append(("br.tier", rng.choice(("=", "=", "<>")), _value(rng.choice(TIERS), rng)))
        elif join:
            conditions.append(("sh.name", "=", _value(rng.choice(NAMES), rng)))
    groups = rng.choice((*([],) * 14, *(["region"], ["channel"], ["channel", "region"]) * 3, *(["YEAR(sold_date)"],) * 3,
                         *(["MONTH(sold_date)"],) * 3, *([],) * 14, ["YEAR(sold_date)", "MONTH(sold_date)"], ["YEAR(sold_date)", "channel"]))
    if join and rng.random() < 0.5:
        groups = rng.choice((["sh.region"], ["sh.name"], ["sh.region", "channel"], ["sh.region", "region"]))
    if join == 2 and rng.random() < 0.5:
        groups = rng.choice((["br.tier"], ["br.tier", "channel"], ["br.tier", "sh.region"]))
    return {"figure": figure, "column": column, "join": join, "conditions": conditions, "groups": list(groups),
            "seed": rng.randrange(1 << 30)}


def write(query: dict[str, Any]) -> str:
    rng = random.Random(query["seed"])
    join = query["join"]

    def ref(item: str) -> str:
        if item.startswith(("YEAR(", "MONTH(")):
            function, inner = item[:-1].split("(")
            return f"{rng.choice((function, function.lower()))}({ref(inner)})"
        if item.startswith(("sh.", "br.")):
            return f"{item[:2]}.{_name(item[3:], rng)}"
        if item[0] == "'" or item.lstrip("-")[0].isdigit():
            return item
        prefix = "s." if join else rng.choice(("", "", "s."))
        return prefix + _name(item, rng)

    def condition(left: str, op: str, right: str) -> str:
        if op == "=" and left.startswith(("YEAR(", "MONTH(")) and right.isdigit() and rng.random() < 0.35:
            function, inner = left[:-1].split("(")
            form, value = ("%Y", f"{int(right):04d}") if function == "YEAR" else ("%m", f"{int(right):02d}")
            return f"strftime('{form}', {ref(inner)}) = '{value}'"
        return f"{ref(left)} {op} {ref(right)}"

    figure, column = query["figure"], query["column"]
    if figure == "COUNT(*)":
        said = "COUNT(*)"
    elif figure == "PRODUCT":
        said = f"SUM({ref('quantity')} * {ref('unit_price')})"
    elif figure == "DISTINCT":
        said = f"COUNT(DISTINCT {ref(column)})"
    else:
        said = f"{figure}({ref(column)})"
    if rng.random() < 0.3:
        said += " AS total"
    groups = list(query["groups"])
    written: list[str] = []
    if groups[:2] == ["YEAR(sold_date)", "MONTH(sold_date)"] and rng.random() < 0.4:
        written = [f"strftime('%Y-%m', {ref('sold_date')})", *(ref(group) for group in groups[2:])]
    else:
        for group in groups:
            if group.startswith(("YEAR(", "MONTH(")) and rng.random() < 0.35:
                function, inner = group[:-1].split("(")
                written.append(f"strftime('{'%Y' if function == 'YEAR' else '%m'}', {ref(inner)})")
            else:
                written.append(ref(group))
    sql = f"SELECT {', '.join([*written, said])} FROM "
    steps = [("sales", "s")] + [("shops", "sh"), ("brands", "br")][:join]
    links = [("s.shop_id", "sh.id"), ("sh.brand_id", "br.id")][:join]
    order = list(range(len(steps)))
    if join and rng.random() < 0.5:
        order.reverse()
    sql += f"{_name(steps[order[0]][0], rng)} AS {steps[order[0]][1]}"
    for before, place in zip(order, order[1:]):
        sides = list(links[min(before, place)])
        rng.shuffle(sides)
        sql += f" {rng.choice(('JOIN', 'INNER JOIN'))} {_name(steps[place][0], rng)} AS {steps[place][1]} " \
               f"ON {sides[0]} = {sides[1]}"
    if query["conditions"]:
        parts = [condition(*item) for item in query["conditions"]]
        if len(parts) > 1 and rng.random() < 0.2:
            parts[0] = f"({parts[0]})"
        sql += " WHERE " + " AND ".join(parts)
    if written:
        sql += " GROUP BY " + ", ".join(written)
    return sql


def _columns_of(sql_groups: list[str], row: tuple[Any, ...]) -> list[tuple[str, Any]]:
    """(kind, value) of every group column of a result row; one '%Y-%m' column is the year and the month."""
    if len(row) - 1 == len(sql_groups) - 1:  # written as strftime('%Y-%m', ...)
        first = None if row[0] is None else str(row[0])
        row = (first and first[:4], first and first[5:7], *row[1:])
    labels = []
    for group, value in zip(sql_groups, row):
        if group.startswith("YEAR("):
            labels.append(("year", None if value is None else int(value)))
        elif group.startswith("MONTH("):
            labels.append(("month", None if value is None else int(value)))
        else:
            labels.append(("value", value))
    return labels


def changed(query: dict[str, Any], rng: random.Random) -> tuple[str, dict[str, Any]] | None:
    """One part removed or changed so that the question is another one."""
    new = {**query, "conditions": list(query["conditions"]), "groups": list(query["groups"])}
    choices = ["figure"]
    if new["conditions"]:
        choices += ["drop_condition", "change_condition", "change_condition"]
    if new["groups"]:
        choices += ["drop_group"]
    else:
        choices += ["add_group"]
    what = rng.choice(choices)
    if what == "figure":
        if new["figure"] in ("SUM", "AVG", "MIN", "MAX"):
            new["figure"] = rng.choice([f for f in ("SUM", "AVG", "MIN", "MAX") if f != new["figure"]])
        elif new["figure"] == "COUNT(*)":
            new["figure"], new["column"] = "SUM", "quantity"
        else:
            return None
    elif what == "drop_condition":
        new["conditions"].pop(rng.randrange(len(new["conditions"])))
    elif what == "change_condition":
        place = rng.randrange(len(new["conditions"]))
        left, op, right = new["conditions"][place]
        if right[0] == "'" and left != "sold_date":
            right = "'Other value'"
        elif right[0] == "'":
            right = f"'{int(right[1:5]) - 7}{right[5:]}"
        elif right.lstrip("-")[0].isdigit():
            right = str((int(float(right)) % 12) + 1 if left.startswith("MONTH(") else int(float(right)) + 1)
            if left[0].isdigit():
                return None
        else:
            left = str(int(left) - 1)
        if rng.random() < 0.3 and op in ("<", "<=", ">", ">="):
            left, op, right = new["conditions"][place][0], {"<": "<=", "<=": "<", ">": ">=", ">=": ">"}[op], \
                new["conditions"][place][2]
        new["conditions"][place] = (left, op, right)
    elif what == "drop_group":
        new["groups"].pop(rng.randrange(len(new["groups"])))
    else:
        new["groups"] = [rng.choice(("region", "channel", "YEAR(sold_date)"))]
    return what, new


# ----- yardstick and calculation --------------------------------------------------------------------------------------

def yardstick(database: Path, sql: str, groups: list[str]) -> dict[tuple[str, ...], float] | None:
    """{group labels: figure} of the original SQL; None: the database itself cannot run it."""
    with contextlib.closing(sqlite3.connect(database)) as conn:
        conn.create_function("YEAR", 1, lambda day: None if day is None else int(day[:4]), deterministic=True)
        conn.create_function("MONTH", 1, lambda day: None if day is None else int(day[5:7]), deterministic=True)
        try:
            found = conn.execute(sql).fetchall()
        except sqlite3.Error:
            return None
    out: dict[tuple[str, ...], float] = {}
    for row in found:
        figure = row[-1]
        if figure is None:
            continue
        labels = _columns_of(groups, row)
        out[_labels(labels)] = figure
    return out


def _labels(labels: list[tuple[str, Any]]) -> tuple[str, ...]:
    """The period first ("2024" or "2024-03"), then the other labels in the order of the split."""
    years = [value for kind, value in labels if kind == "year"]
    months = [value for kind, value in labels if kind == "month"]
    out = [_text(value) for kind, value in labels if kind == "value"]
    if months:
        out.insert(0, f"{years[0]:04d}-{months[0]:02d}" if years else f"month {months[0]}")
    elif years:
        out.insert(0, f"{years[0]:04d}")
    return tuple(out)


def _text(value: Any) -> str:
    return "" if value is None else str(value).casefold()


def calculated(rows: list[tuple[tuple[str, ...], Any]]) -> dict[tuple[str, ...], float] | str:
    out: dict[tuple[str, ...], float] = {}
    for labels, value in rows:
        if value is None:
            continue
        # an empty group is said in words by the calculation
        said = ["" if label in ("None", get_message("MSG-SEM-60")) else label.casefold() for label in labels]
        key = tuple(sorted(said, key=lambda label: re.fullmatch(r"\d{4}(-\d\d)?", label) is None))
        if key in out:
            return f"two lines with the labels {key}"
        out[key] = value
    return out


def same(want: dict, got: dict, filtered_year: int) -> bool:
    if filtered_year:  # GROUP BY MONTH inside one year: the calculation names the month with its year
        want = {tuple(f"{filtered_year}-{int(k[6:]):02d}" if k.startswith("month ") else k for k in key): value
                for key, value in want.items()}
    if set(want) != set(got):
        # an empty label is not written by the calculation: the same line without it
        want = {tuple(k for k in key if k): value for key, value in want.items()}
        got = {tuple(k for k in key if k): value for key, value in got.items()}
    return set(want) == set(got) and all(
        math.isclose(float(want[key]), float(got[key]), rel_tol=1e-9, abs_tol=1e-9) for key in want)


# ----- the tests ------------------------------------------------------------------------------------------------------

class NotationProof(unittest.TestCase):
    def test_every_accepted_query_gives_the_figures_of_its_sql(self):
        runner = _module("autorag_notation_runner", ROOT / "scripts" / "bench" / "runner.py")
        checker = _checker()
        tallies: collections.Counter[str] = collections.Counter()
        started = time.monotonic()
        faults: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            for place in range(DATABASES):
                number = SHARD + place * SHARDS
                form = shape(number)
                path = Path(folder) / f"proof{number}.sqlite"
                make_database(path, 1000 + number, form)
                bench = runner.Bench(path, {}, ai_on=False)
                try:
                    import world as cat_world
                    cat_world.confirm(bench.w, everything=True)
                    bench.reload()
                    print(f"database {number} built after {time.monotonic() - started:.0f} s", flush=True)
                    card = checker._relation(bench.engine, bench.engine.catalogue_now(), bench.user, path, "sales",
                                             bench.w.model().link_states)  # noqa: SLF001
                    late = form["late_orphan"] and form["link"] != "orphans"
                    if late:  # after the Build, as an update of the source would
                        with contextlib.closing(sqlite3.connect(path)) as conn:
                            names = [r[1] for r in conn.execute("PRAGMA table_info(sales)")]
                            row = list(conn.execute("SELECT * FROM sales LIMIT 1").fetchone())
                            row[names.index("id")], row[names.index("shop_id")] = 100_000, 999
                            conn.execute(f"INSERT INTO sales VALUES ({', '.join('?' * len(row))})", row)
                            conn.commit()
                    self._compare(checker, bench, card, path, number, late, tallies, faults)
                finally:
                    bench.close()
        report = {"shard": SHARD, "tallies": dict(sorted(tallies.items())), "faults": faults[:200]}
        print(json.dumps(report["tallies"]), f"after {time.monotonic() - started:.0f} s", flush=True)
        if OUT:
            Path(OUT).write_text(json.dumps(report, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        shown = "\n".join(json.dumps(f, ensure_ascii=False, default=str) for f in faults[:12])
        self.assertEqual(len(faults), 0, f"{len(faults)} accepted queries give other figures:\n{shown}")
        self.assertGreater(tallies["same"], tallies["queries"] // 5, "too few figures were compared to prove anything")

    def _compare(self, checker: Any, bench: Any, card: notation.Relation, path: Path, number: int, late: bool,
                 tallies: collections.Counter, faults: list[dict[str, Any]]) -> None:
        engine, user = bench.engine, bench.user
        engine._tls.catalogue = None  # noqa: SLF001
        rng = random.Random(7_000 + number)
        for _ in range(QUERIES):
            query = make_query(rng)
            sql = write(query)
            tallies["queries"] += 1
            translated = notation.translate(sql, card, max_chars=len(sql))
            if not translated.accepted:
                tallies[f"refused {translated.refusal.code}"] += 1
                continue
            want = yardstick(path, sql, query["groups"])
            if want is None:
                faults.append({"database": number, "sql": sql, "fault": "accepted although the database cannot run it"})
                continue
            engine._tls.catalogue = None  # noqa: SLF001
            calculation = engine.calculate(checker._plan_form(translated.plan), user, translated.joins)  # noqa: SLF001
            if late and any(link[0] == "sales" for link in translated.joins) and not calculation.answer.message_id:
                faults.append({"database": number, "sql": sql, "fault": "a figure over a link with a row without parent"})
                continue
            if calculation.answer.message_id:
                tallies[f"engine refused {calculation.answer.message_id}"] += 1
                continue
            got = calculated(list(calculation.rows))
            year = translated.plan.year if "MONTH(sold_date)" in query["groups"] else 0
            if isinstance(got, str) or not same(want, got, year):
                faults.append({"database": number, "shape": shape(number), "sql": sql, "sql_figures": sorted(want.items())[:6],
                               "calculated": got if isinstance(got, str) else sorted(got.items())[:6],
                               "lines": [len(want), len(got)]})
            else:
                tallies["same"] += 1
                if not want:
                    tallies["same: empty"] += 1
                if translated.joins:
                    tallies[f"same: {len(translated.joins)} links"] += 1
                if query["figure"] == "DISTINCT":
                    tallies["same: distinct"] += 1
                if "strftime" in sql:
                    tallies["same: strftime"] += 1

    def test_a_changed_query_changes_the_plan_or_is_refused(self):
        checker = _checker()
        card = _card(checker)
        rng = random.Random(31 + SHARD)
        tried: collections.Counter[str] = collections.Counter()
        unchanged = []
        for _ in range(6000):
            query = make_query(rng)
            first = notation.translate(write(query), card, max_chars=4000)
            if not first.accepted:
                continue
            other = changed(query, rng)
            if other is None:
                continue
            what, new = other
            if new["conditions"] == query["conditions"] and new["groups"] == query["groups"] \
                    and new["figure"] == query["figure"]:
                continue
            if what == "drop_condition" and collections.Counter(new["conditions"]) | collections.Counter(
                    query["conditions"]) == collections.Counter(new["conditions"]):
                continue
            second = notation.translate(write(new), card, max_chars=4000)
            tried[what] += 1
            if second.accepted and second.plan == first.plan and write(new) != write(query) \
                    and not _says_the_same(query, new):
                unchanged.append((write(query), write(new)))
        print(dict(tried))
        self.assertEqual(unchanged[:5], [])
        self.assertGreater(sum(tried.values()), 800)


def _says_the_same(old: dict[str, Any], new: dict[str, Any]) -> bool:
    """A dropped period condition that the other period conditions still say in full (bounds of one year, twice)."""
    def meaning(query: dict[str, Any]) -> tuple[Any, ...]:
        return (query["figure"], tuple(sorted(set(query["conditions"]))), tuple(sorted(set(query["groups"]))))
    return meaning(old) == meaning(new)


def _card(checker: Any) -> notation.Relation:
    def column(table: str, name: str, kind: str, **more: Any) -> notation.Column:
        values = {"nullable": False, "operations": frozenset({"sum", "average", "smallest", "largest"}), **more}
        return notation.Column(f"{table}.{name}", name, kind, **values)

    columns = (column("sales", "shop_id", "INTEGER"), column("sales", "amount", "INTEGER"),
               column("sales", "quantity", "INTEGER"), column("sales", "unit_price", "REAL"),
               column("sales", "montant été", "INTEGER"), column("sales", "region", "TEXT", group=True),
               column("sales", "channel", "TEXT", group=True), column("sales", "sold_date", "DATE", date=True),
               column("sales", "delivery_date", "DATE", date=True),
               column("sales", "quantity*unit_price", "REAL", product_columns=("sales.quantity", "sales.unit_price")),
               column("shops", "id", "INTEGER"), column("shops", "name", "TEXT", group=True),
               column("shops", "region", "TEXT", group=True), column("shops", "brand_id", "INTEGER"),
               column("brands", "id", "INTEGER"), column("brands", "tier", "TEXT", group=True))
    columns = tuple(replace(c, operations=c.operations | {"different"}) for c in columns)
    links = (notation.ApprovedLink("shop_id", "shops", "id", True, True),
             notation.ApprovedLink("brand_id", "brands", "id", True, True, True, "shops"))
    return notation.Relation("sales", columns, "sale", links, "sales",
                             (("shops", "shops", "shop"), ("brands", "brands", "brand")))


class ReadingProof(unittest.TestCase):
    """Two plans that can give other numbers are never the same reading, and the sentence shown tells them apart."""

    def test_one_changed_part_is_another_reading_and_another_sentence(self):
        from autorag.engine import plan_rules, question_plan as qp

        def entry(identifier: str, kind: str, role: str, table: str = "sales") -> dict[str, Any]:
            return {"id": identifier, "kind": kind, "table": table, "name": identifier.rsplit(".", 1)[-1], "role": role,
                    "group": role == "group", "operations": [], "waiting": [], "meaning": "", "date": "sold"}

        entries = [entry("sales", "table", "unknown"), entry("shops", "table", "unknown", "shops"),
                   entry("shops.region", "column", "group", "shops"), entry("sales.sold", "column", "date"),
                   entry("sales.sent", "column", "date"), entry("sales.amount", "column", "amount"),
                   entry("sales.freight", "column", "amount"), entry("sales.region", "column", "group"),
                   entry("sales.channel", "column", "group")]
        operations = ("sum", "average", "smallest", "largest")
        changes = {
            "operation": lambda f, r: r.choice([o for o in operations if o != f["operation"]]),
            "column": lambda f, r: "sales.freight" if f["column"] == "sales.amount" else "sales.amount",
            "year": lambda f, r: f["year"] + 1 if f["year"] else 2023,
            "month": lambda f, r: f["month"] % 12 + 1,
            "top": lambda f, r: f["top"] + 1,
            "per": lambda f, r: "" if f["per"] else "shops",
            "date": lambda f, r: "sales.sent" if f.get("date") != "sales.sent" else "sales.sold",
            "split": lambda f, r: f["split"][1:] if f["split"] else [r.choice(("sales.region", "shops.region", "year"))],
            "filter added": lambda f, r: [*f["filters"], {"column": "sales.channel", "value": "Web", "op": "="}],
            "filter dropped": lambda f, r: f["filters"][1:],
            "filter value": lambda f, r: [{**f["filters"][0], "value": f["filters"][0]["value"] + "1"}, *f["filters"][1:]],
            "filter op": lambda f, r: [{**f["filters"][0], "op": r.choice(
                [o for o in ("=", "!=", "<", "<=", ">", ">=") if o != f["filters"][0]["op"]])}, *f["filters"][1:]],
            "filter column": lambda f, r: [{**f["filters"][0], "column": "shops.region"}, *f["filters"][1:]],
        }
        rng = random.Random(17)
        merged, silent = [], []
        for _ in range(3000):
            year = rng.choice((0, 2023, 2024))
            form: dict[str, Any] = {
                "operation": rng.choice(operations), "column": rng.choice(("sales.amount", "sales.freight")),
                "filters": [{"column": c, "value": rng.choice(("North", "5", "7")),
                             "op": rng.choice(("=", "!=", "<", ">="))}
                            for c in rng.sample(("sales.region", "sales.amount"), rng.randrange(3))],
                "split": rng.sample(("sales.region", "sales.channel"), rng.randrange(3)), "year": year,
                "month": rng.choice((0, 3)) if year else 0, "top": 0, "per": "", "date": "sales.sold"}
            name = rng.choice(list(changes))
            if name == "month" and not form["year"] or name.startswith("filter ") and name != "filter added" \
                    and not form["filters"]:
                continue
            field = "filters" if name.startswith("filter ") else name
            other = {**form, field: changes[name](form, rng)}
            if plan_rules.same_to_read(form, other, entries):
                merged.append((name, form, other))
            if qp.plan_words(form, entries) == qp.plan_words(other, entries):
                silent.append((name, qp.plan_words(form, entries)))
        self.assertEqual(merged[:3], [])
        self.assertEqual(sorted({name for name, _ in silent}), [], silent[:5])


if __name__ == "__main__":
    unittest.main()
