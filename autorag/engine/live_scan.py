"""The comparison way (L1): the mapped tables are read row by row into a private file and `mapped_relation` builds the one
table from these fresh rows. For tests, and for groups small enough to travel. The published copy is never read."""
from __future__ import annotations

import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from autorag.engine import build_layer
from autorag.engine.config import ConfigService
from autorag.engine.copy_writer import CopyBuilder
from autorag.engine.execution_map import ApprovedMap
from autorag.engine.live_contract import LivePlace, refusal
from autorag.engine.mapped_relation import RelationResult, materialize
from autorag.engine.source_package import Envelope
from autorag.engine.source_registry import SourceRegistry


def scan_relation(folder: Path, approved: ApprovedMap, packages: Sequence[Envelope], places: Mapping[str, LivePlace],
                  schemas: Mapping[str, str], *, svc: ConfigService, max_rows: int) -> tuple[Path, RelationResult]:
    """(file holding the one table of fresh rows, what it may be used for). `schemas`: table id -> schema."""
    group = approved.map.group
    wanted = {m.table_id for m in group.members if m.state == "approved"}
    wanted |= {t.table_id for rule in approved.lookups for t in rule.targets}
    mine = [p for p in packages if p.payload_kind == "TABLE" and p.resource_id in wanted]
    if sum(p.payload.source_rows or 0 for p in mine) > max_rows:
        raise refusal("LIMIT_EXCEEDED")
    target = Path(tempfile.mkdtemp(prefix="live-scan-", dir=folder)) / "fresh.sqlite"
    registry = SourceRegistry(target.parent / "ids.sqlite")

    def setting(key: str) -> int:
        return int(svc.engine_setting("copy_writer", key))

    with CopyBuilder(target, batch_size=setting("batch_size"), largest_copy_bytes=setting("largest_copy_bytes"),
                     max_sqlite_columns=setting("max_sqlite_columns")) as copy:
        for source_id in sorted({p.source_id for p in mine}):
            tables = [p for p in mine if p.source_id == source_id]
            names = [f"{schemas[p.resource_id]}.{p.payload.table.name}" for p in tables]
            source: Any = places[source_id].source
            with source.network():
                reader = source.connect(names)
                try:
                    if not reader.test_connection().ok:
                        raise refusal("SOURCE_UNAVAILABLE")
                    reader.hold_snapshot()
                    snapshot = SimpleNamespace(tables=[SimpleNamespace(
                        name=p.payload.table.name, schema_name=schemas[p.resource_id]) for p in tables])
                    build_layer._copy(copy, reader, snapshot, tables, svc=svc, registry=registry,  # noqa: SLF001
                                      accept_unaligned=True)
                finally:
                    getattr(reader, "close", lambda: None)()
        copy.finish()
    return target, materialize(target, approved, service=svc)
