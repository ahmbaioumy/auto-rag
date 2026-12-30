"""Pure, conservative table evidence collection, judgment, and column projection.

No database queries and no AI calls live here. Word evidence comes exclusively
from the existing ``generated_measures.Settings`` lists in config.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any

from autorag.engine import generated_measures as gm
from autorag.engine import metric_guards as mg

_KIND_VALUES = frozenset({"persons", "organisation", "thing", "event", "place", "list", "link_table", "unknown"})
_TEMPORAL_VALUES = frozenset({"transaction", "snapshot", "cumulative_candidate", "unknown"})
_MONEY_TYPES = frozenset({"money", "smallmoney"})
_VALUE_PERSON_KINDS = frozenset({"mail", "phone"})
_NAME_VALUE_KINDS = frozenset({"full_name", "name_like"})
_NON_PERSON_KINDS = frozenset({"organisation", "thing", "place", "list", "link_table"})
VERSION = "table-judgment-2"


def _get(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(key, default)
    return getattr(value, key, default)


def _settings_of(settings: Any = None) -> Any:
    if settings is not None:
        return settings
    from autorag.engine.config import ConfigService

    return gm.Settings.read(ConfigService())


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _as_bool_or_none(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _envelope(items: list[Any] | None, *, complete: bool | None = None) -> dict[str, Any]:
    """Return a checked/total/complete envelope; unavailable measurements stay null."""
    if items is None:
        return {"checked": None, "total": None, "complete": None}
    count = len(items)
    return {
        "checked": count,
        "total": count if complete is True else None,
        "complete": complete,
        "items": items,
    }


def _own_name(table: str, column: str, settings: Any) -> bool:
    """Whether ``column`` names the row's own entity (e.g. ``title``, ``depot_name``)."""
    words = {w.casefold().rstrip("0123456789") for w in gm.words_of(column) if w}
    if not words:
        return False
    if gm._name_parts(column) & (settings.person_name_words - settings.name_words):  # noqa: SLF001
        return False
    table_words = {w.casefold().rstrip("0123456789") for w in gm.words_of(table) if w}
    table_words |= {form for word in table_words for form in gm._other_number(word, settings.plural_endings)}  # noqa: SLF001
    return bool(words & (settings.name_words | table_words)) and (words - settings.name_words <= table_words)


def _words(name: str) -> list[str]:
    return [w.casefold().rstrip("0123456789") for w in gm.words_of(name)]


def _explicit_person_name(column: str, settings: Any) -> bool:
    """A column whose name explicitly holds a person's name (not a bare ``name`` or ``title``)."""
    return bool(gm._name_parts(column) & (settings.person_name_words - settings.name_words))  # noqa: SLF001


def _has_currency_or_unit(columns: Mapping[str, Mapping[str, Any]], settings: Any) -> bool:
    """Whether the table carries a currency or unit text column that could mix units across rows."""
    for name, item in columns.items():
        if not isinstance(item, Mapping):
            continue
        if gm._has(name, settings.currency_words):  # noqa: SLF001
            return True
        words = [w.casefold() for w in gm.words_of(name)]
        type_name = item.get("type") or ""
        if words and "per" not in words and bool({words[0], words[-1]} & settings.unit_words) and not mg.is_numeric_type(type_name):
            return True
    return False


def _role_for_column(name: str, item: Mapping[str, Any], settings: Any, *,
                     protected: bool, is_key: bool, is_fk: bool) -> str:
    """Derive a column's semantic role from its evidence and ``settings`` word lists."""
    if protected:
        return gm.R_PERSONAL
    type_name = str(item.get("type") or "")
    base = gm.base_type(type_name)
    if base in settings.yesno_types:
        return gm.R_YESNO
    if item.get("date_candidate") is True:
        return gm.R_DATE  # A date that is part of a key stays a date.
    is_number = mg.is_numeric_type(type_name)
    if is_fk or item.get("looks") == "code" or (is_key and is_number) or gm.is_coded(name, settings):
        return gm.R_ID
    if is_key and not is_number:
        return gm.R_ID
    if item.get("looks") == "number_text":
        return gm.R_UNKNOWN  # Numbers stored as text never sum automatically.
    if not is_number:
        if item.get("looks") == "text":
            return gm.R_TEXT
        return gm.R_NAME if gm._has(name, settings.name_words) else gm.R_GROUP  # noqa: SLF001
    if gm._has(name, settings.score_words):  # noqa: SLF001
        return gm.R_SCORE
    if gm._has(name, settings.rate_words) or (gm._has(name, settings.price_words)  # noqa: SLF001
                                          and not gm._has(name, settings.amount_words)):  # noqa: SLF001
        return gm.R_PRICE
    if gm._has(name, settings.stock_words):  # noqa: SLF001
        return gm.R_STOCK
    if gm._has(name, settings.quantity_words):  # noqa: SLF001
        return gm.R_QUANTITY
    if (gm._has(name, settings.amount_words) or gm._has(name, settings.money_words)  # noqa: SLF001
            or base in _MONEY_TYPES):
        return gm.R_AMOUNT
    if base not in settings.integer_discount_types:
        return gm.R_AMOUNT  # Decimals without a known word: facts only, never automatic.
    return gm.R_UNKNOWN


def _basis_for_column(name: str, item: Mapping[str, Any], settings: Any, role: str,
                      rows: int | None, min_rows: int | None) -> str:
    """What an ``amount`` or ``quantity`` role rests on: ``declared``, ``both``, ``name``, or ``facts``."""
    if role not in (gm.R_AMOUNT, gm.R_QUANTITY):
        return ""
    type_name = str(item.get("type") or "")
    base = gm.base_type(type_name)
    if base in _MONEY_TYPES:
        return "declared"
    words = settings.quantity_words if role == gm.R_QUANTITY else (*settings.amount_words, *settings.money_words)
    if not gm._has(name, words):  # noqa: SLF001
        return "facts"
    whole = base in settings.integer_discount_types
    distinct = item.get("distinct_count")
    missing = (
        min_rows is None or not rows or rows < min_rows
        or (role != gm.R_QUANTITY and _is_int(distinct) and distinct < 2)
        or (whole and item.get("negative") is True)
        or (whole and item.get("running") is True)
    )
    return "name" if missing else "both"


def _a_thing(name: str, settings: Any) -> bool:
    """"item_name", "depot_location", never "product_owner": every word but "name" is a word for a thing or a place."""
    said = {w.casefold() for w in gm.words_of(name)} - settings.name_words
    return bool(said) and said <= settings.person_thing_words


def _number_of_a_thing(name: str, item: Mapping[str, Any], settings: Any) -> bool:
    """A number named like the key of a place or a thing ("depot_id"): it points there, also where no link is declared.
    The word before "id" decides, so "agent_id" or "branch_manager_id" stay closed."""
    words = gm.words_of(name)
    return (len(words) > 1 and words[-1].casefold() in settings.key_words and not gm.about_persons(words[-2], settings)
            and gm.names_one_of(words[-2], settings.lookup_words | settings.thing_words, settings)
            and set(item.get("value_kinds") or ()) <= {"number"})


def _person_table_open_columns(columns: Mapping[str, Any], keys: Collection[str], foreign_keys: Collection[str],
                               settings: Any, rows: int | None, table: str) -> set[str]:
    """The columns of a table of persons without evidence of their own: the table alone protects nothing."""
    opened: set[str] = set()
    own = {w.casefold() for w in gm.words_of(table)}
    own |= {form for w in own for form in gm._other_number(w, settings.plural_endings)}  # noqa: SLF001
    # the words that two or more name-like columns share ("guardian_a", "guardian_b"): a text beside them is a name part
    stems = Counter(w for name, item in columns.items() if isinstance(item, Mapping)
                    and set(item.get("value_kinds") or ()) & _NAME_VALUE_KINDS
                    and not gm._has(name, settings.person_group_words | settings.person_open_words)  # noqa: SLF001
                    for w in set(_words(name)) if w)
    for name, item in columns.items():
        if not isinstance(item, Mapping):
            continue
        kinds = set(item.get("value_kinds") or ())
        parts = gm._name_parts(name)  # noqa: SLF001
        if ((item.get("sensitive") is True and item.get("sensitive_reason") != gm._FEW_VALUES_REASON)  # noqa: SLF001
                or item.get("person_evidence")
                or item.get("birth_like") is True
                or parts & (settings.person_life_words | settings.identity_words | settings.account_words)
                or gm.says_personal(name, settings)
                or _explicit_person_name(name, settings)
                or kinds & (_VALUE_PERSON_KINDS | {"web", "free_text"})):
            continue
        distinct = item.get("distinct_count")
        counted = rows and _is_int(distinct)
        said = {w.casefold() for w in gm.words_of(name)}  # the words alone, no two of them written as one
        if name in keys or name in foreign_keys or _number_of_a_thing(name, item, settings):
            opened.add(name)
        elif item.get("date_candidate") is True and not parts & (settings.personal_words | settings.person_part_words):
            opened.add(name)
        elif gm._has(name, settings.address_words | settings.region_words | settings.person_open_words):  # noqa: SLF001
            opened.add(name)
        elif gm._has(name, settings.person_group_words):  # noqa: SLF001
            if counted and distinct < rows * (settings.person_distinct_share or 1):
                opened.add(name)
        # a figure of a person's record is no personal data by itself (pay, birth and weight are told by their names above);
        # health, and a number that stands for a person, stay closed
        elif mg.is_numeric_type(str(item.get("type") or "")) and not said & settings.person_private_words:
            opened.add(name)
        # a title is a post or a form of address, held by several; values that read like names are no titles
        elif said & settings.person_title_words and counted and distinct < rows and not kinds & _NAME_VALUE_KINDS:
            opened.add(name)
        # a few things or places, many rows each: an address beside them in the sheet says nothing about them
        elif _a_thing(name, settings) and counted and distinct * (settings.person_list_repeat or 1) <= rows:
            opened.add(name)
        # the sheet's own running number ("sale_id" in Sales): a row, as a declared key would be
        elif (counted and distinct == rows and said & own and said & settings.key_words
              and said <= own | settings.key_words and mg.is_numeric_type(str(item.get("type") or ""))):
            opened.add(name)
        elif kinds & _NAME_VALUE_KINDS or (not mg.is_numeric_type(str(item.get("type") or ""))
                                           and any(stems[w] >= 2 for w in _words(name))):
            continue  # reads like names, or stands among them
        elif (_role_for_column(name, item, settings, protected=False, is_key=False, is_fk=False)
              in (gm.R_AMOUNT, gm.R_QUANTITY, gm.R_SCORE)
              or counted and distinct * (settings.person_list_repeat or 1) <= rows):  # shared by many: no one person
            opened.add(name)
    return opened


def structure(facts: Mapping[str, Any], *, settings: Any = None) -> tuple[str, frozenset[str]]:
    """What one row is, from names, value kinds and measured facts: ("thing", a responsible person's columns), ("persons", ()) or
    ("", ()). Needs no description; a description naming persons is one more piece of evidence."""
    cfg = _settings_of(settings)
    name = str(facts.get("table") or "")
    description = facts.get("description") or ""
    columns = facts.get("columns") or {}
    rules = facts.get("rules") or {}
    few, share = rules.get("few"), rules.get("distinct")
    rows = facts.get("rows") or 0
    order = list(columns)
    own = {c: set(columns[c].get("value_kinds") or ()) for c in order}

    def distinct(c: str) -> bool:
        if few is None:  # not measured: the name decides
            return True
        return (columns[c].get("distinct_count") or 0) >= share * rows and rows >= few

    by_name = (gm.about_persons(name, cfg)
               or bool(description and gm.names_one_of(re.sub(r"\W+", "_", description), cfg.person_tables, cfg)))
    born = any(columns[c].get("birth_like") is True for c in order)
    titles = {c for c in order if distinct(c) and _own_name(name, c, cfg)}
    single = [c for c in order if "name_like" in own[c] and distinct(c) and c not in titles]
    pair = [c for c in order if _explicit_person_name(c, cfg)]
    stemmed = [c for c in order if "name_like" in own[c] and c not in titles
               and (few is None or (columns[c].get("distinct_count") or 0) >= few)]
    stemmed = [n for n in stemmed if any(set(_words(n)) & set(_words(m)) for m in stemmed if m != n)]  # keeper_a, keeper_b
    pair = pair if len(pair) >= 2 else stemmed if len(stemmed) >= 2 else single if len(single) >= 2 else []
    looks_named = any(own[c] & _NAME_VALUE_KINDS for c in titles)
    lookup = (gm.names_one_of(name, cfg.lookup_words, cfg) and not born
              and not any(k & _VALUE_PERSON_KINDS for k in own.values()) and len(pair) < 2)
    # a row that names several persons by numbered columns (first_name1, first_name2) is about something they look after
    repeated = max(Counter(re.sub(r"\d", "", c.casefold()) for c in pair if _explicit_person_name(c, cfg)).values(), default=0) > 1
    if not by_name and (lookup or repeated or (titles and (pair or not (looks_named or born)))):
        stems = {w for c in pair for w in _words(c)} - cfg.name_words - cfg.person_name_words - {""}
        stems = {w for w in stems if len(w) > 1}
        held = set(pair) | {c for c in order if c not in titles
                            and (_explicit_person_name(c, cfg) or set(_words(c)) & stems or (pair and "full_name" in own[c]))}
        near = {i + step for i, c in enumerate(order) if c in pair for step in (-1, 1)}
        held |= {c for i, c in enumerate(order)
                 if i in near and c not in titles and (own[c] & {"mail", "phone", "full_name"}
                                                       or ("name_like" in own[c] and distinct(c)))}
        return "thing", frozenset(held)
    named = [k for k in own.values() if k & _NAME_VALUE_KINDS]
    # one column such as a mail beside codes makes no person: a name, a birthday or a second such column is needed
    identity = sum(bool(gm._name_parts(c) & (cfg.identity_words - cfg.address_words)) for c in order)  # noqa: SLF001
    life = any(gm._name_parts(c) & cfg.person_life_words for c in order)  # noqa: SLF001
    accounts = any(gm._name_parts(c) & cfg.account_words for c in order)  # noqa: SLF001
    both_parts = sum(_explicit_person_name(c, cfg) for c in order) >= 2
    if (by_name or life or both_parts or (named and accounts) or (identity and (named or born or identity >= 2))
            or (named and any(k & _VALUE_PERSON_KINDS for k in own.values())) or (named and born and not titles)
            or len(single) >= 2):
        return "persons", frozenset()
    return "", frozenset()


def linked(verdicts: Mapping[Any, tuple[str, frozenset[str]]], facts: Mapping[Any, Mapping[str, Any]],
           primary: Mapping[Any, Sequence[str]], links: Sequence[tuple[Any, Any]], *,
           settings: Any = None) -> dict[Any, tuple[str, frozenset[str]]]:
    """The declared links correct single-table verdicts. `links`: ((schema, table, column), (schema, table, column)), child to
    parent. A table that only belongs to a person is no person; a table that shares its key with a person table is one."""
    cfg = _settings_of(settings)
    out = dict(verdicts)
    by_name = {place for place in facts if gm.about_persons(str(facts[place].get("table") or ""), cfg)}
    for a, b in links:
        child, parent = a[:2], b[:2]
        if child not in facts or parent == child or child in by_name:
            continue
        columns = facts[child].get("columns") or {}
        if (out.get(child, ("",))[0] == "persons" and out.get(parent, ("",))[0] == "persons"
                and tuple(primary.get(child, ())) != (a[2],)
                and not any(item.get("birth_like") is True for item in columns.values())
                and sum(_explicit_person_name(c, cfg) for c in columns) < 2):
            out[child] = ("", frozenset())
    one_to_one = [(a[:2], b[:2]) for a, b in links
                  if a[:2] in facts and b[:2] in facts and tuple(primary.get(a[:2], ())) == (a[2],)]
    for child, parent in one_to_one:  # more about a thing, with nothing of its own that says a person: it is the thing
        columns = facts[child].get("columns") or {}
        if (out[parent][0] == "thing" and out[child][0] != "thing" and child not in by_name
                and not any(item.get("birth_like") is True or set(item.get("value_kinds") or ()) & _VALUE_PERSON_KINDS
                            for item in columns.values())
                and not any(_explicit_person_name(c, cfg) for c in columns)):
            out[child] = ("thing", frozenset())
    while True:
        more = {x for a, b in one_to_one for x, y in ((a, b), (b, a))
                if out[y][0] == "persons" and out[x][0] == ""}
        if not more:
            return out
        out.update({place: ("persons", frozenset()) for place in more})


def collect_facts(
    table: Any,
    links: Iterable[Any] | None,
    *,
    settings: Any = None,
    value_kinds: Mapping[str, Collection[str]] | None = None,
    birth_columns: Collection[str] | None = None,
    position_columns: Collection[str] | None = None,
    cumulative_columns: Collection[str] | None = None,
    links_complete: bool | None = None,
    min_value_check_rows: int | None = None,
    rules: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Collect safe schema and aggregate facts from a TableInfo-like object and JoinEdges.

    Never persists raw values, samples, or min/max bounds. Missing evidence is ``None``.
    """
    cfg = _settings_of(settings)
    schema, name = _get(table, "schema_name"), _get(table, "name")
    columns = list(_get(table, "columns", ()) or ())
    row_count = _get(table, "row_count")
    rows = row_count if _is_int(row_count) else None
    birth_set = set(birth_columns or ())
    pos_set = set(position_columns or ())
    cum_set = set(cumulative_columns or ())
    kinds_map = value_kinds or {}

    column_facts: dict[str, dict[str, Any]] = {}
    date_candidates: list[str] = []
    month_candidates: list[str] = []
    running_columns: list[str] = []
    cumulative_candidates: list[str] = []
    date_maxima: dict[str, Any] = {}
    checked_columns = 0

    for column in columns:
        col_name = _get(column, "name")
        if not isinstance(col_name, str):
            continue
        type_name = _get(column, "type_name")
        type_str = type_name if isinstance(type_name, str) else None
        base = gm.base_type(type_str) if type_str else None
        date_form = _get(column, "date_form") or None
        is_month = bool(date_form and date_form in gm.MONTH_FORMS)
        is_date = (base in cfg.time_types or _get(column, "looks") == gm.DATE_NUMBER) if base else None
        if is_month:
            month_candidates.append(col_name)
        if is_date is True or is_month:
            date_candidates.append(col_name)
            maximum = _get(column, "max_value")
            if maximum is not None:
                date_maxima[col_name] = maximum
        distinct_raw = _get(column, "distinct_count")
        distinct = distinct_raw if _is_int(distinct_raw) else None
        distinct_share = (round(distinct / rows, 4) if (distinct is not None and rows and rows > 0) else None)
        minimum, maximum = _get(column, "min_value"), _get(column, "max_value")
        range_width = maximum - minimum if _is_int(minimum) and _is_int(maximum) else None
        checked = _as_bool_or_none(_get(column, "checked"))
        if checked is True:
            checked_columns += 1
        bad_raw = _get(column, "bad_values")
        bad_values = bad_raw if _is_int(bad_raw) else None
        raw_kinds = kinds_map.get(col_name)
        safe_kinds = sorted(str(k) for k in raw_kinds) if raw_kinds is not None else None
        running = True if _get(column, "running") is True else (False if _get(column, "running") is False else None)
        if running is True:
            running_columns.append(col_name)
        cum = True if col_name in cum_set else (None if cumulative_columns is None else False)
        if cum is True:
            cumulative_candidates.append(col_name)
        shares_raw = _get(column, "type_inference_shares")
        shares = dict(shares_raw) if isinstance(shares_raw, Mapping) and shares_raw else None
        sensitive = True if (_get(column, "sensitive") is True or _get(column, "address_values") is True) else None
        person_ev = _get(column, "person") or None
        fill_raw = _get(column, "fill_rate")
        fill_rate = float(fill_raw) if isinstance(fill_raw, (int, float)) and not isinstance(fill_raw, bool) else None
        neg_raw = _get(column, "negative")
        negative = neg_raw if isinstance(neg_raw, bool) else None

        column_facts[col_name] = {
            "type": type_str,
            "base_type": base,
            "date_candidate": True if (is_date is True or is_month) else is_date,
            "date_form": date_form,
            "comment": _get(column, "comment") if isinstance(_get(column, "comment"), str) else None,
            "person_evidence": person_ev,
            "sensitive": sensitive,
            "sensitive_reason": _get(column, "sensitive_reason") or None,
            "value_kinds": safe_kinds,
            "birth_like": True if col_name in birth_set else (False if birth_columns is not None else None),
            "position_pair": True if col_name in pos_set else (False if position_columns is not None else None),
            "looks": _get(column, "looks") or None,
            "unclear": _get(column, "unclear") or None,
            "crowd": True if _get(column, "crowd") is True else None,
            "cleared": True if _get(column, "cleared") is True else None,
            "fill_rate": fill_rate,
            "distinct_count": distinct,
            "distinct_share": distinct_share,
            "range_width": range_width,
            "negative": negative,
            "running": running,
            "cumulative_nondecreasing": cum,
            "bad_values": bad_values,
            "first_date": True if _get(column, "first_date") is True else None,
            "type_inferred": _as_bool_or_none(_get(column, "type_inferred")),
            "type_inference_mixed": _as_bool_or_none(_get(column, "type_inference_mixed")),
            "type_inference_shares": shares,
            "not_comparable": _as_bool_or_none(_get(column, "not_comparable")),
            "nullable": _as_bool_or_none(_get(column, "nullable")),
            "checked": checked,
        }

    keys: list[list[str]] = []
    primary = tuple(_get(table, "primary_key", ()) or ())
    unique = list(_get(table, "unique_keys", ()) or ())
    for key in ([primary] if primary else []) + unique:
        normalized = [part for part in key if isinstance(part, str) and part in column_facts]
        if normalized and normalized not in keys:
            keys.append(normalized)

    if links is None:
        outgoing_env: dict[str, Any] = _envelope(None, complete=None)
        incoming_env: dict[str, Any] = _envelope(None, complete=None)
    else:
        outgoing: list[dict[str, Any]] = []
        incoming: list[dict[str, Any]] = []
        for edge in links:
            from_table, to_table = _get(edge, "from_table"), _get(edge, "to_table")
            from_schema, to_schema = _get(edge, "from_schema"), _get(edge, "to_schema")
            sources = _get(edge, "sources") or ()
            declared = _get(edge, "trust_level") == "declared" or ("declared" in sources)
            accepted_raw = _get(edge, "accepted")
            common = {
                "columns": list(_get(edge, "from_cols", ()) or ()),
                "target_columns": list(_get(edge, "to_cols", ()) or ()),
                "declared": bool(declared),
                "accepted": accepted_raw if isinstance(accepted_raw, bool) else None,
                "cardinality": _get(edge, "cardinality"),
                "rel_id": _get(edge, "rel_id"),
            }
            if from_table == name and (from_schema is None or schema is None or from_schema == schema):
                outgoing.append(common)
            if to_table == name and (to_schema is None or schema is None or to_schema == schema):
                incoming.append({
                    **common,
                    "columns": list(_get(edge, "to_cols", ()) or ()),
                    "target_columns": list(_get(edge, "from_cols", ()) or ()),
                })
        outgoing_env = _envelope(outgoing, complete=links_complete)
        incoming_env = _envelope(incoming, complete=links_complete)

    total_cols = len(column_facts) if column_facts else None
    cov_complete = (checked_columns == len(column_facts)) if column_facts else None
    later_than_dates: set[str] = set()
    for col_name, maximum in date_maxima.items():
        others = [other for other_name, other in date_maxima.items() if other_name != col_name]
        if others:
            try:
                if all(maximum > other for other in others):
                    later_than_dates.add(col_name)
            except TypeError:
                pass
    for col_name in date_candidates:
        item = column_facts.get(col_name)
        if isinstance(item, dict):
            item["record_change"] = bool(
                len(date_candidates) > 1
                and (item.get("distinct_count") == 1 or col_name in later_than_dates)
            )
    desc = _get(table, "comment")
    return {
        "table": name,
        "schema": schema,
        "description": desc if isinstance(desc, str) and desc.strip() else None,
        "rows": rows,
        "rules": dict(rules) if rules else None,
        "min_value_check_rows": min_value_check_rows if _is_int(min_value_check_rows) else None,
        "coverage": {"checked": checked_columns if column_facts else None, "total": total_cols, "complete": cov_complete},
        "keys": keys,
        "outgoing": outgoing_env,
        "incoming": incoming_env,
        "columns": column_facts,
        "temporal": {
            "checked": len(column_facts) if column_facts else None,
            "total": total_cols,
            "complete": cov_complete if cumulative_columns is not None else None,
            "running_columns": running_columns,
            "cumulative_columns": cumulative_candidates,
            "date_candidates": date_candidates,
            "month_candidates": month_candidates,
        },
    }


def _judge_usual_date(
    table_name: str,
    date_candidates: list[str],
    settings: Any,
    *,
    decision: Mapping[str, Any] | None,
    columns: Mapping[str, Any],
    description: str,
) -> tuple[str | None, dict[str, Any] | None]:
    """Pick the usual date by exclusive evidence, leaving a table-card question on ties."""
    if not date_candidates:
        return None, None
    eligible = [col for col in date_candidates
                if isinstance(columns.get(col), Mapping)
                and columns[col].get("birth_like") is not True and columns[col].get("person_evidence") != "rare_date"
                and columns[col].get("date_form") != "month"  # a month without its year is no date
                and not (gm._name_parts(col) & settings.person_life_words)  # noqa: SLF001
                and not (gm._name_parts(col) & settings.non_usual_date_words)]  # noqa: SLF001
    if decision and decision.get("state") == "confirmed":
        picked = decision.get("usual_date")
        if picked in eligible:
            return picked, {"column": picked, "columns": [picked], "sure": True}
    if len(eligible) == 1:
        picked = eligible[0]
        return picked, {"column": picked, "columns": [picked], "sure": True}
    if not eligible:
        return None, {"column": None, "columns": [], "sure": False}

    table_words = {w.casefold() for w in gm.words_of(table_name)}
    table_words |= {form for word in table_words for form in gm._other_number(word, settings.plural_endings)}  # noqa: SLF001
    table_matches: list[str] = []
    for col in eligible:
        item = columns.get(col, {})
        words = {w.casefold() for w in gm.words_of(col)}
        if table_words & words and not item.get("date_form"):
            table_matches.append(col)
    if len(table_matches) == 1:
        picked = table_matches[0]
        return picked, {"column": picked, "columns": [picked], "sure": True}
    if len(table_matches) > 1:
        eligible = table_matches

    described = [col for col in eligible if
                 (isinstance(columns[col].get("comment"), str) and columns[col]["comment"].strip())
                 or col.casefold().replace("_", " ") in description.casefold()]
    if len(described) == 1:
        picked = described[0]
        return picked, {"column": picked, "columns": [picked], "sure": True}
    if len(described) > 1:
        eligible = described

    starts = [col for col in eligible if gm._name_parts(col) & settings.date_start_words]  # noqa: SLF001
    ends = [col for col in eligible if gm._name_parts(col) & settings.date_end_words]  # noqa: SLF001
    if len(starts) == 1 and len(ends) == 1 and starts[0] != ends[0]:
        picked = starts[0]
        return picked, {"column": picked, "columns": [picked], "sure": True}

    happened = [col for col in eligible if columns[col].get("first_date") is True]
    if len(happened) == 1 and all(
        gm._name_parts(col) & settings.later_date_words for col in eligible if col != happened[0]
    ):  # noqa: SLF001
        picked = happened[0]
        return picked, {"column": picked, "columns": [picked], "sure": True}

    filled = [col for col in eligible if columns[col].get("fill_rate") == settings.date_complete_fill_rate]
    if len(filled) == 1:
        picked = filled[0]
        return picked, {"column": picked, "columns": [picked], "sure": True}

    return None, {"column": None, "columns": eligible, "sure": False}


def judge(
    facts: Mapping[str, Any],
    decision: Mapping[str, Any] | None = None,
    suggestion: Mapping[str, Any] | None = None,
    *,
    settings: Any = None,
    verdict: tuple[str, Collection[str]] | None = None,
) -> dict[str, Any]:
    """Judge table meaning once from structure, measured facts, settings words, and optional descriptions."""
    cfg = _settings_of(settings)
    table_name = str(facts.get("table") or "")
    description = facts.get("description") if isinstance(facts.get("description"), str) else ""
    columns = facts.get("columns") if isinstance(facts.get("columns"), Mapping) else {}
    rows = facts.get("rows") if _is_int(facts.get("rows")) else None
    keys = [list(key) for key in (facts.get("keys") or ()) if key]
    grain = list(keys[0]) if keys else []
    outgoing_items = list((facts.get("outgoing") or {}).get("items") or ()) if isinstance(facts.get("outgoing"), Mapping) else []
    incoming_items = list((facts.get("incoming") or {}).get("items") or ()) if isinstance(facts.get("incoming"), Mapping) else []
    fk_columns = {col for edge in outgoing_items for col in (edge.get("columns") or ())}
    incoming_columns = {col for edge in incoming_items for col in (edge.get("columns") or ())}

    # Evidence collectors (from settings word lists + structure + measured facts; no hardcoded word sets).
    table_is_person_word = (
        gm.about_persons(table_name, cfg)
        or (bool(description) and gm.names_one_of(description.replace(" ", "_"), cfg.person_tables, cfg))
    )
    table_is_lookup_word = (
        gm.names_one_of(table_name, cfg.lookup_words, cfg)
        or (bool(description) and gm.names_one_of(description.replace(" ", "_"), cfg.lookup_words, cfg))
    )
    table_is_thing_word = (
        gm.names_one_of(table_name, cfg.thing_words, cfg)
        or (bool(description) and gm.names_one_of(description.replace(" ", "_"), cfg.thing_words, cfg))
    )
    table_is_place_word = (
        gm.names_one_of(table_name, cfg.address_words | cfg.region_words, cfg)
        or (bool(description) and gm.names_one_of(description.replace(" ", "_"), cfg.address_words | cfg.region_words, cfg))
    )

    contact_columns: set[str] = set()
    direct_sensitive: set[str] = set()
    person_value_columns: set[str] = set()
    name_like_columns: set[str] = set()
    explicit_person_cols: set[str] = set()
    own_title_cols: set[str] = set()
    has_birth = False

    for col_name, item in columns.items():
        if not isinstance(item, Mapping):
            continue
        v_kinds = set(item.get("value_kinds") or ())
        if item.get("sensitive") is True:
            direct_sensitive.add(col_name)
        if item.get("person_evidence"):
            person_value_columns.add(col_name)
        if v_kinds & _VALUE_PERSON_KINDS:
            contact_columns.add(col_name)
        if item.get("birth_like") is True:
            has_birth = True
        if _explicit_person_name(col_name, cfg):
            explicit_person_cols.add(col_name)
            contact_columns.add(col_name)
        if gm._has(col_name, cfg.personal_words):  # noqa: SLF001
            person_value_columns.add(col_name)
        if gm._name_parts(col_name) & cfg.identity_words:  # noqa: SLF001
            contact_columns.add(col_name)
        if v_kinds & _NAME_VALUE_KINDS:
            name_like_columns.add(col_name)
        if _own_name(table_name, col_name, cfg):
            own_title_cols.add(col_name)

    tuple_key = any(len(key) > 1 and set(key).issubset(fk_columns) for key in keys)
    independent_grain = bool(grain and set(grain).isdisjoint(fk_columns))
    date_candidates = list((facts.get("temporal") or {}).get("date_candidates") or ())
    cumulative_cols = list((facts.get("temporal") or {}).get("cumulative_columns") or ())
    running_cols = list((facts.get("temporal") or {}).get("running_columns") or ())
    shape, held = verdict if verdict is not None else structure(facts, settings=cfg)
    has_person_cluster = shape == "persons"
    has_event_structure = bool(
        (date_candidates and (len(outgoing_items) >= 1 or (grain and len(grain) >= 2)))
        or (independent_grain and date_candidates and not table_is_lookup_word and not has_person_cluster)
    )
    small_list = bool(
        grain
        and len(grain) == 1
        and not date_candidates
        and not outgoing_items
        and (table_is_lookup_word or (bool(incoming_columns) and rows is not None and rows <= ((facts.get("rules") or {}).get("list_max") or 0)))
    )
    conflicts: list[dict[str, Any]] = []
    if decision and decision.get("state") == "confirmed" and decision.get("kind") in _KIND_VALUES:
        kind, state, origin = str(decision["kind"]), "confirmed", "admin"
        if kind in _NON_PERSON_KINDS and table_is_person_word and has_birth:
            conflicts.append({
                "code": "admin_vs_privacy",
                "columns": sorted(person_value_columns | contact_columns),
                "message": "Admin selected a non-person table kind despite person and birth-date evidence.",
            })
    elif shape == "persons":
        sure = table_is_person_word and (explicit_person_cols or name_like_columns or has_birth)
        kind, state, origin = "persons", "sure" if sure else "doubtful", "code"
    elif shape == "thing":
        if table_is_lookup_word and not outgoing_items and not date_candidates:
            kind = "list"
        else:
            kind = "thing" if table_is_thing_word else "place" if table_is_place_word else "organisation"
        state, origin = "doubtful", "code"
    elif tuple_key and len(outgoing_items) >= 2 and not (independent_grain and date_candidates):
        kind, state, origin = "link_table", "sure", "code"
    elif table_is_place_word:
        kind, state, origin = "place", "doubtful", "code"
    elif small_list and not has_person_cluster:
        kind, state, origin = "list", "doubtful", "code"
    elif has_event_structure:
        kind, state, origin = "event", "sure" if (date_candidates and len(date_candidates) == 1 and independent_grain) else "doubtful", "code"
    elif grain and incoming_columns and not has_person_cluster:
        kind, state, origin = "thing", "doubtful", "code"
    else:
        kind, state, origin = "unknown", "doubtful", "code"

    if suggestion and suggestion.get("kind") in _KIND_VALUES and kind == "unknown":
        kind, state, origin = str(suggestion["kind"]), "doubtful", "ai"

    date_columns = {name: item for name, item in columns.items() if isinstance(item, Mapping)}
    usual_date, named_date = _judge_usual_date(
        table_name, date_candidates, cfg, decision=decision, columns=date_columns, description=description
    )
    if date_candidates and usual_date is None:
        ambiguous = named_date and len(named_date.get("columns", ())) > 1
        conflicts.append({
            "code": "ambiguous_usual_date" if ambiguous else "unknown_date_meaning",
            "columns": list(named_date.get("columns", ())) if named_date else list(date_candidates),
            "message": "Date column meaning is not established as the table's usual date.",
        })
    if tuple_key and len(outgoing_items) >= 2 and independent_grain and date_candidates:
        conflicts.append({
            "code": "link_vs_event",
            "columns": sorted(fk_columns | set(date_candidates)),
            "message": "Table has both bridge-like foreign keys and independent event structure.",
        })
    if kind == "unknown":
        conflicts.append({
            "code": "table_kind_unknown",
            "columns": [],
            "message": "Table kind could not be established from structure, measured facts, or names.",
        })

    # Temporal kind: separate from table kind.
    if cumulative_cols:
        temporal_kind = "cumulative_candidate"
        conflicts.append({
            "code": "cumulative_candidate",
            "columns": list(cumulative_cols),
            "message": "Repeated nondecreasing values detected; time sums are blocked.",
        })
    elif kind == "event" and usual_date is not None:
        temporal_kind = "transaction"
    else:
        temporal_kind = "unknown"

    # Protection: positive privacy evidence ALWAYS protects its columns, whatever the table kind is.
    # Unknown NEVER opens anything. Admin decisions can only add protection.
    protected: set[str] = set(direct_sensitive) | set(person_value_columns)
    protected |= set(held)
    for col_name, item in columns.items():
        if not isinstance(item, Mapping):
            continue
        v_kinds = set(item.get("value_kinds") or ())
        if v_kinds & _VALUE_PERSON_KINDS:
            protected.add(col_name)
        if "web" in v_kinds and kind not in {"organisation", "thing", "place"}:
            protected.add(col_name)
        if col_name in contact_columns and not item.get("cleared"):
            protected.add(col_name)
        if col_name in explicit_person_cols:
            protected.add(col_name)
        if item.get("birth_like") is True and kind in {"persons", "unknown"}:
            protected.add(col_name)
        if item.get("position_pair") is True and kind in {"persons", "unknown"}:
            protected.add(col_name)
        if kind == "persons" and not item.get("crowd"):
            if (v_kinds & _NAME_VALUE_KINDS or "free_text" in v_kinds
                    or gm._has(col_name, cfg.person_columns | cfg.person_name_words)):  # noqa: SLF001
                protected.add(col_name)
        # a few kinds, each shared by many rows, under a name that says kind or status: a group, though capitalised
        group = ((gm._has(col_name, cfg.person_group_words) or _a_thing(col_name, cfg)) and rows and _is_int(item.get("distinct_count"))  # noqa: SLF001
                 and (item["distinct_count"] * (cfg.person_list_repeat or 1) <= rows
                      # a short list (five products in three categories) repeats less often and is no list of persons
                      or item["distinct_count"] < rows <= ((facts.get("rules") or {}).get("list_max") or 0)))
        if kind == "unknown" and ("free_text" in v_kinds or v_kinds & _NAME_VALUE_KINDS and not group):
            if col_name not in own_title_cols:
                protected.add(col_name)
        if item.get("looks") == "number_text" or (_is_int(item.get("bad_values")) and item.get("bad_values") > 0):
            conflicts.append({
                "code": "unparsed_numeric_text",
                "columns": [col_name],
                "message": "Numeric text contains unparsed values or has not been converted.",
            })

    if kind in _NON_PERSON_KINDS and (contact_columns or person_value_columns):
        conflicts.append({
            "code": "kind_vs_person_evidence",
            "columns": sorted((contact_columns | person_value_columns) & protected),
            "message": "Non-person table contains columns with contact or person evidence; those columns stay protected.",
        })

    if decision and decision.get("state") == "confirmed":
        protected.update(col for col in (decision.get("protect_columns") or ()) if col in columns)
        if decision.get("currency_compatible") is False:
            conflicts.append({
                "code": "admin_vs_currency",
                "columns": sorted(decision.get("products") or ()),
                "message": "Incompatible currencies block automatic sum or product calculations.",
            })
    if shape == "persons":
        person_open = _person_table_open_columns(columns, {col for key in keys for col in key}, fk_columns, cfg, rows, table_name)
        protected.difference_update(person_open)
        protected.update(set(columns) - person_open)
    if suggestion and isinstance(suggestion.get("protect"), Iterable):
        # AI may only raise protection, never lower it.
        protected.update(col for col in suggestion.get("protect", ()) if col in columns)

    protection_reasons: dict[str, list[str]] = {}
    for col_name in sorted(protected):
        item = columns.get(col_name)
        if not isinstance(item, Mapping):
            continue
        reasons: list[str] = []
        if item.get("person_evidence"):
            reasons.append(str(item["person_evidence"]))
        if item.get("sensitive") is True:
            reasons.append("sensitive_value")
        if set(item.get("value_kinds") or ()) & _VALUE_PERSON_KINDS:
            reasons.append("contact_value_kind")
        if item.get("birth_like") is True:
            reasons.append("birth_date_evidence")
        if col_name in held:
            reasons.append("table_person_structure")
        if (_explicit_person_name(col_name, cfg) or gm._has(col_name, cfg.personal_words)  # noqa: SLF001
                or gm._name_parts(col_name) & cfg.identity_words):  # noqa: SLF001
            reasons.append("personal_column_name")
        if decision and col_name in (decision.get("protect_columns") or ()):
            reasons.append("admin_protection")
        if suggestion and col_name in (suggestion.get("protect") or ()):
            reasons.append("suggested_protection")
        protection_reasons[col_name] = list(dict.fromkeys(reasons or ["uncertain_personal_meaning"]))

    evidence_ids: list[str] = []
    if keys:
        evidence_ids.append("declared-key")
    if outgoing_items or incoming_items:
        evidence_ids.append("measured-links")
    if description:
        evidence_ids.append("description")
    if table_is_person_word or table_is_lookup_word or table_is_thing_word or table_is_place_word:
        evidence_ids.append("settings-words")
    if person_value_columns or contact_columns or has_birth:
        evidence_ids.append("value-patterns")
    if cumulative_cols:
        evidence_ids.append("temporal-nondecreasing")
    elif running_cols:
        evidence_ids.append("consecutive-integers")

    # people only with a part of a person's name or a birthday: one contact of a firm makes it no person. The kind only:
    # what is protected above stays protected
    if (kind == "persons" and origin == "code" and not (table_is_person_word or has_birth
            or len(name_like_columns - own_title_cols) >= 2
            or any(gm._name_parts(c) & cfg.person_part_words for c in columns))):  # noqa: SLF001
        kind, state = "organisation", "doubtful"

    safe_for_fingerprint = {k: v for k, v in facts.items() if k != "samples"}
    fingerprint = hashlib.sha256(json.dumps(safe_for_fingerprint, sort_keys=True, default=str).encode("utf-8")).hexdigest()
    return {
        "kind": kind,
        "state": state,
        "origin": origin,
        "evidence_ids": evidence_ids,
        "grain_columns": grain,
        "usual_date": usual_date,
        "named_date": named_date,
        "temporal_kind": temporal_kind,
        "protect_columns": sorted(protected),
        "protection_reasons": protection_reasons,
        "conflicts": conflicts,
        "fingerprint": fingerprint,
        "version": VERSION,
    }


def derive_columns(
    judgment: Mapping[str, Any],
    facts: Mapping[str, Any],
    *,
    settings: Any = None,
) -> dict[str, dict[str, Any]]:
    """Project the table judgment onto columns.

    A doubt about the table's ``kind`` does NOT block a figure whose own role,
    parsing, unit, and grain are clear; only a doubt about THAT column blocks it.
    """
    cfg = _settings_of(settings)
    columns = facts.get("columns") if isinstance(facts.get("columns"), Mapping) else {}
    protected = set(judgment.get("protect_columns") or ())
    all_key_cols = {col for key in (facts.get("keys") or ()) for col in key}
    outgoing_items = list((facts.get("outgoing") or {}).get("items") or ()) if isinstance(facts.get("outgoing"), Mapping) else []
    fk_columns = {col for edge in outgoing_items for col in (edge.get("columns") or ())}
    usual_date = judgment.get("usual_date")
    rows = facts.get("rows") if _is_int(facts.get("rows")) else None
    min_rows = facts.get("min_value_check_rows") if _is_int(facts.get("min_value_check_rows")) else None
    mixed_units = _has_currency_or_unit(columns, cfg)

    blocking_cols: set[str] = set()
    for conflict in (judgment.get("conflicts") or ()):
        if isinstance(conflict, Mapping) and conflict.get("code") in {
            "admin_vs_currency", "cumulative_candidate", "unparsed_numeric_text"
        }:
            blocking_cols.update(conflict.get("columns") or ())

    output: dict[str, dict[str, Any]] = {}
    for col_name, item in columns.items():
        if not isinstance(item, Mapping):
            continue
        is_protected = col_name in protected
        is_key = col_name in all_key_cols
        is_fk = col_name in fk_columns
        is_date = item.get("date_candidate") is True
        role = _role_for_column(col_name, item, cfg, protected=is_protected, is_key=is_key, is_fk=is_fk)
        distinct = item.get("distinct_count")
        share = item.get("distinct_share")
        small_key = is_key and _is_int(rows) and rows <= cfg.person_list_max_values
        repeated_values = (_is_int(rows) and _is_int(distinct) and rows > distinct
                           and rows >= distinct * cfg.person_list_repeat
                           and isinstance(share, (int, float)) and share <= cfg.group_distinct_share)
        key_text = bool((is_key or is_fk) and not is_protected
                        and item.get("looks") not in {"code", "number_text", "text"}
                        and item.get("unclear") != "values"
                        and gm.base_type(str(item.get("type") or "")) in cfg.group_types
                        and not gm.is_coded(col_name, cfg)
                        and _is_int(distinct) and distinct > 1 and distinct <= cfg.person_list_max_values
                        and (small_key or repeated_values))
        rating_group = bool(role == gm.R_SCORE and gm.base_type(str(item.get("type") or "")) in cfg.integer_discount_types
                            and _is_int(distinct) and distinct > 1
                            and distinct <= cfg.person_list_max_values and _is_int(item.get("range_width"))
                            and item["range_width"] <= cfg.score_group_max_range)
        basis = _basis_for_column(col_name, item, cfg, role, rows, min_rows)
        bad_values = item.get("bad_values") if _is_int(item.get("bad_values")) else None
        numeric_text = item.get("looks") == "number_text"
        mixed_type = item.get("type_inference_mixed") is True
        fully_parsed = (bad_values is None or bad_values == 0) and not numeric_text and not mixed_type
        has_doubt_word = gm._has(col_name, cfg.doubtful_words)  # noqa: SLF001
        col_mixed_unit = mixed_units and (
            (role in (gm.R_AMOUNT, gm.R_PRICE) and basis != "facts")
            or gm._has(col_name, cfg.money_words)  # noqa: SLF001
            or role == gm.R_QUANTITY
        )
        cum_candidate = item.get("cumulative_nondecreasing") is True
        col_blocked = col_name in blocking_cols or has_doubt_word or col_mixed_unit or cum_candidate
        calculable = bool(
            fully_parsed
            and role in (gm.R_AMOUNT, gm.R_QUANTITY)
            and basis in ("declared", "both")
            and not col_blocked
        )
        over_things = calculable or (
            fully_parsed and role == gm.R_STOCK and not col_mixed_unit and col_name not in blocking_cols
        )
        over_time = bool(
            calculable
            and role != gm.R_STOCK
            and not cum_candidate
            and judgment.get("temporal_kind") != "cumulative_candidate"
        )
        output[col_name] = {
            "role": role,
            "readable_key": key_text,
            "rating_group": rating_group,
            "basis": basis,
            "key_member": is_key,
            "usual_date": col_name == usual_date,
            "named_date": is_date and col_name != usual_date,
            "protected": is_protected,
            "bad_values": bad_values,
            "calculable": calculable,
            "over_things": over_things,
            "over_time": over_time,
        }
    return output
