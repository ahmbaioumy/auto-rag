"""Guarded wording for calculated answers.

The local model writes free sentences around prepared facts. A sentence is released only when every part of it is read by
one of the closed clause rules (strings `AI-RESULT-RULE-*`) and each rule's claim holds in the calculated rows: the number,
the name, the date and the direction word. A word no rule knows (a cause, a forecast, an estimate, a negation) drops the whole
text, and the plain answer stands.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import time
from dataclasses import dataclass
from decimal import Decimal
from functools import cache
from typing import Any, Mapping, Sequence

from autorag.engine import language, loop_string_values
from autorag.engine import answer_verifier as av
from autorag.engine.egress_guard import EgressBlockedError

_RULE_PREFIX = "AI-RESULT-RULE-"
_DATE_LABEL = re.compile(r"(\d{4})(?:-(\d{2})(?:-(\d{2})(?:[ T]00:00(?::00)?)?)?)?")
_TEMPLATE_TOKEN = re.compile(r"\(\?P<\w+>|\(\?:|\{[\w!]+\}|'s|[a-z]+|[,:]|[()|?*]|\s+")
_TOKEN = re.compile(r"§[A-Z]\d+|'s|[A-Za-z]+|\S")
_NUMBER = r"(?<![\w.,])-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:\s?%|\s+(?:percent|per cent)\b)?(?!\w)"
_SCOPE_WIDE = re.compile(r"(?:^| )(?:overall|in total) ")
_TOTAL = re.compile(r"(?:^| )total(?:s|ed|led)? ")

# (the one row the last clause spoke of, (row, "high"/"low" of a ranking, "list-high"/"list-low" after "followed by", or "up"/"down"), its subject)
_State = tuple[int | None, tuple[int, str] | None, int | None]


@dataclass(frozen=True)
class ResultInput:
    rows: tuple[Mapping[str, Any], ...]  # label, value (as shown), raw_value, unit, metric; additive and summable (bool)
    period: str = ""
    source: str = ""
    verifier_settings: av.VerifierSettings | None = None
    periods: tuple[str, ...] = ()  # other true ways to name the period
    measures: tuple[str, ...] = ()
    filters: tuple[str, ...] = ()  # the member values the query applied
    groups: tuple[str, ...] = ()  # the names of what the rows are grouped by
    row_limited: bool = False  # the rights limit the rows: no share, no "overall"
    cut: bool = False  # not every group is shown: no rank, no share
    partial: bool = False  # a period is not complete: no rise or fall


@dataclass(frozen=True)
class WordingSettings:
    enabled: bool
    timeout_ms: int
    max_sentences: int
    retry_limit: int
    fact_rows: int = 8


@dataclass(frozen=True)
class WordingResult:
    text: str
    label_id: str = "UI-WORDED-RESULT-LABEL"


@dataclass(frozen=True)
class _Row:
    label: str
    shown: str
    number: Decimal
    raw: Decimal
    percent: bool
    metric: str
    unit: str
    additive: bool
    summable: bool
    day: tuple[int, int, int] | None
    grain: int


def _date_key(label: str) -> tuple[tuple[int, int, int] | None, int]:
    match = _DATE_LABEL.fullmatch(label.strip())
    if match is None or not 1900 <= int(match.group(1)) <= 2200:
        return None, 0
    year, month, day = (int(part) if part else 0 for part in match.groups())
    try:
        dt.date(year, month or 1, day or 1)
    except ValueError:
        return None, 0
    return (year, month, day), sum(part is not None for part in match.groups())


def _date_names(label: str) -> tuple[str, ...]:
    key, grain = _date_key(label)
    if key is None or grain == 1:
        return ()
    year, month, day = key
    name = language.load().months[month - 1].capitalize()
    if grain == 2:
        return (f"{name} {year}",)
    return (f"{day} {name} {year}", f"{name} {day}, {year}", f"{year}-{month:02d}-{day:02d}")


def _decimal(shown: str) -> Decimal:
    return Decimal(shown.replace(",", "").replace("%", "").strip())


def _rows(item: ResultInput) -> tuple[_Row, ...]:
    out = []
    for row in item.rows:
        label, shown, unit = str(row["label"]), str(row["value"]), str(row.get("unit", ""))
        day, grain = _date_key(label)
        raw = row.get("raw_value")
        out.append(_Row(label, shown, _decimal(shown), Decimal(str(_decimal(shown) if raw is None else raw)),
                        unit in av._PERCENT_UNITS, str(row.get("metric", "")), unit, bool(row.get("additive")),
                        bool(row.get("summable", row.get("additive"))), day, grain))
    return tuple(out)


def _comparable(rows: Sequence[_Row]) -> bool:
    return (len(rows) >= 2 and len({(r.metric, r.unit) for r in rows}) == 1
            and len({r.label.casefold() for r in rows}) == len(rows))


def _timed(rows: Sequence[_Row]) -> bool:
    return (_comparable(rows) and all(r.day is not None for r in rows) and len({r.grain for r in rows}) == 1
            and len({r.day for r in rows}) == len(rows))


def _shown_amount(value: Decimal, unit: str, settings: av.VerifierSettings) -> str:
    if unit not in av._PERCENT_UNITS and value == value.to_integral_value():
        return str(int(value))  # a difference of whole numbers reads as a whole number
    return av._shown(av.ClaimRecord("wording", "wording", value, unit), settings)


def _share(rows: Sequence[_Row], index: int) -> Decimal | None:
    if not _comparable(rows) or not all(r.additive and not r.percent and r.raw >= 0 and r.day is None for r in rows):
        return None
    total = sum((r.raw for r in rows), Decimal())
    return rows[index].raw / total if total > 0 else None


def prepare_facts(item: ResultInput, fact_rows: int = 8) -> tuple[tuple[str, str], ...]:
    """Named fact sentences for the model. Data strings are quoted and never instructions."""
    strings = loop_string_values.load()
    rows, settings = _rows(item), item.verifier_settings
    facts: list[tuple[str, str]] = []
    names = [r.label for r in rows]  # data only: the facts reach the model as JSON values
    units = [av._unit_word(r.unit) for r in rows]
    ranked = sorted(range(len(rows)), key=lambda i: rows[i].raw, reverse=True)
    told = ranked if len(ranked) <= fact_rows else ranked[:fact_rows - 1] + ranked[-1:]
    for i in told:
        key = "AI-RESULT-FACT-ROW-PERCENT" if rows[i].percent else "AI-RESULT-FACT-ROW"
        facts.append((f"row_{i}", strings[key].format(label=names[i], value=rows[i].shown, unit=units[i])))
    if _comparable(rows):
        suffix = "-PERCENT" if rows[0].percent else ""
        unit = "" if rows[0].percent else units[0]
        if not item.cut:
            for name, i, rank in (("rank_high", ranked[0], "HIGHEST"), ("rank_low", ranked[-1], "LOWEST")):
                if sum(r.raw == rows[i].raw for r in rows) == 1:
                    facts.append((f"{name}_{i}", strings["AI-RESULT-FACT-RANK" + suffix].format(
                        label=names[i], rank=strings["AI-RESULT-RANK-" + rank], value=rows[i].shown, unit=unit)))

        def difference(a: int, b: int) -> str:
            return _shown_amount(abs(rows[a].raw - rows[b].raw), rows[a].unit, settings).replace("%", "")

        timed = _timed(rows) and not item.partial
        order = sorted(range(len(rows)), key=lambda i: rows[i].day) if timed else told
        pairs = list(zip(order, order[1:]))[:fact_rows]
        if len(order) > 2:
            pairs.append((order[0], order[-1]))
        for a, b in pairs:
            if rows[a].raw == rows[b].raw:
                continue
            if timed:
                way = strings["AI-RESULT-DIRECTION-UP" if rows[b].raw > rows[a].raw else "AI-RESULT-DIRECTION-DOWN"]
                facts.append((f"change_{a}_{b}", strings["AI-RESULT-FACT-CHANGE" + suffix].format(
                    first=rows[a].label, last=rows[b].label, direction=way, difference=difference(a, b), unit=unit)))
            else:
                high, low = (a, b) if rows[a].raw > rows[b].raw else (b, a)
                facts.append((f"difference_{high}_{low}", strings["AI-RESULT-FACT-COMPARISON" + suffix].format(
                    higher=names[high], direction=strings["AI-RESULT-DIRECTION-MORE"], lower=names[low],
                    difference=difference(a, b), unit=unit)))
        if not item.cut and not item.row_limited:
            for i in told:
                share = _share(rows, i)
                if share is not None:
                    facts.append((f"share_{i}", strings["AI-RESULT-FACT-SHARE"].format(
                        label=names[i], share=_shown_amount(share, "percent", settings))))
    return tuple(facts)


def _compile(template: str) -> str:
    atoms = {
        "{L}": r"(?:(?:the )?(?:§G0 )?(?:§L(?P<L>\d+) |it |which )?(?:§G0 )?)",
        "{L!}": r"(?:(?:the )?(?:§G0 )?§L(?P<L>\d+) (?:§G0 )?)",
        "{K}": r"(?:(?:the )?(?:§G0 )?§L(?P<K>\d+) (?:§G0 )?)",
        "{A}": r"(?:§N(?P<A>\d+) )", "{B}": r"(?:§N(?P<B>\d+) )", "{D}": r"(?:§N(?P<D>\d+) )", "{P}": r"(?:§N(?P<P>\d+) )",
        "{u}": r"(?:§U\d+ )?", "{m}": r"(?:§M0 )", "{pts}": r"(?:(?:percentage )?(?P<PTS>points? ))?",
        "{PER}": r"(?:§P0 )", "{F}": r"(?:§F0 )", "{SRC}": r"(?:§S0 )", "{G}": r"(?:§G0 )",
    }
    out = []
    for token in _TEMPLATE_TOKEN.findall(template):
        if token.isspace():
            continue
        if token in atoms:
            out.append(atoms[token])
        elif token.startswith("(") or token in (")", "|", "?", "*"):
            out.append(token)
        else:
            out.append(f"(?:{token} )")
    return "".join(out)


@cache
def _grammar() -> tuple[tuple[tuple[str, re.Pattern[str]], ...], re.Pattern[str], frozenset[str]]:
    strings = loop_string_values.load()
    templates = {k[len(_RULE_PREFIX):].lower(): v for k, v in strings.items() if k.startswith(_RULE_PREFIX)}
    around = {name: _compile(templates.pop(name)) for name in ("before", "after", "between")}
    rules = tuple((name, re.compile(around["before"] + "(?:" + _compile(body) + ")" + around["after"]))
                  for name, body in templates.items())
    words = frozenset(word for body in templates.values()
                      for word in _TEMPLATE_TOKEN.findall(re.sub(r"\(\?P<\w+>", "(", body)) if word.isalpha())
    return rules, re.compile(around["between"]), words


def _unit_names(unit: str) -> tuple[str, ...]:
    word = av._unit_word(unit).strip() or (unit if unit not in av._PERCENT_UNITS else "")
    if not word or not word.replace(" ", "").isalpha():
        return ()
    return (word, word.removesuffix("s"), word.removesuffix("s") + "s")


def _plurals(name: str) -> tuple[str, ...]:
    word = name.replace("_", " ").strip()
    return (word, word + "s", word.removesuffix("y") + "ies" if word.endswith("y") else word + "es")


def _masked(text: str, item: ResultInput,
            rows: Sequence[_Row]) -> tuple[str, list[tuple[Decimal, bool]], dict[str, set[int]]] | None:
    """The text with every known phrase and every number replaced by a placeholder; None when a placeholder sign is in it."""
    if "§" in text:
        return None
    phrases: dict[str, str] = {}

    def known(phrase: str, token: str) -> None:
        if phrase and phrase.strip():
            phrases.setdefault(phrase.strip().casefold(), token)

    for i, row in enumerate(rows):
        for name in (row.label, *_date_names(row.label)):
            known(name, f"§L{i}")
    units: dict[str, set[int]] = {}
    tokens: dict[str, str] = {}
    for i, row in enumerate(rows):
        for name in _unit_names(row.unit):
            token = tokens.setdefault(name.casefold(), f"§U{len(tokens)}")
            units.setdefault(token, set()).add(i)
            known(name, token)
    for name in (item.period, *item.periods):
        known(name, "§P0")
    known(item.source, "§S0")
    for name in item.filters:
        known(name, "§F0")
    for name in item.measures:
        known(name, "§M0")
    for name in item.groups:
        for form in _plurals(name):
            known(form, "§G0")
    numbers: list[tuple[Decimal, bool]] = []
    alternatives = "|".join(re.escape(p) for p in sorted(phrases, key=len, reverse=True))
    pattern = re.compile((rf"(?<![\w-])(?:{alternatives})(?![\w-])|" if alternatives else "") + f"(?P<number>{_NUMBER})",
                         re.IGNORECASE)

    def mask(match: re.Match[str]) -> str:
        written = match.group("number")
        if written is None:
            return f" {phrases[match.group(0).casefold()]} "
        digits = re.match(r"-?[\d,]+(?:\.\d+)?", written).group(0)
        numbers.append((Decimal(digits.replace(",", "")), len(digits) != len(written)))
        return f" §N{len(numbers) - 1} "

    masked = pattern.sub(mask, text.replace("’", "'"))
    return re.sub(r'["“”*]', " ", masked), numbers, units


def _check(kind: str, match: re.Match[str], state: _State, item: ResultInput, rows: Sequence[_Row],
           numbers: Sequence[tuple[Decimal, bool]], units: Mapping[str, set[int]]) -> _State | None:
    """The state after this clause, or None when the clause's claim does not hold."""
    groups = match.groupdict()
    previous, ranking, main = state
    family = kind.split("-")[0]
    text = match.group(0)
    if _SCOPE_WIDE.search(text) and (item.filters or item.row_limited or item.cut):
        return None
    if family == "scope":
        return state
    if _TOTAL.search(text) and not all(r.summable for r in rows):
        return None
    left = int(groups["L"]) if groups.get("L") is not None else (None if family == "difference" else previous)
    right = int(groups["K"]) if groups.get("K") is not None else None
    if family == "more":
        left = main
    elif kind == "time-4":  # "... and fell to X": on from where the last change ended
        left = ranking[0] if ranking is not None and ranking[1] in ("up", "down") else None
    elif kind == "time-5":  # "X rose from Y": the earlier row is named second
        left, right = right, left
    elif kind == "time-6" and right is None:
        right = previous
    if family == "single":
        left = 0 if len(rows) == 1 and not item.groups else None
    if left is None or left >= len(rows):
        return None
    row = rows[left]
    involved = {left} if right is None else {left, right}
    if any(not units.get(token, set()) & involved for token in re.findall(r"§U\d+", text)):
        return None

    def says(name: str, value: Decimal, percent: bool) -> bool:
        return groups.get(name) is None or numbers[int(groups[name])] == (value, percent)

    if not says("A", row.number, row.percent):
        return None
    single: _State = ((left if right is None else None), ranking, left)
    if family in ("value", "single"):
        return single
    if not _comparable(rows):
        return None
    if family == "rank":
        low = groups.get("W") is not None  # no such group: "higher than any other"
        edge = (min if low else max)(r.raw for r in rows)
        if item.cut or row.raw != edge or sum(r.raw == edge for r in rows) != 1:
            return None
        return left, (left, "low" if low else "high"), left
    if family == "next":
        order = ranking[1] if ranking is not None else ""
        # "X with 5" alone is a plain value; "followed by X" (and each "Y with 3" after it) is also a place in the order
        if kind == "next-3" and not order.startswith("list-"):
            return single
        way = order.removeprefix("list-")
        if way not in ("low", "high"):
            return None
        start = ranking[0]
        beyond = [r.raw for r in rows if (r.raw > rows[start].raw if way == "low" else r.raw < rows[start].raw)]
        if item.cut or not beyond:
            return None
        nearest = min(beyond) if way == "low" else max(beyond)
        if row.raw != nearest or sum(r.raw == nearest for r in rows) != 1:
            return None
        return left, (left, "list-" + way), left
    if family == "share":
        share = None if item.cut or item.row_limited else _share(rows, left)
        if share is None or not says("P", _decimal(_shown_amount(share, "percent", item.verifier_settings)), True):
            return None
        return left, ranking, left
    if right is None or right >= len(rows) or right == left:
        return None
    other = rows[right]
    gap = _decimal(_shown_amount(abs(row.raw - other.raw), row.unit, item.verifier_settings))
    if groups.get("D") is not None and (bool(groups.get("PTS")) != row.percent or not says("D", gap, False)):
        return None
    if family == "difference":
        return (None, ranking, None) if row.raw != other.raw else None
    if family == "equal":
        if row.raw != other.raw or not says("A", other.number, other.percent):
            return None
        if groups.get("P") is not None:
            share = None if item.cut or item.row_limited else _share(rows, left)
            if share is None or not says("P", _decimal(_shown_amount(share, "percent", item.verifier_settings)), True):
                return None
        return None, ranking, None
    if not says("B", other.number, other.percent):
        return None
    if family in ("compare", "more"):
        more = groups.get("MORE") is not None
        return (None, ranking, left) if (row.raw > other.raw if more else row.raw < other.raw) else None
    if family == "time":
        if item.partial or item.cut or not _timed(rows) or row.day >= other.day:
            return None
        if groups.get("UP") is not None or groups.get("DOWN") is not None:
            rising = groups.get("UP") is not None
        elif ranking is not None and ranking[1] in ("up", "down"):
            rising = ranking[1] == "up"
        else:
            return None
        if not (other.raw > row.raw if rising else other.raw < row.raw):
            return None
        path = [r.raw for r in sorted(rows, key=lambda r: r.day) if row.day <= r.day <= other.day]
        # without the amount, "rose from X to Y" also says how it went in between: it must not have turned
        if groups.get("D") is None and not all(b >= a if rising else b <= a for a, b in zip(path, path[1:])):
            return None
        return right, (right, "up" if rising else "down"), right
    return None


def sentences_of(text: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in av._SENTENCE.split(text.strip()) if part.strip())


def _read(tokens: str, previous: int | None, item: ResultInput, rows: Sequence[_Row],
          numbers: Sequence[tuple[Decimal, bool]], units: Mapping[str, set[int]]) -> tuple[int | None] | None:
    """Reads one sentence as a chain of true clauses; returns the row it last spoke of (in a 1-tuple), or None."""
    rules, between, _words = _grammar()
    ends = [index + 1 for index, char in enumerate(tokens) if char == " "]
    dead: set[tuple[int, int | None, tuple[int, str] | None, int | None]] = set()

    def read(position: int, state: _State) -> tuple[int | None] | None:
        if position == len(tokens):
            return (state[0],)
        if (position, *state) in dead:
            return None
        starts = [position]
        if position:
            starts += [end for end in ends if end > position and between.fullmatch(tokens, position, end)]
        for start in starts:
            for kind, rule in rules:
                for end in reversed(ends):
                    if end <= start:
                        break
                    match = rule.fullmatch(tokens, start, end)
                    if match is None:
                        continue
                    after = _check(kind, match, state, item, rows, numbers, units)
                    if after is not None:
                        done = read(end, after)
                        if done is not None:
                            return done
        dead.add((position, *state))
        return None

    return read(0, (previous, None, previous)) if tokens else None


def validate_wording(text: str, item: ResultInput, max_sentences: int) -> bool:
    """True only when every sentence is read completely by the clause rules and every claim in it holds."""
    if not isinstance(text, str) or not text.strip():
        return False
    rows = _rows(item)
    words = _grammar()[2]
    values = {r.shown for r in rows}
    if not rows or any(r.label.casefold() in words or r.label in values - {r.shown} for r in rows):
        return False
    masked = _masked(text.strip(), item, rows)
    if masked is None:
        return False
    body, numbers, units = masked
    parts = sentences_of(body)
    if not parts or len(parts) > max_sentences:
        return False
    previous: int | None = None
    for part in parts:
        tokens = "".join((token if token.startswith("§") else token.casefold()) + " "
                         for token in _TOKEN.findall(part.rstrip(" .!")))
        result = _read(tokens, previous, item, rows, numbers, units)
        if result is None:
            return False
        previous = result[0]
    return True


def prompt_of(item: ResultInput, settings: WordingSettings) -> tuple[str, str]:
    instruction = loop_string_values.load()["AI-RESULT-WORDING-INSTRUCTION"]
    facts = json.dumps(dict(prepare_facts(item, settings.fact_rows)), ensure_ascii=False)
    return (instruction.format(max_sentences=settings.max_sentences, facts=facts),
            instruction.format(max_sentences=settings.max_sentences, facts=""))


def word_result(adapter: Any, item: ResultInput, settings: WordingSettings, *,
                deadline: float | None = None) -> WordingResult | None:
    """Ask the local model to word the facts; fail closed to the plain answer."""
    if not settings.enabled or not item.rows:
        return None
    if any(isinstance(row.get("raw_value"), (int, float, Decimal)) and row.get("raw_value") == 0 for row in item.rows):
        return None
    try:
        prompt, system = prompt_of(item, settings)
        effective_deadline = deadline if deadline is not None else time.monotonic() + settings.timeout_ms / 1000
        reply = adapter.complete_json(
            prompt, {"text"}, system_prompt=system, schema_name="result_wording", deadline=effective_deadline,
            retry_limit=settings.retry_limit,
            schema={"type": "object", "properties": {"text": {"type": "string"}},
                    "required": ["text"], "additionalProperties": False},
        )
        text = reply.get("parsed", {}).get("text", "")
        if time.monotonic() <= effective_deadline and validate_wording(text, item, settings.max_sentences):
            return WordingResult(text=text.strip())
    except EgressBlockedError:
        raise
    except Exception:
        return None
    return None
