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
    dated: bool = False  # the grouping column is a date by the catalogue (never judged by how a label looks)


@dataclass(frozen=True)
class WordingSettings:
    enabled: bool
    timeout_ms: int
    max_sentences: int
    retry_limit: int
    fact_limit: int = 5
    even_ratio: float = 1.25
    wide_ratio: float = 3.0
    opening_words: str = ""
    connecting_words: str = ""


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
    grouped: bool = False  # the card shows it with thousands separators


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
        out.append(_Row(label, shown, _decimal(shown), av.exact_number(_decimal(shown) if raw is None else raw),
                        unit in av._PERCENT_UNITS, str(row.get("metric", "")), unit, bool(row.get("additive")),
                        bool(row.get("summable", row.get("additive"))), day if item.dated else None, grain if item.dated else 0,
                        bool(row.get("grouped"))))
    return tuple(out)


def _comparable(rows: Sequence[_Row]) -> bool:
    return (len(rows) >= 2 and len({(r.metric, r.unit) for r in rows}) == 1
            and len({r.label.casefold() for r in rows}) == len(rows))


def _timed(rows: Sequence[_Row]) -> bool:
    return (_comparable(rows) and all(r.day is not None for r in rows) and len({r.grain for r in rows}) == 1
            and len({r.day for r in rows}) == len(rows))


def _line_places(rows: Sequence[_Row]) -> int:
    """The decimals the lines are written with: a total and a difference of them are written with the same."""
    return max(len(row.shown.rstrip("%").partition(".")[2]) for row in rows)


def _shown_amount(value: Decimal, unit: str, settings: av.VerifierSettings, places: int | None = None) -> str:
    """A figure the text part calculated itself, from the exact values. `places`: those of the lines it comes from."""
    if places is None and unit not in av._PERCENT_UNITS and value == value.to_integral_value():
        return str(int(value))
    return av._shown(av.ClaimRecord("wording", "wording", value, unit, listed=places), settings)


def _share(rows: Sequence[_Row], index: int) -> Decimal | None:
    if not _comparable(rows) or not all(r.additive and not r.percent and r.day is None for r in rows):
        return None
    total = sum((r.raw for r in rows), Decimal())
    return None if av.share_block([r.raw for r in rows], [total] * len(rows)) else rows[index].raw / total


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
        if item.cut or row.raw != edge or sum(r.number == row.number for r in rows) != 1:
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
    if row.raw != other.raw and row.number == other.number:  # they look equal: no word may say one is more
        return None
    gap = _decimal(_shown_amount(abs(row.raw - other.raw), row.unit, item.verifier_settings, _line_places(rows)))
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


# ---- code calculates, the model chooses and connects -----------------------------------------------------------------------------

_PLACEHOLDER = re.compile(r"\{F(\d+)\}")
_SAY = "AI-RESULT-SAY-"
_COUNT_OF = "number of "


@dataclass(frozen=True)
class Fact:
    kind: str
    text: str  # a finished true clause, without its full stop
    subject: str = ""  # the row the sentence starts with, so a second sentence about it may say "it"


def _words(key: str) -> tuple[str, ...]:
    return tuple(loop_string_values.load()[key].split("|"))


def _say(key: str, **values: object) -> str:
    return loop_string_values.load()[_SAY + key].format(**values)


def _as_card(value: str, row: _Row) -> str:
    """The figure as the answer card writes it."""
    return av.grouped_thousands(value) if row.grouped else value


def _lower_first(name: str) -> str:
    return name[:1].lower() + name[1:] if name[1:2].islower() or name[1:2] == " " else name


def _many(name: str) -> str:
    word = name.replace("_", " ").strip()
    if word.endswith("y") and word[-2:-1] not in ("a", "e", "o", "u"):
        return word[:-1] + "ies"
    return word + ("es" if word.endswith(("s", "x", "ch", "sh")) else "s")


def _measure(item: ResultInput, row: _Row) -> str:
    return _lower_first(item.measures[0] if len(item.measures) == 1 else row.metric.replace("_", " ").lower())


def _counted(unit: str) -> str:
    """The counted thing to write after a number ("tracks"), "" when the unit is no such word."""
    word = unit.strip()
    return word if word.isalpha() and word.endswith("s") and word.casefold() != "counts" else ""


def figure_name(operation: str, name: str) -> str:
    """A calculated figure named by what was done with it: the average of a column is not the column."""
    template = loop_string_values.load().get(_SAY + "OF-" + operation)
    if not template or template.split()[0] in name.casefold().split():
        return name
    return template.format(name=name)


def _things(row: _Row, name: str) -> str:
    """The counted thing of a row: its unit, or what a measure named "number of ..." counts."""
    counted = "" if row.percent else _counted(row.unit)
    return counted or ("" if row.percent else name[len(_COUNT_OF):] if name.startswith(_COUNT_OF) else "")


def _proven(sentence: str, item: ResultInput) -> bool:
    """The second net: the clause reader must agree with the calculation, else the fact is not offered."""
    return validate_wording(sentence, item, 99)


def facts_of(item: ResultInput, question: str = "", *, even_ratio: float = 1.25, wide_ratio: float = 3.0,
             limit: int = 12) -> tuple[Fact, ...]:  # best first
    """Finished true facts about a result with two or more comparable rows, the one that answers the question first."""
    rows, settings = _rows(item), item.verifier_settings
    if not _comparable(rows):
        return ()
    measure = _measure(item, rows[0])
    unit = _things(rows[0], measure)
    percent = rows[0].percent
    after = f" {unit}" if unit else ""
    groups = _many(item.groups[0]) if item.groups else "rows"
    timed = _timed(rows) and not item.partial and not item.cut
    order = sorted(range(len(rows)), key=lambda i: rows[i].day) if _timed(rows) else list(range(len(rows)))
    ranked = sorted(range(len(rows)), key=lambda i: rows[i].raw, reverse=True)
    found: dict[str, str] = {}

    def amount(value: Decimal) -> str:
        return _shown_amount(value, rows[0].unit, settings, _line_places(rows)).replace("%", "")

    def counted(value: Decimal) -> str:
        written = _as_card(amount(value), rows[0])
        return written if value == 1 else written + after  # never a guessed singular ("1 films in categorie")

    def points(value: Decimal) -> str:
        return amount(value) + " points" if percent else counted(value)

    def nothing(value: Decimal) -> bool:  # written with the shown places it is 0: no difference to speak of
        return _decimal(amount(abs(value))) == 0

    def apart(i: int, j: int) -> bool:
        return rows[i].number != rows[j].number and not nothing(rows[j].raw - rows[i].raw)

    if not item.cut:
        for kind, edge in (("highest", rows[ranked[0]].raw), ("lowest", rows[ranked[-1]].raw)):
            top_shown = rows[ranked[0 if kind == "highest" else -1]].number
            at = [i for i in ranked if rows[i].number == top_shown]
            word = "highest" if kind == "highest" else "lowest"
            values = {"value": _as_card(rows[at[0]].shown, rows[at[0]]), "measure": measure, "unit": unit}
            if len(at) == 1:
                if not _proven(f"{rows[at[0]].label} has the {word} value, {rows[at[0]].shown}.", item):
                    continue
                if timed:
                    found[kind] = _say("PEAK-" + kind.upper(), label=rows[at[0]].label, **values)
                else:
                    found[kind] = _say(kind.upper() + ("-UNIT" if unit else ""), label=rows[at[0]].label, **values)
            elif len(at) <= 3:
                names = ", ".join(rows[i].label for i in at[:-1]) + " and " + rows[at[-1]].label
                about = "ABOUT-" if len({rows[i].raw for i in at}) > 1 else ""  # only their written figures are equal
                found[kind] = _say(about + "TIED-" + kind.upper(), labels=names, **values)
    if timed:
        def change(kind: str, key: str, i: int, j: int) -> None:
            if not apart(i, j):
                return
            way = "UP" if rows[j].raw > rows[i].raw else "DOWN"
            gap = amount(abs(rows[j].raw - rows[i].raw))
            proof = f"Value {'rose' if way == 'UP' else 'fell'} by {gap}{' points' if percent else ''} from {rows[i].label} " \
                    f"to {rows[j].label}."
            if _proven(proof, item):
                found[kind] = _say(f"{key}-{way}", measure=measure, first=rows[i].label, last=rows[j].label,
                                   gap=points(abs(rows[j].raw - rows[i].raw)))

        change("overall", "CHANGE", order[0], order[-1])
        change("latest", "CHANGE", order[-2], order[-1])
        steps = sorted((pair for pair in zip(order, order[1:]) if apart(*pair)), key=lambda pair: abs(rows[pair[1]].raw - rows[pair[0]].raw), reverse=True)
        if steps:
            change("step", "STEP", *steps[0])
        top = order.index(ranked[0])
        if 0 < top < len(order) - 1 and rows[order[top - 1]].number < rows[ranked[0]].number > rows[order[top + 1]].number:
            found["turn"] = _say("TURN", measure=measure, label=rows[ranked[0]].label)
    elif not item.cut and apart(ranked[1], ranked[0]):
        a, b = ranked[0], ranked[1]
        gap = amount(rows[a].raw - rows[b].raw)
        if _proven(f"{rows[a].label} is higher than {rows[b].label} by {gap}{' points' if percent else ''}.", item):
            found["gap"] = _say("GAP" if all(r.additive for r in rows) and not item.dated else "GAP-VALUE", first=rows[a].label, second=rows[b].label, gap=points(rows[a].raw - rows[b].raw))
    summable = not percent and all(r.additive for r in rows) and not item.cut and not item.row_limited
    total = sum((r.raw for r in rows), Decimal())
    if summable and total > 0 and all(r.raw >= 0 for r in rows):
        found["total"] = _say("TOTAL-FILTERED" if item.filters else "TOTAL", total=_as_card(amount(total), rows[0]) + after, groups=groups)
        if not _timed(rows):
            share = _share(rows, ranked[0])
            if share is not None and rows[ranked[0]].number != rows[ranked[1]].number:
                written = _shown_amount(share, "percent", settings)
                if _proven(f"{rows[ranked[0]].label} accounts for {written} of the total.", item):
                    found["share"] = _say("SHARE", label=rows[ranked[0]].label, share=written)
            running, count = Decimal(), 0
            for i in ranked:
                running, count = running + rows[i].raw, count + 1
                if running * 2 >= total:
                    break
            if 2 <= count < len(rows) / 2:
                found["half"] = _say("HALF" if running * 2 > total else "HALF-EXACT", count=count, all=len(rows), groups=groups)
    low, high = rows[ranked[-1]], rows[ranked[0]]
    if not item.cut and len(rows) >= 3 and low.raw > 0 and low.number != high.number:
        ratio = high.raw / low.raw
        key = "EVEN" if ratio <= Decimal(str(even_ratio)) else "WIDE" if ratio >= Decimal(str(wide_ratio)) else ""
        if key:
            found["spread"] = _say(key, low=_as_card(low.shown, low), high=_as_card(high.shown, high))
    asked = set(re.findall(r"[a-z]+", question.casefold()))
    first = ["overall", "highest"] if timed else ["highest"]
    for key, kinds in (("LOWEST", ["lowest"]), ("HIGHEST", ["highest"]), ("TOTAL", ["total"]), ("SHARE", ["share"])):
        if asked & set(_words("AI-RESULT-ASKS-" + key)):
            first = kinds
            break
    rest = ["highest", "overall", "share", "gap", "lowest", "latest", "turn", "step", "total", "half", "spread"]
    kinds = dict.fromkeys([*first, *rest])
    # rows without a group name are no group: never named, and never counted as one of the groups
    strings = loop_string_values.load()
    unnamed = [name for name in (strings["MSG-SEM-60"], strings["MSG-SEM-61"]) if any(r.label == name for r in rows)]
    if unnamed:
        found.pop("half", None)
        found.pop("total", None)  # "all countries together" would take in the rows that have no country
        found = {kind: text for kind, text in found.items() if not any(name in text for name in unnamed)}
    return tuple(Fact(kind, found[kind], next((r.label for r in rows if found[kind].startswith(r.label + " ")), ""))
                 for kind in kinds if kind in found)[:limit]


def code_sentence(item: ResultInput) -> str:
    """One number (or one number for each of several measures) needs no model."""
    rows = _rows(item)
    if not rows or len(rows) > 3 or item.groups or any(r.raw == 0 for r in rows) or len({r.label.casefold() for r in rows}) != len(rows):
        return ""
    named = ", ".join(item.filters)
    out = []
    for row in rows:
        name, value = _lower_first(row.label), _as_card(row.shown, row)
        unit = _things(row, name)
        if unit:
            sentence = _say("ONE-COUNT", value=value, unit=unit)
        if not unit or row.raw == 1:  # "The number of customers is 1"
            head = name.split(" of ")[0]  # "invoice sales are", "total fee of visits is"
            many = not unit and head.endswith("s") and not head.endswith("ss")
            sentence = _say("ONE-MANY" if many else "ONE", measure=_COUNT_OF + unit if unit else name, value=value)
        out.append(sentence + (_say("FOR", filters=named) if named else "") + ".")
    return " ".join(out)


def _openers(item: ResultInput, key: str) -> list[str]:
    """The configured opening or connecting words, with the person's own measure and grouping names filled in."""
    banned = set(_words("AI-RESULT-BANNED"))
    names = {"measure": _lower_first(item.measures[0]) if len(item.measures) == 1 else "",
             "group": item.groups[0].replace("_", " ") if item.groups else ""}
    out = []
    for phrase in _words(key) if key.startswith("AI-") else key.split("|"):
        if any(part and not names[part] for part in re.findall(r"\{(\w+)\}", phrase) if part in names):
            continue
        filled = phrase.format(**names)
        if not any(c.isdigit() for c in filled) and not set(re.findall(r"[a-z]+", filled.casefold())) & banned:
            out.append(filled)
    return list(dict.fromkeys(out)) or [""]


def compose(lead: str, more: Sequence[tuple[str, str]], facts: Sequence[Fact], leads: Sequence[str],
            joins: Sequence[str]) -> str:
    """The text: the first fact answers the question; then at most two more. Every word outside the facts must be one of the
    configured phrases; anything else drops the text."""
    if not facts or lead not in leads or len(more) > 2:
        return ""
    used = {"F1"}
    template = (lead + " " if lead else "") + "{F1}"
    for words, ident in more:
        if words not in joins or _PLACEHOLDER.fullmatch("{" + ident + "}") is None or not 1 <= int(ident[1:]) <= len(facts):
            return ""
        if ident in used:
            continue
        used.add(ident)
        if words and words in template:
            words = ""  # the same joining words twice read stiff
        if words[:1].islower():
            template += f", {words} {{{ident}}}"
        else:
            template += ". " + (words + " " if words else "") + "{" + ident + "}"
    parts, spoken = [], ""
    for sentence in re.split(r"(?<=\.) ", template + "."):
        def said(match: Any) -> str:
            nonlocal spoken
            fact = facts[int(match.group(1)) - 1]
            again, spoken = bool(fact.subject) and fact.subject == spoken, fact.subject
            return _say("IT") + fact.text[len(fact.subject):] if again else fact.text

        filled = _PLACEHOLDER.sub(said, sentence)
        parts.append(filled[:1].upper() + filled[1:])
    return " ".join(parts)


def prompt_of(item: ResultInput, facts: Sequence[Fact], question: str) -> tuple[str, str]:
    numbered = "\n".join(f"F{i}: {fact.text}" for i, fact in enumerate(facts, 1))
    strings = loop_string_values.load()
    return (strings["AI-RESULT-QUESTION"].format(question=json.dumps(question, ensure_ascii=False), facts=numbered),
            strings["AI-RESULT-WORDING-INSTRUCTION"])


def schema_of(facts: Sequence[Fact], leads: Sequence[str], joins: Sequence[str]) -> dict[str, Any]:
    more = {"type": "object", "additionalProperties": False, "required": ["w", "f"], "properties": {
        "w": {"type": "string", "enum": list(joins)},
        "f": {"type": "string", "enum": [f"F{i}" for i in range(2, len(facts) + 1)] or ["F1"]}}}
    return {"type": "object", "additionalProperties": False, "required": ["o", "m"], "properties": {
        "o": {"type": "string", "enum": list(leads)}, "m": {"type": "array", "maxItems": 2, "items": more}}}


def word_result(adapter: Any, item: ResultInput, settings: WordingSettings, question: str = "", *,
                deadline: float | None = None, still_on: Any = None) -> WordingResult | None:
    """Ask the local model which facts to show and how to join them; fail closed to the plain answer."""
    if not settings.enabled or len(item.rows) < 2:
        return None
    if any(isinstance(row.get("raw_value"), (int, float, Decimal)) and row.get("raw_value") == 0 for row in item.rows):
        return None
    try:
        facts = facts_of(item, question, even_ratio=settings.even_ratio, wide_ratio=settings.wide_ratio,
                         limit=settings.fact_limit)
        if not facts:
            return None
        leads = _openers(item, settings.opening_words or "")
        joins = _openers(item, settings.connecting_words or "")
        prompt, system = prompt_of(item, facts, question)
        effective_deadline = deadline if deadline is not None else time.monotonic() + settings.timeout_ms / 1000
        if still_on is not None and not still_on():  # switched off since the answer was given: no model call
            return None
        reply = adapter.complete_json(
            prompt, {"o", "m"}, system_prompt=system, schema_name="result_wording", deadline=effective_deadline,
            retry_limit=settings.retry_limit, schema=schema_of(facts, leads, joins),
            template_args={"enable_thinking": False})  # a choice from a list: no thinking time
        if still_on is not None and not still_on():  # switched off while the model wrote: nothing is handed out
            return None
        parsed = reply.get("parsed", {})
        chosen = [(m["w"], m["f"]) for m in parsed.get("m", [])][:max(settings.max_sentences - 1, 0)]
        text = compose(parsed.get("o", ""), chosen, facts, leads, joins)
        if text and time.monotonic() <= effective_deadline:
            return WordingResult(text=text)
    except EgressBlockedError:
        raise
    except Exception:
        return None
    return None
