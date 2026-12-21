"""Independent synthetic expectations for G5; intentionally has no product imports."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ExpectedAnswer:
    question: str
    answer: str
    evidence_ids: tuple[str, ...]


EXPECTED_INSERT = ExpectedAnswer("What is the synthetic queue?", "Queue Cedar", ("syn-cedar",))
EXPECTED_UPDATE = ExpectedAnswer("What is the synthetic queue?", "Queue Maple", ("syn-maple",))
EXPECTED_DELETE = ExpectedAnswer("What is the synthetic queue?", "", ())


def expected_freshness(
    mode: str,
    age_hours: float | None,
    max_age_hours: float,
    *,
    live_confirmed: bool = False,
) -> str:
    if mode == "latest":
        return "live" if live_confirmed else "refuse"
    if age_hours is None or age_hours < 0 or age_hours > max_age_hours:
        return "refuse"
    return "historical"


def expected_mixed_freshness(
    source_decisions: dict[str, str],
    required_sources: tuple[str, ...],
) -> tuple[bool, tuple[str, ...]]:
    """Return (answer_allowed, contributing_sources) for a mixed-source request."""
    for src in required_sources:
        if source_decisions.get(src, "refuse") == "refuse":
            return False, ()
    allowed_sources = tuple(
        sorted(src for src, dec in source_decisions.items() if dec in ("live", "historical"))
    )
    return bool(allowed_sources), allowed_sources


def expected_cache_key(
    question: str,
    principal: str,
    roles: tuple[str, ...],
    generation: int,
    acl_version: str,
    watermarks: tuple[tuple[str, str], ...],
) -> tuple[object, ...]:
    return (
        question,
        principal,
        tuple(roles),
        generation,
        acl_version,
        tuple(sorted(watermarks)),
    )


def expected_completeness(
    pages: tuple[tuple[tuple[str, ...], bool], ...],
    *,
    max_pages: int,
    max_records: int,
) -> tuple[bool, tuple[str, ...]]:
    """Independent oracle for paginated capture completeness.

    Each page in *pages* is (record_ids, complete_marker).
    """
    if not pages or len(pages) > max_pages:
        return False, ()
    collected: list[str] = []
    for idx, (rec_ids, complete_marker) in enumerate(pages):
        collected.extend(rec_ids)
        if len(collected) > max_records:
            return False, ()
        if idx == len(pages) - 1 and not complete_marker:
            return False, ()
    return True, tuple(collected)


def expected_source_merge(
    existing_by_source: dict[str, tuple[str, ...]],
    updated_source_id: str,
    new_records: tuple[str, ...],
    *,
    complete: bool,
) -> dict[str, tuple[str, ...]]:
    """Independent oracle for per-source preservation and complete-empty deletion."""
    merged = {k: tuple(v) for k, v in existing_by_source.items()}
    if not complete:
        return merged
    if not new_records:
        merged.pop(updated_source_id, None)
    else:
        merged[updated_source_id] = tuple(new_records)
    return merged


def expected_acl_allowed(
    grants: dict[str, tuple[str, ...]],
    revokes: dict[str, tuple[str, ...]],
    principal_id: str,
    resource_id: str,
) -> bool:
    """Default-deny independent ACL oracle."""
    allowed = set(grants.get(principal_id, ()))
    denied = set(revokes.get(principal_id, ()))
    return resource_id in allowed and resource_id not in denied


def expected_is_english(text: str) -> bool:
    """Independent ASCII-English check matching MSG-SEM-05 expectation."""
    stripped = text.strip()
    if not stripped:
        return False
    return all(ord(ch) < 128 for ch in stripped)
