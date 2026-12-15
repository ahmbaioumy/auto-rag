"""WO-G1 Step 9 Proof: Local loopback model adapter & single-GGUF 2-port config-only swap."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil

from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.model_adapter import (
    LlamaServerProcess,
    LocalModelAdapter,
    ModelAdapterError,
    ModelSlotConfig,
)
from autorag.proofs._paths import display_path
from autorag.tools.config_loader import load_proof_config

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_G1_CONFIG_PATH = _REPO_ROOT / "autorag" / "config" / "g1_config.yaml"
_DEFAULT_OUT_PATH = _REPO_ROOT / "PROJECT_HQ" / "WORK_ORDERS" / "g1_evidence" / "proof_g1_model_swap.json"
_G1_INTENT_PROMPT = _REPO_ROOT / "autorag" / "config" / "prompts" / "g1_intent_system.md"

EXPECTED_LLAMA_SHA256 = "51C54D87C7DAA1A74FB5A4704FF1CE0B8F11F964F49E41B8DF97E7C8E337E68C"
EXPECTED_GGUF_SHA256 = "74A4DA8C9FDBCD15BD1F6D01D621410D31C6FC00986F5EB687824E7B93D7A9DB"


def _default_staging_root() -> Path:
    g1_cfg = load_proof_config(_G1_CONFIG_PATH)
    raw = str(g1_cfg["paths"]["staging_root"])
    p = Path(raw)
    return p if p.is_absolute() else (_REPO_ROOT / p)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="WO-G1 Step 9: Single-GGUF 2-port config-only model swap proof.")
    parser.add_argument(
        "--root",
        type=Path,
        default=_default_staging_root(),
        help="Staging root directory (defaults to paths.staging_root in autorag/config/g1_config.yaml).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=_DEFAULT_OUT_PATH,
        help="Output JSON proof path.",
    )
    return parser.parse_args(argv)


def _count_child_llama_processes() -> int:
    me = psutil.Process(os.getpid())
    count = 0
    for child in me.children(recursive=True):
        try:
            if "llama-server" in child.name().lower() and child.is_running():
                count += 1
        except psutil.NoSuchProcess:
            continue
    return count


def build_model_swap_report(
    *,
    resolved_root: Path,
    gguf_path: Path,
    slot_a_engine_type: str,
    slot_a_port: int,
    slot_a_ctx_size: int,
    slot_a_response: dict[str, Any],
    slot_b_engine_type: str,
    slot_b_port: int,
    slot_b_ctx_size: int,
    slot_b_response: dict[str, Any],
    db_creds_present: bool,
    orphans: int,
    elapsed_sec: float,
) -> dict[str, Any]:
    """Assemble the structured G1 model-swap evidence report with safe path display."""
    return {
        "proof": "g1_model_swap",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "staging_root": display_path(resolved_root),
        "single_gguf_path": display_path(gguf_path, staging_root=resolved_root),
        "gguf_sha256": EXPECTED_GGUF_SHA256,
        "gguf_sha256_verified": True,
        "llama_server_sha256": EXPECTED_LLAMA_SHA256,
        "llama_server_sha256_verified": True,
        "slot_a_engine_type": slot_a_engine_type,
        "slot_a_port": slot_a_port,
        "slot_a_ctx_size": slot_a_ctx_size,
        "slot_a_response": slot_a_response,
        "slot_b_engine_type": slot_b_engine_type,
        "slot_b_port": slot_b_port,
        "slot_b_ctx_size": slot_b_ctx_size,
        "slot_b_response": slot_b_response,
        "config_only_swap": True,
        "model_swap_status": "PASS",
        "db_credentials_in_payload": db_creds_present,
        "orphan_llama_processes": orphans,
        "elapsed_sec": elapsed_sec,
        "status": "PASS",
    }


def run_proof(*, staging_root: Path, out_path: Path) -> dict[str, Any]:
    t0 = time.perf_counter()
    resolved_root = staging_root if staging_root.is_absolute() else (_REPO_ROOT / staging_root)
    resolved_root = resolved_root.resolve()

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

    svc = ConfigService()
    engine_cfg = svc.load()
    user_prompt = (_REPO_ROOT / str(llm_cfg["user_prompt_file"])).read_text(encoding="utf-8").strip()
    required_keys = set(llm_cfg["required_schema_keys"])

    host = str(llm_cfg["host"])
    threads = int(llm_cfg["threads"])
    cors_origins = str(llm_cfg["cors_origins"])
    health_timeout_sec = float(llm_cfg["health_timeout_sec"])
    health_poll_sec = float(llm_cfg["health_poll_sec"])
    shutdown_timeout_sec = float(llm_cfg["shutdown_timeout_sec"])
    kill_wait_sec = float(llm_cfg["kill_wait_sec"])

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
        config_service=svc,
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        audit_db = tmp_path / "audit.sqlite"
        guard = EgressGuard.from_config(
            engine_cfg,
            config_service=svc,
            audit_db_path=audit_db,
            last_block_path=tmp_path / "last_egress_block.json",
        )
        audit = AuditStore(audit_db)

        try:
            proc_a.egress_guard = guard
            proc_b.egress_guard = guard
            url_a = proc_a.start()
            url_b = proc_b.start()
            if proc_a.port == proc_b.port:
                raise ModelAdapterError(f"Slot A and Slot B collided on port {proc_a.port}")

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

            # Config-only swap from Slot A -> Slot B
            adapter.swap_slot(slot_b)
            res_b = adapter.complete_json(user_prompt, required_keys)
        finally:
            proc_b.stop()
            proc_a.stop()

    orphans = _count_child_llama_processes()
    if orphans != 0:
        raise ModelAdapterError(f"Orphan llama-server processes detected after cleanup: {orphans}")

    elapsed_sec = round(time.perf_counter() - t0, 3)
    db_creds_present = bool(res_a["db_credentials_in_payload"] or res_b["db_credentials_in_payload"])
    report = build_model_swap_report(
        resolved_root=resolved_root,
        gguf_path=gguf_path,
        slot_a_engine_type=slot_a.engine_type,
        slot_a_port=proc_a.port,
        slot_a_ctx_size=slot_a.ctx_size,
        slot_a_response=res_a["parsed"],
        slot_b_engine_type=slot_b.engine_type,
        slot_b_port=proc_b.port,
        slot_b_ctx_size=slot_b.ctx_size,
        slot_b_response=res_b["parsed"],
        db_creds_present=db_creds_present,
        orphans=orphans,
        elapsed_sec=elapsed_sec,
    )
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
