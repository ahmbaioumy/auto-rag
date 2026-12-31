"""G5 refresh coordinator, completeness, freshness policy, ACL store, and answer handoff."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import uuid
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Collection, Mapping, Sequence

from autorag.engine import discovery
from autorag.engine import item_gate
from autorag.engine import knowledge_import as ki
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_store as ks
from autorag.engine import value_store as vs
from autorag.engine import refresh_contract as rc
from autorag.engine import sensitive
from autorag.engine.config import SETTINGS_LOCK, ConfigError, ConfigService, EngineConfig, get_engine_setting, get_message
from autorag.engine.sql_connector import ReadOnlySqlConnector

_SNAPSHOTS_FILE_NAME = "source_snapshots.json"
_DISCOVERY_SNAPSHOT_NAME = "snapshot.json"
_SOURCE_CLASSIFICATIONS_NAME = "source_classifications.json"
_HIDDEN_NAMES_NAME = "hidden_names.json"
_BINDING_PROOF_NAME = "binding_proof.json"  # knowledge_build.PROOF_FILE: the measured binding proof (R4: re-measured or withdrawn)
_HASHED_MARK = "wm-h-"
_HASHED_CURSOR = "cur-h-"
_MARK_NO_KEY = "nokey"
_REASON_SECRET_MISSING = "secret_missing"
_REASON_SECRET_CHANGED = "secret_changed"
_RUN_FAILED = "failed"
_DEFAULT_ACL_VERSION = "v0"
_MSG_PRIVACY = "MSG-PRV-01"
_MSG_ACL_DENIED = "MSG-ACL-01"
_MSG_ACL_CHANGED = "MSG-ACL-02"
_EVIDENCE_PREFIX = "E"
_MSG_LATE_HIDE = "MSG-PRV-02"
_MSG_RELEASE_SKIPPED = "MSG-PRV-03"
_REASON_NOT_CLASSIFIED = "not_classified"
_SAMPLING_METHOD_ITEMS = "sensitive.classify_column:published_item_fields"
_ERR_CATALOG_UNVERIFIED = "catalog_verification_failed"
_ERR_POLICY_UNAVAILABLE = "classification_policy_unavailable"
_STRUCTURE_SNAPSHOTS_NAME = "structure_snapshots.json"  # {source_id: scan snapshot without values}
_BASIS_STRUCTURE = "structure"
TAG_PUBLIC, TAG_PERSONAL, TAG_SECRET, TAG_UNCHECKED = "public", "contact_data", "secret", "unchecked"
COLUMN_TAGS = frozenset({TAG_PUBLIC, "restricted", TAG_PERSONAL, TAG_SECRET, TAG_UNCHECKED})  # G4 policy_gate tags + unchecked
COLUMN_PATH_SEPARATOR = "/"


def _dt_today() -> str:
    return datetime.now().astimezone().date().isoformat()


def sql_source_ids(cfg: EngineConfig) -> frozenset[str]:
    """Ids of the configured SQL sources: `id`, else `name`, of each sources.sql_connections entry."""
    conns = cfg.get("sources.sql_connections") or []
    return frozenset(str(c.get("id") or c.get("name")) for c in conns if isinstance(c, Mapping) and (c.get("id") or c.get("name")))


def item_owner(item: km.KnowledgeItem, sql_sources: Collection[str]) -> str:
    """The ONE rule for which source owns an item (PM ruling 1): scope.source_id; else, for a structure item only (scan grain,
    relationship), its source.file when that names a configured SQL source. Pack, admin and document items never fall back."""
    owner = str(item.scope.get("source_id") or "")
    if owner:
        return owner
    src = item.source
    if src is not None and src.kind in km.STRUCTURE_SOURCE_KINDS and src.file and src.file in sql_sources:
        return str(src.file)
    return ""


def _structure_snapshots(raw: bytes | None) -> dict[str, discovery.Snapshot]:
    """The stored structure snapshots of a generation (a damaged file raises: the callers fail closed)."""
    if raw is None:
        return {}
    loaded = json.loads(raw.decode("utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError(_MSG_PRIVACY)
    return {str(k): discovery.read_snapshot(v) for k, v in loaded.items()}


def _structure_columns(
    snap: discovery.Snapshot, hidden_names: Collection[str], svc: ConfigService, declared: Collection[str] = ()
) -> tuple[dict[str, dict[str, str]], bool]:
    """Exactly one result per column of the structure (PM ruling 4): {"<schema>.<table>/<column>": {"tag", "why"}}.

    `why` tells empty, hidden, unreadable and unchecked apart. Returns (columns, scan_incomplete)."""
    personal = {str(r) for r in svc.engine_setting("column_tags", "contact_data")}
    secret = {str(r) for r in svc.engine_setting("column_tags", "secret")}
    blocking = {str(r) for r in svc.engine_setting("column_tags", "incomplete_blind_spots")}
    incomplete = any(b.reason_id in blocking for b in snap.blind_spots)
    hidden = {km.normalize_hidden_name(str(n)) for n in hidden_names}
    # Hidden is a pair (table, column): a name the scan hid for a column of THIS structure is judged column by column
    # (`c.sensitive` below), never by the bare name. A name hidden by declaration stays hidden everywhere.
    hidden -= {km.normalize_hidden_name(c.name) for t in snap.tables for c in t.columns if c.sensitive} \
        - {km.normalize_hidden_name(str(n)) for n in declared}
    out: dict[str, dict[str, str]] = {}
    for t in snap.tables:
        for c in t.columns:
            reason = re.sub(r"_\d+$", "", c.sensitive_reason or "")  # admin_value_<n> -> admin_value
            if incomplete:
                tag, why = TAG_UNCHECKED, "scan_incomplete"
            elif c.sensitive and reason in personal:
                tag, why = TAG_PERSONAL, reason
            elif c.sensitive and reason in secret:
                tag, why = TAG_SECRET, reason
            elif c.unreadable:
                tag, why = TAG_UNCHECKED, "not_readable"
            elif c.sensitive:
                tag, why = TAG_UNCHECKED, reason or "not_checked"
            elif km.normalize_hidden_name(c.name) in hidden:
                tag, why = TAG_UNCHECKED, "hidden"
            elif not c.checked:
                tag, why = TAG_UNCHECKED, "not_checked"
            elif not c.fill_rate:
                tag, why = TAG_UNCHECKED, "empty"
            else:
                tag, why = TAG_PUBLIC, "checked"
            out[f"{t.schema_name}.{t.name}{COLUMN_PATH_SEPARATOR}{c.name}"] = {"tag": tag, "why": why}
    return out, incomplete


ValuePreparer = Callable[[str, discovery.Snapshot, Mapping[tuple[str, str, str], str], Collection[str]], Any]
_MSG_REF_04 = "MSG-REF-04"


def read_column_tags(store: ks.KnowledgeStore, generation: int, source_id: str) -> dict[str, str]:
    """G4 seam: the complete column -> tag map of one SQL source in the pinned generation. A column missing from it is
    `unchecked`; a source whose classification is not usable gives `unchecked` for every column."""
    with store.reader_for(generation) as reader:
        if not (store.gen_dir(generation) / _SOURCE_CLASSIFICATIONS_NAME).exists():
            return {}
        rows = json.loads(reader.read_file(_SOURCE_CLASSIFICATIONS_NAME).decode("utf-8"))
    row = rows.get(source_id) if isinstance(rows, dict) else None
    if not isinstance(row, Mapping) or not isinstance(row.get("columns"), Mapping):
        return {}
    usable = row.get("state") in ("clean", "has")
    return {
        str(path): str(entry["tag"]) if usable and isinstance(entry, Mapping) and entry.get("tag") in COLUMN_TAGS else TAG_UNCHECKED
        for path, entry in row["columns"].items()
    }


def _new_salt() -> str:
    """Per-generation salt for the hidden-value digests (length is an engine setting)."""
    return secrets.token_hex(int(get_engine_setting("refresh_capture", "hidden_salt_bytes")))
_UNSET = object()
_LOG = logging.getLogger(__name__)


class MarkSecrets:
    """The per-store secret behind hashed watermarks and cursors, held in the OS vault (keyring) like the G9 signing keys.

    Never written to disk or logs. `get_or_create()` returns None when the vault cannot be used (fail closed)."""

    def __init__(self, store_root: Path | str) -> None:
        # The environment variable named by the setting replaces the service name: the test namespace (tests delete their entries).
        default_service = str(get_engine_setting("refresh_capture", "mark_secret_service"))
        env_name = str(get_engine_setting("refresh_capture", "mark_secret_service_env"))
        override = os.environ.get(env_name)
        if override is not None:
            pattern = re.compile(str(get_engine_setting("refresh_capture", "mark_secret_service_env_pattern")))
            if pattern.fullmatch(override):
                self._service = override
            else:
                _LOG.warning("mark_secret_service_env_ignored env=%s", env_name)
                self._service = default_service
        else:
            self._service = default_service
        self._name = "watermark-" + hashlib.sha256(str(Path(store_root).resolve()).encode("utf-8")).hexdigest()[:16]

    def get_or_create(self) -> bytes | None:
        try:
            import keyring

            expected_bytes = int(get_engine_setting("refresh_capture", "mark_secret_bytes"))
            stored = keyring.get_password(self._service, self._name)
            if stored is None:
                stored = secrets.token_hex(expected_bytes)
                keyring.set_password(self._service, self._name, stored)
            if (
                not isinstance(stored, str)
                or len(stored) != expected_bytes * 2
                or not set(stored) <= frozenset("0123456789abcdefABCDEF")
            ):
                _LOG.error("mark_secret_invalid")
                return None
            return bytes.fromhex(stored)
        except Exception as exc:  # vault unavailable or unreadable: no secret
            _LOG.error("mark_secret_unavailable err=%s", type(exc).__name__)
            return None


def _source_fields(items: Sequence[km.KnowledgeItem]) -> tuple[dict[str, list[Any]], bool]:
    """Extract the declared source columns and sampled values from published items."""
    fields: dict[str, list[Any]] = {}
    complete = True

    def add(name: Any, values: Any = None) -> None:
        nonlocal complete
        if not isinstance(name, str) or not name.strip():
            complete = False
            return
        bucket = fields.setdefault(name.strip(), [])
        if isinstance(values, (list, tuple)):
            bucket.extend(v for v in values if v is not None)
        elif values is not None:
            bucket.append(values)

    for item in items:
        scope = item.scope
        content = item.content
        for key in ("field", "column", "measure", "dimension"):
            if scope.get(key):
                add(scope[key], content.get("value", content.get("sample")))
        for key in ("fields", "columns", "dimensions"):
            raw = scope.get(key, content.get(key))
            if raw is None:
                continue
            entries = raw if isinstance(raw, (list, tuple)) else [raw]
            for entry in entries:
                if isinstance(entry, Mapping):
                    name = entry.get("name") or entry.get("column") or entry.get("field")
                    add(name, entry.get("values", entry.get("value", entry.get("sample"))))
                else:
                    add(entry)
        schema = content.get("schema")
        if isinstance(schema, Mapping):
            for name, meta in schema.items():
                if isinstance(meta, Mapping):
                    add(name, meta.get("values", meta.get("value", meta.get("sample"))))
                else:
                    add(name)
        row = content.get("row") or content.get("values")
        if isinstance(row, Mapping):
            for name, value in row.items():
                add(name, value)
    return fields, complete


def _classification_hashes(source_id: str, items: Sequence[km.KnowledgeItem]) -> tuple[str, str, dict[str, list[Any]], bool]:
    fields, complete = _source_fields(items)
    schema_doc = {"source_id": source_id, "columns": sorted(fields, key=km.normalize_hidden_name)}
    normalized_items = []
    for item in sorted(items, key=lambda it: it.item_id):
        item_doc = item.model_dump(mode="json")
        # The store assigns its own monotonically increasing version during
        # publish. Version is generation metadata, not source content.
        item_doc.pop("version", None)
        normalized_items.append(item_doc)
    content_doc = {
        "source_id": source_id,
        "items": normalized_items,
    }
    schema_hash = hashlib.sha256(json.dumps(schema_doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
    content_hash = hashlib.sha256(json.dumps(content_doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
    return content_hash, schema_hash, fields, complete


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


@dataclass(frozen=True)
class _PrivacyInputs:
    """Privacy facts of one pinned generation (read once while the generation is pinned; they never change)."""

    snapshot: discovery.Snapshot | None
    classifications: Mapping[str, Any]
    pack_names: frozenset[str]
    published: frozenset[str]

    def records(self, source_ids: Collection[str]) -> list[Mapping[str, Any]]:
        """The salted digests of the withheld values of the sources the answer uses (what gate_out searches for)."""
        rows = (self.classifications.get(s) for s in sorted(source_ids))
        return [r["hidden_values"] for r in rows if isinstance(r, Mapping) and r.get("hidden_values") is not None]


@dataclass(frozen=True)
class _Release:
    """Everything the release step needs from prepare (so fresh, cached and historical answers share one path)."""

    handoff: rc.AnswerHandoff
    allowed_sources: frozenset[str]
    source_ids: tuple[str, ...]
    caller_hidden: tuple[str, ...]
    effective_hidden: frozenset[str]  # the hide list prepare used
    mask_enabled: bool
    hist_label: str | None
    pinned: _PrivacyInputs
    reader: ks.Reader | None


def used_column_key(store: ks.KnowledgeStore, generation: int, resources: Collection[str],
                    accepted: Mapping[str, Mapping[str, str]] | None = None) -> str:
    """One key for the classification of the columns an answer read, in `generation`. `resources` are ACL paths
    (source/table parts/column); a column found in no classification counts as `unchecked`. `accepted`: per source the column
    tags of the admin's accepted review (they decide where the G5 tag is `unchecked`). Equal keys = the same tags."""
    chosen = accepted or {}
    tags_of: dict[str, dict[str, str]] = {}
    rows: list[list[Any]] = []
    for path in sorted({str(r) for r in resources}):
        parts = path.split(COLUMN_PATH_SEPARATOR)
        if len(parts) < 3:  # a source or table path names no column
            rows.append([path, []])
            continue
        source, table, column = parts[0], ".".join(parts[1:-1]), parts[-1]
        if source not in tags_of:
            tags_of[source] = read_column_tags(store, generation, source)
        found = []
        for key, tag in tags_of[source].items():
            home, _, name = key.rpartition(COLUMN_PATH_SEPARATOR)
            if name == column and (home == table or home.endswith("." + table)):
                found.append(f"{tag}|{(chosen.get(source) or {}).get(key, '')}")
        rows.append([path, sorted(found) or [TAG_UNCHECKED]])
    return hashlib.sha256(json.dumps(rows, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def redact_answer_text(text: str, hidden_names: Collection[str]) -> str:
    """Redact hidden names from rendered answer text using km.redact_hidden plus substring fallback."""
    redacted = km.redact_hidden(text, hidden_names)
    for raw_name in sorted((str(n).strip() for n in hidden_names if str(n).strip()), key=len, reverse=True):
        if raw_name.casefold() in redacted.casefold():
            redacted = re.sub(re.escape(raw_name), "(hidden field)", redacted, flags=re.IGNORECASE)
    return redacted


def _hidden_names_digest(hidden_names: Collection[str]) -> str:
    # Hidden names are ALWAYS part of the cache identity; mask_enabled is its own field (it controls only contact values).
    if not hidden_names:
        return ""
    # Canonical JSON of the sorted list: a name that contains any separator cannot look like two names.
    canonical = json.dumps(sorted(str(n) for n in hidden_names), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _acl_targets(source_ids: Sequence[str], resource_ids: Sequence[str]) -> tuple[str, ...]:
    """What the ACL decides on: the given resources when there are any (each must lie inside one of `source_ids`, else nothing is
    authorized), otherwise the source ids. Empty = refused (deny by default)."""
    sources = tuple(str(s) for s in source_ids if str(s))
    if not resource_ids:
        return sources
    paths = tuple(str(r) for r in resource_ids)
    inside = all(any(p == s or p.startswith(s + "/") for s in sources) for p in paths)
    return paths if sources and inside and all(paths) else ()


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
        self._lock = SETTINGS_LOCK  # shared with ConfigService.save: see config.SETTINGS_LOCK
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


_SCOPE_NAME_KEYS = ("field", "column", "measure", "dimension")
_SCOPE_JOIN_KEY = "source_id"
_LINK_SOURCES = frozenset({"declared_fk", "inference", "view_sql"})  # join_evidence's own labels
_LINK_FLAGS = frozenset({
    "after_confirmation", "canonical_digit_comparison", "competing_path", "dense_key_overlap", "empty_column",
    "empty_table", "hidden_column", "hidden_link_only", "identical_key", "identical_key_reverse",
    "incompatible_type", "multiple_plausible_parents", "no_qualifying_parent", "not_asked_no_name_evidence",
    "not_checked", "open_alternative", "orphans_tolerated", "parent_not_unique", "role_playing",
    "route_search_stopped", "same_key_home_table", "second_role_column", "self_reference", "undecided_pointer",
    "unreadable_column", "digit_run", "too_few_values",
    "chance_overlap", "child_larger_than_parent", "declared_fk", "disabled", "not_trusted", "orphans",
    "partial_alphabet", "small_key_domain", "type_mismatch", "view_sql",
})


def _offered_links(
    items: Sequence[km.KnowledgeItem], structure: discovery.Snapshot | None, hidden_names: Collection[str]
) -> list[km.KnowledgeItem]:
    """What is hidden is left out, it never stops the publication: a link whose end is in no table of this reading (a table
    no longer chosen), or whose column is marked in its own table or hidden by its name alone, is not stored at all."""
    if structure is None:
        return list(items)
    tables = {f"{t.schema_name}.{t.name}": {c.name: c.sensitive for c in t.columns} for t in structure.tables}
    hidden = {km.normalize_hidden_name(str(n)) for n in hidden_names}
    marked = {km.normalize_hidden_name(n) for columns in tables.values() for n, flag in columns.items() if flag}

    def offered(item: km.KnowledgeItem) -> bool:
        for side, key in (("from", "from_cols"), ("to", "to_cols")):
            columns = tables.get(str(item.content.get(side)))
            if columns is None:
                return False
            names = item.content.get(key)
            for name in names if isinstance(names, (list, tuple)) else ():
                low = km.normalize_hidden_name(str(name))
                if columns.get(name) or (name in columns and low in hidden and low not in marked):
                    return False
        return True

    return [item for item in items if item.kind != km.SOURCE_KIND_RELATION or offered(item)]


def _relation_column_lists(
    items: Sequence[km.KnowledgeItem], structure: discovery.Snapshot | None, hidden_names: Collection[str]
) -> dict[str, dict[str, list[str]]]:
    """Exact metadata-list paths proven to be safe row-shape labels; every unproven path stays under the full gate."""
    if structure is None:
        return {}
    tables = {f"{t.schema_name}.{t.name}": {c.name: c.sensitive for c in t.columns} for t in structure.tables}
    hidden = {km.normalize_hidden_name(n) for n in hidden_names}
    sensitive_names = {km.normalize_hidden_name(c.name) for t in structure.tables for c in t.columns if c.sensitive}
    out: dict[str, dict[str, list[str]]] = {}
    for item in items:
        if item.kind != km.SOURCE_KIND_RELATION:
            continue
        edge = item.content.get("edge")
        if not isinstance(edge, Mapping):
            continue
        checked: dict[str, list[str]] = {}
        for side, key in (("from", "from_cols"), ("to", "to_cols")):
            columns = tables.get(str(item.content.get(side)), {})
            names = item.content.get(key)
            if not isinstance(names, (list, tuple)) or not all(isinstance(n, str) and n in columns for n in names):
                break
            for name in names:  # first: a hidden column is refused, whatever the copy inside `edge` says
                low = km.normalize_hidden_name(name)
                if columns[name] or (low in hidden and low not in sensitive_names):
                    raise item_gate.GateRefused(item_gate.MSG_REFUSED)
            nested_names = edge.get(key)
            if not isinstance(nested_names, (list, tuple)) or list(nested_names) != list(names):
                break
            checked[key] = list(names)
        else:
            out[item.item_id] = {**checked, **{f"edge.{key}": value for key, value in checked.items()}}
        if item.item_id not in out:
            continue
        sources = item.content.get("sources")
        nested_sources = edge.get("sources")
        if (not isinstance(sources, list) or not all(s in _LINK_SOURCES for s in sources)
                or not isinstance(nested_sources, list) or nested_sources != sources):
            continue
        flags = edge.get("corroboration_flags")
        if not isinstance(flags, list) or not all(flag in _LINK_FLAGS for flag in flags):
            continue
        out[item.item_id]["sources"] = list(sources)
        out[item.item_id]["edge.sources"] = list(nested_sources)
        out[item.item_id]["edge.corroboration_flags"] = list(flags)
    return out


@contextmanager
def source_operation_lock(store: ks.KnowledgeStore):
    """The one cross-process lock for builds, daily refresh publication, and source connection changes."""
    with store.coordination_lock():
        yield


def _split_ready_items(
    items: Sequence[km.KnowledgeItem], hidden_names: Collection[str], column_lists: Mapping[str, Mapping[str, Sequence[str]]] | None = None,
) -> tuple[list[km.KnowledgeItem], frozenset[str], list[tuple[str, Any]]]:
    """Take the values of hidden fields out of ready-made items, wherever they sit (content, nested, scope).

    Returns (items without those values, field names the items carried, withheld (field, value) pairs - memory only).
    ONE walk does it (`sensitive.split_hidden_content`, the same walk the gate cleans with). The gate
    (`item_gate.gate_in`) then removes names and every other place that repeats a withheld value.
    """
    selected = frozenset(km.normalize_hidden_name(n) for n in _source_fields(items)[0])
    # Finding 1: the names the walk treats as FIELD NAMES (not values) never come from an item about a hidden field: there the
    # keys of a `values`/`row` map are that field's values ({"values": {"Cedar": 12}}). `selected` itself stays as it was
    # (it is the list of captured columns for the classification row).
    plain_items = [i for i in items if sensitive.about_hidden_field(i.content, i.scope, hidden_names) is None]
    known = frozenset(km.normalize_hidden_name(n) for n in _source_fields(plain_items)[0])
    withheld: list[tuple[str, Any]] = []
    out: list[km.KnowledgeItem] = []
    for item in items:
        paths = (column_lists or {}).get(item.item_id, {})
        proven = frozenset(km.normalize_hidden_name(n) for path, names in paths.items()
                           if path in {"from_cols", "to_cols", "edge.from_cols", "edge.to_cols"} for n in names)
        excluded = frozenset(tuple(path.split(".")) for path in paths)
        if sensitive.has_hidden_table_form(item.content, item.scope, hidden_names,
                                           known | frozenset(item.grain.keys) | proven, excluded):
            raise item_gate.GateRefused(item_gate.MSG_REFUSED)
        about = sensitive.about_hidden_field(item.content, item.scope, hidden_names)
        keep_text = sensitive.is_definition_source(item.source)
        content, taken = sensitive.split_hidden_content(
            item.content, hidden_names, about=about, known_fields=known, keep_about_text=keep_text
        )
        scope_rest = {k: v for k, v in item.scope.items() if k != _SCOPE_JOIN_KEY}  # the join key is app-set, never a value
        _, scope_taken = sensitive.split_hidden_content(
            scope_rest, hidden_names, describing_top=False, known_fields=known
        )  # scope is cleaned by the gate; only its values are collected here
        withheld.extend(taken)
        withheld.extend(scope_taken)
        update: dict[str, Any] = {"content": content}
        if about is not None and not keep_text:
            update["usable"] = False
            update["unusable_reason"] = _MSG_PRIVACY
        out.append(item.model_copy(update=update))
    return out, selected, withheld


class RefreshCoordinator:
    """Coordinates paginated source capture, completeness checks, and atomic publication."""

    def __init__(
        self,
        store: ks.KnowledgeStore,
        *,
        config_service: ConfigService | None = None,
        hidden_names_loader: Callable[[EngineConfig, ks.Reader | None], Collection[str]] | None = None,
        mark_secrets: MarkSecrets | None = None,
        binding_prover: Callable[[str, discovery.Snapshot], bytes | None] | None = None,
        value_preparer: ValuePreparer | None = None,
    ) -> None:
        """`binding_prover(source_id, scan)`: measures the binding proof again on a structure capture's scan (knowledge_build.
        refresh_prover), when the capture is built, so the proof travels inside the capture (B6). B4: no reasoning by digest;
        without a measured proof every bound entry of the refreshed source is withdrawn (the measure then waits for the admin)."""
        self.store = store
        self._binding_prover = binding_prover
        # run-speed: (source id, structure, column classes, hidden names) -> that source's value store, or None (not this source)
        self._value_preparer = value_preparer
        self._not_storable: list[tuple[str, ...]] = []  # columns the last preparation found may not be stored
        self._config_service = config_service or ConfigService()
        self._hidden_names_loader = hidden_names_loader
        self._mark_secrets = mark_secrets or MarkSecrets(store.root)
        # sources whose last publish was refused because a captured column was hidden after capture
        self._late_hidden: set[str] = set()

    def _hide_list(self, cfg: EngineConfig, read_file: Callable[[str], bytes | None]) -> frozenset[str]:
        """The admin hide list in force now: settings, the active generation's snapshot and pack file, the loader.

        Each step that PARSES or CALLS something privacy-bearing maps an unexpected error to MSG-PRV-01 at that step only
        (snapshot parse, hidden-names parse, loader). Reading the generation files (OSError) is not mapped: it stays the store's
        general failure, so a full disk or damaged file is not reported as a privacy problem."""
        raw = read_file(_DISCOVERY_SNAPSHOT_NAME)
        try:
            names = set(ki.hidden_names(cfg, discovery.read_snapshot(raw) if raw is not None else None))
        except Exception as exc:
            _LOG.error("hide_snapshot_unreadable err=%s", type(exc).__name__)
            raise ks.StoreRefusedError(_MSG_PRIVACY) from exc
        raw = read_file(_HIDDEN_NAMES_NAME)
        if raw is not None:
            try:
                loaded = json.loads(raw.decode("utf-8"))
            except ValueError as exc:  # includes UnicodeDecodeError
                _LOG.error("hidden_names_unreadable err=%s", type(exc).__name__)
                raise ks.StoreRefusedError(_MSG_PRIVACY) from exc
            if not isinstance(loaded, list):
                raise ks.StoreRefusedError(_MSG_PRIVACY)
            names.update(str(n) for n in loaded)
        if self._hidden_names_loader is not None:
            try:
                names.update(str(n) for n in self._hidden_names_loader(cfg, None))
            except Exception as exc:
                _LOG.error("hidden_names_loader_failed err=%s", type(exc).__name__)
                raise ks.StoreRefusedError(_MSG_PRIVACY) from exc
        return frozenset(km.normalize_hidden_name(n) for n in names if str(n).strip())

    def _hide_list_for_capture(self, cfg: EngineConfig) -> frozenset[str]:
        active = self.store.active_generation()
        if active is None:
            return self._hide_list(cfg, lambda name: None)
        with self.store.reader_for(active) as reader:
            gen_dir = self.store.gen_dir(active)
            return self._hide_list(cfg, lambda name: reader.read_file(name) if (gen_dir / name).exists() else None)

    def _mark_key_id(self) -> str | None:
        """Id of the secret in force now (None when the vault gives none)."""
        secret = self._mark_secrets.get_or_create()
        return None if secret is None else sensitive.mark_key_id(secret)

    def _hash_mark(self, prefix: str, text: str) -> str:
        """Keyed hash (HMAC) of a mark. Without a secret the result is unique every time: it never equals a stored mark, so
        the next refresh is a full one (the watermark is INVALID, never "nothing new")."""
        secret = self._mark_secrets.get_or_create()
        if secret is None:
            return f"{prefix}{_MARK_NO_KEY}-{uuid.uuid4().hex}"
        return sensitive.keyed_mark(secret, prefix, text)

    def _scrub_capture_marks(self, cap: rc.SourceCapture, hide: frozenset[str]) -> rc.SourceCapture:
        """Hash the watermark and cursor when a field they were built from is hidden at publish time."""
        fields = cap.watermark_fields
        if fields is None or not (fields & hide):
            return cap
        # Each mark is judged on its own: an already hashed watermark must not keep a raw cursor (no early return).
        cursor = cap.cursor.cursor
        mark = cap.cursor.watermark
        new_cursor = cursor if cursor is None or sensitive.is_hashed_mark(cursor, _HASHED_CURSOR, _MARK_NO_KEY) else self._hash_mark(_HASHED_CURSOR, cursor)
        new_mark = mark if mark is None or sensitive.is_hashed_mark(mark, _HASHED_MARK, _MARK_NO_KEY) else self._hash_mark(_HASHED_MARK, mark)
        return dataclasses.replace(cap, cursor=rc.SourceCursor(cap.source_id, new_cursor, new_mark))

    def _scrub_watermark(self, watermark: str, fields: Collection[str] | None) -> str:
        """Hash a caller-supplied watermark unless it is declared to come only from fields that are not hidden."""
        if fields is not None:
            try:
                hide = self._hide_list_for_capture(self._config_service.load())
            except Exception as exc:  # fail closed: an unreadable hide list means "may be hidden"
                _LOG.error("hide_list_unreadable_for_watermark err=%s", type(exc).__name__)
            else:
                if not any(km.normalize_hidden_name(str(f)) in hide for f in fields):
                    return watermark
        return self._hash_mark(_HASHED_MARK, watermark)

    def _check_mark_secret(
        self, existing_marks: Mapping[str, str], captures: Sequence[rc.SourceCapture], invalid: list[tuple[str, str]]
    ) -> None:
        """A stored hashed watermark made with another secret (or no secret now) can not be compared: it is INVALID.

        The new watermark then differs from the stored one, so the refresh is a full one; the admin record keeps the reason."""
        invalid.clear()
        current = self._mark_key_id()
        for cap in captures:
            old = existing_marks.get(cap.source_id) or ""
            if not old.startswith(_HASHED_MARK):
                continue
            stored = old[len(_HASHED_MARK):].split("-", 1)[0]
            if current is None:
                invalid.append((cap.source_id, _REASON_SECRET_MISSING))
            elif stored != current:
                invalid.append((cap.source_id, _REASON_SECRET_CHANGED))

    def _audit_invalid_marks(self, invalid: Sequence[tuple[str, str]]) -> None:
        for source_id, reason in invalid:
            try:
                self.store._audit("watermark_invalid", "PRV-WATERMARK-01", source_id=source_id, reason=reason)  # noqa: SLF001
            except (OSError, sqlite3.Error, ks.StoreRefusedError) as exc:
                _LOG.error("watermark_invalid_unrecorded err=%s", type(exc).__name__)

    def build_capture(
        self,
        source_id: str,
        items: Sequence[km.KnowledgeItem],
        watermark: str,
        cursor: str | None,
        *,
        complete: bool = True,
        snapshot_at: datetime | None | object = _UNSET,
        watermark_fields: Collection[str] | None = None,
    ) -> rc.SourceCapture:
        """Ready-made capture. `watermark_fields` names the source fields the watermark was built from.

        A watermark that may come from a hidden field, or whose origin is unknown (None), is stored as a hash:
        change detection stays, the caller's value never reaches a freshness line, citation or evidence.
        """
        ts: datetime | None = datetime.now(timezone.utc) if snapshot_at is _UNSET else snapshot_at  # type: ignore[assignment]
        watermark = self._scrub_watermark(watermark, watermark_fields)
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
            watermark_fields=None if watermark_fields is None
            else frozenset(km.normalize_hidden_name(str(f)) for f in watermark_fields),
        )

    def build_structure_capture(
        self,
        source_id: str,
        snapshot: discovery.Snapshot,
        items: Sequence[km.KnowledgeItem],
        watermark: str,
        *,
        snapshot_at: datetime | None | object = _UNSET,
    ) -> rc.SourceCapture:
        """Capture of a SQL source's STRUCTURE: the items `import_knowledge` built from `snapshot` (owner: source.file) plus the
        snapshot, which the generation stores without samples or min/max. The watermark is stored hashed."""
        cap = self.build_capture(source_id, items, watermark, None, complete=True, snapshot_at=snapshot_at)
        proof: bytes | None = None
        if self._binding_prover is not None:  # B4/B6: every validation rule measured again on THIS scan, carried in the capture
            try:
                proof = self._binding_prover(source_id, snapshot)
            except Exception as exc:  # never a number on an old proof: the entries are withdrawn at publish instead
                _LOG.error("binding_proof_not_measured source=%s,err=%s", source_id, type(exc).__name__)
                proof = None
        return dataclasses.replace(cap, structure=discovery.without_values(snapshot), proof=proof)

    @staticmethod
    def _fresh_proofs(captures: Sequence[rc.SourceCapture]) -> dict[str, bytes]:
        """The binding proofs the captures being published carry (measured on their own scans); a capture without one is left
        out (the entries of its source are then withdrawn)."""
        return {cap.source_id: cap.proof for cap in captures if cap.proof is not None}

    def _carried_proof(self, raw: bytes, updated_ids: Collection[str], fresh: Mapping[str, bytes]) -> tuple[bytes, str, dict[str, str]]:
        """R4/B4: the binding proof a publish carries. Measured on a source this publish does not touch: kept. On a source it
        updates: the proof freshly measured on the capture's scan when there is one; else EVERY bound entry of that source is
        withdrawn (a doubt `proof_outdated` remains for the admin, who sees the measure as waiting) and `measured_on` keeps no
        table. No reasoning by digest: a digest of sampled statistics does not prove that the rows still hold the rule.
        B5 (PM ruling): a proof shows WHICH column is meant, measured at its time ("at"); it does not prove that every row added
        later is right. It is renewed at every refresh, and an answer states the time of the last check.
        Returns (proof bytes, source id, {field: "table.column"} of the withdrawn bindings, for the admin's review)."""
        from autorag.engine import answer_model as am  # late import: the answer model is not needed by other captures

        try:
            doc = json.loads(raw.decode("utf-8"))
            measured = doc.get("measured_on") if isinstance(doc, dict) else None
            bound = list(doc.get("bound") or ())
        except (ValueError, AttributeError):
            doc, measured, bound = None, None, []
        source = str(measured.get("source", "")) if isinstance(measured, Mapping) else ""
        if source and source not in updated_ids:
            return raw, source, {}  # measured on a source this publish does not touch
        if source in fresh:
            return fresh[source], source, {}
        if len(fresh) == 1 and not source:
            return next(iter(fresh.values())), source, {}
        kept: list[Any] = []
        withdrawn = list(bound)  # B4: not measured again = nothing of this source is carried
        if doc is None or not isinstance(doc, dict):
            doc = {"bound": [], "doubts": [], "readable": [], "inequalities": [], "unreadable": []}
        doc["bound"] = kept
        doc["doubts"] = list(doc.get("doubts") or ()) + [
            {"kind": am.Q_BINDING, "subject": str(e.get("subject", "")), "reason": am.R_PROOF_OUTDATED, "evidence": [], "choices": []}
            for e in withdrawn if isinstance(e, Mapping)]
        if isinstance(measured, Mapping):
            doc["measured_on"] = {**measured, "tables": {}}
        waiting: dict[str, str] = {}
        for entry in withdrawn:
            evidence = dict((str(k), str(v)) for k, v in (entry.get("evidence") or ())) if isinstance(entry, Mapping) else {}
            if evidence.get("table") and evidence.get("column"):
                waiting[str(entry.get("subject", ""))] = f"{evidence['table']}.{evidence['column']}"
        return json.dumps(doc, sort_keys=True, ensure_ascii=False).encode("utf-8"), source, waiting

    @staticmethod
    def _review_with_waiting(raw: bytes | None, source: str, waiting: Mapping[str, str]) -> bytes:
        """B4: the bindings a refresh withdrew go into the source review as proposed bindings, so the admin sees them as waiting
        (Confirm data) and the measures wait until the admin confirms them; the review fingerprint is computed anew."""
        reviews: dict[str, Any] = {}
        if raw is not None:
            loaded = json.loads(raw.decode("utf-8"))
            if isinstance(loaded, dict):
                reviews = dict(loaded)
        review = dict(reviews.get(source) or {"source_id": source, "columns": {}, "bindings": {}})
        review.pop("fingerprint", None)
        review["bindings"] = dict(sorted({**dict(review.get("bindings") or {}), **waiting}.items()))
        review["fingerprint"] = km.sha256_hex(km.canonical_json(review))
        reviews[source] = review
        return json.dumps(reviews, sort_keys=True, ensure_ascii=False).encode("utf-8")

    def _record_capture_error(self, source_id: str, exc: Exception) -> None:
        """Keep the error type (never the message: it can carry values) in the admin record."""
        error_type = type(exc).__name__
        _LOG.error("capture_failed err=%s", error_type, extra={"source_id": source_id})
        try:
            self.store._audit("source_capture_failed", "SRC-CAPTURE-01", source_id=source_id, error_type=error_type)  # noqa: SLF001
        except (OSError, sqlite3.Error, ks.StoreRefusedError) as audit_exc:
            _LOG.error("capture_failure_unrecorded err=%s", type(audit_exc).__name__)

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
            except Exception as exc:
                self._record_capture_error(source_id, exc)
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
        hide = self._hide_list_for_capture(cfg)
        withheld_values: list[tuple[str, Any]] = []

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
            built: list[km.KnowledgeItem] = []
            for row in page_rows:
                all_rows.append(row)
                # Hidden values are removed before any text exists; the builder never receives them.
                allowed, withheld = sensitive.split_hidden_row(row, hide, key_column=key_column, ordinal=len(all_rows))
                withheld_values.extend(withheld.items())
                built.append(row_to_item(allowed))
            items = tuple(built)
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
        captured = frozenset(km.normalize_hidden_name(str(c).strip().strip("[]`\"")) for c in columns)
        if captured & hide:
            # The watermark may be built from a hidden column: keep change detection, drop the value.
            wm = "wm-h-" + hashlib.sha256(wm.encode("utf-8")).hexdigest()
        cur_val = f"cur-{len(all_rows)}-{wm}"
        result = rc.SourceCapture(
            source_id=cap.source_id,
            pages=cap.pages,
            cursor=rc.SourceCursor(source_id=source_id, cursor=cur_val, watermark=wm),
            completeness=rc.Completeness.COMPLETE,
            snapshot_at=cap.snapshot_at,
            hidden=(hide, captured, tuple(withheld_values)),
            watermark_fields=captured,
        )
        try:
            catalog_tables: Collection[str] = ()
            catalog_page_rows: int | None = None
            # The catalog is read over the source's own connection, so that connection's settings gate and
            # cap it. The coordinator's settings can differ (e.g. SQL Server not enabled there).
            conn_cfg = getattr(connector, "_config", cfg)
            if getattr(connector, "_dialect", "sqlite") != "sqlite":
                catalog_tables = tuple(str(t) for t in self._config_service.engine_setting("discovery_catalog", "sqlserver_tables"))
                # A page larger than the connection's row cap would be cut silently and read as complete.
                catalog_page_rows = min(
                    int(self._config_service.engine_setting("discovery_catalog", "catalog_page_rows")),
                    int(conn_cfg.get("sources.max_rows_per_query")),
                )
            catalog = ReadOnlySqlConnector(
                engine=connector._engine,
                dialect=connector._dialect,
                allowed_tables=catalog_tables,
                config=conn_cfg,
                egress_guard=connector._egress_guard,
                config_service=self._config_service,
                audit_store=getattr(connector, "_audit_store", None),
                executor=getattr(connector, "_executor", None) if connector._engine is None else None,
                live_switch_off=getattr(connector, "_live_switch_off", None),
            )
            catalog_status = catalog.test_connection()
            if not catalog_status.ok:
                raise ValueError(_ERR_CATALOG_UNVERIFIED)
            snap = discovery.scan(
                catalog,
                data_connector_factory=lambda allowed: connector,
                config_service=self._config_service,
                config=cfg,
                catalog_page_rows=catalog_page_rows,
            )
            # The items must list every column of the source table, not only the captured ones: the
            # schema hash written at publish is rebuilt from this list when an answer is checked.
            leaf = table.split(".")[-1].strip("[]`\"").casefold()
            scanned = [t for t in snap.tables if t.name.casefold() == leaf]
            if len(scanned) == 1:
                schema_names = [col.name for col in scanned[0].columns]
            else:
                schema_names = [str(name) for name in columns]
            schema = {name: None for name in schema_names}
            updated_pages: list[rc.CapturedPage] = []
            for page in result.pages:
                enriched: list[km.KnowledgeItem] = []
                for raw_item in page.records:
                    item = raw_item
                    if isinstance(item, km.KnowledgeItem):
                        content = dict(item.content)
                        content["schema"] = schema
                        item = item.model_copy(update={"content": content})
                    enriched.append(item)
                updated_pages.append(rc.CapturedPage(
                    source_id=page.source_id, records=tuple(enriched), next_cursor=page.next_cursor, complete=page.complete
                ))
            result = dataclasses.replace(result, pages=tuple(updated_pages), discovery=(snap, table, True, None))
        except Exception as exc:
            # Fail closed: no columns means "unknown"; the error type reaches the admin record at publish.
            result = dataclasses.replace(result, discovery=(None, table, False, type(exc).__name__))
        return result

    @staticmethod
    def _validate_capture(
        cap: rc.SourceCapture,
        *,
        max_pages: int,
        max_records: int,
        sql_sources: Collection[str] = (),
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
                if item_owner(rec, sql_sources) != cap.source_id:
                    return False
            is_last = idx == len(cap.pages) - 1
            if not is_last:
                if page.next_cursor is None or page.complete:
                    return False
            else:
                if page.next_cursor is not None or not page.complete:
                    return False
        return True

    def _classify_published_sources(
        self,
        items: Sequence[km.KnowledgeItem],
        source_ids: Collection[str],
        cfg: EngineConfig,
        *,
        refreshed_ids: Collection[str] = (),
        hidden_names: Collection[str] = (),
        stored_items: Sequence[km.KnowledgeItem] | None = None,
        hidden_field_names: Mapping[str, Collection[str]] | None = None,
        structures: Mapping[str, discovery.Snapshot] | None = None,
        discoveries: Mapping[str, tuple[Any, str, bool, str | None]] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Classify the item set that will be installed in a generation.

        `items` is judged (fields and values, hidden names still present); the hashes that bind the judgement to the
        stored text are taken from `stored_items` (hidden names removed), because that is what an answer re-reads.
        """
        sql_ids = sql_source_ids(cfg)
        grouped: dict[str, list[km.KnowledgeItem]] = {str(src): [] for src in source_ids}
        for item in items:
            src = item_owner(item, sql_ids)
            if src in grouped:
                grouped[src].append(item)
        stored_grouped: dict[str, list[km.KnowledgeItem]] = {src: [] for src in grouped}
        for item in (items if stored_items is None else stored_items):
            src = item_owner(item, sql_ids)
            if src in stored_grouped:
                stored_grouped[src].append(item)
        results: dict[str, dict[str, Any]] = {}
        try:
            policy = sensitive.build_policy(cfg, self._config_service)
            policy_error = ""
        except Exception as exc:
            policy = None
            policy_error = type(exc).__name__
        for source_id, source_items in grouped.items():
            content_hash, schema_hash, _, _ = _classification_hashes(source_id, stored_grouped[source_id])
            _, _, columns, complete = _classification_hashes(source_id, source_items)
            fields: list[dict[str, Any]] = []
            sampling: dict[str, Any] | None = None
            reason = None
            state = "unknown"
            structure = (structures or {}).get(source_id) if source_id in refreshed_ids else None
            structure_columns: dict[str, dict[str, str]] | None = None
            try:
                if policy_error:
                    raise RuntimeError(_ERR_POLICY_UNAVAILABLE)
                discovery_entry = (discoveries or {}).get(source_id) if source_id in refreshed_ids else None
                if structure is not None:
                    # Structure items carry names and keys only, never a value (ruling 2): the item side is clean; the
                    # per-column result is what G4 reads (read_column_tags). An incomplete scan publishes nothing as checked.
                    structure_columns, incomplete = _structure_columns(
                        structure, hidden_names, self._config_service,
                        self._hidden_names_loader(cfg, None) if self._hidden_names_loader is not None else ())
                    sampling = {"method": _BASIS_STRUCTURE}
                    if incomplete:
                        reason = "incomplete"
                    else:
                        state = "clean"
                elif discovery_entry is not None:
                    snap, target_table, scan_ok, error_type = discovery_entry
                    matches = [] if snap is None else [t for t in snap.tables if t.name.casefold() == target_table.split(".")[-1].strip("[]`\"").casefold()]
                    blocked = {"not_checked", "limit_reached", "scan_possibly_incomplete", "catalog_query_denied"}
                    if not scan_ok:
                        reason = f"scan_failed:{error_type}" if error_type else "incomplete"
                    elif len(matches) != 1 or any(b.reason_id in blocked for b in (snap.blind_spots if snap else [])):
                        reason = "incomplete"
                    else:
                        source_columns = matches[0].columns
                        if not source_columns or any(not col.checked or col.unreadable for col in source_columns):
                            reason = "incomplete"
                        elif any(not col.fill_rate for col in source_columns):
                            # Empty table or all-NULL column: nothing was judged, so nothing is clean.
                            reason = "no_values"
                        else:
                            # Rows whose values were checked (not the rows shown as samples).
                            sampling = {
                                "method": "discovery.scan",
                                "sampled_rows": min(
                                    int(matches[0].row_count or 0),
                                    int(cfg.get("auto_build.profile_sample_rows")),
                                    int(self._config_service.engine_setting("discovery_catalog", "value_check_rows")),
                                ),
                                "population_rows": matches[0].row_count,
                            }
                            for col in source_columns:
                                fields.append({"name": col.name, "sensitive": bool(col.sensitive), "reason": col.sensitive_reason})
                            state = "has" if any(row["sensitive"] for row in fields) else "clean"
                            schema_hash = hashlib.sha256(json.dumps(
                                # Hidden fields are not stored in items, so they are not part of the stored schema either.
                                {"source_id": source_id, "columns": sorted(
                                    (row["name"] for row in fields if km.normalize_hidden_name(row["name"]) not in hidden_names),
                                    key=km.normalize_hidden_name,
                                )},
                                sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                            ).encode("utf-8")).hexdigest()
                elif source_id not in refreshed_ids:
                    reason = "not_classified"
                elif not complete or (not columns and not (hidden_field_names or {}).get(source_id)):
                    reason = "not_classified"
                elif unvalued := [
                    name for name, values in columns.items()
                    if km.normalize_hidden_name(name) not in hidden_names and not any(str(v).strip() for v in values)
                ]:
                    # Same rule as SQL scans: nothing was judged, so nothing is clean. Hidden fields have no values by design.
                    reason = "no_values"
                    fields = [{"name": name, "sensitive": False, "reason": "no_values"} for name in unvalued]
                else:
                    sampling = {
                        "method": _SAMPLING_METHOD_ITEMS,
                        "sampled_values": sum(len(values) for values in columns.values()),
                    }
                    seen_norm: set[str] = set()
                    for name, values in columns.items():
                        assert policy is not None
                        verdict = policy.classify_column(name, values)
                        norm = km.normalize_hidden_name(name)
                        seen_norm.add(norm)
                        if norm in hidden_names and not verdict.sensitive:
                            fields.append({"name": name, "sensitive": True, "reason": "hidden"})
                        else:
                            fields.append({"name": name, "sensitive": bool(verdict.sensitive), "reason": verdict.reason})
                    for name in (hidden_field_names or {}).get(source_id, ()):
                        norm = km.normalize_hidden_name(name)
                        if norm not in seen_norm:
                            seen_norm.add(norm)
                            fields.append({"name": name, "sensitive": True, "reason": "hidden"})
                    sensitive_names = [row["name"] for row in fields if row["sensitive"]]
                    state = "has" if sensitive_names else "clean"
            except Exception as exc:
                fields = []
                state = "unknown"
                reason = f"classification_failed:{type(exc).__name__}"
                structure_columns = None if structure is None else {}
            results[source_id] = {
                "source_id": source_id,
                "state": state,
                "reason": reason,
                "fields": fields,
                "sampling": sampling,
                "content_sha256": content_hash,
                "schema_sha256": schema_hash,
            }
            if structure_columns is not None:
                results[source_id]["columns"] = structure_columns
        return results

    @staticmethod
    def _record_hidden(
        row: dict[str, Any], captured: tuple[frozenset[str], frozenset[str], list[tuple[str, Any]]], min_length: int
    ) -> None:
        """Store with the generation which hide list built the text, and what it left out."""
        used, selected, withheld = captured
        names = [str(field["name"]) for field in row["fields"]]
        row["hide_list"] = sorted(used)
        row["excluded_fields"] = [
            n for n in names
            if km.normalize_hidden_name(n) in used or km.normalize_hidden_name(n) not in selected
        ]
        row["hidden_values"] = sensitive.hidden_value_record(
            [v for _, v in withheld], _new_salt(), min_length=min_length
        )
        # Field names only, never a value.
        row["release_check_skipped"] = sorted({
            name for name, v in withheld
            if v is not None and not isinstance(v, bool) and str(v).strip() and sensitive.is_below_release_check(v, min_length)
        })

    def publish(self, captures: Sequence[rc.SourceCapture], run_id: str, *,
                hidden_names: Collection[str] = (), cancelled: Callable[[], bool] | None = None) -> rc.PublicationResult:
        """`hidden_names`: what the caller already knows must be hidden in THIS publication (a build's own scan): they are in
        the generation from the moment it is active, never only after a later republish."""
        with source_operation_lock(self.store):
            return self._publish_locked(captures, run_id, hidden_names, cancelled=cancelled)

    def _publish_locked(self, captures: Sequence[rc.SourceCapture], run_id: str, also_hidden: Collection[str] = (),
                        *, cancelled: Callable[[], bool] | None = None) -> rc.PublicationResult:
        cfg = self._config_service.load()
        page_limit = int(cfg.get("refresh_capture.default_max_pages"))
        rec_limit = int(cfg.get("refresh_capture.default_max_records"))
        min_length = int(cfg.get("privacy.release_check_min_length"))
        sql_ids = sql_source_ids(cfg)
        if not captures or not all(
            self._validate_capture(c, max_pages=page_limit, max_records=rec_limit, sql_sources=sql_ids) for c in captures
        ):
            self.store.record_refresh_run(run_id, _RUN_FAILED)
            return rc.PublicationResult(False, self.store.active_generation(), (), run_id)

        # The hide list in force NOW applies to the whole capture, the watermark included.
        try:
            hide_at_publish = self._hide_list_for_capture(cfg)
        except Exception as exc:  # fail closed
            _LOG.error("hide_list_unreadable_at_publish err=%s", type(exc).__name__)
            self.store.record_refresh_run(run_id, _RUN_FAILED)
            return rc.PublicationResult(False, self.store.active_generation(), (), run_id, message_id=_MSG_PRIVACY)
        captures = [self._scrub_capture_marks(c, hide_at_publish) for c in captures]

        updated_ids = {c.source_id for c in captures}
        invalid_marks: list[tuple[str, str]] = []  # (source id, reason) of stored watermarks the current secret cannot vouch for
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
            try:  # A5: the settings in force NOW, read under the commit lock (not the copy loaded when publish began)
                cfg_now = self._config_service.load()
                min_length_now = int(cfg_now.get("privacy.release_check_min_length"))
            except Exception as exc:
                _LOG.error("settings_unreadable_at_commit err=%s", type(exc).__name__)
                raise ks.StoreRefusedError(_MSG_PRIVACY) from exc
            sql_now = sql_source_ids(cfg_now)
            preserved = [i for i in existing_items if item_owner(i, sql_now) not in updated_ids]
            new_marks = dict(existing_marks)
            existing_snaps: dict[str, str] = {}
            raw_snap = read_active_file(_SNAPSHOTS_FILE_NAME)
            if raw_snap is not None:
                try:
                    loaded = json.loads(raw_snap.decode("utf-8"))
                    if isinstance(loaded, dict):
                        existing_snaps = {str(k): str(v) for k, v in loaded.items()}
                except (ValueError, UnicodeDecodeError) as exc:
                    _LOG.error("snapshots_unreadable err=%s", type(exc).__name__)
                    existing_snaps = {}
            new_snaps = dict(existing_snaps)
            for cap in captures:
                if cap.cursor.watermark is not None:
                    new_marks[cap.source_id] = cap.cursor.watermark
                if cap.snapshot_at is not None:
                    new_snaps[cap.source_id] = cap.snapshot_at.isoformat()
                else:
                    new_snaps.pop(cap.source_id, None)
            hide_now = self._hide_list(cfg_now, read_active_file)
            # the items of a Build are judged by its own scan's hidden names too, so the first Build is judged like every later one
            judge = hide_now | {km.normalize_hidden_name(str(n)) for n in also_hidden}
            declared = self._hidden_names_loader(cfg_now, None) if self._hidden_names_loader is not None else ()
            previous_structures = _structure_snapshots(read_active_file(_STRUCTURE_SNAPSHOTS_NAME))
            structures = {k: v.model_dump(mode="json") for k, v in previous_structures.items()}
            for cap in captures:
                snap = cap.structure  # B6: the structure of THIS capture, never one kept per source
                if snap is None:
                    structures.pop(cap.source_id, None)
                else:
                    # Not added to the global hide list: a scan-sensitive column is table-qualified, import_knowledge already left
                    # it out of the items, and G4 reads its tag (a bare name such as "id" would block every other table).
                    structures[cap.source_id] = snap.model_dump(mode="json")
            for cap in captures:
                fields = cap.watermark_fields
                raw_mark = cap.cursor.watermark
                if fields is not None and fields & hide_now and not sensitive.is_hashed_mark(raw_mark or "", _HASHED_MARK, _MARK_NO_KEY):
                    raise ks.StoreRefusedError(_MSG_PRIVACY)  # hide list grew again during the commit wait
                if cap.hidden is not None:
                    used_then, cols, _ = cap.hidden
                    if (cols & hide_now) - used_then:
                        self._late_hidden.add(cap.source_id)
                        # Items were built with a field that is hidden now; they cannot be re-split: capture again.
                        raise ks.StoreRefusedError(_MSG_PRIVACY)
            # SQL captures were split row by row already; ready-made items are split here, before storage.
            captured: dict[str, tuple[frozenset[str], frozenset[str], list[tuple[str, Any]]]] = {}
            column_lists: dict[str, dict[str, dict[str, list[str]]]] = {}  # per source: proven relationship columns
            records: dict[str, dict[str, Any]] = {}  # per source: salted digests of the withheld values (memory only)
            safe_items: list[km.KnowledgeItem] = []
            judged_items: list[km.KnowledgeItem] = []  # same items before the hidden names are removed
            hidden_field_names: dict[str, list[str]] = {}  # field NAMES only (from unstripped items, never values)
            for source_id in sorted(updated_ids):
                own = [i for i in new_items if item_owner(i, sql_now) == source_id]
                mine = [c for c in captures if c.source_id == source_id]
                notes = [c.hidden for c in mine if c.hidden is not None]
                # what the publication's OWN captures say; two captures of one source: everything either one withheld counts
                used = frozenset.intersection(*(n[0] for n in notes)) if notes else hide_now
                selected = frozenset().union(*(n[1] for n in notes))
                withheld = [pair for n in notes for pair in n[2]]
                scanned = next((cap.structure for cap in mine), None)
                own = _offered_links(own, scanned, judge)
                if len(notes) < len(mine):  # ready-made items are split here, before storage
                    raw_fields, _ = _source_fields(own)
                    hidden_field_names[source_id] = [
                        name for name in raw_fields if km.normalize_hidden_name(name) in hide_now
                    ]
                    column_lists[source_id] = {
                        ident: lists for item in own
                        for ident, lists in _relation_column_lists([item], scanned, judge).items()
                    }
                    own, ready_selected, ready_withheld = _split_ready_items(own, judge, column_lists[source_id])
                    used, selected, withheld = used & hide_now, selected | ready_selected, withheld + list(ready_withheld)
                captured[source_id] = (used, selected, withheld)
                # GATE IN: the one checkpoint before storage. Neither the value nor the NAME of a hidden field stays in an
                # item, at any level; hashes are recomputed after cleaning.
                record = sensitive.hidden_value_record(
                    [v for _, v in captured[source_id][2]], _new_salt(), min_length=min_length_now
                )
                records[source_id] = record
                judged_items.extend(own)
                safe_items.extend(item_gate.gate_in(own, source_id=source_id, hidden_names=judge, record=record,
                                                    column_lists=column_lists.get(source_id)))
            other_new = [i for i in new_items if item_owner(i, sql_now) not in updated_ids]
            safe_items.extend(item_gate.gate_in(other_new, source_id="", hidden_names=hide_now, record=None))
            judged_items.extend(other_new)
            # Cursor and watermark pass the same gate: a hidden value in them is replaced by a hash.
            gated_cursors = []
            for cap in captures:
                record = records[cap.source_id]
                mark = item_gate.gate_in_mark(
                    cap.cursor.watermark, hidden_names=hide_now, record=record, prefix=_HASHED_MARK, hasher=self._hash_mark, no_key_label=_MARK_NO_KEY
                )
                cursor = item_gate.gate_in_mark(
                    cap.cursor.cursor, hidden_names=hide_now, record=record, prefix=_HASHED_CURSOR, hasher=self._hash_mark, no_key_label=_MARK_NO_KEY
                )
                gated_cursors.append(rc.SourceCursor(cap.source_id, cursor, mark))
                if mark is not None:
                    new_marks[cap.source_id] = mark
            cursors[:] = gated_cursors
            self._check_mark_secret(existing_marks, captures, invalid_marks)
            merged_items = preserved + safe_items
            # run-layer L6: what changed against the stored structure, in THIS publish
            from autorag.engine import knowledge_build as kb
            from autorag.engine import layer_changes as lc

            summary: dict[str, int] | None = None
            for cap in captures:
                if cap.structure is not None and cap.source_id in previous_structures:
                    merged_items, summary = lc.apply(merged_items, previous_structures[cap.source_id], cap.structure,
                                                     kb.confirmations_from_items(merged_items), befores.get(cap.source_id),
                                                     _dt_today())
            # no protected column keeps a named entry, also one that became protected since it was written
            merged_items = lc.neutral(merged_items,
                                      [*previous_structures.values(), *(c.structure for c in captures if c.structure is not None)],
                                      {*hide_now, *also_hidden}, kb.confirmations_from_items(merged_items))
            source_ids = set(new_marks) | updated_ids | ({item_owner(item, sql_now) for item in merged_items} - {""})
            prior_classifications: dict[str, Any] = {}
            raw_classifications = read_active_file(_SOURCE_CLASSIFICATIONS_NAME)
            if raw_classifications is not None:
                try:
                    loaded = json.loads(raw_classifications.decode("utf-8"))
                    if isinstance(loaded, dict):
                        prior_classifications = loaded
                except (ValueError, UnicodeDecodeError) as exc:
                    # Carried sources lose their proof and refuse ("not_classified").
                    _LOG.error("classifications_unreadable err=%s", type(exc).__name__)
                    prior_classifications = {}
            classification_rows = {
                source_id: prior_classifications[source_id]
                for source_id in source_ids - updated_ids
                if source_id in prior_classifications
            }
            classification_rows.update(
                self._classify_published_sources(
                    preserved + judged_items, updated_ids, cfg_now, refreshed_ids=updated_ids, hidden_names=hide_now,
                    stored_items=merged_items, hidden_field_names=hidden_field_names,
                    structures={cap.source_id: cap.structure for cap in captures if cap.structure is not None},
                    discoveries={cap.source_id: cap.discovery for cap in captures if cap.discovery is not None},
                )
            )
            for source_id in updated_ids:
                self._record_hidden(classification_rows[source_id], captured[source_id], min_length_now)
            # a change entry carries a column name: a hidden column's name is written nowhere but in the hidden-names list
            unwritable = {km.normalize_hidden_name(n) for n in (*hide_now, *also_hidden, *(
                name for row in classification_rows.values() for name in row.get("excluded_fields") or ()), *(
                column.name for cap in captures if cap.structure is not None for table in cap.structure.tables
                for column in table.columns if column.sensitive))}
            merged_items = [item for item in merged_items if item.kind != lc.KIND
                            or km.normalize_hidden_name(item.subject.rsplit(".", 1)[-1]) not in unwritable]
            payload: dict[str, list[km.KnowledgeItem] | bytes] = {
                ks.ITEMS_FILE_NAME: merged_items,
                _SNAPSHOTS_FILE_NAME: json.dumps(new_snaps, sort_keys=True).encode("utf-8"),
                _SOURCE_CLASSIFICATIONS_NAME: json.dumps(classification_rows, sort_keys=True, ensure_ascii=False).encode("utf-8"),
            }
            if structures:
                payload[_STRUCTURE_SNAPSHOTS_NAME] = json.dumps(structures, sort_keys=True, ensure_ascii=False).encode("utf-8")
            if summary is not None:  # the same bytes for every update without a change: nothing new is written
                payload[lc.SUMMARY_FILE] = json.dumps(summary, sort_keys=True).encode("utf-8")
            values_file: dict[str, Any] = {}
            raw_values = read_active_file(vs.VALUES_FILE)
            if raw_values is not None:
                try:
                    values_file = {sid: doc for sid, doc in vs.load(self.store, raw_values).items() if sid not in updated_ids}
                except (ValueError, UnicodeDecodeError) as exc:
                    _LOG.error("values_unreadable err=%s", type(exc).__name__)
            values_file.update(self._prepare_values(captures, classification_rows, merged_items, payload, read_active_file,
                                                    {*hide_now, *also_hidden}))
            if values_file or raw_values is not None:  # once made, the file is part of every later generation
                payload[vs.VALUES_FILE] = vs.save(self.store, values_file)
            # Every other file of the active generation is carried (read here, under the commit lock): binding proof, source
            # reviews, hidden names, discovery snapshot and any later file survive a refresh. The two privacy files are checked.
            owned = {_SNAPSHOTS_FILE_NAME, _SOURCE_CLASSIFICATIONS_NAME, _STRUCTURE_SNAPSHOTS_NAME, vs.VALUES_FILE}  # written (or emptied) above
            proof_source = ""
            waiting: dict[str, str] = {}
            for carried in self.store.active_file_names():
                if carried in payload or carried in owned:
                    continue
                carried_bytes = read_active_file(carried)
                if carried_bytes is None:
                    continue
                if carried == _HIDDEN_NAMES_NAME:
                    loaded_names = json.loads(carried_bytes.decode("utf-8"))
                    if not isinstance(loaded_names, list):
                        raise ks.StoreRefusedError(_MSG_PRIVACY)
                elif carried == _DISCOVERY_SNAPSHOT_NAME:
                    discovery.read_snapshot(carried_bytes)
                elif carried == _BINDING_PROOF_NAME:
                    carried_bytes, proof_source, waiting = self._carried_proof(carried_bytes, updated_ids, fresh_proofs)
                payload[carried] = carried_bytes
            from autorag.engine import source_review as sr  # late import: the review module imports this one

            for cap in captures:  # a column or table a refresh found waits for the admin, listed in the SAME publish
                if cap.structure is not None and cap.source_id in previous_structures:
                    raw_review = payload.get(sr.REVIEW_FILE)
                    listed = sr.mark_new_columns(raw_review if isinstance(raw_review, bytes) else b"{}", cap.source_id,
                                                 previous_structures[cap.source_id], cap.structure,
                                                 rows=(classification_rows.get(cap.source_id) or {}).get("columns") or {},
                                                 config_service=self._config_service)
                    if raw_review is not None or listed != b"{}":
                        payload[sr.REVIEW_FILE] = listed
            if also_hidden:  # listed with the carried names (union): between this publish and the build's end nothing shows
                carried_names = json.loads(payload[_HIDDEN_NAMES_NAME].decode("utf-8")) if _HIDDEN_NAMES_NAME in payload else []
                payload[_HIDDEN_NAMES_NAME] = json.dumps(sorted({str(n) for n in (*carried_names, *also_hidden)}),
                                                         ensure_ascii=False).encode("utf-8")
            if _BINDING_PROOF_NAME not in payload and len(fresh_proofs) == 1:  # the first proof of a source, measured by the capture
                payload[_BINDING_PROOF_NAME] = next(iter(fresh_proofs.values()))
            if proof_source and waiting:
                current = payload.get(sr.REVIEW_FILE)
                payload[sr.REVIEW_FILE] = self._review_with_waiting(current if isinstance(current, bytes) else None, proof_source,
                                                                    waiting)
            return payload, new_marks


        befores = {c.source_id: self._model_before(c.source_id) for c in captures if c.structure is not None}
        cursors = [c.cursor for c in captures]
        fresh_proofs = self._fresh_proofs(captures)  # B6: measured on each capture's own scan, before the publish
        try:
            pub = self.store.publish(
                {},
                _merge=_merge_under_lock,
                _before_commit=(lambda: not cancelled()) if cancelled is not None else None,
                source_cursors=cursors,
                run_id=run_id,
            )
        except (ks.StoreRefusedError, item_gate.GateRefused, OSError, ValueError) as exc:
            self.store.record_refresh_run(run_id, _RUN_FAILED)
            msg_id = exc.message_id if isinstance(exc, (ks.StoreRefusedError, item_gate.GateRefused)) and exc.message_id else _MSG_PRIVACY
            return rc.PublicationResult(False, self.store.active_generation(), (), run_id, message_id=msg_id,
                                        failure_kind=getattr(exc, "failure_kind", None))
        self._audit_invalid_marks(invalid_marks)
        try:
            with self.store.reader_for(pub.gen_id) as reader:
                raw_classifications = json.loads(reader.read_file(_SOURCE_CLASSIFICATIONS_NAME).decode("utf-8"))
            for source_id, row in raw_classifications.items():
                if source_id in updated_ids and row.get("release_check_skipped"):
                    self.store._audit(
                        "privacy_release_check_skipped", "PRV-RELEASE-01",
                        source_id=source_id, message_id=_MSG_RELEASE_SKIPPED,
                        field_names=row["release_check_skipped"],
                    )
                if row.get("state") == "unknown":
                    self.store._audit(
                        "privacy_source_classification_refused", "PRV-CLASSIFY-01",
                        source_id=source_id, reason=row.get("reason") or "incomplete",
                        field_names=[f.get("name") for f in row.get("fields", []) if f.get("name")],
                    )
        except (OSError, ValueError, KeyError, sqlite3.Error, ks.StoreRefusedError) as exc:
            # The generation is already published and unknown sources still refuse; only the admin note is missing.
            _LOG.error("classification_refusals_unrecorded err=%s", type(exc).__name__, extra={"run_id": run_id})
        refused, self._not_storable = self._not_storable, []
        vs.purge_quietly(self.store, refused)  # older files lose what may not be stored; unused files go
        return rc.PublicationResult(True, pub.gen_id, tuple(cursors), run_id)

    def _model_before(self, source_id: str) -> Any:
        """The answer model of the version in use (links, usual dates) for the comparison; unreadable = None, then only the
        columns themselves are compared."""
        from autorag.engine import generated_measures as gm

        try:
            return gm.current_build(self.store, source_id, config_service=self._config_service)
        except Exception as exc:  # noqa: BLE001
            _LOG.error("model_before_update_not_read err=%s", type(exc).__name__)
            return None

    def _prepare_values(self, captures: Sequence[rc.SourceCapture], classification_rows: Mapping[str, Any],
                        items: Sequence[km.KnowledgeItem], payload: Mapping[str, Any],
                        read_active_file: Callable[[str], bytes | None], hidden: Collection[str]) -> dict[str, Any]:
        """run-speed: the value stores of the captured sources, made BEFORE this generation is switched on. A failure refuses
        the publication: the old generation and its store stay active."""
        out: dict[str, Any] = {}
        if self._value_preparer is None:
            return out
        from autorag.engine import answer_model as am  # late imports: these modules import this one
        from autorag.engine import knowledge_build as kb
        from autorag.engine import source_review as sr

        names = {str(n) for n in hidden}
        raw_names = read_active_file(_HIDDEN_NAMES_NAME)
        if raw_names is not None:
            names |= {str(n) for n in json.loads(raw_names.decode("utf-8"))}
        for cap in captures:
            row = classification_rows.get(cap.source_id)
            if cap.structure is None or not isinstance(row, Mapping) or not isinstance(row.get("columns"), Mapping):
                continue
            usable = row.get("state") in ("clean", "has")
            tags = {str(path): str(entry.get("tag")) for path, entry in row["columns"].items() if isinstance(entry, Mapping)}
            accepted = sr.accepted(items, cap.source_id).get("columns") or {}
            classes = {}
            for table in cap.structure.tables:
                for column in table.columns:
                    path = sr.path_of(table, column)
                    tag = tags.get(path, TAG_UNCHECKED) if usable else TAG_UNCHECKED
                    tag = tag if tag in COLUMN_TAGS else TAG_UNCHECKED
                    classes[(table.schema_name, table.name, column.name)] = accepted.get(path, tag) if tag == TAG_UNCHECKED else tag
            # what may not be stored (now): hidden, personal, kept hidden by the admin. Taken out of older files too.
            kept = am.kept_hidden_columns(kb.confirmations_from_items(items))
            for table in cap.structure.tables:
                plan = am.physical_name(cap.structure.dialect, table.schema_name, table.name)
                for column in table.columns:
                    key = (table.schema_name, table.name, column.name)
                    if (plan, column.name) in kept:
                        classes[key] = TAG_UNCHECKED
            usable_now = am.usable_columns(cap.structure, classes, tuple(names))[1]
            for table in cap.structure.tables:
                plan = am.physical_name(cap.structure.dialect, table.schema_name, table.name)
                self._not_storable += [vs.column_path(cap.source_id, plan, column.name) for column in table.columns
                                       if (plan, column.name) not in usable_now]
            try:
                document = self._value_preparer(cap.source_id, cap.structure, classes, names)
            except Exception as exc:
                _LOG.error("values_not_prepared source=%s,err=%s", cap.source_id, type(exc).__name__)
                raise ks.StoreRefusedError(_MSG_REF_04) from exc
            if document is not None:
                out[cap.source_id] = document
        return out

    def catch_up_missed_runs(
        self,
        pending_sources: Sequence[str],
        runner: Callable[[str], rc.SourceCapture],
    ) -> dict[str, rc.PublicationResult]:
        with source_operation_lock(self.store):
            return self._catch_up_missed_runs_locked(pending_sources, runner)

    def _catch_up_missed_runs_locked(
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
            result = self.publish([capture], run_id)
            if not result.published and src_id in self._late_hidden:
                # A captured column was hidden after capture: refresh ONCE more with the new hide list.
                self._late_hidden.discard(src_id)
                run_id = f"catchup-{src_id}-{uuid.uuid4().hex[:8]}"
                try:
                    result = self.publish([runner(src_id)], run_id)
                except Exception:
                    self.store.record_refresh_run(run_id, _RUN_FAILED)
                    result = rc.PublicationResult(False, self.store.active_generation(), (), run_id)
                if not result.published:
                    # The admin record carries the plain instruction (field names are never written here).
                    self.store._audit(
                        "privacy_publish_refused_late_hide", "PRV-LATEHIDE-01", source_id=src_id,
                        message_id=_MSG_LATE_HIDE,
                    )
            self._late_hidden.discard(src_id)
            results[src_id] = result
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
        self._cache_items: dict[rc.CacheIdentity, tuple[str, ...]] = {}  # item ids behind each cached answer (admin record)
        self._cache_lock = threading.Lock()

    @staticmethod
    def _privacy_judgement(
        classifications: Mapping[str, Any],
        items: Sequence[km.KnowledgeItem],
        source_ids: Collection[str],
        effective_hidden: Collection[str],
        published: Collection[str] = (),
        sql_sources: Collection[str] = (),
    ) -> list[dict[str, Any]]:
        """One fail-closed judgement for file, loader, and cache-hit paths."""
        targets = {str(src) for src in source_ids if str(src).strip()}
        hidden = {km.normalize_hidden_name(str(name)) for name in effective_hidden if str(name).strip()}
        refusals: list[dict[str, Any]] = []
        if not targets:
            return [{"source_id": "", "reason": _REASON_NOT_CLASSIFIED, "field_names": []}]
        by_source: dict[str, list[km.KnowledgeItem]] = {src: [] for src in targets}
        for item in items:
            src = item_owner(item, sql_sources)
            if src in by_source:
                by_source[src].append(item)
        rendered = "; ".join(str(i.content.get("text", "")) for found in by_source.values() for i in found)
        for source_id in sorted(targets):
            row = classifications.get(source_id)
            if row is None and not by_source[source_id] and source_id not in published:
                continue  # never published: nothing to release; freshness refuses it (unknown age)
            if not isinstance(row, Mapping):
                refusals.append({"source_id": source_id, "reason": "not_classified", "field_names": []})
                continue
            try:
                content_hash, schema_hash, _, complete = _classification_hashes(source_id, by_source[source_id])
                # A published structure may have no items (only keyless, unrelated tables): its row, not an item, is the proof.
                structure = isinstance(row.get("sampling"), Mapping) and row["sampling"].get("method") == _BASIS_STRUCTURE
                if not complete or (not by_source[source_id] and not structure) or row.get("state") == "unknown":
                    refusals.append({
                        "source_id": source_id,
                        "reason": str(row.get("reason") or "incomplete"),
                        "field_names": [f.get("name") for f in row.get("fields", []) if isinstance(f, Mapping) and f.get("name")],
                    })
                    continue
                if row.get("content_sha256") != content_hash or row.get("schema_sha256") != schema_hash:
                    refusals.append({"source_id": source_id, "reason": "incomplete", "field_names": []})
                    continue
                if row.get("state") not in {"clean", "has"}:
                    refusals.append({"source_id": source_id, "reason": "not_classified", "field_names": []})
                    continue
                fields = [
                    str(field["name"]) for field in row.get("fields", [])
                    if isinstance(field, Mapping) and field.get("sensitive") and field.get("name")
                ]
                uncovered = [name for name in fields if km.normalize_hidden_name(name) not in hidden]
                excluded = {km.normalize_hidden_name(str(n)) for n in row.get("excluded_fields", [])}
                hidden_since = [
                    str(field["name"]) for field in row.get("fields", [])
                    if km.normalize_hidden_name(str(field["name"])) in hidden
                    and km.normalize_hidden_name(str(field["name"])) not in excluded
                ]
                record = row.get("hidden_values")
                if row.get("state") == "has" and uncovered:
                    refusals.append({"source_id": source_id, "reason": "field_not_hidden", "field_names": uncovered})
                elif row.get("state") == "has" and not fields:
                    refusals.append({"source_id": source_id, "reason": "incomplete", "field_names": []})
                elif hidden_since:
                    # Hidden after this text was built: refuse until the next refresh rebuilds it.
                    refusals.append({"source_id": source_id, "reason": "hidden_after_publish", "field_names": hidden_since})
                elif record is not None and sensitive.contains_hidden_value(rendered, record):
                    refusals.append({
                        "source_id": source_id, "reason": "hidden_value_in_answer",
                        "field_names": sorted(str(n) for n in row.get("excluded_fields", [])),
                    })
            except Exception as exc:
                refusals.append({"source_id": source_id, "reason": f"judgement_failed:{type(exc).__name__}", "field_names": []})
        return refusals

    def _privacy_inputs(self, reader: ks.Reader | None) -> _PrivacyInputs:
        """What the pinned generation says about privacy: snapshot, per-source classifications, pack hide list, published ids."""
        snapshot: discovery.Snapshot | None = None
        pack_names: set[str] = set()
        published: set[str] = set()
        classifications: dict[str, Any] = {}
        if reader is None:
            return _PrivacyInputs(snapshot, classifications, frozenset(pack_names), frozenset(published))
        published = set(self.store.watermarks(reader.gen_id)) | set(self._read_snapshots_from_reader(reader))
        gen_dir = reader._store.gen_dir(reader.gen_id)  # noqa: SLF001
        manifest = json.loads((gen_dir / ks.MANIFEST_NAME).read_text(encoding="utf-8"))
        listed = set(manifest.get("files", {}))
        if _DISCOVERY_SNAPSHOT_NAME in listed or (gen_dir / _DISCOVERY_SNAPSHOT_NAME).exists():
            snapshot = discovery.read_snapshot(reader.read_file(_DISCOVERY_SNAPSHOT_NAME))
        if _SOURCE_CLASSIFICATIONS_NAME in listed:
            raw_classifications = json.loads(reader.read_file(_SOURCE_CLASSIFICATIONS_NAME).decode("utf-8"))
            if isinstance(raw_classifications, dict):
                classifications = raw_classifications
        if _HIDDEN_NAMES_NAME in listed or (gen_dir / _HIDDEN_NAMES_NAME).exists():
            loaded_json = json.loads(reader.read_file(_HIDDEN_NAMES_NAME).decode("utf-8"))
            if not isinstance(loaded_json, list):
                raise ValueError(get_message("MSG-PRV-01"))
            pack_names.update(str(n) for n in loaded_json if str(n).strip())
        return _PrivacyInputs(snapshot, classifications, frozenset(pack_names), frozenset(published))

    def _effective_hidden(
        self, cfg: EngineConfig, reader: ks.Reader | None, inputs: _PrivacyInputs, caller_hidden_names: Collection[str]
    ) -> frozenset[str]:
        """The hide list in force for these inputs: loader (or settings + pack file) plus the caller's names."""
        caller_set = {str(n) for n in caller_hidden_names if str(n).strip()}
        if self._hidden_names_loader is not None:
            return frozenset({str(n) for n in self._hidden_names_loader(cfg, reader) if str(n).strip()} | caller_set)
        return frozenset(set(ki.hidden_names(cfg, inputs.snapshot)) | set(inputs.pack_names) | caller_set)

    def _resolve_hidden_names(
        self,
        cfg: EngineConfig,
        reader: ks.Reader | None,
        caller_hidden_names: Collection[str],
        *,
        items: Sequence[km.KnowledgeItem] = (),
        source_ids: Collection[str] = (),
    ) -> frozenset[str]:
        inputs = self._privacy_inputs(reader)
        effective = self._effective_hidden(cfg, reader, inputs, caller_hidden_names)
        refusals = self._privacy_judgement(
            inputs.classifications, items, source_ids, effective, inputs.published, sql_source_ids(cfg)
        )
        if refusals:
            self._record_privacy_refusals(reader, refusals)
            raise ValueError(get_message("MSG-PRV-01"))
        return effective

    @staticmethod
    def _record_privacy_refusals(reader: ks.Reader | None, refusals: Sequence[Mapping[str, Any]]) -> None:
        if reader is None:
            return
        for row in refusals:
            try:
                reader._store._audit(  # noqa: SLF001
                    "privacy_answer_refused", "PRV-ANSWER-01",
                    source_id=str(row.get("source_id") or ""), reason=str(row.get("reason") or "not_classified"),
                    field_names=[str(name) for name in row.get("field_names", []) if str(name)],
                )
            except (OSError, sqlite3.Error, ks.StoreRefusedError) as exc:
                _LOG.error("privacy_refusal_unrecorded err=%s", type(exc).__name__)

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

    def _audit_privacy_for_denial(
        self, reader: ks.Reader | None, source_ids: Sequence[str], hidden_names: Collection[str]
    ) -> None:
        """Admin record only, AFTER the denial is decided: the real privacy reason behind a denied request.

        Nothing here can change the reply: every failure is logged and swallowed."""
        try:
            items = reader.read_items() if reader is not None else []
            self._resolve_hidden_names(
                self._config_service.load(), reader, hidden_names, items=items, source_ids=source_ids
            )
        except Exception as exc:
            _LOG.error("privacy_judgement_for_denial err=%s", type(exc).__name__)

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
        resource_ids: Sequence[str] = (),
        generation: int | None = None,
    ) -> tuple[rc.AnswerHandoff | None, list[km.KnowledgeItem], set[str], str | None, str | None, bool, frozenset[str]]:
        if trace is not None:
            trace.append("acl_check")
        targets = _acl_targets(source_ids, resource_ids)
        auth = self.acl.check(principal_id, targets) if targets else rc.AuthorizationSnapshot(
            principal_id, (), self.acl.current_version(), False)
        if not auth.allowed:
            # GATE OUT (a): the ACL decision comes first and reads no item. The reply is the same for every data state.
            self._audit_privacy_for_denial(reader, source_ids, hidden_names)
            return None, [], set(), None, _MSG_ACL_DENIED, True, frozenset()
        gen_id = generation if generation is not None else (reader.gen_id if reader is not None else 0)
        pin = rc.GenerationPin(generation=gen_id, token=uuid.uuid4().hex)
        marks = self.store.watermarks(gen_id) if gen_id else {}
        relevant_marks = tuple(sorted((k, v) for k, v in marks.items() if k in source_ids)) if source_ids else ()
        snaps = self._read_snapshots_from_reader(reader)
        items = reader.read_items() if reader is not None else []

        try:
            cfg = self._config_service.load()
            sql_ids = sql_source_ids(cfg)
            mask_enabled = bool(cfg.get(str(self._config_service.engine_setting("discovery_catalog", "mask_config_key"))))
            # Privacy stays fail-closed for authorized callers (an unauthorized caller was refused above).
            effective_hidden = self._resolve_hidden_names(cfg, reader, hidden_names, items=items, source_ids=source_ids)
        except Exception as exc:
            # Refuse on any failure; the type is logged (classification refusals are also audited above).
            _LOG.error("privacy_check_refused err=%s", type(exc).__name__)
            return None, items, set(), None, "MSG-PRV-01", True, frozenset()

        source_kinds = {
            item_owner(i, sql_ids): i.source.kind
            for i in items
            if item_owner(i, sql_ids) and i.source is not None  # an item without a source (traceable=False) has no kind
        }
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
            hidden_names_key=_hidden_names_digest(effective_hidden),
        )
        handoff = rc.AnswerHandoff(
            question=question,
            principal_id=principal_id,
            authorization=auth,
            pin=pin,
            source_watermarks=relevant_marks,
            cache_identity=cache_id,
            freshness=tuple(freshness_pairs),
            resource_ids=tuple(resource_ids),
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
        resource_ids: Sequence[str] = (),
        generation: int | None = None,
    ) -> rc.AnswerHandoff:
        """`resource_ids`: the ACL paths (tables or columns inside `source_ids`) the answer will read; given, the ACL decides on
        exactly these, so table-only rights work and nothing else of the source is authorized. A refusal raises
        `rc.PrepareRefused` (a RuntimeError whose text is the catalogue text) with the message id."""
        active = generation if generation is not None else self.store.active_generation()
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
                resource_ids=resource_ids,
                generation=active,
            )
            if handoff is None:  # a denied caller (MSG-ACL-01) gets no handoff either
                message_id = blocked_msg or _MSG_PRIVACY
                raise rc.PrepareRefused(message_id, get_message(message_id))
            return handoff

    def release_identity(self, handoff: rc.AnswerHandoff) -> rc.CacheIdentity | str:
        """The cache identity computed FRESH at release time, for the release check to compare field by field with the one of
        `prepare`: rights and ACL version, the ACTIVE generation, its watermarks, the mask setting and the hide list in force now,
        and the sources whose freshness passes NOW in the handoff's mode. Nothing is copied from the handoff except what names the
        request (question, principal, sources, resources, mode). Returns a message id when prepare would refuse now.
        Caller-supplied hidden names or age limits of the original prepare are not repeated, so such a handoff never matches
        (refused, never released on a weaker check)."""
        try:
            mode = rc.FreshnessMode(handoff.cache_identity.mode)
        except ValueError:
            return _MSG_ACL_DENIED
        active = handoff.pin.generation
        ctx = self.store.reader_for(active) if active is not None else nullcontext(None)
        with ctx as reader:
            fresh, _, _, _, blocked_msg, _, _ = self._prepare_with_reader(
                reader,
                handoff.question,
                handoff.principal_id,
                source_ids=tuple(src for src, _ in handoff.freshness),
                mode=mode,
                resource_ids=handoff.resource_ids,
                generation=active,
            )
        if fresh is None:
            return blocked_msg or _MSG_PRIVACY
        began = handoff.pin.generation
        if self.store.only_words_since(began, fresh.cache_identity.knowledge_generation):
            # only learned words are new: no change for this question; every other field stays as read now
            return dataclasses.replace(fresh.cache_identity, knowledge_generation=began)
        return fresh.cache_identity

    def current_hidden_names(self) -> frozenset[str]:
        """The hide list in force now, exactly as `prepare` builds it (settings, the active generation, the loader). An unreadable
        list raises: the caller fails closed."""
        cfg = self._config_service.load()
        active = self.store.active_generation()
        ctx = self.store.reader_for(active) if active is not None else nullcontext(None)
        with ctx as reader:
            return self._effective_hidden(cfg, reader, self._privacy_inputs(reader), ())

    @staticmethod
    def hidden_names_key(hidden_names: Collection[str]) -> str:
        """The cache identity's key of a hide list (the same digest as `CacheIdentity.hidden_names_key`)."""
        return _hidden_names_digest(hidden_names)

    def _denied(self, message_id: str, source_ids: Sequence[str]) -> AnswerResponse:
        """The one denial response: no handoff, no data-state. The admin record keeps the message id and the sources asked for."""
        try:
            self.store._audit("answer_denied", "ACL-DENY-01", message_id=message_id, source_ids=[str(s) for s in source_ids])  # noqa: SLF001
        except (OSError, sqlite3.Error, ks.StoreRefusedError) as exc:
            _LOG.error("denial_unrecorded err=%s", type(exc).__name__)
        return AnswerResponse(False, "", (), message_id, False, None, None)

    def recheck_before_release(
        self,
        handoff: rc.AnswerHandoff,
        resource_ids: Sequence[str] = (),
    ) -> rc.AuthorizationSnapshot:
        targets = tuple(resource_ids) or handoff.resource_ids or tuple(src for src, _ in handoff.freshness)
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
        # Hidden names are removed whatever mask_enabled says (it controls only contact/customer values).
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
                generation=active,
            )
            if handoff is None:
                if blocked_msg == _MSG_ACL_DENIED:
                    # A denial carries no handoff data (no watermarks, freshness or generation): same for every source.
                    return self._denied(_MSG_ACL_DENIED, source_ids)
                return AnswerResponse(False, "", (), blocked_msg or _MSG_PRIVACY, False, None, None)

            if blocked_msg is not None or not allowed_sources:
                return AnswerResponse(False, "", (), blocked_msg or "MSG-REF-03", False, None, handoff)

            try:  # generation-bound privacy facts, read once while the generation is pinned
                pinned = self._privacy_inputs(reader)
            except Exception as exc:
                _LOG.error("privacy_inputs_unreadable err=%s", type(exc).__name__)
                return AnswerResponse(False, "", (), _MSG_PRIVACY, False, None, None)
            release = _Release(
                handoff, frozenset(allowed_sources), tuple(source_ids), tuple(hidden_names), effective_hidden, mask_enabled,
                hist_label, pinned, reader,
            )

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
                    if on_before_release is not None:
                        on_before_release()
                    return self._release(release, cached=cached, items=())

            if trace is not None:
                trace.append("retrieval")
            try:
                sql_ids = sql_source_ids(self._config_service.load())
            except Exception as exc:
                _LOG.error("settings_unreadable_at_retrieval err=%s", type(exc).__name__)
                return AnswerResponse(False, "", (), _MSG_PRIVACY, False, None, None)
            items = [i for i in pinned_items if item_owner(i, sql_ids) in allowed_sources]

        if on_before_release is not None:
            on_before_release()

        recheck = self.recheck_before_release(handoff, tuple(allowed_sources))
        if not recheck.allowed:
            return self._denied(_MSG_ACL_CHANGED, source_ids)

        if on_after_final_check is not None:
            on_after_final_check()

        return self._release(release, cached=None, items=items)

    def apply_hide_change(self, change: Callable[[], Any]) -> Any:
        """Run an admin's hide-list change under the release lock.

        Once this returns, no answer that is handed over later contains the field (the release step reads the hide
        list under the same lock), and an answer that is being handed over right now finishes first."""
        with self.acl.coordination_lock():
            return change()

    def _release(self, release: _Release, *, cached: AnswerResponse | None, items: Sequence[km.KnowledgeItem]) -> AnswerResponse:
        """GATE OUT. The release point is defined ONCE, for fresh, cached and historical answers alike. Under ONE lock, in this order:
        access check, emptied-item check, current hide list, whole-answer value check, admin audit row, cache write, and then
        `return response` as the LAST statement inside the lock. A settings save (`ConfigService.save`, same lock) therefore waits
        until the answer has left, and the next answer sees the new settings.

        Inside the lock runs only a short local DB write (the audit row) plus file reads of settings and hide list: no model, no SQL
        Server. If the audit row cannot be written the answer is refused (nothing is handed over unrecorded).
        NAMED LIMIT: a settings file edited by hand (outside the app) between the check and the return is not covered by the lock;
        the next answer reads the file fresh and is checked again."""
        handoff = release.handoff
        # Built before the lock from the prepare-time hide list; it is used only if the hide list is unchanged at the check.
        if cached is not None:
            text, evidence = cached.answer, cached.evidence_ids
            item_ids = self._cache_items.get(handoff.cache_identity, ())
        else:
            text = "; ".join(t for t in (str(i.content.get("text", "")) for i in items) if t)
            evidence = tuple(f"{_EVIDENCE_PREFIX}{n}" for n, _ in enumerate(items, start=1))
            item_ids = tuple(i.item_id for i in items)
        m_ans, m_ev, m_hist = self._mask_outputs(
            text, evidence, release.hist_label, mask_enabled=release.mask_enabled, hidden_names=release.effective_hidden
        )
        run_result: str | None = None
        with self.acl.coordination_lock(), self._cache_lock:
            if not self.recheck_before_release(handoff, tuple(release.allowed_sources)).allowed:
                run_result = _MSG_ACL_CHANGED  # access first: the same answer whatever else is wrong with the items
            elif cached is None and any(i.unusable_reason in (item_gate.EMPTIED, _MSG_PRIVACY) for i in items):
                run_result = _MSG_PRIVACY  # nothing is left of an item after cleaning, or data item about a hidden field: refuse
            else:
                try:
                    cfg = self._config_service.load()
                    now_hidden = self._effective_hidden(cfg, release.reader, release.pinned, release.caller_hidden)
                    mask_now = bool(cfg.get(str(self._config_service.engine_setting("discovery_catalog", "mask_config_key"))))
                except Exception as exc:  # the hide list cannot be read: fail closed
                    _LOG.error("hide_list_unreadable_at_release err=%s", type(exc).__name__)
                    run_result = _MSG_PRIVACY
                else:
                    if now_hidden != release.effective_hidden or mask_now != release.mask_enabled:
                        run_result = item_gate.MSG_HIDE_CHANGED  # settings changed since prepare: nothing is repaired or cached
                    else:
                        try:
                            item_gate.gate_out(m_ans, m_ev, m_hist, records=release.pinned.records(release.allowed_sources))
                        except item_gate.GateRefused as refused:
                            run_result = refused.message_id
                        else:
                            if cached is not None:
                                response = AnswerResponse(cached.allowed, m_ans, m_ev, cached.message_id, True, m_hist, handoff)
                            else:
                                response = AnswerResponse(True, m_ans, m_ev, None, False, m_hist, handoff)
                            if not self._audit_evidence_map(release.source_ids, response.evidence_ids, item_ids):
                                run_result = _MSG_PRIVACY  # the admin record could not be written: nothing is handed over
                            else:
                                if cached is None:
                                    self._cache[handoff.cache_identity] = response
                                    self._cache_items[handoff.cache_identity] = item_ids
                                return response
        if run_result == _MSG_ACL_CHANGED:
            return self._denied(_MSG_ACL_CHANGED, release.source_ids)
        self._audit_release_refused(run_result or _MSG_PRIVACY, release.source_ids)
        return AnswerResponse(False, "", (), run_result or _MSG_PRIVACY, False, None, None)

    def _audit_evidence_map(self, source_ids: Sequence[str], evidence_ids: Sequence[str], item_ids: Sequence[str]) -> bool:
        """The admin record of what each neutral id stands for. False when it could not be written."""
        try:
            self.store._audit(  # noqa: SLF001
                "answer_evidence_map", "PRV-EVIDENCE-01", source_ids=[str(s) for s in source_ids],
                evidence=dict(zip(evidence_ids, item_ids)),
            )
        except Exception as exc:
            _LOG.error("evidence_map_unrecorded err=%s", type(exc).__name__)
            return False
        return True

    def _audit_release_refused(self, message_id: str, source_ids: Sequence[str]) -> None:
        try:
            self.store._audit("answer_refused_at_release", "PRV-GATE-01", message_id=message_id, source_ids=[str(s) for s in source_ids])  # noqa: SLF001
        except (OSError, sqlite3.Error, ks.StoreRefusedError) as exc:
            _LOG.error("release_refusal_unrecorded err=%s", type(exc).__name__)
