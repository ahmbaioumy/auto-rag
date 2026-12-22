"""G5 refresh coordinator, completeness, freshness policy, ACL store, and answer handoff."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import uuid
from contextlib import closing, nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Collection, Mapping, Sequence

from autorag.engine import discovery
from autorag.engine import knowledge_import as ki
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_store as ks
from autorag.engine import refresh_contract as rc
from autorag.engine import sensitive
from autorag.engine.config import ConfigError, ConfigService, EngineConfig, get_engine_setting, get_message

_SNAPSHOTS_FILE_NAME = "source_snapshots.json"
_DISCOVERY_SNAPSHOT_NAME = "snapshot.json"
_HIDDEN_NAMES_NAME = "hidden_names.json"
_RUN_FAILED = "failed"
_DEFAULT_ACL_VERSION = "v0"
_MSG_PRIVACY = "MSG-PRV-01"
_UNSET = object()


@dataclass(frozen=True)
class AnswerResponse:
    """Result returned by AnswerOrchestrator.answer."""

    allowed: bool
    answer: str
    evidence_ids: tuple[str, ...]
    message_id: str | None
    from_cache: bool
    historical_label: str | None
    handoff: rc.AnswerHandoff | None


def redact_answer_text(text: str, hidden_names: Collection[str]) -> str:
    """Redact hidden names from rendered answer text using km.redact_hidden plus substring fallback."""
    redacted = km.redact_hidden(text, hidden_names)
    for raw_name in sorted((str(n).strip() for n in hidden_names if str(n).strip()), key=len, reverse=True):
        if raw_name.casefold() in redacted.casefold():
            redacted = re.sub(re.escape(raw_name), "(hidden field)", redacted, flags=re.IGNORECASE)
    return redacted


def _hidden_names_digest(mask_enabled: bool, hidden_names: Collection[str]) -> str:
    if not mask_enabled or not hidden_names:
        return ""
    canonical = "\n".join(sorted(str(n) for n in hidden_names))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def is_english_question(question: str) -> bool:
    """Return True when question contains only ASCII English characters."""
    stripped = question.strip()
    if not stripped:
        return False
    max_cp = int(get_engine_setting("refresh_capture", "ascii_max_codepoint"))
    return all(ord(ch) <= max_cp for ch in stripped)


class AclStore:
    """Independent durable ACL store (outside rollbackable KnowledgeStore generations)."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    def coordination_lock(self) -> threading.RLock:
        """Return re-entrant lock coordinating ACL mutations with release/cache-commit."""
        return self._lock

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path, isolation_level=None)

    def _init_db(self) -> None:
        with self._lock, closing(self._conn()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS acl_grants("
                "principal_id TEXT NOT NULL, resource_id TEXT NOT NULL, "
                "PRIMARY KEY(principal_id, resource_id))"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS acl_roles("
                "principal_id TEXT NOT NULL, role_name TEXT NOT NULL, "
                "PRIMARY KEY(principal_id, role_name))"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS acl_meta("
                "id INTEGER PRIMARY KEY CHECK (id = 1), version INTEGER NOT NULL)"
            )
            conn.execute(
                "INSERT OR IGNORE INTO acl_meta(id, version) VALUES (1, 0)"
            )
            conn.execute("COMMIT")

    def _bump_version(self, conn: sqlite3.Connection) -> None:
        conn.execute("UPDATE acl_meta SET version = version + 1 WHERE id = 1")

    def current_version(self) -> str:
        with self._lock, closing(self._conn()) as conn:
            row = conn.execute("SELECT version FROM acl_meta WHERE id = 1").fetchone()
        return f"v{int(row[0])}" if row is not None else _DEFAULT_ACL_VERSION

    def grant(
        self,
        principal_id: str,
        roles: Sequence[str],
        resource_ids: Sequence[str],
    ) -> str:
        with self._lock, closing(self._conn()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            for role in roles:
                conn.execute(
                    "INSERT OR IGNORE INTO acl_roles(principal_id, role_name) VALUES (?, ?)",
                    (principal_id, role),
                )
            for res_id in resource_ids:
                conn.execute(
                    "INSERT OR IGNORE INTO acl_grants(principal_id, resource_id) VALUES (?, ?)",
                    (principal_id, res_id),
                )
            self._bump_version(conn)
            row = conn.execute("SELECT version FROM acl_meta WHERE id = 1").fetchone()
            conn.execute("COMMIT")
        return f"v{int(row[0])}" if row is not None else _DEFAULT_ACL_VERSION

    def revoke(self, principal_id: str, resource_ids: Sequence[str]) -> str:
        with self._lock, closing(self._conn()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            for res_id in resource_ids:
                conn.execute(
                    "DELETE FROM acl_grants WHERE principal_id = ? AND resource_id = ?",
                    (principal_id, res_id),
                )
            self._bump_version(conn)
            row = conn.execute("SELECT version FROM acl_meta WHERE id = 1").fetchone()
            conn.execute("COMMIT")
        return f"v{int(row[0])}" if row is not None else _DEFAULT_ACL_VERSION

    def sync_from_records(self, records: Sequence[Mapping[str, Any]]) -> str:
        """Apply authoritative ACL records (from an external ACL source) atomically."""
        with self._lock, closing(self._conn()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            for rec in records:
                principal_id = str(rec["principal_id"])
                role_name = str(rec.get("role_name") or "").strip()
                resource_id = str(rec["resource_id"])
                allowed = bool(rec.get("allowed"))
                if role_name:
                    conn.execute(
                        "INSERT OR IGNORE INTO acl_roles(principal_id, role_name) VALUES (?, ?)",
                        (principal_id, role_name),
                    )
                if allowed:
                    conn.execute(
                        "INSERT OR IGNORE INTO acl_grants(principal_id, resource_id) VALUES (?, ?)",
                        (principal_id, resource_id),
                    )
                else:
                    conn.execute(
                        "DELETE FROM acl_grants WHERE principal_id = ? AND resource_id = ?",
                        (principal_id, resource_id),
                    )
            self._bump_version(conn)
            row = conn.execute("SELECT version FROM acl_meta WHERE id = 1").fetchone()
            conn.execute("COMMIT")
        return f"v{int(row[0])}" if row is not None else _DEFAULT_ACL_VERSION

    def check(self, principal_id: str, resource_ids: Sequence[str]) -> rc.AuthorizationSnapshot:
        with self._lock, closing(self._conn()) as conn:
            ver_row = conn.execute("SELECT version FROM acl_meta WHERE id = 1").fetchone()
            acl_version = f"v{int(ver_row[0])}" if ver_row is not None else _DEFAULT_ACL_VERSION
            role_rows = conn.execute(
                "SELECT role_name FROM acl_roles WHERE principal_id = ? ORDER BY role_name",
                (principal_id,),
            ).fetchall()
            grant_rows = conn.execute(
                "SELECT resource_id FROM acl_grants WHERE principal_id = ?",
                (principal_id,),
            ).fetchall()
        roles = tuple(str(r[0]) for r in role_rows)
        granted = {str(r[0]) for r in grant_rows}
        # F1: explicit authorized source set required; empty resource_ids is never authorized.
        allowed = bool(resource_ids) and all(res_id in granted for res_id in resource_ids)
        return rc.AuthorizationSnapshot(
            principal_id=principal_id,
            effective_role_scope=roles,
            acl_version=acl_version,
            allowed=allowed,
        )


def sync_acl_from_sql(
    connector: Any,
    acl_store: AclStore,
    *,
    table: str = "dbo.g5_synthetic_acl",
) -> str:
    """Read authoritative ACL rows via ReadOnlySqlConnector and sync into AclStore."""
    rows = connector.execute_query(
        f"SELECT principal_id, role_name, resource_id, allowed FROM {table} ORDER BY principal_id, resource_id"
    )
    return acl_store.sync_from_records(rows)


class DefaultFreshnessPolicy:
    """Implements the frozen G5 freshness decision table (OD-05: latest always refused in POC)."""

    def evaluate(
        self,
        mode: rc.FreshnessMode,
        snapshot_at: datetime | None,
        now: datetime,
        max_age_hours: float,
    ) -> rc.FreshnessResult:
        sec_per_hour = float(get_engine_setting("refresh_capture", "seconds_per_hour"))
        age_hours: float | None = None
        if snapshot_at is not None:
            age_hours = (now - snapshot_at).total_seconds() / sec_per_hour

        if mode == rc.FreshnessMode.LATEST:
            return rc.FreshnessResult(rc.FreshnessDecision.REFUSE, snapshot_at, age_hours, "MSG-REF-01")

        if snapshot_at is None or age_hours is None:
            return rc.FreshnessResult(rc.FreshnessDecision.REFUSE, None, None, "MSG-REF-02")
        if age_hours < 0 or age_hours > max_age_hours:
            return rc.FreshnessResult(rc.FreshnessDecision.REFUSE, snapshot_at, age_hours, "MSG-REF-03")
        return rc.FreshnessResult(rc.FreshnessDecision.HISTORICAL, snapshot_at, age_hours, None)


class RefreshCoordinator:
    """Coordinates paginated source capture, completeness checks, and atomic publication."""

    def __init__(
        self,
        store: ks.KnowledgeStore,
        *,
        config_service: ConfigService | None = None,
    ) -> None:
        self.store = store
        self._config_service = config_service or ConfigService()

    def build_capture(
        self,
        source_id: str,
        items: Sequence[km.KnowledgeItem],
        watermark: str,
        cursor: str | None,
        *,
        complete: bool = True,
        snapshot_at: datetime | None | object = _UNSET,
    ) -> rc.SourceCapture:
        ts: datetime | None = datetime.now(timezone.utc) if snapshot_at is _UNSET else snapshot_at  # type: ignore[assignment]
        page = rc.CapturedPage(
            source_id=source_id,
            records=tuple(items),
            next_cursor=None,
            complete=complete,
        )
        return rc.SourceCapture(
            source_id=source_id,
            pages=(page,),
            cursor=rc.SourceCursor(source_id=source_id, cursor=cursor, watermark=watermark),
            completeness=rc.Completeness.COMPLETE if complete else rc.Completeness.INCOMPLETE,
            snapshot_at=ts,
        )

    def capture_paginated(
        self,
        source_id: str,
        fetch_page: Callable[[str | None], rc.CapturedPage],
        cursor: str | None = None,
        *,
        max_pages: int | None = None,
        max_records: int | None = None,
        snapshot_at: datetime | None | object = _UNSET,
    ) -> rc.SourceCapture:
        cfg = self._config_service.load()
        page_limit = int(max_pages) if max_pages is not None else int(cfg.get("refresh_capture.default_max_pages"))
        rec_limit = int(max_records) if max_records is not None else int(cfg.get("refresh_capture.default_max_records"))
        pages: list[rc.CapturedPage] = []
        total_records = 0
        cur = cursor
        last_cursor = cursor

        while True:
            if len(pages) >= page_limit:
                return rc.SourceCapture(
                    source_id=source_id,
                    pages=tuple(pages),
                    cursor=rc.SourceCursor(source_id=source_id, cursor=cursor, watermark=None),
                    completeness=rc.Completeness.INCOMPLETE,
                    snapshot_at=None,
                )
            try:
                page = fetch_page(cur)
            except Exception:
                return rc.SourceCapture(
                    source_id=source_id,
                    pages=tuple(pages),
                    cursor=rc.SourceCursor(source_id=source_id, cursor=cursor, watermark=None),
                    completeness=rc.Completeness.INCOMPLETE,
                    snapshot_at=None,
                )
            pages.append(page)
            total_records += len(page.records)
            if total_records > rec_limit:
                return rc.SourceCapture(
                    source_id=source_id,
                    pages=tuple(pages),
                    cursor=rc.SourceCursor(source_id=source_id, cursor=cursor, watermark=None),
                    completeness=rc.Completeness.INCOMPLETE,
                    snapshot_at=None,
                )
            if page.next_cursor is None:
                if not page.complete:
                    return rc.SourceCapture(
                        source_id=source_id,
                        pages=tuple(pages),
                        cursor=rc.SourceCursor(source_id=source_id, cursor=cursor, watermark=None),
                        completeness=rc.Completeness.INCOMPLETE,
                        snapshot_at=None,
                    )
                break
            last_cursor = page.next_cursor
            cur = page.next_cursor

        ts: datetime | None = datetime.now(timezone.utc) if snapshot_at is _UNSET else snapshot_at  # type: ignore[assignment]
        return rc.SourceCapture(
            source_id=source_id,
            pages=tuple(pages),
            cursor=rc.SourceCursor(source_id=source_id, cursor=last_cursor, watermark=last_cursor),
            completeness=rc.Completeness.COMPLETE,
            snapshot_at=ts,
        )

    def capture_sql_keyset(
        self,
        source_id: str,
        connector: Any,
        *,
        table: str,
        columns: Sequence[str],
        key_column: str,
        row_to_item: Callable[[Mapping[str, Any]], km.KnowledgeItem],
        watermark_fn: Callable[[Sequence[Mapping[str, Any]]], str],
        page_size: int | None = None,
        max_pages: int | None = None,
        max_records: int | None = None,
        snapshot_at: datetime | None | object = _UNSET,
    ) -> rc.SourceCapture:
        """Capture a SQL table using keyset pagination with limit+1 truncation detection."""
        cfg = self._config_service.load()
        eff_page_size = int(page_size) if page_size is not None else int(cfg.get("refresh_capture.default_sql_page_size"))
        lookahead = int(cfg.get("refresh_capture.lookahead_rows"))
        if eff_page_size < lookahead:
            raise ConfigError(get_message("MSG-CFG-24", setting_path="refresh_capture.default_sql_page_size"))
        conn_cfg = getattr(connector, "_config", None)
        raw_cap = conn_cfg.get("sources.max_rows_per_query") if callable(getattr(conn_cfg, "get", None)) else cfg.get("sources.max_rows_per_query")
        connector_cap = int(raw_cap)
        max_uncapped_page = connector_cap - lookahead
        if max_uncapped_page < 1:
            return rc.SourceCapture(
                source_id=source_id,
                pages=(),
                cursor=rc.SourceCursor(source_id=source_id, cursor=None, watermark=None),
                completeness=rc.Completeness.INCOMPLETE,
                snapshot_at=None,
            )
        eff_page_size = min(eff_page_size, max_uncapped_page)
        col_list = ", ".join(columns)
        all_rows: list[Mapping[str, Any]] = []
        fetch_limit = eff_page_size + lookahead
        dialect = getattr(connector, "_dialect", "sqlite")

        def _fetch(cur: str | None) -> rc.CapturedPage:
            if cur is None:
                if dialect == "tsql":
                    sql = f"SELECT TOP {fetch_limit} {col_list} FROM {table} ORDER BY {key_column}"
                else:
                    sql = f"SELECT {col_list} FROM {table} ORDER BY {key_column} LIMIT {fetch_limit}"
                rows = connector.execute_query(sql)
            else:
                if dialect == "tsql":
                    sql = (
                        f"SELECT TOP {fetch_limit} {col_list} FROM {table} "
                        f"WHERE {key_column} > :after_key ORDER BY {key_column}"
                    )
                else:
                    sql = (
                        f"SELECT {col_list} FROM {table} "
                        f"WHERE {key_column} > :after_key ORDER BY {key_column} LIMIT {fetch_limit}"
                    )
                rows = connector.execute_query(sql, {"after_key": int(cur) if str(cur).isdigit() else cur})

            has_more = len(rows) > eff_page_size
            if not has_more and len(rows) >= connector_cap:
                return rc.CapturedPage(
                    source_id=source_id,
                    records=(),
                    next_cursor=None,
                    complete=False,
                )
            page_rows = rows[:eff_page_size]
            all_rows.extend(page_rows)
            items = tuple(row_to_item(r) for r in page_rows)
            next_cur = str(page_rows[-1][key_column]) if has_more and page_rows else None
            return rc.CapturedPage(
                source_id=source_id,
                records=items,
                next_cursor=next_cur,
                complete=not has_more,
            )

        cap = self.capture_paginated(
            source_id,
            _fetch,
            max_pages=max_pages,
            max_records=max_records,
            snapshot_at=snapshot_at,
        )
        if cap.completeness != rc.Completeness.COMPLETE:
            return cap
        wm = watermark_fn(all_rows)
        cur_val = f"cur-{len(all_rows)}-{wm}"
        return rc.SourceCapture(
            source_id=cap.source_id,
            pages=cap.pages,
            cursor=rc.SourceCursor(source_id=source_id, cursor=cur_val, watermark=wm),
            completeness=rc.Completeness.COMPLETE,
            snapshot_at=cap.snapshot_at,
        )

    @staticmethod
    def _validate_capture(
        cap: rc.SourceCapture,
        *,
        max_pages: int,
        max_records: int,
    ) -> bool:
        if cap.completeness != rc.Completeness.COMPLETE:
            return False
        if cap.cursor.source_id != cap.source_id:
            return False
        if not cap.pages or len(cap.pages) > max_pages:
            return False
        total_records = 0
        for idx, page in enumerate(cap.pages):
            if page.source_id != cap.source_id:
                return False
            total_records += len(page.records)
            if total_records > max_records:
                return False
            for rec in page.records:
                if not isinstance(rec, km.KnowledgeItem):
                    return False
                if rec.scope.get("source_id") != cap.source_id:
                    return False
            is_last = idx == len(cap.pages) - 1
            if not is_last:
                if page.next_cursor is None or page.complete:
                    return False
            else:
                if page.next_cursor is not None or not page.complete:
                    return False
        return True

    def publish(self, captures: Sequence[rc.SourceCapture], run_id: str) -> rc.PublicationResult:
        cfg = self._config_service.load()
        page_limit = int(cfg.get("refresh_capture.default_max_pages"))
        rec_limit = int(cfg.get("refresh_capture.default_max_records"))
        if not captures or not all(self._validate_capture(c, max_pages=page_limit, max_records=rec_limit) for c in captures):
            self.store.record_refresh_run(run_id, _RUN_FAILED)
            return rc.PublicationResult(False, self.store.active_generation(), (), run_id)

        updated_ids = {c.source_id for c in captures}
        new_items: list[km.KnowledgeItem] = []
        for cap in captures:
            for page in cap.pages:
                for rec in page.records:
                    assert isinstance(rec, km.KnowledgeItem)
                    new_items.append(rec)

        def _merge_under_lock(
            existing_items: list[km.KnowledgeItem],
            existing_marks: dict[str, str],
            read_active_file: Callable[[str], bytes | None],
        ) -> tuple[dict[str, list[km.KnowledgeItem] | bytes], dict[str, str]]:
            preserved = [i for i in existing_items if i.scope.get("source_id") not in updated_ids]
            new_marks = dict(existing_marks)
            existing_snaps: dict[str, str] = {}
            raw_snap = read_active_file(_SNAPSHOTS_FILE_NAME)
            if raw_snap is not None:
                try:
                    loaded = json.loads(raw_snap.decode("utf-8"))
                    if isinstance(loaded, dict):
                        existing_snaps = {str(k): str(v) for k, v in loaded.items()}
                except Exception:
                    existing_snaps = {}
            new_snaps = dict(existing_snaps)
            for cap in captures:
                if cap.cursor.watermark is not None:
                    new_marks[cap.source_id] = cap.cursor.watermark
                if cap.snapshot_at is not None:
                    new_snaps[cap.source_id] = cap.snapshot_at.isoformat()
                else:
                    new_snaps.pop(cap.source_id, None)
            merged_items = preserved + new_items
            payload: dict[str, list[km.KnowledgeItem] | bytes] = {
                ks.ITEMS_FILE_NAME: merged_items,
                _SNAPSHOTS_FILE_NAME: json.dumps(new_snaps, sort_keys=True).encode("utf-8"),
            }
            for carried in (_DISCOVERY_SNAPSHOT_NAME, _HIDDEN_NAMES_NAME):
                carried_bytes = read_active_file(carried)
                if carried_bytes is not None:
                    if carried == _HIDDEN_NAMES_NAME:
                        loaded_names = json.loads(carried_bytes.decode("utf-8"))
                        if not isinstance(loaded_names, list):
                            raise ks.StoreRefusedError(_MSG_PRIVACY)
                    else:
                        discovery.read_snapshot(carried_bytes)
                    payload[carried] = carried_bytes
            return payload, new_marks

        cursors = [c.cursor for c in captures]
        try:
            pub = self.store.publish(
                {},
                _merge=_merge_under_lock,
                source_cursors=cursors,
                run_id=run_id,
            )
        except (ks.StoreRefusedError, OSError, ValueError) as exc:
            self.store.record_refresh_run(run_id, _RUN_FAILED)
            msg_id = exc.message_id if isinstance(exc, ks.StoreRefusedError) and exc.message_id else "MSG-PRV-01"
            return rc.PublicationResult(False, self.store.active_generation(), (), run_id, message_id=msg_id)
        return rc.PublicationResult(True, pub.gen_id, tuple(cursors), run_id)

    def catch_up_missed_runs(
        self,
        pending_sources: Sequence[str],
        runner: Callable[[str], rc.SourceCapture],
    ) -> dict[str, rc.PublicationResult]:
        unique_sources = list(dict.fromkeys(pending_sources))
        results: dict[str, rc.PublicationResult] = {}
        for src_id in unique_sources:
            run_id = f"catchup-{src_id}-{uuid.uuid4().hex[:8]}"
            try:
                capture = runner(src_id)
            except Exception:
                self.store.record_refresh_run(run_id, _RUN_FAILED)
                results[src_id] = rc.PublicationResult(False, self.store.active_generation(), (), run_id)
                continue
            results[src_id] = self.publish([capture], run_id)
        return results


class AnswerOrchestrator:
    """Implements AnswerEntrypoint, GenerationPinner, warm cache, and pre-release ACL re-check."""

    def __init__(
        self,
        store: ks.KnowledgeStore,
        acl: AclStore,
        *,
        freshness_policy: DefaultFreshnessPolicy | None = None,
        config_service: ConfigService | None = None,
        hidden_names_loader: Callable[[EngineConfig, ks.Reader | None], Collection[str]] | None = None,
    ) -> None:
        self.store = store
        self.acl = acl
        self.freshness_policy = freshness_policy or DefaultFreshnessPolicy()
        self._config_service = config_service or ConfigService()
        self._hidden_names_loader = hidden_names_loader
        self._cache: dict[rc.CacheIdentity, AnswerResponse] = {}
        self._cache_lock = threading.Lock()

    @staticmethod
    def _source_customer_classification(
        policy: sensitive.SensitivePolicy,
        snapshot: discovery.Snapshot | None,
        items: Sequence[km.KnowledgeItem],
        source_ids: Collection[str],
        covered_source_ids: Collection[str] = (),
    ) -> dict[str, tuple[str, frozenset[str]]]:
        """Classify each requested source as has-fields, clean, or unknown.

        A discovery snapshot has no source identifier in its schema, so it can
        prove coverage only for a single-source request. Incomplete discovery
        is unknown; a caller or loader cannot turn it into clean.
        """
        targets = {str(src) for src in source_ids if str(src).strip()}
        if not targets:
            return {}
        detected: dict[str, set[str]] = {src: set() for src in targets}
        for item in items:
            src = str(item.scope.get("source_id") or "")
            if src not in targets:
                continue
            if not item.usable and item.unusable_reason == get_message(ki.MSG_HIDDEN):
                detected[src].add(str(item.scope.get("column") or item.subject or ""))
            for key in ("field", "fields", "column", "columns", "measure", "dimension", "dimensions"):
                val = item.scope.get(key)
                if val and policy.name_match(str(val)):
                    detected[src].add(str(val))
            content = item.content
            if content.get("sensitive") is True or content.get("hidden_refs"):
                detected[src].update(str(v) for v in content.get("hidden_refs", ()) if v)
            for key in ("field", "column", "measure_ref"):
                val = content.get(key)
                if val and policy.name_match(str(val)):
                    detected[src].add(str(val))
            for key in ("fields", "columns", "dimensions", "keys"):
                seq = content.get(key)
                if isinstance(seq, (list, tuple)):
                    for entry in seq:
                        if isinstance(entry, Mapping):
                            if entry.get("sensitive") is True:
                                detected[src].add(str(entry.get("name") or entry.get("column") or entry.get("field") or ""))
                            name = entry.get("name") or entry.get("column") or entry.get("field")
                            if name and policy.name_match(str(name)):
                                detected[src].add(str(name))
                        elif entry is not None and policy.name_match(str(entry)):
                            detected[src].add(str(entry))
            schema = content.get("schema")
            if isinstance(schema, Mapping):
                for col_name, col_meta in schema.items():
                    if policy.name_match(str(col_name)):
                        detected[src].add(str(col_name))
                    if isinstance(col_meta, Mapping) and col_meta.get("sensitive") is True:
                        detected[src].add(str(col_name))

        snapshot_valid = False
        snapshot_fields: set[str] = set()
        covered = {str(src) for src in covered_source_ids}
        blocking_spots = {"not_checked", "limit_reached", "scan_possibly_incomplete", "catalog_query_denied"}
        if snapshot is not None and len(targets) == 1 and covered == targets and not any(
            spot.reason_id in blocking_spots for spot in snapshot.blind_spots
        ):
            cols = [col for table in snapshot.tables for col in table.columns]
            snapshot_valid = bool(cols) and all(col.checked and not col.unreadable for col in cols)
            snapshot_fields = {
                str(col.name) for col in cols if col.sensitive or policy.name_match(col.name)
            }
        result: dict[str, tuple[str, frozenset[str]]] = {}
        for src in targets:
            fields = set(detected[src])
            if snapshot_valid:
                fields.update(snapshot_fields)
                result[src] = ("has" if fields else "clean", frozenset(fields))
            elif fields:
                result[src] = ("has", frozenset(fields))
            else:
                result[src] = ("unknown", frozenset())
        return result

    def _resolve_hidden_names(
        self,
        cfg: EngineConfig,
        reader: ks.Reader | None,
        caller_hidden_names: Collection[str],
        *,
        items: Sequence[km.KnowledgeItem] = (),
        source_ids: Collection[str] = (),
    ) -> frozenset[str]:
        caller_set = {str(n) for n in caller_hidden_names if str(n).strip()}
        policy = sensitive.build_policy(cfg, self._config_service)
        snapshot: discovery.Snapshot | None = None
        covered_source_ids: set[str] = set()
        pack_names: set[str] = set()
        if reader is not None:
            gen_dir = reader._store.gen_dir(reader.gen_id)  # noqa: SLF001
            manifest = json.loads((gen_dir / ks.MANIFEST_NAME).read_text(encoding="utf-8"))
            listed = set(manifest.get("files", {}))
            if _DISCOVERY_SNAPSHOT_NAME in listed or (gen_dir / _DISCOVERY_SNAPSHOT_NAME).exists():
                snapshot = discovery.read_snapshot(reader.read_file(_DISCOVERY_SNAPSHOT_NAME))
            if _SNAPSHOTS_FILE_NAME in listed or (gen_dir / _SNAPSHOTS_FILE_NAME).exists():
                try:
                    raw_sources = json.loads(reader.read_file(_SNAPSHOTS_FILE_NAME).decode("utf-8"))
                    if isinstance(raw_sources, dict):
                        covered_source_ids = {str(src) for src in raw_sources if raw_sources[src] is not None}
                except Exception:
                    covered_source_ids = set()
            has_hide_list_file = _HIDDEN_NAMES_NAME in listed or (gen_dir / _HIDDEN_NAMES_NAME).exists()
            if has_hide_list_file:
                loaded_json = json.loads(reader.read_file(_HIDDEN_NAMES_NAME).decode("utf-8"))
                if not isinstance(loaded_json, list):
                    raise ValueError(get_message("MSG-PRV-01"))
                pack_names.update(str(n) for n in loaded_json if str(n).strip())
        if self._hidden_names_loader is not None:
            loaded = {str(n) for n in self._hidden_names_loader(cfg, reader) if str(n).strip()}
            classifications = self._source_customer_classification(policy, snapshot, items, source_ids, covered_source_ids)
            effective = loaded | caller_set
            if not classifications or any(status == "unknown" or (status == "has" and not fields) or
                   (status == "has" and not all(any(km.normalize_hidden_name(n) == km.normalize_hidden_name(f) for n in effective) for f in fields))
                   for status, fields in classifications.values()):
                raise ValueError(get_message("MSG-PRV-01"))
            return frozenset(effective)
        classifications = self._source_customer_classification(policy, snapshot, items, source_ids, covered_source_ids)
        configured = set(ki.hidden_names(cfg, snapshot))
        effective = configured | pack_names | caller_set
        if not classifications or any(status == "unknown" or (status == "has" and (not fields or not all(
            any(km.normalize_hidden_name(n) == km.normalize_hidden_name(f) for n in effective) for f in fields
        ))) for status, fields in classifications.values()):
            raise ValueError(get_message("MSG-PRV-01"))
        return frozenset(effective)

    def pin(self, generation: int | None) -> rc.GenerationPin:
        active = generation if generation is not None else (self.store.active_generation() or 0)
        return rc.GenerationPin(generation=active, token=uuid.uuid4().hex)

    @staticmethod
    def _read_snapshots_from_reader(reader: ks.Reader | None) -> dict[str, datetime]:
        if reader is None:
            return {}
        try:
            raw = reader.read_file(_SNAPSHOTS_FILE_NAME)
            loaded = json.loads(raw.decode("utf-8"))
            return {str(k): datetime.fromisoformat(str(v)) for k, v in loaded.items() if v is not None}
        except Exception:
            return {}

    @staticmethod
    def _resolve_max_age_hours(
        cfg: EngineConfig,
        source_id: str,
        *,
        source_kind: str = "sql",
    ) -> float:
        overrides = cfg.get("refresh.per_source_overrides") or []
        for entry in overrides:
            if isinstance(entry, Mapping) and entry.get("source_id") == source_id:
                val = entry.get("max_age_hours")
                if val is not None:
                    return float(val)
        if source_kind == "documents":
            return float(cfg.get("refresh.documents_max_age_hours"))
        return float(cfg.get("refresh.sql_max_age_hours"))

    def _prepare_with_reader(
        self,
        reader: ks.Reader | None,
        question: str,
        principal_id: str,
        *,
        source_ids: Sequence[str] = (),
        required_sources: Sequence[str] | None = None,
        mode: rc.FreshnessMode = rc.FreshnessMode.HISTORICAL,
        now: datetime | None = None,
        max_age_hours: float | None = None,
        hidden_names: Collection[str] = (),
        trace: list[str] | None = None,
    ) -> tuple[rc.AnswerHandoff | None, list[km.KnowledgeItem], set[str], str | None, str | None, bool, frozenset[str]]:
        if trace is not None:
            trace.append("acl_check")
        auth = self.acl.check(principal_id, source_ids)
        gen_id = reader.gen_id if reader is not None else 0
        pin = rc.GenerationPin(generation=gen_id, token=uuid.uuid4().hex)
        marks = self.store.watermarks(gen_id) if gen_id else {}
        relevant_marks = tuple(sorted((k, v) for k, v in marks.items() if k in source_ids)) if source_ids else ()
        snaps = self._read_snapshots_from_reader(reader)
        items = reader.read_items() if reader is not None else []
        source_kinds = {
            str(i.scope.get("source_id")): i.source.kind
            for i in items
            if i.scope.get("source_id")
        }

        try:
            cfg = self._config_service.load()
            mask_enabled = bool(cfg.get("privacy.mask_customer_data"))
            effective_hidden = (
                self._resolve_hidden_names(cfg, reader, hidden_names, items=items, source_ids=source_ids)
                if mask_enabled
                else frozenset(str(n) for n in hidden_names if str(n).strip())
            )
        except Exception:
            return None, items, set(), None, "MSG-PRV-01", True, frozenset()

        eval_now = now or datetime.now(timezone.utc)

        freshness_pairs: list[tuple[str, rc.FreshnessResult]] = []
        for src_id in source_ids:
            age_limit = (
                float(max_age_hours)
                if max_age_hours is not None
                else self._resolve_max_age_hours(cfg, src_id, source_kind=source_kinds.get(src_id, "sql"))
            )
            freshness_pairs.append(
                (src_id, self.freshness_policy.evaluate(mode, snaps.get(src_id), eval_now, age_limit))
            )

        req_set = set(required_sources) if required_sources is not None else set(source_ids)
        allowed_sources: set[str] = set()
        hist_labels: list[str] = []
        req_refuse_msg: str | None = None
        any_refuse_msg: str | None = None
        for src_id, fres in freshness_pairs:
            if fres.decision == rc.FreshnessDecision.REFUSE:
                if any_refuse_msg is None:
                    any_refuse_msg = fres.message_id
                if src_id in req_set and req_refuse_msg is None:
                    req_refuse_msg = fres.message_id
            else:
                allowed_sources.add(src_id)
                if fres.decision == rc.FreshnessDecision.HISTORICAL and fres.snapshot_at is not None and fres.age_hours is not None:
                    hist_labels.append(f"{src_id}@{fres.snapshot_at.isoformat()} (age={fres.age_hours:.2f}h)")

        hist_label = ", ".join(hist_labels) if hist_labels else None
        cache_id = rc.CacheIdentity(
            question=question,
            principal_id=principal_id,
            effective_role_scope=auth.effective_role_scope,
            knowledge_generation=pin.generation,
            acl_version=auth.acl_version,
            source_watermarks=relevant_marks,
            mode=mode.value,
            approved_sources=tuple(sorted(allowed_sources)),
            mask_enabled=mask_enabled,
            hidden_names_key=_hidden_names_digest(mask_enabled, effective_hidden),
        )
        handoff = rc.AnswerHandoff(
            question=question,
            principal_id=principal_id,
            authorization=auth,
            pin=pin,
            source_watermarks=relevant_marks,
            cache_identity=cache_id,
            freshness=tuple(freshness_pairs),
        )
        blocked_msg = req_refuse_msg or (any_refuse_msg if not allowed_sources else None)
        return handoff, items, allowed_sources, hist_label, blocked_msg, mask_enabled, effective_hidden

    def prepare(
        self,
        question: str,
        principal_id: str,
        *,
        source_ids: Sequence[str] = (),
        required_sources: Sequence[str] | None = None,
        mode: rc.FreshnessMode = rc.FreshnessMode.HISTORICAL,
        now: datetime | None = None,
        max_age_hours: float | None = None,
        hidden_names: Collection[str] = (),
        trace: list[str] | None = None,
    ) -> rc.AnswerHandoff:
        active = self.store.active_generation()
        ctx = self.store.reader_for(active) if active is not None else nullcontext(None)
        with ctx as reader:
            handoff, _, _, _, blocked_msg, _, _ = self._prepare_with_reader(
                reader,
                question,
                principal_id,
                source_ids=source_ids,
                required_sources=required_sources,
                mode=mode,
                now=now,
                max_age_hours=max_age_hours,
                hidden_names=hidden_names,
                trace=trace,
            )
            if handoff is None:
                raise RuntimeError(get_message(blocked_msg or "MSG-PRV-01"))
            return handoff

    def recheck_before_release(
        self,
        handoff: rc.AnswerHandoff,
        resource_ids: Sequence[str] = (),
    ) -> rc.AuthorizationSnapshot:
        targets = tuple(resource_ids) if resource_ids else tuple(src for src, _ in handoff.freshness)
        current = self.acl.check(handoff.principal_id, targets)
        unchanged = current.allowed and current.acl_version == handoff.authorization.acl_version
        return rc.AuthorizationSnapshot(
            principal_id=current.principal_id,
            effective_role_scope=current.effective_role_scope,
            acl_version=current.acl_version,
            allowed=unchanged,
        )

    @staticmethod
    def _mask_outputs(
        answer_text: str,
        evidence_ids: tuple[str, ...],
        hist_label: str | None,
        *,
        mask_enabled: bool,
        hidden_names: Collection[str],
    ) -> tuple[str, tuple[str, ...], str | None]:
        if not mask_enabled:
            return answer_text, evidence_ids, hist_label
        masked_answer = redact_answer_text(answer_text, hidden_names)
        masked_ev = tuple(redact_answer_text(eid, hidden_names) for eid in evidence_ids)
        masked_hist = redact_answer_text(hist_label, hidden_names) if hist_label is not None else None
        return masked_answer, masked_ev, masked_hist

    def answer(
        self,
        question: str,
        principal_id: str,
        *,
        source_ids: Sequence[str] = (),
        required_sources: Sequence[str] | None = None,
        mode: rc.FreshnessMode = rc.FreshnessMode.HISTORICAL,
        now: datetime | None = None,
        max_age_hours: float | None = None,
        hidden_names: Collection[str] = (),
        trace: list[str] | None = None,
        on_before_release: Callable[[], None] | None = None,
        on_after_final_check: Callable[[], None] | None = None,
    ) -> AnswerResponse:
        if not is_english_question(question):
            return AnswerResponse(False, "", (), "MSG-SEM-05", False, None, None)

        active = self.store.active_generation()
        ctx = self.store.reader_for(active) if active is not None else nullcontext(None)
        with ctx as reader:
            handoff, pinned_items, allowed_sources, hist_label, blocked_msg, mask_enabled, effective_hidden = self._prepare_with_reader(
                reader,
                question,
                principal_id,
                source_ids=source_ids,
                required_sources=required_sources,
                mode=mode,
                now=now,
                max_age_hours=max_age_hours,
                hidden_names=hidden_names,
                trace=trace,
            )
            if handoff is None:
                return AnswerResponse(False, "", (), blocked_msg or "MSG-PRV-01", False, None, None)

            if not handoff.authorization.allowed:
                return AnswerResponse(False, "", (), "MSG-ACL-01", False, None, handoff)

            if blocked_msg is not None or not allowed_sources:
                return AnswerResponse(False, "", (), blocked_msg or "MSG-REF-03", False, None, handoff)

            if trace is not None:
                trace.append("cache_lookup")
            with self._cache_lock:
                cached = self._cache.get(handoff.cache_identity)
            if cached is not None:
                fresh_map = dict(handoff.freshness)
                all_still_fresh = all(
                    fresh_map.get(src) is not None and fresh_map[src].decision != rc.FreshnessDecision.REFUSE
                    for src in handoff.cache_identity.approved_sources
                )
                if all_still_fresh:
                    with self.acl.coordination_lock():
                        recheck = self.recheck_before_release(handoff, tuple(allowed_sources))
                        if not recheck.allowed:
                            return AnswerResponse(False, "", (), "MSG-ACL-02", False, None, handoff)
                        m_ans, m_ev, m_hist = self._mask_outputs(
                            cached.answer,
                            cached.evidence_ids,
                            hist_label,
                            mask_enabled=mask_enabled,
                            hidden_names=effective_hidden,
                        )
                        return AnswerResponse(cached.allowed, m_ans, m_ev, cached.message_id, True, m_hist, handoff)

            if trace is not None:
                trace.append("retrieval")
            items = [i for i in pinned_items if i.scope.get("source_id") in allowed_sources]

        if on_before_release is not None:
            on_before_release()

        recheck = self.recheck_before_release(handoff, tuple(allowed_sources))
        if not recheck.allowed:
            return AnswerResponse(False, "", (), "MSG-ACL-02", False, None, handoff)

        if on_after_final_check is not None:
            on_after_final_check()

        rendered = "; ".join(str(i.content.get("text", "")) for i in items)
        ev_ids = tuple(i.item_id for i in items)
        m_ans, m_ev, m_hist = self._mask_outputs(
            rendered,
            ev_ids,
            hist_label,
            mask_enabled=mask_enabled,
            hidden_names=effective_hidden,
        )
        with self.acl.coordination_lock(), self._cache_lock:
            final_check = self.recheck_before_release(handoff, tuple(allowed_sources))
            if not final_check.allowed:
                return AnswerResponse(False, "", (), "MSG-ACL-02", False, None, handoff)
            resp = AnswerResponse(True, m_ans, m_ev, None, False, m_hist, handoff)
            self._cache[handoff.cache_identity] = resp
            return resp
