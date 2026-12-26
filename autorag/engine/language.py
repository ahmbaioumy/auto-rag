"""The one English language file (kit `config/language.en.yaml`) and its single loader.

Every English word list the answer path needs (latest and breakdown words, filler and document words, number and magnitude words,
months and relative periods, units, currencies, count nouns, the language-check word lists) lives in that versioned file and is
read only here. Admins add their own terms through the pack glossary, not here. The file is read once per process; the engine
loads it when it is built, so a missing or malformed file is a clear start error (catalogue messages MSG-CFG-14 / MSG-CFG-15 /
MSG-CFG-03) and never an empty list.
"""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Collection, Iterable, Mapping, Sequence

from autorag.engine.config import ConfigError, ConfigService, get_engine_setting, get_message

LANGUAGE_FILE = "language.en.yaml"
_VERSION_KEY = "version"
_LISTS = ("latest_words", "grouping_words", "grouping_exceptions", "filler_words", "filler_signs", "document_words", "magnitude_words", "months",
          "months_capitalised_only", "month_abbreviations", "day_ordinal_suffixes", "weekdays", "relative_words", "relative_prefixes", "relative_units",
          "count_nouns", "qualifier_words", "article_words", "percent_words", "joiner_words", "assignment_words", "describing_words", "english_words", "foreign_words", "foreign_marks",
          "measure_reference_words", "definition_words", "all_scope_words", "alternative_words", "why_question_words", "running_total_words")
_MAPS = ("time_units", "currencies", "range_words", "meaning_question_words", "quarter_words")
_NUMBER_LISTS = ("units", "tens", "scales", "ambiguous")
_REFUSAL = "refusal_words"
_NUMBER_WORDS = "number_words"
_MONTHS = "months"
_TEN = "ten"  # the answer verifier reads the number base from this word's position
_MARKUP = "<>&\""  # never shown in a plain-text message: markup characters are dropped (no &lt; in the text, nothing for a page to run)
_TOKEN = re.compile(r"[^\W_]+(?:[-'\u2019][^\W_]+)*")
_POSSESSIVE = "'s"
Span = tuple[int, int]


@dataclass(frozen=True)
class Language:
    version: int
    latest_words: tuple[str, ...]
    grouping_words: tuple[str, ...]
    grouping_exceptions: tuple[str, ...]
    filler_words: tuple[str, ...]
    filler_signs: tuple[str, ...]  # punctuation that carries no meaning ("?", ","); every other sign left in a question is refused
    document_words: tuple[str, ...]
    magnitude_words: tuple[str, ...]
    months: tuple[str, ...]  # january .. december: the position is the month number
    months_capitalised_only: tuple[str, ...]  # month words that are also ordinary words ("may")
    month_abbreviations: tuple[str, ...]
    day_ordinal_suffixes: tuple[str, ...]
    quarter_words: Mapping[str, tuple[str, ...]]
    weekdays: tuple[str, ...]
    relative_words: tuple[str, ...]
    relative_prefixes: tuple[str, ...]
    relative_units: tuple[str, ...]
    count_nouns: tuple[str, ...]
    qualifier_words: tuple[str, ...]  # words that introduce a stated filter value ("for Tier1")
    article_words: tuple[str, ...]
    percent_words: tuple[str, ...]
    assignment_words: tuple[str, ...]  # "concurrency TO 3"
    describing_words: tuple[str, ...]  # "definition OF / FOR the AHT"
    joiner_words: tuple[str, ...]  # joins the parts of a spelled number ("one hundred AND five")
    english_words: tuple[str, ...]
    foreign_words: tuple[str, ...]
    foreign_marks: tuple[str, ...]
    time_units: Mapping[str, tuple[str, ...]]  # canonical unit -> spellings
    currencies: Mapping[str, tuple[str, ...]]  # currency code -> spellings and symbols
    range_words: Mapping[str, tuple[str, ...]]  # opening word -> its closing words ("between" -> "and"): the only two-date forms
    meaning_question_words: Mapping[str, tuple[str, ...]]  # meaning question opener -> closer
    measure_reference_words: tuple[str, ...]
    definition_words: tuple[str, ...]
    all_scope_words: tuple[str, ...]  # "overall", "company-wide": refused beside a number that carries a filter (audit 52)
    running_total_words: tuple[str, ...]  # words that ask for everything until now; never answered with the newest day alone
    alternative_words: tuple[str, ...]  # "or": refused in a number question, no either-of join is built
    why_question_words: tuple[str, ...]
    units: tuple[str, ...]  # zero .. nineteen, in order: the position is the value
    tens: tuple[str, ...]  # twenty .. ninety, in order: (position + 2) * 10
    scales: tuple[str, ...]  # hundred, thousand
    ambiguous: tuple[str, ...]  # number words with no single exact value (half, dozen, none ...)
    max_shown: int
    max_length: int
    cut_mark: str

    @property
    def time_unit_of(self) -> dict[str, str]:
        return {spelling: unit for unit, spellings in self.time_units.items() for spelling in spellings}

    @property
    def currency_of(self) -> dict[str, str]:
        return {spelling: code for code, spellings in self.currencies.items() for spelling in spellings}

    @property
    def currency_symbols(self) -> tuple[str, ...]:
        return tuple(s for s in self.currency_of if not any(ch.isalpha() for ch in s))

    def alternatives(self, words: Iterable[str]) -> str:
        return "|".join(re.escape(w) for w in sorted(set(words), key=lambda w: (-len(w), w))) or r"(?!)"

    @property
    def today_words(self) -> tuple[str, ...]:
        relative = {word.casefold() for word in self.relative_words}
        return tuple(word for word in self.latest_words if word.casefold() in relative)

    @property
    def latest_only_words(self) -> tuple[str, ...]:
        today = {word.casefold() for word in self.today_words}
        return tuple(word for word in self.latest_words if word.casefold() not in today)

    def asks_for_latest(self, question: str) -> bool:
        verb = get_engine_setting("answer", "latest_word_is_a_verb")  # "customers live in Boston": a place, not the newest day
        question = re.sub(rf"(?<!\w)(?:{self.alternatives(verb['words'])})(?=\s+(?:{self.alternatives(verb['followed_by'])})(?!\w))",
                          " ", question, flags=re.IGNORECASE)
        return re.search(rf"(?<!\w)(?:{self.alternatives(self.latest_only_words)})(?!\w)", question, re.IGNORECASE) is not None

    def asks_for_today(self, question: str) -> bool:
        return re.search(rf"(?<!\w)(?:{self.alternatives(self.today_words)})(?!\w)", question, re.IGNORECASE) is not None

    def asks_for_running_total(self, question: str) -> bool:
        """"so far", "up to date": everything until now, which the value of the newest day is not."""
        return re.search(rf"(?<!\w)(?:{self.alternatives(self.running_total_words)})(?!\w)", question, re.IGNORECASE) is not None

    def has_all_scope(self, question: str) -> bool:
        return re.search(rf"(?<!\w)(?:{self.alternatives(self.all_scope_words)})(?!\w)", question, re.IGNORECASE) is not None

    def asks_for_breakdown(self, question: str, dimension_words: Iterable[str] = ()) -> bool:
        """A grouping word followed by a word that is not one of its exceptions ("per cent" is a percentage, not a breakdown).
        The counted-thing exception ("per answered contact") never applies when the word after the grouping word is a dimension (its
        id, label or synonym exactly as configured): "by team contacts" and "per queue call" are breakdowns. No word form is made
        up here (M5): a plural the pack does not list ("per answered contacts") is not a counted thing, so it is a breakdown (fail closed)."""
        dimension = rf"(?:{self.alternatives(w.strip() for w in dimension_words if w.strip())})(?!\w)"
        keep = self.alternatives(self.grouping_exceptions)
        pattern = rf"(?<!\w)(?:{self.alternatives(self.grouping_words)})\s+(?!(?:{keep})(?!\w))(\w+)(?:\s+(\w+))?"
        for match in re.finditer(pattern, question, re.IGNORECASE):
            first, second = (g.casefold() if g else "" for g in match.groups())
            if re.match(dimension, question[match.start(1):], re.IGNORECASE):
                return True
            if second in self.count_nouns and first not in self.count_nouns:
                continue  # "per answered contact" divides by a counted thing; "by agent" and "per queue" still group
            return True
        return False

    def show_words(self, words: Sequence[str], mask: Callable[[str], str]) -> str:
        """Unknown words for a refusal text: at most `max_shown`, each masked like any question text, printable, cut to
        `max_length`, with markup characters dropped. More words than shown end with the cut mark."""
        shown = []
        for word in words[: self.max_shown]:
            clean = mask("".join(ch for ch in word if ch.isprintable() and ch not in _MARKUP))
            cut = clean[: self.max_length] + (self.cut_mark if len(clean) > self.max_length else "")
            shown.append(cut)
        return ", ".join(shown) + (self.cut_mark if len(words) > self.max_shown else "")


def _fail(key: str) -> ConfigError:
    return ConfigError(get_message("MSG-CFG-03", config_key=f"{LANGUAGE_FILE}:{key}", detail=key))


def _words(raw: Any, key: str) -> tuple[str, ...]:
    if not isinstance(raw, list) or not raw or not all(isinstance(w, str) and w.strip() for w in raw):
        raise _fail(key)
    return tuple(w.strip().casefold() for w in raw)


def _mapping(raw: Any, key: str) -> dict[str, tuple[str, ...]]:
    if not isinstance(raw, dict) or not raw or not all(isinstance(k, str) and k for k in raw):
        raise _fail(key)
    return {k: _words(v, f"{key}.{k}") for k, v in raw.items()}


def _whole(raw: Any, key: str) -> int:
    if not isinstance(raw, int) or isinstance(raw, bool) or raw < 1:
        raise _fail(key)
    return raw


def parse(raw: Any) -> Language:
    """Validate and build; used by `load` and by tests."""
    if not isinstance(raw, dict) or not isinstance(raw.get(_VERSION_KEY), int) or isinstance(raw.get(_VERSION_KEY), bool):
        raise _fail(_VERSION_KEY)
    numbers, refusal = raw.get(_NUMBER_WORDS), raw.get(_REFUSAL)
    if not isinstance(numbers, dict):
        raise _fail(_NUMBER_WORDS)
    if not isinstance(refusal, dict) or not isinstance(refusal.get("cut_mark"), str) or not refusal["cut_mark"]:
        raise _fail(_REFUSAL)
    lists = {key: _words(raw.get(key), key) for key in _LISTS}
    maps = {key: _mapping(raw.get(key), key) for key in _MAPS}
    spelled = {key: _words(numbers.get(key), f"{_NUMBER_WORDS}.{key}") for key in _NUMBER_LISTS}
    units, tens, scales = spelled["units"], spelled["tens"], spelled["scales"]
    # the value of a unit or ten word is its position, so the order is checked at both ends
    if len(units) != get_engine_setting("language_file", "unit_word_count") or len(tens) != get_engine_setting("language_file", "tens_word_count") \
            or units[0] != "zero" or units[-1] != "nineteen" or tens[0] != "twenty" or tens[-1] != "ninety" or scales != ("hundred", "thousand") \
            or _TEN not in units:
        raise _fail(_NUMBER_WORDS)
    months = lists[_MONTHS]
    if months[0] != "january" or months[-1] != "december" or not set(lists["months_capitalised_only"]) <= set(months):
        raise _fail(_MONTHS)
    return Language(
        version=raw[_VERSION_KEY], **lists, **maps, **spelled, max_shown=_whole(refusal.get("max_shown"), f"{_REFUSAL}.max_shown"),
        max_length=_whole(refusal.get("max_length"), f"{_REFUSAL}.max_length"), cut_mark=refusal["cut_mark"],
    )


@functools.lru_cache(maxsize=None)
def load(path: str | None = None) -> Language:
    """The language file next to the kit strings file (or an explicit path)."""
    service = ConfigService()
    target = Path(path) if path else service.strings_path.with_name(LANGUAGE_FILE)
    return parse(service._read_yaml_dict(target, "language"))


def may_stand(phrase: str, text: str, lowered: str) -> bool:
    """False only when `phrase` can certainly not be found in `text` in any letter case (`lowered` = text.lower()), so that no
    pattern is built for it: with thousands of member values the patterns alone took minutes. Decided for plain ASCII only."""
    return not (phrase.isascii() and text.isascii()) or phrase.lower() in lowered


_LOOP_LISTS = ("loop_increase_words", "loop_decrease_words", "loop_highest_words", "loop_lowest_words", "loop_cause_question_words",
               "loop_cause_claim_words")


@dataclass(frozen=True)
class LoopWords:
    """The claim words of the model-led loop (LOOP-SPEC 3, 6), read from the same language file. Kept apart from `Language` so the
    older answer path and its tests do not change; a missing list is the same clear start error (MSG-CFG-03)."""
    increase: tuple[str, ...]
    decrease: tuple[str, ...]
    highest: tuple[str, ...]
    lowest: tuple[str, ...]
    cause_question: tuple[str, ...]
    cause_claim: tuple[str, ...]


def parse_loop_words(raw: Any) -> LoopWords:
    if not isinstance(raw, dict):
        raise _fail(_LOOP_LISTS[0])
    return LoopWords(*(_words(raw.get(key), key) for key in _LOOP_LISTS))


@functools.lru_cache(maxsize=None)
def loop_words(path: str | None = None) -> LoopWords:
    service = ConfigService()
    target = Path(path) if path else service.strings_path.with_name(LANGUAGE_FILE)
    return parse_loop_words(service._read_yaml_dict(target, "language"))


def phrase_spans(text: str, phrases: Collection[str], taken: Sequence[Span] = ()) -> list[Span]:
    """Where the known phrases stand in `text`, by position: longest phrase first, whole words, any letter case, each occurrence once
    and never inside a span already taken (`taken`, or a longer phrase). Nothing is erased by text: two occurrences are two spans."""
    found: list[Span] = []
    busy = list(taken)
    lowered = text.lower()
    for phrase in sorted({p.strip() for p in phrases if p and p.strip() and may_stand(p.strip(), text, lowered)},
                         key=lambda p: (-len(p), p)):
        for match in re.finditer(rf"(?<![\w-]){re.escape(phrase)}(?![\w-])", text, re.IGNORECASE):
            start, end = match.span()
            if any(start < b and a < end for a, b in busy):
                continue
            busy.append((start, end))
            found.append((start, end))
    return found


def blank(text: str, spans: Iterable[Span]) -> str:
    """`text` with every span replaced by spaces of the same length: the positions of everything else never move."""
    chars = list(text)
    for start, end in spans:
        chars[start:end] = " " * (end - start)
    return "".join(chars)


def mask_phrases(text: str, phrases: Collection[str]) -> str:
    """The text with every known phrase (longest first, whole words, any letter case) replaced by spaces, position by position."""
    return blank(text, phrase_spans(text, phrases))


@dataclass(frozen=True)
class Leftovers:
    """What is left of a question after every part the engine recognised was consumed by position (`rest_of`)."""

    numbers: tuple[str, ...] = ()  # a token with no letter: a number, a date part, a time, a percentage value
    words: tuple[str, ...] = ()  # a word that is no known word (first spelling of each, in question order)
    signs: tuple[str, ...] = ()  # any other character that is no filler sign ("%", "/", ":", "-", an invisible character)
    two: bool = False  # two questions in one (a reading by meaning only): ask for one at a time

    def __bool__(self) -> bool:
        return bool(self.numbers or self.words or self.signs or self.two)


def rest_of(text: str, *, words: Collection[str], signs: Collection[str], explained: Callable[[str], bool] = lambda token: False) -> Leftovers:
    """THE rest rule (one function for every class: number words, percentages, ranges, times, plural forms, Unicode variants). `text`
    is the question with every recognised part already blanked (`blank`); every token and sign still in it must be a known word
    (`words`, letter case never matters, a possessive 's is allowed) or a filler sign (`signs`), or be accepted by `explained`.
    Everything else is returned: the caller refuses, never answers around it."""
    known = {w.casefold() for w in words}
    allowed = set(signs)
    numbers: list[str] = []
    left: list[str] = []
    rest = list(text)
    for match in _TOKEN.finditer(text):
        token = match.group(0)
        rest[match.start():match.end()] = " " * (match.end() - match.start())
        if not any(ch.isalpha() for ch in token):
            numbers.append(token)
            continue
        folded = token.casefold().replace("\u2019", "'").removesuffix(_POSSESSIVE)
        if folded in known or token.casefold() in known or explained(token):
            continue
        if token not in left:
            left.append(token)
    marks = [ch for ch in rest if not ch.isspace() and ch not in allowed]
    return Leftovers(tuple(numbers), tuple(left), tuple(dict.fromkeys(marks)))


def _two_questions(text: str) -> bool:
    """A second question opening after a sentence mark or "and ..." in a text that already held one."""
    openings, joiners = (load().alternatives(get_engine_setting("answer", key))
                         for key in ("second_question_openings", "second_question_joiners"))
    opening = rf"(?<![\w-])(?:{openings})(?![\w-])"
    second = rf"(?:[?;.!]|(?<![\w-])(?:{joiners})(?![\w-]))\s*(?:(?:{joiners})(?![\w-])\s*)*{opening}"
    first = re.search(opening, text, re.IGNORECASE)
    return first is not None and re.compile(second, re.IGNORECASE).search(text, first.end()) is not None


def unused_words(question: str, *, used: Sequence[Span] = (), names: Collection[str] = (), also: Collection[str] = (),
                 documents: bool = False, meant: Collection[str] | None = None, as_typed: str = "") -> Leftovers:
    """THE word rule: every word of a question is (1) used in the calculation (`used` positions, `names`), (2) harmless (the
    language file's function words and politeness, the words for "newest" and "everything") or (3) left over. A left over word is
    named back to the user and then NO number is given, neither directly nor behind a confirmation. Words about documents are
    harmless only where a text is asked for too (`documents`). `also`: words the caller's own refusal or general question
    already answers. Both the direct answer and the question back call this; so must any other way to a number.

    A way that reads a question BY MEANING gives `meant` (the words it understood by similarity, may be empty); `used` and
    `names` then hold only what stands in the question letter for letter. A condition word (`answer.condition_words`) is
    never explained by `meant`, `also` or the filler words, and two questions in one set `two`. `as_typed`: the question
    before a spelling correction; its condition words and a second question in it still count."""
    lang = load()
    spans = list(used)
    spans += phrase_spans(question, names, spans)
    spans += phrase_spans(question, [w for w in lang.latest_words if " " in w], spans)  # "most recent", "so far"
    harmless = (*lang.filler_words, *lang.latest_words, *lang.all_scope_words, *also,
                *(lang.document_words if documents else ()))
    if meant is None:
        return rest_of(blank(question, spans), words=harmless, signs=lang.filler_signs)
    conditions = tuple(w.casefold() for w in get_engine_setting("answer", "condition_words"))

    def held(text: str, taken: Sequence[Span]) -> list[str]:
        return [text[a:b] for a, b in sorted(phrase_spans(text, conditions, taken))]

    literal = blank(question, spans)
    missing = held(question, spans)
    if as_typed:
        named = {question[a:b].casefold() for a, b in spans}
        missing += [w for w in held(as_typed, phrase_spans(as_typed, names))
                    if not any(phrase_spans(text, [w]) for text in named)]
    similar = [w for w in meant if w.strip().casefold() not in conditions]
    rest = rest_of(blank(literal, phrase_spans(literal, similar)), words=harmless, signs=lang.filler_signs)
    words = {w.casefold(): w for w in (*missing, *rest.words)}
    return Leftovers(rest.numbers, tuple(words.values()), rest.signs,
                     two=any(_two_questions(text) for text in (literal, as_typed) if text))


def unexplained_words(question: str, *, phrases: Collection[str], words: Collection[str],
                      explained: Callable[[str], bool] = lambda token: False) -> list[str]:
    """Words of the question that nothing accounts for. Known phrases (metric names, glossary terms and their synonyms, listed
    filter values, dimension names) are removed first; then each remaining word must be a known filler/cue word or be accepted by
    `explained`. Digit-only tokens (numbers, dates) and signs are not returned here (`rest_of` reports them). Letter case never
    matters."""
    return list(rest_of(mask_phrases(question, phrases), words=words, signs=(), explained=explained).words)
