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
) -> str:
    if mode == "latest":
        return "refuse"
    if age_hours is None or age_hours < 0 or age_hours > max_age_hours:
        return "refuse"
    return "historical"


def expected_mixed_freshness(
    source_decisions: dict[str, str],
    required_sources: tuple[str, ...],
) -> tuple[bool, tuple[str, ...]]:
    """Return (answer_allowed, contributing_sources) for a mixed-source request."""
    if not source_decisions:
        return False, ()
    for src in required_sources:
        if source_decisions.get(src, "refuse") == "refuse":
            return False, ()
    allowed_sources = tuple(
        sorted(src for src, dec in source_decisions.items() if dec == "historical")
    )
    return bool(allowed_sources), allowed_sources


def expected_cache_key(
    question: str,
    principal: str,
    roles: tuple[str, ...],
    generation: int,
    acl_version: str,
    watermarks: tuple[tuple[str, str], ...],
    *,
    mode: str = "historical",
    approved_sources: tuple[str, ...] = (),
    mask_enabled: bool = True,
    hidden_names_key: str = "",
) -> tuple[object, ...]:
    return (
        question,
        principal,
        tuple(roles),
        generation,
        acl_version,
        tuple(sorted(watermarks)),
        mode,
        tuple(sorted(approved_sources)),
        bool(mask_enabled),
        hidden_names_key,
    )


def expected_max_age_for_source(
    source_id: str,
    overrides: list[dict[str, object]],
    default_sql_max_age: float,
    default_doc_max_age: float,
    source_kind: str = "sql",
) -> float:
    for entry in overrides:
        if entry.get("source_id") == source_id and entry.get("max_age_hours") is not None:
            return float(entry["max_age_hours"])  # type: ignore[arg-type]
    if source_kind == "documents":
        return float(default_doc_max_age)
    return float(default_sql_max_age)


def expected_capture_valid(
    pages: tuple[tuple[str, tuple[tuple[str, str], ...], str | None, bool], ...],
    *,
    source_id: str,
    max_pages: int,
    max_records: int,
) -> bool:
    """Independent oracle for whole-capture validation.

    Each page is (page_source_id, ((rec_id, rec_source_id), ...), next_cursor, complete).
    """
    if not pages or len(pages) > max_pages:
        return False
    total = 0
    for idx, (page_src, recs, next_cur, complete) in enumerate(pages):
        if page_src != source_id:
            return False
        total += len(recs)
        if total > max_records:
            return False
        for _rec_id, rec_src in recs:
            if rec_src != source_id:
                return False
        is_last = idx == len(pages) - 1
        if not is_last:
            if next_cur is None or complete:
                return False
        else:
            if next_cur is not None or not complete:
                return False
    return True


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
