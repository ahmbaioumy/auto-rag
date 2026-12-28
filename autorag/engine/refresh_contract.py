"""Typed S0 boundary shared by refresh and answer orchestration; implementations live elsewhere."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Protocol, Sequence


class FreshnessMode(Enum):
    LATEST = "latest"
    HISTORICAL = "historical"


class FreshnessDecision(Enum):
    LIVE = "live"
    HISTORICAL = "historical"
    REFUSE = "refuse"


class Completeness(Enum):
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"


@dataclass(frozen=True)
class SourceCursor:
    source_id: str
    cursor: str | None
    watermark: str | None


@dataclass(frozen=True)
class CapturedPage:
    source_id: str
    records: tuple[object, ...]
    next_cursor: str | None
    complete: bool


@dataclass(frozen=True)
class SourceCapture:
    """B6: ONE immutable object from the scan to the publication; everything that describes this capture travels in it, the
    coordinator keeps nothing of it per source, so two overlapping captures can never mix. A structure capture also carries its
    scan's structure (the snapshot without values) and the binding proof measured on that same scan (`proof`, None = not
    measured)."""
    source_id: str
    pages: tuple[CapturedPage, ...]
    cursor: SourceCursor
    completeness: Completeness
    snapshot_at: datetime | None = None
    structure: Any = field(default=None, compare=False)  # discovery.Snapshot without values (structure captures only)
    proof: bytes | None = field(default=None, compare=False)  # the binding proof measured on this capture's scan
    # SQL row captures: (hide list the items were built with, captured columns, withheld values). Memory only, never printed.
    hidden: tuple[frozenset[str], frozenset[str], tuple[tuple[str, Any], ...]] | None = field(default=None, compare=False, repr=False)
    watermark_fields: frozenset[str] | None = field(default=None, compare=False)  # the fields the watermark was built from
    # SQL row captures: (discovery.Snapshot or None, table, scan succeeded, error type or None)
    discovery: tuple[Any, str, bool, str | None] | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class PublicationResult:
    published: bool
    generation: int | None
    cursors: tuple[SourceCursor, ...]
    run_id: str
    message_id: str | None = None
    failure_kind: str | None = None


@dataclass(frozen=True)
class FreshnessResult:
    decision: FreshnessDecision
    snapshot_at: datetime | None
    age_hours: float | None
    message_id: str | None


@dataclass(frozen=True)
class GenerationPin:
    generation: int
    token: str


@dataclass(frozen=True)
class AuthorizationSnapshot:
    principal_id: str
    effective_role_scope: tuple[str, ...]
    acl_version: str
    allowed: bool


@dataclass(frozen=True)
class CacheIdentity:
    question: str
    principal_id: str
    effective_role_scope: tuple[str, ...]
    knowledge_generation: int
    acl_version: str
    source_watermarks: tuple[tuple[str, str], ...]
    mode: str = "historical"
    approved_sources: tuple[str, ...] = ()
    mask_enabled: bool = True
    hidden_names_key: str = ""


@dataclass(frozen=True)
class AnswerHandoff:
    question: str
    principal_id: str
    authorization: AuthorizationSnapshot
    pin: GenerationPin
    source_watermarks: tuple[tuple[str, str], ...]
    cache_identity: CacheIdentity
    freshness: tuple[tuple[str, FreshnessResult], ...]
    # The ACL paths the authorization was decided on (empty = the source ids themselves). A user with rights on some tables of a
    # source only is authorized on exactly these tables, never on the whole source.
    resource_ids: tuple[str, ...] = ()


class PrepareRefused(RuntimeError):
    """`prepare` gave no handoff. `message_id` is the catalogue id the caller shows; str() stays the catalogue text."""

    def __init__(self, message_id: str, text: str) -> None:
        super().__init__(text)
        self.message_id = message_id


class SourceReader(Protocol):
    def capture(self, source_id: str, cursor: SourceCursor | None) -> SourceCapture: ...


class RefreshPublisher(Protocol):
    def publish(self, captures: Sequence[SourceCapture], run_id: str) -> PublicationResult: ...


class FreshnessPolicy(Protocol):
    def evaluate(self, mode: FreshnessMode, snapshot_at: datetime | None, now: datetime, max_age_hours: float) -> FreshnessResult: ...


class GenerationPinner(Protocol):
    def pin(self, generation: int | None) -> GenerationPin: ...


class AccessChecker(Protocol):
    def check(self, principal_id: str, resource_ids: Sequence[str]) -> AuthorizationSnapshot: ...


class AnswerEntrypoint(Protocol):
    """Answer-side boundary (G4/G6 call this). Empty source_ids is refused with MSG-ACL-01; required_sources None = all required."""

    def prepare(
        self,
        question: str,
        principal_id: str,
        *,
        source_ids: Sequence[str],
        required_sources: Sequence[str] | None = None,
        mode: FreshnessMode = FreshnessMode.HISTORICAL,
    ) -> AnswerHandoff: ...

    def recheck_before_release(self, handoff: AnswerHandoff, resource_ids: Sequence[str] = ()) -> AuthorizationSnapshot: ...
