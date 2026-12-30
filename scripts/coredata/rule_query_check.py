"""GitHub runner only: every "complete" calculation form against the report query itself, on SQL Server.

Invented data, three topics, two different fillings each. For every figure that has a form, the form's own texts and
rules are calculated and compared with what the report query returns. Each query is also changed in one place
(filter, limit, join, distinct, divisor); when the change alters the result, the form must change or be refused.
Writes <out>/report.txt. Exit 1 on any difference.
"""
from __future__ import annotations

import datetime as dt
import random
import re
import sys
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sqlserver"))

import sqlsrv  # noqa: E402

from autorag.engine import sql_notation as sn  # noqa: E402
from autorag.engine.rule_query import analyze  # noqa: E402
from autorag.tests import rule_query_cases as rq  # noqa: E402

LINES: list[str] = []
WRONG: list[str] = []
SEEDS = (11, 12)
NUMBERS = {"int", "decimal(10,2)"}


def say(text: str) -> None:
    LINES.append(text)
    print(text, flush=True)


def wrong(text: str) -> None:
    WRONG.append(text)
    say("WRONG " + text)


# ---- invented data -----------------------------------------------------------------------------------------------------

def rows_of(topic: str, seed: int) -> dict[str, list[tuple]]:
    """Empty values, keys that point nowhere, groups without a match, midnight and month-end times, several child rows."""
    n = rq.TOPICS[topic]
    r = random.Random(f"{topic}-{seed}")
    parents = [(i, f"{chr(64 + i)} point", n["r1"] if i % 2 else "South", i * 10) for i in range(1, 7)]
    facts = []
    special = [dt.datetime(2026, 1, 1), dt.datetime(2026, 1, 31), dt.datetime(2026, 1, 31, 18, 30),
               dt.datetime(2026, 2, 1), dt.datetime(2025, 12, 31, 23, 59, 59), dt.datetime(2026, 1, 1, 9, 0)]
    for i in range(1, 241):
        at = special[i % len(special)] if i <= 30 else \
            dt.datetime(2025, 12, 20) + dt.timedelta(seconds=r.randrange(0, 100 * 86400))
        parent = r.choice([1, 2, 3, 4, 5, 1, 2, None, 99])
        state = n["s2"] if parent == 5 else r.choice([n["s1"], n["s1"], n["s1"], n["s2"], "other", None])
        flag = 0 if parent == 5 else int(state == n["s1"]) if r.random() < 0.9 else r.choice([0, 1, None])
        end = None if r.random() < 0.15 else at + dt.timedelta(seconds=r.choice([0, 30, 599, 600, 601, 4000, 90000]))
        wait = None if r.random() < 0.15 else r.choice([0, 4, 5, 6, 10, 19, 20, 20, 21, 33, 47, 60])
        dur = None if r.random() < 0.15 else r.randrange(1, 90)
        cost = None if r.random() < 0.2 or parent == 4 else Decimal(r.randrange(0, 5000)) / 100
        who = r.choice(["A1", "A2", "B7", "B8", "C3", None])
        facts.append((i, parent, at, end, wait, dur, flag, state, cost, who))
    children, number = [], 0
    for i in range(1, 241):
        for _ in range(r.choice([0, 0, 1, 1, 1, 2, 3])):
            number += 1
            children.append((number, i, r.choice([n["k1"], "note", "note", None]), r.choice([None, 1, 5, 7, 30, 120])))
    return {n["P"]: parents, n["F"]: facts, n["C"]: children}


def literal(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, dt.datetime):
        return f"'{value.isoformat(timespec='seconds')}'"
    if isinstance(value, str):
        return "N'" + value.replace("'", "''") + "'"
    return str(value)


def make_database(topic: str, seed: int) -> str:
    name = f"rulequery_{topic}_{seed}"
    loader = sqlsrv.LOADER
    sqlsrv._admin(f"CREATE DATABASE [{name}]")
    sqlsrv._admin(f"CREATE USER [{loader}] FOR LOGIN [{loader}];\nALTER ROLE db_owner ADD MEMBER [{loader}];", name)
    data = rows_of(topic, seed)
    with sqlsrv.connect(name) as conn, conn.cursor() as cur:
        for table, columns in rq.schema(topic).items():
            made = ", ".join(f"[{c}] {kind}{' NOT NULL PRIMARY KEY' if i == 0 else ' NULL'}"
                             for i, (c, kind) in enumerate(columns))
            cur.execute(f"CREATE TABLE [{table}] ({made})")
            rows = data[table]
            for start in range(0, len(rows), 500):
                values = ", ".join("(" + ", ".join(literal(v) for v in row) + ")" for row in rows[start:start + 500])
                cur.execute(f"INSERT INTO [{table}] VALUES {values}")
    return name


def run(cur, query: str) -> list[tuple]:
    """The rows of the last result the script returns."""
    for name in re.findall(r"(?i)INTO\s+(#\w+)", query):  # temp tables live as long as the connection
        cur.execute(f"IF OBJECT_ID('tempdb..{name}') IS NOT NULL DROP TABLE {name}")
    cur.execute(query)
    found: list[tuple] = []
    while True:
        if cur.description is not None:
            found = [tuple(row) for row in cur.fetchall()]
        if not cur.nextset():
            return found


# ---- the form, calculated ------------------------------------------------------------------------------------------------

class DivideByZero(Exception):
    pass


def part_values(cur, form, part) -> tuple[dict, dict]:
    keys = len(form.groups)
    values = {tuple(row[:keys]): row[keys] for row in run(cur, part.text)}
    selected = "".join(f"{g}, " for g in form.group_sql.split(", ")) if keys else ""
    count = f"SELECT {selected}COUNT(*) FROM {form.from_sql}" + (f" WHERE {part.where_sql}" if part.where_sql else "") \
        + (f" GROUP BY {form.group_sql}" if keys else "")
    return values, {tuple(row[:keys]): row[keys] for row in run(cur, count)}


def part_value(part, value, matched: int, population: int):
    if part.when_none == "null_if_none" and matched == 0:
        value = None
    elif part.when_none == "zero_for_other_rows" and (value is None or matched == 0):
        value = 0 if population > matched else value if matched else None
    elif part.when_none == "zero_if_rows" and value is None and population > 0:
        value = 0
    elif part.when_none == "zero_if_matched" and value is None and matched > 0:
        value = 0
    if part.null_to_zero and value is None:
        value = 0
    if part.times and value is not None:
        value = Decimal(str(value)) * Decimal(part.times)
    return value


def combined(c, values: list):
    value = values[0]
    if value is not None:
        value = Decimal(str(value))
        if c.before:
            value *= Decimal(c.before)
    if c.divide:
        below = values[1] if c.divide == "part" else Decimal(c.divide)
        if below is not None:
            below = Decimal(str(below))
        if c.on_zero == "empty" and below == 0:
            below = None
        if value is None or below is None:
            value = None
        elif below == 0:
            raise DivideByZero
        else:
            value = value / below
            if c.whole:
                value = Decimal(int(value))  # towards zero, as T-SQL cuts whole numbers
    if c.after and value is not None:
        value *= Decimal(c.after)
    if c.when_null and value is None:
        value = Decimal(0)
    if c.round is not None and value is not None:
        value = value.quantize(Decimal(1).scaleb(-c.round), rounding=ROUND_HALF_UP)
    return value


def calculate(cur, form) -> list[tuple[tuple, object]]:
    """[(group key, figure)] from the form alone."""
    keys = len(form.groups)
    selected = "".join(f"{g}, " for g in form.group_sql.split(", ")) if keys else ""
    population_sql = f"SELECT {selected}COUNT(*) FROM {form.from_sql}" \
        + (f" WHERE {form.where_sql}" if form.where_sql else "") + (f" GROUP BY {form.group_sql}" if keys else "")
    population = {tuple(row[:keys]): row[keys] for row in run(cur, population_sql)}
    parts = [(part, *part_values(cur, form, part)) for part in form.parts]
    found = []
    for key, rows in population.items():
        values = []
        for part, answers, matched in parts:
            count_kind = part.operation in ("rows", "count_values", "different")
            values.append(part_value(part, answers.get(key, 0 if count_kind else None), matched.get(key, 0), rows))
        found.append((key, combined(form.combine, values)))
    return found


def same(left, right) -> bool:
    if left is None or right is None:
        return left is None and right is None
    left, right = Decimal(str(left)), Decimal(str(right))
    return abs(left - right) <= Decimal("0.0001") * max(Decimal(1), abs(right))


def ordered(values: list) -> list:
    return sorted(values, key=lambda v: (v is not None, Decimal(str(v)) if v is not None else 0))


def compare(cur, query: str, measure) -> str:
    """"" when the form gives what the report query gives."""
    form = measure.form
    try:
        original = run(cur, query)
    except Exception as error:  # noqa: BLE001
        if "ivide by zero" not in str(error):
            return f"the report query itself failed: {str(error)[:200]}"
        try:
            calculate(cur, form)
        except DivideByZero:
            return ""
        except Exception as other:  # noqa: BLE001
            return "" if "ivide by zero" in str(other) else f"form failed differently: {str(other)[:200]}"
        return "the report query divides by zero, the form gives a number"
    try:
        made = calculate(cur, form)
    except Exception as error:  # noqa: BLE001
        return f"the form could not be calculated: {type(error).__name__} {str(error)[:200]}"
    at = measure.position
    if all(position is not None for position in form.group_columns):
        wanted = {tuple(str(row[p]) for p in form.group_columns): row[at] for row in original}
        got = {tuple(str(v) for v in key): value for key, value in made}
        if len(wanted) != len(original) or wanted.keys() != got.keys():
            return f"groups differ: report {len(original)}, form {len(made)}"
        for key, value in wanted.items():
            if not same(got[key], value):
                return f"group {key}: report {value}, form {got[key]}"
        return ""
    wanted_all, got_all = ordered([row[at] for row in original]), ordered([value for _, value in made])
    if len(wanted_all) != len(got_all) or not all(same(a, b) for a, b in zip(got_all, wanted_all)):
        return f"values differ: report {wanted_all[:6]}, form {got_all[:6]}"
    return ""


def signature(report) -> str:
    seen = []
    for m in report.measures:
        if m.form is None:
            seen.append(f"refused {m.reason}")
            continue
        f = m.form
        seen.append(repr((m.position, [(p.text, p.when_none, p.null_to_zero, p.times) for p in f.parts], f.combine,
                          f.where_sql, f.group_sql)))
    return "\n".join(seen)


# ---- changed queries -------------------------------------------------------------------------------------------------------

def mutants(topic: str, query: str) -> list[tuple[str, str]]:
    n = rq.TOPICS[topic]
    changes = [
        ("filter", f"'{n['s1']}'", f"'{n['s2']}'"), ("filter", f"{n['flag']} = 1", f"{n['flag']} = 0"),
        ("limit", "<= 20", "< 20"), ("limit", "<= 600", "< 600"), ("limit", ">= '2026-01-01'", "> '2026-01-01'"),
        ("limit", "'2026-01-31'", "'2026-02-01'"), ("limit", "< '2026-02-01'", "<= '2026-02-01'"),
        ("limit", "BETWEEN 5 AND 20", "BETWEEN 6 AND 20"),
        ("join", "LEFT JOIN", "JOIN"), ("join", f"p.id = f.{n['pid']} AND", f"p.id = f.{n['pid']} WHERE"),
        ("distinct", "COUNT(DISTINCT ", "COUNT("), ("distinct", f"COUNT({n['end']})", "COUNT(*)"),
        ("divisor", "/ NULLIF(COUNT(*), 0)", f"/ NULLIF(COUNT({n['wait']}), 0)"),
        ("divisor", "/ COUNT(*)", f"/ NULLIF(COUNT({n['end']}), 0)"),
        ("factor", "100.0", "1000.0"), ("case", "ELSE 0 END", "END"), ("case", "THEN 1 END", "THEN 1 ELSE 0 END"),
        ("figure", "SUM(", "MAX("), ("figure", "AVG(", "MIN("),
    ]
    return [(kind, query.replace(old, new, 1)) for kind, old, new in changes if old in query]


def translator_card(topic: str):
    """The invented tables as an approved card, to count which forms the app's present translator accepts."""
    n = rq.TOPICS[topic]
    columns = []
    for table, listed in rq.schema(topic).items():
        for name, kind in listed:
            base = kind.split("(")[0]
            columns.append(sn.Column(f"{table}.{name}", name, base, True,
                                     frozenset({"sum", "average", "smallest", "largest", "different"}),
                                     group=True, date=base.startswith("datetime")))
    links = (sn.ApprovedLink(n["pid"], n["P"], "id", True, True),
             sn.ApprovedLink(n["cfk"], n["F"], n["fid"], True, True, child_relation=n["C"]))
    return sn.Relation(n["F"], tuple(columns), row_grain="one", links=links, table_id=n["F"],
                       tables=((n["P"], n["P"], "one"), (n["C"], n["C"], "one")))


def main(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    loader, password = sqlsrv.LOADER, sqlsrv.PASSWORDS[sqlsrv.LOADER]
    sqlsrv._admin(f"CREATE LOGIN [{loader}] WITH PASSWORD = '{password}', CHECK_POLICY = OFF")
    kinds: dict[str, Counter] = {}
    reasons: dict[str, Counter] = {}
    figures = compared = changed = noticed = same_result = translated = parts = queries = 0
    refused_by_translator: Counter = Counter()
    for topic in rq.TOPICS:
        databases = [make_database(topic, seed) for seed in SEEDS]
        connections = [sqlsrv.connect(name) for name in databases]
        cursors = [c.cursor() for c in connections]
        catalog, card = rq.catalog(topic), translator_card(topic)
        for kind, expected, query in rq.cases(topic):
            queries += 1
            report = analyze(query, catalog=catalog)
            refused = [m.reason for m in report.measures if m.form is None]
            got = "-" if not report.measures else refused[0] if refused else "ok"
            if got != expected:
                wrong(f"verdict {topic} [{kind}] expected {expected}, got {got}: {query}")
            count = kinds.setdefault(kind, Counter())
            if report.state == "not readable":
                verdict = "not readable"
            elif not report.measures:
                verdict = "no figure"
            elif not refused:
                verdict = "complete"
            elif "value_missing" in refused:
                verdict = "with hole"
            else:
                verdict = "unread"
            count[verdict] += 1
            for reason in dict.fromkeys(refused):
                reasons.setdefault(kind, Counter())[reason] += 1
            for measure in report.measures:
                if measure.form is None:
                    continue
                figures += 1
                for part in measure.form.parts:
                    parts += 1
                    translation = sn.translate(part.text, card, max_chars=4000)
                    if translation.accepted:
                        translated += 1
                    else:
                        refused_by_translator[translation.refusal.code] += 1
                for name, cur in zip(databases, cursors):
                    problem = compare(cur, query, measure)
                    compared += 1
                    if problem:
                        wrong(f"{name} [{kind}] {measure.name}: {problem}\n  {query}\n  {measure.form.parts[0].text}")
            if refused or not report.measures:
                continue
            for what, mutant in mutants(topic, query):
                changed += 1
                other = analyze(mutant, catalog=catalog)
                differs = False
                for cur in cursors:
                    try:
                        differs = differs or sorted(map(repr, run(cur, query))) != sorted(map(repr, run(cur, mutant)))
                    except Exception:  # noqa: BLE001 - a changed query may divide by zero or be no query any more
                        differs = True
                if not differs:
                    same_result += 1
                elif signature(other) == signature(report):
                    wrong(f"mutation not noticed ({what}) {topic}: {mutant}")
                else:
                    noticed += 1
                for name, cur in zip(databases, cursors):
                    for measure in other.measures:
                        if measure.form is None:
                            continue
                        problem = compare(cur, mutant, measure)
                        compared += 1
                        if problem:
                            wrong(f"{name} [changed {what}] {measure.name}: {problem}\n  {mutant}")
        for connection in connections:
            connection.close()
    total: Counter = Counter()
    say(f"queries {queries}; figures with a form {figures}; comparisons with SQL Server {compared}")
    say("kind of query: complete / with hole / unread / not readable / no figure; reasons, most frequent first")
    for kind, count in kinds.items():
        total += count
        why = ", ".join(f"{r} {n}" for r, n in reasons.get(kind, Counter()).most_common())
        say(f"  {kind}: {count['complete']} / {count['with hole']} / {count['unread']} / {count['not readable']} / "
            f"{count['no figure']}; {why}")
    say("  ALL: " + " / ".join(str(total[k]) for k in ("complete", "with hole", "unread", "not readable", "no figure")))
    overall: Counter = Counter()
    for count in reasons.values():
        overall += count
    say("reasons overall: " + ", ".join(f"{r} {n}" for r, n in overall.most_common()))
    say(f"changed queries {changed}: result changed and noticed {noticed}, result unchanged on this data {same_result}")
    say(f"present translator (sql_notation) accepts {translated} of {parts} parts of complete forms; refused: "
        + ", ".join(f"{r} {n}" for r, n in refused_by_translator.most_common()))
    say(f"differences: {len(WRONG)}")
    (out / "report.txt").write_text("\n".join(LINES) + "\n", encoding="utf-8")
    return 1 if WRONG else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else "out")))
