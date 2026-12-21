"""G5 refresh coordinator, completeness, freshness policy, ACL store, and answer handoff."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Collection, Sequence

from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_store as ks
from autorag.engine import refresh_contract as rc
from autorag.engine.config import ConfigService, get_engine_setting

_SNAPSHOTS_FILE_NAME = "source_snapshots.json"
_RUN_FAILED = "failed"
_DEFAULT_ACL_VERSION = "v0"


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
    """Redact hidden names from rendered answer text using km.redact_hidden."""
    return km.redact_hidden(text, hidden_names)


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
        self._lock = threading.Lock()
        self._init_db()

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
        if not resource_ids:
            allowed = bool(granted)
        else:
            allowed = all(res_id in granted for res_id in resource_ids)
        return rc.AuthorizationSnapshot(
            principal_id=principal_id,
            effective_role_scope=roles,
            acl_version=acl_version,
            allowed=allowed,
        )


class DefaultFreshnessPolicy:
    """Implements the frozen G5 freshness decision table."""

    def evaluate(
        self,
        mode: rc.FreshnessMode,
        snapshot_at: datetime | None,
        now: datetime,
        max_age_hours: float,
        *,
        live_confirmed: bool = False,
    ) -> rc.FreshnessResult:
        sec_per_hour = float(get_engine_setting("refresh_capture", "seconds_per_hour"))
        age_hours: float | None = None
        if snapshot_at is not None:
            age_hours = (now - snapshot_at).total_seconds() / sec_per_hour

        if mode == rc.FreshnessMode.LATEST:
            if live_confirmed:
                return rc.FreshnessResult(rc.FreshnessDecision.LIVE, snapshot_at, age_hours, None)
            return rc.FreshnessResult(rc.FreshnessDecision.REFUSE, snapshot_at, age_hours, "MSG-REF-01")

        if snapshot_at is None or age_hours is None:
            return rc.FreshnessResult(rc.FreshnessDecision.REFUSE, None, None, "MSG-REF-02")
        if age_hours < 0 or age_hours > max_age_hours:
            return rc.FreshnessResult(rc.FreshnessDecision.REFUSE, snapshot_at, age_hours, "MSG-REF-03")
        return rc.FreshnessResult(rc.FreshnessDecision.HISTORICAL, snapshot_at, age_hours, None)


class RefreshCoordinator:
    """Coordinates paginated source capture, completeness checks, and atomic publication."""

    def __init__(self, store: ks.KnowledgeStore) -> None:
        self.store = store
        self._snapshot_times: dict[str, datetime] = {}

    def build_capture(
        self,
        source_id: str,
        items: Sequence[km.KnowledgeItem],
        watermark: str,
        cursor: str | None,
        *,
        complete: bool = True,
        snapshot_at: datetime | None = None,
    ) -> rc.SourceCapture:
        ts = snapshot_at or datetime.now(timezone.utc)
        self._snapshot_times[source_id] = ts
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
        )

    def capture_paginated(
        self,
        source_id: str,
        fetch_page: Callable[[str | None], rc.CapturedPage],
        cursor: str | None = None,
        *,
        max_pages: int | None = None,
        max_records: int | None = None,
        snapshot_at: datetime | None = None,
    ) -> rc.SourceCapture:
        page_limit = int(max_pages) if max_pages is not None else int(get_engine_setting("refresh_capture", "default_max_pages"))
        rec_limit = int(max_records) if max_records is not None else int(get_engine_setting("refresh_capture", "default_max_records"))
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
                )
            try:
                page = fetch_page(cur)
            except Exception:
                return rc.SourceCapture(
                    source_id=source_id,
                    pages=tuple(pages),
                    cursor=rc.SourceCursor(source_id=source_id, cursor=cursor, watermark=None),
                    completeness=rc.Completeness.INCOMPLETE,
                )
            pages.append(page)
            total_records += len(page.records)
            if total_records > rec_limit:
                return rc.SourceCapture(
                    source_id=source_id,
                    pages=tuple(pages),
                    cursor=rc.SourceCursor(source_id=source_id, cursor=cursor, watermark=None),
                    completeness=rc.Completeness.INCOMPLETE,
                )
            if page.next_cursor is None:
                if not page.complete:
                    return rc.SourceCapture(
                        source_id=source_id,
                        pages=tuple(pages),
                        cursor=rc.SourceCursor(source_id=source_id, cursor=cursor, watermark=None),
                        completeness=rc.Completeness.INCOMPLETE,
                    )
                break
            last_cursor = page.next_cursor
            cur = page.next_cursor

        ts = snapshot_at or datetime.now(timezone.utc)
        self._snapshot_times[source_id] = ts
        return rc.SourceCapture(
            source_id=source_id,
            pages=tuple(pages),
            cursor=rc.SourceCursor(source_id=source_id, cursor=last_cursor, watermark=last_cursor),
            completeness=rc.Completeness.COMPLETE,
        )

    def _read_existing_state(self) -> tuple[list[km.KnowledgeItem], dict[str, str], dict[str, str]]:
        active = self.store.active_generation()
        if active is None:
            return [], {}, {}
        marks = self.store.watermarks(active)
        snapshots: dict[str, str] = {}
        with self.store.reader() as reader:
            items = reader.read_items()
            try:
                raw_snap = reader.read_file(_SNAPSHOTS_FILE_NAME)
                loaded = json.loads(raw_snap.decode("utf-8"))
                if isinstance(loaded, dict):
                    snapshots = {str(k): str(v) for k, v in loaded.items()}
            except Exception:
                snapshots = {}
        return items, marks, snapshots

    def publish(self, captures: Sequence[rc.SourceCapture], run_id: str) -> rc.PublicationResult:
        if not captures or any(c.completeness != rc.Completeness.COMPLETE for c in captures):
            self.store.record_refresh_run(run_id, _RUN_FAILED)
            return rc.PublicationResult(False, self.store.active_generation(), (), run_id)

        existing_items, existing_marks, existing_snaps = self._read_existing_state()
        updated_ids = {c.source_id for c in captures}
        preserved = [i for i in existing_items if i.scope.get("source_id") not in updated_ids]

        new_items: list[km.KnowledgeItem] = []
        new_marks = dict(existing_marks)
        new_snaps = dict(existing_snaps)
        for cap in captures:
            for page in cap.pages:
                for rec in page.records:
                    if isinstance(rec, km.KnowledgeItem):
                        new_items.append(rec)
            if cap.cursor.watermark is not None:
                new_marks[cap.source_id] = cap.cursor.watermark
            snap_dt = self._snapshot_times.get(cap.source_id) or datetime.now(timezone.utc)
            new_snaps[cap.source_id] = snap_dt.isoformat()

        merged_items = preserved + new_items
        payload: dict[str, list[km.KnowledgeItem] | bytes] = {
            ks.ITEMS_FILE_NAME: merged_items,
            _SNAPSHOTS_FILE_NAME: json.dumps(new_snaps, sort_keys=True).encode("utf-8"),
        }
        cursors = [c.cursor for c in captures]
        pub = self.store.publish(
            payload,
            watermarks=new_marks,
            source_cursors=cursors,
            run_id=run_id,
        )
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
    ) -> None:
        self.store = store
        self.acl = acl
        self.freshness_policy = freshness_policy or DefaultFreshnessPolicy()
        self._config_service = config_service or ConfigService()
        self._cache: dict[rc.CacheIdentity, AnswerResponse] = {}
        self._cache_lock = threading.Lock()

    def pin(self, generation: int | None) -> rc.GenerationPin:
        active = generation if generation is not None else (self.store.active_generation() or 0)
        return rc.GenerationPin(generation=active, token=uuid.uuid4().hex)

    def _read_snapshots(self) -> dict[str, datetime]:
        if self.store.active_generation() is None:
            return {}
        with self.store.reader() as reader:
            try:
                raw = reader.read_file(_SNAPSHOTS_FILE_NAME)
                loaded = json.loads(raw.decode("utf-8"))
                return {str(k): datetime.fromisoformat(str(v)) for k, v in loaded.items()}
            except Exception:
                return {}

    def prepare(
        self,
        question: str,
        principal_id: str,
        *,
        source_ids: Sequence[str] = (),
        mode: rc.FreshnessMode = rc.FreshnessMode.HISTORICAL,
        now: datetime | None = None,
        max_age_hours: float | None = None,
        live_confirmed: bool = False,
        trace: list[str] | None = None,
    ) -> rc.AnswerHandoff:
        if trace is not None:
            trace.append("acl_check")
        auth = self.acl.check(principal_id, source_ids)
        pin = self.pin(None)
        marks = self.store.watermarks(pin.generation) if pin.generation else {}
        relevant_marks = tuple(sorted((k, v) for k, v in marks.items() if not source_ids or k in source_ids))
        snaps = self._read_snapshots()
        eval_now = now or datetime.now(timezone.utc)
        age_limit = float(max_age_hours) if max_age_hours is not None else float(self._config_service.load().get("refresh.sql_max_age_hours"))
        freshness_pairs = tuple(
            (
                src_id,
                self.freshness_policy.evaluate(
                    mode, snaps.get(src_id), eval_now, age_limit, live_confirmed=live_confirmed
                ),
            )
            for src_id in source_ids
        )
        cache_id = rc.CacheIdentity(
            question=question,
            principal_id=principal_id,
            effective_role_scope=auth.effective_role_scope,
            knowledge_generation=pin.generation,
            acl_version=auth.acl_version,
            source_watermarks=relevant_marks,
        )
        return rc.AnswerHandoff(
            question=question,
            principal_id=principal_id,
            authorization=auth,
            pin=pin,
            source_watermarks=relevant_marks,
            cache_identity=cache_id,
            freshness=freshness_pairs,
        )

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
        live_confirmed: bool = False,
        hidden_names: Collection[str] = (),
        trace: list[str] | None = None,
        on_before_release: Callable[[], None] | None = None,
    ) -> AnswerResponse:
        if not is_english_question(question):
            return AnswerResponse(False, "", (), "MSG-SEM-05", False, None, None)

        handoff = self.prepare(
            question,
            principal_id,
            source_ids=source_ids,
            mode=mode,
            now=now,
            max_age_hours=max_age_hours,
            live_confirmed=live_confirmed,
            trace=trace,
        )
        if not handoff.authorization.allowed:
            return AnswerResponse(False, "", (), "MSG-ACL-01", False, None, handoff)

        req_set = set(required_sources) if required_sources is not None else set(source_ids)
        allowed_sources: set[str] = set()
        hist_labels: list[str] = []
        for src_id, fres in handoff.freshness:
            if fres.decision == rc.FreshnessDecision.REFUSE:
                if src_id in req_set:
                    return AnswerResponse(False, "", (), fres.message_id, False, None, handoff)
            else:
                allowed_sources.add(src_id)
                if fres.decision == rc.FreshnessDecision.HISTORICAL and fres.snapshot_at is not None:
                    hist_labels.append(f"{src_id}@{fres.snapshot_at.isoformat()}")

        if trace is not None:
            trace.append("cache_lookup")
        with self._cache_lock:
            cached = self._cache.get(handoff.cache_identity)
        if cached is not None:
            recheck = self.recheck_before_release(handoff, tuple(allowed_sources))
            if not recheck.allowed:
                return AnswerResponse(False, "", (), "MSG-ACL-02", False, None, handoff)
            return AnswerResponse(
                cached.allowed, cached.answer, cached.evidence_ids, cached.message_id, True, cached.historical_label, handoff
            )

        if trace is not None:
            trace.append("retrieval")
        items: list[km.KnowledgeItem] = []
        if handoff.pin.generation:
            with self.store.reader_for(handoff.pin.generation) as reader:
                items = [
                    i for i in reader.read_items()
                    if not allowed_sources or i.scope.get("source_id") in allowed_sources
                ]

        if on_before_release is not None:
            on_before_release()

        recheck = self.recheck_before_release(handoff, tuple(allowed_sources))
        if not recheck.allowed:
            return AnswerResponse(False, "", (), "MSG-ACL-02", False, None, handoff)

        rendered = "; ".join(str(i.content.get("text", "")) for i in items)
        if hidden_names:
            rendered = redact_answer_text(rendered, hidden_names)
        ev_ids = tuple(i.item_id for i in items)
        hist_label = ", ".join(hist_labels) if hist_labels else None
        resp = AnswerResponse(True, rendered, ev_ids, None, False, hist_label, handoff)
        with self._cache_lock:
            self._cache[handoff.cache_identity] = resp
        return resp
