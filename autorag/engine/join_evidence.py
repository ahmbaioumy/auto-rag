"""Join evidence for a discovered structure (WO-G2-DISC S3): candidate relationships, checks, labels, questions.

No LLM and no automatic acceptance. Candidates follow the fixed rules in the S1 answer key (R6, R9):
declared foreign keys (also composite, disabled or untrusted), plus undeclared pairs of equal type whose parent side is a
declared key or a data-unique non-measure column. Joins found in the text of readable views are evidence only.
Every check is a bounded SELECT pushed down through the phase-2 connector (the SQL guard sees each statement) and counted
under `auto_build.max_discovery_queries`. Output carries numbers and names only, never a data value.
"""

from __future__ import annotations

import difflib
import hashlib
import math
import os
import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from enum import IntEnum, auto
from typing import Any

import sqlglot
from pydantic import BaseModel, Field, PrivateAttr, SerializerFunctionWrapHandler, model_serializer
from sqlglot import exp

from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigError, ConfigService, EngineConfig
from autorag.engine.discovery import BlindSpot, ColumnInfo, ForeignKeyInfo, Snapshot, TableInfo
from autorag.engine.egress_guard import EgressBlockedError
from autorag.engine.sql_connector import ReadOnlySqlConnector

VERIFIED = "verified-proof"
INFERRED = "inferred"
CORROBORATION = "corroboration_needed"
REJECTED = "rejected"
AMBIGUOUS = "ambiguous"
_LABEL_ORDER = (REJECTED, CORROBORATION, INFERRED, VERIFIED)
_QUESTION_LABELS = (INFERRED, CORROBORATION, AMBIGUOUS)

_IDENT_STRIP = '[]"`'
_NOT_NULL = " ".join(("IS", "NOT", "NULL"))
_DIGITS = "0123456789"  # the characters of a number written as text
_DECLARED_EVIDENCE = "declared"
_HIDDEN_BY_VALUES = ("digit_run", "too_few_values", "opaque_id")  # hidden for how the values look, not for what the column is named
_KEY_SUFFIXES = ("_id", "_key")
_OWN_KEY = re.compile(r"^(.+?)_(?:id|key|code|no)$")  # a key that carries the name of its thing
_TOLERATED = "orphans_tolerated"
DENSE_OVERLAP = "dense_key_overlap"  # unnamed, unconfirmed and explainable by running numbers in one range
OTHER_FITS = "other_column_fits"  # links38: another column holds every value too: not used without a Yes
_NOT_ASKED = "not_asked_no_name_evidence"
NOT_ASKED = _NOT_ASKED  # read by the answer model: such a pair is listed on the link page for the administrator's yes
_HOME_TABLE = "same_key_home_table"  # left out because the same key has a home table: not used, but still offered
_AFTER_CONFIRMATION = "after_confirmation"
# hidden for how its values look: the link may be counted and offered to the admin, the column stays hidden
HIDDEN_LINK_ONLY = "hidden_link_only"
UNDECIDED = "undecided_pointer"  # a column points at a table and no decision exists about that link
_WHOLE_DECIMAL = re.compile(r"(decimal|numeric)\s*\(\s*\d+\s*(,\s*0+\s*)?\)")  # declared without decimal places


# --------------------------------------------------------------------------------------------------
# Output models
# --------------------------------------------------------------------------------------------------
class Evidence(BaseModel):
    kind: str
    ok: bool | None = None
    value: float | None = None
    count: int | None = None
    total: int | None = None
    detail: str | None = None


class JoinEdge(BaseModel):
    rel_id: str
    from_schema: str
    from_table: str
    from_cols: tuple[str, ...]
    to_schema: str
    to_table: str
    to_cols: tuple[str, ...]
    alias: str | None = None
    cardinality: str
    bridge_allocation_rule: str | None = None
    trust_level: str
    accepted: bool = False
    dropped: bool = False
    unique_parent_key: bool = False
    parent_key_origin: str | None = None
    status_text: str
    sources: list[str] = Field(default_factory=list)
    role_playing: bool = False
    competing_group: str | None = None
    corroboration_flags: list[str] = Field(default_factory=list)
    inclusion: float | None = None
    orphan_rows: int | None = None
    checked_rows: int | None = None
    key_domain: int | None = None
    child_distinct: int | None = None
    overlap: int | None = None
    chance_p: float | None = None
    evidence: list[Evidence] = Field(default_factory=list)


class JoinBlindSpot(BlindSpot):
    rel_id: str | None = None
    label: str | None = None


class JoinEvidence(BaseModel):
    edges: list[JoinEdge] = Field(default_factory=list)
    blind_spots: list[JoinBlindSpot] = Field(default_factory=list)
    question_groups: list[dict[str, Any]] = Field(default_factory=list)
    question_group_limit: int | None = None
    further: list[dict[str, Any]] = Field(default_factory=list)  # "Show more": never used, one entry per child column
    dropped_candidates: int = 0
    queries_used: int = 0
    candidates_total: int = 0
    candidates_checked: int = 0
    candidate_counts: dict[str, dict[str, int]] = Field(default_factory=dict)  # {place: {reason: count}}, no names
    _hidden: set[str] = PrivateAttr(default_factory=set)  # rel ids of links with a hidden column: used, never written out
    # columns that point at a table with no decided link (never measured or never a candidate); not part of the written report
    _undecided: list[JoinEdge] = PrivateAttr(default_factory=list)

    def undecided(self) -> list[JoinEdge]:
        return list(self._undecided)

    def keep_undecided(self, edges: list[JoinEdge]) -> None:
        self._undecided = list(edges)

    def hide(self, rel_ids: Iterable[str]) -> None:
        self._hidden = set(rel_ids)

    def shown_edges(self) -> list[JoinEdge]:
        return [edge for edge in self.edges if edge.rel_id not in self._hidden]

    @model_serializer(mode="wrap")
    def _without_hidden(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        out = handler(self)
        if self._hidden:
            out["edges"] = [edge for edge in out.get("edges", []) if edge["rel_id"] not in self._hidden]
            out["blind_spots"] = [spot for spot in out.get("blind_spots", []) if spot["rel_id"] not in self._hidden]
        return out


# --------------------------------------------------------------------------------------------------
# Statistics (stdlib only)
# --------------------------------------------------------------------------------------------------
def _p_exact(overlap: int, key_domain: int, drawn: int, population: int) -> float:
    high = min(drawn, key_domain)
    total = math.comb(population, drawn)
    hits = sum(math.comb(key_domain, x) * math.comb(population - key_domain, drawn - x) for x in range(overlap, high + 1))
    return hits / total


def _log_choose(top: int, pick: int) -> float:
    return math.lgamma(top + 1) - math.lgamma(pick + 1) - math.lgamma(top - pick + 1)


def _p_log(overlap: int, key_domain: int, drawn: int, population: int) -> float:
    """Same right tail in log space (large populations).

    The smallest overlap chance can give is `drawn - misses` (every miss slot is used up first): at or below it the answer is
    1. The sum starts there (or at `overlap` when that is larger) and adds the terms in log space, so a first term that would
    underflow as a plain float does not zero the whole tail.
    """
    high = min(drawn, key_domain)
    misses = population - key_domain
    forced = drawn - misses
    if overlap <= forced:
        return float(1)
    first = max(overlap, forced)
    if first > high:
        return 0.0
    take = drawn - first
    # log of the first term C(K,first) * C(N-K,take) / C(N,n), with the big factorials written as falling products so that a
    # population near 10^9 keeps full precision (lgamma of such a number would not)
    log_term = (
        _log_choose(key_domain, first)
        + math.lgamma(drawn + 1)
        - math.lgamma(take + 1)
        + math.fsum(math.log(misses - j) for j in range(take))
        - math.fsum(math.log(population - j) for j in range(drawn))
    )
    peak, scaled = log_term, float(1)  # total = exp(peak) * scaled
    for x in range(first, high):
        ratio = ((key_domain - x) * (drawn - x)) / ((x + 1) * (misses - drawn + x + 1))
        log_term += math.log(ratio)
        if log_term > peak:
            scaled = scaled * math.exp(peak - log_term) + 1
            peak = log_term
        else:
            scaled += math.exp(log_term - peak)
        if ratio < 1 and log_term <= peak + math.log(scaled) + math.log(sys.float_info.epsilon):
            break
    return min(float(1), math.exp(peak) * scaled)


def hypergeometric_right_tail(overlap: int, key_domain: int, drawn: int, population: int, *, exact_max_population: int) -> float:
    """P(X >= overlap) for X ~ Hypergeometric(population, key_domain, drawn) (SEMANTIC_CONTRACT section 4:174-177).

    Child distinct count above the parent key domain (drawn > key_domain) gives p = 1 (ruling R9).
    """
    if drawn > key_domain or overlap <= 0:
        return float(1)
    if overlap > min(drawn, key_domain):
        return 0.0
    if population <= exact_max_population:
        return _p_exact(overlap, key_domain, drawn, population)
    return _p_log(overlap, key_domain, drawn, population)


# --------------------------------------------------------------------------------------------------
# SQL builders (plain SELECTs; the guard sees every one)
# --------------------------------------------------------------------------------------------------
def _quote(dialect: str, name: str) -> str:
    if dialect == "tsql":
        return "[" + str(name).replace("]", "]]") + "]"
    return '"' + str(name).replace('"', '""') + '"'


def _table_ref(dialect: str, schema: str, name: str) -> str:
    if dialect == "sqlite" and schema == "main":
        return _quote(dialect, name)
    return f"{_quote(dialect, schema)}.{_quote(dialect, name)}"


def _allowed_name(dialect: str, schema: str, name: str) -> str:
    return name if dialect == "sqlite" and schema == "main" else f"{schema}.{name}"


def profile_sql(dialect: str, ref: str, columns: Sequence[tuple[str, bool] | tuple[str, bool, bool]]) -> str:
    """One aggregate per table: row count, then non-NULL count and distinct count per column (+ min/max for number keys)."""
    parts = []
    for i, item in enumerate(columns):
        name, with_range = item[:2]
        with_digits = len(item) > 2 and item[2]
        q = _quote(dialect, name)
        parts.append(f", COUNT({q}) AS c{i}, COUNT(DISTINCT {q}) AS d{i}")
        if with_range:
            parts.append(f", MIN({q}) AS lo{i}, MAX({q}) AS hi{i}")
        if with_digits:
            plain = exp.If(this=_plain_digits(dialect, q), true=exp.Literal.number(1), false=exp.Literal.number(0))
            parts.append(f", {exp.Sum(this=plain).sql(dialect=dialect)} AS n{i}")
    return f"SELECT COUNT(*) AS n{''.join(parts)} FROM {ref}"


def _col(name: str, alias: str) -> exp.Expression:
    return exp.column(name, table=alias, quoted=True)


def _table_node(dialect: str, table: tuple[str, str], alias: str) -> exp.Expression:
    schema, name = table
    return exp.table_(name, db=None if dialect == "sqlite" and schema == "main" else schema, quoted=True, alias=alias)


def _plain_digits(dialect: str, text_sql: str) -> exp.Expression:
    """The condition "this text is a plain digit string", as the dialect can say it."""
    value, empty = exp.var(text_sql), exp.Literal.string("")
    filled = exp.NEQ(this=value, expression=empty)
    if dialect == "sqlite":
        rest = exp.Anonymous(this="TRIM", expressions=[value.copy(), exp.Literal.string(_DIGITS)])
        return exp.and_(filled, exp.EQ(this=rest, expression=empty.copy()))
    other = exp.Literal.string(f"%[^{_DIGITS[0]}-{_DIGITS[-1]}]%")
    number = exp.Anonymous(this="TRY_CONVERT", expressions=[exp.var("BIGINT"), value.copy()])
    return exp.and_(filled, exp.Not(this=exp.Like(this=value.copy(), expression=other)),
                    exp.Not(this=exp.Is(this=number, expression=exp.Null())))


def _digits_as_number(dialect: str, value: exp.Expression) -> tuple[exp.Expression, exp.Expression]:
    """(is a plain digit string, the number it stands for) for a text key compared with a number key."""
    number = exp.Cast if dialect == "sqlite" else exp.TryCast
    return _plain_digits(dialect, value.sql(dialect=dialect)), number(this=value.copy(), to=exp.DataType.build("BIGINT"))


def orphan_batch_sql(
    dialect: str, child: tuple[str, str], items: Sequence[tuple[Sequence[str], tuple[str, str], Sequence[str]]],
    numeric_text_sides: dict[int, bool] | None = None,
) -> str:
    """One scan of a child table that answers several pairs at once (anti-join per pair, flagged per row in a derived table).

    Each item is (child columns, parent (schema, table), parent columns). Output columns per item i: `o{i}` child rows with a
    value but no parent row; `od{i}` their distinct count (single column) or `t{i}` rows with every column filled (composite).
    """
    one, zero = exp.Literal.number(1), exp.Literal.number(0)
    inner: list[exp.Expression] = []
    outer: list[exp.Expression] = []
    joins: list[tuple[exp.Expression, exp.Expression]] = []
    numeric_text_sides = numeric_text_sides or {}
    for i, (child_cols, parent, parent_cols) in enumerate(items):
        present = [exp.Not(this=exp.Is(this=_col(c, "c"), expression=exp.Null())) for c in child_cols]
        alias = f"p{i}"
        source_alias = f"src{i}"
        keys = [_col(pc, source_alias) for pc in parent_cols]
        usable = [exp.Not(this=exp.Is(this=_col(pc, source_alias), expression=exp.Null())) for pc in parent_cols]
        # A text parent key compared with a number is converted here, inside the parent list: a conversion in the join
        # condition would hide the key from the database's join index and compare every child row with every parent row.
        if numeric_text_sides.get(i) is False:
            valid, keys[0] = _digits_as_number(dialect, keys[0])
            usable.append(valid)
        parent_query = exp.select(*(key.as_(f"k{j}") for j, key in enumerate(keys))).from_(
            _table_node(dialect, parent, source_alias)
        )
        parent_values = parent_query.where(exp.and_(*usable)).distinct().subquery(alias)
        match = []
        for j, cc in enumerate(child_cols):
            parent_value = exp.column(f"k{j}", table=alias, quoted=True)
            child_value = _col(cc, "c")
            if numeric_text_sides.get(i) is True:
                valid, child_value = _digits_as_number(dialect, child_value)
                match.append(valid)
            match.append(exp.EQ(this=parent_value, expression=child_value))
        joins.append((parent_values, exp.and_(*match)))
        missing = exp.and_(*present, exp.Is(this=exp.column("k0", table=alias, quoted=True), expression=exp.Null()))
        # A left join lets the database build/reuse a join index; each pair's unmatched flag is reused by the aggregates.
        inner.append(exp.If(this=missing, true=one, false=zero).as_(f"f{i}"))
        outer.append(exp.Sum(this=exp.column(f"f{i}")).as_(f"o{i}"))
        if len(child_cols) == 1:
            inner.append(_col(child_cols[0], "c").as_(f"v{i}"))
            orphan_value = exp.If(
                this=exp.EQ(this=exp.column(f"f{i}"), expression=one), true=exp.column(f"v{i}"), false=exp.Null()
            )
            outer.append(exp.Count(this=exp.Distinct(expressions=[orphan_value])).as_(f"od{i}"))
        else:
            inner.append(exp.If(this=exp.and_(*present), true=one, false=zero).as_(f"w{i}"))
            outer.append(exp.Sum(this=exp.column(f"w{i}")).as_(f"t{i}"))
    inner_query = exp.select(*inner).from_(_table_node(dialect, child, "c"))
    for table_node, condition in joins:
        inner_query = inner_query.join(table_node, on=condition, join_type="LEFT")
    derived = inner_query.subquery("x")
    return exp.select(*outer).from_(derived).sql(dialect=dialect)


def distinct_values_sql(dialect: str, ref: str, column: str) -> str:
    q = _quote(dialect, column)
    return f"SELECT DISTINCT {q} AS v FROM {ref} WHERE {q} {_NOT_NULL}"


# --------------------------------------------------------------------------------------------------
# Internal structures
# --------------------------------------------------------------------------------------------------
class _BudgetExhausted(Exception):
    """Raised internally when the discovery query budget is used up."""


class _PairOverTime(Exception):
    """One statement used up the time budget of its pair(s): they are reported as not checked."""


def _norm(name: str) -> str:
    text = str(name).strip().strip(_IDENT_STRIP)
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
    return re.sub(r"[\s-]+", "_", text).lower()


def _plural(name: str) -> str:
    if name.endswith("y") and len(name) > 1 and name[:-1][-1] not in "aeiou":
        return name[:-1] + "ies"
    if name.endswith(("s", "x", "z", "ch", "sh")):
        return name + "es"
    return name + "s"


def _singular(name: str) -> str:
    if name.endswith("ies") and len(name) > 3:
        return name.removesuffix("ies") + "y"
    if name.endswith("es") and len(name) > 2:
        return name.removesuffix("es")
    if name.endswith("s") and not name.endswith("ss") and len(name) > 1:
        return name[:-1]
    return name


def _table_forms(name: str) -> set[str]:
    normalized = _norm(name)
    forms = {normalized, _plural(normalized), _singular(normalized)}
    if normalized.endswith("es"):  # "machines", "sites": the singular keeps its e
        forms.add(normalized[:-1])
    return forms


class _Naming(IntEnum):
    """How closely a column name points at a table: a rank of kinds of match (the lower the closer), not an amount."""
    SAME_KEY = 0
    KEY_WITH_ID = 1
    TABLE = 2
    TABLE_WITH_ID = auto()
    OWN_TABLE_ID = auto()
    OTHER = auto()
    NONE = auto()


_TABLE_NAMED = frozenset({_Naming.TABLE.value, _Naming.TABLE_WITH_ID.value, _Naming.OWN_TABLE_ID.value})


def table_name_score(child_column: str, parent_table: str) -> int | None:
    child = _norm(child_column)
    table = _norm(parent_table)
    forms = _table_forms(table)
    if child == table:
        return _Naming.TABLE.value
    if child in forms:
        return _Naming.TABLE.value
    if child.endswith("_id") and child.removesuffix("_id") in forms:
        return _Naming.TABLE_WITH_ID.value
    if child == table + "_id":
        return _Naming.OWN_TABLE_ID.value
    weak = any(child.endswith(suffix) and child[: -len(suffix)] in forms for suffix in ("_key", "_no", "_ref"))
    if weak or (child.startswith("link_to_") and child.removeprefix("link_to_") in forms):
        return _Naming.OTHER.value
    return None


def relation_id(key: tuple, length: int) -> str:
    """The id of one link, from its tables and columns."""
    return "rel_" + hashlib.sha256(repr(key).encode()).hexdigest()[:length]


def points_at(child_column: str, parent_table: str, parent_column: str, parent_keys: set[str]) -> bool:
    """The column name itself says it points at this column of this table: the same name as a key-like column and the name of
    the table inside it, a role word before the full name of such a key, or the name of the table with the key of that table."""
    child, parent = _norm(child_column), _norm(parent_column)
    forms = _table_forms(parent_table)
    named = any(child == form or child.startswith(f"{form}_") or child.endswith(f"_{form}") or f"_{form}_" in child for form in forms)
    if child == parent:
        return child not in {"id", "code"} and (parent_column in parent_keys or (named and child.endswith(_KEY_SUFFIXES)))
    if named and parent_column in parent_keys and parent.endswith(_KEY_SUFFIXES) and child.endswith(f"_{parent}"):
        return True
    return table_name_score(child_column, parent_table) in _TABLE_NAMED and (parent_column in parent_keys or parent == "id")


def found_needs_confirmation(service: ConfigService) -> bool:
    """The admin's choice "Use found connections": only after my confirmation."""
    return str(service.engine_setting("join_evidence", "use_found_connections")) == _AFTER_CONFIRMATION


def name_fits_parent(child_column: str, parent_table: str, parent_key: str) -> bool:
    """Generic identifier naming evidence, independent of business-domain vocabularies."""
    return name_score(child_column, parent_table, parent_key) is not None


def name_score(child_column: str, parent_table: str, parent_key: str) -> int | None:
    child = _norm(child_column)
    table = _norm(parent_table)
    key = _norm(parent_key)
    table_forms = _table_forms(table)
    if child == key and child in {"id", "code"} and child != table:
        return None
    if key in {"id", "code"} and child in table_forms:
        return _Naming.OTHER.value
    table_score = table_name_score(child_column, table)
    if table_score is not None:
        return table_score
    if key == "code" and child in {f"{form}_code" for form in table_forms}:
        return _Naming.TABLE_WITH_ID.value  # "parcel_code" says: the code of parcel
    if child == key:
        return _Naming.SAME_KEY.value
    if child.endswith("_id") and child.removesuffix("_id") == key:
        return _Naming.KEY_WITH_ID.value
    if child == table:
        return _Naming.TABLE.value
    if key not in {"id", "code"} and child.endswith("_" + key):
        return _Naming.OTHER.value
    if any(child.endswith("_" + form + "_id") for form in table_forms):
        return _Naming.OTHER.value
    table_tail = table.rsplit("_", 1)[-1]
    if table_tail and child.startswith(table_tail + "_") and child.endswith("_id"):
        return _Naming.OTHER.value
    return None


@dataclass(frozen=True)
class _Col:
    schema: str
    table: str
    name: str


def _range(low: Any, high: Any) -> tuple[Any, Any]:
    """The smallest and largest number of a number column; none when the column also holds what is no number (a loosely
    typed database keeps '' in an INTEGER column): no range then says anything about it."""
    try:
        int(low), int(high)
    except (TypeError, ValueError, OverflowError):
        return None, None
    return low, high


@dataclass
class _Stat:
    rows: int = 0
    nonnull: int = 0
    distinct: int = 0
    low: Any = None
    high: Any = None
    canonical_digits: int | None = None


@dataclass
class _Pair:
    child_schema: str
    child_table: str
    child_cols: tuple[str, ...]
    parent_schema: str
    parent_table: str
    parent_cols: tuple[str, ...]
    declared: list[ForeignKeyInfo] = field(default_factory=list)
    view_names: set[str] = field(default_factory=set)
    parent_key_origin: str | None = None

    @property
    def key(self) -> tuple:
        return (self.child_schema, self.child_table, self.child_cols, self.parent_schema, self.parent_table, self.parent_cols)

    @property
    def rank(self) -> int:
        return 0 if self.declared else (1 if self.view_names else 2)


class _Joiner:
    def __init__(
        self,
        snap: Snapshot,
        factory: Callable[[Sequence[str]], ReadOnlySqlConnector],
        svc: ConfigService,
        cfg: EngineConfig,
        audit: AuditStore | None,
    ) -> None:
        self.snap, self.factory, self.svc, self.cfg, self.audit = snap, factory, svc, cfg, audit
        self.dialect = "sqlite" if snap.dialect == "sqlite" else "tsql"
        self._settings: dict[str, Any] = {}
        self.limit = int(cfg.get("auto_build.max_discovery_queries"))
        self.elapsed_limit = float(cfg.get("auto_build.max_join_discovery_seconds"))
        self.started = time.monotonic()
        self.used = int(snap.queries_used)
        self.cap = int(cfg.get("auto_build.max_candidate_pairs"))
        self.route_cap = int(cfg.get("auto_build.max_route_search_steps"))
        self.route_stopped: set[tuple[str, str, tuple[str, ...]]] = set()
        self.min_share = float(cfg.get("auto_build.inclusion_min_share"))
        self.min_domain = int(cfg.get("auto_build.min_key_domain_size"))
        self.min_child_values = int(cfg.get("auto_build.min_child_values_for_auto_link"))
        self.alpha = float(cfg.get("auto_build.chance_overlap_alpha"))
        self.numeric_text_share = float(cfg.get("auto_build.min_numeric_text_key_conversion_share"))
        self.min_parent_rows = int(self.j("min_parent_rows_for_measured_key"))
        self.reject_max = float(cfg.get("auto_build.reject_inclusion_max"))
        self.row_cap = int(cfg.get("sources.max_rows_per_query"))
        self.spots: list[JoinBlindSpot] = []
        self._templates: dict[str, str] = {}
        self.tables: dict[tuple[str, str], TableInfo] = {(t.schema_name, t.name): t for t in snap.tables}
        self.stats: dict[tuple[str, str, str], _Stat] = {}
        self.values: dict[tuple[str, str, str], set[str]] = {}
        self.conn: ReadOnlySqlConnector | None = None
        self.partial: set[tuple[str, str, str]] = set()
        self.over_time: list[_Pair] = []  # pairs stopped by their time budget
        self.failed: list[_Pair] = []  # pairs whose measurement failed
        self.counts: dict[str, dict[str, int]] = {}
        self.key_names: dict[str, int] = {}  # key column name -> tables whose key carries it

    def _count(self, place: str, reason: str, n: int = 1) -> None:
        """Record how many candidates ended at a filter place and why (counts only, never names)."""
        if n <= 0:
            return
        bucket = self.counts.setdefault(place, {})
        bucket[reason] = bucket.get(reason, 0) + n

    # ---- small helpers ---------------------------------------------------------------------------
    def j(self, key: str) -> Any:
        if key not in self._settings:
            self._settings[key] = self.svc.engine_setting("join_evidence", key)
        return self._settings[key]

    def msg(self, mid: str, **fmt: Any) -> str:
        """Message text from strings.en.yaml; the template is read once per id, then filled in here."""
        if mid not in self._templates:
            self._templates[mid] = self.svc.get_message(mid)
        return self._templates[mid].format(**fmt) if fmt else self._templates[mid]

    def spot(self, reason: str, *, table: str | None = None, schema: str | None = None, count: int | None = None,
             error_type: str | None = None, rel_id: str | None = None, label: str | None = None, **fmt: Any) -> None:
        text = self.msg(f"MSG-JOIN-BS-{reason}", count=count if count is not None else 0, error_type=error_type or "", **fmt)
        self.spots.append(
            JoinBlindSpot(reason_id=reason, message=text, schema_name=schema, table=table, count=count, error_type=error_type, rel_id=rel_id, label=label)
        )

    def take(self) -> None:
        if time.monotonic() - self.started >= self.elapsed_limit:
            raise _BudgetExhausted
        if self.used >= self.limit:
            raise _BudgetExhausted
        self.used += 1

    def orphans_allowed(self, orphans: int | None, total: int | None) -> bool:
        """No row without a partner, or no more of them than the admin allows."""
        if orphans is None or not total:
            return orphans == 0
        setting = self.j("max_orphan_share")
        return orphans <= float(setting["default"] if isinstance(setting, dict) else setting) * total

    def family(self, type_name: str) -> str | None:
        if _WHOLE_DECIMAL.fullmatch(str(type_name).strip().lower()):
            return "integer"
        base = re.sub(r"\(.*", "", str(type_name)).strip().lower()
        fam = self.j("type_families")
        for kind in ("integer", "text"):
            if base in [str(x).lower() for x in fam[kind]]:
                return kind
        return None

    def numeric_text_child_side(self, pair: _Pair) -> bool | None:
        if len(pair.child_cols) != 1 or len(pair.parent_cols) != 1:
            return None
        child = self.col_info(pair.child_schema, pair.child_table, pair.child_cols[0])
        parent = self.col_info(pair.parent_schema, pair.parent_table, pair.parent_cols[0])
        if child is None or parent is None:
            return None
        child_family, parent_family = self.family(child.type_name), self.family(parent.type_name)
        if {child_family, parent_family} != {"integer", "text"}:
            return None
        text_schema, text_table, text_column = (
            (pair.child_schema, pair.child_table, pair.child_cols[0]) if child_family == "text"
            else (pair.parent_schema, pair.parent_table, pair.parent_cols[0])
        )
        stat = self.stats.get((text_schema, text_table, text_column))
        if stat is None or stat.nonnull == 0 or stat.canonical_digits is None:
            return None
        return child_family == "text" if stat.canonical_digits / stat.nonnull >= self.numeric_text_share else None

    def usable(self, col: ColumnInfo) -> bool:
        return col.checked and not col.sensitive and not col.unreadable and not col.not_comparable

    def counted_key(self, col: ColumnInfo) -> bool:
        """R13: a declared integer key hidden only for having too few values may be COUNTED for its declared link.

        It is never used for MIN/MAX, N or p, never fetched as values, and never part of an undeclared candidate.
        """
        return (
            col.key_few_values
            and col.sensitive_reason == "too_few_values"
            and not col.unreadable
            and self.family(col.type_name) == "integer"
        )

    def hidden_identifier(self, col: ColumnInfo) -> bool:
        return (
            col.sensitive
            and not col.unreadable
            and col.sensitive_reason != "not_checked"
            and not col.not_comparable
            and _norm(col.name).endswith(("_id", "_key", "_code"))
        )

    def candidate_usable(self, col: ColumnInfo, table: TableInfo | None = None) -> bool:
        hidden_key = bool(
            table and col.sensitive and col.name in self.single_keys(table)
            and not col.unreadable and col.sensitive_reason != "not_checked" and not col.not_comparable
        )
        return self.usable(col) or self.hidden_identifier(col) or hidden_key

    @staticmethod
    def countable_hidden(col: ColumnInfo) -> bool:
        """An identifier hidden because of how its values look: it may be COUNTED as (or against) a key, never shown."""
        return col.sensitive and col.sensitive_reason in _HIDDEN_BY_VALUES and not col.unreadable and not col.not_comparable

    @staticmethod
    def pair_priority(pair: _Pair) -> tuple:
        if pair.declared:
            tier = 0
        elif any(_norm(child) == _norm(parent) for child, parent in zip(pair.child_cols, pair.parent_cols)):
            tier = 1
        else:
            tier = 2
        return tier, pair.rank, 0 if pair.parent_key_origin == "declared" else 1, pair.key

    def pair_seconds(self) -> float:
        setting = self.j("max_seconds_per_pair")
        return float(setting["default"] if isinstance(setting, dict) else setting)

    def run(self, sql: str, pairs: int = 0) -> list[dict[str, Any]]:
        """One statement, stopped by the database when the step's time (and, for `pairs` > 0, their time) is used up."""
        assert self.conn is not None
        self.take()
        started = time.monotonic()
        left = self.elapsed_limit - (started - self.started)
        limit = min(left, self.pair_seconds() * pairs) if pairs else left
        self.conn.statement_timeout_sec = limit
        try:
            return self.conn.execute_query(sql)
        except EgressBlockedError:
            raise
        except Exception as exc:
            now = time.monotonic()
            if now - self.started >= self.elapsed_limit:
                raise _BudgetExhausted from exc
            if pairs and now - started >= limit:
                raise _PairOverTime from exc
            raise

    def ref(self, schema: str, table: str) -> str:
        return _table_ref(self.dialect, schema, table)

    # ---- columns, declared keys ------------------------------------------------------------------
    def col_info(self, schema: str, table: str, name: str) -> ColumnInfo | None:
        t = self.tables.get((schema, table))
        if t is None:
            return None
        return next((c for c in t.columns if c.name == name), None)

    def declared_fks(self) -> tuple[list[ForeignKeyInfo], int]:
        usable, hidden = [], 0
        for fk in self.snap.foreign_keys:
            cols = [self.col_info(fk.schema_name, fk.table, c) for c in fk.columns]
            refs = [self.col_info(fk.ref_schema, fk.ref_table, c) for c in fk.ref_columns]
            if any(c is None or c.sensitive or c.unreadable or c.not_comparable for c in cols + refs):
                hidden += 1
            usable.append(fk)
        return usable, hidden

    # ---- statistics ------------------------------------------------------------------------------
    def profile_tables(self, wanted: dict[tuple[str, str], list[str]]) -> None:
        for (schema, table), cols in wanted.items():
            ordered = sorted(set(cols))
            spec = []
            for name in ordered:
                info = self.col_info(schema, table, name)
                family = self.family(info.type_name) if info is not None else None
                spec.append((name, family == "integer" and not info.sensitive, family == "text"))
            try:
                row = self.run(profile_sql(self.dialect, self.ref(schema, table), spec))[0]
                if time.monotonic() - self.started >= self.elapsed_limit:
                    raise _BudgetExhausted
            except (_BudgetExhausted, EgressBlockedError):
                raise
            except Exception as exc:
                self.spot("join_check_failed", table=table, schema=schema, error_type=type(exc).__name__)
                continue
            for i, (name, with_range, with_digits) in enumerate(spec):
                st = _Stat(int(row["n"]), int(row[f"c{i}"]), int(row[f"d{i}"]))
                if with_range:
                    st.low, st.high = _range(row.get(f"lo{i}"), row.get(f"hi{i}"))
                if with_digits:
                    st.canonical_digits = int(row[f"n{i}"] or 0)
                self.stats[(schema, table, name)] = st

    # ---- candidates ------------------------------------------------------------------------------
    def single_keys(self, t: TableInfo) -> set[str]:
        keys = {c for c in (t.primary_key[0],) if len(t.primary_key) == 1} if t.primary_key else set()
        keys.update(k[0] for k in t.unique_keys if len(k) == 1)
        return keys

    def build_candidates(self, fks: list[ForeignKeyInfo]) -> dict[tuple, _Pair]:
        pairs: dict[tuple, _Pair] = {}
        composite_pairs = {
            (fk.schema_name, fk.table, child_col, fk.ref_schema, fk.ref_table, parent_col)
            for fk in fks if len(fk.columns) > 1
            for child_col, parent_col in zip(fk.columns, fk.ref_columns)
        }
        for fk in fks:
            key = (fk.schema_name, fk.table, tuple(fk.columns), fk.ref_schema, fk.ref_table, tuple(fk.ref_columns))
            pair = pairs.setdefault(key, _Pair(*key))
            pair.declared.append(fk)
        children: list[tuple[str, str, str, str]] = []
        parents: list[tuple[str, str, str, str | None]] = []
        counted_only: set[tuple[str, str, str]] = set()  # hidden identifiers: only paired where the name points there
        for (schema, table), t in self.tables.items():
            declared_keys = self.single_keys(t)
            composite_key_cols = {
                column
                for key in ([tuple(t.primary_key)] if t.primary_key else []) + [tuple(k) for k in t.unique_keys]
                if len(key) > 1 for column in key
            }
            for c in t.columns:
                fam = self.family(c.type_name)
                st = self.stats.get((schema, table, c.name))
                hidden = not self.candidate_usable(c, t)
                if fam is None:
                    self._count("build_columns", "unsupported_type")
                    continue
                if hidden and not self.countable_hidden(c):
                    self._count("build_columns", "privacy_filtered")
                    continue
                if st is None:
                    self._count("build_columns", "missing_stats")
                    continue
                if st.nonnull > 0:
                    children.append((schema, table, c.name, fam))
                    measured_unique = c.name not in composite_key_cols and st.rows > 0 and st.nonnull == st.rows == st.distinct
                    origin = "declared" if c.name in declared_keys else ("measured" if measured_unique else None)
                    if hidden:
                        counted_only.add((schema, table, c.name))
                    if origin is not None or (not hidden and c.name not in composite_key_cols):
                        parents.append((schema, table, c.name, origin))
                    else:
                        self._count("build_columns", "parent_hidden_or_composite")
                else:
                    self._count("build_columns", "empty_column")
        families = {(s, t, c): f for s, t, c, f in children}
        for cs, ct, cc, cf in children:
            for ps, pt, pc, pk in parents:
                self_reference = (cs, ct) == (ps, pt)
                pf = families.get((ps, pt, pc))
                if pf != cf:
                    probe = _Pair(cs, ct, (cc,), ps, pt, (pc,))
                    if self.numeric_text_child_side(probe) is None:
                        self._count("build_pairs", "type_mismatch")
                        continue
                if self_reference:
                    own_keys = self.single_keys(self.tables[(ps, pt)])
                    own = pc in own_keys or (pk is not None and (_norm(pc) == "id" or table_name_score(pc, pt) is not None))
                    if cc == pc or cc in own_keys or not own:
                        self._count("build_pairs", "self_ref_own_key_or_not_own")
                        continue
                    if not (_norm(cc).endswith(_KEY_SUFFIXES) or self.may_point_upwards((cs, ct, cc), (ps, pt, pc))):
                        self._count("build_pairs", "self_ref_name_or_upwards")
                        continue
                if ((cs, ct, cc) in counted_only or (ps, pt, pc) in counted_only) and name_score(cc, pt, pc) is None:
                    self._count("build_pairs", "hidden_id_no_name_match")
                    continue
                if pk is None and (self_reference or table_name_score(cc, pt) not in _TABLE_NAMED):
                    self._count("build_pairs", "non_key_parent_unnamed")
                    continue
                if (cs, ct, cc, ps, pt, pc) in composite_pairs:
                    self._count("build_pairs", "composite_fk_member")
                    continue
                key = (cs, ct, (cc,), ps, pt, (pc,))
                pair = pairs.setdefault(key, _Pair(*key))
                pair.parent_key_origin = pk
        for pair in pairs.values():
            parent = self.tables.get((pair.parent_schema, pair.parent_table))
            if parent is not None and len(pair.parent_cols) == 1 and pair.parent_cols[0] in self.single_keys(parent):
                pair.parent_key_origin = "declared"
            elif pair.declared and parent is not None:
                pair.parent_key_origin = (
                    "declared" if pair.parent_cols in ([tuple(parent.primary_key)] + [tuple(k) for k in parent.unique_keys])
                    else pair.parent_key_origin
                )
        return pairs

    def never_usable(self, pair: _Pair) -> bool:
        """A number compared with a text key with no declaration, view or name evidence: no chance test exists for two
        different types, so such a pair can be neither asked about nor linked, and it is not measured at all."""
        return (
            not pair.declared and not pair.view_names and self.numeric_text_child_side(pair) is not None
            and name_score(pair.child_cols[0], pair.parent_table, pair.parent_cols[0]) is None
        )

    # ---- view text -------------------------------------------------------------------------------
    def resolve_table(self, node: exp.Table, view_schema: str) -> tuple[str, str] | None:
        name, db = _norm(node.name), _norm(node.args["db"].name) if node.args.get("db") else ""
        found = [k for k in self.tables if _norm(k[1]) == name and (not db or _norm(k[0]) == db)]
        if len(found) > 1:
            found = [k for k in found if k[0] == view_schema]
        return found[0] if len(found) == 1 else None

    def column_name(self, key: tuple[str, str], column: str) -> str | None:
        t = self.tables.get(key)
        return next((c.name for c in t.columns if _norm(c.name) == _norm(column)), None) if t else None

    @staticmethod
    def conjuncts(node: exp.Expression | None) -> list[exp.Expression]:
        if node is None:
            return []
        if isinstance(node, exp.Paren):
            return _Joiner.conjuncts(node.this)
        if isinstance(node, exp.And):
            return _Joiner.conjuncts(node.left) + _Joiner.conjuncts(node.right)
        return [node]

    def view_joins(self, schema: str, definition: str) -> list[tuple[tuple, tuple]] | None:
        try:
            tree = sqlglot.parse_one(definition, read=self.dialect)
        except Exception:
            return None
        found: list[tuple[tuple, tuple]] = []
        for select in tree.find_all(exp.Select):
            scope: dict[str, tuple[str, str]] = {}
            for node in select.find_all(exp.Table):
                if node.find_ancestor(exp.Select) is select:
                    key = self.resolve_table(node, schema)
                    if key is not None:
                        scope[_norm(node.alias_or_name)] = key
            for join in select.args.get("joins") or []:
                grouped: dict[tuple[tuple[str, str], tuple[str, str]], list[tuple[str, str]]] = {}
                for eq in self.conjuncts(join.args.get("on")):
                    if not isinstance(eq, exp.EQ) or not isinstance(eq.left, exp.Column) or not isinstance(eq.right, exp.Column):
                        continue
                    sides = [self.resolve_column(scope, side) for side in (eq.left, eq.right)]
                    if None in sides or sides[0][0] == sides[1][0]:
                        continue
                    pair = sorted(sides, key=lambda s: s[0])
                    grouped.setdefault((pair[0][0], pair[1][0]), []).append((pair[0][1], pair[1][1]))
                for (left, right), cols in grouped.items():
                    found.append(((left[0], left[1], tuple(c[0] for c in cols)), (right[0], right[1], tuple(c[1] for c in cols))))
        return found

    def resolve_column(self, scope: dict[str, tuple[str, str]], node: exp.Column) -> tuple[tuple[str, str], str] | None:
        if node.table:
            key = scope.get(_norm(node.table))
            name = self.column_name(key, node.name) if key else None
            return (key, name) if key and name else None
        hits = [(key, name) for key in set(scope.values()) if (name := self.column_name(key, node.name))]
        return hits[0] if len(hits) == 1 else None

    def mark_views(self, pairs: dict[tuple, _Pair]) -> None:
        unmatched, unreadable = 0, 0
        for v in self.snap.views:
            if not v.definition:
                continue
            joins = self.view_joins(v.schema_name, v.definition)
            if joins is None:
                unreadable += 1
                continue
            for left, right in joins:
                hit = False
                for a, b in ((left, right), (right, left)):
                    key = (a[0], a[1], a[2], b[0], b[1], b[2])
                    pair = pairs.get(key)
                    left_stat = self.stats.get((a[0], a[1], a[2][0]))
                    right_stat = self.stats.get((b[0], b[1], b[2][0]))
                    if pair is None and left_stat is not None and right_stat is not None:
                        left_col, right_col = self.col_info(a[0], a[1], a[2][0]), self.col_info(b[0], b[1], b[2][0])
                        if left_col is not None and right_col is not None and self.family(left_col.type_name) == self.family(right_col.type_name):
                            pair = _Pair(*key)
                            pairs[key] = pair
                    if pair is not None:
                        pair.view_names.add(v.name)
                        hit = True
                unmatched += 0 if hit else 1
        if unreadable:
            self.spot("view_sql_unreadable", count=unreadable)
        if unmatched:
            self.spot("view_join_unmatched", count=unmatched)

    # ---- competing routes (declared FKs only) and role-playing -------------------------------------
    def structural_fks(self) -> list[ForeignKeyInfo]:
        """Every declared link whose columns exist in the snapshot, hidden or not: the two-route search reads names only (S8-M4b)."""
        return [
            fk
            for fk in self.snap.foreign_keys
            if all(
                self.col_info(s_, t_, c_) is not None
                for s_, t_, cols in ((fk.schema_name, fk.table, fk.columns), (fk.ref_schema, fk.ref_table, fk.ref_columns))
                for c_ in cols
            )
        ]

    def competing(self, fks: list[ForeignKeyInfo]) -> dict[tuple, str]:
        self.route_stopped = set()  # groups whose search ran out of steps (S8-M4a): their result may be incomplete
        leaving: dict[tuple[str, str], list[ForeignKeyInfo]] = {}
        groups: dict[tuple[str, str, tuple[str, ...]], list[ForeignKeyInfo]] = {}
        for fk in fks:
            leaving.setdefault((fk.schema_name, fk.table), []).append(fk)
            groups.setdefault((fk.schema_name, fk.table, tuple(fk.columns)), []).append(fk)
        flagged: dict[tuple, str] = {}
        for gkey, hops in groups.items():
            reached: dict[tuple[str, str], list[int]] = {}
            steps = [self.route_cap]

            def walk(table: tuple[str, str], seen: frozenset, first: int) -> None:
                reached.setdefault(table, []).append(first)
                for nxt in leaving.get(table, []):
                    dest = (nxt.ref_schema, nxt.ref_table)
                    steps[0] -= 1
                    if dest not in seen:
                        if steps[0] > 0:
                            walk(dest, seen | {dest}, first)
                        else:
                            self.route_stopped.add(gkey)

            for i, hop in enumerate(hops):
                start = (hop.ref_schema, hop.ref_table)
                walk(start, frozenset({(gkey[0], gkey[1]), start}), i)
            for dest, firsts in sorted(reached.items()):
                if len(set(firsts)) > 1:
                    gid = hashlib.sha256(repr((gkey, dest)).encode()).hexdigest()[: int(self.j("id_length"))]
                    for i in set(firsts):
                        hop = hops[i]
                        flagged.setdefault((hop.schema_name, hop.table, tuple(hop.columns), hop.ref_schema, hop.ref_table, tuple(hop.ref_columns)), gid)
        return flagged

    # ---- checks and labels -------------------------------------------------------------------------
    def distinct_values(self, schema: str, table: str, column: str) -> tuple[set[str], bool]:
        key = (schema, table, column)
        if key not in self.values:
            rows = self.run(distinct_values_sql(self.dialect, self.ref(schema, table), column), pairs=1)
            self.values[key] = {str(r["v"]) for r in rows}
            if len(rows) >= self.row_cap:
                self.partial.add(key)
        return self.values[key], key in self.partial

    def population(self, p: _Pair, child: _Stat, parent: _Stat, family: str) -> tuple[int, bool]:
        """N for the chance-overlap test (SEMANTIC_CONTRACT section 4:176 with rulings R5, X2). Returns (N, partial)."""
        if family == "integer":
            if parent.low is None or parent.high is None:
                return parent.distinct, False
            return max(int(parent.high) - int(parent.low) + 1, parent.distinct), False
        a, pa = self.distinct_values(p.child_schema, p.child_table, p.child_cols[0])
        b, pb = self.distinct_values(p.parent_schema, p.parent_table, p.parent_cols[0])
        seen = a | b
        alphabet = len({ch for v in seen for ch in v})
        longest = max((len(v) for v in seen), default=0)
        ceiling = int(self.j("text_domain_base")) ** int(self.j("text_domain_exponent"))
        size = min(alphabet**longest, ceiling) if longest <= int(self.j("text_length_bound")) else ceiling
        return max(size, parent.distinct), pa or pb

    def measure(self, child: tuple[str, str], pairs: list[_Pair]) -> dict[int, tuple[int, int | None, int | None]]:
        """Anti-join counts for pairs of one child table in one statement: {pair index: (orphan rows, orphan distinct, filled rows)}."""
        items = [(q.child_cols, (q.parent_schema, q.parent_table), q.parent_cols) for q in pairs]
        numeric_text_sides = {
            i: side for i, pair in enumerate(pairs)
            if (side := self.numeric_text_child_side(pair)) is not None
        }
        row = self.run(orphan_batch_sql(self.dialect, child, items, numeric_text_sides), pairs=len(pairs))[0]
        out: dict[int, tuple[int, int | None, int | None]] = {}
        for i, q in enumerate(pairs):
            single = len(q.child_cols) == 1
            out[i] = (
                int(row[f"o{i}"] or 0),
                int(row[f"od{i}"] or 0) if single else None,
                None if single else int(row[f"t{i}"] or 0),
            )
        return out

    def check(self, p: _Pair, measured: tuple[int, int | None, int | None]) -> JoinEdge | None:
        multi = len(p.child_cols) > 1
        c_stat = self.stats.get((p.child_schema, p.child_table, p.child_cols[0]))
        k_stat = self.stats.get((p.parent_schema, p.parent_table, p.parent_cols[0]))
        if c_stat is None or k_stat is None:
            return None
        orphans, orphan_distinct, filled = measured
        total = int(filled or 0) if multi else c_stat.nonnull
        if total == 0:
            return self.build_edge(p, 0, 0, 0.0, None if multi else k_stat.distinct,
                                   None if multi else c_stat.distinct, None, None, False, c_stat)
        inclusion = (total - orphans) / total
        domain = None if multi else k_stat.distinct
        child_distinct = None if multi else c_stat.distinct
        overlap = None if multi else c_stat.distinct - int(orphan_distinct or 0)
        c_fam = None if multi else self.family(self.col_info(p.child_schema, p.child_table, p.child_cols[0]).type_name)  # type: ignore[union-attr]
        k_fam = None if multi else self.family(self.col_info(p.parent_schema, p.parent_table, p.parent_cols[0]).type_name)  # type: ignore[union-attr]
        chance_p: float | None = None
        partial = False
        counted_only = any(
            bool(self.col_info(s_, t_, c_) and (
                self.col_info(s_, t_, c_).sensitive or self.counted_key(self.col_info(s_, t_, c_))  # type: ignore[arg-type]
            ))
            for s_, t_, c_ in ((p.child_schema, p.child_table, p.child_cols[0]), (p.parent_schema, p.parent_table, p.parent_cols[0]))
        )
        if counted_only and p.declared and any(
            self.col_info(s_, t_, c_) is not None and self.col_info(s_, t_, c_).sensitive_reason == "name"  # type: ignore[union-attr]
            for s_, t_, c_ in ((p.child_schema, p.child_table, p.child_cols[0]), (p.parent_schema, p.parent_table, p.parent_cols[0]))
        ):
            chance_p = float(1)
        if not multi and not counted_only and c_fam is not None and c_fam == k_fam and inclusion > self.reject_max and domain:
            if c_stat.distinct > domain:
                chance_p = float(1)
            else:
                size, partial = self.population(p, c_stat, k_stat, c_fam)
                chance_p = hypergeometric_right_tail(
                    overlap or 0, domain, c_stat.distinct, size, exact_max_population=int(self.j("exact_p_max_population"))
                )
        return self.build_edge(p, total, orphans, inclusion, domain, child_distinct, overlap, chance_p, partial, c_stat)

    def build_edge(
        self,
        p: _Pair,
        total: int,
        orphans: int,
        inclusion: float,
        domain: int | None,
        child_distinct: int | None,
        overlap: int | None,
        chance_p: float | None,
        partial: bool,
        c_stat: _Stat,
    ) -> JoinEdge:
        sources: list[str] = []
        flags: list[str] = []
        evidence: list[Evidence] = []
        enough_domain = domain is not None and domain >= self.min_domain
        chance_ok = chance_p is not None and chance_p <= self.alpha
        checks_pass = inclusion >= self.min_share and enough_domain and chance_ok
        child_type = self.col_info(p.child_schema, p.child_table, p.child_cols[0])
        parent_type = self.col_info(p.parent_schema, p.parent_table, p.parent_cols[0])
        child_family = self.family(child_type.type_name) if child_type is not None else None
        parent_family = self.family(parent_type.type_name) if parent_type is not None else None
        numeric_text = self.numeric_text_child_side(p) is not None
        type_match = len(p.child_cols) > 1 or (child_family is not None and child_family == parent_family) or numeric_text
        if numeric_text:
            flags.append("canonical_digit_comparison")
            evidence.append(Evidence(kind="canonical_digit_comparison", ok=True))
        if p.declared:
            sources.append("declared_fk")
            disabled = any(f.disabled for f in p.declared)
            untrusted = any(f.not_trusted for f in p.declared)
            state = "disabled" if disabled else ("not_trusted" if untrusted else "enabled_trusted")
            evidence.append(Evidence(kind="declared_fk", ok=state == "enabled_trusted", detail=state))
            flags.append("declared_fk")
            if disabled:
                flags.append("disabled")
            if untrusted:
                flags.append("not_trusted")
            tolerated = self.orphans_allowed(orphans, total)
            label = INFERRED if (not total or not tolerated or disabled or untrusted or not type_match) else VERIFIED
            if not total:
                flags.append("empty_table")
                evidence.append(Evidence(kind="empty_table", ok=False))
                self._count("build_edge_threshold", "declared_empty_table")
            elif not tolerated:
                self._count("build_edge_threshold", "declared_orphans_exceeded")
            if disabled:
                self._count("build_edge_threshold", "declared_disabled")
            if untrusted:
                self._count("build_edge_threshold", "declared_not_trusted")
            if not type_match:
                flags.append("type_mismatch")
                evidence.append(Evidence(kind="type_match", ok=False))
                self._count("build_edge_threshold", "declared_type_mismatch")
        else:
            limits = [INFERRED]
            if not enough_domain:
                limits.append(CORROBORATION)
            if not chance_ok:
                limits.append(CORROBORATION)
            label = REJECTED if inclusion <= self.reject_max else min(limits, key=_LABEL_ORDER.index)
            sources.append("inference")
            if inclusion <= self.reject_max:
                self._count("build_edge_threshold", "undeclared_rejected_low_inclusion")
            else:
                if not enough_domain:
                    self._count("build_edge_threshold", "undeclared_small_key_domain")
                if not chance_ok:
                    self._count("build_edge_threshold", "undeclared_chance_overlap")
                if enough_domain and chance_ok and not p.view_names:
                    self._count("build_edge_threshold", "undeclared_no_view_sql")
        if p.view_names:
            sources.append("view_sql")
            flags.append("view_sql")
            evidence.append(Evidence(kind="view_sql", count=len(p.view_names), ok=checks_pass))
            if not p.declared and checks_pass and self.orphans_allowed(orphans, total):
                label = VERIFIED
        evidence.append(Evidence(kind="inclusion", value=inclusion, count=total - orphans, total=total, ok=inclusion >= self.min_share))
        if p.declared and type_match:
            evidence.append(Evidence(kind="type_match", ok=True))
        if orphans:
            flags.append("orphans")
            if self.orphans_allowed(orphans, total):
                flags.append(_TOLERATED)
            evidence.append(Evidence(kind="orphan_share", value=orphans / total, count=orphans, total=total))
        if domain is not None:
            evidence.append(Evidence(kind="key_domain", count=domain, ok=enough_domain))
            if not enough_domain:
                flags.append("small_key_domain")
        if chance_p is not None:
            evidence.append(Evidence(kind="chance_overlap", value=chance_p, count=overlap, total=child_distinct, ok=chance_ok))
            if not chance_ok:
                flags.append("chance_overlap")
            if partial:
                flags.append("partial_alphabet")
        if domain is not None and child_distinct is not None and child_distinct > domain:
            flags.append("child_larger_than_parent")
        unique_child = len(p.child_cols) == 1 and c_stat.nonnull > 0 and c_stat.nonnull == c_stat.distinct
        key_origin = p.parent_key_origin
        if key_origin is not None:
            evidence.append(Evidence(kind="parent_key", ok=True, detail=key_origin))
        rel = "rel_" + hashlib.sha256(repr(p.key).encode()).hexdigest()[: int(self.j("id_length"))]
        return JoinEdge(
            rel_id=rel,
            from_schema=p.child_schema,
            from_table=p.child_table,
            from_cols=p.child_cols,
            to_schema=p.parent_schema,
            to_table=p.parent_table,
            to_cols=p.parent_cols,
            cardinality="one_to_one" if unique_child else "many_to_one",
            trust_level=label,
            accepted=label == VERIFIED,
            unique_parent_key=key_origin is not None,
            parent_key_origin=key_origin,
            status_text=self.msg(f"MSG-JOIN-STATUS-{label}"),
            sources=sources,
            corroboration_flags=flags,
            inclusion=inclusion,
            orphan_rows=orphans,
            checked_rows=total,
            key_domain=domain,
            child_distinct=child_distinct,
            overlap=overlap,
            chance_p=chance_p,
            evidence=evidence,
        )

    def names_own_key(self, edge: JoinEdge) -> bool:
        """The child column is named like the parent's key, that name carries a word of the parent table (a prefixed or longer
        table name), and no other table holds the same name once per row. Every value must have its partner."""
        key = _norm(edge.to_cols[0])
        match = _OWN_KEY.match(key)
        if match is None or _norm(edge.from_cols[0]) != key or edge.orphan_rows != 0:
            return False
        table = f"_{_norm(edge.to_table)}_"
        if not any(f"_{form}_" in table for form in _table_forms(match.group(1))):
            return False
        holders: set[tuple[str, str]] = set()
        for (schema, name), info in self.tables.items():
            for column in info.columns:
                if _norm(column.name) != key:
                    continue
                stat = self.stats.get((schema, name, column.name))
                # never measured counts as a possible holder: unknown is never "no"
                if column.name in self.single_keys(info) or stat is None or stat.nonnull == stat.rows == stat.distinct:
                    holders.add((schema, name))
        return holders == {(edge.to_schema, edge.to_table)}

    def resolve_columns(self, edges: list[JoinEdge]) -> tuple[list[JoinEdge], int]:
        """Resolve undeclared single-column candidates once per child column across the full graph."""
        all_edges = edges
        groups: dict[tuple[str, str, tuple[str, ...]], list[JoinEdge]] = {}
        for edge in edges:
            if len(edge.from_cols) == 1:
                groups.setdefault((edge.from_schema, edge.from_table, edge.from_cols), []).append(edge)
        kept = [e for e in edges if len(e.from_cols) != 1]
        dropped = 0
        not_asked_count = 0
        for candidates in groups.values():
            declared_edges = [edge for edge in candidates if "declared_fk" in edge.sources]
            if len(declared_edges) > 1:
                for edge in declared_edges:
                    self.make_ambiguous(edge, len(declared_edges))
                    kept.append(edge)
                suppressed = [edge for edge in candidates if "declared_fk" not in edge.sources]
                self._count("resolve_columns", "declared_suppressed_other", len(suppressed))
                dropped += self.mark_dropped(suppressed, kept)
                continue
            if declared_edges:
                edge = declared_edges[0]
                child = self.col_info(edge.from_schema, edge.from_table, edge.from_cols[0])
                parent = self.col_info(edge.to_schema, edge.to_table, edge.to_cols[0])
                same_type = (
                    child is not None and parent is not None and self.family(child.type_name) is not None
                    and self.family(child.type_name) == self.family(parent.type_name)
                )
                same_type = same_type or "canonical_digit_comparison" in edge.corroboration_flags
                if self.orphans_allowed(edge.orphan_rows, edge.checked_rows) and same_type:
                    kept.append(edge)
                    suppressed = [candidate for candidate in candidates if candidate is not edge]
                    self._count("resolve_columns", "declared_suppressed_other", len(suppressed))
                    dropped += self.mark_dropped(suppressed, kept)
                    continue
                kept.append(edge)

            plausible: list[JoinEdge] = []
            keep_as_question: list[JoinEdge] = []
            to_drop: list[JoinEdge] = []
            for edge in candidates:
                if "declared_fk" in edge.sources:
                    continue
                child = self.col_info(edge.from_schema, edge.from_table, edge.from_cols[0])
                parent = self.col_info(edge.to_schema, edge.to_table, edge.to_cols[0])
                child_family = self.family(child.type_name) if child is not None else None
                parent_family = self.family(parent.type_name) if parent is not None else None
                type_ok = child_family is not None and child_family == parent_family
                running = self.row_number_key((edge.from_schema, edge.from_table), edge.from_cols[0],
                                              (edge.to_schema, edge.to_table), edge.to_cols[0])
                score = None if running else name_score(edge.from_cols[0], edge.to_table, edge.to_cols[0])
                view_match = "view_sql" in edge.sources
                named = score is not None or view_match
                self.record_name_evidence(edge, score, view_match)
                if not any(ev.kind == "type_match" for ev in edge.evidence):
                    edge.evidence.append(Evidence(kind="type_match", ok=type_ok))
                if (edge.from_schema, edge.from_table) == (edge.to_schema, edge.to_table):
                    edge.corroboration_flags.append("self_reference")
                    edge.evidence.append(Evidence(kind="self_reference", ok=False))
                    if _norm(edge.from_cols[0]).endswith(_KEY_SUFFIXES) or self.points_upwards(edge):
                        keep_as_question.append(edge)
                    else:
                        self._count("resolve_columns", "self_ref_not_asked")
                        not_asked_count += self.mark_not_asked([edge], kept)
                    continue
                if "canonical_digit_comparison" in edge.corroboration_flags and (named or view_match):
                    keep_as_question.append(edge)
                    continue
                passes = (edge.inclusion or 0) >= self.min_share
                enough_child_values = edge.child_distinct is not None and edge.child_distinct >= self.min_child_values
                domain_ok = edge.key_domain is not None and edge.key_domain >= self.min_domain
                chance_ok = edge.chance_p is not None and edge.chance_p <= self.alpha
                child_table_info = self.tables.get((edge.from_schema, edge.from_table))
                child_stat = self.stats.get((edge.from_schema, edge.from_table, edge.from_cols[0]))
                generic_own_key = running or (
                    _norm(edge.from_cols[0]) in {"id", "code"}
                    and child_table_info is not None
                    and (
                        edge.from_cols[0] in self.single_keys(child_table_info)
                        or child_stat is not None and child_stat.nonnull > 0 and child_stat.nonnull == child_stat.distinct
                    )
                )
                role_sibling = next((
                    sibling for sibling in all_edges
                    if not generic_own_key and edge.orphan_rows == 0
                    if sibling is not edge
                    and sibling.to_schema == edge.to_schema and sibling.to_table == edge.to_table and sibling.to_cols == edge.to_cols
                    and sibling.from_schema == edge.from_schema and sibling.from_table == edge.from_table
                    and sibling.inclusion is not None and sibling.inclusion >= self.min_share
                    and sibling.orphan_rows == 0
                    and self.family(self.col_info(sibling.from_schema, sibling.from_table, sibling.from_cols[0]).type_name) == child_family
                ), None)
                if role_sibling is not None:
                    # two columns to one parent are normally both true links: noted (the question groups show the roles), no veto
                    edge.corroboration_flags.append("second_role_column")
                    shown = not self.col_info(role_sibling.from_schema, role_sibling.from_table, role_sibling.from_cols[0]).sensitive
                    edge.evidence.append(Evidence(kind="role_candidate", detail=role_sibling.from_cols[0] if shown else None))
                    if not named:  # without name evidence it stays a question, never "not asked"
                        keep_as_question.append(edge)
                        continue
                # words that chance cannot explain are worth a question even at a small share (numbers overlap by their ranges)
                asked_share = self.j("ask_unnamed_min_share")
                mostly_found = (edge.inclusion or 0) >= float(asked_share["default"] if isinstance(asked_share, dict) else asked_share)
                worth_asking = passes or (type_ok and (child_family == "text" or mostly_found))
                if not named and (generic_own_key or not domain_ok or not chance_ok or not worth_asking):
                    if generic_own_key:
                        self._count("resolve_columns", "unnamed_generic_own_key")
                    if not domain_ok:
                        self._count("resolve_columns", "unnamed_small_domain")
                    if not chance_ok:
                        self._count("resolve_columns", "unnamed_chance_overlap")
                    if not worth_asking:
                        self._count("resolve_columns", "unnamed_low_inclusion")
                    not_asked_count += self.mark_not_asked([edge], kept)
                    continue
                if type_ok and named and passes and edge.checked_rows > 0 and enough_child_values:
                    plausible.append(edge)
                elif type_ok and named:
                    keep_as_question.append(edge)
                    if not named and edge.trust_level == VERIFIED:
                        edge.trust_level = INFERRED
                        edge.accepted = False
                        edge.status_text = self.msg(f"MSG-JOIN-STATUS-{INFERRED}")
                elif type_ok and worth_asking and domain_ok and chance_ok:
                    keep_as_question.append(edge)
                else:
                    to_drop.append(edge)
            # links36: a column of a table that repeats is no rival to a key of that very table the names also point to (a link
            # to it could only multiply rows): it stays a question
            keyed = {(edge.to_schema, edge.to_table) for edge in plausible if edge.unique_parent_key}
            repeating = [edge for edge in plausible if not edge.unique_parent_key and (edge.to_schema, edge.to_table) in keyed]
            keep_as_question.extend(repeating)
            plausible = [edge for edge in plausible if edge not in repeating]
            if len(plausible) > 1:
                table_named = [
                    edge for edge in plausible
                    if table_name_score(edge.from_cols[0], edge.to_table) in _TABLE_NAMED
                ]
                if len(table_named) == 1:
                    home = table_named[0]
                    others = [edge for edge in plausible if edge is not home]
                    if all(self.measured_key_containment(other, home, all_edges) is True for other in others):
                        for edge in others:
                            edge.dropped = True
                            edge.accepted = False
                            edge.trust_level = REJECTED
                            edge.status_text = self.msg(f"MSG-JOIN-STATUS-{REJECTED}")
                            edge.corroboration_flags.append(_HOME_TABLE)
                            edge.evidence.append(Evidence(kind="home_table", ok=False, detail=self.msg("MSG-JOIN-HOME-TABLE", table=home.to_table)))
                            kept.append(edge)
                            dropped += 1
                            self._count("resolve_columns", "home_table")
                        plausible = [home]
            strong_table_parents = [
                edge for edge in plausible
                if table_name_score(edge.from_cols[0], edge.to_table) in _TABLE_NAMED
                and edge.unique_parent_key and edge.orphan_rows == 0
                and edge.child_distinct is not None and edge.child_distinct >= self.min_child_values
            ]
            if len(strong_table_parents) == 1:
                unnamed_alternatives = [
                    edge for edge in keep_as_question
                    if not any(ev.kind == "name_match" and ev.ok for ev in edge.evidence)
                    and "view_sql" not in edge.sources
                    and (edge.chance_p is None or edge.chance_p > self.alpha)  # links38: a fit beyond chance stays a question
                ]
                if unnamed_alternatives:
                    self._count("resolve_columns", "strong_parent_dropped_unnamed", len(unnamed_alternatives))
                    dropped += self.mark_dropped(unnamed_alternatives, kept)
                    keep_as_question = [edge for edge in keep_as_question if edge not in unnamed_alternatives]
            unnamed_candidates = [
                edge for edge in keep_as_question
                if edge.inclusion is not None and edge.inclusion >= self.min_share
                and not any(ev.kind == "name_match" and ev.ok for ev in edge.evidence)
            ]
            if len(unnamed_candidates) > 1:
                for question in unnamed_candidates:
                    question.corroboration_flags.append("multiple_plausible_parents")
                    question.evidence.append(Evidence(kind="candidate_count", count=len(unnamed_candidates), ok=False))
            if len(plausible) > 1:
                plausible.sort(key=lambda e: (
                    0 if "declared_fk" in e.sources else next((ev.count if isinstance(ev.count, int) else _Naming.NONE.value for ev in reversed(e.evidence) if ev.kind == "name_match"), _Naming.NONE.value),
                    -(e.inclusion or 0), e.to_schema, e.to_table, e.to_cols,
                ))
                for edge in plausible:
                    self.make_ambiguous(edge, len(plausible))
                    kept.append(edge)
                self._count("resolve_columns", "ambiguous", len(plausible))
            elif len(plausible) == 1:
                edge = plausible[0]
                score = name_score(edge.from_cols[0], edge.to_table, edge.to_cols[0])
                view_match = "view_sql" in edge.sources
                table_named_key = score in _TABLE_NAMED
                domain_ok = edge.key_domain is not None and edge.key_domain >= self.min_domain
                chance_ok = edge.chance_p is not None and edge.chance_p <= self.alpha
                strong_name = table_named_key or (domain_ok and chance_ok and self.names_own_key(edge))
                parent_stat = self.stats.get((edge.to_schema, edge.to_table, edge.to_cols[0]))
                measured_parent = edge.parent_key_origin == "measured"
                enough_parent_rows = parent_stat is not None and parent_stat.rows >= self.min_parent_rows
                # one row each: only a name that says the parent table, and not the child table, tells which way it points
                direction_clear = edge.cardinality != "one_to_one" or (
                    strong_name and edge.orphan_rows == 0 and table_name_score(edge.from_cols[0], edge.from_table) is None
                )
                base_proof = (
                    edge.unique_parent_key and edge.inclusion is not None and edge.inclusion >= self.min_share
                    and self.orphans_allowed(edge.orphan_rows, edge.checked_rows) and edge.checked_rows > 0
                    and edge.child_distinct is not None and edge.child_distinct >= self.min_child_values
                )
                name_and_chance = strong_name if measured_parent else (strong_name or (domain_ok and chance_ok))
                measured_direction = not measured_parent or (enough_parent_rows and direction_clear)
                full_proof = (
                    base_proof and "canonical_digit_comparison" not in edge.corroboration_flags
                    and name_and_chance and measured_direction
                )
                if declared_edges:
                    self.make_ambiguous(edge, len(plausible) + 1)
                    self._count("resolve_columns", "ambiguous_with_declared")
                elif edge.trust_level == VERIFIED and not full_proof:
                    edge.trust_level = INFERRED
                    edge.accepted = False
                    edge.status_text = self.msg(f"MSG-JOIN-STATUS-{INFERRED}")
                    self._count("resolve_columns", "demoted_full_proof")
                elif full_proof:
                    edge.trust_level = VERIFIED
                    edge.accepted = True
                    edge.status_text = self.msg(f"MSG-JOIN-STATUS-{VERIFIED}")
                else:
                    if measured_parent and not strong_name:
                        self._count("resolve_columns", "not_verified_measured_parent_no_strong_name")
                    elif measured_parent and not enough_parent_rows:
                        self._count("resolve_columns", "not_verified_measured_parent_few_rows")
                    elif measured_parent and not direction_clear:
                        self._count("resolve_columns", "not_verified_measured_parent_one_to_one")
                    elif not edge.unique_parent_key:
                        self._count("resolve_columns", "not_verified_parent_not_unique")
                    elif not name_and_chance:
                        self._count("resolve_columns", "not_verified_name_or_chance")
                    else:
                        self._count("resolve_columns", "not_verified_other")
                kept.append(edge)
            kept.extend(keep_as_question)
            self._count("resolve_columns", "dropped_no_qualifying_parent", len(to_drop))
            dropped += self.mark_dropped(to_drop, kept, preserve_label=True)
        if not_asked_count:
            dropped += not_asked_count
            self.spot("not_asked", count=not_asked_count)
        return kept, dropped

    def row_number_key(self, child_at: tuple[str, str], column: str, parent_at: tuple[str, str], target: str) -> bool:
        """links36: the child's own key, carried as the key of many tables and naming none of them: a running number. Its equal
        values are no connection (300 such tables would otherwise make 90,000 pairs, more than a Build may publish)."""
        child = self.tables.get(child_at)
        if (child is None or column not in self.single_keys(child) or _norm(column) != _norm(target)
                or table_name_score(column, parent_at[1]) is not None or table_name_score(column, child_at[1]) is not None):
            return False
        name = _norm(column)
        if name not in self.key_names:
            self.key_names[name] = sum(any(_norm(k) == name for k in self.single_keys(t)) for t in self.tables.values())
        setting = self.j("generic_key_tables")
        return self.key_names[name] >= int(setting["default"] if isinstance(setting, dict) else setting)

    def only_fit(self, edges: list[JoinEdge]) -> None:
        """links38: a link the search would use by itself needs a Yes as soon as ANY other column also holds every value of its
        column, a repeating one included, by chance or not. What can not be checked counts as fitting."""
        for edge in edges:
            if not edge.accepted or "declared_fk" in edge.sources or len(edge.from_cols) != 1:
                continue
            try:
                fits = self.fits_elsewhere(edge)
            except EgressBlockedError:
                raise
            except Exception:  # noqa: BLE001 - out of time or failed: unknown is never "no other column"
                fits = True
            if fits:
                self.demote(edge, OTHER_FITS)

    def fits_elsewhere(self, edge: JoinEdge) -> bool:
        cs, ct, cc = edge.from_schema, edge.from_table, edge.from_cols[0]
        child = self.stats[(cs, ct, cc)]
        pairs: list[_Pair] = []
        for (schema, table), info in self.tables.items():
            for column in info.columns:
                if (schema, table, column.name) in ((cs, ct, cc), (edge.to_schema, edge.to_table, edge.to_cols[0])):
                    continue
                if not (self.candidate_usable(column, info) or self.countable_hidden(column)):
                    continue  # kept private: it can never be a link
                pair = _Pair(cs, ct, (cc,), schema, table, (column.name,))
                family = self.family(column.type_name)
                own = self.col_info(cs, ct, cc)
                if family is None or (family != self.family(own.type_name)  # type: ignore[union-attr]
                                      and self.numeric_text_child_side(pair) is None):
                    continue
                other = self.stats.get((schema, table, column.name))
                if other is not None:  # what the column counts already rule out
                    if other.distinct < child.distinct:
                        continue
                    if None not in (child.low, child.high, other.low, other.high) and (
                            int(child.low) < int(other.low) or int(child.high) > int(other.high)):
                        continue
                pairs.append(pair)
        size = int(self.j("pairs_per_statement"))
        return any(0 == orphans for k in range(0, len(pairs), size)
                   for orphans, _, _ in self.measure((cs, ct), pairs[k:k + size]).values())

    def may_point_upwards(self, child: tuple[str, str, str], parent: tuple[str, str, str]) -> bool:
        """Before measuring, from the column counts alone: an empty "top" row, several repeated values, all inside the key's range."""
        c, k = self.stats[child], self.stats[parent]
        if c.nonnull >= c.rows or c.distinct >= c.nonnull or c.distinct < self.min_child_values:
            return False
        return c.low is None or k.low is None or (k.low <= c.low and c.high <= k.high)

    def points_upwards(self, edge: JoinEdge) -> bool:
        """A column of any name that looks like "my parent in this table": every value found, several values, repeated, and
        at least one row without one (the top of the tree)."""
        stat = self.stats.get((edge.from_schema, edge.from_table, edge.from_cols[0]))
        return (
            stat is not None and stat.nonnull < stat.rows and edge.orphan_rows == 0 and edge.cardinality != "one_to_one"
            and (edge.child_distinct or 0) >= self.min_child_values
        )

    def mark_not_asked(self, edges: list[JoinEdge], kept: list[JoinEdge]) -> int:
        for edge in edges:
            edge.accepted = False
            edge.dropped = True
            edge.corroboration_flags.append(_NOT_ASKED)
            edge.evidence.append(Evidence(kind="not_asked", ok=False, detail=self.msg("MSG-JOIN-NOT-ASKED")))
            kept.append(edge)
        return len(edges)

    def unmeasured_declared_edge(self, pair: _Pair) -> JoinEdge:
        columns = [
            self.col_info(schema, table, name)
            for schema, table, names in (
                (pair.child_schema, pair.child_table, pair.child_cols),
                (pair.parent_schema, pair.parent_table, pair.parent_cols),
            )
            for name in names
        ]
        if any(late.key == pair.key for late in self.over_time):
            reason = "not_checked"
        elif any(column is None or column.sensitive for column in columns):
            reason = "hidden_column"
        elif any(column is not None and column.unreadable for column in columns):
            reason = "unreadable_column"
        elif any(column is not None and column.not_comparable for column in columns):
            reason = "incompatible_type"
        elif any(
            self.stats.get((schema, table, name)) is not None
            and self.stats[(schema, table, name)].nonnull == 0
            for schema, table, names in (
                (pair.child_schema, pair.child_table, pair.child_cols),
                (pair.parent_schema, pair.parent_table, pair.parent_cols),
            )
            for name in names
        ):
            reason = "empty_table"
        else:
            reason = "not_checked"
        parent = self.tables.get((pair.parent_schema, pair.parent_table))
        parent_key = bool(parent and (
            pair.parent_cols in ([tuple(parent.primary_key)] if parent.primary_key else [])
            or pair.parent_cols in [tuple(key) for key in parent.unique_keys]
        ))
        rel_id = "rel_" + hashlib.sha256(repr(pair.key).encode()).hexdigest()[: int(self.j("id_length"))]
        return JoinEdge(
            rel_id=rel_id, from_schema=pair.child_schema, from_table=pair.child_table, from_cols=pair.child_cols,
            to_schema=pair.parent_schema, to_table=pair.parent_table, to_cols=pair.parent_cols,
            cardinality="many_to_one", trust_level=INFERRED, accepted=False, unique_parent_key=parent_key,
            parent_key_origin="declared" if parent_key else None,
            status_text=self.msg(f"MSG-JOIN-STATUS-{INFERRED}"), sources=["declared_fk"],
            corroboration_flags=[reason], evidence=[
                Evidence(kind="declared_fk", ok=False), Evidence(kind=reason, ok=False),
                *([Evidence(kind="parent_key", ok=True, detail=_DECLARED_EVIDENCE)] if parent_key else []),
            ],
        )

    def measured_key_containment(self, other: JoinEdge, home: JoinEdge, edges: list[JoinEdge]) -> bool | None:
        measured = next((
            edge for edge in edges
            if edge.from_schema == other.to_schema and edge.from_table == other.to_table
            and edge.from_cols == other.to_cols and edge.to_schema == home.to_schema
            and edge.to_table == home.to_table and edge.to_cols == home.to_cols
        ), None)
        if measured is None or measured.inclusion is None or measured.checked_rows <= 0:
            return None
        return measured.inclusion == float(1) and measured.orphan_rows == 0

    def record_name_evidence(self, edge: JoinEdge, score: int | None, view_match: bool) -> None:
        if any(ev.kind == "name_match" for ev in edge.evidence):
            return
        edge.evidence.append(Evidence(kind="name_match", ok=score is not None or view_match, count=score, detail="view_sql" if view_match else None))

    def make_ambiguous(self, edge: JoinEdge, count: int) -> None:
        edge.trust_level = AMBIGUOUS
        edge.accepted = False
        edge.corroboration_flags.append("multiple_plausible_parents")
        edge.evidence.append(Evidence(kind="candidate_count", count=count, ok=False))
        edge.status_text = self.msg(f"MSG-JOIN-STATUS-{AMBIGUOUS}")

    def mark_dropped(self, edges: list[JoinEdge], kept: list[JoinEdge], *, preserve_label: bool = False) -> int:
        for edge in edges:
            if not preserve_label:
                edge.trust_level = REJECTED
                edge.status_text = self.msg(f"MSG-JOIN-STATUS-{REJECTED}")
            edge.accepted = False
            edge.dropped = True
            edge.corroboration_flags.append("no_qualifying_parent")
            kept.append(edge)
        return len(edges)

    # ---- run ---------------------------------------------------------------------------------------
    def run_all(self) -> JoinEvidence:
        fks, _hidden = self.declared_fks()
        wanted: dict[tuple[str, str], list[str]] = {}
        for (schema, table), t in self.tables.items():
            for c in t.columns:
                if (self.candidate_usable(c, t) or self.countable_hidden(c)) and self.family(c.type_name) is not None:
                    wanted.setdefault((schema, table), []).append(c.name)
        for fk in fks:
            for schema, table, cols in ((fk.schema_name, fk.table, fk.columns), (fk.ref_schema, fk.ref_table, fk.ref_columns)):
                wanted.setdefault((schema, table), []).extend(cols)
        edges: list[JoinEdge] = []
        dropped = 0
        chosen: list[_Pair] = []
        total = checked = 0
        unmeasured: list[_Pair] = []
        cut: list[_Pair] = []
        if wanted:
            self.conn = self.factory([_allowed_name(self.dialect, s, t) for s, t in wanted])
            if not self.conn.test_connection().ok:
                raise ConfigError(self.svc.get_message("MSG-DISC-05"))
            try:
                self.profile_tables(wanted)
                pairs = self.build_candidates(fks)
                self.mark_views(pairs)
                before_never = len(pairs)
                pairs = {key: pair for key, pair in pairs.items() if not self.never_usable(pair)}
                self._count("pre_measure_filter", "numeric_text_unnamed", before_never - len(pairs))
                ordered = sorted(pairs.values(), key=self.pair_priority)
                total = len(ordered)
                chosen = ordered[: self.cap]
                cut = ordered[self.cap :]
                if cut:  # never examined: said with their number and their tables, never as "no connection"
                    self._count("pre_measure_filter", "candidate_cap", len(cut))
                    self.spot("limit_reached", count=len(cut))
                    left = Counter((pair.child_schema, pair.child_table) for pair in cut)
                    for (schema, table), count in sorted(left.items()):
                        self.spot("limit_reached", table=table, schema=schema, count=count, label="not examined")
                found: dict[int, JoinEdge | None] = {}
                reached: set[int] = set()
                try:
                    for _first, child, members in self.chunks(chosen):
                        measured = self.measure_chunk(child, members, chosen)
                        reached.update(members)
                        for i in members:
                            if measured.get(i) is not None:
                                try:
                                    found[i] = self.check(chosen[i], measured[i])  # type: ignore[arg-type]
                                except (_BudgetExhausted, EgressBlockedError):
                                    raise
                                except _PairOverTime:
                                    self.not_checked_in_time(chosen[i])
                                except Exception as exc:
                                    self.failed.append(chosen[i])
                                    self.spot("join_check_failed", table=chosen[i].child_table, schema=chosen[i].child_schema, error_type=type(exc).__name__)
                            checked += 1
                    checked -= len(self.over_time)
                    stopped = Counter((pair.child_schema, pair.child_table) for pair in self.over_time)
                    for (schema, table), count in sorted(stopped.items()):
                        self.spot("limit_reached", table=table, schema=schema, count=count, label="not checked")
                finally:
                    edges = [found[i] for i in sorted(found) if found[i] is not None]  # type: ignore[misc]
                    unmeasured = [*self.over_time, *self.failed, *(p for i, p in enumerate(chosen) if i not in reached)]
                    self._count("pre_measure_filter", "over_time", len(self.over_time))
                    self._count("pre_measure_filter", "measure_failed", len(self.failed))
            except _BudgetExhausted:
                # during profiling nothing is chosen yet: what was not checked are the declared links (and the undeclared candidates
                # that were never built)
                self.spot("limit_reached", count=max(len(chosen) - checked, 0) if chosen else len(fks), label="not checked")
            measured_keys = {
                (edge.from_schema, edge.from_table, edge.from_cols, edge.to_schema, edge.to_table, edge.to_cols)
                for edge in edges
            }
            for fk in fks:
                key = (fk.schema_name, fk.table, tuple(fk.columns), fk.ref_schema, fk.ref_table, tuple(fk.ref_columns))
                if key not in measured_keys:
                    edges.append(self.unmeasured_declared_edge(_Pair(*key, declared=[fk])))
            hidden_unmeasured = sum("hidden_column" in edge.corroboration_flags for edge in edges if "declared_fk" in edge.sources)
            if hidden_unmeasured:
                self.spot("join_column_hidden", count=hidden_unmeasured)
            edges, dropped = self.resolve_columns(edges)
            self.open_unmeasured(edges, unmeasured, cut)
            self.identical_keys(edges)
            competing = self.competing(self.structural_fks())
            affected = sum(1 for e in edges if "declared_fk" in e.sources and self.group_of(e) in self.route_stopped)
            if affected:
                self.spot("route_search_stopped", count=affected)
            self.finish_edges(edges, competing)
            self.mark_chance(edges)
            self.only_fit(edges)
        undecided = self.undecided_pointers(edges)
        hidden = {edge.rel_id for edge in edges if self.touches_hidden(edge)}
        for edge in [*edges, *undecided]:
            if self.link_only(edge):
                edge.corroboration_flags.append(HIDDEN_LINK_ONLY)
                if edge.accepted and "declared_fk" not in edge.sources:  # never live by itself; a declared key keeps its rule
                    self.demote(edge, "open_alternative")
        shown = [edge for edge in edges if edge.rel_id not in hidden]
        ranks = self.rank(shown)
        question_groups = self.question_groups(shown, ranks)
        self.questions(edges)
        self.audit_done(len(edges), total, checked)
        evidence = JoinEvidence(
            edges=edges,
            blind_spots=self.spots,
            question_groups=question_groups,
            question_group_limit=self.question_limit(),
            further=self.further_links(shown, ranks),
            dropped_candidates=dropped,
            queries_used=self.used,
            candidates_total=total,
            candidates_checked=checked,
            candidate_counts=self.counts,
        )
        evidence.hide(hidden)
        evidence.keep_undecided(undecided)
        return evidence

    def link_only(self, edge: JoinEdge) -> bool:
        """A link over columns hidden only for how their values look: offered to the administrator, no name published. (A
        declared key measured in this same build is still joined internally, the older rule.)"""
        if edge.dropped or edge.trust_level == REJECTED or len(edge.from_cols) != 1:
            return False
        ends = [(edge.from_schema, edge.from_table, edge.from_cols[0]), (edge.to_schema, edge.to_table, edge.to_cols[0])]
        hidden = [column for column in (self.col_info(*end) for end in ends) if column is not None and column.sensitive]
        return bool(hidden) and all(column.sensitive_reason in _HIDDEN_BY_VALUES for column in hidden)

    def undecided_pointers(self, edges: list[JoinEdge]) -> list[JoinEdge]:
        """Every column that points at a table although no link between them was ever decided: the column or the key is empty,
        of another type, not unique, or the pair was never reached. The planner must not take another way round such a link.
        Columns hidden by their name or as personal stay out completely."""
        have = {(e.from_schema, e.from_table, e.from_cols, e.to_schema, e.to_table) for e in edges
                if e.accepted or "declared_fk" in e.sources}
        known = {(e.from_schema, e.from_table, e.from_cols, e.to_schema, e.to_table, e.to_cols) for e in edges}

        def open_column(column: ColumnInfo) -> bool:
            return not column.unreadable and (not column.sensitive or column.sensitive_reason in _HIDDEN_BY_VALUES)

        out: list[JoinEdge] = []
        for (ps, pt), parent in sorted(self.tables.items()):
            keys = self.single_keys(parent)
            for target in parent.columns:
                if not open_column(target):
                    continue
                for (cs, ct), child in sorted(self.tables.items()):
                    if (cs, ct) == (ps, pt):
                        continue
                    for column in child.columns:
                        key = (cs, ct, (column.name,), ps, pt, (target.name,))
                        if (key in known or (cs, ct, (column.name,), ps, pt) in have or not open_column(column)
                                or not points_at(column.name, pt, target.name, keys)
                                or self.row_number_key((cs, ct), column.name, (ps, pt), target.name)):
                            continue
                        out.append(self.undecided_edge(key, column, target, keys))
        return out

    def undecided_edge(self, key: tuple, column: ColumnInfo, target: ColumnInfo, keys: set[str]) -> JoinEdge:
        """Offered without any measurement, marked with the reason."""
        cs, ct, (cc,), ps, pt, (pc,) = key
        child, parent = self.stats.get((cs, ct, cc)), self.stats.get((ps, pt, pc))
        unique = pc in keys or bool(parent and parent.rows and parent.nonnull == parent.rows == parent.distinct)
        if self.family(column.type_name) is None or self.family(target.type_name) is None:
            reason = "incompatible_type"
        elif any(stat is not None and stat.nonnull == 0 for stat in (child, parent)):
            reason = "empty_column"
        elif not unique:
            reason = "parent_not_unique"
        else:
            reason = "not_checked"
        origin = ("declared" if pc in keys else "measured") if unique else None
        return JoinEdge(
            rel_id=relation_id(key, int(self.j("id_length"))), from_schema=cs, from_table=ct, from_cols=(cc,), to_schema=ps,
            to_table=pt, to_cols=(pc,), cardinality="many_to_one", trust_level=INFERRED, accepted=False, unique_parent_key=unique,
            parent_key_origin=origin, status_text=self.msg(f"MSG-JOIN-STATUS-{INFERRED}"), sources=["inference"],
            corroboration_flags=[UNDECIDED, reason], evidence=[Evidence(kind=reason, ok=False)],
        )

    def chunks(self, chosen: list[_Pair]) -> list[tuple[int, tuple[str, str], list[int]]]:
        """Group the chosen pairs by child table and cut each group into statements of the configured size, best-ranked first."""
        groups: dict[tuple[str, str], list[int]] = {}
        for i, pair in enumerate(chosen):
            groups.setdefault((pair.child_schema, pair.child_table), []).append(i)
        size = int(self.j("pairs_per_statement"))
        out = [(idx[k], child, idx[k : k + size]) for child, idx in groups.items() for k in range(0, len(idx), size)]
        return sorted(out, key=lambda c: c[0])

    def measure_chunk(
        self, child: tuple[str, str], members: list[int], chosen: list[_Pair]
    ) -> dict[int, tuple[int, int | None, int | None] | None]:
        """One statement for the chunk; if it fails, each pair is tried alone so only the failing pair is left out."""
        pairs = [chosen[i] for i in members]
        first_error = ""
        try:
            got = self.measure(child, pairs)
            return {i: got[k] for k, i in enumerate(members)}
        except (_BudgetExhausted, EgressBlockedError):
            raise
        except Exception as exc:
            first_error = type(exc).__name__
        out: dict[int, tuple[int, int | None, int | None] | None] = {}
        for k, i in enumerate(members):
            error = first_error
            out[i] = None
            if len(members) > 1:
                try:
                    out[i] = self.measure(child, [pairs[k]])[0]
                    continue
                except (_BudgetExhausted, EgressBlockedError):
                    raise
                except Exception as exc:
                    error = type(exc).__name__
            if error == _PairOverTime.__name__:
                self.not_checked_in_time(pairs[k])
                continue
            self.failed.append(pairs[k])
            self.spot("join_check_failed", table=pairs[k].child_table, schema=pairs[k].child_schema, error_type=error)
        return out

    def not_checked_in_time(self, pair: _Pair) -> None:
        self.over_time.append(pair)

    def touches_hidden(self, edge: JoinEdge) -> bool:
        ends = [(edge.from_schema, edge.from_table, c) for c in edge.from_cols] + [(edge.to_schema, edge.to_table, c) for c in edge.to_cols]
        return any(column is not None and column.sensitive for column in (self.col_info(*end) for end in ends))

    def demote(self, edge: JoinEdge, flag: str) -> None:
        """Not live by itself any more: a question for the admin."""
        edge.accepted = False
        if edge.trust_level == VERIFIED:
            edge.trust_level = INFERRED
            edge.status_text = self.msg(f"MSG-JOIN-STATUS-{INFERRED}")
        edge.corroboration_flags.append(flag)

    def open_unmeasured(self, edges: list[JoinEdge], pairs: list[_Pair], cut: list[_Pair]) -> None:
        """A pair that was stopped, failed or never reached is an open alternative for its column, never "no counter-evidence":
        it is asked, and nothing that only measuring made live for that column stays live. A declared key is authoritative.
        `cut`: pairs beyond the candidate limit, judged by their names only: one that a name or view points to, on a column with a
        live link, is such an alternative too."""
        declared = {self.group_of(e) for e in edges if "declared_fk" in e.sources}
        live = {self.group_of(e) for e in edges if e.accepted}
        have = {(self.group_of(e), e.to_schema, e.to_table, e.to_cols) for e in edges}
        open_columns: set[tuple] = set()
        for pair, beyond in [*((p, False) for p in pairs), *((p, True) for p in cut)]:
            column = (pair.child_schema, pair.child_table, pair.child_cols)
            if pair.declared or column in declared or (column, pair.parent_schema, pair.parent_table, pair.parent_cols) in have:
                continue
            named = pair.view_names or name_score(pair.child_cols[0], pair.parent_table, pair.parent_cols[0]) is not None
            if not named and column not in live:
                continue  # nothing rests on it: no name or view points there and the column has no live link
            if beyond and not (named and column in live):
                continue
            open_columns.add(column)
            have.add((column, pair.parent_schema, pair.parent_table, pair.parent_cols))
            rel_id = "rel_" + hashlib.sha256(repr(pair.key).encode()).hexdigest()[: int(self.j("id_length"))]
            edges.append(JoinEdge(
                rel_id=rel_id, from_schema=pair.child_schema, from_table=pair.child_table, from_cols=pair.child_cols,
                to_schema=pair.parent_schema, to_table=pair.parent_table, to_cols=pair.parent_cols,
                cardinality="many_to_one", trust_level=INFERRED, accepted=False, parent_key_origin=pair.parent_key_origin,
                # the column counts were read with the tables: only the match is unmeasured, the key is not called repeating
                unique_parent_key=pair.parent_key_origin is not None,
                status_text=self.msg(f"MSG-JOIN-STATUS-{INFERRED}"), sources=["inference"],
                corroboration_flags=["not_checked"], evidence=[Evidence(kind="not_checked", ok=False)],
            ))
        for edge in edges:
            if edge.accepted and self.group_of(edge) in open_columns and not {"declared_fk", "view_sql"} & set(edge.sources):
                self.demote(edge, "open_alternative")

    def identical_keys(self, edges: list[JoinEdge]) -> None:
        """Two tables with the very same keys: equal numbers do not prove the same things. Only a declared foreign key makes the
        link live (in its own direction); else the admin gets ONE question, never both directions live."""
        ends = {(self.group_of(e), e.to_schema, e.to_table, e.to_cols): e for e in edges}
        # a declared link first; else keep, as the one question, the direction that ends at a declared key, then the one whose
        # column is named after its parent table
        def closeness(e: JoinEdge) -> float:
            score = name_score(e.from_cols[0], e.to_table, e.to_cols[0])  # smaller is closer
            return math.inf if score is None else score

        for edge in sorted(edges, key=lambda e: ("declared_fk" not in e.sources, e.parent_key_origin != "declared", closeness(e),
                                                 e.from_table, e.to_table)):
            if edge.dropped or len(edge.from_cols) != 1:
                continue
            stat = self.stats.get((edge.from_schema, edge.from_table, edge.from_cols[0]))
            # the same set of values, unique on both sides, whether the keys are declared or only measured (a measured key as
            # everywhere: enough rows); two tables without any declared key and the same column name as before
            table = self.tables.get((edge.from_schema, edge.from_table))
            parent = self.tables.get((edge.to_schema, edge.to_table))
            keys = self.single_keys(table) if table is not None else set()
            other = self.single_keys(parent) if parent is not None else set()
            top = self.stats.get((edge.to_schema, edge.to_table, edge.to_cols[0]))
            as_keys = (
                (edge.from_cols[0] in keys or (stat is not None and stat.rows >= self.min_parent_rows))
                and (edge.to_cols[0] in other or (top is not None and top.rows >= self.min_parent_rows))
            ) or (not keys and not other and _norm(edge.from_cols[0]) == _norm(edge.to_cols[0]))
            identical = (
                as_keys and stat is not None and stat.nonnull == stat.rows == stat.distinct
                and edge.unique_parent_key and edge.orphan_rows == 0 and edge.child_distinct == edge.key_domain
            )
            if not identical:
                continue
            if "declared_fk" not in edge.sources:
                self.demote(edge, "identical_key")
            back = ends.get(((edge.to_schema, edge.to_table, edge.to_cols), edge.from_schema, edge.from_table, edge.from_cols))
            if back is not None and "declared_fk" not in back.sources and not back.dropped:
                back.accepted, back.dropped, back.trust_level = False, True, REJECTED
                back.status_text = self.msg(f"MSG-JOIN-STATUS-{REJECTED}")
                back.corroboration_flags.append("identical_key_reverse")

    @staticmethod
    def group_of(e: JoinEdge) -> tuple[str, str, tuple[str, ...]]:
        return (e.from_schema, e.from_table, tuple(e.from_cols))

    def finish_edges(self, edges: list[JoinEdge], competing: dict[tuple, str]) -> None:
        by_tables: dict[tuple, set[tuple[str, ...]]] = {}
        for e in edges:
            if "declared_fk" in e.sources:
                by_tables.setdefault((e.from_schema, e.from_table, e.to_schema, e.to_table), set()).add(e.from_cols)
        for e in edges:
            key = (e.from_schema, e.from_table, e.from_cols, e.to_schema, e.to_table, e.to_cols)
            if "declared_fk" in e.sources and len(by_tables[(e.from_schema, e.from_table, e.to_schema, e.to_table)]) > 1:
                e.role_playing = True
                e.alias = "_".join(e.from_cols)
                e.corroboration_flags.append("role_playing")
            if "declared_fk" in e.sources and self.group_of(e) in self.route_stopped:
                e.corroboration_flags.append("route_search_stopped")
                e.accepted = False  # R24: declared label kept, but never auto-accepted while a competing route may be missed
            gid = competing.get(key)
            if gid is not None:
                e.evidence.append(Evidence(kind="competing_path", detail=e.trust_level))
                e.corroboration_flags.append("competing_path")
                e.competing_group = gid
                e.trust_level, e.accepted = AMBIGUOUS, False
                e.status_text = self.msg(f"MSG-JOIN-STATUS-{AMBIGUOUS}")

    def mark_chance(self, edges: list[JoinEdge]) -> None:
        """An open pair that only equal numbers point to, where chance explains them: the parent key is a dense running number
        (more than `dense_key_min_share` of the numbers between its smallest and largest value are used) and the child values lie
        inside that range. Sparse numbers that all fit are never chance."""
        limit = float(self.j("dense_key_min_share"))
        for e in edges:
            if e.accepted or len(e.from_cols) != 1 or {"declared_fk", "view_sql"} & set(e.sources):
                continue
            if e.unique_parent_key and name_score(e.from_cols[0], e.to_table, e.to_cols[0]) is not None:
                continue
            if e.chance_p is not None and e.chance_p <= self.alpha:
                continue  # beyond chance: a real rival
            child = self.stats.get((e.from_schema, e.from_table, e.from_cols[0]))
            key = self.stats.get((e.to_schema, e.to_table, e.to_cols[0]))
            if child is None or key is None or None in (child.low, child.high, key.low, key.high):
                continue
            low, high = int(key.low), int(key.high)
            if key.distinct / (high - low + 1) > limit and low <= int(child.low) and int(child.high) <= high:
                e.corroboration_flags.append(DENSE_OVERLAP)

    # ---- the order of what is offered (never a decision) -----------------------------------------
    def rank(self, edges: list[JoinEdge]) -> dict[str, float]:
        """One score per link for the ORDER of questions only, from published foreign key signals (Rostin et al. 2009; HoPF 2020):
        coverage of the parent key, difference of value lengths, child values outside the parent's range, table sizes, name
        similarity over table and column, one main key per table, no cycles. It changes no label, no live link, no number."""
        weights = self.j("further_rank_weights")
        reaches: dict[tuple[str, str], set[tuple[str, str]]] = {}
        for e in edges:
            if e.accepted:
                reaches.setdefault((e.from_schema, e.from_table), set()).add((e.to_schema, e.to_table))

        def closes_cycle(e: JoinEdge) -> bool:
            child, pending, seen = (e.from_schema, e.from_table), [(e.to_schema, e.to_table)], set()
            while pending:
                here = pending.pop()
                if here == child:
                    return True
                if here not in seen:
                    seen.add(here)
                    pending.extend(reaches.get(here, ()))
            return False

        return {e.rel_id: sum(float(weights[name]) * value for name, value in self.signals(e, closes_cycle(e)).items()) for e in edges}

    def signals(self, e: JoinEdge, cycle: bool) -> dict[str, float]:
        """Each between 0 (against) and 1 (for); a signal that cannot be read from what was measured counts as 0."""
        child = self.stats.get((e.from_schema, e.from_table, e.from_cols[0]))
        key = self.stats.get((e.to_schema, e.to_table, e.to_cols[0]))
        parent = self.tables.get((e.to_schema, e.to_table))
        coverage = (e.overlap or 0) / e.key_domain if e.key_domain else 0.0
        length = outside = rows = 0.0
        if child is not None and key is not None:
            rows = min(child.rows, key.rows) / key.rows if key.rows else 0.0
            if None not in (child.low, child.high, key.low, key.high):
                own = (len(str(child.low)) + len(str(child.high)), len(str(key.low)) + len(str(key.high)))
                length = min(own) / max(own)
                span = int(child.high) - int(child.low) + 1
                inside = min(int(child.high), int(key.high)) - max(int(child.low), int(key.low)) + 1
                outside = max(inside, 0) / span
        return {
            "coverage": coverage, "length": length, "outside": outside, "size": rows,
            "name": difflib.SequenceMatcher(None, _norm(e.from_cols[0]), _norm(f"{e.to_table}_{e.to_cols[0]}")).ratio(),
            "main_key": float(parent is not None and (
                tuple(parent.primary_key) == e.to_cols or (not parent.primary_key and e.to_cols[0] in self.single_keys(parent))
            )),
            "cycle": float(not cycle),
        }

    def further_links(self, edges: list[JoinEdge], ranks: dict[str, float]) -> list[dict[str, Any]]:
        """The pairs that are not asked (no name or view evidence and a failed test, or another table is the home of the key) but
        have the right type and a unique parent key: never used, listed under "Show more" as ONE question per child column with its best parents as choices."""
        columns: dict[tuple, list[JoinEdge]] = {}
        for e in edges:
            if not {_NOT_ASKED, _HOME_TABLE} & set(e.corroboration_flags) or len(e.from_cols) != 1 or not e.unique_parent_key:
                continue
            if any(ev.kind == "type_match" and ev.ok for ev in e.evidence):
                columns.setdefault(self.group_of(e), []).append(e)
        items = []
        for (schema, table, cols), members in columns.items():
            members.sort(key=lambda e: (-ranks[e.rel_id], e.to_schema, e.to_table, e.to_cols))
            items.append({
                "child": {"schema": schema, "table": table, "columns": list(cols)},
                "choices": [{**self.group_link(e), "reasons": self.why_not_asked(e)} for e in members],
                "links": [self.group_link(e) for e in members],  # the same shape as a question, so it can be confirmed
            })
        items.sort(key=lambda x: (-ranks[x["choices"][0]["rel_id"]], repr(x["child"])))
        first = int(self.j("further_questions_first"))
        for i, item in enumerate(items):
            item["displayed"] = i < first
        return items

    def why_not_asked(self, e: JoinEdge) -> list[str]:
        """The tests the pair failed, as codes."""
        if _HOME_TABLE in e.corroboration_flags:
            return ["home_table"]
        failed = []
        if (e.inclusion or 0) < self.min_share:
            failed.append("inclusion")
        if e.key_domain is None or e.key_domain < self.min_domain:
            failed.append("domain")
        if e.chance_p is None or e.chance_p > self.alpha:
            failed.append("chance")
        return failed or ["generic_key"]

    def questions(self, edges: list[JoinEdge]) -> None:
        """Summarize logical question groups by label, not by the number of candidate edges."""
        for label in _QUESTION_LABELS:
            n = sum(1 for edge in edges if edge.trust_level == label and not edge.dropped)
            if n:
                self.spot("relationship_label_items", count=n, label=label, status=self.msg(f"MSG-JOIN-STATUS-{label}"))
        n_rejected = sum(1 for edge in edges if edge.trust_level == REJECTED and not edge.dropped)
        if n_rejected:
            self.spot("relationship_label_items", count=n_rejected, label=REJECTED, status=self.msg(f"MSG-JOIN-STATUS-{REJECTED}"))

    def question_groups(self, edges: list[JoinEdge], ranks: dict[str, float] | None = None) -> list[dict[str, Any]]:
        ranks = self.rank(edges) if ranks is None else ranks
        ambiguous: dict[tuple[str, str, tuple[str, ...]], list[JoinEdge]] = {}
        grouped: dict[tuple[str, str, tuple[str, ...]], list[JoinEdge]] = {}
        ambiguous_children = {
            (edge.from_schema, edge.from_table, edge.from_cols)
            for edge in edges
            if "multiple_plausible_parents" in edge.corroboration_flags
        }
        for edge in edges:
            if edge.trust_level in _QUESTION_LABELS and not edge.dropped:
                child_key = (edge.from_schema, edge.from_table, edge.from_cols)
                if child_key in ambiguous_children and (
                    "multiple_plausible_parents" in edge.corroboration_flags or "declared_fk" in edge.sources
                ):
                    ambiguous.setdefault(child_key, []).append(edge)
                else:
                    parent_key = (edge.to_schema, edge.to_table, edge.to_cols)
                    grouped.setdefault(parent_key, []).append(edge)
        items = []
        for (schema, table, child_cols), members in ambiguous.items():
            members.sort(key=lambda e: (
                0 if "declared_fk" in e.sources else 1,
                next((ev.count if isinstance(ev.count, int) else _Naming.NONE.value for ev in reversed(e.evidence) if ev.kind == "name_match"), _Naming.NONE.value),
                -ranks[e.rel_id], e.to_schema, e.to_table, e.to_cols,
            ))
            child_columns = [{
                "schema": schema,
                "table": table,
                "columns": list(child_cols),
                "label": members[0].trust_level,
                "name_evidence": any(
                    ev.kind == "name_match" and ev.ok for edge in members for ev in edge.evidence
                ),
            }]
            if any("second_role_column" in edge.corroboration_flags for edge in members):
                for sibling in edges:
                    if (sibling.from_schema, sibling.from_table) != (schema, table):
                        continue
                    if not (
                        sibling.accepted or "declared_fk" in sibling.sources
                        or any(ev.kind == "name_match" and ev.ok for ev in sibling.evidence)
                    ):
                        continue
                    if not any(
                        sibling.to_schema == member.to_schema and sibling.to_table == member.to_table
                        for member in members
                    ):
                        continue
                    if not any(
                        item["table"] == sibling.from_table and item["columns"] == list(sibling.from_cols)
                        for item in child_columns
                    ):
                        child_columns.append({
                            "schema": sibling.from_schema, "table": sibling.from_table,
                            "columns": list(sibling.from_cols), "label": sibling.trust_level,
                            "name_evidence": any(ev.kind == "name_match" and ev.ok for ev in sibling.evidence),
                        })
            items.append({
                "kind": "multiple_parents",
                "child": {"schema": schema, "table": table, "columns": list(child_cols)},
                "child_columns": child_columns,
                "candidates": [
                    {"schema": e.to_schema, "table": e.to_table, "columns": list(e.to_cols), "inclusion": e.inclusion, "label": e.trust_level}
                    for e in members
                ],
                "labels": sorted({edge.trust_level for edge in members}),
                "links": [self.group_link(e) for e in members],
                "benefit_order": 0 if self.table_has_measures(schema, table) else 1,
            })
        for (schema, table, cols), members in grouped.items():
            fact_first = any(self.table_has_measures(e.from_schema, e.from_table) for e in members)
            child_columns = [
                {
                    "schema": e.from_schema,
                    "table": e.from_table,
                    "columns": list(e.from_cols),
                    "label": e.trust_level,
                    "name_evidence": any(ev.kind == "name_match" and ev.ok for ev in e.evidence),
                }
                for e in members
            ]
            for sibling in edges:
                if not sibling.accepted or (sibling.to_schema, sibling.to_table, sibling.to_cols) != (schema, table, cols):
                    continue
                if any(
                    "second_role_column" in member.corroboration_flags
                    and (member.from_schema, member.from_table) == (sibling.from_schema, sibling.from_table)
                    for member in members
                ) and not any(
                    (child["schema"], child["table"], tuple(child["columns"])) == (sibling.from_schema, sibling.from_table, sibling.from_cols)
                    for child in child_columns
                ):
                    child_columns.append({
                        "schema": sibling.from_schema, "table": sibling.from_table, "columns": list(sibling.from_cols),
                        "label": sibling.trust_level, "name_evidence": any(ev.kind == "name_match" and ev.ok for ev in sibling.evidence),
                    })
            items.append({
                "kind": "parent_key",
                "parent_schema": schema,
                "parent_table": table,
                "parent_columns": list(cols),
                "labels": sorted({e.trust_level for e in members}),
                "child_columns": child_columns,
                "links": [self.group_link(e) for e in members],
                "benefit_order": 0 if fact_first else 1,
            })
        items = self.merge_numbered(items)
        by_id = {edge.rel_id: edge for edge in edges}
        items.sort(key=lambda x: (
            x["benefit_order"],
            0 if any(child.get("name_evidence", False) for child in x.get("child_columns", [])) or x["kind"] == "multiple_parents" else 1,
            -max(ranks[link["rel_id"]] for link in x["links"]),
            self.evidence_rank([by_id[link["rel_id"]] for link in x["links"]]),
            repr(x),
        ))
        limit = self.question_limit()
        for i, item in enumerate(items):
            item["displayed"] = i < limit
            item["page"] = i // max(limit, 1) + 1
        return items

    @staticmethod
    def group_link(edge: JoinEdge) -> dict[str, Any]:
        """One open link of a question: the group can be confirmed as a whole, and this link alone can be left out."""
        return {
            "rel_id": edge.rel_id, "from_schema": edge.from_schema, "from_table": edge.from_table,
            "from_columns": list(edge.from_cols), "to_schema": edge.to_schema, "to_table": edge.to_table,
            "to_columns": list(edge.to_cols), "label": edge.trust_level,
        }

    @staticmethod
    def merge_numbered(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Columns that differ only by a number (slot_1 to slot_11) and may point to the same tables are ONE question."""
        merged: dict[tuple, dict[str, Any]] = {}
        out: list[dict[str, Any]] = []
        for item in items:
            if item["kind"] != "multiple_parents":
                out.append(item)
                continue
            child = item["child"]
            key = (
                child["schema"], child["table"], tuple(re.sub(r"\d+", "#", _norm(c)) for c in child["columns"]),
                frozenset((c["schema"], c["table"]) for c in item["candidates"]),
            )
            home = merged.get(key)
            if home is None:
                merged[key] = item
                out.append(item)
                continue
            for part in ("child_columns", "candidates", "links"):
                home[part] += [entry for entry in item[part] if entry not in home[part]]
            home["labels"] = sorted({*home["labels"], *item["labels"]})
        return out

    def evidence_rank(self, members: list[JoinEdge]) -> tuple:
        """Smaller is better: the closest name, then the largest share of rows that find a partner, then the least likely chance."""
        names = [
            next((ev.count for ev in edge.evidence if ev.kind == "name_match" and isinstance(ev.count, int)), math.inf)
            for edge in members
        ]
        shares = [edge.inclusion or 0 for edge in members]
        chances = [edge.chance_p for edge in members if edge.chance_p is not None]
        return min(names, default=math.inf), -max(shares, default=0), min(chances, default=math.inf)

    def table_has_measures(self, schema: str, table: str) -> bool:
        measure_types = {"float", "real", "decimal", "numeric", "money", "smallmoney"}
        return any(
            re.sub(r"\(.*", "", c.type_name).strip().lower() in measure_types
            for t in self.tables.values() if t.schema_name == schema and t.name == table for c in t.columns
        )

    def question_limit(self) -> int:
        setting = self.j("max_question_groups")
        return int(setting["default"] if isinstance(setting, dict) else setting)

    def audit_done(self, edges: int, total: int, checked: int) -> None:
        if self.audit is None:
            return
        self.audit.record_event(
            kind="join_evidence_done",
            rule_id=str(self.j("audit_rule_id")),
            pid=os.getpid(),
            protocol="SQLITE" if self.dialect == "sqlite" else "TDS",
            remote_ip=str(self.cfg.get("network.engine_host")),
            remote_port=int(self.svc.engine_setting("audit", "sentinel_no_port")),
            details={"edges": edges, "candidates": total, "checked": checked, "queries": self.used},
        )


def _as_declared(snapshot: Snapshot, svc: ConfigService) -> Snapshot:
    """Links are judged by the declared type: a text column that reads as dates is still text to the database."""
    texts = {str(v).casefold() for v in svc.engine_setting("answer_model", "dimension_types")}
    out = snapshot.model_copy(deep=True)
    for table in out.tables:
        for c in table.columns:
            if c.type_inferred and c.type_name == "date" and str(c.declared_type_name or "").split("(", 1)[0].casefold() in texts:
                c.type_name = c.declared_type_name
    return out


def propose_joins(
    snapshot: Snapshot,
    *,
    data_connector_factory: Callable[[Sequence[str]], ReadOnlySqlConnector],
    config_service: ConfigService | None = None,
    config: EngineConfig | None = None,
    audit_store: AuditStore | None = None,
) -> JoinEvidence:
    """Check candidate relationships of a structure snapshot and label each one. Never accepts anything by itself."""
    svc = config_service or ConfigService()
    cfg = config or svc.load()
    return _Joiner(_as_declared(snapshot, svc), data_connector_factory, svc, cfg, audit_store).run_all()
