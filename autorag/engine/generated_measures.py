"""run-measures: THE BUILD MAKES THE MEASURES ITSELF (CARD 2 of run-model-link-design-top/final.txt, owner path steps 6, 7, 9).

Without a pack (or beside it) the answer model gets generated measures from the discovered model. Pure: reads no database and
calls no model. Same path as pack measures: each generated measure is an `mg.Measure` in the same model (same guards, same rights,
same hidden-name rule, because only `answer_model.usable_columns` enter) and each formula goes through `formula_ast.check_formula`.
A pack term always wins on a name clash.

What answers at once (G2, PM ruling 25 Dec): number of rows of a table and number of different values of a PROVEN key (a link
column over an accepted link). What waits for the administrator (G3): sum, average, last value AND smallest / largest (an extreme,
like the lowest salary or any extreme of a small group, is one person's value); each proposal carries a reason in words and is
CLEAR (may be confirmed together) or DOUBTFUL (one by one). Ids, codes, years, phone and
postal numbers give no measure at all. The admin's decision is one `answer_model.Confirmation` of kind "measure" (the existing store
for admin decisions: admin items, carried by every rebuild and daily update; no second store).

Idea known from Cube's data-model generation (count + sum from the schema by column names); idea only, no code taken.
"""

from __future__ import annotations

import datetime as _dt
import os
import re
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any, Collection, Mapping, Sequence

from autorag.engine import discovery
from autorag.engine import formula_ast as fa
from autorag.engine import metric_guards as mg
from autorag.engine import wording
from autorag.engine.config import ConfigService

_SECTION = "generated_measures"
Q_MEASURE = "measure"  # Confirmation.kind of one admin decision about a column's measures
# choices of the admin (Confirmation.choice); "" or WITHDRAWN = no decision (taken back)
TAKEN = "taken_back"  # the admin took the decision back on the page: read as "no decision" (automatic again)
OPENED_CLOSED = "closed"  # an opened column (answer_model.Q_OPENED) that is closed again
WAITS = "changed"  # never stored: an update changed the column, nothing is used by itself until the admin decides
SUM, AVG, LAST, USE, HIDDEN, WITHDRAWN = "sum", "avg", "last", "use", "hidden", "withdrawn"
CHOICES = (SUM, AVG, LAST, USE, HIDDEN)  # USE: smallest and largest only
# a column that is itself a result per row (`per_row_of`): never added up; the admin says what it is a share of ("of:column")
# or that it is one measured value per row (EACH: then, and only then, a plain average)
EACH, OF = "each", "of:"
# offered only where nothing but a count beside it raised the question (`discovery`: beside_count): it is an amount after all
AMOUNT = "amount"
P_RESULT = "per_row_result"
# a column that tells several versions of the same figures apart (`discovery.versions`): never added up over its values. The
# admin says which one counts ("only:value"), the newest, ask every time - or that these are no versions (VERSIONS_ALL)
ONLY, NEWEST, VERSION_ASK, VERSIONS_ALL = "only:", "newest", "ask", "all"
P_VERSION = "version_column"
CLEAR, DOUBTFUL = "clear", "doubtful"
READY, WAITING = "ready", "waiting"
# proposal kinds (why a column is in the admin list)
P_AMOUNT, P_RATE, P_STOCK, P_UNKNOWN, P_FEW_VALUES, P_KIND_CHANGED = "amount", "rate", "stock", "unknown", "few_values", "kind_changed"
P_DOUBT, P_CURRENCY, P_PERSONAL, P_STORED_AVG, P_DATE = "per_unit_or_limit", "currency", "personal", "stored_average", "date"
P_GROUP, P_KEY, P_OTHER = "group", "identifier", "other"  # columns without a figure: use (groups and filters) or keep hidden
P_NAMES, _NAMES = "names", "*names"  # one card for the names of a table about persons
_PERSONS = "*persons"  # the one card of a table about what is protected in it
P_PRODUCT = "product"  # price times quantity (less discount) inside one table: never used before the admin confirms it
# the catalogue: kind of an entry, role of a column, operation of a plan
TABLE, COLUMN, PRODUCT = "table", "column", "product"
R_AMOUNT, R_QUANTITY, R_PRICE, R_SCORE, R_STOCK = "amount", "quantity", "price_or_rate", "score", "stock"
R_DATE, R_GROUP, R_YESNO, R_ID, R_PERSONAL, R_UNKNOWN, R_TABLE = "date", "group", "yes_no", "id", "personal", "unknown", "table"
R_NAME, R_TEXT = "name", "text"
R_LINK, R_FIGURE, R_VALUE = "link", "figure", "value"
LINK, FIGURE, VALUE = "LINK", "FIGURE", "VALUE"  # entry kinds beside the calculable ones (`ModelBuild.layer`)
DOCUMENT, R_DOCUMENT = "document", "document"  # a PDF file: never a figure, a link or a name out of its text
ROWS, DIFFERENT, SHARE = "rows", "different", "share"
OP_SUM, OP_AVG, OP_MIN, OP_MAX, OP_LAST = "sum", "average", "smallest", "largest", "last"
OPERATIONS = (ROWS, DIFFERENT, OP_SUM, OP_AVG, OP_MIN, OP_MAX, OP_LAST, SHARE)
# order of a figure in every list: the company's own (pack or confirmed by the admin) first, the counts after them, extremes last
RANK_OWN, RANK_COUNT, RANK_EXTREME = 0, 1, 2
_MONEY_TYPES = frozenset({"money", "smallmoney"})
_FIGURE = "gf"  # figure (metric) ids: gf_...
_PREFIX = "gm"  # measure ids: gm_<table>_<column>[_<role>]; an identifier the formula check reads as a measure name
_ROLE_ROWS, _ROLE_KEYS, _ROLE_LAST = "rows", "keys", "last"
_ADDITIVE, _NON_ADDITIVE, _SEMI_LAST = "additive", "non_additive", mg._SEMI_PREFIX + mg._SEMI_LAST  # noqa: SLF001
DATE_NUMBER = "date_number"  # `ColumnInfo.looks`: every value of a whole number is a day written as yyyymmdd
_FEW_VALUES_REASON = "too_few_values"  # discovery's sensitive_reason of the privacy rule (min_value_check_rows), never lowered here
_SPLIT = re.compile(r"[^A-Za-z0-9]+|(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_IDENT = re.compile(r"[^A-Za-z0-9_]+")
_OFFSET_TYPES = frozenset({"datetimeoffset"})


@dataclass(frozen=True)
class Settings:
    """The section `generated_measures` of the engine settings file (topic "Measures"; names in ui/settings.proposal.yaml)."""
    enabled: bool
    rate_words: frozenset[str]
    stock_words: frozenset[str]
    amount_words: frozenset[str]
    no_measure_words: frozenset[str]
    status_words: frozenset[str]
    address_words: frozenset[str]
    region_words: frozenset[str]
    doubtful_words: frozenset[str]
    average_words: frozenset[str]
    money_words: frozenset[str]
    currency_words: frozenset[str]
    personal_words: frozenset[str]
    table_prefixes: frozenset[str]
    plural_endings: tuple[tuple[str, str], ...]
    time_types: frozenset[str]
    group_types: frozenset[str]
    identity_words: frozenset[str] = frozenset()
    person_tables: frozenset[str] = frozenset()
    person_columns: frozenset[str] = frozenset()
    key_words: frozenset[str] = frozenset()
    thing_words: frozenset[str] = frozenset()
    score_words: frozenset[str] = frozenset()
    quantity_words: frozenset[str] = frozenset()
    price_words: frozenset[str] = frozenset()
    discount_words: frozenset[str] = frozenset()
    bookkeeping_words: frozenset[str] = frozenset()
    yesno_types: frozenset[str] = frozenset()
    integer_discount_types: frozenset[str] = frozenset()
    unit_words: frozenset[str] = frozenset()
    name_words: frozenset[str] = frozenset()
    person_name_words: frozenset[str] = frozenset()
    lookup_words: frozenset[str] = frozenset()
    count_number_words: frozenset[str] = frozenset()
    count_joiners: frozenset[str] = frozenset()
    singular_endings: tuple[str, ...] = ()
    irregular_words: tuple[tuple[str, str], ...] = ()
    no_sum_words: frozenset[str] = frozenset()
    discount_hint_words: frozenset[str] = frozenset()
    per_piece_words: frozenset[str] = frozenset()
    whole_amount_words: frozenset[str] = frozenset()
    person_part_words: frozenset[str] = frozenset()
    later_date_words: frozenset[str] = frozenset()
    date_start_words: frozenset[str] = frozenset()
    date_end_words: frozenset[str] = frozenset()
    non_usual_date_words: frozenset[str] = frozenset()
    date_complete_fill_rate: float | None = None
    person_group_words: frozenset[str] = frozenset()
    person_open_words: frozenset[str] = frozenset()
    person_life_words: frozenset[str] = frozenset()
    account_words: frozenset[str] = frozenset()
    physical_words: frozenset[str] = frozenset()
    measure_unit_words: frozenset[str] = frozenset()
    person_distinct_share: float | None = None
    change_date_words: frozenset[str] = frozenset()
    period_words: frozenset[str] = frozenset()
    person_list_repeat: int | None = None
    age_words: frozenset[str] = frozenset()
    band_words: frozenset[str] = frozenset()
    value_words: frozenset[str] = frozenset()
    person_label_words: frozenset[str] = frozenset()
    person_thing_words: frozenset[str] = frozenset()
    person_private_words: frozenset[str] = frozenset()
    person_title_words: frozenset[str] = frozenset()
    group_distinct_share: float | None = None
    person_list_max_values: int | None = None
    score_group_max_range: int | None = None
    result_words: frozenset[str] = frozenset()
    result_description_words: frozenset[str] = frozenset()

    @classmethod
    def read(cls, service: ConfigService) -> "Settings":
        def words(key: str) -> frozenset[str]:
            return frozenset(str(w).casefold() for w in service.engine_setting(_SECTION, key) or ())

        endings = tuple(tuple(str(e).casefold().split(":", 1)) for e in service.engine_setting(_SECTION, "plural_endings") or ()
                        if ":" in str(e))
        return cls(bool(service.engine_setting(_SECTION, "enabled")), words("rate_words"), words("stock_words"),
                   words("amount_words"), words("no_measure_words"), words("status_words"), words("address_words"),
                   words("region_words"), words("doubtful_words"),
                   words("average_words"), words("money_words"), words("currency_words"), words("personal_words"),
                   words("table_prefixes"), endings,  # type: ignore[arg-type]
                   frozenset(str(t).lower() for t in service.engine_setting("answer_model", "time_types")),
                   frozenset(str(t).lower() for t in service.engine_setting("answer_model", "dimension_types")),
                   words("identity_words"), words("person_tables"), words("person_columns"),
                   words("key_words"), words("thing_words"), words("score_words"),
                   words("quantity_words"), words("price_words"), words("discount_words"), words("bookkeeping_date_words"),
                   words("yesno_types"), words("integer_types_without_fraction"),
                   words("unit_words"), words("name_words"), words("person_name_words"), words("lookup_words"),
                   words("count_number_words"), words("count_joiners"), tuple(sorted(words("singular_endings"))),
                   wording.words(service)[1], words("no_sum_words"),
                   words("discount_hint_words"), words("per_piece_words"), words("whole_amount_words"),
                   words("person_part_words"), words("later_date_words"), words("date_start_words"),
                   words("date_end_words"), words("non_usual_date_words"),
                   float(service.engine_setting(_SECTION, "date_complete_fill_rate")), words("person_group_words"),
                   words("person_open_words"), words("person_life_words"), words("account_words"), words("physical_words"),
                   words("measure_unit_words"), float(service.engine_setting(_SECTION, "person_distinct_share")),
                   words("change_date_words"), words("period_words"),
                   int(service.engine_setting(_SECTION, "person_list_repeat")), words("age_words"), words("band_words"),
                   words("value_words"), words("person_label_words"),
                   words("person_thing_words"), words("person_private_words"),
                   words("person_title_words"),
                   float(service.engine_setting(_SECTION, "group_distinct_share")),
                   int(service.engine_setting(_SECTION, "person_list_max_values")),
                   int(service.engine_setting(_SECTION, "score_group_max_range")),
                   result_words=words("result_words"), result_description_words=words("result_description_words"))


@dataclass(frozen=True)
class GeneratedSpec:
    """One generated figure: what the catalogue turns into a `metric_builder.MetricSpec` (READY) or a waiting word (WAITING)."""
    metric_id: str
    name: str
    formula: str
    aliases: tuple[str, ...]
    definition: str
    state: str
    table: str
    column: str
    rank: int = RANK_OWN


@dataclass(frozen=True)
class Proposal:
    """One line of the admin page: a column (subject "table.column") with the Build's proposal and the admin's decision."""
    subject: str
    table: str
    column: str
    kind: str  # P_*
    proposal: str  # SUM | AVG | LAST | "" (no preselection)
    certainty: str  # CLEAR | DOUBTFUL
    reason: str  # words
    allowed: tuple[str, ...]  # choices the page may offer
    name: str  # readable name proposed
    date_columns: tuple[str, ...] = ()  # several = the admin chooses the date column
    decision: str = ""  # the admin's stored choice ("" = none)
    decided_by: str = ""
    decided_at: str = ""
    column_type: str = ""  # the column's declared type now; a decision keeps it, so a later other kind is asked again


@dataclass(frozen=True)
class Entry:
    """One line of the catalogue: a table, a permitted column or a proposed product. `operations`: (operation, ready now); one that
    is not ready waits for the admin's confirmation. `parts`: the column a row count counts, or the factors of a product."""
    id: str
    kind: str  # TABLE | COLUMN | PRODUCT
    table: str
    column: str
    name: str
    meaning: str
    role: str  # R_*
    operations: tuple[tuple[str, bool], ...]
    column_type: str = ""
    parts: tuple[tuple[str, str], ...] = ()  # (column, declared type)
    one: str = ""  # a table: what one of its rows is called
    numbered: bool = False  # a table of things without a name column: its key number is the group ("store 1")
    automatic: tuple[str, ...] = ()  # operations ready because the Build recognised the column, not yet confirmed by the admin
    # the knowledge layer (LAYER-FORM.md), filled by `knowledge_layer.enrich`; nothing below changes what can be calculated
    names: tuple[tuple[str, str, str], ...] = ()  # (everyday word, origin, state)
    origin: str = ""  # database | code | ai | learned | admin
    state: str = ""  # sure | doubtful | confirmed | rejected
    evidence: str = ""
    depends_on: tuple[str, ...] = ()
    fingerprint: str = ""  # of what it was learned from
    version: str = ""  # of the program that made it
    row: str = ""  # a table: what ONE ROW is
    shape: str = ""  # a table: thing | event | list_of_values
    date: str = ""  # the usual date (entry id)
    unit: str = ""
    over_things: bool = False  # may be summed over things
    over_time: bool = False  # may be summed over time
    to: str = ""  # a link: the entry it points at
    count: str = ""  # a link: many-to-one | one-to-one
    usual: bool = False  # a link: the admin's usual way
    formula: str = ""  # a figure
    per: tuple[str, ...] = ()  # a figure: what it may be split by
    meaning_from: str = ""  # origin of `meaning`: database | ai | learned | admin | code (made from the name)
    row_from: str = ""  # a table: origin of `row`
    unlikely: bool = False  # a link only equal values point to: listed folded, never a question and not on a table's card
    basis: str = ""  # an amount or quantity: declared | both (name and values agree) | name | facts (`role_basis`)
    changed: str = ""  # the day an update changed it (or what it rests on); it waits for the admin (run-layer L6)
    source: tuple[str, ...] = ()  # read from a file: (file name, sheet or "", reading time)
    pages: int = 0  # a document
    unread: tuple[int, ...] = ()  # a document: the pages whose text could not be read
    doc_state: str = ""  # a document: used | not_read | unreadable
    table_kind: str = ""  # table judgment kind (persons|organisation|thing|event|place|list|link_table|unknown)
    key_member: bool = False  # column belongs to a declared/measured key (may coexist with date role)
    verbs: tuple[str, ...] = ()  # learned: what people say happened ("sold" a table, "hired" a date, "paid" an amount)

    @property
    def ready(self) -> tuple[str, ...]:
        return tuple(op for op, ready in self.operations if ready and op not in self.automatic)

    @property
    def click(self) -> tuple[str, ...]:
        """Offered with a click and "not yet confirmed by your admin"."""
        return tuple(op for op, ready in self.operations if ready and op in self.automatic)

    @property
    def needs_yes(self) -> tuple[str, ...]:
        return tuple(op for op, ready in self.operations if not ready)
    holds: str = ""  # a stock: "single" or "daily" (`_state_of`)
    nullable: bool = True  # the column may be empty
    per_row: str = ""  # the column is itself a result per row (`per_row_of`): never added up, no plain average
    base: str = ""  # the column the admin says it is a share of
    versions: tuple[str, ...] = ()  # the column holds several versions of the same figures: its values
    counts: str = ""  # which of them counts: "only:value", NEWEST, VERSION_ASK, VERSIONS_ALL, "" not said


@dataclass(frozen=True)
class Generated:
    measures: tuple[mg.Measure, ...]
    specs: tuple[GeneratedSpec, ...]
    proposals: tuple[Proposal, ...]
    time_choices: Mapping[str, str]  # plan table name -> date column the admin chose through a measure decision
    entries: tuple[Entry, ...] = ()  # the catalogue


def _text(service: ConfigService, key: str, **values: Any) -> str:
    return str(service.get_message(key, **values))


def words_of(name: str) -> tuple[str, ...]:
    """The words of a column name: snake, camel and digits split; case kept for the name shown, folded for matching."""
    return tuple(w for w in _SPLIT.split(name) if w)


def spoken(name: str) -> str:
    """A name as a person says it ("SalesAmount" -> "sales amount"); an abbreviation in capitals stays as it is."""
    return " ".join(w if len(w) > 1 and w.isupper() else w.lower() for w in words_of(name)) or name


def _other_number(word: str, endings: Sequence[tuple[str, str]]) -> list[str]:
    """The singular or plural forms of one word, by the ending rules "plural:singular" of the settings."""
    out = []
    for plural, singular in endings:
        if word.endswith(plural) and len(word) > len(plural):
            out.append(word[: -len(plural)] + singular)
        if word.endswith(singular) and len(word) > len(singular):
            out.append(word[: len(word) - len(singular)] + plural)
    return out


def table_forms(label: str, settings: Settings) -> tuple[str, ...]:
    """What people may call a table: its spoken name first, the name as written, without a usual prefix (dim_, fact_, tbl_),
    and each in singular and plural. A form two tables share names neither (ask back)."""
    full = spoken(label)
    bases = [full]
    parts = full.split(" ")
    if len(parts) > 1 and parts[0].casefold() in settings.table_prefixes:
        bases.append(" ".join(parts[1:]))
    forms = [full, label]
    for base in bases:
        head, _, last = base.rpartition(" ")
        forms.append(base)
        single = wording.one(last, settings.plural_endings, settings.irregular_words)  # the sentences' own rule
        forms += [f"{head} {w}".strip() for w in (single, wording.many(single, settings.plural_endings,
                                                                  settings.irregular_words))]
    return tuple(dict.fromkeys(forms))


def _one_of(label: str, settings: Settings) -> str:
    """The spoken table name for one row of it: "orders" -> "order", "invoice" stays."""
    return wording.one(label, settings.plural_endings, settings.irregular_words)


def _has(name: str, vocabulary: Collection[str]) -> bool:
    folded = {w.casefold() for w in words_of(name)} | {name.casefold()}
    return bool(folded & set(vocabulary))


def _name_parts(name: str) -> set[str]:
    """The words of a name without digits, and every two neighbouring words written as one ("Adm L Name1" holds "lname")."""
    words = [w for w in (re.sub(r"\d", "", w).casefold() for w in words_of(name)) if w]
    return {*words, *(a + b for a, b in zip(words, words[1:])), "".join(words)}


def says_personal(column: str, settings: Any) -> bool:
    """Whether the name holds a personal word; a band of ages ("age class") is a group, not one person's age."""
    parts = _name_parts(column)
    if parts & settings.age_words and parts & settings.band_words:
        return False
    return _has(column, settings.personal_words)


def is_personal(column: str, settings: Any, table: str = "", by_values: bool = False, cleared: bool = False) -> bool:
    """Whether a column may say something about one person: its words (`personal_words`), a part of its name that names a person
    or where they live (`identity_words`), a name-like column of a table of persons, or what the values and the table say
    (`by_values`: ColumnInfo.about_a_person).
    Such a column is never usable without the admin; in doubt it waits."""
    if says_personal(column, settings) or by_values:
        return True
    if cleared:  # the table and the values say: not about one person (`person_evidence.judge`)
        return False
    words = words_of(column)
    if words and words[-1].casefold() in settings.key_words:
        return False  # a key points at a row; what that row says is judged on its own columns
    parts = _name_parts(column)
    if parts & settings.identity_words:
        return True
    if not table or not parts & settings.person_columns or parts & settings.thing_words:
        return False
    return about_persons(table, settings)


def about_persons(table: str, settings: Any) -> bool:
    """Whether the rows of a table are persons, by its name."""
    return names_one_of(table, settings.person_tables, settings)


def names_one_of(name: str, words: Collection[str], settings: Any) -> bool:
    """Whether a table or column name holds one of the words, in either number ("branches" holds "branch")."""
    parts = _name_parts(name.rsplit(".", 1)[-1])
    parts |= {form for word in parts for form in _other_number(word, settings.plural_endings)}
    return bool(parts & set(words))


def _ident(*parts: str) -> str:
    return _IDENT.sub("_", "_".join((_PREFIX, *parts))).strip("_").lower()


def base_type(declared: str | None) -> str:
    return mg._base_type(declared or "")  # noqa: SLF001


def _is_date(info: discovery.ColumnInfo, settings: Settings) -> bool:
    return base_type(info.type_name) in settings.time_types


def _is_number(info: discovery.ColumnInfo) -> bool:
    return mg.is_numeric_type(info.type_name)


def _value_evidence(info: discovery.ColumnInfo) -> bool:
    """Evidence from the KIND of values (never a value): a numeric declared type, checked, no mixed kinds, more than one value."""
    return (_is_number(info) and info.checked and not info.type_inference_mixed and not info.not_comparable
            and (info.distinct_count is None or info.distinct_count > 1))


def generate(names: Mapping[str, tuple[str, discovery.TableInfo]], usable: Mapping[tuple[str, str], discovery.ColumnInfo],
             keys: Mapping[str, list[tuple[str, ...]]], links: Sequence[mg.Link], decisions: Sequence[Any], taken: Collection[str],
             time_picks: Mapping[str, str], *, config_service: ConfigService, hidden_names: Collection[str] = ()) -> Generated:
    """`names`/`usable`/`keys`/`links`: as `answer_model.build_answer_model` computed them (only usable columns, hidden names out).
    `decisions`: the admin's Confirmations of kind "measure" (others are ignored). `taken`: normalised pack names (fields, KPI ids,
    KPI names and glossary words): a generated name or word equal to one is dropped (the pack wins). `time_picks`: plan table ->
    the admin's table-level date column choice."""
    settings = Settings.read(config_service)
    if not settings.enabled:
        return Generated((), (), (), {})
    chosen = {d.subject: d for d in decisions if getattr(d, "kind", "") == Q_MEASURE and d.choice not in ("", WITHDRAWN)}
    kept = kept_hidden(decisions)
    listable, usable = usable, {p: i for p, i in usable.items() if p not in kept}  # a kept-hidden column enters nothing
    labels = {plan: info.name for plan, info in names.values()}
    keyed = {(t, c) for t, sets in keys.items() for k in sets for c in k}
    proven = [l for l in links if l.accepted]  # an open link proves nothing and takes no sum away
    linked = {(l.child_table, l.child_column) for l in proven} | {(l.parent_table, l.parent_column) for l in proven}
    # a column name used by measure columns in two tables: names carry the table, the short name belongs to several figures
    candidates = [(t, c) for (t, c), i in usable.items() if (_is_number(i) or _is_date(i, settings)) and not i.not_comparable]
    shared = Counter(spoken(c).casefold() for _, c in candidates)
    measures: list[mg.Measure] = []
    specs: list[GeneratedSpec] = []
    proposals: list[Proposal] = []
    time_choices: dict[str, str] = {}
    for plan, info in names.values():
        table = labels[plan]
        table_judgment = getattr(info, "table_judgment", None) or {}
        table_facts = getattr(info, "table_facts", None) or {}
        table_projection = None
        if table_judgment and table_facts:
            from autorag.engine import table_judgment as tj

            table_projection = tj.derive_columns(table_judgment, table_facts, settings=settings)
        forms = table_forms(table, settings)
        currency = next((c.name for c in info.columns if _has(c.name, settings.currency_words)
                         and (plan, c.name) not in kept and not _hidden(c.name, hidden_names)), None)
        dated = tuple(c.name for c in info.columns if (plan, c.name) in usable and _is_date(usable[(plan, c.name)], settings))
        for c in info.columns:
            decision = chosen.get(f"{plan}.{c.name}")
            if decision is not None and decision.time_column and decision.time_column in dated and plan not in time_picks:
                time_choices.setdefault(plan, decision.time_column)
        judged_date = table_judgment.get("usual_date") or (table_judgment.get("named_date") or {}).get("column")
        time = time_picks.get(plan) or time_choices.get(plan) or (judged_date if judged_date in dated else None)
        date_words = _date_words(config_service, plan, time, dated, usable)
        status = _status_column(plan, info, usable, settings)
        status_words = _text(config_service, "MEA-DEF-STATUS", status=status) if status else ""
        row_column = _row_column(plan, info, usable, keys)
        if row_column is not None:  # G2: number of rows, answers at once
            ident = _ident(plan, _ROLE_ROWS)  # ids from the plan name: the same table name in two schemas never shares one
            definition = (_text(config_service, "MEA-DEF-ROWS-STATUS", table=table, status=status) if status
                          else _text(config_service, "MEA-DEF-ROWS", table=table)) + date_words
            measures.append(mg.Measure(ident, plan, row_column, additivity=_ADDITIVE, column_type=usable[(plan, row_column)].type_name,
                                       generated=True, aggregate=mg.ROW_COUNT))
            names_of = [_text(config_service, "MEA-NAME-ROWS",
                              table=wording.many(forms[0], settings.plural_endings, settings.irregular_words))]  # as it is shown
            names_of += [_text(config_service, key, table=form) for form in forms for key in ("MEA-NAME-ROWS", "MEA-ALIAS-ROWS")]
            names_of = list(dict.fromkeys(names_of))
            specs.append(GeneratedSpec(ident, names_of[0], f"COUNT({ident})", tuple(dict.fromkeys(names_of[1:])), definition, READY,
                                       plan, row_column, RANK_COUNT))
        for column in sorted({c for t, c in linked if t == plan and (t, c) in usable and (t, c) not in keyed}):
            ident = _ident(plan, column, _ROLE_KEYS)  # G2: different values of a PROVEN key (the child side of an accepted link)
            measures.append(mg.Measure(ident, plan, column, additivity=_NON_ADDITIVE, column_type=usable[(plan, column)].type_name,
                                       generated=True))
            shown = _shown(config_service, "MEA-NAME-KEYS", column, forms, shared)
            counted = _counted_table(plan, column, proven, labels, settings)
            if counted:  # run-catalog: "number of media types in track", not "number of different media type id"
                shown = (_text(config_service, "MEA-NAME-LINKED", parents=counted, table=forms[0]), *shown)
            specs.append(GeneratedSpec(ident, shown[0], f"COUNT(DISTINCT {ident})", shown[1:],
                                       _text(config_service, "MEA-DEF-KEYS", column=column, table=table) + date_words, READY, plan,
                                       column, RANK_COUNT))
        bases = tuple(c.name for c in info.columns if (plan, c.name) in usable and _is_number(usable[(plan, c.name)])
                      and (plan, c.name) not in keyed and (plan, c.name) not in linked and not is_coded(c.name, settings)
                      and not per_row_of(c.name, usable[(plan, c.name)], settings))
        for c in info.columns:
            place = (plan, c.name)
            column_info = listable.get(place)
            if column_info is not None and column_info.versions:  # also a text column: one question, no figure of it
                proposals.append(_version_proposal(config_service, plan, table, column_info,
                                                   chosen.get(f"{plan}.{c.name}")))
                continue
            if column_info is None or place in keyed or place in linked or column_info.not_comparable:
                continue
            if is_coded(c.name, settings):
                continue  # ids, codes, years, phone and postal numbers: no measure
            date, number = _is_date(column_info, settings), _is_number(column_info)
            if not (date or number) or column_info.looks == DATE_NUMBER:
                continue
            subject = f"{plan}.{c.name}"
            decision = chosen.get(subject)
            if decision is not None and decision.choice == HIDDEN:
                proposals.append(_proposal(config_service, settings, plan, table, c.name, column_info, dated, shared, decision,
                                           currency=currency, bases=bases,
                                           role=(table_projection or {}).get(c.name, {}).get("role", "")))
                continue
            base = _ident(plan, c.name)
            kind_ok = decision is None or not decision.column_kind or decision.column_kind == base_type(column_info.type_name)
            confirmed = decision.choice if decision is not None and kind_ok else ""
            role = (table_projection or {}).get(c.name, {}).get("role", "")
            if number and _per_piece(c.name, info, settings):
                role = R_PRICE
            single = _state_of(plan, info, usable, settings) == "single"
            allowed = _allowed(c.name, settings, number, role, single, column_info.cumulative,
                               _is_rate(c.name, column_info, settings))
            per_row = per_row_of(c.name, column_info, settings)
            if confirmed == AMOUNT and per_row in ("", "values"):
                confirmed, per_row = SUM, ""
            if per_row:
                allowed = (AVG, USE, HIDDEN) if confirmed == EACH else (USE, HIDDEN)
                confirmed = AVG if confirmed == EACH else confirmed
            if confirmed and confirmed not in allowed:
                confirmed = ""  # a choice the rules forbid (sum of a rate) is never used, whatever is stored
            additivity = _ADDITIVE if confirmed in (SUM, AVG) else _NON_ADDITIVE
            measures.append(mg.Measure(base, plan, c.name, additivity=additivity, column_type=column_info.type_name, generated=True))
            offset = base_type(column_info.type_name) in _OFFSET_TYPES
            extra = status_words + (_text(config_service, "MEA-DEF-OFFSET", column=c.name) if offset else "")
            own = decision if confirmed else None
            proposal = _proposal(config_service, settings, plan, table, c.name, column_info, dated, shared, decision, kind_ok,
                                 currency, role, single, bases)
            if ((_mixed(info, settings) or _unit_unsaid(c.name, settings, info)) and role in (R_AMOUNT, R_PRICE, R_QUANTITY)
                    and proposal.certainty != DOUBTFUL):  # a reason already given stays
                proposal = replace(proposal, proposal="", certainty=DOUBTFUL,
                                   reason=_text(config_service, "MEA-WHY-DOUBT", column=c.name))
            proposals.append(proposal)
            if proposal.kind == P_PERSONAL and not confirmed:
                continue
            for role, key in (("MIN", "MEA-NAME-MIN-DATE" if date else "MEA-NAME-MIN"), ("MAX", "MEA-NAME-MAX-DATE" if date else "MEA-NAME-MAX")):
                shown = _shown(config_service, key, c.name, forms, shared, own, bare_words=confirmed == USE)
                definition = _text(config_service, f"MEA-DEF-{role}", column=c.name, table=table) + extra
                specs.append(GeneratedSpec(f"{base}_{role.lower()}", shown[0], f"{role}({base})", shown[1:], definition,
                                           READY if confirmed else WAITING, plan, c.name, RANK_EXTREME))
            for choice, key, formula_of in ((SUM, "MEA-NAME-SUM", "SUM({})"), (AVG, "MEA-NAME-AVG", "AVG({})"),
                                            (LAST, "MEA-NAME-LAST", "SUM({})")):
                if choice not in allowed or (confirmed and confirmed != choice):
                    continue  # a choice the rules forbid is never offered; once decided, the other choices are not waiting
                ident = f"{base}_{_ROLE_LAST}" if choice == LAST else f"{base}_{choice}"
                state = READY if confirmed == choice else WAITING
                if choice == LAST and state == READY:
                    measures.append(mg.Measure(ident, plan, c.name, additivity=_SEMI_LAST, column_type=column_info.type_name,
                                               generated=True))
                measure_name = ident if choice == LAST else base
                shown = _shown(config_service, key, c.name, forms, shared, own)
                if choice == SUM and not getattr(own, "name", ""):  # run-catalog: "total <column> of <table>"
                    shown = (_text(config_service, "MEA-NAME-SUM-OF", column=spoken(c.name), table=forms[0]), *shown)
                definition = (_text(config_service, f"MEA-DEF-{choice.upper()}", column=c.name, table=table)
                              + status_words + date_words)
                specs.append(GeneratedSpec(f"{base}_{choice}", shown[0], formula_of.format(measure_name), shown[1:], definition,
                                           state, plan, c.name, RANK_OWN))
            if confirmed == SUM and proposal.kind == P_AMOUNT:  # an amount that may be summed also has its average per row
                short = _shown(config_service, "MEA-NAME-AVG", c.name, forms, shared, own)
                per = _text(config_service, "MEA-NAME-AVG-PER", column=str(own.name or spoken(c.name)), table=_one_of(forms[0], settings))
                definition = (_text(config_service, "MEA-DEF-AVG", column=c.name, table=table) + status_words + date_words)
                specs.append(GeneratedSpec(f"{base}_{AVG}", per, f"AVG({base})", short, definition, READY, plan, c.name, RANK_OWN))
        for c in info.columns:  # G8: hidden by the privacy rule "few values": a proposal, never used before the admin's review
            if ((plan, c.name) not in usable and c.sensitive and c.sensitive_reason == _FEW_VALUES_REASON
                    and not _hidden(c.name, hidden_names)):  # a hidden name is never named, not even in the admin list
                decided = chosen.get(f"{plan}.{c.name}")
                offer = (USE, HIDDEN) if _is_number(c) or _is_date(c, settings) else ()  # a text of few values stays hidden
                proposals.append(Proposal(f"{plan}.{c.name}", plan, c.name, P_FEW_VALUES, "", DOUBTFUL,
                                          _text(config_service, "MEA-WHY-FEW-VALUES"), offer, spoken(c.name),
                                          decision=decided.choice if decided is not None else ""))
    listed = {p.subject for p in proposals}
    for plan, info in names.values():  # K1: every other column the model may use is offered too: use it or keep it hidden
        for c in info.columns:
            subject, place = f"{plan}.{c.name}", (plan, c.name)
            if subject in listed or place not in listable:
                continue
            proposals.append(_plain_proposal(config_service, settings, plan, labels[plan], listable[place], place in keyed or
                                             place in linked, chosen.get(subject)))
    entries = _catalogue(config_service, settings, names, usable, listable, keys, keyed, linked, chosen, shared)
    found_alone = {e.id for e in entries if e.automatic}
    for entry in [e for e in entries if e.kind == PRODUCT]:
        price_times_count = _product_proposal(config_service, settings, entry, chosen.get(entry.id))
        if _product_agrees(entry, usable, entries, _mixed(next(i for p, i in names.values() if p == entry.table), settings),
                           settings):
            price_times_count = replace(price_times_count, certainty=CLEAR)
        proposals.append(price_times_count)
        found = _product_figures(entry, chosen.get(entry.id))
        measures += found[0]
        specs += found[1]
    for plan, info in names.values():  # one card for the names of a table about persons, not one question per column
        held = {f"{plan}.{c}" for c in name_columns(info.name, info, settings) if (plan, c) in listable}
        if not held:
            continue
        decision = next((d for d in decisions if getattr(d, "kind", "") == Q_MEASURE and d.subject == f"{plan}.{_NAMES}"), None)
        stored = decision.choice if decision is not None and decision.choice != WITHDRAWN else ""
        thing = _one_of(table_forms(info.name, settings)[0], settings)
        proposals = [p for p in proposals if p.subject not in held or p.decision]
        proposals.append(Proposal(f"{plan}.{_NAMES}", plan, _NAMES, P_NAMES, "", DOUBTFUL,
                                  _text(config_service, "MEA-WHY-NAMES", table=thing), (USE, HIDDEN),
                                  _text(config_service, "MEA-NAMES", table=thing), (), stored,
                                  getattr(decision, "by", "") if stored else "", getattr(decision, "at", "") if stored else ""))
    for plan, info in names.values():  # L2c: PROTECTED IS NOT ASKED; a question only where hiding blocks something needed
        lines = {p.subject for p in proposals if p.table == plan and p.kind in (P_PERSONAL, P_NAMES) and not p.decision}
        proposals = [replace(p, certainty=CLEAR, proposal=HIDDEN) if p.subject in lines else p for p in proposals]
        blocking = [c.name for c in info.columns if f"{plan}.{c.name}" in lines and (plan, c.name) in listable
                    and _blocks(listable[(plan, c.name)], (plan, c.name) in linked, info.row_count, config_service)]
        if not blocking:
            continue
        decision = next((d for d in decisions if getattr(d, "kind", "") == Q_MEASURE and d.subject == f"{plan}.{_PERSONS}"), None)
        stored = decision.choice if decision is not None and decision.choice != WITHDRAWN else ""
        thing = table_forms(info.name, settings)[0]
        groups = [c.name for c in info.columns if (plan, c.name) in listable and listable[(plan, c.name)].crowd]
        reason = _text(config_service, "MEA-WHY-PERSONS-TABLE", table=thing, columns=", ".join(blocking),
                       groups=", ".join(groups) or _text(config_service, "MEA-NONE"))
        proposals.append(Proposal(f"{plan}.{_PERSONS}", plan, _PERSONS, P_PERSONAL, "", DOUBTFUL, reason, (HIDDEN,),
                                  _text(config_service, "MEA-PERSONS", table=thing), (), stored,
                                  getattr(decision, "by", "") if stored else "", getattr(decision, "at", "") if stored else ""))
    proposals = [replace(p, reason=f"{p.reason} {_text(config_service, 'MEA-AUTO')}")
                 if p.subject in found_alone and not p.decision else p for p in proposals]
    specs = _drop_taken(specs, taken)
    measures = _checked(measures, specs)
    checked = {m.id for m in measures}
    specs = [replace(s, metric_id=_FIGURE + s.metric_id[len(_PREFIX):]) for s in specs
             if s.state == WAITING or _formula_names(s.formula) <= checked]  # figure ids never equal a measure id
    return Generated(tuple(measures), tuple(specs), tuple(sorted(proposals, key=lambda p: p.subject)), time_choices, entries)


MONTH_FORMS = ("month", "month_number")  # a text column whose every value is a month (discovery `date_form`)


def is_coded(column: str, settings: Settings) -> bool:
    """A name that says the value identifies or codes something ("order number"), and not how many there are ("number of
    seats", "num students")."""
    if not _has(column, settings.no_measure_words):
        return False
    words = [w.casefold() for w in words_of(column)]
    for place, word in enumerate(words[:-1]):
        if word in settings.count_number_words:
            last = words[-1]
            plural = last != _one_of(last, settings)
            if words[place + 1] in settings.count_joiners or plural:
                return False
    return True


def _state_of(plan: str, info: discovery.TableInfo, usable: Mapping[tuple[str, str], discovery.ColumnInfo],
              settings: Settings) -> str:
    """How a figure that describes a state (a stock, a balance) stands in this table: "single" (one row per thing, no date of
    its own), "daily" (one row per thing and date), "" (neither is proven by a key)."""
    dates = {c.name for c in info.columns if (plan, c.name) in usable
             and (_is_date(usable[(plan, c.name)], settings) or usable[(plan, c.name)].looks == DATE_NUMBER)
             and not _name_parts(c.name) & settings.bookkeeping_words}
    keys = [tuple(k) for k in (info.primary_key, *info.unique_keys) if k]
    if not dates:
        # doubt, so the admin decides: rows that only say when they were made, or a period written as text or a number,
        # can be a history
        records = [_name_parts(c.name) for c in info.columns if _name_parts(c.name) & settings.bookkeeping_words]
        history = (records and not any(parts & settings.change_date_words for parts in records)) or any(
            c.date_form or _name_parts(c.name) & settings.period_words
            for c in info.columns if not _name_parts(c.name) & settings.bookkeeping_words)
        return "single" if keys and not history else ""
    return "daily" if any(len(k) > 1 and dates & set(k) for k in keys) else ""


def _per_piece(column: str, info: discovery.TableInfo, settings: Settings) -> bool:
    """A price, cost or weight of one piece: one row per thing (a key, no event) and no quantity beside it."""
    parts = _name_parts(column)
    if not parts & settings.per_piece_words or parts & settings.whole_amount_words:
        return False
    judgment = getattr(info, "table_judgment", None) or {}
    return bool(info.primary_key) and judgment.get("kind") not in ("", None, "event", "link_table") and not any(
        _has(c.name, settings.quantity_words) or _has(c.name, settings.stock_words) for c in info.columns if c.name != column)


def _role(column: str, info: discovery.ColumnInfo, settings: Settings, personal: bool, linked: bool, keyed: bool = False) -> str:
    """Delegate column role derivation to ``table_judgment._role_for_column`` as the single source of truth."""
    from autorag.engine import table_judgment as tj

    item = {
        "type": info.type_name,
        "date_candidate": _is_date(info, settings) or info.date_form in MONTH_FORMS or info.looks == DATE_NUMBER,
        "looks": info.looks or None,
    }
    role = tj._role_for_column(  # noqa: SLF001
        column,
        item,
        settings,
        protected=personal,
        is_key=bool(keyed and _is_number(info)),
        is_fk=linked,
    )
    if role in (R_AMOUNT, R_QUANTITY, R_STOCK, R_UNKNOWN) and _is_rate(column, info, settings):
        return R_PRICE  # a rate, never added up
    return role


def role_basis(column: str, info: discovery.ColumnInfo, settings: Settings, role: str, rows: int | None, few: int) -> str:
    """What the role of an amount or a quantity rests on. "declared" (a money type) and "both" (the name says it and the
    measured facts agree) may be added with a click; "name" and "facts" alone never may without the admin's Yes."""
    if role not in (R_AMOUNT, R_QUANTITY):
        return ""
    if base_type(info.type_name) in _MONEY_TYPES:
        return "declared"
    words = settings.quantity_words if role == R_QUANTITY else (*settings.amount_words, *settings.money_words)
    if not _has(column, words):
        return "facts"
    return "name" if missing_facts(info, settings, rows, few, role) else "both"


def _blocks(info: discovery.ColumnInfo, linked: bool, rows: int | None, service: ConfigService) -> bool:
    """Whether hiding this column takes something people need: a link, or a grouping (it is hidden only because of its table,
    its values repeat, and nothing in them says it names a person)."""
    if linked:
        return True
    share = float(service.engine_setting(_SECTION, "person_distinct_share"))
    return info.person == "person_table" and bool(info.distinct_count) and info.distinct_count < share * (rows or 0)


def missing_facts(info: discovery.ColumnInfo, settings: Settings, rows: int | None, few: int,
                  role: str = "") -> tuple[str, ...]:
    """What the measured facts do not confirm of an amount or a quantity its name claims (ids of texts); () = they agree."""
    whole = base_type(info.type_name) in settings.integer_discount_types
    missing = []
    if not rows or rows < few:
        missing.append("LAYER-FACT-ROWS")
    if role != R_QUANTITY and info.distinct_count is not None and info.distinct_count < 2:
        missing.append("LAYER-FACT-DIFFERS")
    if whole and info.negative:
        missing.append("LAYER-FACT-NOT-NEGATIVE")
    if whole and info.running:
        missing.append("LAYER-FACT-RUNNING")  # one after the other: a running number, whatever it is called
    return tuple(missing)


def _as_number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _column_operations(column: str, info: discovery.ColumnInfo, settings: Settings, role: str, decision: Any,
                       personal: bool, mixed: bool = False, basis: str = "both",
                       state: str = "", unsaid: bool = False,
                       result: str = "") -> tuple[tuple[tuple[str, bool], ...], tuple[str, ...]]:
    """The operations of one column, as `_allowed` and the admin's one decision say: counting different values at once (a personal
    column only after "use"), everything that shows or adds a value after the confirmation."""
    kind_ok = decision is None or not decision.column_kind or decision.column_kind == base_type(info.type_name)
    confirmed = decision.choice if decision is not None and kind_ok else ""
    if info.not_comparable:
        return (), ()
    if info.coded:  # one-way codes: how many different ones, and nothing else
        return ((DIFFERENT, True),), ()
    found = [(DIFFERENT, not personal or bool(confirmed))]
    date, number = _is_date(info, settings), _is_number(info)
    if role in (R_ID, R_YESNO) or is_coded(column, settings) or not (date or number) or info.looks == DATE_NUMBER:
        return tuple(found), ()
    allowed = _allowed(column, settings, number and not date, role, state == "single", info.cumulative,
                       _is_rate(column, info, settings))
    if confirmed == AMOUNT and result in ("", "values"):
        confirmed, result = SUM, ""
    if result:  # never added up; a plain average only after "one measured value per row"
        allowed = (AVG, USE, HIDDEN) if confirmed == EACH else (USE, HIDDEN)
        confirmed = AVG if confirmed == EACH else confirmed
    confirmed = confirmed if confirmed in allowed else ""
    for choice, operation in ((SUM, OP_SUM), (AVG, OP_AVG), (LAST, OP_LAST)):
        if choice in allowed:
            amount = choice == AVG and confirmed == SUM  # what the admin lets add up is an amount
            found.append((operation, confirmed == choice or amount))
    found += [(OP_MIN, bool(confirmed)), (OP_MAX, bool(confirmed))]
    # plain calculations need no admin: smallest, largest and average of a number; the sum only of what is an amount or a
    # quantity. A withdrawn or hidden column, a personal one and money in several currencies wait as before.
    if personal or (decision is not None and decision.choice in (WITHDRAWN, HIDDEN, WAITS)) or (
            mixed and ((role in (R_AMOUNT, R_PRICE) and basis != "facts") or _has(column, settings.money_words))):
        return tuple(found), ()
    plain = {OP_MIN, OP_MAX}
    if AVG in allowed:
        plain.add(OP_AVG)
    if decision is None and SUM in allowed and basis in ("both", "declared") and not _has(column, settings.doubtful_words) \
            and not (mixed and role == R_QUANTITY) and not unsaid:
        plain.add(OP_SUM)
    # a state (stock, balance) proven by its key: added over things, in a daily table only on one day (the newest)
    if (role == R_STOCK and state and decision is None and not result and not info.negative and not info.cumulative
            and not _has(column, settings.doubtful_words)):
        if state == "single":
            plain.add(OP_SUM)
        else:
            found.append((OP_SUM, False))  # "the total": `catalogue.prepare` reads it on one day
            plain |= {OP_SUM, OP_LAST}
    automatic = tuple(op for op, ready in found if not ready and op in plain)
    return tuple((op, ready or op in plain) for op, ready in found), automatic


def _mixed(info: discovery.TableInfo, settings: Settings) -> bool:
    """A table with a column that names a currency or a unit: its numbers may be in several of them."""
    return any(_has(c.name, settings.currency_words) or (
        _names_a_unit(c.name, settings) and not mg.is_numeric_type(c.type_name)) for c in info.columns)


def _unit_unsaid(column: str, settings: Settings, info: discovery.TableInfo | None = None) -> bool:
    """A physical quantity whose name does not say its unit: rows may hold different ones."""
    parts = _name_parts(column)
    if parts & settings.measure_unit_words:
        return False
    if parts & settings.physical_words:
        return True
    # a bare "value" beside a column that says what kind of reading it is: each kind may have its own unit
    return bool(info and parts & settings.value_words and not parts & (set(settings.money_words) - settings.value_words) and any(
        c.name != column and _name_parts(c.name) & settings.person_group_words and not _is_number(c)
        and (c.distinct_count or 0) > 1 for c in info.columns))


def _names_a_unit(column: str, settings: Settings) -> bool:
    """"unit", "unit code", "weight uom"; not "quantity per unit", which describes a pack."""
    words = [w.casefold() for w in words_of(column)]
    return bool(words) and "per" not in words and (bool({words[0], words[-1]} & settings.unit_words)
                                                   or any(words[-1].endswith(u) for u in settings.unit_words))


def _products(plan: str, info: discovery.TableInfo, usable: Mapping[tuple[str, str], discovery.ColumnInfo],
              settings: Settings, excluded: Collection[tuple[str, str]]) -> list[tuple[str, ...]]:
    """(price, quantity[, discount]) of one table from role projection: one price, one quantity, and at most one discount."""
    projected = None
    if getattr(info, "table_judgment", None) and getattr(info, "table_facts", None):
        from autorag.engine import table_judgment as tj

        projected = tj.derive_columns(info.table_judgment, info.table_facts, settings=settings)
    numbers = [c.name for c in info.columns if (plan, c.name) in usable and (plan, c.name) not in excluded
               and _is_number(usable[(plan, c.name)]) and not usable[(plan, c.name)].not_comparable
               and not is_coded(c.name, settings)]
    discounts = [c for c in numbers if _has(c, settings.discount_words)]
    numbers = [c for c in numbers if not usable[(plan, c)].cumulative and usable[(plan, c)].looks != DATE_NUMBER]
    if projected is not None:
        prices = [c for c in numbers if c not in discounts and projected.get(c, {}).get("role") == R_PRICE
                  and projected.get(c, {}).get("bad_values") in (None, 0)
                  and _has(c, settings.price_words) and not _has(c, settings.average_words)]
        amounts = [c for c in numbers if c not in discounts and c not in prices
                   and projected.get(c, {}).get("role") == R_QUANTITY
                   and projected.get(c, {}).get("bad_values") in (None, 0)
                   and not _has(c, settings.doubtful_words)]
    else:
        prices = [c for c in numbers if c not in discounts and _has(c, settings.price_words) and not _has(c, settings.average_words)]
        amounts = [c for c in numbers if c not in discounts and c not in prices and _has(c, settings.quantity_words)
                   and not _has(c, settings.stock_words) and not _has(c, settings.doubtful_words)]
    if len(prices) != 1 or len(amounts) != 1:
        return []
    # the stored values decide whether a discount is a part of 1, never the declared type
    fraction = [c for c in discounts if usable[(plan, c)].part_of_one]
    return [(prices[0], amounts[0], *(fraction if len(discounts) == 1 else ()))]


def _left_out(plan: str, info: discovery.TableInfo, usable: Mapping[tuple[str, str], discovery.ColumnInfo],
              settings: Settings, factors: Sequence[str]) -> list[str]:
    """Columns that by name or values can be a discount, rebate or share and are not part of the product."""
    out = []
    for column in info.columns:
        found = usable.get((plan, column.name))
        if found is None or column.name in factors or not _is_number(found) or is_coded(column.name, settings):
            continue
        if found.part_of_one or _name_parts(column.name) & (settings.discount_words | settings.discount_hint_words):
            out.append(column.name)
    return out


def _catalogue(service: ConfigService, settings: Settings, names: Mapping[str, tuple[str, discovery.TableInfo]],
               usable: Mapping[tuple[str, str], discovery.ColumnInfo], listable: Mapping[tuple[str, str], discovery.ColumnInfo],
               keys: Mapping[str, list[tuple[str, ...]]], keyed: Collection[tuple[str, str]],
               linked: Collection[tuple[str, str]], chosen: Mapping[str, Any], shared: Counter[str]) -> tuple[Entry, ...]:
    """One line per table, permitted column and product. A column the admin keeps hidden is not listed."""
    entries: list[Entry] = []
    for plan, info in names.values():
        table = info.name
        one = _one_of(table_forms(table, settings)[0], settings)
        row_column = _row_column(plan, info, usable, keys)
        judgment = getattr(info, "table_judgment", None) or {}
        t_kind = str(judgment.get("kind") or "")
        if row_column is not None:
            entries.append(Entry(plan, TABLE, plan, "", table_forms(table, settings)[0],
                                 _text(service, "CAT-MEANING-TABLE", table=one), R_TABLE, ((ROWS, True), (SHARE, True)),
                                 parts=((row_column, usable[(plan, row_column)].type_name),), one=one,
                                 numbered=not (info.persons or t_kind == "persons" or about_persons(table, settings))
                                 and not any(_has(c.name, settings.name_words) for c in info.columns),
                                 table_kind=t_kind))
        for c in info.columns:
            place = (plan, c.name)
            found = usable.get(place)
            if found is None:
                continue
            decision = chosen.get(f"{plan}.{c.name}")
            personal = not found.coded and is_personal(c.name, settings, table, found.about_a_person, found.cleared)
            is_key_col = place in keyed or c.name in info.primary_key
            role = _role(c.name, found, settings, personal, place in linked or c.name in info.primary_key, place in keyed)
            if role in (R_AMOUNT, R_PRICE, R_UNKNOWN) and _per_piece(c.name, info, settings):
                role = R_PRICE
            state = _state_of(plan, info, usable, settings) if role == R_STOCK else ""
            basis = role_basis(c.name, found, settings, role, info.row_count,
                               int(service.load().get("auto_build.min_value_check_rows")))
            result = per_row_of(c.name, found, settings) if role not in (R_ID, R_YESNO) else ""
            operations, automatic = _column_operations(c.name, found, settings, role, decision, personal, _mixed(info, settings),
                                                       basis, state, _unit_unsaid(c.name, settings, info), result)
            choice = str(getattr(decision, "choice", "") or "")
            if found.versions:  # its values name a version: they are never a figure
                operations = tuple((op, ready) for op, ready in operations if op not in (OP_SUM, OP_AVG, OP_LAST))
                automatic = tuple(op for op in automatic if op not in (OP_SUM, OP_AVG, OP_LAST))
            if (OP_SUM in dict(operations)) and state != "daily":
                operations += ((SHARE, dict(operations)[OP_SUM]),)
            name = str(getattr(decision, "name", "") or "") or spoken(c.name)
            said = R_UNKNOWN if basis == "facts" else role  # the sentence claims no more than is known
            meaning = _text(service, f"CAT-MEANING-{said.upper()}", column=spoken(c.name), table=one)
            if OP_SUM in automatic:
                automatic += (SHARE,)
            entries.append(Entry(f"{plan}.{c.name}", COLUMN, plan, c.name, name, meaning, role, operations, found.type_name,
                                 automatic=automatic, basis=basis, table_kind=t_kind, key_member=is_key_col, holds=state,
                                 per_row=result if choice not in (EACH, AMOUNT) else "",
                                 base=choice[len(OF):] if result and choice.startswith(OF) else "",
                                 versions=found.versions,
                                 counts=choice if found.versions and choice in version_choices(found.versions) else "",
                                 nullable=c.nullable and c.name not in info.primary_key))
        for factors in _products(plan, info, usable, settings, ()):
            subject = f"{plan}.{'*'.join(factors[:2])}"
            decision = chosen.get(subject)
            if decision is not None and decision.choice == HIDDEN:
                ready = False
            else:
                ready = decision is not None and decision.choice == SUM
            automatic: tuple[str, ...] = ()  # a price times a count is always the admin's Yes (LAYER-FORM 0a)
            words = {"price": spoken(factors[0]), "quantity": spoken(factors[1]), "table": one}
            if len(factors) > 2:
                words["discount"] = spoken(factors[2])
            formula = _text(service, "CAT-PRODUCT-DISCOUNT" if len(factors) > 2 else "CAT-PRODUCT", **words)
            left = _left_out(plan, info, usable, settings, factors)
            if left:
                formula += " " + _text(service, "CAT-PRODUCT-LEFT-OUT", columns=", ".join(spoken(n) for n in left))
            name = str(getattr(decision, "name", "") or "") or _text(service, "CAT-PRODUCT-NAME", **words)
            entries.append(Entry(subject, PRODUCT, plan, "*".join(factors[:2]), name, formula, R_AMOUNT,
                                 tuple((op, ready or bool(automatic)) for op in (OP_SUM, OP_AVG, OP_MIN, OP_MAX, SHARE)),
                                 parts=tuple((f, usable[(plan, f)].type_name) for f in factors), automatic=automatic))
    return tuple(entries)


def product_formula(measures: Sequence[str]) -> str:
    """price * quantity, less the discount (a part of 1) when there is one."""
    price, quantity, *discount = measures
    return f"{price} * {quantity}" + (f" * (1 - {discount[0]})" if discount else "")


def product_measures(entry: Entry, additivity: str) -> list[mg.Measure]:
    """The factors as measures of their own: they are read only inside the product (a price alone is never added up)."""
    return [mg.Measure(_ident(entry.table, column, PRODUCT), entry.table, column, additivity=additivity, column_type=kind,
                       generated=True) for column, kind in entry.parts]


def _product_figures(entry: Entry, decision: Any) -> tuple[list[mg.Measure], list[GeneratedSpec]]:
    """The confirmed product as a figure of its own (its total), under the admin's or the Build's name."""
    if decision is None or decision.choice != SUM:
        return [], []
    measures = product_measures(entry, _ADDITIVE)
    spec = GeneratedSpec(f"{_ident(entry.table, entry.column)}_{SUM}", entry.name, f"SUM({product_formula([m.id for m in measures])})",
                         tuple(getattr(decision, "words", ()) or ()), entry.meaning, READY, entry.table, entry.column, RANK_OWN)
    return measures, [spec]


def _product_agrees(entry: Entry, usable: Mapping[tuple[str, str], discovery.ColumnInfo], entries: Sequence[Entry],
                    mixed: bool, settings: Settings) -> bool:
    """Name and measured facts agree on both factors: the quantity counts (`role_basis` "both"), the price is money or has
    decimals, is never negative, is no list or planned price, and no second currency or unit stands beside it."""
    (price, price_type), (quantity, _) = entry.parts[0], entry.parts[1]
    counted = next((e for e in entries if e.id == f"{entry.table}.{quantity}"), None)
    found = usable[(entry.table, price)]
    return (not mixed and counted is not None and counted.basis == "both" and not found.negative
            and not _has(price, settings.doubtful_words - settings.unit_words)  # a "unit price" is the price
            and base_type(price_type) not in settings.integer_discount_types)


def _product_proposal(service: ConfigService, settings: Settings, entry: Entry, decision: Any) -> Proposal:
    stored = decision.choice if decision is not None and decision.choice != WITHDRAWN else ""
    return Proposal(entry.id, entry.table, entry.column, P_PRODUCT, SUM, DOUBTFUL, entry.meaning, (SUM, HIDDEN), entry.name, (),
                    stored, getattr(decision, "by", "") if stored else "", getattr(decision, "at", "") if stored else "")


def kept_hidden(decisions: Sequence[Any]) -> frozenset[tuple[str, str]]:
    """(plan table, column) of every column the administrator keeps hidden. The one rule for "Keep hidden": whatever the kind of
    values became meanwhile, the column stays hidden until the administrator says otherwise."""
    return frozenset(tuple(d.subject.rsplit(".", 1)) for d in decisions  # type: ignore[misc]
                     if getattr(d, "kind", "") == Q_MEASURE and d.choice == HIDDEN)


def name_columns(table: str, info: discovery.TableInfo, settings: Settings) -> tuple[str, ...]:
    """The columns of a table about persons that hold their names."""
    judgment = getattr(info, "table_judgment", None) or {}
    if judgment.get("kind") != "persons":
        return ()
    own = {w.casefold() for form in table_forms(table, settings) for w in words_of(form)}
    return tuple(c.name for c in info.columns
                 if (_name_parts(c.name) & settings.person_name_words
                     or _name_parts(c.name) & settings.person_label_words and _name_parts(c.name) & own)
                 and not c.coded and is_personal(c.name, settings, table, c.about_a_person, c.cleared))


def expand_names(decisions: Sequence[Any], names: Mapping[str, tuple[str, discovery.TableInfo]],
                 settings: Settings) -> tuple[Any, ...]:
    """The one Yes of a table's name card, as the decision of each of its name columns (an own decision of a column wins)."""
    said = {d.subject for d in decisions if getattr(d, "kind", "") == Q_MEASURE}
    out = list(decisions)
    for plan, info in names.values():
        card = next((d for d in decisions if getattr(d, "kind", "") == Q_MEASURE and d.subject == f"{plan}.{_NAMES}"
                     and d.choice == USE), None)
        if card is not None:
            out += [replace(card, subject=f"{plan}.{column}", table=plan, column=column)
                    for column in name_columns(info.name, info, settings) if f"{plan}.{column}" not in said]
    return tuple(out)


def used_columns(decisions: Sequence[Any]) -> frozenset[tuple[str, str]]:
    """(plan table, column) of every column the administrator confirmed for use."""
    return frozenset(tuple(d.subject.rsplit(".", 1)) for d in decisions  # type: ignore[misc]
                     if getattr(d, "kind", "") == Q_MEASURE and d.choice not in ("", WITHDRAWN, WAITS, HIDDEN))


def _plain_proposal(service: ConfigService, settings: Settings, plan: str, table: str, info: discovery.ColumnInfo, is_key: bool,
                    decision: Any) -> Proposal:
    column = info.name
    if not info.coded and is_personal(column, settings, table, info.about_a_person, info.cleared):
        kind, proposal, certainty, why = P_PERSONAL, "", DOUBTFUL, "MEA-WHY-PERSON-ASK" if info.person else "MEA-WHY-PERSONAL"
    elif is_key or _has(column, settings.no_measure_words):
        kind, proposal, certainty, why = P_KEY, USE, CLEAR, "MEA-WHY-KEY"
    elif mg._base_type(info.type_name or "") in settings.group_types:  # noqa: SLF001
        kind, proposal, certainty, why = P_GROUP, USE, CLEAR, "MEA-WHY-GROUP"
    else:
        kind, proposal, certainty, why = P_OTHER, USE, CLEAR, "MEA-WHY-OTHER"
    stored = decision.choice if decision is not None and decision.choice != WAITS else ""
    return Proposal(f"{plan}.{column}", plan, column, kind, proposal, certainty, _text(service, why, column=column, table=table),
                    (USE, HIDDEN), (decision.name if decision is not None and decision.name else spoken(column)), (), stored,
                    getattr(decision, "by", "") if stored else "", getattr(decision, "at", "") if stored else "",
                    info.type_name or "")


def _hidden(name: str, hidden_names: Collection[str]) -> bool:
    from autorag.engine import knowledge_model as km  # the one hidden-name rule (answer_model.usable_columns uses the same)

    hidden = tuple(hidden_names)
    return bool(hidden) and km.redact_hidden(name, hidden) != name


def _formula_names(formula: str) -> set[str]:
    return set(re.findall(rf"\b{_PREFIX}_[a-z0-9_]+\b", formula))


def _checked(measures: list[mg.Measure], specs: list[GeneratedSpec]) -> list[mg.Measure]:
    """Every formula through the existing formula check (the same as pack formulas); a measure only used by refused formulas goes."""
    by_id = {m.id: m for m in measures}
    good: set[str] = set()
    for spec in specs:
        if spec.state != READY:
            continue
        check = fa.check_formula(spec.formula, measures=by_id, dimensions={})
        if check.ok:
            good |= _formula_names(spec.formula)
    return [m for m in measures if m.id in good]


def _row_column(plan: str, info: discovery.TableInfo, usable: Mapping[tuple[str, str], discovery.ColumnInfo],
                keys: Mapping[str, list[tuple[str, ...]]]) -> str | None:
    """The column a row count counts: a column of the first proven key (never empty), else a usable column that is never empty."""
    for key in keys.get(plan, ()):
        for column in key:
            if (plan, column) in usable:
                return column
    for c in info.columns:
        if (plan, c.name) in usable and not usable[(plan, c.name)].not_comparable and (
                not c.nullable or (c.fill_rate is not None and c.fill_rate >= 1)):
            return c.name
    return None


def _status_column(plan: str, info: discovery.TableInfo, usable: Mapping[tuple[str, str], discovery.ColumnInfo],
                   settings: Settings) -> str | None:
    """The first status-like column. In a table that holds an address, a column about "state" is a region, never a status."""
    address = any(_has(c.name, settings.address_words) for c in info.columns)
    for c in info.columns:
        if (plan, c.name) in usable and _has(c.name, settings.status_words):
            if not (address and _has(c.name, settings.region_words)):
                return c.name
    return None


def _date_words(service: ConfigService, plan: str, time: str | None, dated: Sequence[str],
                usable: Mapping[tuple[str, str], discovery.ColumnInfo]) -> str:
    """G5: the definition names the date column used; several without a choice = "all dates" (a period question is refused)."""
    if time:
        offset = base_type(usable[(plan, time)].type_name) in _OFFSET_TYPES if (plan, time) in usable else False
        return _text(service, "MEA-DEF-DATE", column=time) + (_text(service, "MEA-DEF-OFFSET", column=time) if offset else "")
    if len(dated) > 1:
        return _text(service, "MEA-DEF-ALL-DATES", columns=", ".join(dated))
    return ""


def _is_rate(column: str, info: discovery.ColumnInfo, settings: Settings) -> bool:
    """A discount whose every value lies between 0 and 1 is a share of a price, not an amount."""
    return info.share_of_one and _has(column, settings.discount_words)


def per_row_of(column: str, info: discovery.ColumnInfo, settings: Settings) -> str:
    """Why a number is itself a result per row: "quotient" (proven from two other columns), "name" (its name or description
    says share, rate, average, per, or has a % sign), "values" (parts of one and the name claims no amount: in doubt), "" no.
    The mean of such values of unequal rows is a wrong number."""
    if not _is_number(info) or _is_date(info, settings):
        return ""
    if info.quotient_of:
        return "quotient"
    said = (info.comment or "").casefold()
    if (_has(column, settings.result_words) or "%" in column or "%" in said or _is_rate(column, info, settings)
            or set(re.findall(r"[a-z]+", said)) & settings.result_description_words):
        return "name"
    claims = (*settings.amount_words, *settings.money_words, *settings.quantity_words, *settings.stock_words)
    return "values" if (info.part_of_one or info.beside_count) and not _has(column, claims) else ""


def _allowed(column: str, settings: Settings, number: bool = True, role: str = "", single: bool = False,
             cumulative: bool = False, rate: bool = False) -> tuple[str, ...]:
    """Dates and stored averages: smallest / largest only. Rates, percentages, ratios, scores, prices: never a sum. Balances and
    stock: last value, never a sum over time. The judged role only narrows what the words allow."""
    if not number or _has(column, settings.average_words) or _has(column, settings.no_sum_words):
        return (USE, HIDDEN)
    if role in (R_PRICE, R_SCORE):
        return (AVG, USE, HIDDEN)
    stock = (SUM, LAST, AVG, USE, HIDDEN) if single else (LAST, AVG, USE, HIDDEN)
    if role == R_STOCK:
        return stock
    if rate or _has(column, settings.rate_words) or _has(column, settings.score_words):
        return (AVG, USE, HIDDEN)
    if _has(column, settings.stock_words):
        return stock
    return (AVG, LAST, USE, HIDDEN) if cumulative else (SUM, AVG, LAST, USE, HIDDEN)


def version_choices(values: Sequence[str]) -> tuple[str, ...]:
    """What the admin can answer to "which one counts?"."""
    newest = (NEWEST,) if discovery.orderable(tuple(values)) else ()
    return (*(f"{ONLY}{v}" for v in values), *newest, VERSION_ASK, VERSIONS_ALL)  # never hidden: it would be added up


def _version_proposal(service: ConfigService, plan: str, table: str, info: discovery.ColumnInfo, decision: Any) -> Proposal:
    allowed = version_choices(info.versions)
    stored = str(getattr(decision, "choice", "") or "")
    stored = stored if stored in allowed else ""  # a fixed version that is gone is asked again
    reason = _text(service, "MEA-WHY-VERSION", column=info.name, values=", ".join(info.versions[:5]))
    return Proposal(f"{plan}.{info.name}", plan, info.name, P_VERSION, "", CLEAR if stored else DOUBTFUL, reason, allowed,
                    spoken(info.name), (), stored, getattr(decision, "by", "") if stored else "",
                    getattr(decision, "at", "") if stored else "", info.type_name or "")


def _proposal(service: ConfigService, settings: Settings, plan: str, table: str, column: str, info: discovery.ColumnInfo,
              dated: Sequence[str], shared: Counter[str], decision: Any = None, kind_ok: bool = True,
              currency: str | None = None, role: str = "", single: bool = False, bases: Sequence[str] = ()) -> Proposal:
    evidence = _value_evidence(info)
    number = _is_number(info) and not _is_date(info, settings)
    money = _has(column, settings.money_words) or base_type(info.type_name) in _MONEY_TYPES
    if not kind_ok:
        kind, proposal, certainty, why = P_KIND_CHANGED, "", DOUBTFUL, "MEA-WHY-KIND-CHANGED"
    elif is_personal(column, settings, table, info.about_a_person, info.cleared):
        kind, proposal, certainty, why = P_PERSONAL, "", DOUBTFUL, "MEA-WHY-PERSON-ASK" if info.person else "MEA-WHY-PERSONAL"
    elif not number:
        kind, proposal, certainty, why = P_DATE, USE, CLEAR, "MEA-WHY-DATE"
    elif per_row_of(column, info, settings):
        kind, proposal, certainty = P_RESULT, "", DOUBTFUL
        why = "MEA-WHY-PER-ROW-QUOTIENT" if info.quotient_of else "MEA-WHY-PER-ROW"
    elif _has(column, settings.average_words):
        kind, proposal, certainty, why = P_STORED_AVG, "", DOUBTFUL, "MEA-WHY-STORED-AVG"
    elif _has(column, settings.doubtful_words):
        kind, proposal, certainty, why = P_DOUBT, "", DOUBTFUL, "MEA-WHY-DOUBT"
    elif _has(column, settings.rate_words) or _is_rate(column, info, settings):
        kind, proposal, certainty, why = P_RATE, AVG, DOUBTFUL, "MEA-WHY-RATE"
    elif currency and money:
        kind, proposal, certainty, why = P_CURRENCY, "", DOUBTFUL, "MEA-WHY-CURRENCY"
    elif _has(column, settings.stock_words):
        kind, proposal = P_STOCK, SUM if single else LAST
        certainty, why = (CLEAR, "MEA-WHY-STOCK") if evidence and len(dated) == 1 else (DOUBTFUL, "MEA-WHY-STOCK-DATES")
    elif _has(column, settings.amount_words) and evidence:
        kind, proposal, certainty, why = P_AMOUNT, SUM, CLEAR, "MEA-WHY-AMOUNT"
    else:
        kind, proposal, certainty, why = P_UNKNOWN, "", DOUBTFUL, "MEA-WHY-UNKNOWN"
    name = spoken(column)
    if shared[name.casefold()] > 1:
        name = _text(service, "MEA-IN-TABLE", name=name, table=spoken(table))
    stored = decision.choice if decision is not None and decision.choice not in ("", WITHDRAWN, WAITS) and kind_ok else ""
    words = {"column": column, "currency": currency} if why == "MEA-WHY-CURRENCY" else {"column": column}
    if why == "MEA-WHY-PER-ROW-QUOTIENT":
        words["parts"] = info.quotient_of.replace("/", " / ")
    reason = _text(service, why, **words)
    allowed = _allowed(column, settings, number, role, single, info.cumulative, _is_rate(column, info, settings))
    result = per_row_of(column, info, settings) if number else ""
    if result:
        each = () if result == "quotient" or _has(column, settings.average_words) else (EACH,)
        amount = (AMOUNT,) if result == "values" and not info.part_of_one else ()
        allowed = (*(f"{OF}{b}" for b in bases), *amount, *each, USE, HIDDEN)
        if kind == P_RESULT and stored in (SUM, AVG, LAST):  # an earlier Yes that allowed the wrong figure: asked again
            stored, reason = "", f"{reason} {_text(service, 'MEA-WHY-PER-ROW-AGAIN')}"
    return Proposal(f"{plan}.{column}", plan, column, kind, proposal, certainty, reason, allowed,
                    (decision.name if decision is not None and decision.name else name), tuple(dated) if len(dated) > 1 else (),
                    stored, getattr(decision, "by", "") if stored else "", getattr(decision, "at", "") if stored else "",
                    info.type_name or "")


def _counted_table(plan: str, column: str, links: Sequence[Any], labels: Mapping[str, str], settings: Settings) -> str:
    """The rows a link column points at, named in the plural ("media types"), when that is clear: the column is the child side
    of links to one other table, and no second column of this table points there."""
    parents = {l.parent_table for l in links if (l.child_table, l.child_column) == (plan, column)}
    if len(parents) != 1 or plan in parents:
        return ""
    parent = next(iter(parents))
    if len({l.child_column for l in links if l.child_table == plan and l.parent_table == parent}) > 1:
        return ""
    return wording.many(spoken(labels[parent]), settings.plural_endings, settings.irregular_words)


def _shown(service: ConfigService, key: str, column: str, forms: Sequence[str], shared: Counter[str],
           decision: Any = None, *, bare_words: bool = True) -> tuple[str, ...]:
    """(name, *other words) of a figure: the spoken column name, the form with the table, the raw spellings and the other table
    forms. A column name two tables share: the form with the table is the name; the short form is a word of several figures."""
    named = str(getattr(decision, "name", "") or "") if decision is not None else ""
    said = _text(service, key, column=named or spoken(column))
    raw = [] if named else [_text(service, key, column=column)]
    short = _once(said)  # a column called Total: never "total total", and the bare word "total" would swallow any "total ..."
    bare = short != said
    shorts = list(dict.fromkeys((said, *raw) if bare else (short, *raw)))
    full = [_text(service, "MEA-IN-TABLE", name=s, table=form) for form in forms
            for s in ((short, *shorts) if bare else shorts)]
    typed = tuple(getattr(decision, "words", ()) or ()) if decision is not None else ()
    others = (*(_text(service, key, column=w) for w in typed), *(typed if bare_words else ()))  # "total sales", "sales"
    ordered = (full[0], *shorts) if bare or (shared[spoken(column).casefold()] > 1 and not named) else (*shorts, *full)
    return tuple(dict.fromkeys((*ordered, *full, *others)))


def _once(name: str) -> str:
    """The name without a first word said twice."""
    first, _, rest = name.partition(" ")
    return rest if rest and first.casefold() == rest.split(" ")[0].casefold() else name


def _norm(text: str) -> str:
    return re.sub(r"\W+", "_", text.casefold()).strip("_")


def _drop_taken(specs: list[GeneratedSpec], taken: Collection[str]) -> list[GeneratedSpec]:
    """The pack wins: a generated figure whose NAME is a pack term goes; a generated other word equal to a pack term is dropped."""
    blocked = {_norm(t) for t in taken}
    out = []
    for spec in specs:
        if _norm(spec.name) in blocked or spec.metric_id in blocked:
            continue
        out.append(replace(spec, aliases=tuple(a for a in spec.aliases if _norm(a) not in blocked)))
    return out


# ---------------------------------------------------------------------------------------------------- functions for the page

def decision(subject: str, choice: str, *, by: str, table: str = "", column: str = "", column_type: str = "", name: str = "",
             words: Sequence[str] = (), time_column: str = "", now: _dt.datetime | None = None) -> Any:
    """One admin decision as the existing store's record (`answer_model.Confirmation`, kind "measure")."""
    from autorag.engine import answer_model as am  # late: answer_model imports this module

    if choice not in (*CHOICES, EACH, AMOUNT, WITHDRAWN, NEWEST, VERSION_ASK, VERSIONS_ALL) and not choice.startswith((OF, ONLY)):
        raise ValueError(choice)
    at = (now or _dt.datetime.now(_dt.timezone.utc)).isoformat(timespec="seconds")
    return am.Confirmation(Q_MEASURE, subject, choice, table=table, column=column, name=name.strip(),
                           words=tuple(w.strip() for w in words if w and w.strip()), time_column=time_column,
                           column_kind=base_type(column_type), by=by, at=at)


def current_build(store: Any, source_id: str, *, config_service: ConfigService, pack: Mapping[str, Any] | None = None,
                  hidden_names: Sequence[str] = (), generation: int | None = None) -> Any:
    """The answer model of the active generation exactly as the answers build it (`answer_factory.GenerationModels`: structure
    snapshot, G5 tags with the admin's accepted review, stored admin decisions, binding proof, hidden names). None = no build yet."""
    from autorag.engine import knowledge_layer as kl  # late import: this module is imported by it

    if generation is None:
        generation = store.active_generation()
    if generation is None:
        return None
    return kl.current(store, generation, source_id, config_service=config_service, pack=pack, hidden_names=hidden_names)


# what has no safe answer without the admin: a product to add up, the names of persons, a decision whose column changed.
# Every other doubtful column is simply not used (never added up, never shown) until somebody opens it
ASKED = (P_PRODUCT, P_NAMES, P_KIND_CHANGED, P_RESULT, P_VERSION)


def is_asked(proposal: Proposal) -> bool:
    return not proposal.decision and proposal.certainty != CLEAR and proposal.kind in ASKED


def list_proposals(build: Any) -> tuple[Proposal, ...]:
    """The admin page's list: `build` = `answer_model.build_answer_model(...)` of the active generation."""
    return tuple(getattr(build, "proposals", ()) or ())


def _save(store: Any, records: Sequence[Any], audit: Any, config_service: ConfigService | None, action: str, by: str) -> Any:
    from autorag.engine import knowledge_build as kb  # late import: the build module imports the answer model

    result = kb.save_confirmations(store, records)
    if audit is not None:
        service = config_service or ConfigService()
        audit.record_event(kind="measure_decision", rule_id=str(service.engine_setting(_SECTION, "audit_rule_id")), pid=os.getpid(),
                           protocol="SQLITE", remote_ip=str(service.safety_floor("network.engine_host")),
                           remote_port=int(service.engine_setting("audit", "sentinel_no_port")),
                           details={"action": action, "by": by, "subjects": [r.subject for r in records],
                                    "choices": [r.choice for r in records]})  # names and choices only, never a data value
    return result


def confirm_all_clear(store: Any, build: Any, *, by: str, audit: Any = None, config_service: ConfigService | None = None) -> tuple[str, ...]:
    """"Use the recommended choices": every CLEAR proposal without a decision gets its proposal. Doubtful ones stay one by one."""
    records = [decision(p.subject, p.proposal, by=by, table=p.table, column=p.column, column_type=p.column_type,
                        time_column=p.date_columns[0] if len(p.date_columns) == 1 else "")
               for p in list_proposals(build) if p.certainty == CLEAR and p.proposal not in ("", HIDDEN) and not p.decision]  # never hides
    if records:
        _save(store, records, audit, config_service, "confirm_all_clear", by)
    return tuple(r.subject for r in records)


def confirm_one(store: Any, build: Any, subject: str, choice: str, *, by: str, name: str = "", words: Sequence[str] = (),
                time_column: str = "", audit: Any = None, config_service: ConfigService | None = None) -> Any:
    """Confirm or change one column's decision (choice in sum / avg / last / hidden). A choice the rules forbid is refused."""
    found = next((p for p in list_proposals(build) if p.subject == subject), None)
    if found is None or (choice not in found.allowed and (choice != HIDDEN or found.kind == P_VERSION)):
        raise ValueError(subject)
    if found.date_columns and time_column and time_column not in found.date_columns:
        raise ValueError(time_column)
    record = decision(subject, choice, by=by, table=found.table, column=found.column, column_type=found.column_type,
                      name=name, words=words, time_column=time_column)  # only a name the admin typed; else the Build's
    _save(store, [record], audit, config_service, "confirm_one", by)
    return record


change = confirm_one  # changing a decision = storing the new one under the same subject (same id = replaced)


def take_back(store: Any, subject: str, *, by: str, audit: Any = None, config_service: ConfigService | None = None) -> Any:
    """Take a decision back: stored as "withdrawn" (nothing is deleted); the column is proposed again, its figures wait."""
    record = decision(subject, WITHDRAWN, by=by)
    _save(store, [record], audit, config_service, "take_back", by)
    return record
