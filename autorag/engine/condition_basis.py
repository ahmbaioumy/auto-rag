"""Evidence binding and conservative cleanup for conditions in a proposed reading.

The records here are deliberately independent of catalogue objects and access
policy. A caller supplies one record per condition and per period endpoint; this
module never discovers columns, values, rights, or approved population rules.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from typing import Iterable


class BasisKind(str, Enum):
    """Where the person-facing justification for a binding came from."""

    QUESTION = "question_words"
    CONTEXT = "confirmed_chat_context"
    DEFINITION = "approved_business_definition"
    NONE = "none"


@dataclass(frozen=True)
class Evidence:
    """A typed provenance claim for exactly one target.

    `question_words` records source offsets instead of searching for a value
    anywhere in the question. The selected text must be nonempty and the target
    must exactly match the condition or endpoint being justified.
    """

    kind: BasisKind
    target: str
    words: str = ""
    place: tuple[int, int] | None = None
    source_text: str = ""
    reference: str = ""

    @classmethod
    def question_words(cls, question: str, start: int, end: int, target: str) -> "Evidence":
        """Create a location-bound claim from an exact question span."""
        words = question[start:end] if 0 <= start < end <= len(question) else ""
        return cls(BasisKind.QUESTION, target, words, (start, end), question)

    @classmethod
    def confirmed_context(cls, statement: str, target: str) -> "Evidence":
        """Create a claim backed by context already confirmed in the chat."""
        return cls(BasisKind.CONTEXT, target, statement, source_text=statement)

    @classmethod
    def approved_definition(cls, statement: str, target: str, reference: str) -> "Evidence":
        """Create a claim backed by an approved business definition."""
        return cls(BasisKind.DEFINITION, target, statement, source_text=statement, reference=reference)


@dataclass(frozen=True)
class Basis:
    """Validated result of checking one evidence claim against its target."""

    kind: BasisKind
    target: str
    words: str = ""
    place: tuple[int, int] | None = None
    reference: str = ""
    reason: str = ""


@dataclass(frozen=True)
class Condition:
    """One column/operator/value predicate and any words that must survive."""

    target: str
    operator: str
    value: str
    evidence: Evidence | None = None
    protected_words: tuple[str, ...] = ()
    population_rule: bool = False


@dataclass(frozen=True)
class PeriodEndpoint:
    """One independently evidenced endpoint such as a year, start, or end."""

    side: str
    value: str
    evidence: Evidence | None = None


@dataclass(frozen=True)
class ReadingFacts:
    """The proposed conditions and dates plus their source question."""

    question: str
    conditions: tuple[Condition, ...] = ()
    periods: tuple[PeriodEndpoint, ...] = ()


@dataclass(frozen=True)
class CleanupResult:
    """A cleaned record, or the unchanged record and an unresolved reason."""

    cleaned: bool
    facts: ReadingFacts
    removed: tuple[Condition, ...] = ()
    reason: str = ""


def _valid(evidence: Evidence | None, target: str, question: str = "") -> Basis:
    if evidence is None:
        return Basis(BasisKind.NONE, target, reason="No evidence record was supplied.")
    if evidence.target != target:
        return Basis(BasisKind.NONE, target, reason="The evidence is bound to a different target.")
    if evidence.kind is BasisKind.QUESTION:
        start_end = evidence.place
        if start_end is None or not evidence.source_text:
            return Basis(BasisKind.NONE, target, reason="Question evidence has no source location.")
        start, end = start_end
        if not (0 <= start < end <= len(evidence.source_text)):
            return Basis(BasisKind.NONE, target, reason="Question evidence has an invalid source location.")
        located = evidence.source_text[start:end]
        if located != evidence.words or (question and evidence.source_text != question):
            return Basis(BasisKind.NONE, target, reason="Question words do not match their recorded location.")
        return Basis(BasisKind.QUESTION, target, located, start_end)
    if evidence.kind is BasisKind.CONTEXT:
        if not evidence.source_text or evidence.words != evidence.source_text:
            return Basis(BasisKind.NONE, target, reason="Confirmed context has no verifiable statement.")
        return Basis(BasisKind.CONTEXT, target, evidence.words)
    if evidence.kind is BasisKind.DEFINITION:
        if not evidence.reference or not evidence.source_text:
            return Basis(BasisKind.NONE, target, reason="The approved definition has no reference.")
        return Basis(BasisKind.DEFINITION, target, evidence.words, reference=evidence.reference)
    return Basis(BasisKind.NONE, target, reason="The evidence source is none.")


def condition_basis(condition: Condition) -> Basis:
    """Return the validated basis for one condition's exact target binding."""
    return _valid(condition.evidence, condition.target)


def period_endpoint_basis(endpoint: PeriodEndpoint) -> Basis:
    """Return the validated basis for this endpoint alone, not the whole period."""
    return _valid(endpoint.evidence, f"period.{endpoint.side}")


def _protected_words(condition: Condition) -> tuple[str, ...]:
    """Return explicit limiting or negative language attached to the predicate."""
    return tuple(word for word in condition.protected_words if word.strip())


def _first_unbased(conditions: Iterable[Condition], question: str) -> tuple[Condition, ...]:
    return tuple(condition for condition in conditions if _valid(condition.evidence, condition.target, question).kind is BasisKind.NONE)


def clean_unbased_conditions(facts: ReadingFacts) -> CleanupResult:
    """Remove unsupported predicates only when every sourced requirement remains.

    A predicate carrying explicit negative or limiting language cannot be
    discarded: without a target binding the safe result is unresolved. Conditions
    marked as population rules are immutable here because this helper has no
    authority over the approved population.
    """
    unbased = _first_unbased(facts.conditions, facts.question)
    unbased_periods = tuple(endpoint for endpoint in facts.periods
                            if period_endpoint_basis(endpoint).kind is BasisKind.NONE)
    if not unbased and not unbased_periods:
        return CleanupResult(True, facts)
    protected = tuple((condition, _protected_words(condition)) for condition in unbased
                      if condition.population_rule or _protected_words(condition))
    if protected:
        condition, words = protected[0]
        if condition.population_rule:
            return CleanupResult(False, facts, reason=f"Condition for {condition.target} is an approved population rule.")
        return CleanupResult(False, facts, reason=f"Condition for {condition.target} carries protected words: {' '.join(words)}.")
    if unbased_periods:
        endpoint = unbased_periods[0]
        return CleanupResult(False, facts, reason=f"The period {endpoint.side} has no basis and cannot be removed as a condition.")
    retained = tuple(condition for condition in facts.conditions if condition not in unbased)
    if any(_valid(condition.evidence, condition.target, facts.question).kind is BasisKind.NONE for condition in retained):
        return CleanupResult(False, facts, reason="Removing unbased conditions would leave a sourced condition unresolved.")
    cleaned = replace(facts, conditions=retained)
    return CleanupResult(True, cleaned, unbased, "Removed only conditions with no target-bound basis.")


def make_condition(target: str, operator: str, value: str, evidence: Evidence | None = None,
                   protected_words: tuple[str, ...] = (), population_rule: bool = False) -> Condition:
    """Canonical producer for a condition record supplied to the pure checks."""
    return Condition(target, operator, value, evidence, protected_words, population_rule)


def make_period_endpoint(side: str, value: str, evidence: Evidence | None = None) -> PeriodEndpoint:
    """Canonical producer for a separately evidenced period endpoint."""
    return PeriodEndpoint(side, value, evidence)


def make_reading_facts(question: str, conditions: tuple[Condition, ...] = (),
                       periods: tuple[PeriodEndpoint, ...] = ()) -> ReadingFacts:
    """Canonical producer for the complete condition and period audit input."""
    return ReadingFacts(question, conditions, periods)
