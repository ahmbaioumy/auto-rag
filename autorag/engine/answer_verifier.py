"""G4 deterministic claim-binding verifier and number-leak guard (SEMANTIC_CONTRACT section 6, REUSE_MAP component 5).

Claims are bound from query rows by code. Every number in a draft must equal the claim it stands next to; a number that can not be
attributed is refused. Cited spans must be verbatim. Outcomes carry catalogue ids only; no model is called here.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
import functools
import time
from dataclasses import dataclass, field, replace
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Any, Callable, Collection, Mapping, Sequence

from autorag.engine import knowledge_model as km
from autorag.engine import language
from autorag.engine import metric_guards as mg
from autorag.engine.config import _G1_PATHS_CONFIG, EngineConfig, get_message
from autorag.engine.sensitive import SensitivePolicy, normalize_digits
from autorag.tools.config_loader import shared_proof_config

MSG_REFUSED = "MSG-SEM-01"
MSG_TIMEOUT = "MSG-SEM-02"
_PERCENT_UNITS = frozenset({"percent", "ratio"})
_MARKER = re.compile(r"\[([^\[\]]+)\]")
_HUNDRED = Decimal(100)
_FLOAT_DIGITS = 15  # technical constant, no setting: the significant digits a 64-bit float holds for certain
_SENTENCE = re.compile(r"\n|;|(?<=[.!?])\s+")
_DATE = re.compile(r"(?<!\d)(?:\d{4}-\d{2}-\d{2}|\d{8})(?!\d)")  # an ISO day, or eight digits that are a real calendar day (`_is_day`)
_ASSIGNED = re.compile(r"\b(\w+)\s*=\s*([\w-]+)")
_ANY_COUNT = frozenset({"", "count"})
_TEN_WORD = "ten"  # the unit word whose position (value) is the number base of the spelled scales


def _label_pattern(label: str) -> str:
    """A label as a whole word or phrase: the id "m" must never match the m of "minutes" or "December"."""
    return rf"(?<![\w-]){re.escape(label)}(?![\w-])"


@dataclass(frozen=True)
class _Patterns:
    number_words: re.Pattern[str]  # every number word, exact or ambiguous
    cardinal: re.Pattern[str]  # a run of exact cardinals the verifier can bind
    month: re.Pattern[str]  # a month name ("May" only with a capital letter)
    relative: re.Pattern[str]  # a period the engine can not check against dates: stating one is refused
    before: re.Pattern[str]  # a currency symbol or code right before a number
    after: re.Pattern[str]  # the word or symbol right after a number
    number: re.Pattern[str]  # strict on purpose: any digit run is a number, also when glued to letters
    word_percent: re.Pattern[str]  # "%" or the percent word written after a spelled number
    qualifier: re.Pattern[str]  # "for / in / at [the] Name": a stated filter value


@functools.lru_cache(maxsize=None)
def _patterns() -> _Patterns:
    """Built from the one language file on first use (words: kit `config/language.en.yaml`, loader: `language.py`)."""
    lang = language.load()
    exact = lang.units + lang.tens + lang.scales
    word = lang.alternatives(exact)
    joiner = lang.alternatives(lang.joiner_words)
    cardinal = re.compile(rf"(?<![\w-])(?:{word})(?:[\s-]+(?:(?:{joiner})[\s-]+)?(?:{word}))*(?![\w-])", re.IGNORECASE)
    percent = lang.alternatives(lang.percent_words)
    number = re.compile(
        rf"(?:(?<![\w.])[-+])?(?:\d{{1,3}}(?:,\d{{3}})+(?!\d)|\d+|(?=\.\d))(?:\.\d+)?(?:\s?%|\s+(?:{percent})\b)?", re.IGNORECASE)
    qualifier = re.compile(rf"\b(?i:{lang.alternatives(lang.qualifier_words)})\s+(?:(?i:{lang.alternatives(lang.article_words)})\s+)?"
                           r"([A-Z][\w-]*|[A-Za-z]+\d[\w-]*)")
    plain = [m for m in lang.months if m not in lang.months_capitalised_only]
    capital = [m.capitalize() for m in lang.months if m in lang.months_capitalised_only]
    month = re.compile(rf"\b(?:(?i:{lang.alternatives(plain)})|{lang.alternatives(capital)})\b")
    relative = re.compile(
        rf"\b(?:{lang.alternatives(lang.relative_words)}|q[1-4]|(?:{lang.alternatives(lang.relative_prefixes)})\s+"
        rf"(?:{lang.alternatives(lang.relative_units)})s?|{lang.alternatives(lang.weekdays)}|{lang.alternatives(lang.month_abbreviations)})\b",
        re.IGNORECASE)
    symbols = "".join(re.escape(s) for s in lang.currency_symbols)
    before = re.compile(rf"(?:([{symbols}])|\b({lang.alternatives(lang.currencies)}))\s*$", re.IGNORECASE)
    after = re.compile(rf"\s*([{symbols}]|[^\W\d_]+)")
    return _Patterns(re.compile(rf"\b(?:{lang.alternatives(exact + lang.ambiguous)})\b", re.IGNORECASE), cardinal, month, relative, before, after, number,
                     re.compile(rf"\s*(?:%|(?:{percent})\b)", re.IGNORECASE), qualifier)


def is_period_word(token: str) -> bool:
    """A month name or a relative-period word (the period checks of `qualifiers_ok` decide whether it is allowed)."""
    return _patterns().month.fullmatch(token) is not None or _patterns().relative.fullmatch(token) is not None


def strip_period_phrases(text: str) -> str:
    """The text without its period phrases ("last month", "this week", "yesterday", "Q3", a month name, a weekday). The words of such
    a phrase are known words: `qualifiers_ok` decides whether the call applied that period, so an unapplied one is MSG-SEM-01 and
    never an "unknown word" (MSG-SEM-09)."""
    patterns = _patterns()
    return patterns.month.sub(" ", patterns.relative.sub(" ", text))


def period_phrase_spans(text: str) -> list[tuple[int, int]]:
    """Where the period phrases of `strip_period_phrases` stand in `text`, by position (the engine's rest rule consumes them; whether
    the call applied that period is `qualifiers_ok`'s decision)."""
    patterns = _patterns()
    return [match.span() for pattern in (patterns.relative, patterns.month) for match in pattern.finditer(text)]


def _number_setting(key: str) -> int:
    """`numbers.<key>` of the config (the app's own settings, the file `engine_setting` reads)."""
    return int(shared_proof_config(_G1_PATHS_CONFIG)["numbers"][key])


@dataclass(frozen=True)
class VerifierSettings:
    timeout_ms: int
    decimal_abs_tol: Decimal
    percent_abs_tol: Decimal
    display_decimals: int  # places shown for a number that is not whole (rounded half up)
    display_percent_decimals: int  # places shown for a percentage (rounded half up)
    significant_digits: int = field(default_factory=lambda: _number_setting("significant_digits"))
    extra_places: int = field(default_factory=lambda: _number_setting("extra_places"))

    @classmethod
    def from_config(cls, config: EngineConfig) -> "VerifierSettings":
        return cls(
            timeout_ms=config.get("verifier.timeout_ms"),
            decimal_abs_tol=Decimal(str(config.get("verifier.decimal_abs_tol"))),
            percent_abs_tol=Decimal(str(config.get("verifier.percent_abs_tol"))),
            display_decimals=int(config.get("verifier.display_decimals")),
            display_percent_decimals=int(config.get("verifier.display_percent_decimals")),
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
    latest_day: str | None = None  # set only when the engine selected a latest-data day
    places: int | None = None  # the decimals of the column, when its type states them
    listed: int | None = None  # the decimals of the list this claim is a line of (`as_list`)


@dataclass(frozen=True)
class Citation:
    source_id: str
    span: str
    sha256: str | None = None


@dataclass(frozen=True)
class VerificationResult:
    ok: bool
    message_id: str | None = None
    reason: str | None = None


def filters_hash(filters: Mapping[str, object]) -> str:
    payload = json.dumps(dict(filters), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def bind(rows: Sequence[Mapping[str, Any]], *, metric_id: str, unit: str, label_column: str | None = None, label: str = "",
         filters: Mapping[str, object] | None = None, period: tuple[str, str] | None = None, row_ids: tuple[object, ...] = (),
         certificate_id: str = "", latest_day: str | None = None) -> list[ClaimRecord]:
    """One claim per result row, straight from the query result. `label` names the measure when there is no label column."""
    # G5 SEAM: masking. label_column must be an allowed column: the shared G5 function decides, after the merge.
    digest = filters_hash(filters or {})
    return [
        ClaimRecord(
            claim_id=f"{metric_id}:{index}", metric_id=metric_id, raw_value=row[mg.VALUE_COLUMN], unit=unit,
            label=str(row[label_column]) if label_column else label, filters_hash=digest, period=period, row_ids=row_ids,
            plan_certificate_id=certificate_id, filters=tuple(sorted((k, str(v)) for k, v in (filters or {}).items())),
            latest_day=latest_day,
        )
        for index, row in enumerate(rows)
    ]


def _shown(claim: ClaimRecord, settings: VerifierSettings) -> str:
    """The value as code prints it: see `number_text`; a percentage with `verifier.display_percent_decimals`."""
    value = claim.raw_value
    if value is None:
        return ""
    if claim.unit in _PERCENT_UNITS:  # also a whole number: 1 is 100.00% (minor 5)
        return f"{number_text(exact_number(value) * _HUNDRED, settings, settings.display_percent_decimals, claim.listed)}%"
    return number_text(value, settings, claim.places, claim.listed)


def exact_number(value: object) -> Decimal:
    """The number behind a value; the binary remainder of a float (514.1800000000001) is cut off."""
    return Decimal(format(value, f".{_FLOAT_DIGITS}g") if isinstance(value, float) else str(value))


def _write(number: Decimal, places: int) -> str:
    with localcontext(rounding=ROUND_HALF_UP):
        return format(number if number else number.copy_abs(), f".{places}f")  # never "-0.00"


def list_places(values: Sequence[object], settings: VerifierSettings, places: int | None = None) -> int | None:
    """The decimals ONE figure, or ALL lines of one list, are written with; None: they are whole numbers, written as they are.
    At least `places` (the column), else `verifier.display_decimals`. A value below 1 that is not exact there gets as many as
    `numbers.significant_digits` needs. Values that differ get up to `numbers.extra_places` more, so that they look different."""
    numbers = [v for v in values if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool)]
    if all(isinstance(v, int) for v in numbers):
        return None
    exact = [number for v in numbers if (number := exact_number(v)).is_finite()]
    base = settings.display_decimals if places is None else places
    shown = max([base, *(settings.significant_digits - 1 - n.adjusted() for n in exact
                         if n and n.adjusted() < 0 and Decimal(_write(n, base)) != n)])
    different = set(exact)
    return min(range(shown, max(shown, base + settings.extra_places) + 1),
               key=lambda p: (-len({_write(n, p) for n in different}), p))


def share_block(parts: Sequence[Any], totals: Sequence[Any]) -> str:
    """THE rule whether parts may be said as shares (card and text): "" yes, else why not. `parts`: every part; a `total`
    beside it is its whole. A part above its whole means that something else in the whole is below zero."""
    if any(part < 0 for part in parts) or any(part > total > 0 for part, total in zip(parts, totals)):
        return "share_negative"
    return "share_no_total" if any(total <= 0 for total in totals) else ""


def number_text(value: object, settings: VerifierSettings, places: int | None = None, listed: int | None = None) -> str:
    """THE way a figure is written (card, lists, AI text). `places`: the column's decimals; `listed`: the decimals of the list the
    figure is a line of (`list_places`). The exact value is kept beside it, never changed."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return str(value)
    if listed is None:
        listed = list_places((value,), settings, places)
    number = exact_number(value)
    return str(value) if listed is None or not number.is_finite() else _write(number, listed)


def as_list(claims: Sequence[ClaimRecord], settings: VerifierSettings) -> list[ClaimRecord]:
    """The claims of one breakdown: every line is written with the same decimals."""
    if len(claims) < 2:
        return list(claims)
    percent = claims[0].unit in _PERCENT_UNITS
    values = [exact_number(c.raw_value) * _HUNDRED if percent else c.raw_value for c in claims if c.raw_value is not None]
    listed = list_places(values, settings, settings.display_percent_decimals if percent else claims[0].places)
    return [replace(claim, listed=listed) for claim in claims]


def grouped_thousands(number: str) -> str:
    """52786 -> 52,786 (whole part only; the decimals stay as they are): how the answer card writes an amount."""
    whole, dot, rest = number.partition(".")
    if "," in whole:
        return number
    return re.sub(r"(?<=\d)(?=(\d{3})+(?!\d))", ",", whole) + dot + rest


def _unit_word(unit: str) -> str:
    """The unit written after a value: a time unit or a counted thing from the language file; a percentage carries its sign and a
    score or a ratio carries none."""
    lang = language.load()
    if unit in _PERCENT_UNITS:
        return ""
    from autorag.engine import rates  # late: the rate module reads the measure modules, which read this one

    if unit == rates.POINTS:
        return f" {get_message('RATE-UNIT-POINTS')}"
    if unit in lang.time_units or unit.casefold().removesuffix("s") in lang.count_nouns:
        return f" {unit}"
    return ""


def render(claims: Sequence[ClaimRecord], settings: VerifierSettings) -> str:
    """One line per claim: the measure's name, the value and its unit."""
    return "\n".join(f"{c.label or c.metric_id}: {_shown(c, settings)}{_unit_word(c.unit)}" for c in claims)


def _close(number: Decimal, percent: bool, claim: ClaimRecord, settings: VerifierSettings) -> bool:
    value = claim.raw_value
    if value is None:
        return False
    expected = Decimal(str(value))
    if claim.unit in _PERCENT_UNITS:  # a percentage must be written as one: "0.84" alone is no unit (top PM blocker)
        return percent and abs(number / _HUNDRED - expected) <= settings.percent_abs_tol
    if percent:
        return False
    if isinstance(value, int):
        return number == expected
    return abs(number - expected) <= settings.decimal_abs_tol


def _matches(token: str, claim: ClaimRecord, settings: VerifierSettings) -> bool:
    text = token.lower().replace(",", "").strip()
    words = language.load().percent_words
    percent = text.endswith("%") or any(text.endswith(w) for w in words)
    for w in words:
        text = text.removesuffix(w)
    return _close(Decimal(text.removesuffix("%").strip()), percent, claim, settings)


def _cardinal(phrase: str) -> Decimal | None:
    """The exact value of one plain English cardinal ("twenty-one", "one hundred and five"), or None when the words do not form
    exactly one number (two numbers side by side, a misplaced joiner word, a scale word used twice)."""
    lang = language.load()
    ten = Decimal(lang.units.index(_TEN_WORD))  # the unit words are zero .. nineteen in order: a word's position is its value
    hundred, thousand = ten * ten, ten * ten * ten
    total = current = Decimal(0)
    last = ""  # "", unit, ten, hundred, thousand, joined
    for word in (w.casefold() for w in re.split(r"[\s-]+", phrase)):
        if word in lang.joiner_words:
            if last not in ("hundred", "thousand"):
                return None
            last = "joined"
        elif word in lang.units:
            value = Decimal(lang.units.index(word))
            if last in ("unit",) or (last == "ten" and not 0 < value < ten) or (value == 0 and last != ""):
                return None
            current, last = current + value, "unit"
        elif word in lang.tens:
            if last in ("unit", "ten"):
                return None
            current, last = current + (lang.tens.index(word) + 2) * ten, "ten"
        elif word == "hundred":
            if last == "" and current == 0:
                current = Decimal(1)
            elif last != "unit" or current >= ten:
                return None
            current, last = current * hundred, "hundred"
        else:
            if total != 0 or last == "joined" and current == 0:
                return None
            total, current, last = (current or Decimal(1)) * thousand, Decimal(0), "thousand"
    return None if last == "joined" else total + current


def _word_numbers_ok(text: str, claim: ClaimRecord, settings: VerifierSettings) -> bool | None:
    """None: no cardinal words. True: every one equals the claim and carries its unit. False: one does not, or is not exact."""
    found = False
    for match in _patterns().cardinal.finditer(text):
        value = _cardinal(match.group(0))
        if value is None:
            return False
        end = match.end()
        percent = _patterns().word_percent.match(text, end)
        if percent:
            end = percent.end()
        if not _close(value, percent is not None, claim, settings) or not _unit_ok(text, match.start(), end, claim.unit):
            return False
        found = True
    return True if found else None


def _spans(text: str, needle: str) -> list[tuple[int, int]]:
    return [m.span() for m in re.finditer(_label_pattern(needle), text, re.IGNORECASE)] if needle else []


def _is_day(text: str) -> bool:
    """An ISO day as written, or eight digits that form a real calendar day (YYYYMMDD in any century, not only 20xx)."""
    if "-" in text:
        return True
    try:
        _dt.datetime.strptime(text, "%Y%m%d")
    except ValueError:
        return False
    return True


def _days(text: str) -> list[str]:
    return [m.group(0) for m in _DATE.finditer(text) if _is_day(m.group(0))]


def _calendar_month(period: tuple[str, str]) -> str | None:
    """The month name when the half-open period is exactly one calendar month."""
    months = language.load().months
    start, end = (_dt.date.fromisoformat(d) for d in period)
    following = start.replace(year=start.year + start.month // len(months), month=start.month % len(months) + 1, day=1)
    return months[start.month - 1] if start.day == 1 and end == following else None


def _period_ok(text: str, period: tuple[str, str] | None, *, today: str | None = None,
               latest_day: str | None = None, scope_shown: bool = False) -> bool:
    days, months = _days(text), [m.casefold() for m in _patterns().month.findall(text)]
    lang = language.load()
    today_words = {word.casefold() for word in lang.today_words}
    today_spans: list[tuple[int, int]] = []
    latest_spans: list[tuple[int, int]] = []
    for span in language.phrase_spans(text, lang.latest_words):
        target = today_spans if text[span[0]:span[1]].casefold() in today_words else latest_spans
        target.append(span)
    if today_spans:
        if today is None or period is None:
            return False
        start, end = (_dt.date.fromisoformat(d) for d in period)
        target = _dt.date.fromisoformat(today)
        if start != target or end != target + _dt.timedelta(days=1):
            return False
    if latest_spans:
        if latest_day is None or period != (latest_day, (_dt.date.fromisoformat(latest_day) + _dt.timedelta(days=1)).isoformat()):
            return False
        if latest_day not in days and not scope_shown:
            return False
    relative_text = language.blank(text, [*latest_spans, *today_spans])
    if _patterns().relative.search(relative_text):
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
                  known_values: Collection[str] = (), names: Collection[str] = (), today: str | None = None,
                  latest_day: str | None = None, scope_shown: bool = False) -> bool:
    """True when every period and filter the text states is one the query applied. `names` are metric words, not filters.
    The applied values and the names are consumed by position first (fix4b): a member with digits or several words ("Team 2026")
    is one applied value, so neither its digits (a period) nor its first word ("for Team") is read as something else."""
    applied = {str(v).casefold() for _, v in filters}
    allowed = applied | {n.casefold() for n in names}
    fillers = set(language.load().filler_words)
    lowered = text.lower()
    # a value that stands only INSIDE a metric name ("answered within 20 sec", "missed share") is part of that name, no filter
    outside = language.blank(text, language.phrase_spans(text, list(names)))
    for value in map(str, known_values):
        if value.casefold() in allowed or not language.may_stand(value, text, lowered):
            continue
        for match in re.finditer(rf"(?<![\w-]){re.escape(value)}(?![\w-])", outside, re.IGNORECASE):
            if match.group(0).islower() and match.group(0).casefold() in fillers:
                lang = language.load()
                prefix = text[:match.start()]
                qualifier = lang.alternatives(lang.qualifier_words)
                articles = lang.alternatives(lang.article_words)
                if re.search(rf"(?<!\w)(?:{qualifier})\s+(?:(?:{articles})\s+)?$", prefix, re.IGNORECASE):
                    return False
                continue
            return False
    pairs = {(k.casefold(), str(v).casefold()) for k, v in filters}
    if any((k.casefold(), v.casefold()) not in pairs for k, v in _ASSIGNED.findall(text)):
        return False
    bare = language.blank(text, language.phrase_spans(text, [*(str(v) for _, v in filters), *names]))
    if not _period_ok(bare, period, today=today, latest_day=latest_day, scope_shown=scope_shown):
        return False
    return all(
        token.casefold() in allowed or is_period_word(token) for token in _patterns().qualifier.findall(bare)
    )


def _unit_ok(text: str, start: int, end: int, unit: str) -> bool:
    """The unit written beside a number must be the claim's unit."""
    unit = unit.casefold()
    lang, patterns = language.load(), _patterns()
    time_units, currencies = lang.time_unit_of, lang.currency_of
    before = patterns.before.search(text[:start])
    words = [before.group(1) or before.group(2)] if before else []
    after = patterns.after.match(text, end)
    if after:
        words.append(after.group(1))
    folded = [w.casefold() for w in words]
    for word in folded:
        noun = word.removesuffix("s")
        if word in lang.magnitude_words:
            return False
        if word in time_units and unit not in (time_units[word], word):
            return False
        if word in currencies and unit not in (currencies[word], "currency"):
            return False
        if noun in lang.count_nouns and unit not in _ANY_COUNT and unit.removesuffix("s") != noun:
            return False
    # a time value must carry its own unit: "82" alone could be minutes or hours (wrong-number risk, top PM blocker)
    canonical = time_units.get(unit, unit)
    return canonical not in lang.time_units or any(time_units.get(word) == canonical for word in folded)


def _sentences(text: str, labels: Sequence[str]) -> list[str]:
    """The sentences of a draft. A full stop inside a claim's own label ("St. Martin") does not end a sentence."""
    inside = [span for label in labels for span in _spans(text, label)]
    out, start = [], 0
    for cut in _SENTENCE.finditer(text):
        if any(first < cut.start() and cut.end() < last for first, last in inside):
            continue
        out.append(text[start:cut.start()])
        start = cut.end()
    return [*out, text[start:]]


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


def _filter_stated(piece: str, claim: ClaimRecord, scope_shown: bool) -> bool:
    """Audit 52: a number with a filter is never worded as the whole ("overall", "company-wide"), and its filter value stands in the
    sentence unless the scope line that names it is shown with the answer (`scope_shown`)."""
    if not claim.filters:
        return True
    if language.phrase_spans(piece, language.load().all_scope_words):
        return False
    return scope_shown or all(_word_in(str(value), piece) for _, value in claim.filters)


def _assertions_ok(text: str, claims: Sequence[ClaimRecord], settings: VerifierSettings, known_values: Collection[str],
                   scope_shown: bool = False, today: str | None = None) -> bool:
    labels = [c.label or c.metric_id for c in claims]
    if len(claims) > 1 and len({label.casefold() for label in labels}) != len(labels):
        return False
    seen = False
    for sentence in _sentences(text, labels):
        for piece, claim in _pieces(sentence, claims):
            if claim is not None and (scope_shown or not claim.filters) and piece.strip() == render([claim], settings).strip():
                seen = True  # exactly the line the code writes for this claim: a label or number that is also a data value
                continue  # ("enrollment k 12", a count of 17 beside a code 17) states no filter and no period
            bare = piece
            for label in sorted(labels, key=len, reverse=True):
                bare = re.sub(_label_pattern(label), " ", bare, flags=re.IGNORECASE)
            if claim is None:
                if _patterns().number.search(bare) or _patterns().number_words.search(bare):
                    return False
                continue
            if not qualifiers_ok(bare, period=claim.period, filters=claim.filters, known_values=known_values, names=labels,
                                 today=today, latest_day=claim.latest_day, scope_shown=scope_shown):
                return False
            if not _filter_stated(bare, claim, scope_shown):
                return False
            bare = _DATE.sub(lambda m: " " if _is_day(m.group(0)) else m.group(0), bare)
            for _, value in claim.filters:
                bare = re.sub(rf"(?<![\w-]){re.escape(value)}(?![\w-])", " ", bare, flags=re.IGNORECASE)
            spelled = _word_numbers_ok(bare, claim, settings)
            if spelled is False:
                return False
            seen = seen or spelled is True
            # every other number word (half, dozen, hundreds, none, single ...) has no single exact value: refused
            if _patterns().number_words.search(_patterns().cardinal.sub(" ", bare)):
                return False
            for match in _patterns().number.finditer(bare):
                if not _matches(match.group(0), claim, settings) or not _unit_ok(bare, match.start(), match.end(), claim.unit):
                    return False
                seen = True
    # a claimed value that is nowhere in the draft was asserted some other way: refuse
    return seen or all(c.raw_value is None for c in claims)


def verify(draft: str, claims: Sequence[ClaimRecord], *, settings: VerifierSettings, sensitive: SensitivePolicy,
           citations: Sequence[Citation] = (), sources: Mapping[str, str] | None = None, restricted_values: Collection[str] = (),
           known_values: Collection[str] = (), clock: Callable[[], float] = time.monotonic, scope_shown: bool = False,
           today: str | None = None) -> VerificationResult:
    """`sources` are the retrieved, permitted passages by id. `scope_shown`: the answer is shown with the scope line that names its
    filters and period (MSG-SEM-11), so a filtered number need not repeat its filter value in the sentence."""
    started = clock()
    result = _check(normalize_digits(draft), claims, settings, sensitive, citations, sources or {}, restricted_values, known_values,
                    scope_shown, today)
    if (clock() - started) * 1000.0 > settings.timeout_ms:
        return VerificationResult(False, MSG_TIMEOUT, "timeout")
    return result


def _check(draft: str, claims: Sequence[ClaimRecord], settings: VerifierSettings, sensitive: SensitivePolicy,
           citations: Sequence[Citation], sources: Mapping[str, str], restricted_values: Collection[str],
           known_values: Collection[str], scope_shown: bool = False, today: str | None = None) -> VerificationResult:
    def no(reason: str) -> VerificationResult:
        return VerificationResult(False, MSG_REFUSED, reason)

    if km.find_restricted(draft, restricted_values):  # the same finder that redacts every answer surface (policy_gate.redact_names)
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
    token = sensitive.mask_token  # the settings' mask is brackets too, but no citation; only this exact text is exempt
    unmasked = (lambda text: text.replace(token, " ")) if token else (lambda text: text)
    if any(marker not in cited for marker in _MARKER.findall(unmasked(draft))):
        return no("citation_id")
    rest = _MARKER.sub(" ", unmasked(rest))
    if any(ch.isnumeric() and not ch.isdecimal() for ch in rest):  # fractions, superscripts, Roman numeral signs
        return no("number_in_words")
    # contact-shaped text outside verified quotes is never released, and a quote must already be masked
    bare = draft
    for claim in claims:
        shown = _shown(claim, settings)
        bare = bare.replace(shown, " ") if shown else bare
    if sensitive.mask_text(bare) != bare:
        return no("sensitive_value")
    if claims:
        return VerificationResult(True) if _assertions_ok(rest, claims, settings, known_values, scope_shown, today) else no("claim_mismatch")
    return no("ungrounded_number") if _patterns().number.search(rest) or _patterns().number_words.search(rest) else VerificationResult(True)
