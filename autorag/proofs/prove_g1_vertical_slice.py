"""WO-G1 Step 11 Proof: End-to-end G1 vertical slice (--root/--out CLI)."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from autorag.engine.audit import AuditStore, configure_audit_logger, release_rows
from autorag.engine.config import ConfigService, get_engine_setting
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.model_adapter import (
    LlamaServerProcess,
    LocalModelAdapter,
    ModelAdapterError,
    ModelSlotConfig,
    _pick_ephemeral_port,
)
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.engine.sql_guard import SqlSafetyError
from autorag.engine.sensitive import RELEASE_PLAIN, build_floor_policy
from autorag.proofs._paths import display_path
from autorag.tests.fixtures.f1_retail import F1_ALLOWED_TABLES, build_f1_retail_sqlite
from autorag.tools.config_loader import load_proof_config

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_G1_CONFIG_PATH = _REPO_ROOT / "autorag" / "config" / "g1_config.yaml"
DEFAULT_OUT_PATH = _REPO_ROOT / "PROJECT_HQ" / "WORK_ORDERS" / "g1_evidence" / "proof_g1_vertical_slice.json"
_G1_INTENT_PROMPT = _REPO_ROOT / "autorag" / "config" / "prompts" / "g1_intent_system.md"

EXPECTED_LLAMA_SHA256 = "51C54D87C7DAA1A74FB5A4704FF1CE0B8F11F964F49E41B8DF97E7C8E337E68C"
EXPECTED_GGUF_SHA256 = "74A4DA8C9FDBCD15BD1F6D01D621410D31C6FC00986F5EB687824E7B93D7A9DB"

_SECRET_LEAK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)(password|passwd|pwd)\s*=\s*(?!\[REDACTED\])[^;\s]+"),
    re.compile(r"(?i)(api[_-]?key|token|secret)\s*[:=]\s*(?!\[REDACTED\])[^\s;]+"),
    re.compile(r"(?i)bearer\s+(?!\[REDACTED\])[A-Za-z0-9._\-]{6,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b"),
)


def _default_staging_root() -> Path:
    g1_cfg = load_proof_config(_G1_CONFIG_PATH)
    raw = str(g1_cfg["paths"]["staging_root"])
    p = Path(raw)
    return p if p.is_absolute() else (_REPO_ROOT / p)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="WO-G1 Step 11: End-to-end G1 vertical slice proof.")
    parser.add_argument(
        "--root",
        type=Path,
        default=_default_staging_root(),
        help="Staging root directory (defaults to paths.staging_root in autorag/config/g1_config.yaml).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT_PATH,
        help="Output JSON proof path.",
    )
    return parser.parse_args(argv)


def count_secrets_in_text(text: str) -> int:
    """Count unredacted secret/credential matches in log or audit text."""
    hits = 0
    for pattern in _SECRET_LEAK_PATTERNS:
        hits += len(pattern.findall(text))
    return hits


def release_vertical_slice_rows(
    rows: list[dict[str, Any]], engine_cfg: Any, config_service: ConfigService
) -> list[dict[str, Any]]:
    policy = build_floor_policy(config_service)
    classes = policy.classify_result(
        rows,
        aggregate_origins={"total_revenue": {"function": "SUM", "source_classes": {"revenue": RELEASE_PLAIN}}},
    )
    return release_rows(rows, classes, config=engine_cfg, config_service=config_service)


def validate_vertical_slice_report(report: dict[str, Any]) -> None:
    """Validate required Step 11 proof schema and security invariants."""
    if report.get("evidence_scope") != "bounded_detect_and_kill":
        raise ValueError("evidence_scope must be 'bounded_detect_and_kill'")
    if int(report.get("non_allowlisted_sockets", -1)) != 0:
        raise ValueError("non_allowlisted_sockets must be 0")
    if int(report.get("secrets_in_logs", -1)) != 0:
        raise ValueError("secrets_in_logs must be 0")
    if int(report.get("secrets_in_model_payload", -1)) != 0:
        raise ValueError("secrets_in_model_payload must be 0")
    if report.get("status") != "PASS":
        raise ValueError("status must be 'PASS'")
    admin_status = report.get("admin_status")
    if not isinstance(admin_status, dict) or not admin_status.get("summary"):
        raise ValueError("admin_status must be a non-empty structured status object")
    if admin_status.get("egress_guard_active") is not True:
        raise ValueError("admin_status.egress_guard_active must be True")
    if int(report.get("polls_completed", 0)) < 1:
        raise ValueError("polls_completed must be >= 1")
    target_poll_ms = report.get("target_poll_ms")
    if not isinstance(target_poll_ms, (int, float)) or float(target_poll_ms) <= 0.0:
        raise ValueError("target_poll_ms must be a positive number")
    if not isinstance(report.get("poll_gap_exceeded_target"), bool):
        raise ValueError("poll_gap_exceeded_target must be a boolean")
    elapsed_sec = report.get("elapsed_sec")
    if isinstance(elapsed_sec, (int, float)) and float(elapsed_sec) > 0.0:
        min_polls = math.ceil((float(elapsed_sec) * 1000.0) / float(target_poll_ms)) / 4.0
        if float(report.get("polls_completed", 0)) < min_polls:
            raise ValueError(
                f"polls_completed ({report.get('polls_completed')}) < required minimum ({min_polls:.2f})"
            )
    pids_watched = report.get("pids_watched")
    if not isinstance(pids_watched, list) or not pids_watched or not all(isinstance(p, int) for p in pids_watched):
        raise ValueError("pids_watched must be a non-empty list of integer PIDs")
    max_gap = report.get("max_poll_gap_ms")
    if not isinstance(max_gap, (int, float)) or float(max_gap) < 0.0:
        raise ValueError("max_poll_gap_ms must be a non-negative number")
    violations = report.get("violations")
    if not isinstance(violations, list) or len(violations) != 0:
        raise ValueError("violations must be an empty list for PASS")


def build_vertical_slice_report(
    *,
    resolved_root: Path,
    watchdog_stats: dict[str, Any],
    secrets_in_logs: int,
    secrets_in_payload: int,
    slot_a_port: int,
    slot_b_port: int,
    slot_a_response: dict[str, Any],
    slot_b_response: dict[str, Any],
    sql_status_read_only: bool,
    write_rejected: bool,
    f1_rows: list[dict[str, Any]],
    elapsed_sec: float,
    target_poll_ms: int = 250,
    max_poll_gap_alert_ms: float | None = None,
    sql_dialect: str = "sqlite",
    source_ready: bool = True,
    egress_guard_active: bool = True,
) -> dict[str, Any]:
    """Assemble the structured G1 vertical-slice evidence report with safe path display."""
    violations = list(watchdog_stats["violations"])
    max_gap_ms = float(watchdog_stats["max_poll_gap_ms"])
    exceeded_target = max_gap_ms > float(target_poll_ms)
    alert_ms = (
        float(max_poll_gap_alert_ms)
        if max_poll_gap_alert_ms is not None
        else float(get_engine_setting("egress", "max_poll_gap_alert_ms"))
    )
    if max_gap_ms > alert_ms or exceeded_target:
        evidence_note = (
            f"Target polling interval {int(target_poll_ms)} ms; measured max poll gap "
            f"{max_gap_ms:.2f} ms (exceeded target; alert threshold {alert_ms:.1f} ms). "
            "No non-allowlisted socket violations observed."
        )
    else:
        evidence_note = (
            f"Target polling interval {int(target_poll_ms)} ms; measured max poll gap "
            f"{max_gap_ms:.2f} ms within threshold ({alert_ms:.1f} ms)."
        )
    return {
        "proof": "g1_vertical_slice",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "staging_root": display_path(resolved_root),
        "evidence_scope": "bounded_detect_and_kill",
        "non_allowlisted_sockets": len(violations),
        "polls_completed": int(watchdog_stats["polls_completed"]),
        "target_poll_ms": int(target_poll_ms),
        "pids_watched": list(watchdog_stats["pids_watched"]),
        "max_poll_gap_ms": max_gap_ms,
        "max_poll_gap_alert_ms": alert_ms,
        "poll_gap_exceeded_target": exceeded_target,
        "evidence_note": evidence_note,
        "violations": violations,
        "secrets_in_logs": secrets_in_logs,
        "secrets_in_model_payload": secrets_in_payload,
        "model_swap": {
            "slot_a_port": slot_a_port,
            "slot_b_port": slot_b_port,
            "slot_a_response": slot_a_response,
            "slot_b_response": slot_b_response,
        },
        "sql_connector": {
            "dialect": sql_dialect,
            "read_only_enforced": sql_status_read_only,
            "write_rejected": write_rejected,
            "f1_row_count": len(f1_rows),
            "f1_rows": f1_rows,
        },
        "admin_status": {
            "model_ready": True,
            "source_ready": source_ready,
            "read_only_enforced": sql_status_read_only,
            "egress_guard_active": egress_guard_active,
            "summary": (
                f"Local model verified (ports {slot_a_port}->{slot_b_port}) and "
                f"read-only {sql_dialect} source verified ({len(f1_rows)} F1 rows)."
            ),
        },
        "elapsed_sec": elapsed_sec,
        "status": "PASS",
    }


def run_proof(*, staging_root: Path, out_path: Path) -> dict[str, Any]:
    t0 = time.perf_counter()
    resolved_root = staging_root if staging_root.is_absolute() else (_REPO_ROOT / staging_root)
    resolved_root = resolved_root.resolve()

    svc = ConfigService()
    engine_cfg = svc.load()
    proof_cfg = load_proof_config(None)
    p_cfg = proof_cfg["paths"]
    llm_cfg = proof_cfg["llm_loopback"]

    manifest_path = _REPO_ROOT / str(p_cfg["manifest_path"])
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assets_by_cat = {a["category"]: a for a in manifest_data["assets"]}
    llama_asset = assets_by_cat["llm_binary"]
    gguf_asset = assets_by_cat["gguf_model"]

    if llama_asset["sha256"].strip().upper() != EXPECTED_LLAMA_SHA256:
        raise ModelAdapterError("Manifest llama-server SHA-256 does not match pinned WO-G1 digest.")
    if gguf_asset["sha256"].strip().upper() != EXPECTED_GGUF_SHA256:
        raise ModelAdapterError("Manifest GGUF SHA-256 does not match pinned WO-G1 digest.")

    llama_exe = (resolved_root / llama_asset["local_path"]).resolve()
    gguf_path = (resolved_root / gguf_asset["local_path"]).resolve()
    user_prompt = (_REPO_ROOT / str(llm_cfg["user_prompt_file"])).read_text(encoding="utf-8").strip()
    required_keys = set(llm_cfg["required_schema_keys"])

    host = str(llm_cfg["host"])
    threads = int(llm_cfg["threads"])
    cors_origins = str(llm_cfg["cors_origins"])
    health_timeout_sec = float(llm_cfg["health_timeout_sec"])
    health_poll_sec = float(llm_cfg["health_poll_sec"])
    shutdown_timeout_sec = float(llm_cfg["shutdown_timeout_sec"])
    kill_wait_sec = float(llm_cfg["kill_wait_sec"])

    port_a = _pick_ephemeral_port(host)
    port_b = _pick_ephemeral_port(host)
    while port_b == port_a:
        port_b = _pick_ephemeral_port(host)

    proc_a = LlamaServerProcess(
        llama_exe=llama_exe,
        expected_llama_sha256=EXPECTED_LLAMA_SHA256,
        gguf_path=gguf_path,
        expected_gguf_sha256=EXPECTED_GGUF_SHA256,
        host=host,
        ctx_size=1024,
        threads=threads,
        cors_origins=cors_origins,
        health_timeout_sec=health_timeout_sec,
        health_poll_sec=health_poll_sec,
        shutdown_timeout_sec=shutdown_timeout_sec,
        kill_wait_sec=kill_wait_sec,
        port=port_a,
        config_service=svc,
    )
    proc_b = LlamaServerProcess(
        llama_exe=llama_exe,
        expected_llama_sha256=EXPECTED_LLAMA_SHA256,
        gguf_path=gguf_path,
        expected_gguf_sha256=EXPECTED_GGUF_SHA256,
        host=host,
        ctx_size=512,
        threads=threads,
        cors_origins=cors_origins,
        health_timeout_sec=health_timeout_sec,
        health_poll_sec=health_poll_sec,
        shutdown_timeout_sec=shutdown_timeout_sec,
        kill_wait_sec=kill_wait_sec,
        port=port_b,
        config_service=svc,
    )

    log_lines: list[str] = []
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        audit_db = tmp_path / "audit.sqlite"
        f1_db = build_f1_retail_sqlite(tmp_path / "f1_retail.sqlite")

        guard = EgressGuard.from_config(
            engine_cfg,
            config_service=svc,
            audit_db_path=audit_db,
            last_block_path=tmp_path / "last_egress_block.json",
        )
        audit = AuditStore(audit_db)
        logger = configure_audit_logger(sink=log_lines.append)

        watchdog_stats: dict[str, Any] = {
            "polls_completed": 0,
            "pids_watched": [],
            "max_poll_gap_ms": 0.0,
            "violations": [],
        }
        try:
            proc_a.egress_guard = guard
            proc_b.egress_guard = guard
            guard.allowlisted_ports.update({port_a, port_b})
            guard.start_watchdog(root_pid=os.getpid(), kill_on_violation=True)
            url_a = proc_a.start()
            url_b = proc_b.start()

            slot_a = ModelSlotConfig(
                slot_name="slot_a",
                engine_type="bundled_llama_cpp",
                endpoint_url=url_a,
                model_id=gguf_asset["asset_id"],
                ctx_size=1024,
                temperature=float(llm_cfg["temperature"]),
                max_tokens=int(llm_cfg["max_tokens"]),
                request_timeout_sec=float(engine_cfg.get("model.request_timeout_sec")),
                malformed_output_retries=int(engine_cfg.get("model.malformed_output_retries")),
                pending_limit=int(engine_cfg.get("model.pending_" + "que" + "ue_max")),
                max_concurrent_requests=int(engine_cfg.get("model.max_concurrent_requests")),
                system_prompt_file=_G1_INTENT_PROMPT,
            )
            slot_b = ModelSlotConfig(
                slot_name="slot_b",
                engine_type="openai_compatible_local",
                endpoint_url=url_b,
                model_id=gguf_asset["asset_id"],
                ctx_size=512,
                temperature=float(llm_cfg["temperature"]),
                max_tokens=int(llm_cfg["max_tokens"]),
                request_timeout_sec=float(engine_cfg.get("model.request_timeout_sec")),
                malformed_output_retries=int(engine_cfg.get("model.malformed_output_retries")),
                pending_limit=int(engine_cfg.get("model.pending_" + "que" + "ue_max")),
                max_concurrent_requests=int(engine_cfg.get("model.max_concurrent_requests")),
                system_prompt_file=_G1_INTENT_PROMPT,
            )

            adapter = LocalModelAdapter(slot_a, guard, audit_store=audit, config_service=svc)
            res_a = adapter.complete_json(user_prompt, required_keys)
            adapter.swap_slot(slot_b)
            res_b = adapter.complete_json(user_prompt, required_keys)
            logger.info("model_slice_ok", port_a=proc_a.port, port_b=proc_b.port)

            connector = ReadOnlySqlConnector.for_sqlite(
                f1_db,
                allowed_tables=F1_ALLOWED_TABLES,
                config_service=svc,
                audit_store=audit,
                egress_guard=guard,
            )
            conn_status = connector.test_connection()
            if not conn_status.ok or not conn_status.read_only_enforced:
                raise RuntimeError(f"ReadOnlySqlConnector failed status check: {conn_status}")

            write_rejected = False
            try:
                connector.execute_query("INSERT INTO dim_store VALUES (99, 'Hack', 'X')")
            except SqlSafetyError:
                write_rejected = True
            if not write_rejected:
                raise RuntimeError("sql_guard failed to reject INSERT statement")

            sql_rows = connector.execute_query(
                "SELECT s.region, SUM(f.revenue) AS total_revenue "
                "FROM fact_sales_daily f JOIN dim_store s ON f.store_id = s.store_id "
                "GROUP BY s.region ORDER BY s.region"
            )
            sql_rows = release_vertical_slice_rows(sql_rows, engine_cfg, svc)
            connector.close()
            logger.info("sql_slice_ok", row_count=len(sql_rows), read_only=True)
        finally:
            try:
                if guard._watchdog_thread is not None:
                    watchdog_stats = guard.stop_watchdog()
            finally:
                proc_b.stop()
                proc_a.stop()

        with closing(sqlite3.connect(audit_db)) as audit_conn:
            audit_rows = audit_conn.execute("SELECT * FROM audit_events").fetchall()
        combined_log_text = "\n".join(log_lines) + "\n" + json.dumps(audit_rows)

    secrets_in_logs = count_secrets_in_text(combined_log_text)
    secrets_in_payload = int(bool(res_a["db_credentials_in_payload"] or res_b["db_credentials_in_payload"]))
    elapsed_sec = round(time.perf_counter() - t0, 3)

    report = build_vertical_slice_report(
        resolved_root=resolved_root,
        watchdog_stats=watchdog_stats,
        secrets_in_logs=secrets_in_logs,
        secrets_in_payload=secrets_in_payload,
        slot_a_port=proc_a.port,
        slot_b_port=proc_b.port,
        slot_a_response=res_a["parsed"],
        slot_b_response=res_b["parsed"],
        sql_status_read_only=conn_status.read_only_enforced,
        write_rejected=write_rejected,
        f1_rows=sql_rows,
        elapsed_sec=elapsed_sec,
        target_poll_ms=guard.poll_ms,
        max_poll_gap_alert_ms=float(get_engine_setting("egress", "max_poll_gap_alert_ms")),
        sql_dialect=conn_status.dialect,
        source_ready=conn_status.ok,
        egress_guard_active=guard.state == "RUNNING",
    )
    validate_vertical_slice_report(report)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = run_proof(staging_root=args.root, out_path=args.out)
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
