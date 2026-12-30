"""Which days a list holds: from its name in any usual form AND from the dates in its rows.

A period is kept as one token: "2025-03" for a calendar month, else "first/after" (ISO days, `after` is the first day
that is not in it), so coverage is always calculated in days. When name and rows disagree, one of them is missing or the
business year is not the calendar year, nothing is assumed: the admin is asked once."""
from __future__ import annotations

import datetime as dt
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, replace
from functools import cache
from typing import Any, Mapping, Sequence

from autorag.engine.build_prompts import settings

_DAY = dt.timedelta(1)


def add_months(first: dt.date, count: int) -> dt.date:
    year, month = divmod(first.year * 12 + first.month - 1 + count, 12)
    return dt.date(year, month + 1, 1)


def span(token: str) -> tuple[dt.date, dt.date]:
    """First day and the first day after it."""
    if "/" in token:
        first, after = token.split("/")
        return dt.date.fromisoformat(first), dt.date.fromisoformat(after)
    first = dt.date(int(token[:4]), int(token[5:7]), 1)
    return first, add_months(first, 1)


def token(first: dt.date, after: dt.date) -> str:
    if first.day == 1 and after == add_months(first, 1):
        return first.isoformat()[:7]
    return f"{first.isoformat()}/{after.isoformat()}"


_TOKEN = re.compile(r"\d{4}-\d{2}(?:-\d{2}/\d{4}-\d{2}-\d{2})?")


def is_token(value: str) -> bool:
    return bool(_TOKEN.fullmatch(value))


def is_month(period: str) -> bool:
    return "/" not in period


@cache
def words() -> Mapping[str, Any]:
    """The words names use for periods: build.period_words of the settings file."""
    return settings()["period_words"]


def _plain(text: str) -> str:
    """Lower case, Arabic-Indic digits as 0-9."""
    text = unicodedata.normalize("NFC", text).casefold()
    return "".join(str(unicodedata.digit(c)) if c.isdigit() and not c.isascii() and unicodedata.digit(c, None) is not None
                   else c for c in text)


@dataclass(frozen=True)
class Named:
    """What a name says. `year` None: the name says no year (the rows do)."""

    kind: str  # day | week | month | quarter | half | year | fiscal | ytd
    year: int | None
    number: int = 0  # week, month, quarter or half; for ytd the last month
    day: int = 0
    part: str = ""  # fiscal: "" the whole year, else quarter | half
    matched: str = ""

    def resolve(self, year_start: int = 1, year: int | None = None) -> tuple[dt.date, dt.date] | None:
        year = self.year if self.year is not None else year
        if year is None:
            return None
        try:
            if self.kind == "day":
                first = dt.date(year, self.number, self.day)
                return first, first + _DAY
            if self.kind == "week":
                first = dt.date.fromisocalendar(year, self.number, 1)
                return first, first + 7 * _DAY
        except ValueError:
            return None
        if self.kind == "month":
            first = dt.date(year, self.number, 1)
            return first, add_months(first, 1)
        if self.kind in ("quarter", "half"):
            size = 3 if self.kind == "quarter" else 6
            first = dt.date(year, (self.number - 1) * size + 1, 1)
            return first, add_months(first, size)
        if self.kind == "year":
            return dt.date(year, 1, 1), dt.date(year + 1, 1, 1)
        if self.kind == "ytd":
            start = dt.date(year, year_start, 1) if year_start <= self.number else dt.date(year - 1, year_start, 1)
            return start, add_months(dt.date(year, self.number, 1), 1)
        start = dt.date(year, year_start, 1)  # fiscal: `year` is the calendar year the business year begins in
        if not self.part:
            return start, add_months(start, 12)
        size = 3 if self.part == "quarter" else 6
        first = add_months(start, (self.number - 1) * size)
        return first, add_months(first, size)


def _year(text: str) -> int:
    return int(text) if len(text) == 4 else 2000 + int(text)


def _between(pattern: str) -> re.Pattern:
    """Not inside a longer word or number; _ - . and blanks separate."""
    return re.compile(rf"(?<![^\W_])(?:{pattern})(?![^\W_])")


_SEP = r"[\s_\-./]?"
_Y4 = r"(?:19|20)\d\d"


def name_period(name: str) -> Named | None:
    """The one period a name states, or None (no period, or two different ones)."""
    text = _plain(name)
    w = words()
    alt = lambda group: "(?:" + "|".join(sorted((re.escape(_plain(x)) for x in w[group]), key=len, reverse=True)) + ")"
    months = {_plain(word): number for number, found in enumerate(w["months"], 1) for word in found}
    month = "(?:" + "|".join(sorted(map(re.escape, months), key=len, reverse=True)) + ")"

    def the_year() -> tuple[int | None, str]:
        found = re.findall(rf"(?<!\d){_Y4}(?!\d)", text)
        return (int(found[0]), found[0]) if len(set(found)) == 1 else (None, "")

    def named_month() -> tuple[int, int | None, str] | None:
        found = list(re.finditer(rf"(?<![^\W\d_])({month})(?![^\W\d_])(?:{_SEP}(\d{{4}}|\d\d)(?!\d))?", text))
        found = found if len(found) == 1 else []
        if not found:
            return None
        year = _year(found[0][2]) if found[0][2] else the_year()[0]
        return months[found[0][1]], year, found[0][0]

    # days
    for pattern, order in ((rf"(?<!\d)({_Y4})([\s_\-.]?)(\d\d)\2(\d\d)(?!\d)", (1, 3, 4)),
                           (rf"(?<!\d)(\d\d)([\s_\-.])(\d\d)\2({_Y4})(?!\d)", (4, 3, 1))):
        found = list(re.finditer(pattern, text))
        if len(found) == 1:
            year, m, d = (int(found[0][i]) for i in order)
            swapped = order == (4, 3, 1) and int(found[0][1]) <= 12 and int(found[0][3]) <= 12 and found[0][1] != found[0][3]
            if not swapped and Named("day", year, m, d).resolve() and 1 <= m <= 12:
                return Named("day", year, m, d, matched=found[0][0])
            return None
    # business year, alone or with its quarter or half
    fiscal = list(_between(rf"{alt('fiscal')}{_SEP}(\d{{4}}|\d\d)(?:[\s_\-/](\d{{4}}|\d\d))?").finditer(text))
    if len(fiscal) == 1:
        first = _year(fiscal[0][1])
        if fiscal[0][2] and _year(fiscal[0][2]) != first + 1:
            return None
        rest = text.replace(fiscal[0][0], " ")
        for part in ("quarter", "half"):
            found = _between(rf"{alt(part)}{_SEP}([1-4])").search(rest)
            if found and (part == "quarter" or int(found[1]) <= 2):
                return Named("fiscal", first if fiscal[0][2] else -first, int(found[1]), part=part, matched=fiscal[0][0])
        # one number alone ("FY25") may mean the year it begins or ends in: the rows say which
        return Named("fiscal", first if fiscal[0][2] else -first, matched=fiscal[0][0])
    if _between(alt("to_date")).search(text):
        found = named_month()
        year, _ = the_year()
        number = re.search(rf"(?<!\d){_Y4}{_SEP}(0[1-9]|1[0-2])(?!\d)", text)
        if found:
            return Named("ytd", found[1], found[0], matched=found[2])
        if number:
            return Named("ytd", year, int(number[1]), matched=number[0])
        return None
    # weeks
    found = list(_between(rf"(?:({_Y4}){_SEP})?{alt('week')}{_SEP}(0?[1-9]|[1-4]\d|5[0-3])(?:{_SEP}({_Y4}|\d\d))?").finditer(text))
    if len(found) == 1:
        year = _year(found[0][1]) if found[0][1] else _year(found[0][3]) if found[0][3] else the_year()[0]
        return Named("week", year, int(found[0][2]), matched=found[0][0])
    # quarters and halves: 2025Q1, Q1_25, H1
    for kind, top in (("quarter", 4), ("half", 2)):
        found = list(_between(rf"(?:({_Y4}){_SEP})?{alt(kind)}{_SEP}([1-{top}])(?:{_SEP}({_Y4}|\d\d))?").finditer(text))
        if len(found) == 1:
            year = _year(found[0][1]) if found[0][1] else _year(found[0][3]) if found[0][3] else the_year()[0]
            return Named(kind, year, int(found[0][2]), matched=found[0][0])
        if found:
            return None
    # months
    numbered = [(int(m[1]), int(m[2]), m[0]) for m in re.finditer(rf"(?<!\d)({_Y4})[\s_\-.]?(0[1-9]|1[0-2])(?!\d)", text)]
    numbered += [(int(m[2]), int(m[1]), m[0]) for m in re.finditer(rf"(?<!\d)(0[1-9]|1[0-2])[\s_\-.]({_Y4})(?!\d)", text)]
    if len({(y, m) for y, m, _t in numbered}) == 1:
        year, number, matched = numbered[0]
        return Named("month", year, number, matched=matched)
    if numbered:
        return None
    named = named_month()
    if named:
        return Named("month", named[1], named[0], matched=named[2])
    year, matched = the_year()
    return Named("year", year, matched=matched) if year else None


def name_token(name: str, rows: tuple[dt.date, dt.date] | None = None, year_start: int = 1) -> str | None:
    """The period of a name; a year the name leaves out comes from the rows."""
    named = name_period(name)
    if named is None:
        return None
    if named.kind == "fiscal":
        return None  # asked: in which month the business year begins
    year = None
    if named.year is None and rows:
        year = rows[0].isocalendar()[0] if named.kind == "week" else rows[0].year
    found = named.resolve(year_start, year)
    return token(*found) if found else None


# ---- the periods of the lists of one group -------------------------------------------------------------------------------

@dataclass(frozen=True)
class Unsure:
    """A list whose period is not proven: what the name says and what the rows hold."""

    table_id: str
    name: str
    why: str  # differs | early | no_name | fiscal
    named: str | None
    rows: str | None  # first day/day after the last recorded one


_UNITS = (  # the natural periods, the shortest first
    lambda d: (d, d + _DAY),
    lambda d: (d - d.weekday() * _DAY, d - d.weekday() * _DAY + 7 * _DAY),
    lambda d: (d.replace(day=1), add_months(d.replace(day=1), 1)),
    lambda d: (dt.date(d.year, (d.month - 1) // 3 * 3 + 1, 1), add_months(dt.date(d.year, (d.month - 1) // 3 * 3 + 1, 1), 3)),
    lambda d: (dt.date(d.year, (d.month - 1) // 6 * 6 + 1, 1), add_months(dt.date(d.year, (d.month - 1) // 6 * 6 + 1, 1), 6)),
    lambda d: (dt.date(d.year, 1, 1), dt.date(d.year + 1, 1, 1)),
)


def natural(days: Sequence[dt.date], share: float) -> str:
    """The day, week, month, quarter, half or year that holds nearly all rows of a list (a few late or corrected rows of an
    earlier period do not stretch it); else from its first to its last day."""
    for place, unit in enumerate(_UNITS):
        found = Counter(unit(day) for day in days)
        best, count = found.most_common(1)[0]
        if count >= len(days) * (share if place else 1):
            return token(*best)
    return token(min(days), max(days) + _DAY)


def _rows_of(members, canonicals, facts) -> dict[str, tuple[dt.date, dt.date, str]]:
    """Per list the first and last day, and the field, of the one date field that fits the names best."""
    best: tuple[tuple[int, int, int], dict] | None = None
    for place, canonical in enumerate(canonicals):
        if canonical.private or any(c.type.kind not in ("date", "datetime", "text") for c in canonical.members.values()):
            continue
        found = {}
        for member in members:
            column = canonical.members.get(member.id)
            days = facts.date_range(member.id, column.resource.id) if column else None
            if days:
                found[member.id] = (*days, column.resource.id)
        inside = 0
        for member in members:
            named, days = name_period(member.name), found.get(member.id)
            if named and days and named.kind != "fiscal":
                period = name_token(member.name, days)
                inside += bool(period) and span(period)[0] <= days[0] and days[1] < span(period)[1]
        score = (inside, len(found), -place)
        if found and (best is None or score > best[0]):
            best = (score, found)
    return best[1] if best else {}


def _day_of(value: str | None) -> dt.date | None:
    try:
        return dt.date.fromisoformat(value[:10]) if value else None
    except ValueError:
        return None  # a value that is no date says nothing about the period


def _running_weeks(members, held: Mapping[str, str | None]) -> set[str]:
    """Lists numbered as a series ("week_01" holds the tenth week): every one holds exactly one calendar week and all of
    them stand the same distance from their number, so the rows prove the week and nothing has to be asked."""
    found: dict[str, tuple[int, int]] = {}  # table id -> (number, days between the week held and the number)
    for member in members:
        named = name_period(member.name)
        if named is None or named.kind != "week" or named.year is not None:
            continue
        token_held = held.get(member.id)
        if not token_held or (span(token_held)[1] - span(token_held)[0]).days != 7:
            return set()
        found[member.id] = (named.number, span(token_held)[0].toordinal() - 7 * named.number)
    if len({number for number, _ in found.values()}) < 3 or len({offset for _, offset in found.values()}) != 1:
        return set()
    return set(found)


def resolve(groups: Sequence[Any], facts: Any, share: float,
            gap_days: int) -> tuple[list[Any], tuple[Unsure, ...]]:
    """The groups with each list's proven period (None while it is not), and the lists the admin has to decide."""
    if facts is None or not hasattr(facts, "date_range"):
        return list(groups), ()
    result, unsure = [], []
    for group in groups:
        rows = _rows_of(group.members, group.canonicals, facts)
        members = []
        written: dict[str, list[dt.date]] = {}  # the same list name (several databases) holds the same period
        for member in group.members:
            found = rows.get(member.id)
            if found and hasattr(facts, "values"):
                written.setdefault(member.name.casefold(), []).extend(
                    day for value in facts.values(member.id, found[2]) or () if (day := _day_of(value)))
        held_by: dict[str, str | None] = {}
        last_day: dict[str, dt.date] = {}
        for member in group.members:
            days = rows.get(member.id) and rows[member.id][:2]
            all_days = written.get(member.name.casefold())
            alone = len({m.name.casefold() for m in group.members}) == 1 and name_period(member.name) is None
            # one list on its own is no part of a series: no line of it is a late delivery, its days are all of them
            held_by[member.id] = (token(min(all_days), max(all_days) + _DAY) if all_days and alone
                                  else natural(all_days, share) if all_days
                                  else token(days[0], days[1] + _DAY) if days else None)
            if days:
                last_day[member.id] = max(all_days) if all_days else days[1]
        running = _running_weeks(group.members, held_by)
        for member in group.members:
            days = rows.get(member.id) and rows[member.id][:2]
            named = name_period(member.name)
            proven = name_token(member.name, days)
            held = held_by[member.id]
            if member.id in running:
                members.append(replace(member, period=held, held=held))  # late rows may be dated before it
                continue
            if named is not None and named.year is None and named.kind == "week" and days and proven is not None \
                    and not (span(proven)[0] <= days[0] and days[1] < span(proven)[1]) and held != proven:
                proven = None  # a running number of a series, not a week of the calendar
            if named is not None and named.kind == "fiscal":
                unsure.append(Unsure(member.id, member.name, "fiscal", None, held))
                proven = None
            elif days is None:
                pass  # no date field at all: the name is all there is
            elif len({m.name.casefold() for m in group.members}) == 1 and named is None:
                proven = held  # nothing to disagree with: one list, no period in its name, all the days of its lines
            elif proven is None:
                unsure.append(Unsure(member.id, member.name, "no_name", None, held))
            elif not (span(proven)[0] <= days[0] and days[1] < span(proven)[1]):
                unsure.append(Unsure(member.id, member.name, "differs", proven, held))
                proven = None
            else:
                first, after = span(proven)
                # months are asked one by one (build_findings); a longer period whose rows end early is asked here, once
                if (after - first).days > 31 and (after - _DAY - last_day[member.id]).days > gap_days:
                    reached = token(first, last_day[member.id] + _DAY)
                    if member.id in group.doubtful:
                        proven = reached  # already asked whether it belongs: never more days than its rows show
                    else:
                        unsure.append(Unsure(member.id, member.name, "early", proven, reached))
                        proven = None
            members.append(replace(member, period=proven, held=held if proven is None else None))
        result.append(replace(group, members=tuple(members)))
    return result, tuple(unsure)


def year_starts(lists: Sequence[Unsure]) -> list[tuple[int, dict[str, str]]]:
    """The months the business year may begin in so that every fiscal list's rows fall inside its period; the latest
    possible first (January last, it is the calendar year). Per month: table id -> period."""
    found = []
    fiscal = [item for item in lists if item.why == "fiscal" and item.rows]
    for start in (*range(2, 13), 1):
        periods = {}
        for item in fiscal:
            named = name_period(item.name)
            first, after = span(item.rows)
            years = [named.year] if named.year > 0 else [-named.year, -named.year - 1]
            for year in years:
                period = replace(named, year=year).resolve(start)
                if period[0] <= first and after <= period[1]:
                    periods[item.table_id] = token(*period)
                    break
        if fiscal and len(periods) == len(fiscal):
            found.append((start, periods))
    return found


def overlaps(periods: Mapping[str, str]) -> tuple[list[str], list[str]]:
    """Lists whose days overlap lists of another period (never added together): (the longer ones, the shorter ones).
    The same period in several lists is several parts of it and is added as before."""
    spans = {key: span(value) for key, value in periods.items() if value}
    longer, shorter = set(), set()
    ordered_keys = sorted(spans, key=lambda k: (spans[k][0], spans[k][1], k))
    for i, a in enumerate(ordered_keys):
        for b in ordered_keys[i + 1:]:
            if spans[b][0] >= spans[a][1]:
                break
            if spans[a] == spans[b]:
                continue
            size = lambda k: (spans[k][1] - spans[k][0]).days
            big, small = (a, b) if size(a) >= size(b) else (b, a)
            longer.add(big)
            shorter.add(small)
    return sorted(longer - shorter) or sorted(longer), sorted(shorter - longer) or sorted(shorter)


def gaps(periods: Sequence[str], outer: Sequence[str] = ()) -> list[str]:
    """The days between the first and the last list that no list covers: months when all lists are months."""
    spans = sorted(span(p) for p in set(periods))
    if not spans:
        return []
    bounds = [span(p) for p in outer]  # lists not confirmed yet widen the range asked about, they cover nothing
    end = max([after for _first, after in (*spans, *bounds)])
    holes, covered = [], min([first for first, _after in (*spans, *bounds)])
    for first, after in [*spans, (end, end)]:
        if first > covered:
            holes.append((covered, first))
        covered = max(covered, after)
    if not all(map(is_month, (*periods, *outer))):
        return [token(*hole) for hole in holes]
    found = []
    for first, after in holes:
        while first < after:
            found.append(first.isoformat()[:7])
            first = add_months(first, 1)
    return found


def label(period: str, month_names: Sequence[str]) -> str:
    """The period as a person says it."""
    first, after = span(period)
    last = after - _DAY
    day = lambda d: f"{d.day} {month_names[d.month - 1]} {d.year}"
    if is_month(period):
        return f"{month_names[first.month - 1]} {first.year}"
    days = (after - first).days
    if days == 1:
        return day(first)
    if days == 7 and first.weekday() == 0:
        return f"week {first.isocalendar()[1]} of {first.isocalendar()[0]}"
    for size, letter in ((3, "Q"), (6, "H")):
        if first.day == 1 and (first.month - 1) % size == 0 and after == add_months(first, size):
            return f"{letter}{(first.month - 1) // size + 1} {first.year}"
    if (first.month, first.day) == (1, 1) and after == dt.date(first.year + 1, 1, 1):
        return str(first.year)
    return f"{day(first)} to {day(last)}"
