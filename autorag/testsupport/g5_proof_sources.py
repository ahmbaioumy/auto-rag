"""Test/proof-only source runner for the G5 refresh checks (NOT part of the engine, NOT a production path).

The engine has no table names and no default runner. A test or proof that needs a runner builds it here and
passes it to `refresh_scheduler.run_startup_or_wake(source_runner=...)`. Table names are required arguments.
Items are built with `km.build_item`: a real content hash, trust level "inferred" (machine-read evidence).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from autorag.engine import egress_guard as eg
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_refresh as kr
from autorag.engine import knowledge_store as ks
from autorag.engine import refresh_contract as rc
from autorag.engine import refresh_scheduler as rs
from autorag.engine.config import ConfigService
from autorag.engine.sql_connector import CredentialVaultError, ReadOnlySqlConnector

_MSG_ACC_04 = "MSG-ACC-04"
_ROW_HASH_SOURCE = "computed"
_TRUST = "inferred"
_AUTHORITY = "data_evidence"


def _canonical_row_sha256(row: Mapping[str, Any]) -> str:
    body = json.dumps({str(k): str(v) for k, v in sorted(row.items())}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def proof_item(
    *,
    item_id: str,
    source_id: str,
    text: str,
    row: Mapping[str, Any],
    subject: str | None = None,
    extra_content: Mapping[str, Any] | None = None,
) -> km.KnowledgeItem:
    """One evidence item with honest origin: hash from `build_item`, input hash of the (cleaned) row, trust 'inferred'."""
    content: dict[str, Any] = {"text": text}
    if extra_content:
        content.update(extra_content)
    return km.build_item(
        item_id=item_id,
        kind="definition",
        subject=subject if subject is not None else source_id,
        scope={"source_id": source_id},
        effective_from=None,
        effective_to=None,
        grain=km.Grain(),
        additivity=None,
        authority=_AUTHORITY,
        owner="system",
        trust_level=_TRUST,
        source=km.ItemSource(kind="sql", locator=source_id),
        inputs=[(f"{source_id}:{item_id}", _canonical_row_sha256(row), _ROW_HASH_SOURCE)],
        content=content,
        version=1,
    )


def make_facts_source_runner(
    coord: kr.RefreshCoordinator,
    svc: ConfigService,
    *,
    sqlite_table: str,
    sql_server_table: str,
    key_column: str,
    text_column: str,
    watermark_column: str,
    keyring_service: Callable[[Mapping[str, Any]], str] | None = None,
) -> Callable[[str], rc.SourceCapture]:
    """Runner for one proof table per connection. Credentials from the OS keyring; names given by the caller."""
    import keyring

    columns = (key_column, text_column, watermark_column)

    def _run(src_id: str) -> rc.SourceCapture:
        cfg = svc.load()
        conns = cfg.get("sources.sql_connections") or []
        match = next(
            (c for c in conns if isinstance(c, dict) and (c.get("id") == src_id or c.get("name") == src_id)),
            None,
        )
        if match is None:
            raise CredentialVaultError(_MSG_ACC_04)
        username = str(match.get("username") or "").strip()
        if not username:
            raise CredentialVaultError(_MSG_ACC_04)
        service_name = (
            keyring_service(match) if keyring_service is not None else f"AutoRAG:{match.get('server')}:{match.get('database')}"
        )
        try:
            password = keyring.get_password(service_name, username)
        except Exception as exc:
            raise CredentialVaultError(_MSG_ACC_04) from exc
        if not password:
            raise CredentialVaultError(_MSG_ACC_04)

        def _row_to_item(_table: str) -> Callable[[Mapping[str, Any]], km.KnowledgeItem]:
            return lambda r: proof_item(
                item_id=f"sql-{r[key_column]}",
                source_id=src_id,
                text=str(r[text_column]),
                row=r,
            )

        def _wm(rows: Sequence[Mapping[str, Any]]) -> str:
            return "|".join(str(r[watermark_column]) for r in rows) if rows else "wm-empty"

        dialect = str(match.get("dialect") or "sql_server")
        guard = eg.EgressGuard.from_config(cfg, config_service=svc)
        if dialect == "sqlite":
            conn = ReadOnlySqlConnector.for_sqlite(
                db_path=str(match["database"]),
                allowed_tables=(sqlite_table,),
                config_service=svc,
                egress_guard=guard,
            )
            try:
                if not conn.test_connection().ok:
                    raise CredentialVaultError(_MSG_ACC_04)
                return coord.capture_sql_keyset(
                    src_id, conn, table=sqlite_table, columns=columns, key_column=key_column,
                    row_to_item=_row_to_item(sqlite_table), watermark_fn=_wm,
                )
            finally:
                conn.close()

        host = str(match["server"])
        port = int(match.get("port") or cfg.get("sources.port"))
        cafile = Path(str(match.get("tls_cafile") or ""))
        expected_host = str(match.get("expected_hostname") or host)
        guard.allow_loopback_port(port)
        bare = sql_server_table.split(".")[-1]
        with eg.LoopbackForwarder(host, port, config_service=svc, egress_guard=guard) as fwd:
            guard.allow_loopback_port(fwd.listen_port)
            conn = ReadOnlySqlConnector.for_sql_server(
                host=fwd.listen_host,
                port=fwd.listen_port,
                database=str(match["database"]),
                username=username,
                password=password,
                allowed_tables=(sql_server_table, bare),
                tls_cafile=cafile,
                expected_hostname=expected_host,
                config_service=svc,
                egress_guard=guard,
            )
            try:
                if not conn.test_connection().ok:
                    raise CredentialVaultError(_MSG_ACC_04)
                return coord.capture_sql_keyset(
                    src_id, conn, table=sql_server_table, columns=columns, key_column=key_column,
                    row_to_item=_row_to_item(sql_server_table), watermark_fn=_wm,
                )
            finally:
                conn.close()

    return _run


def sync_acl_from_sql_table(connector: Any, acl_store: kr.AclStore, *, table: str) -> str:
    """Proof-only: read access rows from a SQL table the proof built and sync them into AclStore (table is required)."""
    rows = connector.execute_query(
        f"SELECT principal_id, role_name, resource_id, allowed FROM {table} ORDER BY principal_id, resource_id"
    )
    return acl_store.sync_from_records(rows)


def run_startup_with_facts_runner(
    store_root: Path | str,
    svc: ConfigService,
    *,
    now: datetime | None = None,
    **runner_names: Any,
) -> rs.StartupCatchUpResult:
    """Proof-only: the startup/wake pass with the facts runner sharing the scheduler's coordinator.

    The engine entrypoint builds its coordinator inside; capture notes (hidden columns, discovery) live on that
    coordinator, so the runner must use the same one. Same steps as `refresh_scheduler.run_startup_or_wake`.
    """
    settings = replace(ks.StoreSettings.from_config(svc), store_folder=str(store_root))
    store = ks.KnowledgeStore(settings)
    coord = kr.RefreshCoordinator(store)
    sched = rs.RefreshScheduler(store, coord, config_service=svc)
    runner = make_facts_source_runner(coord, svc, **runner_names)
    return sched.on_startup_or_wake(runner, now=now)
