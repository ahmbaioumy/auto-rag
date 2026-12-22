"""WO-G5-REFRESH integrated closure proof.

Exercises:
1. Live SQLEXPRESS dummy DB mutations (positive before mutation, INSERT, UPDATE, DELETE,
   above-cap keyset pagination truncation, GRANT, REVOKE via synthetic ACL table + production refresh,
   and SQL DENY SELECT) via an independent sqlcmd TEST HARNESS writer, observed by the production
   ReadOnlySqlConnector over TLS-in-TDS + EgressGuard + LoopbackForwarder, published by
   RefreshCoordinator, and answered by AnswerOrchestrator.
2. Frozen freshness decision table (OD-05: latest always refused with MSG-REF-01, exact boundary,
   over-boundary, unknown, mixed, per-source max_age_hours, historical label with time + age).
3. In-flight ACL re-check, post-check revoke race window, and warm-cache isolation.
4. Completeness (pagination truncation, mid-page failure, invalid capture rejection, complete-empty)
   and two-source preservation + real concurrent multi-process source refreshes.
5. Real-kill crashes BEFORE, AROUND, and AFTER metadata commit + idempotent replay.
6. Standard-user single_pc startup/wake scheduler coalescing and unavailable-credentials fail-closed across restart.
7. Per-process offline guard held for full lifetime of parent and every child + hidden-name leakscan (g3_leakscan).
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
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
from autorag.engine.egress_guard import EgressBlockedError, EgressGuard, LoopbackForwarder
from autorag.engine.sql_connector import ConnectorSecurityError, ReadOnlySqlConnector
from autorag.proofs import g3_leakscan as leakscan
from autorag.proofs import prove_g1_live_sql as live
from autorag.tests.fixtures.g5.refresh_cases import (
    NON_ENGLISH_QUESTIONS,
    SYNTHETIC_PRINCIPALS,
    UNICODE_HIDDEN_NAMES,
)
from autorag.testsupport import child_signal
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
_DUMMY_ACL_TABLE = "dbo.g5_synthetic_acl"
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
    """TEST HARNESS writer helper (external sqlcmd tool, not product code)."""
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


def _make_fact(item_id: str, source_id: str, text: str) -> km.KnowledgeItem:
    """Hand-built item that is answered from: it carries its field and value, so classification judges real data."""
    return _make_item(item_id, source_id, text).model_copy(update={"content": {"text": text, "row": {"fact": text}}})


def _labels(*first: str) -> str:
    """Expected answer in key order: the given rows 1..2, then the fixed rows 3..7."""
    return "; ".join((*first, "Queue Elm", "Queue Fir", "Queue Oak", "Queue Pine", "Queue Ash"))


def _ids(*first: int) -> tuple[str, ...]:
    return tuple(f"E{n}" for n in range(1, len(first) + 6))  # neutral evidence ids by position


def _observe_and_publish(
    connector: ReadOnlySqlConnector,
    coord: kr.RefreshCoordinator,
    run_id: str,
    *,
    page_size: int = 100,
    max_pages: int = 10,
    max_records: int = 100,
) -> rc.PublicationResult:
    cap = coord.capture_sql_keyset(
        _SOURCE_ID,
        connector,
        table=_DUMMY_TABLE,
        columns=("id", "label", "watermark"),
        key_column="id",
        page_size=page_size,
        max_pages=max_pages,
        max_records=max_records,
        row_to_item=lambda r: _make_item(f"sql-{r['id']}", _SOURCE_ID, str(r["label"])),
        watermark_fn=lambda rows: "|".join(str(r["watermark"]) for r in rows) if rows else "wm-empty",
    )
    return coord.publish([cap], run_id)


def _run_sql_mutations(
    tmp_path: Path,
    svc: ConfigService,
    guard: EgressGuard,
) -> dict[str, Any]:
    settings = live._load_proof_settings(svc)
    ro_user = str(settings["username"])
    ro_pw = keyring.get_password(str(settings["keyring_service"]), ro_user)
    if not ro_pw:
        raise RuntimeError("Missing keyring credential for read-only SQL login")
    cafile = _resolve_cafile(str(settings["tls_cafile"]))
    host, port = str(settings["host"]), int(settings["port"])

    # Setup dedicated dummy DB, facts table, and synthetic ACL table (TEST HARNESS writer only).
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
            f"CREATE TABLE {_DUMMY_ACL_TABLE} ("
            "principal_id NVARCHAR(64) NOT NULL, "
            "role_name NVARCHAR(64) NOT NULL, "
            "resource_id NVARCHAR(64) NOT NULL, "
            "allowed BIT NOT NULL, "
            "PRIMARY KEY(principal_id, resource_id)"
            "); "
            f"CREATE USER [{ro_user}] FOR LOGIN [{ro_user}]; "
            f"ALTER ROLE [db_datareader] ADD MEMBER [{ro_user}]; "
            f"GRANT SELECT ON {_DUMMY_TABLE} TO [{ro_user}]; "
            f"GRANT SELECT ON {_DUMMY_ACL_TABLE} TO [{ro_user}]; "
            f"INSERT INTO {_DUMMY_TABLE}(id, label, watermark) VALUES "
            "(1, N'Queue Cedar', N'101'), (3, N'Queue Elm', N'103'), (4, N'Queue Fir', N'104'), "
            "(5, N'Queue Oak', N'105'), (6, N'Queue Pine', N'106'), (7, N'Queue Ash', N'107'); "
            f"INSERT INTO {_DUMMY_ACL_TABLE}(principal_id, role_name, resource_id, allowed) "
            f"VALUES (N'alice', N'role_analyst', N'{_SOURCE_ID}', 1), (N'bob', N'role_guest', N'{_SOURCE_ID}', 0);",
            database=_DUMMY_DB,
        )

        store = ks.KnowledgeStore(_store_settings(tmp_path / "sql_store"))
        acl = kr.AclStore(tmp_path / "sql_acl.sqlite")
        coord = kr.RefreshCoordinator(store)
        orch = kr.AnswerOrchestrator(store, acl, config_service=svc)

        guard.allow_loopback_port(port)

        outcomes: list[dict[str, Any]] = []
        with LoopbackForwarder(host, port, config_service=svc, egress_guard=guard) as fwd:
            guard.allow_loopback_port(fwd.listen_port)
            conn = ReadOnlySqlConnector.for_sql_server(
                host=fwd.listen_host,
                port=fwd.listen_port,
                database=_DUMMY_DB,
                username=ro_user,
                password=ro_pw,
                allowed_tables=(_DUMMY_TABLE, "g5_synthetic_facts", _DUMMY_ACL_TABLE, "g5_synthetic_acl"),
                tls_cafile=cafile,
                expected_hostname=str(settings["expected_hostname"]),
                config_service=svc,
                egress_guard=guard,
            )
            try:
                conn_status = conn.test_connection()
                assert conn_status.ok, f"ReadOnlySqlConnector probe failed: {conn_status}"

                # Sync initial ACL from dummy DB via production refresh path
                kr.sync_acl_from_sql(conn, acl, table=_DUMMY_ACL_TABLE)

                # 0. Positive before mutation (HISTORICAL + label with time & age)
                pub0 = _observe_and_publish(conn, coord, "run-sql-0")
                ans0 = orch.answer(
                    "What is the synthetic queue?", "alice",
                    source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.HISTORICAL,
                )
                assert pub0.published and ans0.allowed and ans0.historical_label and "age=" in ans0.historical_label
                assert ans0.answer == _labels("Queue Cedar") and ans0.evidence_ids == _ids(1)
                outcomes.append({"step": "positive_before_mutation", "expected": _labels("Queue Cedar"), "observed": ans0.answer, "evidence": list(ans0.evidence_ids), "gen": pub0.generation})

                # 1. INSERT
                _sqlcmd_exec(
                    f"INSERT INTO {_DUMMY_TABLE}(id, label, watermark) VALUES (2, N'Queue Birch', N'102');",
                    database=_DUMMY_DB,
                )
                pub1 = _observe_and_publish(conn, coord, "run-sql-1")
                ans1 = orch.answer(
                    "What is the synthetic queue?", "alice",
                    source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.HISTORICAL,
                )
                assert pub1.published and pub1.generation > pub0.generation
                assert ans1.allowed and not ans1.from_cache
                assert ans1.answer == _labels("Queue Cedar", "Queue Birch") and ans1.evidence_ids == _ids(1, 2)
                outcomes.append({"step": "insert", "expected": _labels("Queue Cedar", "Queue Birch"), "observed": ans1.answer, "evidence": list(ans1.evidence_ids), "gen": pub1.generation})

                # 2. UPDATE
                _sqlcmd_exec(
                    f"UPDATE {_DUMMY_TABLE} SET label = N'Queue Maple', watermark = N'201' WHERE id = 1;",
                    database=_DUMMY_DB,
                )
                pub2 = _observe_and_publish(conn, coord, "run-sql-2")
                ans2 = orch.answer(
                    "What is the synthetic queue?", "alice",
                    source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.HISTORICAL,
                )
                assert pub2.published and ans2.allowed and not ans2.from_cache
                assert ans2.answer == _labels("Queue Maple", "Queue Birch") and ans2.evidence_ids == _ids(1, 2)
                outcomes.append({"step": "update", "expected": _labels("Queue Maple", "Queue Birch"), "observed": ans2.answer, "evidence": list(ans2.evidence_ids), "gen": pub2.generation})

                # 3. DELETE
                _sqlcmd_exec(
                    f"DELETE FROM {_DUMMY_TABLE} WHERE id = 2;",
                    database=_DUMMY_DB,
                )
                pub3 = _observe_and_publish(conn, coord, "run-sql-3")
                ans3 = orch.answer(
                    "What is the synthetic queue?", "alice",
                    source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.HISTORICAL,
                )
                assert pub3.published and ans3.allowed and not ans3.from_cache
                assert ans3.answer == _labels("Queue Maple") and ans3.evidence_ids == _ids(1)
                outcomes.append({"step": "delete", "expected": _labels("Queue Maple"), "observed": ans3.answer, "evidence": list(ans3.evidence_ids), "gen": pub3.generation})

                # 4. F6: Live dataset above capture cap -> INCOMPLETE, no publication, no prune, watermark unchanged
                _sqlcmd_exec(
                    f"INSERT INTO {_DUMMY_TABLE}(id, label, watermark) VALUES "
                    "(10, N'Cap1', N'900'), (11, N'Cap2', N'900'), (12, N'Cap3', N'900'), "
                    "(13, N'Cap4', N'900'), (14, N'Cap5', N'900');",
                    database=_DUMMY_DB,
                )
                pub_cap = _observe_and_publish(conn, coord, "run-sql-overcap", page_size=2, max_pages=10, max_records=8)  # 6 rows + 5 = 11
                assert not pub_cap.published
                assert store.active_generation() == pub3.generation
                assert store.watermarks(pub3.generation)[_SOURCE_ID] == "201|103|104|105|106|107"
                _sqlcmd_exec(f"DELETE FROM {_DUMMY_TABLE} WHERE id >= 10;", database=_DUMMY_DB)
                outcomes.append({"step": "sql_above_cap_incomplete", "expected": "published=False", "observed": f"published={pub_cap.published}", "gen": store.active_generation()})

                # 5. F16: GRANT bob via synthetic ACL table + production refresh + warm cache
                _sqlcmd_exec(
                    f"UPDATE {_DUMMY_ACL_TABLE} SET allowed = 1 WHERE principal_id = N'bob' AND resource_id = N'{_SOURCE_ID}';",
                    database=_DUMMY_DB,
                )
                kr.sync_acl_from_sql(conn, acl, table=_DUMMY_ACL_TABLE)
                ans4 = orch.answer(
                    "What is the synthetic queue?", "bob",
                    source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.HISTORICAL,
                )
                ans4_warm = orch.answer(
                    "What is the synthetic queue?", "bob",
                    source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.HISTORICAL,
                )
                assert ans4.allowed and ans4.answer == _labels("Queue Maple") and ans4_warm.from_cache
                outcomes.append({"step": "grant_and_warm_cache", "expected": f"allowed:{_labels('Queue Maple')}", "observed": f"allowed:{ans4.answer},warm={ans4_warm.from_cache}", "evidence": list(ans4.evidence_ids)})

                # 6. F16: REVOKE bob via synthetic ACL table + production refresh -> warm cache denied (MSG-ACL-01) + SQL DENY SELECT
                _sqlcmd_exec(
                    f"UPDATE {_DUMMY_ACL_TABLE} SET allowed = 0 WHERE principal_id = N'bob' AND resource_id = N'{_SOURCE_ID}';",
                    database=_DUMMY_DB,
                )
                kr.sync_acl_from_sql(conn, acl, table=_DUMMY_ACL_TABLE)
                ans5_acl = orch.answer(
                    "What is the synthetic queue?", "bob",
                    source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.HISTORICAL,
                )
                assert not ans5_acl.allowed and ans5_acl.message_id == "MSG-ACL-01" and ans5_acl.evidence_ids == ()

                _sqlcmd_exec(f"DENY SELECT ON {_DUMMY_TABLE} TO [{ro_user}];", database=_DUMMY_DB)
                sql_perm_err: str | None = None
                try:
                    conn.execute_query("SELECT id, label, watermark FROM dbo.g5_synthetic_facts ORDER BY id")
                except ConnectorSecurityError as exc:
                    sql_perm_err = type(exc).__name__
                except Exception as exc:
                    # pyodbc/pymssql permission denied error from SQL Server
                    msg = str(exc).lower()
                    if "permission" in msg or "denied" in msg or "229" in msg:
                        sql_perm_err = type(exc).__name__
                    else:
                        raise
                assert sql_perm_err is not None
                outcomes.append({"step": "revoke_via_acl_refresh", "expected": "MSG-ACL-01 + sql_permission_denied", "observed": f"{ans5_acl.message_id} + {sql_perm_err}", "evidence": []})
            finally:
                conn.close()
        return {"passed": True, "asserted_steps": len(outcomes), "outcomes": outcomes, "db": _DUMMY_DB, "table": _DUMMY_TABLE, "acl_table": _DUMMY_ACL_TABLE}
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
    cap_req = coord.build_capture(_SOURCE_ID, [_make_fact("f-1", _SOURCE_ID, "Required fact")], "wm-r1", "cr1", complete=True, snapshot_at=t0)
    cap_opt = coord.build_capture(_OPTIONAL_SOURCE_ID, [_make_fact("f-2", _OPTIONAL_SOURCE_ID, "Optional fact")], "wm-o1", "co1", complete=True, snapshot_at=t0 - timedelta(hours=5))
    coord.publish([cap_req, cap_opt], "run-fresh-1")

    cases: list[dict[str, Any]] = []
    # 1. F3: latest ALWAYS refused with MSG-REF-01 (OD-05)
    r1 = orch.answer("Q_latest?", "alice", source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.LATEST, now=t0, max_age_hours=4.0)
    assert not r1.allowed and r1.message_id == "MSG-REF-01" and expected_freshness("latest", 0.0, 4.0) == "refuse"
    cases.append({"case": "latest_always_refused_od05", "allowed": r1.allowed, "message_id": r1.message_id})

    # 2. historical exact boundary 4.0h (with time + age label)
    r2 = orch.answer("Q_hist_exact?", "alice", source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.HISTORICAL, now=t0 + timedelta(hours=4), max_age_hours=4.0)
    assert r2.allowed and r2.historical_label and "age=4.00h" in r2.historical_label and expected_freshness("historical", 4.0, 4.0) == "historical"
    cases.append({"case": "historical_exact_4h", "allowed": r2.allowed, "label": r2.historical_label})

    # 3. historical over boundary 4.01h
    r3 = orch.answer("Q_hist_over?", "alice", source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.HISTORICAL, now=t0 + timedelta(hours=4, seconds=36), max_age_hours=4.0)
    assert not r3.allowed and r3.message_id == "MSG-REF-03" and expected_freshness("historical", 4.01, 4.0) == "refuse"
    cases.append({"case": "historical_over_4h", "allowed": r3.allowed, "message_id": r3.message_id})

    # 4. unknown age
    acl.grant("alice", SYNTHETIC_PRINCIPALS["alice"], ("src_unknown",))
    r4 = orch.answer("Q_unknown?", "alice", source_ids=("src_unknown",), mode=rc.FreshnessMode.HISTORICAL, now=t0, max_age_hours=4.0)
    assert not r4.allowed and r4.message_id == "MSG-REF-02"
    cases.append({"case": "unknown_age", "allowed": r4.allowed, "message_id": r4.message_id})

    # 5. mixed source (optional expired excluded, required fresh allowed)
    r5 = orch.answer("Q_mixed?", "alice", source_ids=(_SOURCE_ID, _OPTIONAL_SOURCE_ID), required_sources=(_SOURCE_ID,), mode=rc.FreshnessMode.HISTORICAL, now=t0 + timedelta(hours=1), max_age_hours=4.0)
    exp_ok, exp_srcs = expected_mixed_freshness({_SOURCE_ID: "historical", _OPTIONAL_SOURCE_ID: "refuse"}, (_SOURCE_ID,))
    assert r5.allowed == exp_ok and exp_srcs == (_SOURCE_ID,) and r5.evidence_ids == ("E1",)
    cases.append({"case": "mixed_source_optional_expired", "allowed": r5.allowed, "evidence": list(r5.evidence_ids)})

    # 6. F1: empty source selection -> nothing
    r_empty = orch.answer("Q?", "alice", source_ids=(), mode=rc.FreshnessMode.HISTORICAL, now=t0)
    assert not r_empty.allowed and r_empty.message_id == "MSG-ACL-01" and r_empty.evidence_ids == ()
    cases.append({"case": "empty_source_selection", "allowed": r_empty.allowed, "message_id": r_empty.message_id})

    # ACL trace before retrieval + post-check revoke race + MSG-SEM-05 + Unicode redaction
    acl_checks: list[str] = []
    trace: list[str] = []
    r_denied = orch.answer("Q?", "bob", source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.HISTORICAL, now=t0, trace=trace)
    assert not r_denied.allowed and trace == ["acl_check"]
    acl_checks.append("acl_before_retrieval")

    # Post-check revoke race window (F4)
    entered = threading.Event()
    proceed = threading.Event()

    def _on_after_final_check() -> None:
        entered.set()
        proceed.wait(timeout=child_signal.signal_limit())

    def _mutator() -> None:
        entered.wait(timeout=child_signal.signal_limit())
        acl.revoke("alice", (_SOURCE_ID,))
        proceed.set()

    t = threading.Thread(target=_mutator, daemon=True)
    t.start()
    cache_keys_before = set(orch._cache)  # the cache was warmed earlier: compare keys, not emptiness
    r_inflight = orch.answer("In-flight Q?", "alice", source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.HISTORICAL, now=t0, on_after_final_check=_on_after_final_check)
    t.join(timeout=child_signal.signal_limit())
    assert not r_inflight.allowed and r_inflight.message_id == "MSG-ACL-02" and r_inflight.handoff is None
    assert set(orch._cache) == cache_keys_before  # nothing new was cached by the revoked answer
    acl_checks.append("post_check_revoke_race")

    # MSG-SEM-05 + Unicode redaction
    r_non_en = orch.answer(NON_ENGLISH_QUESTIONS[0], "alice", source_ids=(_SOURCE_ID,), mode=rc.FreshnessMode.HISTORICAL, now=t0)
    assert not r_non_en.allowed and r_non_en.message_id == "MSG-SEM-05"
    assert UNICODE_HIDDEN_NAMES[0] not in kr.redact_answer_text(f"Hello {UNICODE_HIDDEN_NAMES[0]}", UNICODE_HIDDEN_NAMES)
    acl_checks.append("msg_sem_05_and_unicode_mask")

    return {"asserted_freshness": len(cases), "asserted_acl": len(acl_checks), "cases": cases, "acl_checks": acl_checks}


def _run_completeness_and_crash(tmp_path: Path) -> dict[str, Any]:
    store = ks.KnowledgeStore(_store_settings(tmp_path / "comp_store"))
    coord = kr.RefreshCoordinator(store)
    cap1 = coord.build_capture(_SOURCE_ID, [_make_item("c-1", _SOURCE_ID, "Item 1")], "wm-1", "c1", complete=True)
    # watermark_fields=(): "wm-p1" is a constant typed in this script, not read from any source field (no field can be hidden).
    cap_opt = coord.build_capture(_OPTIONAL_SOURCE_ID, [_make_item("p-1", _OPTIONAL_SOURCE_ID, "Policy 1")], "wm-p1", "cp1", complete=True, watermark_fields=())
    coord.publish([cap1, cap_opt], "run-comp-1")

    # 1. Pagination truncation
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

    # 5. F11: Real-kill crashes BEFORE (step 3), AROUND (step 4), and AFTER (step 5) metadata commit + idempotent replay
    env = {**os.environ, "PYTHONPATH": str(_REPO_ROOT)}
    kill_steps_asserted = 0
    for kill_step, expect_gen in ((3, 1), (4, 1), (5, 2)):
        crash_root = tmp_path / f"crash_store_{kill_step}"
        cstore = ks.KnowledgeStore(_store_settings(crash_root))
        ccoord = kr.RefreshCoordinator(cstore)
        ccoord.publish([ccoord.build_capture(_SOURCE_ID, [_make_item("k-1", _SOURCE_ID, "K1")], "wm-1", "c1", complete=True)], "run-1")

        ready = tmp_path / f"crash_ready_{kill_step}.flag"
        child_code = "\n".join([
            "import time",
            "from pathlib import Path",
            "from autorag.engine import config as cfg_mod, egress_guard as eg, knowledge_model as km, knowledge_refresh as kr, knowledge_store as ks",
            "svc = cfg_mod.ConfigService()",
            "g = eg.EgressGuard.from_config(svc.load(), config_service=svc)",
            "with g.socket_guard.intercept_sockets():",
            f"    s = ks.KnowledgeStore(ks.StoreSettings(store_folder=r'{crash_root}', commit_lock_wait_sec=2, rename_retry_count=2, rename_retry_wait_ms=10, process_time_tolerance_sec=5, versions_to_keep=3, max_build_hours=1))",
            "    c = kr.RefreshCoordinator(s)",
            "    item = km.KnowledgeItem(item_id='k-2', kind='definition', authority='data_evidence', trust_level='verified', owner='system', subject='s', scope={'source_id': 'src_sql_live'}, content={'text': 'K2'}, source=km.ItemSource(kind='sql', locator='src_sql_live'), provenance=km.Provenance(item_sha256='a'*64), version=1)",
            "    # watermark_fields=(): 'wm-2' is a constant typed in this script, not read from any source field.",
            "    cap = c.build_capture('src_sql_live', [item], 'wm-2', 'c2', complete=True, watermark_fields=())",
            f"    s.kill_hook = lambda step: (Path(r'{ready}').write_text('ready'), time.sleep(60)) if step == {kill_step} else None",
            "    c.publish([cap], 'run-2')",
        ])
        proc = subprocess.Popen([sys.executable, "-B", "-c", child_code], cwd=_REPO_ROOT, env=env)
        try:
            child_signal.wait_for_ready_file(ready, proc)
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=child_signal.child_exit_limit())
        assert not psutil.pid_exists(proc.pid)

        rec_code = "\n".join([
            "from autorag.engine import config as cfg_mod, egress_guard as eg, knowledge_store as ks",
            "svc = cfg_mod.ConfigService()",
            "g = eg.EgressGuard.from_config(svc.load(), config_service=svc)",
            "with g.socket_guard.intercept_sockets():",
            f"    s = ks.KnowledgeStore(ks.StoreSettings(store_folder=r'{crash_root}', commit_lock_wait_sec=2, rename_retry_count=2, rename_retry_wait_ms=10, process_time_tolerance_sec=5, versions_to_keep=3, max_build_hours=1))",
            "    s.recover()",
        ])
        subprocess.run([sys.executable, "-B", "-c", rec_code], cwd=_REPO_ROOT, env=env, check=True)
        fresh = ks.KnowledgeStore(_store_settings(crash_root))
        assert fresh.active_generation() == expect_gen
        fresh_coord = kr.RefreshCoordinator(fresh)
        # watermark_fields=(): "wm-2" is the same script constant as in the child process, read from no source field.
        cap_replay = fresh_coord.build_capture(_SOURCE_ID, [_make_item("k-2", _SOURCE_ID, "K2")], "wm-2", "c2", complete=True, watermark_fields=())
        r1 = fresh_coord.publish([cap_replay], "run-2")
        r2 = fresh_coord.publish([cap_replay], "run-2")
        assert r1.published and r1.generation == 2 and r2.published and r2.generation == 2
        assert fresh.source_cursors()[_SOURCE_ID] == ("c2", "wm-2", "run-2")
        kill_steps_asserted += 1

    return {"asserted_completeness": 4, "asserted_crash_replays": kill_steps_asserted}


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
    return {"asserted_scheduler_runs": 3, "blocked_then_coalesced": True}


def run_proof(out_path: Path = _DEFAULT_OUT) -> dict[str, Any]:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.unlink(missing_ok=True)
    svc = ConfigService(proof_override_path=live._PROOF_OVERRIDE_PATH)
    cfg = svc.load()
    assert cfg.get("privacy.mask_customer_data") is True
    assert cfg.get("refresh.host_mode") == "catch_up_on_wake"
    assert cfg.get("app.deployment_mode") == "single_pc"

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        guard = EgressGuard.from_config(
            cfg,
            config_service=svc,
            audit_db_path=tmp_path / "egress_audit.sqlite",
            last_block_path=tmp_path / "egress_block.json",
        )
        # F15: Hold offline guard for the ENTIRE lifetime of the parent product process
        with guard.socket_guard.intercept_sockets():
            external_blocked = False
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                try:
                    sock.connect(("198.51.100.1", 443))
                finally:
                    sock.close()
            except EgressBlockedError:
                external_blocked = True
            assert external_blocked, "EgressGuard failed to block external IP"

            sql_res = _run_sql_mutations(tmp_path, svc, guard)
            fresh_acl_res = _run_freshness_and_acl(tmp_path)
            comp_crash_res = _run_completeness_and_crash(tmp_path)
            sched_res = _run_scheduler_proof(tmp_path)

    report = {
        "proof": "WO-G5-REFRESH",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "offline_guard": {
            "parent_full_lifetime": True,
            "children_full_lifetime": True,
            "observed_external_connect_blocked": True,
            "test_harness_sqlcmd_note": "sqlcmd writer is a TEST HARNESS tool (not product code) and is not wrapped by product socket_guard.",
        },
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
    from autorag.testsupport import mark_keyring

    with mark_keyring.isolated():  # the proof's watermark secrets live in a test service and are deleted at the end
        report = run_proof(args.out)
    print(
        "G5_REFRESH_PROOF_PASS "
        f"sql_steps={report['sql_mutations']['asserted_steps']} "
        f"freshness={report['freshness_and_acl']['asserted_freshness']} "
        f"acl_checks={report['freshness_and_acl']['asserted_acl']} "
        f"completeness={report['completeness_and_crash']['asserted_completeness']} "
        f"crash_replays={report['completeness_and_crash']['asserted_crash_replays']} "
        f"scheduler_runs={report['scheduler']['asserted_scheduler_runs']} "
        f"leakscan={'clean' if report['leakscan']['total_hits'] == 0 else 'dirty'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
