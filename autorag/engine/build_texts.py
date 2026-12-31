"""What documents say about the columns of a topic, found by the app in the passages themselves.

A passage is evidence, never an instruction: nothing here runs, approves or changes anything. It can add its words to a
question, raise a question the values cannot raise (a change with a date), and say where a document and the lists differ.
No vocabulary of any topic is used: only the names of the columns, dates, and the general words for time units."""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from decimal import Decimal
from autorag.engine.build_periods import name_period, span
from typing import Any, Mapping, Sequence

from autorag.engine.source_package import Evidence

_MONTHS = ("january february march april may june july august september october november december").split()
_MONTH = "(" + "|".join(m + "|" + m[:3] + r"\b\.?" for m in _MONTHS) + ")"
_SINCE = r"\b(?:from|since|as of|as from|starting|beginning|effective|with effect from|after)\b[^.;]{0,40}?"
_DATES = (
    (re.compile(_SINCE + r"\b(\d{4})-(\d{2})(?:-(\d{2}))?\b", re.I), lambda m: (int(m[1]), int(m[2]), int(m[3] or 1))),
    (re.compile(_SINCE + r"\b(\d{1,2})(?:st|nd|rd|th)?\.? (?:of )?" + _MONTH + r",? (\d{4})", re.I),
     lambda m: (int(m[3]), _number(m[2]), int(m[1]))),
    (re.compile(_SINCE + r"\b" + _MONTH + r" (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})", re.I),
     lambda m: (int(m[3]), _number(m[1]), int(m[2]))),
    (re.compile(_SINCE + r"\b" + _MONTH + r",? (\d{4})", re.I), lambda m: (int(m[2]), _number(m[1]), 1)),
    (re.compile(_SINCE + r"\b(?:Q([1-4])|(first|second|third|fourth) quarter(?: of)?) ?(\d{4})", re.I),
     lambda m: (int(m[3]), 3 * (int(m[1]) if m[1] else ("first", "second", "third", "fourth").index(m[2].lower()) + 1) - 2, 1)),
    (re.compile(_SINCE + r"\bweek (\d{1,2})(?: of|,|/)? ?(\d{4})", re.I),
     lambda m: tuple(dt.date.fromisocalendar(int(m[2]), int(m[1]), 1).timetuple()[:3])),
)
_TIME = {"second": 1, "minute": 60, "hour": 3600}
_RATE = re.compile(r"\b(?:factor|rate)\b(?: of| is|:)? ?(\d+(?:\.\d+)?)|(?<![\d.\-/])(\d+\.\d{3,})(?![\d\-/])", re.I)
_QUOTE = 240


def _number(month: str) -> int:
    return next(n for n, name in enumerate(_MONTHS, 1) if name.startswith(month.lower().rstrip(".")))


@dataclass(frozen=True)
class Passage:
    document_id: str
    title: str
    text: str
    content_id: str
    content_hash: str
    locator: Any

    def evidence(self, quote: str) -> Evidence:
        return Evidence(content_id=self.content_id, content_hash=self.content_hash, locator=self.locator,
                        quote=f"{self.title}: {quote}"[:_QUOTE])


def passages(packages: Sequence[Any]) -> tuple[Passage, ...]:
    """The paragraphs of every text package."""
    found = []
    for package in packages:
        payload = package.payload
        for span in sorted(payload.spans, key=lambda s: (s.order, s.start)):
            for paragraph in re.split(r"\r?\n[ \t]*\r?\n", span.text):
                if paragraph.strip():
                    found.append(Passage(payload.document.id, payload.title, paragraph.strip(), span.id,
                                         package.content_fingerprint, span.locator))
    return tuple(found)


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=\D)|\r?\n", text) if s.strip()]


def mention(name: str, text: str) -> int | None:
    """Where a passage names a column: its words in order, `_` or a space between them. Very short names exactly."""
    words = [w for w in re.split(r"[_\s]+", name) if w]
    if not words or len(name) < 2:
        return None
    pattern = r"(?<![\w])" + r"[_\s-]+".join(map(re.escape, words)) + r"s?(?![\w])"
    found = re.search(pattern, text, 0 if len(name) <= 2 else re.I)
    return None if found is None else found.start()


def dated_from(sentence: str) -> dt.date | None:
    """The day from which a sentence says something holds."""
    for pattern, parts in _DATES:
        found = pattern.search(sentence)
        if found:
            try:
                return dt.date(*parts(found))
            except ValueError:
                return None
    return None


def segments(text: str, names: Sequence[str], others: Sequence[str]) -> list[str]:
    """The parts of a passage that speak about one column: from where it is named to where another one is named."""
    starts = sorted(p for name in names if (p := mention(name, text)) is not None)
    if not starts:
        return []
    begin = starts[0]
    ends = [begin + 1 + p for name in others if (p := mention(name, text[begin + 1:])) is not None]
    return [text[begin:min(ends, default=len(text))]]


def after_share(values: Sequence[str | None], day: dt.date) -> float | None:
    days = []
    for value in values:
        try:
            days.append(dt.date.fromisoformat(str(value)[:10]))
        except ValueError:
            continue
    return sum(d >= day for d in days) / len(days) if days else None


@dataclass(frozen=True)
class DatedChange:
    canonical_id: str
    column: str
    day: dt.date
    quote: str
    passage: Passage
    after: tuple[str, ...]  # table ids whose values count after the change
    inside: tuple[str, ...]  # table ids the change falls into
    names: tuple[str, ...]  # the names of those tables
    factors: tuple[str, ...]


@dataclass(frozen=True)
class Disagreement:
    canonical_id: str
    column: str
    unit: str
    quote: str
    passage: Passage


def side_of(member: Any, date_column: Any, facts: Any, day: dt.date, share: float) -> str:
    """"after", "before" or "inside": where the rows of one table stand against a day."""
    found = None
    if date_column is not None and member.id in date_column.members:
        found = after_share(facts.values(member.id, date_column.members[member.id].resource.id) or (), day)
    if found is None:
        if not member.period:
            return "inside"
        first, after = span(member.period)
        return "after" if first >= day else "before" if after <= day else "inside"
    return "after" if found >= 1 - share else "before" if found <= share else "inside"


def _factors(paragraph: str, unit: str | None) -> tuple[str, ...]:
    found = [a or b for a, b in _RATE.findall(paragraph)]
    old = next((size for word, size in _TIME.items() if unit and unit.strip().casefold().rstrip("s") == word), None)
    if old:
        said = {size for word, size in _TIME.items() if re.search(rf"\bin (?:whole )?{word}s\b", paragraph, re.I)}
        found += [str(Decimal(size) / old) for size in said - {old} if size > old]
    return tuple(dict.fromkeys(f for f in found if Decimal(f) not in (0, 1)))


def text_findings(findings: Any, claims: Mapping[str, Mapping[str, str]], found: Sequence[Passage], facts: Any,
                  links: Sequence[Mapping[str, Any]], statements: Sequence[Any], settings: Mapping[str, Any]) -> None:
    topic = findings.topic
    if topic is None or not found:
        return
    numeric = ("int", "decimal", "float64")
    columns = [c for c in topic.canonicals if not c.private]
    every = [name for c in columns for name in c.names]
    date_column = next((c for c in columns if c.id in findings.date_columns), None)
    share = float(settings["text_change_share"])
    seen: set[tuple[str, dt.date]] = set()
    differing: set[str] = set()
    for canonical in columns:
        ids = [c.resource.id for c in canonical.members.values()]
        unit = next((claims[i]["unit"] for i in ids if claims.get(i, {}).get("unit")), None)
        is_number = all(c.type.kind in numeric or (c.type.kind == "text" and facts is not None
                        and facts.numbers(t, c.resource.id)) for t, c in canonical.members.items())
        for passage in found:
            if not any(mention(n, passage.text) is not None for n in canonical.names):
                continue
            lines = sentences(passage.text)
            naming = [s for s in lines if any(mention(n, s) is not None for n in canonical.names)]
            findings.support.setdefault(canonical.id, []).append(passage.evidence(" ".join(naming)))
            if not is_number or canonical is date_column or facts is None:
                continue
            for sentence in lines:
                day = dated_from(sentence)
                if day is None or (canonical.id, day) in seen:
                    continue
                # a dated sentence that names no column speaks about the ones its paragraph names
                if sentence not in naming and any(mention(n, sentence) is not None for n in every):
                    continue
                sides = {m.id: side_of(m, date_column, facts, day, share) for m in topic.members if m.id in canonical.members}
                after = tuple(t for t, side in sides.items() if side == "after")
                inside = tuple(t for t, side in sides.items() if side == "inside")
                if not (after or inside) or not any(side != "after" for side in sides.values()):
                    continue  # it holds for all the rows, or for none of them
                seen.add((canonical.id, day))
                names = tuple(sorted({m.name for m in topic.members if m.id in (inside or after)}))
                quote = sentence if sentence in naming else f"{sentence} {' '.join(naming)}"
                findings.dated.append(DatedChange(canonical.id, canonical.name, day, quote[:_QUOTE], passage, after, inside,
                                                  names, _factors(passage.text, unit)))
            if unit:
                for part in (p for s in naming for p in segments(s, canonical.names, [n for n in every if n not in canonical.names])):
                    said = [word for word in _TIME if re.search(rf"\bin (?:whole )?{word}s\b", part, re.I)]
                    if (len(said) == 1 and dated_from(part) is None and unit.strip().casefold().rstrip("s") in _TIME
                            and said[0] != unit.strip().casefold().rstrip("s") and canonical.id not in differing):
                        differing.add(canonical.id)
                        findings.disagreements.append(Disagreement(canonical.id, canonical.name, unit, part[:_QUOTE], passage))
    # what the AI read as a contradiction is asked too; it decides nothing
    by_id = {c.id: c for c in columns}
    said = {s.id: s for s in statements}
    for link in links:
        canonical, statement = by_id.get(link["canonical"]), said.get(link["statement"])
        if (link["relation"] != "conflicts" or canonical is None or statement is None or canonical.id in differing
                or any(d.canonical_id == canonical.id for d in findings.dated)):
            continue
        # the question quotes the sentences of the document that name the column, never the AI's words for them
        passage, quote = next(((p, " ".join(s for s in sentences(p.text)
                                            if any(mention(n, s) is not None for n in canonical.names)))
                               for p in found if p.document_id == statement.document_id
                               and any(mention(n, p.text) is not None for n in canonical.names)), (None, ""))
        if passage is None:
            continue
        ids = [c.resource.id for c in canonical.members.values()]
        unit = next((claims[i][link["affected_field"]] for i in ids if claims.get(i, {}).get(link["affected_field"])), None)
        differing.add(canonical.id)
        findings.disagreements.append(Disagreement(canonical.id, canonical.name, unit or "-", quote[:_QUOTE], passage))


_NUMBERED = re.compile(r"^(.*?[^\d])(\d+)$")


def missing_lists(topic: Any) -> tuple[tuple[str, str], ...]:
    """Numbered lists (weeks, batches) with a number missing in one source: (source place, the names that are not there)."""
    by_source: dict[tuple[str, str], dict[int, int]] = {}
    everywhere: dict[str, set[int]] = {}
    places: dict[str, str] = {}
    for member in topic.members:
        match = _NUMBERED.match(member.name)
        named = name_period(member.name)  # "week_04" is a number of the series even when its days are known
        if not match or (member.period and not (named and named.kind == "week" and named.year is None)):
            continue
        everywhere.setdefault(match[1], set()).add(int(match[2]))
        if member.id in topic.doubtful:
            continue  # not confirmed as belonging: it fills no number
        source = member.package.source_id
        uri = member.package.original_locator.uri
        places[source] = "" if uri.startswith("sqlserver:") else uri  # a database has only ids here
        by_source.setdefault((source, match[1]), {})[int(match[2])] = len(match[2])
    result = []
    for (source, stem), numbers in sorted(by_source.items(), key=lambda item: (places[item[0][0]], item[0][1])):
        low, high = min(everywhere[stem]), max(everywhere[stem])
        width = max(numbers.values())
        gone = [f"{stem}{n:0{width}d}" for n in range(low, high + 1) if n not in numbers]
        if gone and len(gone) < len(numbers):
            holding = len({s for s, other in by_source if other == stem})
            result.append((places[source] or f"one of {holding} databases", ", ".join(gone)))
    return tuple(result)


def shifted_codes(counts: Mapping[str, Mapping[str, int]], order: Sequence[str], points: float, times: float) -> dict[str, str]:
    """code -> the first table from which it is much more or much less frequent than before."""
    tables = [t for t in order if counts.get(t)]
    result = {}
    for code in sorted({c for t in tables for c in counts[t]}):
        best = None
        for cut in range(1, len(tables)):
            before, after = tables[:cut], tables[cut:]
            if not all(any(code in counts[t] for t in side) for side in (before, after)):
                continue  # a code that comes or goes is shown by its months already
            sizes = [sum(sum(counts[t].values()) for t in side) for side in (before, after)]
            a, b = (sum(counts[t].get(code, 0) for t in side) / size for side, size in zip((before, after), sizes))
            common = (a * sizes[0] + b * sizes[1]) / sum(sizes)
            chance = (common * (1 - common) * (1 / sizes[0] + 1 / sizes[1])) ** 0.5  # what few rows move by themselves
            if (abs(a - b) >= max(points, 4 * chance) and max(a, b) >= times * min(a, b)
                    and (best is None or abs(a - b) > best[0])):
                best = (abs(a - b), tables[cut])
        if best:
            result[code] = best[1]
    return result
