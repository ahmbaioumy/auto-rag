"""L2b/L2c: what a column says about persons, judged PER TABLE at Build from what one row is and the KIND of the values (no value
is stored). Three states on the column: it identifies a person (`ColumnInfo.person` = why), it describes many persons (`crowd`:
groups and filters of totals only), or neither; `cleared` = not about a person although a word of its name could say so.
`generated_measures.is_personal` stays the one rule every reader asks. Every number and pattern is a setting; no list of words."""

from __future__ import annotations

import datetime as _dt
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from autorag.engine import discovery
from autorag.engine import generated_measures as gm
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressBlockedError
from autorag.engine.sql_connector import Unreadable

MAIL, WEB, PHONE, FREE_TEXT, PERSON_TABLE, FULL_NAME, NAME_LIKE, BIRTH, POSITION, COPIED = (
    "mail", "web", "phone", "free_text", "person_table", "full_name", "name_like", "birth", "position", "copied_name")
UNREADABLE = "unreadable"  # too few values could be read to say it is not about a person
NAME_PART = "name_part"  # certainly a part of a person's name: protected, never asked
_LATITUDE, _LONGITUDE, _MONTH, _DAY = 90, 180, 12, 31  # what the numbers are, not a choice
_SECTION = "generated_measures"


class _Rules:
    def __init__(self, service: ConfigService) -> None:
        get = lambda key: service.engine_setting(_SECTION, key)  # noqa: E731
        self.patterns = {kind: re.compile(str(get(f"person_{kind}_pattern")), re.IGNORECASE) for kind in (MAIL, WEB, PHONE)}
        self.share = float(get("person_value_share"))
        self.list_max, self.repeat = int(get("person_list_max_values")), int(get("person_list_repeat"))
        self.distinct = float(get("person_distinct_share"))
        self.few, self.long = int(get("person_min_values")), int(get("person_text_length"))
        self.shared = float(get("person_shared_word_share"))
        self.oldest, self.youngest = int(get("person_birth_first_year")), int(get("person_birth_youngest_age"))
        self.span = int(get("person_birth_span_years"))
        self.part, self.compare = int(get("person_name_part_length")), int(get("person_compare_rows"))
        self.decimals, self.later = int(get("person_coordinate_decimals")), int(get("person_start_after_birth_years"))


def _name_word(word: str) -> bool:
    bare = word.replace("'", "").replace("’", "").replace("-", "").rstrip(".")
    return bare.isalpha() and word[0].isupper()


def _kinds(values: Sequence[Any], rules: _Rules) -> set[str]:
    """What the text values of one column look like."""
    texts = [v.strip() for v in values if isinstance(v, str) and v.strip()]
    if not texts:
        return set()
    enough = lambda hits: hits >= rules.share * len(texts)  # noqa: E731
    found = {kind for kind, pattern in rules.patterns.items() if enough(sum(bool(pattern.search(t)) for t in texts))}
    words = [t.replace(",", " ").split() for t in texts]
    if sum(map(len, texts)) >= rules.long * len(texts) and enough(sum(len(w) > 1 for w in words)):
        found.add(FREE_TEXT)
    common = Counter(w.casefold() for split in words for w in set(split))
    institutions = len(texts) >= rules.few and common and common.most_common(1)[0][1] >= rules.shared * len(texts)
    if not institutions:  # one word in many values ("Hospital", "Ltd") names a kind of thing, not persons
        named = [w for w in words if w and all(_name_word(x) for x in w)]
        if enough(sum(2 <= len(w) <= 3 for w in named)):
            found.add(FULL_NAME)
        elif enough(sum(len(w) == 1 and len(w[0]) > 1 for w in named)):
            found.add(NAME_LIKE)
    return found


def _number(text: str) -> bool:
    try:
        float(text.replace(",", "."))
    except ValueError:
        return False
    return True


def _looks(values: Sequence[Any], rows: int, distinct: int, rules: _Rules) -> str:
    """What the text of a column is, besides text: never a value, only the answer."""
    texts = [v.strip() for v in values if isinstance(v, str) and v.strip()]
    if len(texts) < rules.few:
        return ""
    if sum(map(len, texts)) >= rules.long * len(texts):
        return "text"
    if sum(map(_number, texts)) >= rules.share * len(texts):
        return "number_text"
    code = sum(any(ch.isdigit() for ch in t) and " " not in t for t in texts)
    return "code" if code >= rules.share * len(texts) and distinct >= rules.distinct * rows else ""


def _born(column: Any, rules: _Rules) -> bool:
    """Dates that can only be birthdays: none before the first year, none younger than the youngest age, spread over years."""
    years = [str(v)[:4] for v in (column.min_value, column.max_value)]
    if not all(y.isdigit() for y in years):
        return False
    first, last = int(years[0]), int(years[1])
    return rules.oldest <= first and last <= _dt.date.today().year - rules.youngest and last - first >= rules.span


def _words(name: str) -> list[str]:
    return [w.casefold().rstrip("0123456789") for w in gm.words_of(name)]


def _explicit(column: str, settings: Any) -> bool:
    """A column whose name says it holds a person's name (not a bare "name", which a thing has too)."""
    return bool(gm._name_parts(column) & (settings.person_name_words - settings.name_words))  # noqa: SLF001


def _own_name(table: str, column: str, settings: Any) -> bool:
    """"name", "title", "school_name" of the table "school": the name of the thing one row is."""
    words = set(_words(column))
    said = set(_words(table))
    said |= {form for word in said for form in gm._other_number(word, settings.plural_endings)}  # noqa: SLF001
    if not words or _explicit(column, settings) or not words & (settings.name_words | said):
        return False
    return words - settings.name_words <= said


def _year(value: Any) -> int | None:
    text = str(value)[:4]
    return int(text) if len(text) == 4 and text.isdigit() else None


def _position(first: Any, second: Any, rules: _Rules) -> bool:
    """Two numbers side by side that can only be a place on the globe: both fractions with many decimals, within its ends."""
    found = []
    for column in (first, second):
        ends = [gm._as_number(column.min_value), gm._as_number(column.max_value)]  # noqa: SLF001
        if None in ends:
            return False
        decimals = max(len(repr(float(end)).partition(".")[2].rstrip("0")) for end in ends)
        found.append((max(map(abs, ends)), decimals))  # type: ignore[arg-type]
    return (all(decimals >= rules.decimals for _, decimals in found)
            and min(top for top, _ in found) <= _LATITUDE and max(top for top, _ in found) <= _LONGITUDE)


def _date_parts(columns: Sequence[Any], rules: _Rules) -> list[list[str]]:
    """A date stored as separate numbers: neighbours of which one is a year, one a month and possibly one a day."""
    def kind(column: Any) -> str:
        low, high = gm._as_number(column.min_value), gm._as_number(column.max_value)  # noqa: SLF001
        if low is None or high is None or low != int(low) or high != int(high):
            return ""
        if rules.oldest <= low and high <= _dt.date.today().year:
            return "year"
        return "month" if 1 <= low and high <= _MONTH else "day" if 1 <= low and high <= _DAY else ""

    kinds = [kind(c) for c in columns]
    out = []
    for at, found in enumerate(kinds):
        if found != "year":
            continue
        run = [at]
        for step in (1, -1):
            beside = at + step
            while 0 <= beside < len(kinds) and kinds[beside] in ("month", "day"):
                run.append(beside)
                beside += step
        if any(kinds[i] == "month" for i in run):
            out.append([columns[i].name for i in run])
    return out


def _person_parts(t: Any, kinds: Mapping[str, set[str]], settings: Any, rules: _Rules) -> set[str]:
    """Columns of a table of persons that identify by where they stand: birth and death dates and their parts, positions."""
    found: set[str] = set()
    named = {c.name for c in t.columns if gm.is_personal(c.name, settings, "")}
    born = {c.name: _year(c.min_value) for c in t.columns if _born(c, rules)}
    if born:  # a date that starts long after the earliest birthday-like one is a start, not a birthday
        earliest = min(born.values())  # type: ignore[type-var]
        found |= {name for name, first in born.items() if first < earliest + rules.later or name in named}  # type: ignore[operator]
    for place, c in enumerate(t.columns):
        beside = [t.columns[i] for i in (place - 1, place + 1) if 0 <= i < len(t.columns)]
        sparse = c.fill_rate is not None and c.fill_rate < 1 - rules.share
        if sparse and _year(c.min_value) and any(b.name in found and b.name in born for b in beside):
            found.add(c.name)  # beside the birthday and mostly empty: the day of death
        if place + 1 < len(t.columns) and _position(c, t.columns[place + 1], rules):
            found |= {c.name, t.columns[place + 1].name}
    for run in _date_parts(t.columns, rules):
        years = [c for c in t.columns if c.name in run and (_year(c.min_value) or 0) >= rules.oldest]
        old = any(_born(c, rules) for c in years)
        if old or named & set(run):
            found |= set(run)  # all parts together
    return found


def _rows(t: Any) -> int:
    return (t.row_count if t.row_count is not None else t.rows_seen) or 0


def judge(tables: Sequence[Any], values: Mapping[tuple[str, str, str], Sequence[Any]], links: Sequence[tuple[Any, Any]],
          service: ConfigService, read: Callable[[Any, Sequence[str], int], Sequence[Mapping[str, Any]]] | None = None) -> None:
    """Writes `ColumnInfo.person`, `.crowd`, `.cleared`, `.looks` and `TableInfo.persons`. `links`: ((schema, table, column),
    (schema, table, column)) child to parent, as the database declares them. `read(table, columns, top)`: rows of a table, only to
    compare names at this Build; nothing of them is kept."""
    rules, settings = _Rules(service), gm.Settings.read(service)
    at = {(t.schema_name, t.name): t for t in tables}
    keys = {(*place, c) for place, t in at.items() for c in t.primary_key}
    sides = {side for link in links for side in link}
    keys |= sides
    kinds = {(*place, c.name): _kinds(values.get((*place, c.name), ()), rules) for place, t in at.items() for c in t.columns}
    for key in keys & set(kinds):
        kinds[key].discard(PHONE)  # a key of digits with a leading zero is a code, not a phone number
    persons: set[tuple[str, str]] = set()
    things: dict[tuple[str, str], set[str]] = {}  # a thing or a place: the columns that are a responsible person's
    for place, t in at.items():
        rows = _rows(t)
        own = {c.name: kinds[(*place, c.name)] for c in t.columns}
        by_name = (gm.about_persons(t.name, settings)
                   or bool(t.comment and gm.names_one_of(re.sub(r"\W+", "_", t.comment), settings.person_tables, settings)))
        born = any(_born(c, rules) for c in t.columns)
        distinct = {c.name: (c.distinct_count or 0) >= rules.distinct * rows and rows >= rules.few for c in t.columns}
        titles = {c.name for c in t.columns if _own_name(t.name, c.name, settings) and rows >= rules.few  # among the rows that say it
                  and (c.distinct_count or 0) >= rules.distinct * rows * (c.fill_rate if c.fill_rate is not None else 1)}
        single = [c.name for c in t.columns if NAME_LIKE in own[c.name] and distinct[c.name] and c.name not in titles]
        pair = [c.name for c in t.columns if _explicit(c.name, settings)]
        stemmed = [c.name for c in t.columns if NAME_LIKE in own[c.name] and c.name not in titles and (c.distinct_count or 0) >= rules.few]
        stemmed = [n for n in stemmed if any(set(_words(n)) & set(_words(m)) for m in stemmed if m != n)]  # keeper_a, keeper_b
        pair = pair if len(pair) >= 2 else stemmed if len(stemmed) >= 2 else single if len(single) >= 2 else []
        looks_named = any(own[name] & {FULL_NAME, NAME_LIKE} for name in titles)
        lookup = gm.names_one_of(t.name, settings.lookup_words, settings) and not born \
            and not any(k & {MAIL, PHONE} for k in own.values()) and len(pair) < 2
        if not by_name and (lookup or (titles and (pair or not (looks_named or born)))):
            stems = {w for name in pair for w in _words(name)} - settings.name_words - settings.person_name_words - {""}
            stems = {w for w in stems if len(w) > 1}
            held = set(pair) | {c.name for c in t.columns if c.name not in titles
                                and (_explicit(c.name, settings) or set(_words(c.name)) & stems
                                     or (pair and FULL_NAME in own[c.name]))}
            near = {i + step for i, c in enumerate(t.columns) if c.name in pair for step in (-1, 1)}
            held |= {c.name for i, c in enumerate(t.columns)
                     if i in near and c.name not in titles and (own[c.name] & {MAIL, PHONE, FULL_NAME}
                                                               or (NAME_LIKE in own[c.name] and distinct[c.name]))}
            things[place] = held
            continue
        named = [k for k in own.values() if k & {FULL_NAME, NAME_LIKE}]
        # one column such as a mail beside codes makes no person: a name, a birthday or a second such column is needed
        identity = sum(bool(gm._name_parts(c.name) & (settings.identity_words - settings.address_words)) for c in t.columns)  # noqa: SLF001
        if (by_name or (identity and (named or born or identity >= 2))
                or (named and any(k & {MAIL, PHONE} for k in own.values())) or (named and born) or len(single) >= 2):
            persons.add(place)
    by_name = {place for place, t in at.items() if gm.about_persons(t.name, settings)}
    for a, b in links:
        child = at.get(a[:2])
        if (child is not None and a[:2] in persons and a[:2] not in by_name and b[:2] in persons and a[:2] != b[:2]
                and child.primary_key != (a[2],) and not any(_born(c, rules) for c in child.columns)
                and sum(_explicit(c.name, settings) for c in child.columns) < 2):
            persons.discard(a[:2])
    one_to_one = [(a[:2], b[:2]) for a, b in links
                  if a[:2] in at and b[:2] in at and at[a[:2]].primary_key == (a[2],)]
    for a, b in one_to_one:  # a table that shares its key with a thing is about that thing, unless it names persons itself
        child = at[a]
        if (b in things and a in persons and a not in by_name and sum(_explicit(c.name, settings) for c in child.columns) < 2
                and not any(_born(c, rules) or kinds[(*a, c.name)] & {MAIL, PHONE} for c in child.columns)):
            persons.discard(a)
            things[a] = set()
    while True:  # a table that shares its key with a person table is one too
        more = {x for a, b in one_to_one for x, y in ((a, b), (b, a)) if y in persons and x not in persons and x not in things}
        if not more:
            break
        persons |= more
    for place, t in at.items():
        rows = _rows(t)
        used = max((_rows(at[a[:2]]) for a, b in links if b[:2] == place and a[:2] in at), default=0)
        category = rows <= rules.list_max or used >= rules.repeat * rows
        person, thing = place in persons, place in things
        t.persons = person
        parts = _person_parts(t, {c.name: kinds[(*place, c.name)] for c in t.columns}, settings, rules) if person else set()
        names = {i for i, c in enumerate(t.columns)
                 if _explicit(c.name, settings) or kinds[(*place, c.name)] & {FULL_NAME, NAME_LIKE}
                 and (c.distinct_count or 0) >= rules.distinct * rows}
        for i, c in enumerate(t.columns):
            low, high = gm._as_number(c.min_value), gm._as_number(c.max_value)  # noqa: SLF001
            c.negative = low is not None and low < 0
            c.running = bool(rows) and c.distinct_count == rows and low is not None and high is not None and high - low + 1 == rows
            key = (*place, c.name)
            found, distinct_count = kinds[key], c.distinct_count
            small = distinct_count is not None and 0 < distinct_count <= rules.list_max and rows >= distinct_count * rules.repeat
            shared = bool(distinct_count) and rows >= distinct_count * rules.repeat
            texts = [v.strip() for v in values.get(key, ()) if isinstance(v, str) and v.strip()]
            text = bool(texts) and not c.type_inferred and not c.date_form and gm.base_type(c.type_name) not in settings.time_types
            c.looks = _looks(values.get(key, ()), rows, distinct_count or 0, rules) if text else ""
            # a key is a code, not a person, unless its values read like names
            code = key in keys and FULL_NAME not in found and not (
                NAME_LIKE in found and any(isinstance(v, str) and not v.isupper() for v in values.get(key, ())))
            why = next((k for k in (MAIL, PHONE) if k in found), "") or (WEB if WEB in found and not thing else "")
            if not why and c.name in parts:
                why = POSITION if not (_year(c.min_value) or gm._name_parts(c.name)) else BIRTH  # noqa: SLF001
            if not why and thing:
                if c.name in things[place]:
                    why = NAME_PART
                else:
                    c.cleared = True  # only the responsible person's columns: the rest is about the thing
                    if text and FREE_TEXT in found:
                        why, c.cleared = FREE_TEXT, False
            elif not why and person:
                # a part of a name stands beside the names and is short (a title, a suffix), however few the values are
                pair_beside = any(set(two) <= names for two in ((i - 2, i - 1), (i - 1, i + 1), (i + 1, i + 2)))
                few = small or (shared and bool(distinct_count) and distinct_count <= rules.list_max)
                part = text and pair_beside and few and max(map(len, texts)) <= rules.part and not code
                repeats = bool(distinct_count) and distinct_count <= rules.distinct * rows
                # one of two name columns in a language nobody listed: many different words beside another such column
                beside_names = bool(found & {NAME_LIKE, FULL_NAME}) and (distinct_count or 0) > rules.list_max and any(
                    0 <= j < len(t.columns) and j in names and not _explicit(t.columns[j].name, settings) for j in (i - 1, i + 1))
                if part or (text and (_explicit(c.name, settings) or FULL_NAME in found) and not code):
                    why = NAME_PART
                elif text and FREE_TEXT in found:
                    why = FREE_TEXT
                elif repeats and not beside_names and not gm._has(c.name, settings.personal_words):  # noqa: SLF001 - a place, category, status
                    c.crowd = c.cleared = True
                elif text and not code and not small:
                    why = PERSON_TABLE
            elif not why and text and not code and not small:
                if FREE_TEXT in found:
                    why = FREE_TEXT
                elif FULL_NAME in found and not _own_name(t.name, c.name, settings):
                    why = FULL_NAME
                elif NAME_LIKE in found and not category and not _own_name(t.name, c.name, settings) \
                        and (distinct_count or 0) >= rules.distinct * rows and rows >= rules.few:
                    why = NAME_LIKE
            if not why and c.bad_values and c.bad_values > (1 - rules.share) * (c.bad_values + len(values.get(key, ()))):
                why, c.cleared, c.crowd = UNREADABLE, False, False
            if not why and key in sides and gm.is_coded(c.name, settings) and not found & {FULL_NAME, NAME_LIKE}:
                c.cleared = True  # a link's id is used for links and counts: nothing about it to ask
            c.person = why
    if read is not None:
        _copied(at, persons, things, values, keys, settings, rules, read)


def _tokens(text: str) -> list[str]:
    return [w for w in re.split(r"[\W\d_]+", text.casefold()) if w]


def _copied(at: Mapping[tuple[str, str], Any], persons: set[tuple[str, str]], things: Mapping[tuple[str, str], set[str]],
            values: Mapping[tuple[str, str, str], Sequence[Any]], keys: set[tuple[str, str, str]], settings: Any, rules: _Rules,
            read: Callable[[Any, Sequence[str], int], Sequence[Mapping[str, Any]]]) -> None:
    """A person's shown name copied into another table: its values are the names of a person table. Only counted, never kept."""
    whole: set[str] = set()
    words: set[str] = set()
    blind = False
    for place in persons | set(things):
        t = at[place]
        held = [c.name for c in t.columns if c.person and (_explicit(c.name, settings) or (
            place in persons and (set(_words(c.name)) & settings.name_words
                                  or _kinds(values.get((*place, c.name), ()), rules) & {FULL_NAME, NAME_LIKE}))
            or place in things and c.name in things[place])]
        held = [n for n in held if not next(c for c in t.columns if c.name == n).crowd]
        if not held:
            continue
        try:
            found = list(read(t, held, rules.compare))
        except (EgressBlockedError, discovery._BudgetExhausted):  # noqa: SLF001
            raise
        except Exception:  # noqa: BLE001 - names that cannot be compared: what reads like a name elsewhere is protected
            blind, found = True, []
        for row in found:
            said = [str(row[n]).strip() for n in held
                    if isinstance(row.get(n), str) and not isinstance(row[n], Unreadable) and str(row[n]).strip()]
            whole |= {s.casefold() for s in said}
            words |= {w for s in said for w in _tokens(s) if len(w) > 1}
    if not whole and not blind:
        return
    for place, t in at.items():
        if place in persons:
            continue
        for c in t.columns:
            texts = [v.strip() for v in values.get((*place, c.name), ()) if isinstance(v, str) and v.strip()]
            if c.person or (*place, c.name) in keys or len(set(texts)) < rules.few:
                continue
            hits = 0
            for text in texts:
                parts = _tokens(text)
                long = [w for w in parts if len(w) > 1]
                hits += text.casefold() in whole or (len(parts) > 1 and bool(long) and all(w in words for w in long))
            looks_named = blind and _kinds(texts, rules) & {FULL_NAME, NAME_LIKE}
            if hits >= rules.share * len(texts) or looks_named:
                c.person, c.cleared, c.crowd = COPIED, False, False
