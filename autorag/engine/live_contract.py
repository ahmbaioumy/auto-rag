"""Typed request and answer boundary for live calculations."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from importlib.resources import files
from typing import Any

import yaml


class RefusalCode(str, Enum):
    PLAN_UNSUPPORTED = "PLAN_UNSUPPORTED"
    MAP_INVALID = "MAP_INVALID"
    SOURCE_CHANGED = "SOURCE_CHANGED"
    COVERAGE_INCOMPLETE = "COVERAGE_INCOMPLETE"
    CONSISTENCY_UNAVAILABLE = "CONSISTENCY_UNAVAILABLE"
    LIMIT_EXCEEDED = "LIMIT_EXCEEDED"
    CONVERSION_FAILED = "CONVERSION_FAILED"
    UNKNOWN_CODE = "UNKNOWN_CODE"
    LINK_CARDINALITY = "LINK_CARDINALITY"
    DISTINCT_KEYS_EXCEEDED = "DISTINCT_KEYS_EXCEEDED"
    CANCELLED = "CANCELLED"
    DEADLINE = "DEADLINE"
    RIGHTS_CHANGED = "RIGHTS_CHANGED"
    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"


@dataclass(frozen=True)
class LiveRefusal(Exception):
    code: RefusalCode
    sentence: str

    def __str__(self) -> str:
        return self.sentence


def refusal(code: RefusalCode) -> LiveRefusal:
    path = files("autorag").joinpath("engine", "live_strings.proposal.yaml")
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    sentence = loaded.get("refusals", {}).get(code.value) if isinstance(loaded, dict) else None
    if not isinstance(sentence, str):
        raise ValueError("live_refusal_text_missing")
    return LiveRefusal(code, sentence)


@dataclass(frozen=True)
class LiveLimits:
    deadline_seconds: float
    transferred_rows: int
    received_bytes: int
    result_rows: int
    distinct_keys: int

    def __post_init__(self) -> None:
        if self.deadline_seconds <= 0 or min(self.transferred_rows, self.received_bytes, self.result_rows, self.distinct_keys) <= 0:
            raise ValueError("live_limits_must_be_positive")


@dataclass(frozen=True)
class LiveRequest:
    plan: Any
    execution_map: Any
    confirmation_id: str
    actor_id: str
    rights_revision: str
    required_columns: tuple[str, ...]
    members: tuple[str, ...]
    require_common_snapshot: bool
    deadline_seconds: float
    transferred_rows: int
    received_bytes: int
    result_rows: int
    distinct_keys: int
    cancellation_poll_seconds: float
    cancellation: Any

    def __post_init__(self) -> None:
        if not self.confirmation_id or not self.actor_id or not self.rights_revision or not self.members:
            raise ValueError("live_request_identity_required")
        if not self.required_columns or min(self.deadline_seconds, self.transferred_rows, self.received_bytes,
                                            self.result_rows, self.distinct_keys) <= 0:
            raise ValueError("live_request_scope_and_limits_required")
        if self.cancellation_poll_seconds <= 0:
            raise ValueError("live_cancellation_poll_must_be_positive")

    @property
    def limits(self) -> LiveLimits:
        return LiveLimits(self.deadline_seconds, self.transferred_rows, self.received_bytes, self.result_rows, self.distinct_keys)


@dataclass(frozen=True)
class LiveRead:
    source_id: str
    started_at: dt.datetime
    finished_at: dt.datetime
    snapshot_basis: str
    version_token: str | None

    def __post_init__(self) -> None:
        if self.started_at.tzinfo is None or self.finished_at.tzinfo is None or self.finished_at < self.started_at:
            raise ValueError("live_read_interval_invalid")


@dataclass(frozen=True)
class LiveCoverage:
    included_periods: tuple[str, ...]
    excluded_periods: tuple[str, ...]
    complete: bool


@dataclass(frozen=True)
class LiveResult:
    value: Decimal | int | None
    unit: str
    scale: int
    reads: tuple[LiveRead, ...]
    coverage: LiveCoverage
    map_version: str
    moving_data_note: str
    groups: tuple[tuple[object, ...], ...] = ()

    def __post_init__(self) -> None:
        if self.scale < 0 or not self.reads or not self.map_version or not self.moving_data_note:
            raise ValueError("live_result_provenance_required")

