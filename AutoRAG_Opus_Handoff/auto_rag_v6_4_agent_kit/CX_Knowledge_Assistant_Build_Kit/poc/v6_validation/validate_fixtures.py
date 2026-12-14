#!/usr/bin/env python3
"""Read-only v6 proof harness for inherited SQLite fixtures and isolated freshness contract.

Uses only Python stdlib. It does not import or execute the application/POC generator.
Run from any working directory: python poc/v6_validation/validate_fixtures.py
All fixture databases are opened read-only; Q26b source-writer simulation exists only in RAM.
"""
from __future__ import annotations

import csv
import json
import math
import re
import sqlite3
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POC = ROOT / "poc"
DBDIR = POC / "database"
GOLD = POC / "golden"
SELECTED_IDS = {*(f"G{i:02d}" for i in range(1, 23)), "RC1", "RC2", "RC5", "W1"}


def check(ok: bool, label: str, detail: str = "") -> None:
    print(("PASS" if ok else "FAIL") + ": " + label + (" -- " + detail if detail else ""))
    if not ok:
        raise AssertionError(label + (": " + detail if detail else ""))


def reference_queries(path: Path) -> dict[str, str]:
    records: dict[str, list[str]] = {}
    current = None
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        marker = re.match(r"^--\s+([A-Z]+\d+):", line)
        if marker:
            current = marker.group(1)
            records[current] = []
            continue
        if current:
            records[current].append(line)
    result = {}
    for qid, lines in records.items():
        body = "\n".join(lines)
        body = re.sub(r"/\*.*?\*/", " ", body, flags=re.S)
        body = re.sub(r"--[^\n]*", " ", body)
        statements = [s.strip() for s in body.split(";") if s.strip()]
        if statements:
            result[qid] = statements[0]
    return result


def ro_connect(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def numeric_signature(rows):
    result = []
    for row in rows:
        vals = tuple(float(v) if isinstance(v, (int, float)) else None for v in row)
        result.append(vals)
    return sorted(result, key=repr)


def fixture_parity() -> int:
    base_sql = reference_queries(GOLD / "reference_sql.sql")
    variant_sql = reference_queries(GOLD / "reference_sql_variant.sql")
    check(SELECTED_IDS <= base_sql.keys(), "base reference SQL has all 26 selected examples",
          f"missing={sorted(SELECTED_IDS - base_sql.keys())}")
    check(SELECTED_IDS <= variant_sql.keys(), "renamed reference SQL has all 26 selected examples",
          f"missing={sorted(SELECTED_IDS - variant_sql.keys())}")
    with (GOLD / "golden_questions.csv").open(encoding="utf-8-sig", newline="") as f:
        qa = {r["id"]: r for r in csv.DictReader(f)}
    check(SELECTED_IDS <= qa.keys(), "golden CSV has selected IDs")

    base_path = DBDIR / "cc_poc_reference.sqlite"
    variant_path = DBDIR / "cc_poc_variant_reference.sqlite"
    totals = 0
    for qid in sorted(SELECTED_IDS):
        with ro_connect(base_path) as con1, ro_connect(variant_path) as con2:
            r1 = con1.execute(base_sql[qid]).fetchall()
            r2 = con2.execute(variant_sql[qid]).fetchall()
            # Some questions return renamed labels. Compare cardinality and numeric payload,
            # preserving the fact that entity labels are intentionally a separate semantic test.
            sig1, sig2 = numeric_signature(r1), numeric_signature(r2)
            equal = len(r1) == len(r2) and len(sig1) == len(sig2)
            if equal:
                for row_a, row_b in zip(sig1, sig2):
                    if len(row_a) != len(row_b) or any(
                        (a is None) != (b is None) or
                        (a is not None and not math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-8))
                        for a, b in zip(row_a, row_b)
                    ):
                        equal = False
                        break
            check(equal, f"{qid} numeric parity across base and renamed fixtures",
                  f"rows={len(r1)}/{len(r2)}")
            totals += 1
    return totals


def read_only_negative_controls() -> int:
    checks = 0
    for name in ("cc_poc_reference.sqlite", "cc_poc_variant_reference.sqlite"):
        with ro_connect(DBDIR / name) as con:
            try:
                con.execute("DELETE FROM fact_email_daily WHERE report_date='2026-11-26'")
            except sqlite3.OperationalError:
                denied = True
            else:
                denied = False
            check(denied, f"{name} refuses source DELETE")
            checks += 1
    return checks


def math_and_grain_controls() -> int:
    with ro_connect(DBDIR / "cc_poc_reference.sqlite") as con:
        correct, naive = con.execute("""
            SELECT 100.0*SUM(answered_within_threshold)/
                   (SUM(offered)-SUM(abandoned_short)),
                   AVG(100.0*answered_within_threshold/(offered-abandoned_short))
            FROM fact_queue_interval
            WHERE queue_id='Q01' AND interval_date='2026-11-26'
        """).fetchone()
        check(math.isclose(correct, 64.3738977072, abs_tol=1e-8),
              "correct daily service level recomputes aggregate numerator/denominator", f"{correct:.8f}%")
        check(math.isclose(naive, 76.0576507924, abs_tol=1e-8),
              "naive mean of interval service-level percentages", f"{naive:.8f}%")

        offered_correct, offered_bad, forecast_correct, forecast_bad = con.execute("""
            SELECT (SELECT SUM(offered) FROM fact_queue_interval), SUM(a.offered),
                   (SELECT SUM(forecast_volume) FROM fact_wfm_interval), SUM(f.forecast_volume)
            FROM fact_queue_interval a JOIN fact_wfm_interval f
              ON a.interval_start=f.interval_start
        """).fetchone()
        check(offered_bad == offered_correct * 6 and forecast_bad == forecast_correct * 6,
              "false interval-only join multiplies both facts 6x",
              f"offered {offered_correct}->{offered_bad}; forecast {forecast_correct}->{forecast_bad}")

        backlog_true, backlog_bad = con.execute("""
            SELECT (SELECT SUM(closing_backlog) FROM fact_email_daily),
                   SUM(e.closing_backlog)
            FROM fact_email_daily e JOIN fact_queue_interval q
              ON e.report_date=q.interval_date
        """).fetchone()
        check(backlog_bad == backlog_true * 288,
              "date-only daily-to-interval join multiplies daily balance 288x",
              f"closing-backlog sum {backlog_true}->{backlog_bad}")

        daily_total, closing = con.execute("""
            SELECT SUM(closing_backlog), MAX(CASE WHEN report_date='2026-11-26' THEN closing_backlog END)
            FROM fact_email_daily WHERE report_date BETWEEN '2026-11-19' AND '2026-11-26'
        """).fetchone()
        check(daily_total == 13702 and closing == 2884,
              "closing backlog is non-additive over dates; report latest point", f"sum={daily_total}, last={closing}")

    wape = (abs(100-80) + abs(900-990)) / (100+900)
    naive_mape = ((abs(100-80)/100) + (abs(900-990)/900)) / 2
    check(math.isclose(wape, .11) and math.isclose(naive_mape, .15),
          "WAPE differs from unweighted interval MAPE", f"WAPE={wape:.0%}, naive MAPE={naive_mape:.0%}")
    return 6


def q26b_in_memory_freshness() -> int:
    uri = f"file:v6fresh-{uuid.uuid4().hex}?mode=memory&cache=shared"
    admin = sqlite3.connect(uri, uri=True, isolation_level=None)
    reader = sqlite3.connect(uri, uri=True, isolation_level=None)
    admin.executescript("""
      CREATE TABLE source_rows(id INTEGER PRIMARY KEY, amount INTEGER NOT NULL, scope TEXT NOT NULL);
      CREATE TABLE source_version(k TEXT PRIMARY KEY, v INTEGER NOT NULL);
      INSERT INTO source_rows VALUES(1, 10, 'voice');
      INSERT INTO source_version VALUES('data', 1), ('acl', 1);
    """)
    reader.execute("PRAGMA query_only=ON")

    def latest(principal_scope):
        version = reader.execute("SELECT v FROM source_version WHERE k='data'").fetchone()[0]
        acl = reader.execute("SELECT v FROM source_version WHERE k='acl'").fetchone()[0]
        rows = reader.execute("SELECT id, amount FROM source_rows WHERE scope=? ORDER BY id", (principal_scope,)).fetchall()
        return {"rows": rows, "source_version": version, "acl_version": acl}

    results = 0
    first = latest("voice")
    cache = ((first["source_version"], first["acl_version"]), first["rows"])
    check(first["rows"] == [(1, 10)] and cache[0] == (1, 1), "Q26b initial live authorized read")
    results += 1

    admin.execute("UPDATE source_rows SET amount=21 WHERE id=1")
    admin.execute("UPDATE source_version SET v=v+1 WHERE k='data'")
    updated = latest("voice")
    check(updated["rows"] == [(1, 21)] and updated["source_version"] != cache[0][0],
          "Q26b committed update visible immediately; stale cache key differs")
    results += 1

    admin.execute("INSERT INTO source_rows VALUES(2, 7, 'voice')")
    admin.execute("UPDATE source_version SET v=v+1 WHERE k='data'")
    inserted = latest("voice")
    check(inserted["rows"] == [(1, 21), (2, 7)], "Q26b committed insert visible immediately")
    results += 1

    admin.execute("DELETE FROM source_rows WHERE id=1")
    admin.execute("UPDATE source_version SET v=v+1 WHERE k='data'")
    deleted = latest("voice")
    check(deleted["rows"] == [(2, 7)], "Q26b committed deletion visible; deleted row is absent")
    results += 1

    admin.execute("UPDATE source_rows SET scope='restricted' WHERE id=2")
    admin.execute("UPDATE source_version SET v=v+1 WHERE k='acl'")
    denied = latest("voice")
    check(denied["rows"] == [] and denied["acl_version"] != inserted["acl_version"],
          "Q26b ACL revocation visible; scope-filtered query denies stale evidence")
    results += 1

    try:
        reader.execute("UPDATE source_rows SET amount=999 WHERE id=2")
    except sqlite3.DatabaseError:
        write_denied = True
    else:
        write_denied = False
    check(write_denied and latest("restricted")["rows"] == [(2, 7)],
          "Q26b connector is read-only while separate admin can update source")
    results += 1

    # Staging is in memory only: a real multi-statement change on the admin connection fails mid-transaction
    # (NOT NULL violation) and is rolled back; the active snapshot and versions seen by the reader must be unchanged.
    # Replaying the same committed source snapshot is idempotent.
    before = latest("restricted")
    active = {row[0]: row[1] for row in before["rows"]}
    admin.execute("BEGIN")
    try:
        admin.execute("INSERT INTO source_rows VALUES(3, 12, 'restricted')")
        admin.execute("UPDATE source_version SET v=v+1 WHERE k='data'")
        admin.execute("INSERT INTO source_rows VALUES(4, NULL, 'restricted')")  # fails: amount NOT NULL
        admin.execute("COMMIT")
        stage_failed = False
    except sqlite3.IntegrityError:
        admin.execute("ROLLBACK")
        stage_failed = True
    after = latest("restricted")
    check(stage_failed and after == before and active == {2: 7},
          "Q26b failed stage (real rolled-back transaction) leaves active snapshot unchanged")
    results += 1
    staged = {row[0]: row[1] for row in latest("restricted")["rows"]}
    staged2 = {row[0]: row[1] for row in latest("restricted")["rows"]}
    check(staged == staged2 == {2: 7}, "Q26b replayed snapshot is idempotent")
    results += 1
    admin.close()
    reader.close()
    return results


def main() -> None:
    print("V6 read-only fixture harness; no product engine is exercised.")
    parity = fixture_parity()
    negative = read_only_negative_controls()
    math_checks = math_and_grain_controls()
    freshness = q26b_in_memory_freshness()
    report = {
        "fixture_query_examples": parity,
        "fixture_query_executions": parity * 2,
        "readonly_source_negative_controls": negative,
        "formula_and_grain_controls": math_checks,
        "q26b_in_memory_contract_checks": freshness,
        "sql_server_fixture": "not run: local service availability not established",
        "product_runtime": "not present in source archive; not tested",
        "network_or_offline_behavior": "not measured",
        "result": "PASS"
    }
    print("SUMMARY " + json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("SUMMARY " + json.dumps({"result": "FAIL", "error": str(exc)}, sort_keys=True))
        raise
