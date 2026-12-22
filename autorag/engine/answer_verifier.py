"""G4 deterministic claim-binding verifier and number-leak guard (SEMANTIC_CONTRACT section 6, REUSE_MAP component 5).

Claims are bound from query rows by code. Every number in a draft must equal the claim it stands next to; a number that can not be
attributed is refused. Cited spans must be verbatim. Outcomes carry catalogue ids only; no model is called here.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable, Collection, Mapping, Sequence

from autorag.engine import metric_guards as mg
from autorag.engine.config import EngineConfig
from autorag.engine.sensitive import SensitivePolicy, normalize_digits

MSG_REFUSED = "MSG-SEM-01"
MSG_TIMEOUT = "MSG-SEM-02"
_PERCENT_UNITS = frozenset({"percent", "ratio"})
_MARKER = re.compile(r"\[([^\[\]]+)\]")
# strict on purpose: any digit run is a number, also when glued to letters
_NUMBER = re.compile(r"(?:(?<![\w.])[-+])?(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+|(?=\.\d))(?:\.\d+)?(?:\s?%|\s+percent\b)?", re.IGNORECASE)
_HUNDRED = Decimal(100)


@dataclass(frozen=True)
class VerifierSettings:
    timeout_ms: int
    decimal_abs_tol: Decimal
    percent_abs_tol: Decimal

    @classmethod
    def from_config(cls, config: EngineConfig) -> "VerifierSettings":
        return cls(
            timeout_ms=config.get("verifier.timeout_ms"),
            decimal_abs_tol=Decimal(str(config.get("verifier.decimal_abs_tol"))),
            percent_abs_tol=Decimal(str(config.get("verifier.percent_abs_tol"))),
        )


@dataclass(frozen=True)
class ClaimRecord:
    claim_id: str
    metric_id: str
    raw_value: int | float | Decimal | None  # None means "no data": no number may stand for it
    unit: str
    label: str = ""
    filters_hash: str = ""
    period: tuple[str, str] | None = None
    row_ids: tuple[object, ...] = ()
    plan_certificate_id: str = ""


@dataclass(frozen=True)
class Citation:
    source_id: str
    span: str
    sha256: str | None = None


@dataclass(frozen=True)
class Outcome:
    ok: bool
    message_id: str | None = None
    reason: str | None = None


def filters_hash(filters: Mapping[str, object]) -> str:
    payload = json.dumps(dict(filters), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def bind(rows: Sequence[Mapping[str, Any]], *, metric_id: str, unit: str, label_column: str | None = None,
         filters: Mapping[str, object] | None = None, period: tuple[str, str] | None = None, row_ids: tuple[object, ...] = (),
         certificate_id: str = "") -> list[ClaimRecord]:
    """One claim per result row, straight from the query result."""
    digest = filters_hash(filters or {})
    return [
        ClaimRecord(
            claim_id=f"{metric_id}:{index}", metric_id=metric_id, raw_value=row[mg.VALUE_COLUMN], unit=unit,
            label=str(row[label_column]) if label_column else "", filters_hash=digest, period=period, row_ids=row_ids,
            plan_certificate_id=certificate_id,
        )
        for index, row in enumerate(rows)
    ]


def _shown(claim: ClaimRecord, settings: VerifierSettings) -> str:
    """The value as code prints it, rounded finer than the verification tolerance."""
    value = claim.raw_value
    if value is None:
        return ""
    if isinstance(value, int):
        return str(value)
    exact = Decimal(str(value))
    if claim.unit in _PERCENT_UNITS:
        step = Decimal(1).scaleb((settings.percent_abs_tol * _HUNDRED).adjusted())
        return f"{(exact * _HUNDRED).quantize(step)}%"
    return str(exact.quantize(Decimal(1).scaleb(settings.decimal_abs_tol.adjusted())))


def render(claims: Sequence[ClaimRecord], settings: VerifierSettings) -> str:
    return "\n".join(f"{c.label or c.metric_id}: {_shown(c, settings)}" for c in claims)


def _matches(token: str, claim: ClaimRecord, settings: VerifierSettings) -> bool:
    value = claim.raw_value
    if value is None:
        return False
    text = token.lower().replace(",", "").strip()
    percent = text.endswith("%") or text.endswith("percent")
    number = Decimal(text.removesuffix("percent").removesuffix("%").strip())
    expected = Decimal(str(value))
    if claim.unit in _PERCENT_UNITS:
        return abs((number / _HUNDRED if percent else number) - expected) <= settings.percent_abs_tol
    if percent:
        return False
    if isinstance(value, int):
        return number == expected
    return abs(number - expected) <= settings.decimal_abs_tol


def _spans(text: str, needle: str) -> list[tuple[int, int]]:
    return [m.span() for m in re.finditer(re.escape(needle), text, re.IGNORECASE)] if needle else []


def _numbers_ok(text: str, claims: Sequence[ClaimRecord], settings: VerifierSettings) -> bool:
    labels = [c.label or c.metric_id for c in claims]
    if len(claims) > 1 and len({label.casefold() for label in labels}) != len(labels):
        return False
    found = [(start, end, claim) for claim, label in zip(claims, labels) for start, end in _spans(text, label)]
    seen = False
    for match in _NUMBER.finditer(text):
        if any(start <= match.start() < end for start, end, _ in found):
            continue
        if len(claims) == 1:
            claim = claims[0]
        else:
            before = [(end, end - start, c) for start, end, c in found if end <= match.start()]
            if not before:
                return False
            claim = max(before, key=lambda item: (item[0], item[1]))[2]
        if not _matches(match.group(0), claim, settings):
            return False
        seen = True
    # a claimed value that is nowhere in the draft was asserted some other way (words): refuse
    return seen or all(c.raw_value is None for c in claims)


def verify(draft: str, claims: Sequence[ClaimRecord], *, settings: VerifierSettings, sensitive: SensitivePolicy,
           citations: Sequence[Citation] = (), sources: Mapping[str, str] | None = None, restricted_values: Collection[str] = (),
           clock: Callable[[], float] = time.monotonic) -> Outcome:
    """`sources` are the retrieved, permitted passages by id."""
    started = clock()
    outcome = _check(normalize_digits(draft), claims, settings, sensitive, citations, sources or {}, restricted_values)
    if (clock() - started) * 1000.0 > settings.timeout_ms:
        return Outcome(False, MSG_TIMEOUT, "timeout")
    return outcome


def _check(draft: str, claims: Sequence[ClaimRecord], settings: VerifierSettings, sensitive: SensitivePolicy,
           citations: Sequence[Citation], sources: Mapping[str, str], restricted_values: Collection[str]) -> Outcome:
    def no(reason: str) -> Outcome:
        return Outcome(False, MSG_REFUSED, reason)

    folded = draft.casefold()
    if any(value and value.casefold() in folded for value in restricted_values):
        return no("restricted_value")
    cited = set()
    rest = draft
    for citation in citations:
        source = sources.get(citation.source_id)
        span = normalize_digits(citation.span)
        if source is None or not span or span not in normalize_digits(source):
            return no("citation_span")
        if citation.sha256 is not None and hashlib.sha256(citation.span.encode("utf-8")).hexdigest() != citation.sha256:
            return no("citation_hash")
        cited.add(citation.source_id)
        rest = rest.replace(span, " ")  # numbers inside a verbatim quote are grounded by the quote
    if any(marker not in cited for marker in _MARKER.findall(draft)):
        return no("citation_id")
    rest = _MARKER.sub(" ", rest)
    for claim in claims:
        for day in claim.period or ():
            rest = rest.replace(day, " ")
    # contact-shaped text outside verified quotes is never released, and a quote must already be masked
    bare = draft
    for claim in claims:
        shown = _shown(claim, settings)
        bare = bare.replace(shown, " ") if shown else bare
    if sensitive.mask_text(bare) != bare:
        return no("contact_value")
    if claims:
        return Outcome(True) if _numbers_ok(rest, claims, settings) else no("claim_mismatch")
    return no("ungrounded_number") if _NUMBER.search(rest) else Outcome(True)
