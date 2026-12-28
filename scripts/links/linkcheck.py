"""linkcheck: the NUMBERS over every link usable after the one common Yes, against own SQL (two ways: SQL and plain Python).

Usage: python scripts/links/linkcheck.py <out folder> <name>[@shard/of] [...]     (edges, edges_dirty: built here)
Kinds per link: count (child rows per parent group), sum (child figure per parent group), parent_* (a figure of the PARENT
filtered / split through the child: no parent row counted twice), empty_* (the same again with empty keys in the child)."""
from __future__ import annotations

import collections
import json
import re
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

import causes as c  # noqa: E402  (puts scripts/catalog and the current folder on the path)
import prove  # noqa: E402
import world as w  # noqa: E402
from autorag.engine import answer_model as am  # noqa: E402
from autorag.engine import generated_measures as gm  # noqa: E402

TOL = 0.005
NO_NAME, UNNAMED = "(no group name)", "(group not known yet)"  # the app's own row labels (MSG-SEM-60 / -61)
TRIES = 4


def q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


# ---------------------------------------------------------------- the constructed databases
def make_edges(path: Path, dirty: bool) -> None:
    words = "Alder Birch Cedar Damson Elder Fir Gorse Hazel Ivy Juniper Larch Maple".split()
    with sqlite3.connect(path) as x:
        x.executescript("""
        CREATE TABLE statuses (status_cd TEXT PRIMARY KEY, status_nm TEXT NOT NULL);
        CREATE TABLE tickets (ticket_id INTEGER PRIMARY KEY, status_cd TEXT NOT NULL REFERENCES statuses(status_cd), cost INTEGER);
        CREATE TABLE employees (emp_id INTEGER PRIMARY KEY, emp_nm TEXT NOT NULL, team TEXT NOT NULL, salary INTEGER,
                                manager_id INTEGER REFERENCES employees(emp_id));
        CREATE TABLE cities (city_id INTEGER PRIMARY KEY, city_nm TEXT NOT NULL, region TEXT NOT NULL, people INTEGER);
        CREATE TABLE orders (order_id INTEGER PRIMARY KEY, ship_city_id INTEGER NOT NULL REFERENCES cities(city_id),
                             bill_city_id INTEGER NOT NULL REFERENCES cities(city_id), channel TEXT NOT NULL, amount INTEGER);
        CREATE TABLE products (product_code TEXT PRIMARY KEY, family TEXT NOT NULL, list_price INTEGER);
        CREATE TABLE sales (sale_id INTEGER PRIMARY KEY, product_code TEXT NOT NULL REFERENCES products(product_code),
                            shop TEXT NOT NULL, qty INTEGER);
        """)
        x.executemany("INSERT INTO statuses VALUES (?,?)", [("A", "Open"), ("B", "Waiting"), ("C", "Closed")])
        x.executemany("INSERT INTO tickets VALUES (?,?,?)", [(i, "ABC"[(i * i + i // 7) % 3], 10 + i % 90) for i in range(1, 301)])
        x.executemany("INSERT INTO employees VALUES (?,?,?,?,?)",
                      [(i, f"{words[i % 12]} {words[(i // 12) % 12]}", words[i % 6], 1000 + 7 * i, None if i <= 12 else 1 + i % 12)
                       for i in range(1, 121)])
        x.executemany("INSERT INTO cities VALUES (?,?,?,?)",
                      [(i, f"{words[i % 12]}ton {i}", words[6 + i % 5], 100 * i) for i in range(1, 41)])
        x.executemany("INSERT INTO orders VALUES (?,?,?,?,?)",
                      [(i, 1 + (i * i + 3 * i) % 40, 1 + (7 * i + i // 9) % 40, words[i % 6], i % 97) for i in range(1, 601)])
        x.executemany("INSERT INTO products VALUES (?,?,?)", [(f"Ab{i:03d}x", words[i % 6], 5 + i) for i in range(1, 41)])
        x.executemany("INSERT INTO sales VALUES (?,?,?,?)",
                      [(i, f"Ab{1 + (i * i + i) % 40:03d}x", words[6 + i % 6], 1 + i % 9) for i in range(1, 501)])
        if dirty:
            spell_differently(x)


def spell_differently(x: sqlite3.Connection) -> None:
    x.execute("UPDATE sales SET product_code = upper(product_code) WHERE sale_id % 10 = 1")
    x.execute("UPDATE sales SET product_code = product_code || ' ' WHERE sale_id % 10 = 2")


EDGES = ("edges", "edges_dirty")


def database(name: str, tmp: Path) -> Path:
    target = tmp / f"{name}.work.sqlite"
    if name in EDGES:
        make_edges(target, name == "edges_dirty")
        return target
    shutil.copy(c.database(name, tmp), target)  # the app and the changes below work on a copy
    return target


# ---------------------------------------------------------------- own SQL, two ways
class Data:
    def __init__(self, db: Path) -> None:
        self.db = db

    def sql(self, text: str, args: tuple = ()) -> list[tuple]:
        with sqlite3.connect(self.db) as x:
            return x.execute(text, args).fetchall()

    def table(self, name: str) -> list[dict]:
        with sqlite3.connect(self.db) as x:
            x.row_factory = sqlite3.Row
            return [{k.casefold(): r[k] for k in r.keys()} for r in x.execute(f"SELECT * FROM {q(name)}")]

    def columns(self, table: str) -> list[str]:
        return [r[1].casefold() for r in self.sql(f"PRAGMA table_info({q(table)})")]

    def is_number(self, table: str, column: str) -> bool:
        return self.sql(f"SELECT COUNT({q(column)}), SUM(typeof({q(column)}) IN ('text','blob')) FROM {q(table)}")[0][1] == 0

    def common(self, table: str, column: str):
        rows = self.sql(f"SELECT {q(column)}, COUNT(*) n FROM {q(table)} WHERE {q(column)} IS NOT NULL AND TRIM({q(column)})<>''"
                        " GROUP BY 1 ORDER BY n DESC, 1 LIMIT 1")
        return rows[0][0] if rows else None


def key(value):
    """A link value as SQLite's join compares it: the text '12' meets the number 12."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return value
    return int(number) if number.is_integer() else number


def by_child(data: Data, hops: list, group: str, figure: str) -> dict:
    """COUNT(*) or SUM(child figure) per value of `group` of the last table of the path. Two ways."""
    value = f"SUM(t0.{q(figure)})" if figure else "COUNT(*)"
    joins = "".join(f" JOIN {q(parent)} t{i} ON t{i}.{q(target)} = t{i - 1}.{q(col)}"
                    for i, (_, col, parent, target) in enumerate(hops, 1))
    last = len(hops)
    sql = f"SELECT t{last}.{q(group)}, t{last}.{q(hops[-1][3])}, {value} FROM {q(hops[0][0])} t0{joins} GROUP BY 1, 2"
    one = collections.defaultdict(float)
    keyed = []
    for g, _, v in data.sql(sql):
        one[g] += v or 0
        keyed.append(v or 0)
    rows = [(r, r) for r in data.table(hops[0][0])]
    for _, col, parent, target in hops:
        index = {key(r[target]): r for r in data.table(parent) if r[target] is not None}
        rows = [(first, index[key(at[col])]) for first, at in rows if at[col] is not None and key(at[col]) in index]
    two = collections.defaultdict(float)
    for first, at in rows:
        two[at[group]] += (first[figure] or 0) if figure else 1
    every = data.sql(f"SELECT {f'SUM({q(figure)})' if figure else 'COUNT(*)'} FROM {q(hops[0][0])}")[0][0] or 0
    return {"sql": sql, "want": dict(one), "second": dict(two), "keyed": keyed, "unmatched": every - sum(one.values())}


def own_column(data: Data, table: str, group: str, figure: str) -> dict:
    """A link to itself: the split names the row's OWN column (the form cannot say "the manager's team")."""
    value = f"SUM({q(figure)})" if figure else "COUNT(*)"
    sql = f"SELECT {q(group)}, {value} FROM {q(table)} GROUP BY 1"
    two: dict = collections.defaultdict(float)
    for r in data.table(table):
        two[r[group]] += (r[figure] or 0) if figure else 1
    return {"sql": sql, "want": {g: v or 0 for g, v in data.sql(sql)}, "second": dict(two), "keyed": [], "unmatched": 0}


def by_parent(data: Data, link: tuple, column: str, value, figure: str, split: bool) -> dict:
    """A figure of the PARENT through the child: each parent row once. `split`: per value of the child column, else = value."""
    child, col, parent, target = link
    what = f"p.{q(figure)}" if figure else "1"
    if split:
        sql = (f"SELECT g, SUM(v) FROM (SELECT DISTINCT ch.{q(column)} g, p.{q(target)} k, {what} v FROM {q(parent)} p "
               f"JOIN {q(child)} ch ON ch.{q(col)} = p.{q(target)}) GROUP BY g")
        one = {g: v or 0 for g, v in data.sql(sql)}
        plain = dict(data.sql(f"SELECT ch.{q(column)}, SUM({what}) FROM {q(parent)} p JOIN {q(child)} ch "
                              f"ON ch.{q(col)} = p.{q(target)} GROUP BY 1"))
    else:
        sql = (f"SELECT SUM({what}) FROM {q(parent)} p WHERE EXISTS (SELECT 1 FROM {q(child)} ch WHERE "
               f"ch.{q(col)} = p.{q(target)} AND ch.{q(column)} = ?)")
        one = {"": data.sql(sql, (value,))[0][0] or 0}
        plain = {"": data.sql(f"SELECT SUM({what}) FROM {q(parent)} p JOIN {q(child)} ch ON ch.{q(col)} = p.{q(target)} "
                              f"WHERE ch.{q(column)} = ?", (value,))[0][0] or 0}
    parents = {key(r[target]): r for r in data.table(parent)}
    seen: dict = collections.defaultdict(set)
    for r in data.table(child):
        if r[col] is not None and key(r[col]) in parents and (split or r[column] == value):
            seen[r[column] if split else ""].add(key(r[col]))
    two = {g: sum((parents[k][figure] or 0) if figure else 1 for k in keys) for g, keys in seen.items()}
    if not split:
        two.setdefault("", 0)
    return {"sql": sql + ("" if split else f"  -- ? = {value!r}"), "want": one, "second": two,
            "multiplied": {g: v or 0 for g, v in plain.items()}, "unmatched": 0, "keyed": []}


# ---------------------------------------------------------------- compare
def label(value) -> str:
    text = "" if value is None else str(value).strip().casefold()
    if text == NO_NAME:
        text = ""
    try:
        return repr(float(text))
    except ValueError:
        return text


def folded(values: dict) -> dict:
    out: dict = collections.defaultdict(float)
    for k, v in values.items():
        out[label(k)] += float(v or 0)
    return dict(out)


def near(a: float, b: float) -> bool:
    return abs(a - b) <= TOL + 1e-9 * abs(b)


def judge(result, truth: dict) -> dict:
    notes = [n.message_id for n in result.answer.answer_notes]
    out = {"card": (result.answer.text or "")[:900], "notes": notes}
    want, second = folded(truth["want"]), folded(truth["second"])
    if want.keys() != second.keys() or not all(near(want[k], second[k]) for k in want):
        out["own_two_ways_differ"] = [str(sorted(want.items())[:6]), str(sorted(second.items())[:6])]
    got: dict = collections.defaultdict(float)
    masked, lines = [], []
    for labels, value in result.rows:
        key = "|".join(label(x) for x in labels)
        try:
            got[key] += float(value)
            lines.append(float(value))
        except (TypeError, ValueError):
            masked.append(key)
    wanted = {k: v for k, v in want.items() if k not in masked}
    gone = [k for k, v in wanted.items() if k not in got and not near(v, 0)]
    over = [k for k in got if k not in wanted and not near(got[k], 0)]
    bad = [k for k in got if k in wanted and not near(got[k], wanted[k])]
    if not (gone or over or bad):
        left = {"left_out": truth["unmatched"]} if truth["unmatched"] else {}  # child rows without a parent: in no line
        return {**out, "outcome": "right", **left, **({"masked": len(masked)} if masked else {})}
    detail = {"missing": gone[:5], "not_wanted": over[:5], "differing": bad[:5]}
    # rows of values the app has no name for, together in one line: the number is checked, the names are not shown
    if UNNAMED in got and gone and near(got[UNNAMED], sum(wanted[k] for k in gone)):
        rest_over = [k for k in over if k != UNNAMED and not near(got[k], truth["unmatched"])]
        if not rest_over and not bad:
            return {**out, "outcome": "unnamed", "unnamed": [len(gone), len(wanted)], **detail}
    if not gone and not over and bad == [""] and near(got[""], wanted[""] + truth["unmatched"]):
        return {**out, "outcome": "right", "blank_row": ""}
    # a row of its own for the child rows with an empty or unknown key
    if not bad and not gone and len(over) == 1 and near(got[over[0]], truth["unmatched"]):
        return {**out, "outcome": "right", "blank_row": over[0]}
    if not bad and not over and (notes or masked):
        return {**out, "outcome": "right", "part_shown": [len(got), len(wanted)]}
    if truth["keyed"] and not masked:  # equal names kept apart by their key
        mine = sorted(v for v in truth["keyed"] if not near(v, 0))
        theirs = sorted(v for v in lines if not near(v, 0))
        blank = next((v for v in theirs if "" in got and near(v, got[""]) and near(v, truth["unmatched"])), None)
        if blank is not None and len(theirs) == len(mine) + 1:  # the row of its own for empty keys
            theirs.remove(blank)
        if len(mine) == len(theirs) and all(near(a, b) for a, b in zip(mine, theirs)):
            return {**out, "outcome": "right", "apart_by_key": True}
    out.update(detail)
    out.update(outcome="WRONG", got=str(sorted(got.items())[:8]), want=str(sorted(wanted.items())[:8]),
               rows=[len(got), len(wanted)], differ=[len(bad), len(gone), len(over)], unmatched=truth["unmatched"])
    if "multiplied" in truth:
        many = folded(truth["multiplied"])
        out["equals_multiplied_join"] = all(k in many and near(v, many[k]) for k, v in got.items())
    return out


# ---------------------------------------------------------------- ask
def plan_of(operation: str, column: str, split: str = "", where: tuple = ()) -> dict:
    return {"operation": operation, "column": column, "filters": [{"column": where[0], "value": str(where[1])}] if where else [],
            "split": [split] if split else [], "year": 0, "month": 0, "top": 0, "per": ""}


def ask(engine, plan: dict):
    try:
        result = engine.calculate(plan, w.USER)
    except Exception as error:  # noqa: BLE001
        return None, f"{type(error).__name__}: {error}"[:300]
    if result.answer.message_id:
        return None, f"{result.answer.message_id} {result.answer.message}"[:300]
    return result, ""


def first_answered(engine, tries: list) -> dict:
    """The first of these (plan, truth maker) the app answers, judged; else the refusal of the first."""
    why = ""
    for plan, truth in tries:
        result, refused = ask(engine, plan)
        if result is None:
            why = why or f"{refused} [{json.dumps(plan)}]"
            continue
        try:
            known = truth()
        except Exception as error:  # noqa: BLE001 - an answer without own SQL is reported, not dropped
            return {"outcome": "no_own_sql", "why": f"{type(error).__name__}: {error}", "plan": plan}
        return {**judge(result, known), "plan": plan, "sql": known["sql"], "again": (plan, truth)}
    return {"outcome": "refused" if tries else "nothing_to_ask", "why": why}


def entries(catalogue, table: str) -> list:
    found = [e for e in catalogue.entries if e.kind == gm.COLUMN and e.table.casefold().split(".")[-1] == table]
    return sorted(found, key=lambda e: (e.role != gm.R_GROUP, e.role == gm.R_ID))


def column_of(entry) -> str:
    return entry.id.rsplit(".", 1)[-1].casefold()


def paths(catalogue, link: tuple) -> list[list]:
    """The link, then each table further up over links in use (as causes.ask walks them)."""
    up = [k for k in catalogue.model.links if k.accepted and not k.private]
    found = [[link]]
    seen = {link[0], link[2]} | {c.key_of(k.child_table, k.child_column, k.parent_table, k.parent_column)[2] for k in up
                                 if k.child_table.split(".")[-1].casefold() == link[0]}
    for path in found:
        for k in up:
            key = c.key_of(k.child_table, k.child_column, k.parent_table, k.parent_column)
            if key[0] == path[-1][2] and key[2] not in seen:
                seen.add(key[2])
                found.append([*path, key])
    return found


def measure_link(engine, catalogue, data: Data, link: tuple, keys: set) -> dict:
    child, col, parent, _ = link
    name = {e.table.casefold().split(".")[-1]: e.table for e in catalogue.entries}
    rows_of = name.get(child, child), name.get(parent, parent)
    figures = {t: [e for e in entries(catalogue, t) if column_of(e) in data.columns(t) and e.role not in (gm.R_ID, gm.R_GROUP)
                   and (t, column_of(e)) not in keys and data.is_number(t, column_of(e))][:TRIES] for t in (child, parent)}
    groups = [(path, e) for path in paths(catalogue, link) for e in entries(catalogue, path[-1][2])[:TRIES]][:10]
    def grouped(path, column, figure):
        return own_column(data, child, column, figure) if child == parent else by_child(data, path, column, figure)

    out = {}
    out["count"] = first_answered(engine, [(plan_of(gm.ROWS, rows_of[0], e.id), lambda p=p, e=e: grouped(p, column_of(e), ""))
                                           for p, e in groups])
    out["sum"] = first_answered(engine, [(plan_of(gm.OP_SUM, f.id, e.id),
                                          lambda p=p, e=e, f=f: grouped(p, column_of(e), column_of(f)))
                                         for f in figures[child][:2] for p, e in groups[:6]])
    if child == parent:
        return out
    through = [e for e in entries(catalogue, child) if e.role in (gm.R_GROUP, gm.R_YESNO, gm.R_UNKNOWN, gm.R_NAME, gm.R_TEXT)
               and column_of(e) != col and data.common(child, column_of(e)) is not None][:TRIES]
    out["parent_count_filter"] = first_answered(engine, [
        (plan_of(gm.ROWS, rows_of[1], where=(e.id, data.common(child, column_of(e)))),
         lambda e=e: by_parent(data, link, column_of(e), data.common(child, column_of(e)), "", False)) for e in through])
    out["parent_sum_filter"] = first_answered(engine, [
        (plan_of(gm.OP_SUM, f.id, where=(e.id, data.common(child, column_of(e)))),
         lambda e=e, f=f: by_parent(data, link, column_of(e), data.common(child, column_of(e)), column_of(f), False))
        for f in figures[parent][:2] for e in through[:3]])
    out["parent_count_split"] = first_answered(engine, [
        (plan_of(gm.ROWS, rows_of[1], e.id), lambda e=e: by_parent(data, link, column_of(e), None, "", True)) for e in through])
    out["parent_sum_split"] = first_answered(engine, [
        (plan_of(gm.OP_SUM, f.id, e.id), lambda e=e, f=f: by_parent(data, link, column_of(e), None, column_of(f), True))
        for f in figures[parent][:2] for e in through[:3]])
    return out


def confirm_columns(world) -> None:
    """The admin's Yes per column that is not personal (amount: total, price: average ...), links left as they are."""
    build = world.model()
    roles = {e.id: e.role for e in build.entries}
    records = []
    for p in gm.list_proposals(build):
        if p.decision or p.kind in (gm.P_PERSONAL, gm.P_NAMES) or not p.allowed:
            continue
        choice = next((x for x in (gm.SUM, gm.AVG, gm.LAST, gm.USE) if x in p.allowed), "")
        if roles.get(p.subject) in (gm.R_ID, gm.R_PERSONAL) or not choice:
            continue
        records.append(gm.decision(p.subject, choice, by="admin", table=p.table, column=p.column, column_type=p.column_type))
    if records:
        gm._save(world.store, records, None, world.svc, "confirm_one", "admin")  # noqa: SLF001


def empty_keys(data: Data, links: list) -> list[str]:
    """About every seventh child row loses its key, after the Build (rows that arrive later)."""
    failed = []
    with sqlite3.connect(data.db) as x:
        x.execute("PRAGMA writable_schema=ON")
        for name, sql in x.execute("SELECT name, sql FROM sqlite_master WHERE type='table' AND sql IS NOT NULL").fetchall():
            x.execute("UPDATE sqlite_master SET sql=? WHERE type='table' AND name=?",
                      (re.sub(r"(?i)\s+NOT\s+NULL", "", sql), name))
    for child, col, *_ in links:
        try:
            if col in [r[1].casefold() for r in data.sql(f"PRAGMA table_info({q(child)})") if r[5]]:
                failed.append(f"{child}.{col}: part of the primary key, not emptied")
                continue
            with sqlite3.connect(data.db) as x:
                x.execute(f"UPDATE {q(child)} SET {q(col)} = NULL WHERE abs(rowid) % 7 = 3")
        except sqlite3.Error as error:
            failed.append(f"{child}.{col}: {error}")
    return failed


def two_targets(engine, data: Data) -> dict:
    """orders has two links to cities: what is answered, and whose city is it."""
    out = {}
    for name, plan, figure in (("count", plan_of(gm.ROWS, "orders", "cities.region"), ""),
                               ("sum", plan_of(gm.OP_SUM, "orders.amount", "cities.region"), "amount")):
        result, refused = ask(engine, plan)
        if result is None:
            out[name] = {"outcome": "refused", "why": refused, "plan": plan}
            continue
        seen = {col: judge(result, by_child(data, [("orders", col, "cities", "city_id")], "region", figure))
                for col in ("ship_city_id", "bill_city_id")}
        right = [col for col, v in seen.items() if v["outcome"] == "right"]
        out[name] = {**seen["ship_city_id"], "outcome": "picked " + right[0] if right else "WRONG", "plan": plan}
    for name, plan in (("filter_city", plan_of(gm.ROWS, "orders", where=("cities.city_nm", "Birchton 1"))),
                       ("parent_by_channel", plan_of(gm.ROWS, "cities", where=("orders.channel", "Alder")))):
        result, refused = ask(engine, plan)
        out[name] = {"plan": plan, "outcome": "refused", "why": refused} if result is None else {
            "plan": plan, "outcome": "answered", "card": result.answer.text, "got": str(result.rows)}
    return out


def one(name: str, shard: int, of: int, tmp: Path, save) -> dict:
    db = database(name, tmp).resolve()
    data = Data(db)
    wanted = c.truth(db, name)
    started = time.monotonic()
    world, auth = w.start(db)
    seconds = round(time.monotonic() - started, 1)
    snap, ev = c.evidence(db, tmp)
    edges = {c.key_of(e.from_table, e.from_cols[0], e.to_table, e.to_cols[0]): e for e in ev.edges if len(e.from_cols) == 1}
    w.say_yes_to_name_cards(world)
    w.confirm(world, everything=False)
    rows, extra = c.classify(world, auth, snap, edges, wanted)
    usable = [k for k, r in zip(sorted(wanted), rows) if r["state"] == "usable"]
    usable += [tuple(re.split(r"[.>]", x)) for x in extra]
    confirm_columns(world)
    engine = world.engine(auth)
    catalogue = engine.catalogue_now()
    keys = {(k[0], k[1]) for k in wanted} | {(k[2], k[3]) for k in wanted}
    mine = usable[shard::of]
    report = {"database": name, "shard": f"{shard}/{of}", "build_seconds": seconds, "true_links": len(wanted), "extra": extra,
              "usable": len(usable), "states": {"%s.%s>%s.%s" % k: r["state"] for k, r in zip(sorted(wanted), rows)},
              "links": {}}
    again = []
    for link in mine:
        text = "%s.%s>%s.%s" % link
        try:
            found = measure_link(engine, catalogue, data, link, keys)
        except Exception as error:  # noqa: BLE001
            found = {"count": {"outcome": "script_error", "why": f"{type(error).__name__}: {error}"}}
        for kind, v in found.items():
            if "again" in v:
                again.append((text, kind, v.pop("again")))
        report["links"][text] = found
        print_link(name, text, found)
        save(report)
    if name in EDGES:
        report["two_targets"] = two_targets(engine, data)
        print_link(name, "two_targets", report["two_targets"])
    if name == "edges":  # the text keys get other case / spaces after the Build
        with sqlite3.connect(db) as x:
            spell_differently(x)
        for text, kind, item in again:
            if text.startswith("sales."):
                found = {"spelled_" + kind: repeat(world, auth, item)}
                report["links"][text].update(found)
                print_link(name, text, found)
    report["not_emptied"] = empty_keys(data, mine)
    for text, kind, item in again:
        if kind in ("count", "sum", "parent_count_filter", "parent_count_split"):
            found = {"empty_" + kind: repeat(world, auth, item)}
            report["links"][text].update(found)
            print_link(name, text, found)
    world.close()
    return report


def repeat(world, auth, item) -> dict:
    """The same question on the changed data; the expected value is taken again."""
    plan, truth = item
    out = first_answered(world.engine(auth), [(plan, truth)])
    out.pop("again", None)
    return out


def print_link(name: str, text: str, found: dict) -> None:
    print("LINK", name, text, " ".join(f"{k}={v['outcome']}" for k, v in found.items()), flush=True)
    for kind, v in found.items():
        if v["outcome"] not in ("right", "refused", "nothing_to_ask") or "own_two_ways_differ" in v:
            print("   CHECK", kind, json.dumps(v, default=str)[:2500], flush=True)


def main(out: str, names: list[str]) -> None:
    target = Path(out).resolve()
    target.mkdir(parents=True, exist_ok=True)
    for item in names:
        name, _, part = item.partition("@")
        shard, of = (int(x) for x in (part or "0/1").split("/"))
        file = target / f"{name}-{shard}.json"

        def save(report, file=file) -> None:
            file.write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            try:
                report = one(name, shard, of, Path(tmp), save)
            except Exception as error:  # noqa: BLE001
                import traceback

                traceback.print_exc()
                report = {"database": name, "error": f"{type(error).__name__}: {error}"[:600], "links": {}}
        save(report)
        counts: dict = collections.defaultdict(collections.Counter)
        for found in report["links"].values():
            for kind, v in found.items():
                counts[kind][v["outcome"]] += 1
        print("SUMMARY", item, json.dumps({k: dict(v) for k, v in counts.items()}), "usable", report.get("usable"),
              "error", report.get("error", ""), flush=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
