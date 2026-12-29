"""Read-only SQL Server Change Tracking decision and delta application adapter."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable


@dataclass(frozen=True)
class ChangeBatch:
    database_identity: str
    table_identity: str
    minimum_valid_version: int
    current_version: int
    saved_version: int
    enabled: bool
    readable: bool
    inserted: tuple[Any, ...] = ()
    updated: tuple[Any, ...] = ()
    deleted: tuple[Any, ...] = ()


@dataclass(frozen=True)
class DeltaDecision:
    mode: str
    reason: str
    keys: tuple[Any, ...] = ()
    deleted: tuple[Any, ...] = ()
    watermark: int | None = None


def choose_change_tracking(batch: ChangeBatch, database_identity: str, table_identity: str,
                           saved_version: int) -> DeltaDecision:
    if not batch.enabled or not batch.readable:
        return DeltaDecision("full_scan", "tracking_unavailable")
    if batch.database_identity != database_identity or batch.table_identity != table_identity:
        return DeltaDecision("full_scan", "identity_changed")
    if batch.saved_version != saved_version or saved_version < batch.minimum_valid_version:
        return DeltaDecision("full_scan", "retention_gap")
    return DeltaDecision("delta", "continuous", tuple(dict.fromkeys((*batch.inserted, *batch.updated))),
                         batch.deleted, batch.current_version)


def apply_delta(decision: DeltaDecision, fetch_current: Callable[[tuple[Any, ...]], Iterable[Any]],
                upsert: Callable[[Iterable[Any]], Any], delete: Callable[[tuple[Any, ...]], Any]) -> None:
    if decision.mode != "delta":
        raise ValueError("full_scan_required")
    upsert(fetch_current(decision.keys))
    delete(decision.deleted)


def synchronize(read_existing_tracking: Callable[[], ChangeBatch], *, database_identity: str,
                table_identity: str, saved_version: int,
                fetch_current: Callable[[tuple[Any, ...]], Iterable[Any]],
                upsert: Callable[[Iterable[Any]], Any], delete: Callable[[tuple[Any, ...]], Any],
                full_scan: Callable[[str], Any]) -> DeltaDecision:
    """Read an already enabled feed; unavailable, stale, or mismatched tracking invokes full comparison."""
    batch = read_existing_tracking()
    decision = choose_change_tracking(batch, database_identity, table_identity, saved_version)
    if decision.mode == "full_scan":
        full_scan(decision.reason)
        return decision
    apply_delta(decision, fetch_current, upsert, delete)
    return decision
