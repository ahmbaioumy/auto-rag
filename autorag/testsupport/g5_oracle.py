"""Independent synthetic expectations for G5; intentionally has no product imports."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ExpectedAnswer:
    question: str
    answer: str
    evidence_ids: tuple[str, ...]


EXPECTED_INSERT = ExpectedAnswer("What is the synthetic queue?", "Queue Cedar", ("syn-cedar",))
EXPECTED_UPDATE = ExpectedAnswer("What is the synthetic queue?", "Queue Maple", ("syn-maple",))


def expected_freshness(mode: str, age_hours: float | None, max_age_hours: float) -> str:
    if age_hours is None or age_hours > max_age_hours:
        return "refuse"
    if mode == "latest":
        return "refuse"
    return "live" if mode == "live" else "historical"


def expected_cache_key(question: str, principal: str, roles: tuple[str, ...], generation: int,
                       acl_version: str, watermarks: tuple[tuple[str, str], ...]) -> tuple[object, ...]:
    return question, principal, roles, generation, acl_version, tuple(sorted(watermarks))
