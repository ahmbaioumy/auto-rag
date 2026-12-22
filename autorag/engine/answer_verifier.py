"""G4 deterministic claim-binding verifier and number-leak guard (SEMANTIC_CONTRACT section 6, REUSE_MAP component 5).

Claims are bound from query rows by code. Every number in a draft must equal the claim it stands next to; a number that can not be
attributed is refused. Cited spans must be verbatim. Outcomes carry catalogue ids only; no model is called here.
"""

from __future__ import annotations

import datetime as _dt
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
_SENTENCE = re.compile(r"\n|;|(?<=[.!?])\s+")
_DATE = re.compile(r"(?<!\d)(?:\d{4}-\d{2}-\d{2}|20\d{6})(?!\d)")
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_MONTH = re.compile(r"\b(?:(?i:january|february|march|april|june|july|august|september|october|november|december)|May)\b")
# periods the engine can not check against dates: stating one is refused
_RELATIVE = re.compile(
    r"\b(?:today|yesterday|tomorrow|tonight|ytd|mtd|q[1-4]|(?:last|this|next|previous|past)\s+(?:week|month|quarter|year|day|night)s?"
    r"|monday|tuesday|wednesday|thursday|friday|saturday|sunday|jan|feb|apr|jun|jul|aug|sept?|oct|nov|dec)\b", re.IGNORECASE)
_ASSIGNED = re.compile(r"\b(\w+)\s*=\s*([\w-]+)")
_QUALIFIER = re.compile(r"\b(?i:for|in|at)\s+(?:(?i:the)\s+)?([A-Z][\w-]*|[A-Za-z]+\d[\w-]*)")
_NUMBER_WORDS = re.compile(
    r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen"
    r"|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundreds?|thousands?|millions?|billions?|trillions?|dozens?"
    r"|half|quarter|third|double|triple|twice|thrice|couple|pair|none|nil|single)\b", re.IGNORECASE)
# plain cardinals the verifier can bind exactly; every other word in _NUMBER_WORDS stays ambiguous and is refused
_UNIT_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen",
               "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen")
_TEN_WORDS = ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")  # value = (index + 2) * 10
_CARDINAL_WORD = "|".join(_UNIT_WORDS + _TEN_WORDS + ("hundred", "thousand"))
_CARDINAL = re.compile(rf"(?<![\w-])(?:{_CARDINAL_WORD})(?:[\s-]+(?:and[\s-]+)?(?:{_CARDINAL_WORD}))*(?![\w-])", re.IGNORECASE)
_WORD_PERCENT = re.compile(r"\s*(?:%|percent\b)", re.IGNORECASE)
_AFTER = re.compile(r"\s*([$\u20ac\u00a3]|[^\W\d_]+)")
_BEFORE = re.compile(r"(?:([$\u20ac\u00a3])|\b(usd|eur|gbp|aed))\s*$", re.IGNORECASE)
_MAGNITUDES = frozenset({"k", "m", "mn", "bn", "grand", "hundred", "thousand", "million", "billion"})
_TIME_UNITS = {
    "ms": "milliseconds", "s": "seconds", "sec": "seconds", "secs": "seconds", "second": "seconds", "seconds": "seconds",
    "min": "minutes", "mins": "minutes", "minute": "minutes", "minutes": "minutes", "h": "hours", "hr": "hours", "hrs": "hours",
    "hour": "hours", "hours": "hours", "day": "days", "days": "days", "week": "weeks", "weeks": "weeks",
}
_CURRENCIES = {"$": "usd", "usd": "usd", "dollar": "usd", "dollars": "usd", "\u20ac": "eur", "eur": "eur", "euros": "eur",
               "\u00a3": "gbp", "gbp": "gbp", "pounds": "gbp", "aed": "aed", "dirhams": "aed"}
_COUNT_NOUNS = frozenset({"ticket", "call", "contact", "agent", "case", "response", "row"})
_ANY_COUNT = frozenset({"", "count"})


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
    filters: tuple[tuple[str, str], ...] = ()  # the filters the query applied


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
    # G5 SEAM: masking. label_column must be an allowed column: the shared G5 function decides, after the merge.
    digest = filters_hash(filters or {})
    return [
        ClaimRecord(
            claim_id=f"{metric_id}:{index}", metric_id=metric_id, raw_value=row[mg.VALUE_COLUMN], unit=unit,
            label=str(row[label_column]) if label_column else "", filters_hash=digest, period=period, row_ids=row_ids,
            plan_certificate_id=certificate_id, filters=tuple(sorted((k, str(v)) for k, v in (filters or {}).items())),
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


def _close(number: Decimal, percent: bool, claim: ClaimRecord, settings: VerifierSettings) -> bool:
    value = claim.raw_value
    if value is None:
        return False
    expected = Decimal(str(value))
    if claim.unit in _PERCENT_UNITS:
        return abs((number / _HUNDRED if percent else number) - expected) <= settings.percent_abs_tol
    if percent:
        return False
    if isinstance(value, int):
        return number == expected
    return abs(number - expected) <= settings.decimal_abs_tol


def _matches(token: str, claim: ClaimRecord, settings: VerifierSettings) -> bool:
    text = token.lower().replace(",", "").strip()
    percent = text.endswith("%") or text.endswith("percent")
    return _close(Decimal(text.removesuffix("percent").removesuffix("%").strip()), percent, claim, settings)


def _cardinal(phrase: str) -> Decimal | None:
    """The exact value of one plain English cardinal ("twenty-one", "one hundred and five"), or None when the words do not form
    exactly one number (two numbers side by side, a misplaced "and", a scale word used twice)."""
    total = current = Decimal(0)
    last = ""  # "", unit, ten, hundred, thousand, and
    for word in (w.casefold() for w in re.split(r"[\s-]+", phrase)):
        if word == "and":
            if last not in ("hundred", "thousand"):
                return None
            last = "and"
        elif word in _UNIT_WORDS:
            value = Decimal(_UNIT_WORDS.index(word))
            if last in ("unit",) or (last == "ten" and not 0 < value < 10) or (value == 0 and last != ""):
                return None
            current, last = current + value, "unit"
        elif word in _TEN_WORDS:
            if last in ("unit", "ten"):
                return None
            current, last = current + (_TEN_WORDS.index(word) + 2) * 10, "ten"
        elif word == "hundred":
            if last == "" and current == 0:
                current = Decimal(1)
            elif last != "unit" or current >= 10:
                return None
            current, last = current * 100, "hundred"
        else:
            if total != 0 or last == "and" and current == 0:
                return None
            total, current, last = (current or Decimal(1)) * Decimal(10) ** 3, Decimal(0), "thousand"
    return None if last == "and" else total + current


def _word_numbers_ok(text: str, claim: ClaimRecord, settings: VerifierSettings) -> bool | None:
    """None: no cardinal words. True: every one equals the claim and carries its unit. False: one does not, or is not exact."""
    found = False
    for match in _CARDINAL.finditer(text):
        value = _cardinal(match.group(0))
        if value is None:
            return False
        end = match.end()
        percent = _WORD_PERCENT.match(text, end)
        if percent:
            end = percent.end()
        if not _close(value, percent is not None, claim, settings) or not _unit_ok(text, match.start(), end, claim.unit):
            return False
        found = True
    return True if found else None


def _spans(text: str, needle: str) -> list[tuple[int, int]]:
    return [m.span() for m in re.finditer(re.escape(needle), text, re.IGNORECASE)] if needle else []


def _calendar_month(period: tuple[str, str]) -> str | None:
    """The month name when the half-open period is exactly one calendar month."""
    start, end = (_dt.date.fromisoformat(d) for d in period)
    following = (start.replace(day=1) + _dt.timedelta(days=31 + 1)).replace(day=1)
    return _MONTHS[start.month - 1] if start.day == 1 and end == following else None


def _period_ok(text: str, period: tuple[str, str] | None) -> bool:
    days, months = _DATE.findall(text), [m.casefold() for m in _MONTH.findall(text)]
    if _RELATIVE.search(text):
        return False
    if not days and not months:
        return True
    if period is None:
        return False
    start, end = (_dt.date.fromisoformat(d) for d in period)
    named = {d.isoformat() for d in (start, end, end - _dt.timedelta(days=1))}
    named |= {d.replace("-", "") for d in named}
    return all(day in named for day in days) and all(month == _calendar_month(period) for month in months)


def _word_in(word: str, text: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text, re.IGNORECASE) is not None


def qualifiers_ok(text: str, *, period: tuple[str, str] | None, filters: Sequence[tuple[str, str]],
                  known_values: Collection[str] = (), names: Collection[str] = ()) -> bool:
    """True when every period and filter the text states is one the query applied. `names` are metric words, not filters."""
    applied = {str(v).casefold() for _, v in filters}
    allowed = applied | {n.casefold() for n in names}
    if not _period_ok(text, period):
        return False
    if any(v.casefold() not in allowed and _word_in(v, text) for v in map(str, known_values)):
        return False
    pairs = {(k.casefold(), str(v).casefold()) for k, v in filters}
    if any((k.casefold(), v.casefold()) not in pairs for k, v in _ASSIGNED.findall(text)):
        return False
    return all(
        token.casefold() in allowed or _MONTH.fullmatch(token) or _RELATIVE.fullmatch(token) for token in _QUALIFIER.findall(text)
    )


def _unit_ok(text: str, start: int, end: int, unit: str) -> bool:
    """The unit written beside a number must be the claim's unit."""
    unit = unit.casefold()
    before = _BEFORE.search(text[:start])
    words = [before.group(1) or before.group(2)] if before else []
    after = _AFTER.match(text, end)
    if after:
        words.append(after.group(1))
    for word in (w.casefold() for w in words):
        noun = word.removesuffix("s")
        if word in _MAGNITUDES:
            return False
        if word in _TIME_UNITS and unit not in (_TIME_UNITS[word], word):
            return False
        if word in _CURRENCIES and unit not in (_CURRENCIES[word], "currency"):
            return False
        if noun in _COUNT_NOUNS and unit not in _ANY_COUNT and unit.removesuffix("s") != noun:
            return False
    return True


def _pieces(sentence: str, claims: Sequence[ClaimRecord]) -> list[tuple[str, ClaimRecord | None]]:
    """One assertion per label; with a single claim the whole sentence is its assertion. Text before the first label of
    several claims belongs to none."""
    if len(claims) == 1:
        return [(sentence, claims[0])]
    found = sorted(
        ((start, -(end - start), claim) for claim in claims for start, end in _spans(sentence, claim.label or claim.metric_id)),
        key=lambda item: item[:2],
    )
    starts: list[tuple[int, ClaimRecord | None]] = [(0, None)]
    covered = 0
    for start, length, claim in found:
        if start >= covered:
            starts.append((start, claim))
            covered = start - length
    ends = [start for start, _ in starts[1:]] + [len(sentence)]
    return [(sentence[start:end], claim) for (start, claim), end in zip(starts, ends)]


def _assertions_ok(text: str, claims: Sequence[ClaimRecord], settings: VerifierSettings, known_values: Collection[str]) -> bool:
    labels = [c.label or c.metric_id for c in claims]
    if len(claims) > 1 and len({label.casefold() for label in labels}) != len(labels):
        return False
    seen = False
    for sentence in _SENTENCE.split(text):
        for piece, claim in _pieces(sentence, claims):
            bare = piece
            for label in sorted(labels, key=len, reverse=True):
                bare = re.sub(re.escape(label), " ", bare, flags=re.IGNORECASE)
            if claim is None:
                if _NUMBER.search(bare) or _NUMBER_WORDS.search(bare):
                    return False
                continue
            if not qualifiers_ok(bare, period=claim.period, filters=claim.filters, known_values=known_values, names=labels):
                return False
            bare = _DATE.sub(" ", bare)
            for _, value in claim.filters:
                bare = re.sub(rf"(?<![\w-]){re.escape(value)}(?![\w-])", " ", bare, flags=re.IGNORECASE)
            spelled = _word_numbers_ok(bare, claim, settings)
            if spelled is False:
                return False
            seen = seen or spelled is True
            # every other number word (half, dozen, hundreds, none, single ...) has no single exact value: refused
            if _NUMBER_WORDS.search(_CARDINAL.sub(" ", bare)):
                return False
            for match in _NUMBER.finditer(bare):
                if not _matches(match.group(0), claim, settings) or not _unit_ok(bare, match.start(), match.end(), claim.unit):
                    return False
                seen = True
    # a claimed value that is nowhere in the draft was asserted some other way: refuse
    return seen or all(c.raw_value is None for c in claims)


def verify(draft: str, claims: Sequence[ClaimRecord], *, settings: VerifierSettings, sensitive: SensitivePolicy,
           citations: Sequence[Citation] = (), sources: Mapping[str, str] | None = None, restricted_values: Collection[str] = (),
           known_values: Collection[str] = (), clock: Callable[[], float] = time.monotonic) -> Outcome:
    """`sources` are the retrieved, permitted passages by id."""
    started = clock()
    outcome = _check(normalize_digits(draft), claims, settings, sensitive, citations, sources or {}, restricted_values, known_values)
    if (clock() - started) * 1000.0 > settings.timeout_ms:
        return Outcome(False, MSG_TIMEOUT, "timeout")
    return outcome


def _check(draft: str, claims: Sequence[ClaimRecord], settings: VerifierSettings, sensitive: SensitivePolicy,
           citations: Sequence[Citation], sources: Mapping[str, str], restricted_values: Collection[str],
           known_values: Collection[str]) -> Outcome:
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
    if any(ch.isnumeric() and not ch.isdecimal() for ch in rest):  # fractions, superscripts, Roman numeral signs
        return no("number_in_words")
    # contact-shaped text outside verified quotes is never released, and a quote must already be masked
    bare = draft
    for claim in claims:
        shown = _shown(claim, settings)
        bare = bare.replace(shown, " ") if shown else bare
    if sensitive.mask_text(bare) != bare:
        return no("contact_value")
    if claims:
        return Outcome(True) if _assertions_ok(rest, claims, settings, known_values) else no("claim_mismatch")
    return no("ungrounded_number") if _NUMBER.search(rest) or _NUMBER_WORDS.search(rest) else Outcome(True)
