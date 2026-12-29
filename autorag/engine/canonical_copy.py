"""Logical immutable view of a retained source copy (storage arrives later)."""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal

from pydantic import Field, model_validator

from autorag.engine.source_package import ArtifactRef, Coverage, DataTime, Dependency, Hash, Locator, Model, PackageError, Resource, Rights, Scalar, Version


class Cell(Model):
    column_id: str
    state: Literal["value", "null", "absent", "withheld", "error"]
    value: Scalar | None
    locator: Locator | None
    reason: str | None

    @model_validator(mode="after")
    def _value_state(self):
        if (self.state == "value") != (self.value is not None): raise ValueError("cell_value_state_mismatch")
        return self


class RowProvenance(Model):
    source_id: str
    table_id: str
    capture_id: str
    ordinal: Annotated[int, Field(ge=1)]
    locator: Locator
    data_time_id: str
    rights_scope_id: str


class CopyRow(Model):
    id: str
    provenance: RowProvenance
    cells: tuple[Cell, ...]
    disposition: Literal["accepted", "superseded", "rejected", "excluded"]
    reason: str | None
    decision_id: str | None
    superseded_by: str | None

    @model_validator(mode="after")
    def _disposition(self):
        if len({cell.column_id for cell in self.cells}) != len(self.cells): raise ValueError("duplicate_cell")
        if self.disposition == "superseded" and self.superseded_by is None: raise ValueError("winner_required")
        if self.disposition != "superseded" and self.superseded_by is not None: raise ValueError("unexpected_winner")
        if self.disposition in ("rejected", "excluded") and (self.reason is None or self.decision_id is None): raise ValueError("disposition_reason_required")
        return self


class CopyException(Model):
    table_id: str
    row_ordinal: Annotated[int, Field(ge=1)]
    column_id: str | None
    state: Literal["rejected", "superseded", "excluded", "error", "withheld"]
    reason: str | None
    decision_id: str | None
    superseded_by: str | None

    @model_validator(mode="after")
    def _exception(self):
        if self.state in ("error", "withheld") and self.column_id is None: raise ValueError("exception_column_required")
        if self.state == "superseded" and self.superseded_by is None: raise ValueError("winner_required")
        if self.state != "superseded" and self.superseded_by is not None: raise ValueError("unexpected_winner")
        return self


class Counts(Model):
    source: Annotated[int, Field(ge=0)]
    accepted: Annotated[int, Field(ge=0)]
    superseded: Annotated[int, Field(ge=0)]
    rejected: Annotated[int, Field(ge=0)]
    excluded: Annotated[int, Field(ge=0)]

    @model_validator(mode="after")
    def _reconcile(self):
        if self.source != self.accepted + self.superseded + self.rejected + self.excluded: raise ValueError("counts_not_reconciled")
        return self


class CopyTable(Model):
    table_id: str
    schema_hash: Hash
    source_column_ids: tuple[str, ...]
    canonical_column_ids: tuple[str, ...]
    group_id: str | None
    map_hash: Hash | None
    counts: Counts
    rows_hash: Hash
    coverage: Coverage
    rights: Rights
    data_time_id: str

    @model_validator(mode="after")
    def _namespaces(self):
        if len(set(self.source_column_ids)) != len(self.source_column_ids) or len(set(self.canonical_column_ids)) != len(self.canonical_column_ids): raise ValueError("duplicate_copy_column")
        if set(self.source_column_ids) & set(self.canonical_column_ids): raise ValueError("overlapping_column_namespaces")
        return self


class TimedSource(Model):
    id: str
    source_id: str
    time: DataTime
    frozen_at: dt.datetime | None

    @model_validator(mode="after")
    def _utc(self):
        if self.frozen_at is not None and (self.frozen_at.tzinfo is None or self.frozen_at.utcoffset() != dt.timedelta(0)): raise ValueError("time_not_utc")
        return self


class CopyManifest(Model):
    format: Version
    id: str
    capture_id: str
    created_at: dt.datetime
    resources: tuple[Resource, ...]
    tables: tuple[CopyTable, ...]
    times: tuple[TimedSource, ...]
    artifacts: tuple[ArtifactRef, ...]
    package_hashes: tuple[Hash, ...]
    group_hashes: tuple[Hash, ...]
    dependencies: tuple[Dependency, ...]
    selected_scope: tuple[str, ...]
    excluded_scope: tuple[str, ...]
    coverage: Coverage
    content_hash: Hash

    @model_validator(mode="after")
    def _manifest(self):
        if self.created_at.tzinfo is None or self.created_at.utcoffset() != dt.timedelta(0): raise ValueError("time_not_utc")
        if self.format != Version(major=1, minor=0): raise ValueError("unsupported_version")
        if len({table.table_id for table in self.tables}) != len(self.tables): raise ValueError("duplicate_copy_table")
        if len({item.id for item in self.times}) != len(self.times): raise ValueError("duplicate_copy_time")
        resource_ids = {item.id for item in self.resources}
        time_ids = {item.id for item in self.times}
        if len(resource_ids) != len(self.resources): raise ValueError("duplicate_copy_resource")
        if any(item.parent_id is not None and item.parent_id not in resource_ids for item in self.resources): raise ValueError("unresolved_copy_parent")
        if any(table.table_id not in resource_ids or table.data_time_id not in time_ids for table in self.tables): raise ValueError("unresolved_copy_table_reference")
        if any(item.source_id not in resource_ids for item in self.times): raise ValueError("unresolved_copy_source_reference")
        if any(unit.resource_id not in resource_ids for unit in self.coverage.units): raise ValueError("unresolved_copy_coverage_reference")
        if any(unit.resource_id not in resource_ids for table in self.tables for unit in table.coverage.units): raise ValueError("unresolved_table_coverage_reference")
        if len(set(self.selected_scope)) != len(self.selected_scope) or len(set(self.excluded_scope)) != len(self.excluded_scope) or set(self.selected_scope) & set(self.excluded_scope): raise ValueError("invalid_copy_scope")
        if not set(self.selected_scope + self.excluded_scope) <= resource_ids: raise ValueError("unresolved_copy_scope")
        return self


def validate_copy_rows(manifest: CopyManifest, rows: tuple[CopyRow, ...]) -> None:
    """Purely reconcile logical rows and all manifest references; storage is deliberately outside this step."""
    if not isinstance(manifest, CopyManifest) or type(rows) is not tuple or any(not isinstance(row, CopyRow) for row in rows):
        raise PackageError("invalid_copy_input")
    resources = {item.id: item for item in manifest.resources}
    tables = {item.table_id: item for item in manifest.tables}
    times = {item.id: item for item in manifest.times}
    scopes = {table.rights.row_scope_id for table in manifest.tables}
    row_ids: set[str] = set()
    occurrence_ids: set[tuple[str, str, int]] = set()
    rows_by_id = {row.id: row for row in rows}
    if len(rows_by_id) != len(rows): raise PackageError("duplicate_row")
    decision_ids = {item.id for item in manifest.dependencies if item.kind == "decision"}
    counted: dict[str, dict[str, int]] = {table_id: {"accepted": 0, "superseded": 0, "rejected": 0, "excluded": 0} for table_id in tables}
    for row in rows:
        if row.id in row_ids: raise PackageError("duplicate_row")
        row_ids.add(row.id)
        provenance = row.provenance
        occurrence = (provenance.source_id, provenance.table_id, provenance.ordinal)
        if occurrence in occurrence_ids: raise PackageError("duplicate_occurrence")
        occurrence_ids.add(occurrence)
        table = tables.get(provenance.table_id)
        if table is None or provenance.source_id not in resources or provenance.capture_id != manifest.capture_id:
            raise PackageError("unresolved_row_reference")
        table_resource = resources.get(table.table_id)
        if table_resource is None or table_resource.source_id != provenance.source_id or provenance.data_time_id not in times:
            raise PackageError("unresolved_row_reference")
        if provenance.rights_scope_id != table.rights.row_scope_id or provenance.rights_scope_id not in scopes:
            raise PackageError("unresolved_row_reference")
        columns = set(table.source_column_ids) | set(table.canonical_column_ids)
        if any(cell.column_id not in columns for cell in row.cells): raise PackageError("unresolved_cell_reference")
        if row.decision_id is not None and row.decision_id not in decision_ids: raise PackageError("unresolved_decision_reference")
        counted[table.table_id][row.disposition] += 1
    for table_id, table in tables.items():
        counts = table.counts
        observed = counted[table_id]
        if observed != {"accepted": counts.accepted, "superseded": counts.superseded, "rejected": counts.rejected, "excluded": counts.excluded}:
            raise PackageError("disposition_count_mismatch")
        if counts.source != sum(observed.values()): raise PackageError("disposition_count_mismatch")
    for row in rows:
        if row.superseded_by is None: continue
        winner = rows_by_id.get(row.superseded_by)
        group_id = tables[row.provenance.table_id].group_id
        same_place = winner is not None and (winner.provenance.table_id == row.provenance.table_id
                                             or group_id is not None and tables[winner.provenance.table_id].group_id == group_id)
        if winner is None or winner.id == row.id or not same_place or winner.disposition != "accepted":
            raise PackageError("unresolved_winner_reference")
    if not set(manifest.selected_scope + manifest.excluded_scope) <= set(resources): raise PackageError("unresolved_scope_reference")
