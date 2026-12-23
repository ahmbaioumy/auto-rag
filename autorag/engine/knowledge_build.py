"""One knowledge build for one source (WO-APP3 D/E): discovery scan -> propose_joins -> import_knowledge -> prove_bindings -> publish.

Existing functions only; this module is glue. The generation holds the items, the discovery snapshot (`snapshot.json`, the name the
answer factory reads), the hidden names and the binding proof (`binding_proof.json`, point E).
Admin confirmations are stored as admin items (owner "admin") through the same store, so every rebuild carries them (C5). Publish is the only write and it is atomic: a build that fails at any step leaves the
active generation untouched. `progress(step, done, total)` is called before each step and once with "done", for the Build button.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import time
from datetime import datetime, timezone
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, ContextManager

from autorag.engine import answer_model as am
from autorag.engine import binding_proof as bp
from autorag.engine import discovery
from autorag.engine import join_evidence as je
from autorag.engine import knowledge_import as ki
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_refresh as kref
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService, EngineConfig
from autorag.engine.knowledge_store import KnowledgeStore, PublishResult
from autorag.engine.sql_connector import ConnectorSecurityError, ReadOnlySqlConnector

SNAPSHOT_FILE = kref._DISCOVERY_SNAPSHOT_NAME  # noqa: SLF001 - one stored name for the whole app
HIDDEN_NAMES_FILE = kref._HIDDEN_NAMES_NAME  # noqa: SLF001
READ_TIMES_FILE = kref._SNAPSHOTS_FILE_NAME  # noqa: SLF001 - source id -> when it was read; the G5 freshness check reads it
PROOF_FILE = "binding_proof.json"
STEPS = ("scan", "joins", "import", "bindings", "publish")
_ADMIN_KIND = "admin_confirmation"
_CONFIRMATION_FIELDS = tuple(f.name for f in dataclasses.fields(am.Confirmation))

Progress = Callable[[str, int, int], None]


@dataclasses.dataclass(frozen=True)
class KnowledgeSource:
    """Where one build reads from. `connect(allowed_tables)` opens a read-only connector; `catalog_tables` is what the catalog
    phase may read (empty for SQLite); `network()` wraps the build (e.g. the egress guard's socket intercept for SQL Server)."""

    source_id: str
    connect: Callable[[Sequence[str]], ReadOnlySqlConnector]
    catalog_tables: tuple[str, ...] = ()
    network: Callable[[], ContextManager[Any]] = contextlib.nullcontext


@dataclasses.dataclass(frozen=True)
class BuildResult:
    generation: int
    snapshot: discovery.Snapshot
    evidence: je.JoinEvidence
    items: int
    rejected: int
    hidden_names: frozenset[str]
    proof: bp.ProofResult | None = None


class BuildFailed(RuntimeError):
    """A build step failed; the old generation stays active. Carries the step and the error type only (no source text)."""

    def __init__(self, step: str, error_type: str) -> None:
        super().__init__(f"{step}:{error_type}")
        self.step, self.error_type = step, error_type


def _no_progress(_step: str, _done: int, _total: int) -> None:
    return None


def build_knowledge(
    source: KnowledgeSource,
    *,
    store: KnowledgeStore,
    config_service: ConfigService,
    config: EngineConfig | None = None,
    audit_store: AuditStore | None = None,
    pack_dirs: Sequence[Path | str] = (),
    pack: Mapping[str, Any] | None = None,
    progress: Progress | None = None,
) -> BuildResult:
    """`pack` given: its validation rules prove bindings on the data (M1b, rule 7c); no pack = no proof, no automatic binding."""
    tell = progress or _no_progress
    started = time.time()
    read_at = datetime.now(timezone.utc).isoformat()
    cfg = config or config_service.load()
    total = len(STEPS)
    step = STEPS[0]
    try:
        with source.network():
            tell(step, 0, total)
            catalog = source.connect(list(source.catalog_tables))
            try:
                status = catalog.test_connection()  # M1c connector check: a failed read-only probe builds nothing
                if not status.ok:
                    raise ConnectorSecurityError(status.message)
                snapshot = discovery.scan(catalog, data_connector_factory=source.connect, config_service=config_service, config=cfg,
                                          audit_store=audit_store)
            finally:
                _close(catalog)
            step = STEPS[1]
            tell(step, 1, total)
            evidence = je.propose_joins(snapshot, data_connector_factory=source.connect, config_service=config_service, config=cfg,
                                        audit_store=audit_store)
            step = STEPS[2]
            tell(step, 2, total)
            imported = ki.import_knowledge(config=cfg, config_service=config_service, snapshot=snapshot, pack_dirs=pack_dirs,
                                           relationships=evidence)
            step = STEPS[3]
            tell(step, 3, total)
            proof = None
            if pack is not None:
                reader = source.connect(list(allowed_tables(snapshot, imported.hidden_names)))
                try:
                    proof = bp.prove_bindings(reader, snapshot, am.classes_from_column_info(snapshot), pack, config_service=config_service,
                                              hidden_names=imported.hidden_names)
                finally:
                    _close(reader)
        step = STEPS[4]
        tell(step, 4, total)
        files = {
            SNAPSHOT_FILE: snapshot.model_dump_json(indent=2).encode("utf-8"),
            HIDDEN_NAMES_FILE: json.dumps(sorted(imported.hidden_names), ensure_ascii=False).encode("utf-8"),
            READ_TIMES_FILE: json.dumps({source.source_id: read_at}, sort_keys=True).encode("utf-8"),
        }
        if proof is not None:
            files[PROOF_FILE] = proof_bytes(proof)
        published = store.publish_items(list(imported.items), hidden_names=imported.hidden_names, files=files, build_started_at=started)
    except Exception as exc:  # the store only switches generations on a complete publish
        raise BuildFailed(step, type(exc).__name__) from exc
    tell("done", total, total)
    return BuildResult(published.gen_id, snapshot, evidence, len(imported.items), len(imported.rejected), imported.hidden_names, proof)


def allowed_tables(snapshot: discovery.Snapshot, hidden_names: Sequence[str] | frozenset[str] = ()) -> tuple[str, ...]:
    """Point F: the tables the answer connector may read = the snapshot's tables as plans spell them, minus hidden ones."""
    names, _ = am.usable_columns(snapshot, am.classes_from_column_info(snapshot), tuple(hidden_names))
    return tuple(sorted({plan for plan, _table in names.values()}))


def proof_bytes(proof: bp.ProofResult) -> bytes:
    return json.dumps(dataclasses.asdict(proof), sort_keys=True, ensure_ascii=False).encode("utf-8")


def _entry(doc: Mapping[str, Any]) -> am.AdminRecord:
    return am.AdminRecord(str(doc["kind"]), str(doc["subject"]), str(doc["reason"]),
                         tuple((str(k), str(v)) for k, v in doc.get("evidence") or ()), tuple(str(c) for c in doc.get("choices") or ()))


def read_proof(store: KnowledgeStore, generation: int) -> bp.ProofResult | None:
    """The binding proof stored with a generation; missing or damaged = None (no automatic binding, fail closed)."""
    if not (store.gen_dir(generation) / PROOF_FILE).exists():
        return None
    try:
        with store.reader_for(generation) as reader:
            doc = json.loads(reader.read_file(PROOF_FILE).decode("utf-8"))
        return bp.ProofResult(tuple(_entry(e) for e in doc["bound"]), tuple(_entry(e) for e in doc["doubts"]),
                              tuple(doc["readable"]), tuple(doc["inequalities"]), tuple(doc["unreadable"]))
    except Exception:
        return None


def confirmation_item(confirmation: am.Confirmation) -> km.KnowledgeItem:
    """One admin decision as an admin item. The scope names the decision kind, so no system item ever shares subject and scope
    with it (no false admin_conflict)."""
    key = km.sha256_hex(km.canonical_json([confirmation.kind, confirmation.subject]))[:16]
    return km.build_item(item_id=f"admin-confirm-{key}", kind=_ADMIN_KIND, subject=confirmation.subject,
                         scope={_ADMIN_KIND: confirmation.kind}, effective_from=None, effective_to=None, grain=km.Grain(), additivity=None,
                         authority="verified_admin", owner="admin", trust_level=None,
                         source=km.ItemSource(kind="admin", locator=_ADMIN_KIND), inputs=(), content=dataclasses.asdict(confirmation))


def confirmations_from_items(items: Sequence[km.KnowledgeItem]) -> tuple[am.Confirmation, ...]:
    return tuple(am.Confirmation(**{k: i.content.get(k) for k in _CONFIRMATION_FIELDS if k in i.content})
                 for i in items if i.kind == _ADMIN_KIND and i.owner == "admin")


def save_confirmations(store: KnowledgeStore, confirmations: Sequence[am.Confirmation]) -> PublishResult:
    """Publish the active generation again with these admin decisions added (same id = replaced); its files are kept."""
    generation = store.active_generation()
    if generation is None:
        raise BuildFailed("confirm", "NoGeneration")
    with store.reader_for(generation) as reader:
        items = reader.read_items()
        files = {n: reader.read_file(n) for n in (SNAPSHOT_FILE, HIDDEN_NAMES_FILE, PROOF_FILE, READ_TIMES_FILE) if (store.gen_dir(generation) / n).exists()}
    new = {i.item_id: i for i in map(confirmation_item, confirmations)}
    kept = [i for i in items if i.item_id not in new]
    return store.publish_items([*kept, *new.values()], hidden_names=read_hidden_names(store, generation), files=files)


def read_hidden_names(store: KnowledgeStore, generation: int) -> tuple[str, ...]:
    """The hidden names published with a generation; missing = none known (callers then hide every id, fail closed)."""
    if not (store.gen_dir(generation) / HIDDEN_NAMES_FILE).exists():
        return ()
    with store.reader_for(generation) as reader:
        loaded = json.loads(reader.read_file(HIDDEN_NAMES_FILE).decode("utf-8"))
    if not isinstance(loaded, list):
        raise ValueError(HIDDEN_NAMES_FILE)
    return tuple(str(name) for name in loaded)


def _close(connector: Any) -> None:
    close = getattr(connector, "close", None)
    if callable(close):
        close()
