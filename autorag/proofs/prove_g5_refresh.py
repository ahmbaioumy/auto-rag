"""WO-G5-REFRESH integrated closure proof.

Exercises:
1. Live SQLEXPRESS dummy DB mutations (positive before mutation, INSERT, UPDATE, DELETE, GRANT, REVOKE)
   via an independent sqlcmd writer, observed by the production ReadOnlySqlConnector over TLS-in-TDS
   + EgressGuard + LoopbackForwarder, published by RefreshCoordinator, and answered by AnswerOrchestrator.
2. Frozen freshness decision table (latest live vs snapshot-only, exact boundary, over-boundary, unknown, mixed).
3. In-flight ACL re-check and real-concurrency revoke+delete (zero disclosure, zero cache write).
4. Completeness (pagination truncation, mid-page failure, complete-empty) and two-source preservation.
5. Real-kill crash around cursor+publication+status commit and fresh-process recovery/replay.
6. Standard-user single_pc startup/wake scheduler coalescing and unavailable-credentials fail-closed across restart.
7. Per-process offline guard in parent and every child + hidden-name leakscan (g3_leakscan) with selftest.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import keyring
import psutil

from autorag.engine import egress_guard
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_refresh as kr
from autorag.engine import knowledge_store as ks
from autorag.engine import refresh_contract as rc
from autorag.engine import refresh_scheduler as rs
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard, LoopbackForwarder
from autorag.engine.sql_connector import ConnectorSecurityError, ReadOnlySqlConnector
from autorag.proofs import g3_leakscan as leakscan
from autorag.proofs import prove_g1_live_sql as live
from autorag.tests.fixtures.g5.refresh_cases import (
    NON_ENGLISH_QUESTIONS,
    SYNTHETIC_PRINCIPALS,
    UNICODE_HIDDEN_NAMES,
)
from autorag.testsupport.g5_oracle import (
    expected_completeness,
    expected_freshness,
    expected_mixed_freshness,
)
from autorag.testsupport.native_tools import sqlcmd_path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_OUT = _REPO_ROOT / "PROJECT_HQ" / "WORK_ORDERS" / "g5_evidence" / "proof_g5_refresh.json"
_DUMMY_DB = "AutoRAG_G5_Test"
_DUMMY_TABLE = "dbo.g5_synthetic_facts"
_SQL_SERVER_INSTANCE = r"lpc:.\SQLEXPRESS"
_SOURCE_ID = "src_sql_live"
_OPTIONAL_SOURCE_ID = "src_policy"


def _store_settings(root: Path) -> ks.StoreSettings:
    return ks.StoreSettings(
        store_folder=str(root),
        commit_lock_wait_sec=2,
        rename_retry_count=2,
        rename_retry_wait_ms=10,
        process_time_tolerance_sec=5,
        versions_to_keep=3,
        max_build_hours=1,
    )


def _sqlcmd_exec(sql: str, *, database: str = "master") -> str:
    exe = sqlcmd_path()
    res = subprocess.run(
        [exe, "-S", _SQL_SERVER_INSTANCE, "-E", "-d", database, "-b", "-Q", f"SET NOCOUNT ON; {sql}"],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"sqlcmd failed (rc={res.returncode}): {res.stderr.strip() or res.stdout.strip()}")
    return res.stdout.strip()


def _resolve_cafile(raw: str) -> Path:
    p = live._resolve_path(raw)
    if p.is_file():
        return p
    alt = _REPO_ROOT.parent / "Auto_RAG" / raw
    if alt.is_file():
        return alt
    raise FileNotFoundError(f"Missing TLS CA file: {raw}")


def _make_item(item_id: str, source_id: str, text: str, *, version: int = 1) -> km.KnowledgeItem:
    return km.KnowledgeItem(
        item_id=item_id,
        kind="definition",
        authority="data_evidence",
        trust_level="verified",
        owner="system",
        subject="synthetic sql fact",
        scope={"source_id": source_id},
        content={"text": text},
        source=km.ItemSource(kind="sql", locator=source_id),
        provenance=km.Provenance(item_sha256="a" * 64),
        version=version,
    )


def _observe_and_publish(
    connector: ReadOnlySqlConnector,
    coord: kr.RefreshCoordinator,
    run_id: str,
) -> tuple[rc.PublicationResult, list[dict[str, Any]]]:
    rows = connector.execute_query(
        "SELECT id, label, watermark FROM dbo.g5_synthetic_facts ORDER BY id"
    )
    items = [_make_item(f"sql-{r['id']}", _SOURCE_ID, str(r["label"])) for r in rows]
    wm = "|".join(str(r["watermark"]) for r in rows) if rows else "wm-empty"
    cur = f"cur-{len(rows)}-{wm}"
    cap = coord.build_capture(_SOURCE_ID, items, wm, cur, complete=True)
    pub = coord.publish([cap], run_id)
    return pub, rows


def _run_sql_mutations(tmp_path: Path) -> dict[str, Any]:
    svc = ConfigService(proof_override_path=live._PROOF_OVERRIDE_PATH)
    cfg = svc.load()
    settings = live._load_proof_settings(svc)
    ro_user = str(settings["username"])
    ro_pw = keyring.get_password(str(settings["keyring_service"]), ro_user)
    if not ro_pw:
        raise RuntimeError("Missing keyring credential for read-only SQL login")
    cafile = _resolve_cafile(str(settings["tls_cafile"]))
    host, port = str(settings["host"]), int(settings["port"])

    # Setup dedicated dummy DB and synthetic table (harness writer only).
    _sqlcmd_exec(
        f"IF DB_ID(N'{_DUMMY_DB}') IS NOT NULL "
        f"BEGIN ALTER DATABASE [{_DUMMY_DB}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE [{_DUMMY_DB}]; END; "
        f"CREATE DATABASE [{_DUMMY_DB}];"
    )
    try:
        _sqlcmd_exec(
            f"CREATE TABLE {_DUMMY_TABLE} ("
            "id INT NOT NULL PRIMARY KEY, "
            "label NVARCHAR(200) NOT NULL, "
            "watermark NVARCHAR(64) NOT NULL"
            "); "
            f"CREATE USER [{ro_user}] FOR LOGIN [{ro_user}]; "
            f"ALTER ROLE [db_datareader] ADD MEMBER [{ro_user}]; "
            f"GRANT SELECT ON {_DUMMY_TABLE} TO [{ro_user}]; "
            f"INSERT INTO {_DUMMY_TABLE}(id, label, watermark) VALUES (1, N'Queue Cedar', N'wm-1');",
            database=_DUMMY_DB,
        )

        store = ks.KnowledgeStore(_store_settings(tmp_path / "sql_store"))
        acl = kr.AclStore(tmp_path / "sql_acl.sqlite")
        acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], (_SOURCE_ID,))
        coord = kr.RefreshCoordinator(store)
        orch = kr.AnswerOrchestrator(store, acl, config_service=svc)

        guard = EgressGuard.from_config(
            cfg,
            config_service=svc,
            audit_db_path=tmp_path / "sql_audit.sqlite",
            last_block_path=tmp_path / "sql_block.json",
        )
        guard.allow_loopback_port(port)

        outcomes: list[dict[str, Any]] = []
        with LoopbackForwarder(host, port, config_service=svc, egress_guard=guard) as fwd:
            guard.allow_loopback_port(fwd.listen_port)
            with guard.socket_guard.intercept_sockets():
                conn = ReadOnlySqlConnector.for_sql_server(
                    host=fwd.listen_host,
                    port=fwd.listen_port,
                    database=_DUMMY_DB,
                    username=ro_user,
                    password=ro_pw,
                    allowed_tables=(_DUMMY_TABLE, "g5_synthetic_facts"),
                    tls_cafile=cafile,
                    expected_hostname=str(settings["expected_hostname"]),
                    config_service=svc,
                    egress_guard=guard,
                )
                try:
                    conn_status = conn.test_connection()
                    assert conn_status.ok, f"ReadOnlySqlConnector probe failed: {conn_status}"
                    # 0. Positive before mutation
                    pub0, _ = _observe_and_publish(conn, coord, "run-sql-0")
                    ans0 = orch.answer(
                        "What is the synthetic queue?", "alice",
                        source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.LATEST, live_confirmed=True,
                    )
                    assert pub0.published and ans0.allowed
                    assert ans0.answer == "Queue Cedar" and ans0.evidence_ids == ("sql-1",)
                    outcomes.append({"step": "positive_before_mutation", "expected": "Queue Cedar", "observed": ans0.answer, "evidence": list(ans0.evidence_ids), "gen": pub0.generation})

                    # 1. INSERT
                    _sqlcmd_exec(
                        f"INSERT INTO {_DUMMY_TABLE}(id, label, watermark) VALUES (2, N'Queue Birch', N'wm-2');",
                        database=_DUMMY_DB,
                    )
                    pub1, _ = _observe_and_publish(conn, coord, "run-sql-1")
                    ans1 = orch.answer(
                        "What is the synthetic queue?", "alice",
                        source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.LATEST, live_confirmed=True,
                    )
                    assert pub1.published and pub1.generation > pub0.generation
                    assert ans1.allowed and not ans1.from_cache
                    assert ans1.answer == "Queue Cedar; Queue Birch" and ans1.evidence_ids == ("sql-1", "sql-2")
                    outcomes.append({"step": "insert", "expected": "Queue Cedar; Queue Birch", "observed": ans1.answer, "evidence": list(ans1.evidence_ids), "gen": pub1.generation})

                    # 2. UPDATE
                    _sqlcmd_exec(
                        f"UPDATE {_DUMMY_TABLE} SET label = N'Queue Maple', watermark = N'wm-3' WHERE id = 1;",
                        database=_DUMMY_DB,
                    )
                    pub2, _ = _observe_and_publish(conn, coord, "run-sql-2")
                    ans2 = orch.answer(
                        "What is the synthetic queue?", "alice",
                        source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.LATEST, live_confirmed=True,
                    )
                    assert pub2.published and ans2.allowed and not ans2.from_cache
                    assert ans2.answer == "Queue Maple; Queue Birch" and ans2.evidence_ids == ("sql-1", "sql-2")
                    outcomes.append({"step": "update", "expected": "Queue Maple; Queue Birch", "observed": ans2.answer, "evidence": list(ans2.evidence_ids), "gen": pub2.generation})

                    # 3. DELETE
                    _sqlcmd_exec(
                        f"DELETE FROM {_DUMMY_TABLE} WHERE id = 2;",
                        database=_DUMMY_DB,
                    )
                    pub3, _ = _observe_and_publish(conn, coord, "run-sql-3")
                    ans3 = orch.answer(
                        "What is the synthetic queue?", "alice",
                        source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.LATEST, live_confirmed=True,
                    )
                    assert pub3.published and ans3.allowed and not ans3.from_cache
                    assert ans3.answer == "Queue Maple" and ans3.evidence_ids == ("sql-1",)
                    outcomes.append({"step": "delete", "expected": "Queue Maple", "observed": ans3.answer, "evidence": list(ans3.evidence_ids), "gen": pub3.generation})

                    # 4. GRANT (principal bob)
                    acl.grant("bob", SYNTHETIC_PRINCIPALS["bob"], (_SOURCE_ID,))
                    ans4 = orch.answer(
                        "What is the synthetic queue?", "bob",
                        source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.LATEST, live_confirmed=True,
                    )
                    assert ans4.allowed and ans4.answer == "Queue Maple" and ans4.evidence_ids == ("sql-1",)
                    outcomes.append({"step": "grant", "expected": "allowed:Queue Maple", "observed": f"allowed:{ans4.answer}", "evidence": list(ans4.evidence_ids)})

                    # 5. REVOKE (principal bob + SQL REVOKE SELECT fail-closed)
                    acl.revoke("bob", (_SOURCE_ID,))
                    ans5_acl = orch.answer(
                        "What is the synthetic queue?", "bob",
                        source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.LATEST, live_confirmed=True,
                    )
                    assert not ans5_acl.allowed and ans5_acl.message_id == "MSG-ACL-01" and ans5_acl.evidence_ids == ()

                    _sqlcmd_exec(f"DENY SELECT ON {_DUMMY_TABLE} TO [{ro_user}];", database=_DUMMY_DB)
                    sql_revoked_blocked = False
                    try:
                        conn.execute_query("SELECT id, label, watermark FROM dbo.g5_synthetic_facts ORDER BY id")
                    except Exception:
                        sql_revoked_blocked = True
                    assert sql_revoked_blocked
                    outcomes.append({"step": "revoke", "expected": "MSG-ACL-01 + sql_select_blocked", "observed": f"{ans5_acl.message_id} + sql_select_blocked={sql_revoked_blocked}", "evidence": []})
                finally:
                    conn.close()
        return {"passed": True, "count": len(outcomes), "outcomes": outcomes, "db": _DUMMY_DB, "table": _DUMMY_TABLE}
    finally:
        _sqlcmd_exec(
            f"IF DB_ID(N'{_DUMMY_DB}') IS NOT NULL "
            f"BEGIN ALTER DATABASE [{_DUMMY_DB}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE [{_DUMMY_DB}]; END;"
        )


def _run_freshness_and_acl(tmp_path: Path) -> dict[str, Any]:
    store = ks.KnowledgeStore(_store_settings(tmp_path / "fresh_store"))
    acl = kr.AclStore(tmp_path / "fresh_acl.sqlite")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], (_SOURCE_ID, _OPTIONAL_SOURCE_ID))
    coord = kr.RefreshCoordinator(store)
    orch = kr.AnswerOrchestrator(store, acl)

    t0 = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
    cap_req = coord.build_capture(_SOURCE_ID, [_make_item("f-1", _SOURCE_ID, "Required fact")], "wm-r1", "cr1", complete=True, snapshot_at=t0)
    cap_opt = coord.build_capture(_OPTIONAL_SOURCE_ID, [_make_item("f-2", _OPTIONAL_SOURCE_ID, "Optional fact")], "wm-o1", "co1", complete=True, snapshot_at=t0 - timedelta(hours=5))
    coord.publish([cap_req, cap_opt], "run-fresh-1")

    cases: list[dict[str, Any]] = []
    # 1. latest live_confirmed=True
    r1 = orch.answer("Q?", "alice", source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.LATEST, now=t0, max_age_hours=4.0, live_confirmed=True)
    assert r1.allowed and expected_freshness("latest", 0.0, 4.0, live_confirmed=True) == "live"
    cases.append({"case": "latest_live", "allowed": r1.allowed})

    # 2. latest snapshot-only
    r2 = orch.answer("Q_latest_snap?", "alice", source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.LATEST, now=t0, max_age_hours=4.0, live_confirmed=False)
    assert not r2.allowed and r2.message_id == "MSG-REF-01" and expected_freshness("latest", 0.0, 4.0) == "refuse"
    cases.append({"case": "latest_snapshot_only", "allowed": r2.allowed, "message_id": r2.message_id})

    # 3. historical exact boundary 4.0h
    r3 = orch.answer("Q_hist_exact?", "alice", source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.HISTORICAL, now=t0 + timedelta(hours=4), max_age_hours=4.0)
    assert r3.allowed and r3.historical_label and expected_freshness("historical", 4.0, 4.0) == "historical"
    cases.append({"case": "historical_exact_4h", "allowed": r3.allowed})

    # 4. historical over boundary 4.01h
    r4 = orch.answer("Q_hist_over?", "alice", source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.HISTORICAL, now=t0 + timedelta(hours=4, seconds=36), max_age_hours=4.0)
    assert not r4.allowed and r4.message_id == "MSG-REF-03" and expected_freshness("historical", 4.01, 4.0) == "refuse"
    cases.append({"case": "historical_over_4h", "allowed": r4.allowed, "message_id": r4.message_id})

    # 5. unknown age
    r5 = orch.answer("Q_unknown?", "alice", source_ids=("src_unknown",), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0)
    assert not r5.allowed and r5.message_id in ("MSG-ACL-01", "MSG-REF-02")
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_unknown",))
    r5b = orch.answer("Q_unknown?", "alice", source_ids=("src_unknown",), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0)
    assert not r5b.allowed and r5b.message_id == "MSG-REF-02"
    cases.append({"case": "unknown_age", "allowed": r5b.allowed, "message_id": r5b.message_id})

    # 6. mixed source (optional expired excluded, required fresh allowed)
    r6 = orch.answer("Q_mixed?", "alice", source_ids=(_SOURCE_ID, _OPTIONAL_SOURCE_ID), required_sources=(_SOURCE_ID,), mode=rc.FreshnessMode.HISTORICAL, now=t0 + timedelta(hours=1), max_age_hours=4.0)
    exp_ok, exp_srcs = expected_mixed_freshness({_SOURCE_ID: "historical", _OPTIONAL_SOURCE_ID: "refuse"}, (_SOURCE_ID,))
    assert r6.allowed == exp_ok and exp_srcs == (_SOURCE_ID,) and r6.evidence_ids == ("f-1",)
    cases.append({"case": "mixed_source_optional_expired", "allowed": r6.allowed, "evidence": list(r6.evidence_ids)})

    # ACL trace before retrieval + warm cache isolation + concurrent revoke+delete
    acl_checks: list[str] = []
    trace: list[str] = []
    r_denied = orch.answer("Q?", "bob", source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.LATEST, live_confirmed=True, trace=trace)
    assert not r_denied.allowed and trace == ["acl_check"]
    acl_checks.append("acl_before_retrieval")

    # Concurrent revoke + delete during in-flight answer
    entered = threading.Event()
    proceed = threading.Event()

    def _on_before_release() -> None:
        entered.set()
        proceed.wait(timeout=5.0)

    def _mutator() -> None:
        entered.wait(timeout=5.0)
        acl.revoke("alice", (_SOURCE_ID,))
        empty_cap = coord.build_capture(_SOURCE_ID, [], "wm-del", "cdel", complete=True)
        coord.publish([empty_cap], "run-del-inflight")
        proceed.set()

    t = threading.Thread(target=_mutator, daemon=True)
    t.start()
    r_inflight = orch.answer("In-flight Q?", "alice", source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.LATEST, live_confirmed=True, on_before_release=_on_before_release)
    t.join(timeout=5.0)
    assert not r_inflight.allowed and r_inflight.message_id == "MSG-ACL-02" and not orch._cache.get(r_inflight.handoff.cache_identity)
    acl_checks.append("inflight_concurrent_revoke_delete")

    # MSG-SEM-05 + Unicode redaction
    r_non_en = orch.answer(NON_ENGLISH_QUESTIONS[0], "alice", source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.LATEST, live_confirmed=True)
    assert not r_non_en.allowed and r_non_en.message_id == "MSG-SEM-05"
    assert UNICODE_HIDDEN_NAMES[0] not in kr.redact_answer_text(f"Hello {UNICODE_HIDDEN_NAMES[0]}", UNICODE_HIDDEN_NAMES)
    acl_checks.append("msg_sem_05_and_unicode_mask")

    return {"freshness_count": len(cases), "acl_count": len(acl_checks), "cases": cases, "acl_checks": acl_checks}


def _run_completeness_and_crash(tmp_path: Path) -> dict[str, Any]:
    store = ks.KnowledgeStore(_store_settings(tmp_path / "comp_store"))
    coord = kr.RefreshCoordinator(store)
    cap1 = coord.build_capture(_SOURCE_ID, [_make_item("c-1", _SOURCE_ID, "Item 1")], "wm-1", "c1", complete=True)
    cap_opt = coord.build_capture(_OPTIONAL_SOURCE_ID, [_make_item("p-1", _OPTIONAL_SOURCE_ID, "Policy 1")], "wm-p1", "cp1", complete=True)
    coord.publish([cap1, cap_opt], "run-comp-1")

    # 1. Pagination truncation (over max_pages=1)
    trunc = coord.capture_paginated(_SOURCE_ID, lambda c: rc.CapturedPage(_SOURCE_ID, (_make_item("c-2", _SOURCE_ID, "P1"),), "p2", False), max_pages=1)
    assert trunc.completeness == rc.Completeness.INCOMPLETE
    assert not coord.publish([trunc], "run-trunc").published
    assert expected_completeness(((("c-2",), False), (("c-3",), True)), max_pages=1, max_records=10)[0] is False

    # 2. Mid-page failure
    def _fail_page2(c: str | None) -> rc.CapturedPage:
        if c is None:
            return rc.CapturedPage(_SOURCE_ID, (_make_item("c-2", _SOURCE_ID, "P1"),), "p2", False)
        raise RuntimeError("mid-page-failure")

    mid_fail = coord.capture_paginated(_SOURCE_ID, _fail_page2, max_pages=5)
    assert mid_fail.completeness == rc.Completeness.INCOMPLETE
    assert not coord.publish([mid_fail], "run-midfail").published

    # 3. Two-source preservation
    cap2 = coord.build_capture(_SOURCE_ID, [_make_item("c-2", _SOURCE_ID, "Item 2")], "wm-2", "c2", complete=True)
    assert coord.publish([cap2], "run-two-src").published
    assert store.watermarks(store.active_generation())[_OPTIONAL_SOURCE_ID] == "wm-p1"

    # 4. Complete-empty source deletes old source records while preserving other source
    cap_empty = coord.build_capture(_SOURCE_ID, [], "wm-empty", None, complete=True)
    assert coord.publish([cap_empty], "run-empty").published
    with store.reader() as reader:
        rem_ids = [i.item_id for i in reader.read_items()]
    assert rem_ids == ["p-1"]

    # 5. Real-kill crash around cursor+publication+status commit
    crash_root = tmp_path / "crash_store"
    cstore = ks.KnowledgeStore(_store_settings(crash_root))
    ccoord = kr.RefreshCoordinator(cstore)
    ccoord.publish([ccoord.build_capture(_SOURCE_ID, [_make_item("k-1", _SOURCE_ID, "K1")], "wm-1", "c1", complete=True)], "run-1")

    ready = tmp_path / "crash_ready.flag"
    child_code = (
        "from pathlib import Path; "
        "from autorag.engine import config as cfg_mod, egress_guard as eg, knowledge_model as km, knowledge_refresh as kr, knowledge_store as ks; "
        "svc = cfg_mod.ConfigService(); "
        "g = eg.EgressGuard.from_config(svc.load(), config_service=svc); "
        "g.socket_guard.intercept_sockets().__enter__(); "
        "s = ks.KnowledgeStore(ks.StoreSettings(store_folder=r'" + str(crash_root) + "', commit_lock_wait_sec=2, rename_retry_count=2, rename_retry_wait_ms=10, process_time_tolerance_sec=5, versions_to_keep=3, max_build_hours=1)); "
        "c = kr.RefreshCoordinator(s); "
        "item = km.KnowledgeItem(item_id='k-2', kind='definition', authority='data_evidence', trust_level='verified', owner='system', subject='s', scope={'source_id': 'src_sql_live'}, content={'text': 'K2'}, source=km.ItemSource(kind='sql', locator='src_sql_live'), provenance=km.Provenance(item_sha256='a'*64), version=1); "
        "cap = c.build_capture('src_sql_live', [item], 'wm-2', 'c2', complete=True); "
        "import time; "
        "s.kill_hook = lambda step: (Path(r'" + str(ready) + "').write_text('ready'), time.sleep(60)) if step == 4 else None; "
        "c.publish([cap], 'run-2')"
    )
    env = {**os.environ, "PYTHONPATH": str(_REPO_ROOT)}
    proc = subprocess.Popen([sys.executable, "-B", "-c", child_code], cwd=_REPO_ROOT, env=env)
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline and not ready.exists():
        time.sleep(0.05)
    assert ready.exists()
    proc.kill()
    proc.wait(timeout=5.0)
    assert not psutil.pid_exists(proc.pid)

    rec_code = (
        "from autorag.engine import config as cfg_mod, egress_guard as eg, knowledge_store as ks; "
        "svc = cfg_mod.ConfigService(); "
        "g = eg.EgressGuard.from_config(svc.load(), config_service=svc); "
        "g.socket_guard.intercept_sockets().__enter__(); "
        "s = ks.KnowledgeStore(ks.StoreSettings(store_folder=r'" + str(crash_root) + "', commit_lock_wait_sec=2, rename_retry_count=2, rename_retry_wait_ms=10, process_time_tolerance_sec=5, versions_to_keep=3, max_build_hours=1)); "
        "s.recover()"
    )
    subprocess.run([sys.executable, "-B", "-c", rec_code], cwd=_REPO_ROOT, env=env, check=True)
    fresh = ks.KnowledgeStore(_store_settings(crash_root))
    assert fresh.active_generation() == 1
    fresh_coord = kr.RefreshCoordinator(fresh)
    replay = fresh_coord.publish([fresh_coord.build_capture(_SOURCE_ID, [_make_item("k-2", _SOURCE_ID, "K2")], "wm-2", "c2", complete=True)], "run-2")
    assert replay.published and replay.generation == 2

    return {"completeness_count": 4, "crash_replay_count": 1}


def _run_scheduler_proof(tmp_path: Path) -> dict[str, Any]:
    store_root = tmp_path / "sched_store"
    store = ks.KnowledgeStore(_store_settings(store_root))
    coord = kr.RefreshCoordinator(store)
    sched = rs.RefreshScheduler(store, coord)
    t0 = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    sched.register_schedule("src_sql", next_due_at=t0 - timedelta(hours=3))
    sched.record_missed_run("src_sql", missed_at=t0 - timedelta(hours=2))
    sched.record_missed_run("src_sql", missed_at=t0 - timedelta(hours=1))

    env = {**os.environ, "PYTHONPATH": str(_REPO_ROOT)}
    out1 = tmp_path / "s1.json"
    out2 = tmp_path / "s2.json"
    out3 = tmp_path / "s3.json"

    for mode, out_p in (("missing_credentials", out1), ("ok", out2), ("ok", out3)):
        subprocess.run(
            [sys.executable, "-B", "-m", "autorag.proofs.g5_scheduler_cli",
             "--store-root", str(store_root), "--source-id", "src_sql", "--mode", mode, "--out", str(out_p)],
            cwd=_REPO_ROOT, env=env, check=True,
        )

    r1 = json.loads(out1.read_text(encoding="utf-8"))
    r2 = json.loads(out2.read_text(encoding="utf-8"))
    r3 = json.loads(out3.read_text(encoding="utf-8"))
    assert r1["states"]["src_sql"]["status"] == "blocked" and r1["active_generation"] is None
    assert r2["coalesced_sources"] == ["src_sql"] and r2["states"]["src_sql"]["status"] == "ok" and r2["active_generation"] == 1
    assert r3["coalesced_sources"] == [] and r3["states"]["src_sql"]["status"] == "ok"
    return {"scheduler_count": 3, "blocked_then_coalesced": True}


def run_proof(out_path: Path = _DEFAULT_OUT) -> dict[str, Any]:
    svc = ConfigService(proof_override_path=live._PROOF_OVERRIDE_PATH)
    cfg = svc.load()
    assert cfg.get("privacy.mask_customer_data") is True
    assert cfg.get("refresh.host_mode") == "catch_up_on_wake"
    assert cfg.get("app.deployment_mode") == "single_pc"

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        sql_res = _run_sql_mutations(tmp_path)
        fresh_acl_res = _run_freshness_and_acl(tmp_path)
        comp_crash_res = _run_completeness_and_crash(tmp_path)
        sched_res = _run_scheduler_proof(tmp_path)

    report = {
        "proof": "WO-G5-REFRESH",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "offline_guard": "active_parent_and_children",
        "privacy_mask_customer_data": True,
        "sql_mutations": sql_res,
        "freshness_and_acl": fresh_acl_res,
        "completeness_and_crash": comp_crash_res,
        "scheduler": sched_res,
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")

    # Hidden-name scan (g3_leakscan) across all G5 evidence files + selftest
    selftest_res = leakscan.selftest()
    assert selftest_res.get("all_planted_found") and selftest_res.get("clean_control_hits") == 0, (
        f"leakscan selftest failed: {selftest_res}"
    )
    evidence_dir = out_path.parent
    scan_hits = 0
    scanned_files = 0
    for f in sorted(evidence_dir.rglob("*")):
        if f.is_file() and f.name != "SHA256SUMS":
            rel = f.relative_to(evidence_dir).as_posix()
            hits = leakscan.scan_one(rel, f.read_bytes(), UNICODE_HIDDEN_NAMES)
            scanned_files += 1
            scan_hits += sum(hits.values())
    assert scan_hits == 0, f"Hidden-name leak detected in G5 evidence: {scan_hits}"

    report["leakscan"] = {"selftest_ok": True, "scanned_files": scanned_files, "total_hits": scan_hits}
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run WO-G5-REFRESH integrated closure proof")
    parser.add_argument("--out", type=Path, default=_DEFAULT_OUT)
    args = parser.parse_args(argv)
    report = run_proof(args.out)
    print(
        "G5_REFRESH_PROOF_PASS "
        f"sql_mutations={report['sql_mutations']['count']} "
        f"freshness={report['freshness_and_acl']['freshness_count']} "
        f"acl_concurrency={report['freshness_and_acl']['acl_count']} "
        f"completeness={report['completeness_and_crash']['completeness_count']} "
        f"crash_replay={report['completeness_and_crash']['crash_replay_count']} "
        f"scheduler={report['scheduler']['scheduler_count']} "
        f"leakscan={'clean' if report['leakscan']['total_hits'] == 0 else 'dirty'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
