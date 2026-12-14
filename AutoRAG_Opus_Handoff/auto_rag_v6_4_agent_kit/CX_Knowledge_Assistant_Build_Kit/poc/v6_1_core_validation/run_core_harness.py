"""Reproducible, synthetic-only v6.1 core proof. Python standard library only."""
from __future__ import annotations

import json
import platform
import sqlite3
import statistics
import time
from pathlib import Path

N_SALES = 50_000
N_DOCS = 20_000
URI = "file:v61_core_harness?mode=memory&cache=shared"


def connect() -> sqlite3.Connection:
    c = sqlite3.connect(URI, uri=True, isolation_level=None)
    c.row_factory = sqlite3.Row
    return c


def pct(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round((len(ordered) - 1) * p)))]


def main() -> None:
    kit_root = Path(__file__).resolve().parents[2]
    config = json.loads((kit_root / "config" / "v6_1-core-defaults.json").read_text(encoding="utf-8"))
    owner = config["owner_choices"]
    required_owner_ids = [f"Q{i:02d}" for i in range(1, 27)] + ["Q26a", "Q26b"]
    assert all(key in owner for key in required_owner_ids)
    assert owner["Q05"]["default"] == "automatic_intelligent_incremental_per_source"
    assert owner["Q21"]["default"] == "clarify_only_material_ambiguity"
    assert owner["Q26b"]["default"] == "live_authorized_read_only_query_for_latest"
    trace = (kit_root / "docs" / "V6_REQUIREMENTS_TRACEABILITY.md").read_text(encoding="utf-8")
    assert all(key in trace for key in required_owner_ids)
    config_checks = ["CORE-CONFIG-01"]
    db = connect()
    db.executescript("""
        CREATE TABLE source_meta(key TEXT PRIMARY KEY, value INTEGER NOT NULL);
        INSERT INTO source_meta VALUES ('source_version',1),('acl_epoch',1);
        CREATE TABLE sales(id INTEGER PRIMARY KEY, day INTEGER NOT NULL,
          region TEXT NOT NULL, amount INTEGER NOT NULL, status TEXT NOT NULL);
        CREATE TABLE accounts(account_id TEXT PRIMARY KEY, owner_scope TEXT NOT NULL, balance INTEGER NOT NULL);
        INSERT INTO accounts VALUES('ACC-00017','east',4200),('ACC-00018','west',9900);
        CREATE TABLE account_acl(principal TEXT NOT NULL, account_id TEXT NOT NULL, allowed INTEGER NOT NULL,
          PRIMARY KEY(principal,account_id));
        INSERT INTO account_acl VALUES('east-analyst','ACC-00017',1);
        CREATE TABLE notes(note_id TEXT PRIMARY KEY, scope TEXT NOT NULL, body TEXT NOT NULL);
    """)
    rows = []
    expected_east = 0
    for i in range(1, N_SALES + 1):
        day = i % 30 + 1
        region = "east" if i % 2 == 0 else "west"
        amount = 100 + i % 23
        status = "cancelled" if i % 13 == 0 else "booked"
        rows.append((i, day, region, amount, status))
        if region == "east" and status == "booked" and day == 29:
            expected_east += amount
    db.executemany("INSERT INTO sales VALUES(?,?,?,?,?)", rows)
    t_index0 = time.perf_counter_ns()
    db.execute("CREATE INDEX idx_sales_metric ON sales(region,status,day)")
    index_build_ms = (time.perf_counter_ns() - t_index0) / 1_000_000

    scopes = ("east", "west", "finance", "public")
    for scope in scopes:
        db.execute(f"CREATE VIRTUAL TABLE fts_{scope} USING fts5(note_id UNINDEXED, body, tokenize='unicode61')")
        batch = []
        for j in range(N_DOCS // len(scopes)):
            # Each scope's own index contains only its synthetic partition.
            words = "billing policy refund backlog" if j % 5 == 0 else "schedule delivery general operations"
            doc_id = f"{scope}-{j:05d}"
            body = f"{words} scope={scope} synthetic record={j}"
            batch.append((doc_id, body))
            db.execute("INSERT INTO notes(note_id,scope,body) VALUES(?,?,?)", (doc_id, scope, body))
        db.executemany(f"INSERT INTO fts_{scope}(note_id,body) VALUES(?,?)", batch)
    assert db.execute("SELECT sqlite_version()").fetchone()[0]

    checks: list[str] = config_checks
    # CORE-METRIC-01: deterministic, bounded, no LLM involved; independent expected value computed from generator.
    sql_metric = "SELECT COALESCE(SUM(amount),0) FROM sales WHERE region=? AND status=? AND day=?"
    q0 = db.execute(sql_metric, ("east", "booked", 29)).fetchone()[0]
    assert q0 == expected_east and q0 > 0
    checks.append("CORE-METRIC-01")

    # CORE-LEX-01: exact identifiers remain exact; lexical retrieval uses SQLite FTS5.
    exact = db.execute("SELECT balance FROM accounts WHERE account_id=?", ("ACC-00017",)).fetchone()[0]
    assert exact == 4200
    fts_hits = db.execute("SELECT note_id FROM fts_east WHERE fts_east MATCH ? ORDER BY bm25(fts_east),note_id LIMIT 8", ("refund",)).fetchall()
    assert len(fts_hits) == 8 and all(x["note_id"].startswith("east-") for x in fts_hits)
    scan_hits = db.execute("SELECT note_id FROM notes NOT INDEXED WHERE scope=? AND body LIKE ? ORDER BY note_id LIMIT 8", ("east", "% refund %")).fetchall()
    assert [x["note_id"] for x in fts_hits] == [x["note_id"] for x in scan_hits]
    checks.append("CORE-LEX-01")

    # CORE-ACL-01: router resolves only an allowlisted scope-specific FTS table before MATCH/ranking.
    def permitted_search(principal_scope: str, requested_scope: str, term: str):
        if principal_scope != requested_scope:
            return []
        table = {"east": "fts_east", "west": "fts_west", "finance": "fts_finance", "public": "fts_public"}.get(principal_scope)
        if table is None:
            return []
        return db.execute(f"SELECT note_id FROM {table} WHERE {table} MATCH ? ORDER BY bm25({table}) LIMIT 8", (term,)).fetchall()
    allowed = permitted_search("east", "east", "billing")
    denied = permitted_search("east", "west", "billing")
    assert len(allowed) == 8 and not denied
    checks.append("CORE-ACL-01")

    # CORE-FRESH-01: independent writer changes committed value, deletes, and revokes access.
    # The cache is keyed to source/ACL version, but latest is still read live.
    # The cache below is a harness-local REFERENCE model of the keying rule (no product cache exists yet):
    # the key is rebuilt from the live source_version/acl_epoch on every lookup, and stale-epoch entries are evicted.
    cache: dict[tuple, int] = {}
    def current_epochs():
        return (int(db.execute("SELECT value FROM source_meta WHERE key='source_version'").fetchone()[0]),
                int(db.execute("SELECT value FROM source_meta WHERE key='acl_epoch'").fetchone()[0]))
    def cache_lookup(principal: str, account_id: str):
        sv, ae = current_epochs()
        for k in [k for k in cache if k[1] != sv or k[2] != ae]:
            del cache[k]  # invalidate entries written under an older watermark / ACL epoch
        return cache.get((principal, sv, ae, account_id))
    reader_principal = "east-analyst"
    source_version = int(db.execute("SELECT value FROM source_meta WHERE key='source_version'").fetchone()[0])
    acl_epoch = int(db.execute("SELECT value FROM source_meta WHERE key='acl_epoch'").fetchone()[0])
    cache[(reader_principal, source_version, acl_epoch, "ACC-00017")] = exact
    assert cache_lookup(reader_principal, "ACC-00017") == exact  # hit while epochs unchanged
    old_key = (reader_principal, source_version, acl_epoch, "ACC-00017")
    def authorized_live_read(principal: str, account_id: str):
        grant = db.execute("SELECT allowed FROM account_acl WHERE principal=? AND account_id=?", (principal, account_id)).fetchone()
        if grant is None or grant[0] != 1:
            return None
        return db.execute("SELECT balance FROM accounts WHERE account_id=?", (account_id,)).fetchone()
    assert authorized_live_read(reader_principal, "ACC-00017")[0] == 4200
    writer = connect()
    writer.execute("UPDATE accounts SET balance=5100 WHERE account_id='ACC-00017'")
    writer.execute("DELETE FROM accounts WHERE account_id='ACC-00018'")
    writer.execute("UPDATE source_meta SET value=value+1 WHERE key='source_version'")
    assert authorized_live_read(reader_principal, "ACC-00017")[0] == 5100
    writer.execute("UPDATE account_acl SET allowed=0 WHERE principal='east-analyst' AND account_id='ACC-00017'")
    writer.execute("UPDATE source_meta SET value=value+1 WHERE key='acl_epoch'")
    new_src = int(db.execute("SELECT value FROM source_meta WHERE key='source_version'").fetchone()[0])
    new_acl = int(db.execute("SELECT value FROM source_meta WHERE key='acl_epoch'").fetchone()[0])
    assert (new_src, new_acl) != (source_version, acl_epoch)
    assert cache_lookup(reader_principal, "ACC-00017") is None  # old entry is NOT served after watermark/ACL epoch bump
    assert old_key not in cache and not cache  # and the stale entry was invalidated
    live_balance = db.execute("SELECT balance FROM accounts WHERE account_id=?", ("ACC-00017",)).fetchone()[0]
    deleted = db.execute("SELECT 1 FROM accounts WHERE account_id=?", ("ACC-00018",)).fetchone()
    assert live_balance == 5100 and deleted is None
    # Revoke the analyst at this ACL epoch: latest access fails closed before data retrieval.
    live_after_revoke = authorized_live_read(reader_principal, "ACC-00017")
    assert live_after_revoke is None
    checks.append("CORE-FRESH-01")

    # Query-plan negative/positive: a selective metric query uses the named index.
    plan_indexed = " ".join(str(tuple(r)) for r in db.execute("EXPLAIN QUERY PLAN " + sql_metric, ("east", "booked", 29)))
    sql_scan = "SELECT COALESCE(SUM(amount),0) FROM sales NOT INDEXED WHERE region=? AND status=? AND day=?"
    plan_scan = " ".join(str(tuple(r)) for r in db.execute("EXPLAIN QUERY PLAN " + sql_scan, ("east", "booked", 29)))
    plan_text_fts = " ".join(str(tuple(r)) for r in db.execute("EXPLAIN QUERY PLAN SELECT note_id FROM fts_east WHERE fts_east MATCH ? ORDER BY bm25(fts_east),note_id LIMIT 8", ("refund",)))
    plan_text_scan = " ".join(str(tuple(r)) for r in db.execute("EXPLAIN QUERY PLAN SELECT note_id FROM notes NOT INDEXED WHERE scope=? AND body LIKE ? ORDER BY note_id LIMIT 8", ("east", "% refund %")))
    assert "idx_sales_metric" in plan_indexed, plan_indexed
    assert "SCAN sales" in plan_scan, plan_scan
    assert "VIRTUAL TABLE INDEX" in plan_text_fts, plan_text_fts
    assert "SCAN notes" in plan_text_scan, plan_text_scan
    assert db.execute(sql_scan, ("east", "booked", 29)).fetchone()[0] == q0

    # Small reproducible timing sample (not a product or production performance claim).
    timings = {"metric_indexed_ms": [], "metric_full_scan_ms": [], "fts5_ms": [], "text_full_scan_ms": [], "exact_id_ms": []}
    operations = {
        "metric_indexed_ms": lambda: db.execute(sql_metric, ("east", "booked", 29)).fetchone()[0],
        "metric_full_scan_ms": lambda: db.execute(sql_scan, ("east", "booked", 29)).fetchone()[0],
        "fts5_ms": lambda: db.execute("SELECT note_id FROM fts_east WHERE fts_east MATCH ? ORDER BY bm25(fts_east),note_id LIMIT 8", ("refund",)).fetchall(),
        "text_full_scan_ms": lambda: db.execute("SELECT note_id FROM notes NOT INDEXED WHERE scope=? AND body LIKE ? ORDER BY note_id LIMIT 8", ("east", "% refund %")).fetchall(),
        "exact_id_ms": lambda: db.execute("SELECT balance FROM accounts WHERE account_id=?", ("ACC-00017",)).fetchone(),
    }
    indexed_results, scan_results = [], []
    fts_results, text_results = [], []
    for _ in range(80):
        for key in ("metric_indexed_ms", "metric_full_scan_ms", "fts5_ms", "text_full_scan_ms", "exact_id_ms"):
            op = operations[key]
            t0 = time.perf_counter_ns()
            value = op()
            timings[key].append((time.perf_counter_ns() - t0) / 1_000_000)
            if key == "metric_indexed_ms": indexed_results.append(value)
            elif key == "metric_full_scan_ms": scan_results.append(value)
            elif key == "fts5_ms": fts_results.append(tuple(x["note_id"] for x in value))
            elif key == "text_full_scan_ms": text_results.append(tuple(x["note_id"] for x in value))
    assert indexed_results == scan_results
    assert fts_results == text_results
    perf = {k: {"p50_ms": round(pct(v, .50), 4), "p95_ms": round(pct(v, .95), 4), "n": len(v)} for k, v in timings.items()}
    speed_comparison = {
        "indexed_vs_scan_p50_speedup": round(perf["metric_full_scan_ms"]["p50_ms"] / perf["metric_indexed_ms"]["p50_ms"], 3),
        "indexed_vs_scan_p95_speedup": round(perf["metric_full_scan_ms"]["p95_ms"] / perf["metric_indexed_ms"]["p95_ms"], 3),
        "fts_vs_same_result_scan_p50_speedup": round(perf["text_full_scan_ms"]["p50_ms"] / perf["fts5_ms"]["p50_ms"], 3),
        "fts_vs_same_result_scan_p95_speedup": round(perf["text_full_scan_ms"]["p95_ms"] / perf["fts5_ms"]["p95_ms"], 3)
    }
    checks.append("CORE-PERF-01")
    result = {
        "status": "PASS",
        "scope": "synthetic in-memory SQLite only; no network/model/LanceDB/SQL Server",
        "python": platform.python_version(),
        "platform": platform.platform(),
        "sqlite": sqlite3.sqlite_version,
        "sqlite_fts5": True,
        "synthetic_sales_rows": N_SALES,
        "synthetic_text_rows": N_DOCS,
        "metric_expected_and_actual": q0,
        "metric_indexed_vs_full_scan_equal": indexed_results == scan_results,
        "text_fts_vs_filtered_full_scan_equal": fts_results == text_results,
        "exact_account_balance": exact,
        "updated_live_balance": live_balance,
        "deleted_account_absent": deleted is None,
        "acl_revoke_denies": live_after_revoke is None,
        "index_build_ms": round(index_build_ms, 4),
        "indexed_query_plan": plan_indexed,
        "forced_full_scan_plan": plan_scan,
        "fts5_query_plan": plan_text_fts,
        "text_full_scan_plan": plan_text_scan,
        "checks": checks,
        "timings": perf,
        "paired_comparison_ratios": speed_comparison,
        "index_build_cost_ms": round(index_build_ms, 4),
        "timing_warning": "local synthetic SQLite comparator only; not model or production latency"
    }
    out = Path(__file__).with_name("results.json")
    out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    writer.close()
    db.close()


if __name__ == "__main__":
    main()
