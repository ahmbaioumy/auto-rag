"""One knowledge build for one SQL source (WO-APP3 D/E, WO-APP5 2): scan -> propose_joins -> import_knowledge -> publish through the
G5 structure capture (RefreshCoordinator: per-source classification, read times, structure snapshot) -> prove_bindings -> one
guarded republish that adds the binding proof, the hidden names and the source review (`source_review`).

Existing functions only; this module is glue. The source must be a configured SQL source (`sources.sql_connections` id): the G5
owner rule only accepts its structure items. A build that fails before the structure publish leaves the active generation
untouched; one that fails after it leaves the new structure generation without proof (fewer bindings, never more).
Admin confirmations are admin items (owner "admin"), carried by every rebuild (C5). `progress(step, done, total)` is called before
each step and once with "done", for the Build button.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import threading
import os
import logging
import time
from contextvars import ContextVar
from datetime import datetime, timezone
from collections.abc import Iterator, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Collection, ContextManager

from autorag.engine import answer_model as am
from autorag.engine import binding_proof as bp
from autorag.engine import discovery
from autorag.engine import join_evidence as je
from autorag.engine import knowledge_import as ki
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_refresh as kref
from autorag.engine import source_review as sr
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService, EngineConfig
from autorag.engine.knowledge_store import KnowledgeStore, PublishResult
from autorag.engine import value_store as vs
from autorag.engine.sql_connector import ConnectorSecurityError, ReadOnlySqlConnector

SNAPSHOT_FILE = kref._DISCOVERY_SNAPSHOT_NAME  # noqa: SLF001 - one stored name for the whole app
HIDDEN_NAMES_FILE = kref._HIDDEN_NAMES_NAME  # noqa: SLF001
READ_TIMES_FILE = kref._SNAPSHOTS_FILE_NAME  # noqa: SLF001 - source id -> when it was read; the G5 freshness check reads it
PROOF_FILE = kref._BINDING_PROOF_NAME  # noqa: SLF001 - the refresh re-measures or withdraws it (R4)
STRUCTURE_FILE = kref._STRUCTURE_SNAPSHOTS_NAME  # noqa: SLF001 - per-source structure snapshot (no values) the answer model reads
BUILD_STATE_FILE = "source_build_state.json"  # durable UI build state, including fail-closed startup recovery
STEPS = ("scan", "joins", "import", "publish", "bindings")
_RUNNING_STATE = "running"  # technical state word of the stored build file, not a setting
_NO_BASE_REASON = "UI-SOURCE-BUILD-NO-BASE"
_RESTORE_FAILED_REASON = "UI-SOURCE-BUILD-RESTORE-FAILED"


def local_storage_consent_recorded(store: KnowledgeStore) -> bool:
    """The one durable Yes used by startup, manual Build and planned updates."""
    try:
        state = json.loads((Path(store.root) / BUILD_STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False
    return isinstance(state, dict) and state.get("local_storage_consent") is True
_STOPPED_KEPT_REASON = "UI-SOURCE-BUILD-STOPPED-KEPT"
_ADMIN_KIND = "admin_confirmation"
_CONFIRM_STEP = "confirm"  # step and error type of a refused republish: internal codes, never shown as text
_NO_GENERATION = "NoGeneration"
_CONFIRMATION_FIELDS = tuple(f.name for f in dataclasses.fields(am.Confirmation))

Progress = Callable[[str, int, int], None]


def recover_interrupted_build(store: KnowledgeStore) -> bool:
    """Restore the last proven generation before any startup component reads the active generation.

    False means the interrupted run had no prior proven generation or its restoration failed; callers must refuse answers.
    """
    with kref.source_operation_lock(store):
        path = Path(store.root) / BUILD_STATE_FILE
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return True
        except (OSError, ValueError):
            return False
        if not isinstance(state, dict):
            return False
        if state.get("state") == _RUNNING_STATE or state.get("step") in (*STEPS, _RUNNING_STATE):
            previous = state.get("previous_generation")
            if previous is None:
                state.update({"state": "failed", "step": "failed", "step_text": "UI-SOURCE-BUILD-FAILED",
                              "reason": _NO_BASE_REASON})
            else:
                try:
                    generation = int(previous)
                    if store.active_generation() != generation:
                        store.activate(generation)
                    state.update({"state": "stopped", "step": "stopped", "step_text": "UI-SOURCE-BUILD-STOPPED",
                                  "reason": _STOPPED_KEPT_REASON})
                except Exception:
                    state.update({"state": "failed", "step": "failed", "step_text": "UI-SOURCE-BUILD-FAILED",
                                  "reason": _RESTORE_FAILED_REASON})
            temp_path = path.with_name(path.name + ".recovering")  # technical suffix of the temporary file, not a setting
            try:
                temp_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
                temp_path.replace(path)
            except OSError:
                with contextlib.suppress(OSError):
                    temp_path.unlink()
                return False
        return state.get("reason") not in {_NO_BASE_REASON, _RESTORE_FAILED_REASON}


@dataclasses.dataclass(frozen=True)
class KnowledgeSource:
    """Where one build reads from. `connect(allowed_tables)` opens a read-only connector; `catalog_tables` is what the catalog
    phase may read (empty for SQLite); `network()` wraps the build (e.g. the egress guard's socket intercept for SQL Server)."""

    source_id: str
    connect: Callable[[Sequence[str]], ReadOnlySqlConnector]
    catalog_tables: tuple[str, ...] = ()
    network: Callable[[], ContextManager[Any]] = contextlib.nullcontext
    denied: Callable[[], Collection[str]] = tuple  # resource ids some role is denied: their values are never stored
    workbook: Callable[[], Mapping[str, Any]] = dict  # an Excel source: file name, reading time, sheet and title per table
    judged_at_source: bool = False  # a finished layer: its code columns were judged where the data came from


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


def scan_and_import(source: KnowledgeSource, config_service: ConfigService, config: EngineConfig,
                    audit_store: AuditStore | None = None, progress: Progress | None = None) -> tuple[Any, Any, Any]:
    """The shared Build/update scan, join proposal, and import sequence; source values stay inside the importer."""
    tell = progress or _no_progress
    scanning, joining, importing, publishing, _proving = STEPS

    def reach(name: str) -> None:
        tell(name, STEPS.index(name), len(STEPS))

    reach(scanning)
    catalog = source.connect(list(source.catalog_tables))
    try:
        status = catalog.test_connection()
        if not status.ok:
            failure = ConnectorSecurityError(status.message)
            failure.failure_kind = status.failure_kind or "unknown"
            raise failure
        snapshot = discovery.scan(catalog, data_connector_factory=source.connect, config_service=config_service, config=config,
                                  audit_store=audit_store, selected_tables=config.get("sources.selected_tables") or None,
                                  write_output=False, judged_at_source=source.judged_at_source)
    finally:
        _close(catalog)
    reach(joining)
    evidence = je.propose_joins(snapshot, data_connector_factory=source.connect, config_service=config_service,
                                config=config, audit_store=audit_store)
    reach(importing)
    imported = ki.import_knowledge(config=config, config_service=config_service, snapshot=snapshot,
                                   snapshot_label=source.source_id, relationships=evidence)
    reach(publishing)
    return snapshot, evidence, imported


def build_knowledge(
    source: KnowledgeSource,
    *,
    store: KnowledgeStore,
    config_service: ConfigService,
    config: EngineConfig | None = None,
    audit_store: AuditStore | None = None,
    pack: Mapping[str, Any] | None = None,
    progress: Progress | None = None,
) -> BuildResult:
    """Serialize a Build against source refreshes, then run the existing build pipeline."""
    with kref.source_operation_lock(store):
        return _build_knowledge_locked(source, store=store, config_service=config_service, config=config,
                                       audit_store=audit_store, pack=pack, progress=progress)


def _build_knowledge_locked(
    source: KnowledgeSource,
    *,
    store: KnowledgeStore,
    config_service: ConfigService,
    config: EngineConfig | None = None,
    audit_store: AuditStore | None = None,
    pack: Mapping[str, Any] | None = None,
    progress: Progress | None = None,
) -> BuildResult:
    """`pack` given: its validation rules prove bindings on the data (M1b, rule 7c) and its unproven fields get a proposal."""
    tell = progress or _no_progress
    started = time.time()
    cfg = config or config_service.load()
    from autorag.engine import knowledge_layer as kl  # late import: it imports this module

    if source.source_id not in store.layer_sources:  # the app attached its own (with the answers' hidden names)
        kl.attach(store, source.source_id, config_service, pack)
    store.layer_sources[source.source_id] = dataclasses.replace(  # the same id may now be another file, or no file
        store.layer_sources[source.source_id], workbook=source.workbook)
    total = len(STEPS)
    step = STEPS[0]
    try:
        with source.network():
            def reached(name: str, done: int, count: int) -> None:
                nonlocal step
                step = name  # a failure names the step it happened in
                tell(name, done, count)

            snapshot, evidence, imported = scan_and_import(source, config_service, cfg, audit_store, reached)
            # B4: the production refresh measures every validation rule again on its own scan before it publishes, so a valid
            # binding survives an ordinary refresh; measuring not possible = the bindings are withdrawn and wait for the admin
            coordinator = production_coordinator(store, config_service, source=source, pack=pack)
            capture = coordinator.build_structure_capture(source.source_id, snapshot, imported.items,
                                                          str(snapshot.content_sha256 or discovery.snapshot_content_sha256(snapshot)))
            published = coordinator.publish([capture], f"build-{source.source_id}-{int(started * 1000.0)}",
                                            hidden_names=imported.hidden_names)
            if not published.published or published.generation is None:
                raise BuildFailed(step, published.message_id or "refused")
            generation = published.generation
            step = STEPS[4]
            tell(step, STEPS.index(step), total)
            rows = sr.column_rows(store, generation, source.source_id)
            proposed = sr.proposed_columns(rows, snapshot, config_service)
            classes = sr.classes(store, generation, source.source_id, snapshot, proposed)  # proof and proposals see proposed tags
            proof, records = None, ()
            if pack is not None and not am.pack_fits(pack, snapshot, float(
                    config_service.engine_setting("generated_measures", "pack_min_fit"))):
                pack = None  # the pack is about other data: nothing of it is proposed or proven here
            if pack is not None:
                reader = source.connect(list(_plan_tables(snapshot, classes, imported.hidden_names)))
                try:
                    proof = bp.prove_bindings(reader, snapshot, classes, pack, config_service=config_service,
                                              hidden_names=imported.hidden_names, source_id=source.source_id)
                finally:
                    _close(reader)
                with store.reader_for(generation) as stored:
                    items = stored.read_items()
                records = am.build_answer_model(items, snapshot, classes, pack, confirmations_from_items(items), config_service=config_service,
                                                hidden_names=imported.hidden_names, proof=proof).admin_records
        review = sr.build_review(source.source_id, proposed, records)
        if pack is not None:
            review = sr.with_doubts(review, am.doubtful_bindings(pack, snapshot, review["bindings"]))
        files = {HIDDEN_NAMES_FILE: json.dumps(sorted(imported.hidden_names), ensure_ascii=False).encode("utf-8"),
                 sr.REVIEW_FILE: json.dumps({source.source_id: review}, sort_keys=True, ensure_ascii=False).encode("utf-8")}
        if proof is not None:
            files[PROOF_FILE] = proof_bytes(proof)
        final = republish(store, generation, add_files=files, build_started_at=started)
    except BuildFailed:
        raise
    except Exception as exc:
        raise BuildFailed(step, type(exc).__name__) from exc
    tell("done", total, total)
    return BuildResult(final.gen_id, snapshot, evidence, len(imported.items), len(imported.rejected), imported.hidden_names, proof)


def _plan_tables(snapshot: discovery.Snapshot, classes: Mapping[tuple[str, str, str], str], hidden: Sequence[str] | frozenset[str]) -> tuple[str, ...]:
    names, _ = am.usable_columns(snapshot, classes, tuple(hidden))
    return tuple(sorted({plan for plan, _table in names.values()}))


def republish(store: KnowledgeStore, generation: int | None, *, add_items: Sequence[km.KnowledgeItem] = (),
              add_files: Mapping[str, bytes] | None = None, build_started_at: float | None = None,
              held: Sequence[km.KnowledgeItem] | None = None) -> PublishResult:
    """`held`: the items of `generation` where the caller has just read them (a generation never changes).
    Publish `generation` again with every file it holds and its watermarks, plus `add_files` (same name = replaced) and
    `add_items` (same id = replaced). The files and watermarks are carried by the store UNDER its commit lock, after it checked
    that `generation` is still the active one; otherwise MSG-SEC-13 and nothing changes (seam 7)."""
    if generation is None:
        raise BuildFailed(_CONFIRM_STEP, _NO_GENERATION)
    items = held
    if items is None:
        with store.reader_for(generation) as reader:
            items = reader.read_items()
    new = {i.item_id: i for i in add_items}
    kept = [i for i in items if i.item_id not in new]
    from autorag.engine import layer_changes as lc  # late import: it imports the answer model

    files = dict(add_files or {})
    hidden = read_hidden_names(store, generation)
    merged = [*kept, *new.values()]
    if any(i.kind == lc.KIND for i in merged):  # a column that is protected now loses its named status entry
        structures: Mapping[str, Any] = {}
        if (store.gen_dir(generation) / STRUCTURE_FILE).exists():
            with store.reader_for(generation) as reader:
                structures = kref._structure_snapshots(reader.read_file(STRUCTURE_FILE))  # noqa: SLF001
        listed = files.get(HIDDEN_NAMES_FILE)
        merged = lc.neutral(merged, list(structures.values()),
                            {*hidden, *(json.loads(listed.decode("utf-8")) if listed else ())},
                            confirmations_from_items(merged))
    result = store.publish_items(merged, hidden_names=hidden, files=files,
                                 expected_generation=generation, keep_active_files=True, build_started_at=build_started_at)
    hidden_now = am.kept_hidden_columns(confirmations_from_items([*kept, *new.values()]))
    if hidden_now:  # "Keep hidden": the values leave every value file at once
        vs.purge_quietly(store, [vs.column_path(vs.ANY_SOURCE, table, column) for table, column in sorted(hidden_now)])
    return result


def production_coordinator(store: KnowledgeStore, config_service: ConfigService, *, source: KnowledgeSource | None,
                           pack: Mapping[str, Any] | None) -> kref.RefreshCoordinator:
    """THE one place that builds the app's refresh coordinator (build and start/wake): the app's settings and, with a source and a
    pack, the prover that measures the binding proof again. Both arguments have no default, so no caller can forget them; None
    means "there is none", and a refresh then withdraws the bindings."""
    prover = refresh_prover(source, pack, store, config_service) if source is not None and pack is not None else None
    preparer = value_preparer(source, config_service) if source is not None else None
    return kref.RefreshCoordinator(store, config_service=config_service, binding_prover=prover, value_preparer=preparer)


def value_preparer(source: KnowledgeSource, config_service: ConfigService) -> kref.ValuePreparer:
    """run-speed: reads the word-search values of this source for the generation a publish is making; None for another source."""
    def prepare(source_id: str, snapshot: discovery.Snapshot, classes: Mapping[tuple[str, str, str], str],
                hidden: Sequence[str] | frozenset[str]) -> dict[str, Any] | None:
        if source_id != source.source_id:
            return None
        from autorag.engine import answer_factory as af  # late import: the answer side is not needed to import this module

        return af.prepare_values(source.connect, snapshot, classes, hidden, config_service, source_id=source_id,
                                 denied=source.denied())

    return prepare


def refresh_prover(source: KnowledgeSource, pack: Mapping[str, Any], store: KnowledgeStore,
                   config_service: ConfigService) -> Callable[[str, discovery.Snapshot], bytes | None]:
    """R4: the binding proof measured again inside a refresh, BEFORE it publishes (the coordinator's `binding_prover`): the
    same measuring as a build, on the refresh's own scan, with the classification of the active generation and the proposed tags
    (as the build). None for another source. A failure raises: the refresh then withdraws the affected bindings."""
    def prove(source_id: str, snapshot: discovery.Snapshot) -> bytes | None:
        if source_id != source.source_id:
            return None
        generation = store.active_generation()
        if generation is None:
            return None
        hidden = read_hidden_names(store, generation)
        proposed = sr.proposed_columns(sr.column_rows(store, generation, source_id), snapshot, config_service)
        classes = sr.classes(store, generation, source_id, snapshot, proposed)
        reader = source.connect(list(_plan_tables(snapshot, classes, hidden)))
        try:
            proof = bp.prove_bindings(reader, snapshot, classes, pack, config_service=config_service, hidden_names=hidden,
                                      source_id=source_id)
        finally:
            _close(reader)
        return proof_bytes(proof)

    return prove


def allowed_tables(snapshot: discovery.Snapshot, hidden_names: Sequence[str] | frozenset[str] = ()) -> tuple[str, ...]:
    """Point F: the tables the answer connector may read = every table of the snapshot as plans spell them, minus hidden ones.
    Column use is decided by the classification per answer; the connector only bounds the tables."""
    names, _ = am.usable_columns(snapshot, {(t.schema_name, t.name, c.name): kref.TAG_PUBLIC for t in snapshot.tables for c in t.columns},
                                 tuple(hidden_names))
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
        measured = doc.get("measured_on")
        return bp.ProofResult(tuple(_entry(e) for e in doc["bound"]), tuple(_entry(e) for e in doc["doubts"]),
                              tuple(doc["readable"]), tuple(doc["inequalities"]), tuple(doc["unreadable"]),
                              dict(measured) if isinstance(measured, Mapping) else None)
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
    restored: list[am.Confirmation] = []
    for item in items:
        if item.kind != _ADMIN_KIND or item.owner != "admin":
            continue
        values = {key: item.content.get(key) for key in _CONFIRMATION_FIELDS if key in item.content}
        for listed in ("exceptions", "words"):  # stored as JSON lists; the record holds tuples
            if listed in values:
                values[listed] = tuple(values[listed] or ())
        if values.get("choice") != am.gm.TAKEN:  # taken back on the page = no decision at all (run-layer L6c)
            restored.append(am.Confirmation(**values))
    return tuple(restored)


_LOG = logging.getLogger(__name__)

# Decisions of the admin page that wait for "Publish changes": a file beside the generations, read by no answer.
DRAFT_FILE = "draft_decisions.json"
DRAFT_DAMAGED = "draft_decisions.damaged"  # a waiting file that could not be read: kept, and publishing stops
_DRAFT_SET_ASIDE = "draft_decisions.set-aside"  # the same file after the admin chose to go on without it
# notes the data page shows
REFUSED = "refused"  # the last publish of the waiting decisions did not work
REPLACED = "replaced"  # a waiting decision was older than a closing or decision used since, and was not used
KEPT = "kept"  # a change used at once was not saved; the earlier waiting one for the same is still waiting
_DRAFT_NOTE = "draft_decisions."
_DRAFT_LOCK = threading.RLock()
# the generation in use when the click was checked (`validating`); None = the one in use now
_VALIDATED: ContextVar[int | None] = ContextVar("draft_validated", default=None)


class DraftUnreadable(Exception):
    """A file of waiting decisions could not be read and the admin has not yet chosen to go on without it."""


def _set_aside(store: KnowledgeStore) -> None:
    path = Path(store.root) / DRAFT_FILE
    with contextlib.suppress(FileNotFoundError):  # already set aside, or nothing waited
        os.replace(path, path.with_name(f"{DRAFT_DAMAGED}-{time.time_ns()}"))


def read_draft(store: KnowledgeStore) -> tuple[am.Confirmation, ...]:
    """The waiting decisions."""
    return tuple(record for record, _over in _read_waiting(store))


def _read_waiting(store: KnowledgeStore) -> tuple[tuple[am.Confirmation, str], ...]:
    """(decision, revision it was checked over). A damaged file is set aside (never deleted, never read as "nothing waits":
    `draft_damaged`)."""
    with _DRAFT_LOCK:
        try:
            docs = json.loads((Path(store.root) / DRAFT_FILE).read_text(encoding="utf-8"))
            return tuple((am.Confirmation(**{k: tuple(v) if isinstance(v, list) else v for k, v in doc["record"].items()}),
                          str(doc["over"])) for doc in docs)
        except FileNotFoundError:
            return ()
        except (ValueError, TypeError, AttributeError, KeyError):
            _LOG.warning("draft_not_read", exc_info=True)
            _set_aside(store)
            return ()


def draft_damaged(store: KnowledgeStore) -> bool:
    read_draft(store)
    return any(Path(store.root).glob(DRAFT_DAMAGED + "*"))


def discard_damaged(store: KnowledgeStore) -> None:
    """The admin goes on without the unreadable decisions; the files stay."""
    with _DRAFT_LOCK:
        for path in Path(store.root).glob(DRAFT_DAMAGED + "*"):
            os.replace(path, path.with_name(path.name.replace(DRAFT_DAMAGED, _DRAFT_SET_ASIDE)))


def draft_note(store: KnowledgeStore, note: str) -> bool:
    return (Path(store.root) / (_DRAFT_NOTE + note)).exists()


def set_draft_note(store: KnowledgeStore, note: str, on: bool = True) -> None:
    path = Path(store.root) / (_DRAFT_NOTE + note)
    if on:
        path.touch()
    else:
        path.unlink(missing_ok=True)


@contextlib.contextmanager
def validating(store: KnowledgeStore) -> Iterator[None]:
    """Around one click: what it adds to the draft counts as checked over the generation in use at its start."""
    token = _VALIDATED.set(store.active_generation())
    try:
        yield
    finally:
        _VALIDATED.reset(token)


def _revisions(store: KnowledgeStore, generation: int | None, keys: Collection[tuple[str, str]]) -> dict[tuple[str, str], str]:
    """The revision of each (kind, subject) in one generation: a digest of the admin's published decision for it and, for a
    column, of its closing and opening records. It lives in the generation itself, so it changes in the same step as the
    publish that closes, and a Build carries it with the decisions."""
    held: dict[tuple[str, str], list[str]] = {}
    if generation is not None:
        with store.reader_for(generation) as reader:
            for item in reader.read_items():
                if item.kind == _ADMIN_KIND and item.owner == "admin":
                    held.setdefault((str(item.scope.get(_ADMIN_KIND)), item.subject), []).append(
                        km.canonical_json(item.content))
    out = {}
    for kind, subject in keys:
        kinds = (kind, am.Q_CLOSED, am.Q_OPENED) if kind == am.gm.Q_MEASURE else (kind,)
        out[(kind, subject)] = km.sha256_hex(km.canonical_json([sorted(held.get((k, subject), ())) for k in kinds]))
    return out


def _write_draft(store: KnowledgeStore, records: Sequence[tuple[am.Confirmation, str]]) -> None:
    path = Path(store.root) / DRAFT_FILE
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        stream.write(json.dumps([{"record": dataclasses.asdict(r), "over": over} for r, over in records], ensure_ascii=False))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def drop_draft(store: KnowledgeStore, keys: Collection[tuple[str, str]]) -> None:
    """Forget what waits for these (kind, subject)."""
    with _DRAFT_LOCK:
        waiting = _read_waiting(store)
        left = [(r, over) for r, over in waiting if (r.kind, r.subject) not in keys]
        if len(left) != len(waiting):
            _write_draft(store, left)


def supersede_draft(store: KnowledgeStore, keys: Collection[tuple[str, str]]) -> None:
    """AFTER a newer decision was saved: what waits for the same (kind, subject) goes. It could not be published anyway (its
    revision is old now). A file that can not be changed is set aside whole, and then nothing of it is published."""
    with _DRAFT_LOCK:
        try:
            drop_draft(store, keys)
        except OSError:
            _LOG.error("draft_not_changed", exc_info=True)
            _set_aside(store)


def add_draft(store: KnowledgeStore, confirmations: Sequence[am.Confirmation]) -> tuple[am.Confirmation, ...]:
    """Keep these decisions for the next publish (same kind and subject = replaced). Returns those NOT kept: something for the
    same was closed or decided since the click was checked."""
    with _DRAFT_LOCK:
        keys = {(c.kind, c.subject) for c in confirmations}
        active, validated = store.active_generation(), _VALIDATED.get()
        now = _revisions(store, active, keys)
        over = now if validated in (None, active) else _revisions(store, validated, keys)
        stale = tuple(c for c in confirmations if over[(c.kind, c.subject)] != now[(c.kind, c.subject)])
        fresh = [(c, over[(c.kind, c.subject)]) for c in confirmations if c not in stale]
        if fresh:
            kept = {(c.kind, c.subject) for c, _over in fresh}
            _write_draft(store, [*((r, o) for r, o in _read_waiting(store) if (r.kind, r.subject) not in kept), *fresh])
        set_draft_note(store, REPLACED, bool(stale))
        set_draft_note(store, KEPT, False)
        return stale


def publish_draft(store: KnowledgeStore) -> int:
    """One publish with every waiting decision; how many there were. Refused = they stay waiting, and that is noted."""
    with _DRAFT_LOCK:
        if draft_damaged(store):
            raise DraftUnreadable
        waiting = _read_waiting(store)
        if not waiting:
            set_draft_note(store, REFUSED, False)
            return 0
        keys = {(c.kind, c.subject) for c, _over in waiting}
        checked = store.active_generation()
        now = _revisions(store, checked, keys)
        fresh = [c for c, over in waiting if now[(c.kind, c.subject)] == over]
        if fresh:
            try:
                _publish_decisions(store, fresh, checked)
            except Exception:
                set_draft_note(store, REFUSED)
                raise
        drop_draft(store, keys)
        set_draft_note(store, REPLACED, len(fresh) != len(waiting))
        set_draft_note(store, REFUSED, False)
        set_draft_note(store, KEPT, False)
        return len(fresh)


def save_confirmations(store: KnowledgeStore, confirmations: Sequence[am.Confirmation]) -> PublishResult:
    """These admin decisions are used at once. Only when they are saved do older waiting ones for the same go."""
    with _DRAFT_LOCK:
        published = _publish_decisions(store, confirmations)
        supersede_draft(store, {(c.kind, c.subject) for c in confirmations})
    return published


def _publish_decisions(store: KnowledgeStore, confirmations: Sequence[am.Confirmation],
                       checked: int | None = None) -> PublishResult:
    """Publish the active generation again with these admin decisions added (same id = replaced); its files are kept. Refused with
    MSG-SEC-13 if the generation changed between this read and the publish (seam 7): the caller reads again and repeats.
    `checked`: the generation the caller compared the waiting decisions with; the publish goes over that one or not at all."""
    from autorag.engine import knowledge_layer as kl  # late import: it imports this module
    from autorag.engine import layer_changes as lc  # late import: it imports the answer model

    generation = store.active_generation() if checked is None else checked
    closed_changes: list[km.KnowledgeItem] = []
    held = None
    if generation is not None:  # run-layer L6: a new decision answers what a change left open
        with store.reader_for(generation) as reader:
            held = reader.read_items()
        closed_changes = lc.resolve(held, confirmations)
    with kl.collector_resting():
        return republish(store, generation, add_items=[*(confirmation_item(c) for c in confirmations), *closed_changes],
                         held=held)


def read_structure(store: KnowledgeStore, generation: int | None, source_id: str) -> discovery.Snapshot | None:
    """The structure snapshot (no values) one generation holds for `source_id`; else the older single snapshot file; missing or
    damaged = None (no table, every number refused)."""
    if generation is None:
        return None
    folder = store.gen_dir(generation)
    try:
        with store.reader_for(generation) as reader:
            if (folder / STRUCTURE_FILE).exists():
                return kref._structure_snapshots(reader.read_file(STRUCTURE_FILE)).get(source_id)  # noqa: SLF001
            if (folder / SNAPSHOT_FILE).exists():
                return discovery.read_snapshot(reader.read_file(SNAPSHOT_FILE))
    except Exception:
        return None
    return None


def offer_new_columns(store: KnowledgeStore, source_id: str, pack: Mapping[str, Any] | None,
                      config_service: ConfigService) -> None:
    """Step C1: what an update found new is listed under "Confirm data" with the same checks as after a Build (only public or
    undecided number and date columns; hidden and personal ones are neither named nor listed), and the pack fields that
    have no proof are proposed on the new columns. Nothing is confirmed here."""
    generation = store.active_generation()
    if generation is None:
        return
    review = sr.read_reviews(store, generation).get(source_id)
    snapshot = read_structure(store, generation, source_id)
    new = set((review or {}).get(sr.NEW_KEY) or ())
    if not review or snapshot is None or not new:
        return
    hidden = read_hidden_names(store, generation)
    rows = sr.column_rows(store, generation, source_id)
    proposed = sr.proposed_columns(rows, snapshot, config_service)
    listed = {p: kref.TAG_PUBLIC for p in new
               if p in proposed or (rows.get(p) or {}).get("tag") == kref.TAG_PUBLIC}
    bindings: dict[str, str] = {}
    if pack is not None and not am.pack_fits(pack, snapshot, float(config_service.engine_setting("generated_measures", "pack_min_fit"))):
        pack = None
    if pack is not None:
        classes = sr.classes(store, generation, source_id, snapshot, {**proposed, **listed})
        with store.reader_for(generation) as reader:
            items = reader.read_items()
        records = am.build_answer_model(items, snapshot, classes, pack, confirmations_from_items(items),
                                        config_service=config_service, hidden_names=hidden,
                                        proof=read_proof(store, generation)).admin_records
        places = {"{}.{}".format(am.physical_name(snapshot.dialect, t.schema_name, t.name), c.name)
                  for t in snapshot.tables for c in t.columns if sr.path_of(t, c) in listed}
        bindings = {f: place for f, place in sr.build_review(source_id, {}, records)["bindings"].items() if place in places}
    merged = sr.merged_review(review, listed, bindings)
    if pack is not None:
        merged = sr.with_doubts(merged, am.doubtful_bindings(pack, snapshot, bindings))
    if merged["fingerprint"] == review.get("fingerprint"):
        return
    republish(store, generation, add_files={sr.REVIEW_FILE: json.dumps({source_id: merged}, sort_keys=True,
                                                                       ensure_ascii=False).encode("utf-8")})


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
