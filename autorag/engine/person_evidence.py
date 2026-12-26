"""L2b: is a column about a person? Judged at Build from the table and the KIND of its values (no value is stored), and written
on the column (`ColumnInfo.person` = why). `generated_measures.is_personal` stays the one rule every reader asks; this only adds
to what it protects. Not certain = protected and asked. Every number and pattern is a setting; no list of words lives here."""

from __future__ import annotations

import datetime as _dt
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from autorag.engine import generated_measures as gm
from autorag.engine.config import ConfigService

MAIL, WEB, PHONE, FREE_TEXT, PERSON_TABLE, FULL_NAME, NAME_LIKE, BIRTH = (
    "mail", "web", "phone", "free_text", "person_table", "full_name", "name_like", "birth")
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


def judge(tables: Sequence[Any], values: Mapping[tuple[str, str, str], Sequence[Any]], links: Sequence[tuple[Any, Any]],
          service: ConfigService) -> None:
    """Writes `ColumnInfo.person` on every column the evidence says is about a person. `links`: ((schema, table, column),
    (schema, table, column)) child to parent, as the database declares them."""
    rules, settings = _Rules(service), gm.Settings.read(service)
    at = {(t.schema_name, t.name): t for t in tables}
    keys = {(*place, c) for place, t in at.items() for c in t.primary_key}
    keys |= {side for link in links for side in link}
    kinds = {(*place, c.name): _kinds(values.get((*place, c.name), ()), rules) for place, t in at.items() for c in t.columns}
    persons: set[tuple[str, str]] = set()
    for place, t in at.items():
        own = [kinds[(*place, c.name)] for c in t.columns]
        named = [k for k in own if k & {FULL_NAME, NAME_LIKE}]
        born = any(_born(c, rules) for c in t.columns)
        single = [c for c in t.columns if NAME_LIKE in kinds[(*place, c.name)]
                  and (c.distinct_count or 0) >= rules.distinct * (t.row_count or 0) and (t.row_count or 0) >= rules.few]
        if (gm.about_persons(t.name, settings)
                or (t.comment and gm.names_one_of(re.sub(r"\W+", "_", t.comment), settings.person_tables, settings))
                or any(gm._name_parts(c.name) & settings.identity_words for c in t.columns)  # noqa: SLF001
                or (named and any(k & {MAIL, PHONE} for k in own))
                or (named and born) or len(single) >= 2):
            persons.add(place)
    one_to_one = [(a[:2], b[:2]) for a, b in links
                  if a[:2] in at and b[:2] in at and at[a[:2]].primary_key == (a[2],)]
    while True:  # a table that shares its key with a person table is one too
        more = {x for a, b in one_to_one for x, y in ((a, b), (b, a)) if y in persons and x not in persons}
        if not more:
            break
        persons |= more
    for place, t in at.items():
        rows = t.row_count or 0
        used = max((at[a[:2]].row_count or 0 for a, b in links if b[:2] == place and a[:2] in at), default=0)
        category = rows <= rules.list_max or used >= rules.repeat * rows
        for c in t.columns:
            key = (*place, c.name)
            found, distinct = kinds[key], c.distinct_count
            small = distinct is not None and 0 < distinct <= rules.list_max and rows >= distinct * rules.repeat
            why = next((k for k in (MAIL, WEB, PHONE) if k in found), "")
            if not why and place in persons and _born(c, rules):
                why = BIRTH
            text = bool(values.get(key)) and isinstance(values[key][0], str) and not c.type_inferred and not c.date_form
            c.looks = _looks(values.get(key, ()), rows, distinct or 0, rules) if text else ""
            # a key is a code, not a person, unless its values read like names
            code = key in keys and FULL_NAME not in found and not (
                NAME_LIKE in found and any(isinstance(v, str) and not v.isupper() for v in values.get(key, ())))
            if not why and text and not code and not small:
                if place in persons:
                    why = PERSON_TABLE
                elif FREE_TEXT in found:
                    why = FREE_TEXT
                elif FULL_NAME in found:
                    why = FULL_NAME
                elif NAME_LIKE in found and not category and (distinct or 0) >= rules.distinct * rows and rows >= rules.few:
                    why = NAME_LIKE
            c.person = why
