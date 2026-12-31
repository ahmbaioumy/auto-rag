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

from autorag.engine import column_model, discovery
from autorag.engine import generated_measures as gm
from autorag.engine import metric_guards as mg
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressBlockedError
from autorag.engine.sql_connector import Unreadable

MAIL, WEB, PHONE, FREE_TEXT, PERSON_TABLE, FULL_NAME, NAME_LIKE, BIRTH, POSITION, COPIED = (
    "mail", "web", "phone", "free_text", "person_table", "full_name", "name_like", "birth", "position", "copied_name")
UNREADABLE = "unreadable"  # too few values could be read to say it is not about a person
NAME_PART = "name_part"  # certainly a part of a person's name: protected, never asked
ACCOUNT, RARE_DATE = "account", "rare_date"  # an account or web identity; a date filled in few rows (may be a death)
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
        self.year_digits = int(get("date_year_digits"))
        self.year_words = frozenset(str(w).casefold() for w in get("date_year_words"))
        self.sentence = int(get("person_sentence_words"))
        self.varied = float(get("person_account_distinct_share"))
        self.account = re.compile(str(get("person_account_pattern")))
        self.date_text = re.compile(str(get("person_date_pattern")))
        self.rise = float(get("running_total_rise_share"))
        self.ref_words = frozenset(str(w).casefold() for w in get("person_reference_words"))
        self.span = int(get("person_birth_span_years"))
        self.part, self.compare = int(get("person_name_part_length")), int(get("person_compare_rows"))
        self.key_rows = int(get("person_key_rows"))
        self.periods = frozenset(str(w).casefold() for w in (*get("period_words"), *get("running_order_words"))) | self.year_words
        self.decimals, self.later = int(get("person_coordinate_decimals")), int(get("person_start_after_birth_years"))
        self.group_share, self.group_length = float(get("group_distinct_share")), int(get("group_max_length"))
        self.facts = frozenset(str(w).casefold() for w in get("person_fact_words"))
        self.roles = frozenset(str(w).casefold() for w in get("person_role_words"))
        self.groups = frozenset(str(w).casefold() for w in get("open_group_words"))
        self.never = frozenset(str(w).casefold() for w in get("person_group_never_words"))
        asked = service.engine_setting("answer", "question_plan_words")["personal"]  # email, phone, pin ...
        self.asked = frozenset(str(w).casefold().replace("-", "").replace(" ", "") for w in asked)
        self.posts = frozenset(str(w).casefold() for w in get("person_post_words")) | self.roles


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


def _protected_words(settings: Any, rules: _Rules) -> frozenset[str]:
    """Every word of every protected list (who a person is, where they live, pay, birth, health, facts of one person, a
    person in a role): THE one list of words that keep a column closed whatever else its name says."""
    return frozenset(settings.identity_words | settings.personal_words | settings.person_name_words
                     | rules.facts | rules.roles | rules.never | rules.asked)


def _group_column(name: str, settings: Any, rules: _Rules) -> bool:
    """A column whose LAST word says it holds a group ("marital status") and no word of it stands in a protected list."""
    words = _words(name)
    return bool(words) and words[-1] in rules.groups and not gm._name_parts(name) & _protected_words(settings, rules)  # noqa: SLF001


def _surely_a_thing(table: str, columns: Sequence[str], settings: Any) -> bool:
    """A table that was not read is no person only when its name says a thing and none of its declared columns, which the
    source must tell, says anything of a person."""
    return (bool(columns) and gm.names_one_of(table, settings.thing_words | settings.lookup_words, settings)
            and not gm.about_persons(table, settings)
            and not any(gm.is_personal(c, settings, table) or _explicit(c, settings) for c in columns))


def _near_persons(at: Mapping[tuple[str, str], Any], persons: set[tuple[str, str]],
                  links: Sequence[tuple[tuple[str, str], tuple[str, str]]], told: Mapping[tuple[str, str], Sequence[str]],
                  settings: Any) -> set[tuple[str, str]]:
    """Tables whose rows belong to a person without being one: by a declared link, also over another such table, or by a
    column named like a key of persons ("patient_id") where no key is declared. The target of a declared key need not have
    been read: it counts unless it is surely a thing."""
    named = {place for place, t in at.items() for c in t.columns
             if _words(c.name)[-1:] and _words(c.name)[-1] in settings.key_words
             and c.name not in t.primary_key and gm.about_persons(c.name, settings)}
    fold = lambda place: (place[0].casefold(), place[1].casefold())  # noqa: E731 - SQLite keys ignore case
    read = {fold(place) for place in at}
    columns = {fold(place): held for place, held in told.items()}
    pairs = [(fold(child), fold(parent)) for child, parent in links]
    unread = {parent for _, parent in pairs
              if parent not in read and not _surely_a_thing(parent[1], columns.get(parent, ()), settings)}
    reached = {fold(place) for place in persons | named} | unread
    while more := {child for child, parent in pairs if parent in reached} - reached:
        reached |= more
    return {place for place in at if fold(place) in reached} - persons


def _sensitive(name: str, key: bool, settings: Any, rules: _Rules) -> bool:
    """A word of health, birth, religion, origin or disability (`person_group_never_words`) or of pay (`personal_words`)."""
    words = _words(name)
    pointer = key or bool(words) and words[-1] in settings.key_words
    parts = gm._name_parts(name)  # noqa: SLF001
    return bool(_not_a_band(parts, parts & (rules.never if pointer else rules.never | settings.personal_words), settings))


def _not_a_band(parts: set[str], hit: set[str], settings: Any) -> set[str]:
    """A band of ages ("age class") is a group, not one person's age: the same reading as `gm.says_personal`."""
    return hit - settings.age_words if parts & settings.age_words and parts & settings.band_words else hit


def _protected(name: str, key: bool, settings: Any, rules: _Rules, of_persons: bool = True) -> bool:
    """Whether a word of a protected list stands in the name. A key ("user_id") only points at a row, unless its words say
    birth or health (`person_group_never_words`): then it is closed like any other column."""
    parts = gm._name_parts(name)  # noqa: SLF001
    words = _words(name)
    pointer = key or bool(words) and words[-1] in settings.key_words
    hit = _not_a_band(parts, parts & (rules.never if pointer else _protected_words(settings, rules)), settings)
    # "item name" in a table that is not called after persons names a thing: the bare word "name" says nothing there
    thing = not of_persons and parts & settings.person_thing_words and hit <= parts & settings.person_name_words & {"name"}
    return bool(hit) and not thing


def _says_who(column: str, rules: _Rules, settings: Any) -> bool:
    """"technician", "courier_name", "checked_by", never "contact_method": the column is called by what a person does.
    The word that counts is the last one, the words for a name aside."""
    words = [w for w in (re.sub(r"\d", "", w).casefold() for w in gm.words_of(column)) if w]
    head = next((w for w in reversed(words) if w not in settings.person_name_words), "")
    return head in rules.posts | settings.person_tables


def _read_like_names(values: Sequence[str], rules: _Rules) -> bool:
    """One to three words, each begun with a capital. The different values are counted: three persons who each come back twenty
    times would else look like one word shared by many. Codes written in capitals are no names."""
    different = [w for w in (v.replace(",", " ").split() for v in set(values)) if w]
    named = [w for w in different if len(w) <= 3 and all(_name_word(x) for x in w) and not all(x.isupper() for x in w)]
    return bool(different) and len(named) >= rules.share * len(different)


def _names_by_content(column: str, table: str, values: Sequence[str], rules: _Rules, settings: Any) -> bool:
    """Full names of persons that only the values tell (the column is called anything): several different values, nearly all
    two or three words each begun with a capital, no word common to many of them ("Night Shift", "City Hospital"). A column
    called after a thing, a place or a group, or the table's own name column, holds no persons."""
    from autorag.engine import table_judgment as tj  # late: it imports generated_measures

    different = sorted(set(values))
    if len(different) < rules.repeat or tj._own_name(table, column, settings) or gm._name_parts(column) & (  # noqa: SLF001
            settings.thing_words | settings.lookup_words | settings.person_thing_words | settings.person_group_words
            | settings.person_open_words):
        return False
    words = [v.replace(",", " ").split() for v in different]
    named = [w for w in words if 2 <= len(w) <= 3 and all(_name_word(x) and not x.isupper() for x in w)]
    if len(named) < rules.share * len(different):
        return False
    top = Counter(w.casefold() for split in words for w in set(split)).most_common(1)[0][1]
    return top < 2 or top < rules.shared * len(different)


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


def _year(value: Any) -> int | None:
    text = str(value)[:4]
    return int(text) if len(text) == 4 and text.isdigit() else None


def _day_number(value: Any, rules: _Rules) -> bool:
    """A whole number that is a day written as yyyymmdd."""
    try:
        day = _dt.datetime.strptime(str(value), "%Y%m%d").date()
    except ValueError:
        return False
    return day.strftime("%Y%m%d") == str(value) and rules.oldest <= day.year <= _dt.date.today().year + rules.youngest


def _year_number(value: Any, rules: _Rules) -> bool:
    """A whole number in the configured calendar-year range, measured as a year-only date."""
    number = gm._as_number(value)  # noqa: SLF001
    text = str(value)
    return (number is not None and rules.oldest <= number <= _dt.date.today().year and number == int(number)
            and len(text) == rules.year_digits and text.isdigit())


def _measure_rows(at: Mapping[tuple[str, str], Any], links: Sequence[tuple[Any, Any]], settings: Any, rules: _Rules,
                  read: Callable[[Any, Sequence[str], int], Sequence[Mapping[str, Any]]]) -> None:
    """One read per table with dates: which date is never later than the others (when it happened), and which number only
    grows per thing (a running total). Only the two answers are kept."""
    def dated(t: Any) -> list[str]:
        return [c.name for c in t.columns if not c.sensitive and not c.unreadable and not c.person
                and (gm.base_type(c.type_name) in settings.time_types or c.looks == gm.DATE_NUMBER)
                and not _born(c, rules) and not gm._name_parts(c.name) & settings.bookkeeping_words]  # noqa: SLF001

    def rows_of(t: Any, names: Sequence[str]) -> list[Mapping[str, Any]] | None:
        try:
            return list(read(t, list(names), rules.compare))
        except EgressBlockedError:
            raise
        except discovery._BudgetExhausted:  # noqa: SLF001 - these facts are extra: without them nothing is claimed
            raise
        except Exception:  # noqa: BLE001
            return None

    stamp = lambda v: re.sub(r"\D", "", str(v))  # noqa: E731
    try:
        for place, t in at.items():
            dates = dated(t)
            linked_here = [a[2] for a, _ in links if a[:2] == place]
            via, order = "", {}
            for a, b in links if not dates else ():  # no date of its own: the order is the one of the table it points to
                parent = at.get(b[:2])
                if a[:2] != place or parent is None or b[:2] == place or len(dated(parent)) != 1:
                    continue
                day = dated(parent)[0]
                found = rows_of(parent, [b[2], day])
                if found:
                    via = a[2]
                    order = {str(r.get(b[2])): stamp(r[day]) for r in found if r.get(day) is not None}
                    break
            things = [c for c in (t.primary_key or linked_here) if c not in dates]
            others = [c for c in linked_here if c not in dates and c != via]
            if others and (via or len(t.primary_key) == 1 and t.primary_key[0] not in linked_here):
                things = others  # a row number is no thing: the running total is kept per linked member
            numbers = [c.name for c in t.columns if not c.sensitive and not c.unreadable and not c.person
                       and c.name not in things and c.name not in dates and c.name not in linked_here
                       and c.name not in t.primary_key and mg.is_numeric_type(c.type_name)
                       and not gm.is_coded(c.name, settings)]
            running = next((c.name for c in t.columns if c.running), "") if not dates and not via else ""
            # who a total may start again for: a link, a part of the key, or a repeating reference
            periods = [c.name for c in t.columns if not (dates or via or running) and not c.sensitive and not c.unreadable
                       and not c.person and gm._name_parts(c.name) & rules.periods]  # noqa: SLF001
            members = [c.name for c in t.columns if c.name not in periods and c.name not in dates and c.name != via and c.distinct_count
                       and c.distinct_count * rules.repeat <= (t.row_count or 0)
                       and (c.name in linked_here or c.name in t.primary_key
                            or gm._name_parts(c.name) & rules.ref_words)]  # noqa: SLF001
            plain = [c.name for c in t.columns if not c.sensitive and not c.unreadable and not c.person
                     and c.name not in periods and c.name not in members and c.name not in dates and c.name not in linked_here
                     and c.name not in t.primary_key and c.name != running and mg.is_numeric_type(c.type_name)
                     and not gm.is_coded(c.name, settings)]
            if not (dates or via or running or periods) or not (len(dates) > 1 or plain):
                continue
            rows = rows_of(t, [*dict.fromkeys((*things, *members, *dates, *([via] if via else []),
                                               *([running] if running else []), *periods, *numbers, *plain))])
            if rows is None:
                continue
            for name in dates if len(dates) > 1 else ():
                pairs = [(stamp(r[name]), stamp(r[other])) for r in rows for other in dates
                         if other != name and r.get(name) is not None and r.get(other) is not None]
                cut = [(a[:len(b)], b[:len(a)]) for a, b in pairs]
                if cut and all(a <= b for a, b in cut) and any(a < b for a, b in cut):
                    next(c for c in t.columns if c.name == name).first_date = True
            if not via and not running and not periods and len(dates) != 1:
                continue
            at_period = lambda r, key: None if r.get(key) is None else (  # noqa: E731
                gm._as_number(r[key]) if mg.is_numeric_type(kinds_of[key]) else str(r[key]))  # noqa: B023, SLF001
            kinds_of = {c.name: c.type_name for c in t.columns}
            orders: list[tuple[Any, list[tuple[str, ...]]]] = []
            if via:
                when = lambda r: order.get(str(r.get(via)))  # noqa: E731
            elif running:
                when = lambda r, key=running: gm._as_number(r.get(key))  # noqa: E731, SLF001
            elif dates:
                when = lambda r, day=dates[0]: None if r.get(day) is None else stamp(r[day])  # noqa: E731
            groups = [*([tuple(things)] if things and things != [running] else []), *((m,) for m in members)]
            if via or running or dates:
                orders = [(when, groups)]
            else:  # one period orders the rows of a member, alone or inside another period
                orders = [(lambda r, key=key: at_period(r, key),
                           [*((m,) for m in members), *((m, p) for m in members for p in periods if p != key)])
                          for key in periods]
            for number in plain:
                for when, group in ((when, group) for when, groups in orders for group in groups):
                    if number in group:
                        continue
                    series: dict[tuple[str, ...], list[tuple[Any, float]]] = {}
                    for r in rows:
                        value = gm._as_number(r.get(number))  # noqa: SLF001
                        if value is not None and when(r) is not None:
                            series.setdefault(tuple(str(r.get(k)) for k in group), []).append((when(r), value))
                    steps = [(a, b) for found in series.values()
                             for (_, a), (_, b) in zip(sorted(found), sorted(found)[1:])]
                    rises = sum(b > a for a, b in steps)
                    falls = [(a, b) for a, b in steps if b < a]
                    # never falls, or it falls seldom and then back to the start: a total that starts again
                    once = all(len({w for w, _ in found}) == len(found) for found in series.values())  # one row a period
                    if (rises >= rules.few and (not falls or once and len(falls) <= (1 - rules.rise) * (rises + len(falls))
                                                and all(2 * b <= a for a, b in falls))):
                        next(c for c in t.columns if c.name == number).cumulative = True
                        break
    except discovery._BudgetExhausted:  # noqa: SLF001
        return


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


def judge(tables: Sequence[Any], values: Mapping[tuple[str, str, str], Sequence[Any]], links: Sequence[tuple[Any, Any]],
          service: ConfigService, read: Callable[[Any, Sequence[str], int], Sequence[Mapping[str, Any]]] | None = None,
          declared: Sequence[tuple[tuple[str, str], tuple[str, str]]] = (),
          told: Mapping[tuple[str, str], Sequence[str]] | None = None) -> None:
    """Writes `ColumnInfo.person`, `.crowd`, `.cleared`, `.looks` and `TableInfo.persons`. `links`: ((schema, table, column),
    (schema, table, column)) child to parent, as the database declares them. `declared`: (child table, parent table) of EVERY
    declared key, also of one whose parent was not read; `told`: the column names the source declares, per table. `read(table, columns, top)`: rows of a table, only to
    compare names at this Build; nothing of them is kept. What one row is: `table_judgment` (`structure`, `linked`, `judge`); this
    function collects the evidence and says which values of a column identify a person."""
    from autorag.engine import table_judgment as tj  # late: it imports generated_measures

    rules, settings = _Rules(service), gm.Settings.read(service)
    at = {(t.schema_name, t.name): t for t in tables}
    keys = {(*place, c) for place, t in at.items() for c in t.primary_key}
    keys |= {side for link in links for side in link}
    if read is not None:
        _empty_is_empty(at, values, rules, read)
    kinds = {(*place, c.name): _kinds(values.get((*place, c.name), ()), rules) for place, t in at.items() for c in t.columns}
    def collect(place: tuple[str, str]) -> dict[str, Any]:
        t = at[place]
        positions = {n for one, two in zip(t.columns, t.columns[1:]) if _position(one, two, rules) for n in (one.name, two.name)}
        return tj.collect_facts(
            t, [_edge(a, b, at) for a, b in links], settings=settings,
            value_kinds={c.name: kinds[(*place, c.name)] for c in t.columns},
            birth_columns={c.name for c in t.columns if _born(c, rules)}, position_columns=positions,
            min_value_check_rows=int(service.load().get("auto_build.min_value_check_rows")),
            rules={"few": rules.few, "distinct": rules.distinct, "list_max": rules.list_max})

    facts = {place: collect(place) for place in at}
    verdicts = {place: tj.structure(found, settings=settings) for place, found in facts.items()}
    verdicts = tj.linked(verdicts, facts, {place: t.primary_key for place, t in at.items()}, links, settings=settings)
    persons = {place for place, (shape, _) in verdicts.items() if shape == "persons"}
    things = {place: set(held) for place, (shape, held) in verdicts.items() if shape == "thing"}
    named_links, lying = _pointers(at, persons, links, settings, rules, read) if read is not None else ([], [])
    pointing = [*links, *named_links]
    homes = {b[:2] for a, b in links if a[:2] in persons}  # what a person table points to may say where persons live
    near = _near_persons(at, {p for p, t in at.items() if p in persons or gm.about_persons(t.name, settings)},
                         [(a[:2], b[:2]) for a, b in links] + list(declared), told or {}, settings)
    for place, t in at.items():
        rows = t.row_count or 0
        used = max((at[a[:2]].row_count or 0 for a, b in links if b[:2] == place and a[:2] in at), default=0)
        category = rows <= rules.list_max or used >= rules.repeat * rows
        person, thing = place in persons, place in things
        t.persons = person
        parts = _person_parts(t, {c.name: kinds[(*place, c.name)] for c in t.columns}, settings, rules) if person else set()
        names = {i for i, c in enumerate(t.columns)
                 if _explicit(c.name, settings) or kinds[(*place, c.name)] & {FULL_NAME, NAME_LIKE}
                 and (c.distinct_count or 0) >= rules.distinct * rows}
        # people: a birthday, a part of a person's name, or two columns of names
        people = person and (any(_born(c, rules) or gm._name_parts(c.name) & settings.person_part_words for c in t.columns)  # noqa: SLF001
                             or sum(NAME_LIKE in kinds[(*place, t.columns[i].name)] for i in names) > 1)
        born_here = any(_born(c, rules) for c in t.columns)
        titled = any(tj._own_name(t.name, c.name, settings) for c in t.columns)  # noqa: SLF001 - rows with their own name
        points = (person or any(b[:2] in persons for a, b in pointing if a[:2] == place)
                  or any(_explicit(c.name, settings)
                         or kinds[(*place, c.name)] & {MAIL, PHONE} for c in t.columns))
        for i, c in enumerate(t.columns):
            low, high = gm._as_number(c.min_value), gm._as_number(c.max_value)  # noqa: SLF001
            c.negative = low is not None and low < 0
            c.part_of_one = low is not None and high is not None and low >= 0 and 0 < high <= 1 and any(
                (gm._as_number(v) or 0) % 1 for v in (c.min_value, c.max_value, *values.get((*place, c.name), ())))  # noqa: SLF001
            c.running = bool(rows) and c.distinct_count == rows and low is not None and high is not None and high - low + 1 == rows
            key = (*place, c.name)
            found, distinct_count = kinds[key], c.distinct_count
            small = distinct_count is not None and 0 < distinct_count <= rules.list_max and rows >= distinct_count * rules.repeat
            shared = bool(distinct_count) and rows >= distinct_count * rules.repeat
            texts = [v.strip() for v in values.get(key, ()) if isinstance(v, str) and v.strip()]
            text = bool(texts) and not c.type_inferred and not c.date_form and gm.base_type(c.type_name) not in settings.time_types
            c.looks = _looks(values.get(key, ()), rows, distinct_count or 0, rules) if text else ""
            sample = values.get(key, ())
            if (not text and sample and gm.base_type(c.type_name) not in settings.time_types
                    and (all(_day_number(v, rules) for v in (c.min_value, c.max_value, *sample))
                         or bool(gm._name_parts(c.name) & rules.year_words)  # noqa: SLF001 - else any amount of four digits
                         and all(_year_number(v, rules) for v in (c.min_value, c.max_value, *sample)))):
                c.looks = gm.DATE_NUMBER
            if text:
                varied = bool(distinct_count) and distinct_count > rules.group_share * rows
                odd = max(map(len, texts)) > rules.group_length or found & {MAIL, WEB, FREE_TEXT} or c.looks
                c.unclear = "values" if odd else "varied" if varied else ""
            # a key is a code, not a person, unless its values read like names
            code = key in keys and FULL_NAME not in found and not (
                NAME_LIKE in found and any(isinstance(v, str) and not v.isupper() for v in values.get(key, ())))
            why = next((k for k in (MAIL, PHONE) if k in found), "") or (WEB if WEB in found and not thing else "")
            # a fact about one person, however few its values: birth place, other name, account, comment, day of death
            fact = people and key not in keys and bool(gm._name_parts(c.name) & rules.facts or (  # noqa: SLF001
                born_here and gm.base_type(c.type_name) in settings.time_types and c.fill_rate is not None
                and c.fill_rate < 1 - rules.share))
            if not why and fact:
                why, c.cleared, c.crowd = PERSON_TABLE, False, False
            if not why and c.name in parts:
                why = POSITION if not (_year(c.min_value) or gm._name_parts(c.name)) else BIRTH  # noqa: SLF001
            # a postal code, fax or street of persons, or of the addresses a person table points at, is contact data: never lifted
            contact = bool(gm._name_parts(c.name) & settings.identity_words)  # noqa: SLF001
            if not why and thing:
                # an address has no name of its own; a shop or a school has one, and its postcode is nobody's
                nameless = not any(set(_words(n.name)) & settings.name_words for n in t.columns)
                if c.name in things[place]:
                    why = NAME_PART
                elif (text and FULL_NAME in found and gm._name_parts(c.name) & rules.roles  # noqa: SLF001
                      and (distinct_count or 0) >= rules.few):
                    why = FULL_NAME
                else:
                    c.cleared = not (contact and place in homes and nameless)  # only the responsible person's columns: the rest is about the thing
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
                elif repeats and not contact and not beside_names and not gm._has(c.name, settings.personal_words):  # noqa: SLF001 - a place, category, status
                    c.crowd = c.cleared = True
                elif text and not code and not small:
                    why = PERSON_TABLE
            elif not why and text and not code and not small:
                if FREE_TEXT in found:
                    why = FREE_TEXT
                elif FULL_NAME in found and not tj._own_name(t.name, c.name, settings):
                    why = FULL_NAME
                elif NAME_LIKE in found and not category and not titled \
                        and (distinct_count or 0) >= rules.distinct * rows and rows >= rules.few:
                    why = NAME_LIKE
            if not why and c.bad_values and c.bad_values > (1 - rules.share) * (c.bad_values + len(values.get(key, ()))):
                why, c.cleared, c.crowd = UNREADABLE, False, False
            said = [v.strip() for v in values.get(key, ()) if isinstance(v, str) and v.strip()]
            more = "" if why or key in keys else _more(c, said, text, rows, person, points, category, settings, rules)
            if more:
                why, c.cleared, c.crowd = more, False, False
            # a few names, each in many rows (who did it), are persons all the same: closed until the admin opens them
            if not why and text and key not in keys and _says_who(c.name, rules, settings) and _read_like_names(said, rules):
                why, c.cleared, c.crowd = FULL_NAME if any(len(v.split()) > 1 for v in said) else NAME_LIKE, False, False
            elif not why and text and shared and key not in keys and _names_by_content(c.name, t.name, said, rules, settings):
                why, c.cleared, c.crowd = FULL_NAME, False, False
            # count31: a group of many persons that only its place beside the names closed: groups and filters of totals only
            if (why in ("", PERSON_TABLE) and text and shared and key not in keys and not found & {MAIL, PHONE, FREE_TEXT}
                    and _group_column(c.name, settings, rules)
                    and gm.is_personal(c.name, settings, t.name, bool(why), c.cleared)):
                why, c.cleared, c.crowd = "", True, True
            # count33: THE last gate, nothing that clears may come after it: in a table about people a word of any protected
            # list keeps the column closed however often its values repeat; only the admin opens it
            if (person or gm.about_persons(t.name, settings)) and _protected(
                    c.name, (*place, c.name) in keys, settings, rules, gm.about_persons(t.name, settings)):
                why, c.cleared, c.crowd = why or PERSON_TABLE, False, False
            # count34: the same in a table that only links to a person, for health, birth, religion, origin and pay
            elif place in near and _sensitive(c.name, (*place, c.name) in keys, settings, rules):
                why, c.cleared, c.crowd = why or PERSON_TABLE, False, False
            c.person = why
    if read is not None:
        _stand_ins(at, [*pointing, *lying], persons, keys, rules, read)
        _copied(at, persons, things, values, keys, settings, rules, read)
        _measure_rows(at, links, settings, rules, read)
    column_model.gather(at, values, persons, pointing, keys, service, read)  # only notes what the model may be asked
    for place, t in at.items():  # judged on everything measured; it names exactly what `is_personal` refuses every reader
        t.table_facts = collect(place)
        t.table_judgment = tj.judge(t.table_facts, settings=settings, verdict=verdicts[place])
        judged_protected = set(t.table_judgment.get("protect_columns") or ())
        for c in t.columns:
            if c.name in judged_protected and not gm.is_personal(c.name, settings, t.name, c.about_a_person, c.cleared):
                c.person = c.person or PERSON_TABLE
                c.cleared = False
                c.crowd = False
        t.table_judgment["protect_columns"] = sorted(
            judged_protected | {c.name for c in t.columns
                                if gm.is_personal(c.name, settings, t.name, c.about_a_person, c.cleared)})
        t.table_judgment["protection_reasons"] = {
            c.name: list(dict.fromkeys([
                *(str(c.person).split() if c.person else []),
                *( ["sensitive_value"] if c.sensitive else [] ),
                *( ["personal_column_name"] if gm.is_personal(c.name, settings, t.name) else [] ),
            ] or ["uncertain_personal_meaning"]))
            for c in t.columns if c.name in t.table_judgment["protect_columns"]
        }


def _empty_is_empty(at: Mapping[tuple[str, str], Any], values: Any, rules: _Rules,
                    read: Callable[[Any, Sequence[str], int], Sequence[Mapping[str, Any]]]) -> None:
    """An empty text says nothing, as NULL does: the values, the filled share and the different values without it."""
    for place, t in at.items():
        blank = [c for c in t.columns if not c.sensitive and not c.unreadable
                 and any(isinstance(v, str) and not v.strip() for v in values.get((*place, c.name), ()))]
        if not blank:
            continue
        try:
            rows = list(read(t, [c.name for c in blank], rules.compare))
        except (EgressBlockedError, discovery._BudgetExhausted):  # noqa: SLF001
            raise
        except Exception:  # noqa: BLE001 - the sample alone is left
            rows = []
        for c in blank:
            key = (*place, c.name)
            filled = [v for r in rows if isinstance(v := r.get(c.name), str) and not isinstance(v, Unreadable) and v.strip()]
            if rows:
                c.fill_rate, c.distinct_count = len(filled) / len(rows), len(set(filled))
                values[key] = filled
            else:
                values[key] = [v for v in values[key] if not isinstance(v, str) or v.strip()]


def _pointers(at: Mapping[tuple[str, str], Any], persons: set[tuple[str, str]], links: Sequence[tuple[Any, Any]],
              settings: Any, rules: _Rules,
              read: Callable[[Any, Sequence[str], int], Sequence[Mapping[str, Any]]]) -> tuple[list, list]:
    """Columns whose values lie in the own key of a person table, declared or not: (same name as that key, other name)."""
    def same_form(value: Any) -> str:
        """One form of an identifier however it is stored: text or number, capitals, blanks around."""
        text = str(value).strip().casefold()
        head, _, tail = text.partition(".")
        return head if head.isdigit() and tail and not tail.strip("0") else text

    def column_values(t: Any, name: str, top: int = rules.compare) -> set[str]:
        try:
            return {form for r in read(t, [name], top) if r.get(name) is not None and (form := same_form(r[name]))}
        except (EgressBlockedError, discovery._BudgetExhausted):  # noqa: SLF001
            raise
        except Exception:  # noqa: BLE001
            return set()

    declared = {a for a, _ in links}
    own: dict[tuple[str, str, str], set[str]] = {}
    for place in persons:
        t = at[place]
        single = list(t.primary_key) if len(t.primary_key) == 1 else [
            c.name for c in t.columns if c.distinct_count == t.row_count and c.fill_rate == 1
            and (gm.base_type(c.type_name) in settings.integer_discount_types
                 or gm._name_parts(c.name) & rules.ref_words)]  # noqa: SLF001 - a text identifier
        for name in single:  # ALL identifiers: a part of them would contain no sample of a long table
            every = min(max(t.row_count or 0, rules.compare), rules.key_rows)
            own[(*place, name)] = column_values(t, name, every)
    telling = {k for k in own if gm._name_parts(k[2]) - settings.key_words}  # noqa: SLF001 - a bare "id" says nothing

    def names_table(column: str, table: str) -> bool:
        return any(set(_words(form)) <= set(_words(column)) for form in gm.table_forms(table, settings) if _words(form))
    named: list = []
    other: list = []
    for place, t in at.items():
        for c in t.columns:
            child = (*place, c.name)
            if child in declared or gm.base_type(c.type_name) in settings.time_types:
                continue
            same = [k for k in telling if k[:2] != place and k[2].casefold() == c.name.casefold()]
            refers = bool(gm._name_parts(c.name) & rules.ref_words)  # noqa: SLF001
            candidates = same or [k for k in own if k[:2] != place and refers and (k in telling or names_table(c.name, k[1]))]
            if not candidates:
                continue
            found = column_values(t, c.name)
            for parent in candidates:
                if found and len(found & own[parent]) >= rules.share * len(found):
                    (named if same or names_table(c.name, parent[1]) else other).append((child, parent))
                    break
    return named, other


def _more(c: Any, texts: list[str], text: bool, rows: int, person: bool, points: bool, category: bool, settings: Any,
          rules: _Rules) -> str:
    """What else is about one person, by measured facts: a date with gaps, an account, a sentence somebody wrote."""
    dated = (gm.base_type(c.type_name) in settings.time_types or c.looks == gm.DATE_NUMBER
             or bool(texts) and all(rules.date_text.match(t) for t in texts))
    if dated:
        gaps = c.fill_rate is not None and (c.fill_rate < rules.share if person
                                            else c.fill_rate < 1 - rules.share and not category)
        return RARE_DATE if gaps else ""
    if not texts or not text:
        return ""
    named = gm._name_parts(c.name)  # noqa: SLF001
    if named & settings.account_words and not named & settings.person_group_words:
        return ACCOUNT
    filled = rows * (c.fill_rate if c.fill_rate is not None else 1)
    distinct = c.distinct_count or 0
    words = [w for t in texts for w in t.split()]
    # sentences somebody wrote stay written text however often the same ones come back
    if (distinct >= rules.few and len(words) >= rules.sentence * len(texts)
            and sum(w[0].islower() for w in words) * 2 >= len(words)):
        return FREE_TEXT
    if distinct < rules.few or distinct < rules.varied * filled:
        return ""
    single = sum(bool(rules.account.fullmatch(t)) for t in texts) >= rules.share * len(texts)
    coded = sum(any(ch.isdigit() for ch in t) for t in texts) * 2 >= len(texts)  # a product code or serial number
    return ACCOUNT if points and single and not coded and not named & settings.person_group_words else ""


def _stand_ins(at: Mapping[tuple[str, str], Any], links: Sequence[tuple[Any, Any]], persons: set[tuple[str, str]],
               keys: set[tuple[str, str, str]], rules: _Rules,
               read: Callable[[Any, Sequence[str], int], Sequence[Mapping[str, Any]]]) -> None:
    """A text filled where the link to a person is empty stands in for that person: a copied name."""
    for place, t in at.items():
        to_people = [a[2] for a, b in links if a[:2] == place and b[:2] in persons]
        sparse = [c for c in t.columns if not c.person and (*place, c.name) not in keys and c.fill_rate is not None
                  and 0 < c.fill_rate < 1 - rules.share and gm.base_type(c.type_name) not in ("date", "datetime")]
        if place in persons or not to_people or not sparse:
            continue
        for link in to_people:
            try:
                found = list(read(t, [link, *[c.name for c in sparse]], rules.compare))
            except (EgressBlockedError, discovery._BudgetExhausted):  # noqa: SLF001
                raise
            except Exception:  # noqa: BLE001 - nothing to compare: a text that stands alone is protected
                found = []
                for c in sparse:
                    c.person, c.cleared, c.crowd = COPIED, False, False
            for c in sparse:
                filled = [r for r in found if isinstance(r.get(c.name), str) and r[c.name].strip()]
                if len(filled) >= rules.few and sum(r.get(link) is None for r in filled) >= rules.share * len(filled):
                    c.person, c.cleared, c.crowd = COPIED, False, False


def _edge(child: tuple[str, str, str], parent: tuple[str, str, str], scanned: Mapping[tuple[str, str], Any]) -> dict[str, Any]:
    """A declared link as evidence. To or from a table that was not scanned (hidden, not chosen) it still counts, but the
    facts are stored with the snapshot, so nothing of that table is written: neither its columns nor the link's id."""
    child_in, parent_in = child[:2] in scanned, parent[:2] in scanned
    return {"from_schema": child[0], "from_table": child[1], "from_cols": (child[2],) if child_in else (),
            "to_schema": parent[0], "to_table": parent[1], "to_cols": (parent[2],) if parent_in else (),
            "trust_level": "declared", "cardinality": "many_to_one", "accepted": None,
            "rel_id": ".".join(child) + ">" + ".".join(parent) if child_in and parent_in else None}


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
                hits += text.casefold() in whole or (bool(long) and all(w in words for w in long))
            looks_named = blind and _kinds(texts, rules) & {FULL_NAME, NAME_LIKE}
            if hits >= rules.share * len(texts) or looks_named:
                c.person, c.cleared, c.crowd = COPIED, False, False
