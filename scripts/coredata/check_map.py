"""GitHub runner only: the ONE table of the approved topic, from SQL Server and for speed at large size.

    python scripts/coredata/check_map.py sqlserver 2000 out   (after scripts/sqlserver/setup.ps1)
    python scripts/coredata/check_map.py speed 200000 out     (24 months of that many calls, straight into the copy)

The approved map is the one written by hand in autorag/tests/topic_calls.py.
"""
from __future__ import annotations

import datetime as dt
import json
import random
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "sqlserver"), str(REPO / "scripts" / "coredata")]

from autorag.engine.copy_writer import CopyBuilder, CopyColumn  # noqa: E402
from autorag.engine.execution_map import check_period, read_readiness  # noqa: E402
from autorag.engine.mapped_reconcile import reconcile  # noqa: E402
from autorag.engine.mapped_relation import materialize  # noqa: E402
from autorag.tests import topic_calls as tc  # noqa: E402
from autorag.tests.topic_support import template  # noqa: E402
from scripts.coredata import expected, make_data, sqlserver_check  # noqa: E402

TARGET_SECONDS = 2.0
QUESTIONS = {
    "count of a day": "SELECT COUNT(*) FROM calls WHERE call_date='2025-03-08'",
    "month total": "SELECT SUM(wait_seconds) FROM calls WHERE call_date>='2025-05-01' AND call_date<'2025-06-01'",
    "group by queue, a year": "SELECT queue_name,COUNT(*) FROM calls WHERE call_date>='2024-01-01' AND "
                              "call_date<'2025-01-01' GROUP BY queue_name",
    "distinct callers, two years": "SELECT COUNT(DISTINCT caller_id) FROM calls",
    "distinct callers, date range": "SELECT COUNT(DISTINCT caller_id) FROM calls WHERE call_date>='2024-01-01' AND "
                                    "call_date<'2025-12-01'",
    # "+call_date" keeps SQLite on the caller index; without it the period index is taken and the count sorts every row
    "distinct callers, date range, caller index": "SELECT COUNT(DISTINCT caller_id) FROM calls WHERE "
                                                  "+call_date>='2024-01-01' AND +call_date<'2025-12-01'",
    "average talk, two years": "SELECT AVG(talk_seconds) FROM calls",
    "one queue, one month": "SELECT COUNT(*) FROM calls WHERE queue_name='Billing' AND call_date>='2024-10-01' AND "
                            "call_date<'2024-11-01'",
    "team share, a year": "SELECT team_name,AVG(resolved) FROM calls WHERE call_date>='2025-01-01' AND "
                          "call_date<'2025-12-01' GROUP BY team_name",
    "top five months": "SELECT substr(call_date,1,7),COUNT(*) n FROM calls GROUP BY 1 ORDER BY n DESC LIMIT 5",
    "priority calls, a year": "SELECT COUNT(*) FROM calls WHERE service_class='priority' AND call_date>='2024-01-01' AND "
                              "call_date<'2025-01-01'",
    "voice calls, all": "SELECT COUNT(*) FROM calls WHERE channel='voice'",
}


def peak_mb() -> int:
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in ("peak", "working", "a", "b", "c", "d", "e", "f")]

    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    psapi = ctypes.WinDLL("psapi")
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
    return counters.peak // (1 << 20)


def direct_copy(target: Path, size: int) -> tuple[dict, int]:
    """The month tables as the source delivers them, written one month at a time (nothing larger is held in memory)."""
    rng = random.Random(7)
    found: dict = {}
    total = 0
    kinds = {"BIGINT": "int", "DECIMAL": "decimal", "DATE": "date", "NVARCHAR": "text"}

    def table(builder, database, name, columns, rows):
        table_id = f"{database}.{name}"
        copied = [CopyColumn(f"{table_id}.{n}", n, kinds[t.split("(")[0]], 9 if t.startswith("DECIMAL") else None,
                             2 if t.startswith("DECIMAL") else None, private=n == make_data.PRIVATE_COLUMN)
                  for n, t in columns]
        writer = builder.table(table_id, columns=copied, copy_table_template=template(table_id, copied), name=table_id)
        kept = [c for c in copied if not c.private]
        batch = []
        for row in rows:
            batch.append([row.get(c.name) for c in kept])
            if len(batch) >= 2000:
                writer.add(batch)
                batch = []
        writer.add(batch)
        writer.close()
        found[(database, name)] = (table_id, {c.name: c.id for c in kept})
        return writer.rows

    def month(year, number):
        key = make_data.ym(year, number)
        days = 20 if key == "2025-12" else 28
        for index in range(size):
            event = {"call_id": f"C{year}{number:02d}{index:07d}", "caller_id": f"caller-{rng.randrange(size * 3):07d}",
                     "call_date": dt.date(year, number, index % days + 1), "wait_seconds": 3 * rng.randrange(5, 120),
                     "talk_seconds": 40 + rng.randrange(900), "resolved": rng.randrange(2),
                     "channel": ("voice", "chat", "callback")[rng.randrange(3)],
                     "service_class": "priority" if index % 5 == 0 else "normal",
                     "queue_id": f"Q{rng.randrange(6):02d}", "agent_id": f"A{rng.randrange(18):03d}",
                     make_data.PRIVATE_COLUMN: "invented", "survey_score": None if index % 4 else 1 + index % 5,
                     "hold_seconds": index % 90, "post_call_work_seconds": index % 180}
            row = make_data._delivered(event, key, event["wait_seconds"])  # noqa: SLF001
            row["delivery_id"] = f"D{key}{index}"
            yield row

    with CopyBuilder(target, batch_size=2000, largest_copy_bytes=40_000_000_000, max_sqlite_columns=2000) as builder:
        for year in (2024, 2025):
            database = f"call_lab_{year}"
            table(builder, database, "queue_directory", (("queue_id", "NVARCHAR(3)"), ("queue_name", "NVARCHAR(60)")),
                  [{"queue_id": k, "queue_name": v} for k, v in make_data.QUEUES.items()])
            table(builder, database, "agent_roster", (("agent_id", "NVARCHAR(4)"), ("team_name", "NVARCHAR(40)")),
                  [{"agent_id": k, "team_name": v} for k, v in make_data.AGENT_TEAMS.items()])
            for number in range(1, 13):
                total += table(builder, database, make_data.month_table_name(year, number),
                               make_data._month_columns(year, number), month(year, number))  # noqa: SLF001
        builder.finish()
    return found, total


def speed(size: int, out: Path) -> None:
    copy = out / "work" / "copy.sqlite"
    started = time.monotonic()
    found, total = direct_copy(copy, size)
    copied = time.monotonic() - started
    bytes_copy = copy.stat().st_size
    started = time.monotonic()
    approved = tc.approved(found)
    result = materialize(copy, approved)
    built = time.monotonic() - started
    started = time.monotonic()
    report = reconcile(copy, approved)
    checked = time.monotonic() - started
    lines = {"rows_source": total, "rows_table": result.rows, "copy_seconds": round(copied, 1),
             "copy_bytes": bytes_copy, "build_seconds": round(built, 1), "file_bytes_after": copy.stat().st_size,
             "reconcile_seconds": round(checked, 1), "reconcile_ok": report.ok, "peak_memory_mb": peak_mb(),
             "questions": {}}
    print({k: v for k, v in lines.items() if k != "questions"}, flush=True)
    with closing(sqlite3.connect(copy)) as connection:
        for name, sql in QUESTIONS.items():
            started = time.monotonic()
            connection.execute(sql).fetchall()
            seconds = time.monotonic() - started
            item = {"seconds": round(seconds, 3)}
            if seconds > TARGET_SECONDS:
                item["plan"] = [row[-1] for row in connection.execute("EXPLAIN QUERY PLAN " + sql)]
            lines["questions"][name] = item
            print(name, item, flush=True)
    (out / "speed.json").write_text(json.dumps(lines, indent=1), encoding="utf-8")
    copy.unlink()
    if not report.ok:
        raise SystemExit("\n".join(report.failures))


def sqlserver(size: int, out: Path) -> None:
    import check_copy

    lab = check_copy.Lab(out / "work")
    folder = lab.root / "generated"
    built = make_data.build(folder, calls_per_month=size)
    check_copy.load(built["outputs"])
    databases = [o["database"] for o in built["outputs"]]
    target = lab.root / "copy" / "copy.sqlite"
    # what the admin opens for the questions; the caller's number stays private
    opened = (*check_copy.OPENED, "queue_id", "queue_name", "agent_id", "team_name")
    with lab.guard.socket_guard.intercept_sockets():
        looked = [lab.look(d, lambda _t, column: column in opened) for d in databases]
        done = lab.copy(target, looked, label="copy")
    found = {(database, table): (result.table_id, {c.name: c.id for c in columns if not c.private and not c.reason})
             for (database, _schema, table), (result, _package, columns) in done.items()}
    approved = tc.approved(found)
    started = time.monotonic()
    result = materialize(target, approved)
    print(f"table built in {time.monotonic() - started:.1f} s, {result.rows} rows", flush=True)
    report = reconcile(target, approved)
    print(report.report, flush=True)
    wanted = {r["id"]: r for r in expected.build_expected(calls_per_month=size)}
    wrong = []
    with closing(sqlite3.connect(target)) as connection:
        ready = read_readiness(connection)

        def ask(sql, *values):
            return connection.execute(sql, values).fetchall()

        for name, record in wanted.items():
            periods, columns, values = tc.NEEDS[name]
            states = [check_period(ready, columns, a, b, values).state for a, b in periods]
            complete = all(s == "complete" for s in states)
            if complete != (record["expect"] == "calculate"):
                wrong.append(f"{name}: {states}")
            elif complete and not sqlserver_check.same(tc.by_sql(name, ask), record["answer"]):
                wrong.append(f"{name}: {tc.by_sql(name, ask)} != {record['answer']}")
    print(f"questions from SQL Server: {len(wanted) - len(wrong)} of {len(wanted)} right; wrong: {wrong}")
    (out / "sqlserver.json").write_text(json.dumps({"wrong": wrong, "reconcile_ok": report.ok,
                                                    "report": report.report}, indent=1), encoding="utf-8")
    if wrong or not report.ok:
        raise SystemExit("differences")


if __name__ == "__main__":
    mode, size, out = sys.argv[1], int(sys.argv[2]), Path(sys.argv[3]).resolve()
    (out / "work").mkdir(parents=True, exist_ok=True)
    {"speed": speed, "sqlserver": sqlserver}[mode](size, out)
