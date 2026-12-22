"""Child-process CLI for single_pc startup/wake scheduler tests and proof."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from autorag.engine import egress_guard as eg
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_refresh as kr
from autorag.engine import knowledge_store as ks
from autorag.engine import refresh_contract as rc
from autorag.engine import refresh_scheduler as rs
from autorag.engine.config import ConfigService
from autorag.engine.sql_connector import CredentialVaultError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run single_pc startup/wake scheduler check")
    parser.add_argument("--store-root", required=True, help="KnowledgeStore root directory")
    parser.add_argument("--source-id", default="src_sql")
    parser.add_argument("--mode", choices=("ok", "missing_credentials"), default="ok")
    parser.add_argument("--out", required=True, help="Output JSON report path")
    args = parser.parse_args(argv)

    svc = ConfigService()
    guard = eg.EgressGuard.from_config(svc.load(), config_service=svc)
    with guard.socket_guard.intercept_sockets():
        store_root = Path(args.store_root)
        settings = ks.StoreSettings(
            store_folder=str(store_root),
            commit_lock_wait_sec=2,
            rename_retry_count=2,
            rename_retry_wait_ms=10,
            process_time_tolerance_sec=5,
            versions_to_keep=3,
            max_build_hours=1,
        )
        store = ks.KnowledgeStore(settings)
        coord = kr.RefreshCoordinator(store)

        def _runner(src_id: str) -> rc.SourceCapture:
            if args.mode == "missing_credentials":
                raise CredentialVaultError("MSG-ACC-04")
            item = km.KnowledgeItem(
                item_id=f"wake-{src_id}",
                kind="definition",
                authority="data_evidence",
                trust_level="verified",
                owner="system",
                subject="wake catch-up",
                scope={"source_id": src_id},
                content={"text": f"Refreshed {src_id} on wake", "row": {"fact": f"Refreshed {src_id} on wake"}},
                source=km.ItemSource(kind="sql", locator=src_id),
                provenance=km.Provenance(item_sha256="a" * 64),
                version=1,
            )
            return coord.build_capture(src_id, [item], f"wm-wake-{src_id}", f"cur-wake-{src_id}", complete=True)

        res = rs.run_startup_or_wake(store_root, source_runner=_runner, config_service=svc)
        payload = {
            "host_mode": res.host_mode,
            "deployment_mode": res.deployment_mode,
            "coalesced_sources": list(res.coalesced_sources),
            "active_generation": store.active_generation(),
            "states": {
                k: {
                    "status": v.status,
                    "missed_count": v.missed_count,
                    "last_error_id": v.last_error_id,
                    "last_run_at": v.last_run_at,
                    "next_due_at": v.next_due_at,
                }
                for k, v in res.states.items()
            },
        }
        Path(args.out).write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
