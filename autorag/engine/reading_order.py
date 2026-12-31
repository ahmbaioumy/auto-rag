"""Deterministic ordering of structured candidate readings.

The module only compares typed descriptions. It does not inspect a database,
change a predicate, run a query, or decide access. Contradictions are filtered
before condition evidence is considered; a genuine tie always has no first.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from typing import Sequence


class CountMeaning(str, Enum):
    """Count semantics established upstream from the approved model."""

    ENTITY_ABOVE_ROWS = "entity_above_event_rows"
    TABLE_ROW = "table_row"
    CONFIRMED_QUANTITY = "confirmed_quantity"
    OTHER = "other"


class ReadingDecision(str, Enum):
    """Outcome category for an ordering decision."""

    FIRST = "first"
    TIE = "tie"
    NO_CANDIDATE = "no_candidate"
    CONTRADICTION_FILTERED = "contradiction_filtered"


@dataclass(frozen=True)
class ConditionDescription:
    """A condition binding with evidence state from condition_basis."""

    target: str
    operator: str
    value: str
    has_basis: bool
    protected_words: tuple[str, ...] = ()
    approved_population_rule: bool = False


@dataclass(frozen=True)
class Reading:
    """Structured account of what one proposed reading counts or computes."""

    label: str
    asked_for: str
    grain: str
    measure: str
    link_path: tuple[str, ...] = ()
    date: str = ""
    conditions: tuple[ConditionDescription, ...] = ()
    groups: tuple[str, ...] = ()
    contradictions: tuple[str, ...] = ()
    unbased_conditions: tuple[str, ...] = ()
    count_meaning: CountMeaning = CountMeaning.OTHER
    quantity_confirmed: bool = False


@dataclass(frozen=True)
class OrderResult:
    """The chosen first reading, if one is justified, and an audit reason."""

    first: Reading | None
    ordered: tuple[Reading, ...]
    decision: ReadingDecision
    reason: str


def make_condition_description(target: str, operator: str, value: str, has_basis: bool,
                               protected_words: tuple[str, ...] = (),
                               approved_population_rule: bool = False) -> ConditionDescription:
    """Canonical producer for a condition in a structured candidate."""
    return ConditionDescription(target, operator, value, has_basis, protected_words, approved_population_rule)


def make_reading(label: str, asked_for: str, grain: str, measure: str, link_path: tuple[str, ...] = (),
                 date: str = "", conditions: tuple[ConditionDescription, ...] = (), groups: tuple[str, ...] = (),
                 contradictions: tuple[str, ...] = (), unbased_conditions: tuple[str, ...] = (),
                 count_meaning: CountMeaning = CountMeaning.OTHER,
                 quantity_confirmed: bool = False) -> Reading:
    """Canonical producer for the structured description consumed by choose_first."""
    return Reading(label, asked_for, grain, measure, link_path, date, conditions, groups,
                   contradictions, unbased_conditions, count_meaning, quantity_confirmed)


def _requirements(reading: Reading) -> tuple[object, ...]:
    """Fields that distinguish meaning; condition lists are compared separately."""
    return (reading.asked_for, reading.grain, reading.measure, reading.link_path, reading.date,
            reading.groups, reading.count_meaning, reading.quantity_confirmed)


def _condition_signature(reading: Reading) -> tuple[tuple[str, str, str, bool], ...]:
    return tuple(sorted((condition.target, condition.operator, condition.value,
                         condition.approved_population_rule) for condition in reading.conditions))


def _can_remove_only_unbased(one: Reading, two: Reading, confirmed_context: tuple[str, ...]) -> bool:
    """Whether one reading adds only conditions with no basis to the other."""
    if _requirements(one) != _requirements(two):
        return False
    if _condition_signature(one) == _condition_signature(two):
        return False
    one_by_identity = {(condition.target, condition.operator, condition.value): condition for condition in one.conditions}
    two_by_identity = {(condition.target, condition.operator, condition.value): condition for condition in two.conditions}
    shared = one_by_identity.keys() & two_by_identity.keys()
    if any(one_by_identity[key] != two_by_identity[key] for key in shared):
        return False
    extra_one = tuple(one_by_identity[key] for key in one_by_identity.keys() - shared)
    extra_two = tuple(two_by_identity[key] for key in two_by_identity.keys() - shared)
    if extra_one and extra_two:
        return False
    extras = extra_one or extra_two
    if not extras:
        return False
    if any(condition.has_basis or condition.protected_words or condition.approved_population_rule for condition in extras):
        return False
    confirmed_targets = {fact.partition("=")[0] for fact in confirmed_context}
    if any(condition.target in confirmed_targets for condition in extras):
        return False
    labels = {condition.target for condition in extras}
    return labels <= set(one.unbased_conditions if extra_one else two.unbased_conditions)


def _count_rule(readings: Sequence[Reading], requested: CountMeaning | None) -> tuple[Reading, ...] | None:
    """Select an explicit count grain only when its semantics are established."""
    if requested is None or requested is CountMeaning.OTHER:
        return None
    matching = tuple(reading for reading in readings if reading.count_meaning is requested)
    if not matching:
        return None
    meaning = requested
    if meaning is CountMeaning.CONFIRMED_QUANTITY:
        confirmed = tuple(reading for reading in matching if reading.quantity_confirmed)
        return confirmed if confirmed else None
    return matching


def choose_first(readings: Sequence[Reading], *, wording: str = "",
                 confirmed_context: tuple[str, ...] = (),
                 requested_count_meaning: CountMeaning | None = None) -> OrderResult:
    """Choose a first reading only after contradictions and supported meaning.

    `wording` is retained for caller-supplied traceability and never searched for
    numbers or column names. Confirmed context is likewise not inferred from a
    prior message: the caller passes its confirmed records explicitly.
    """
    candidates = tuple(readings)
    if not candidates:
        return OrderResult(None, (), ReadingDecision.NO_CANDIDATE, "There is no candidate reading to choose.")
    possible = tuple(reading for reading in candidates if not reading.contradictions)
    if not possible:
        return OrderResult(None, (), ReadingDecision.CONTRADICTION_FILTERED,
                           "Every candidate contradicts a stated requirement.")
    if len(possible) != len(candidates):
        if len(possible) == 1:
            return OrderResult(possible[0], possible, ReadingDecision.FIRST,
                               "The other reading contradicts a stated requirement.")
        candidates = possible
    count_choice = _count_rule(candidates, requested_count_meaning)
    if count_choice:
        distinct = tuple(dict.fromkeys(count_choice))
        if len(distinct) == 1:
            selected = distinct[0]
            return OrderResult(selected, (selected, *(reading for reading in candidates if reading != selected)),
                               ReadingDecision.FIRST, "The confirmed count meaning matches this reading's grain.")
    for proposed in candidates:
        for alternative in candidates:
            if proposed is alternative:
                continue
            if len(proposed.conditions) < len(alternative.conditions) \
                    and _can_remove_only_unbased(alternative, proposed, confirmed_context):
                return OrderResult(proposed, (proposed, *(reading for reading in candidates if reading != proposed)),
                                   ReadingDecision.FIRST,
                                   "This reading differs only by removing a condition without a basis.")
    if len(candidates) == 1:
        return OrderResult(candidates[0], candidates, ReadingDecision.FIRST,
                           "Only one non-contradictory candidate remains.")
    return OrderResult(None, candidates, ReadingDecision.TIE,
                       "The surviving readings differ in meaning or are equally supported; no first reading is justified.")


def with_unbased_condition(reading: Reading, target: str) -> Reading:
    """Return a description marked with one condition lacking a verified basis."""
    return replace(reading, unbased_conditions=(*reading.unbased_conditions, target))
