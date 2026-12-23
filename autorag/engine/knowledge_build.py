"""One knowledge build for one source (WO-APP3 point D): discovery scan -> propose_joins -> import_knowledge -> publish.

Existing functions only; this module is glue. The generation holds the items, the discovery snapshot (`snapshot.json`, the name the
answer factory reads) and the hidden names. Publish is the only write and it is atomic: a build that fails at any step leaves the
active generation untouched. `progress(step, done, total)` is called before each step and once with "done", for the Build button.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, ContextManager

from autorag.engine import discovery
from autorag.engine import join_evidence as je
from autorag.engine import knowledge_import as ki
from autorag.engine import knowledge_refresh as kref
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService, EngineConfig
from autorag.engine.knowledge_store import KnowledgeStore
from autorag.engine.sql_connector import ReadOnlySqlConnector

SNAPSHOT_FILE = kref._DISCOVERY_SNAPSHOT_NAME  # noqa: SLF001 - one stored name for the whole app
HIDDEN_NAMES_FILE = kref._HIDDEN_NAMES_NAME  # noqa: SLF001
STEPS = ("scan", "joins", "import", "publish")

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
    progress: Progress | None = None,
) -> BuildResult:
    tell = progress or _no_progress
    cfg = config or config_service.load()
    total = len(STEPS)
    step = STEPS[0]
    try:
        with source.network():
            tell(step, 0, total)
            catalog = source.connect(list(source.catalog_tables))
            try:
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
        files = {
            SNAPSHOT_FILE: snapshot.model_dump_json(indent=2).encode("utf-8"),
            HIDDEN_NAMES_FILE: json.dumps(sorted(imported.hidden_names), ensure_ascii=False).encode("utf-8"),
        }
        published = store.publish_items(list(imported.items), hidden_names=imported.hidden_names, files=files)
    except Exception as exc:  # the store only switches generations on a complete publish
        raise BuildFailed(step, type(exc).__name__) from exc
    tell("done", total, total)
    return BuildResult(published.gen_id, snapshot, evidence, len(imported.items), len(imported.rejected), imported.hidden_names)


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
