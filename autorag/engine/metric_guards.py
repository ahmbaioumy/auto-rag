"""WO-G3-KNOW S5b: metric guards (SEMANTIC_CONTRACT 10.5, D6).

Given one metric formula and a request (group-by dimensions, period, filters), the guards either REFUSE with a plain message
(no SQL is ever built for a refusal) or return the plan for the allowed case, built with the pinned `sqlglot` builder API:

* grain: a breakdown finer than the grain the measure is recorded at is refused (`MSG-SEM-04`);
* additivity: a non-additive measure is never summed; a semi-additive measure uses its declared first / last / average per entity
  and is never added up over time;
* ratio: a division always compiles to `CAST(agg(num) AS DOUBLE) / NULLIF(CAST(agg(den) AS DOUBLE), 0)`; an average of row ratios
  is refused unless it is its own flagged metric;
* fan-out: each fact is aggregated at its own grain (pre-aggregation) and the blocks are combined per group; a group-by or filter
  that only a finer table has is refused; only confirmed (`accepted`) links are used.

This is the library G4's planner will call; it is not an answer route, it reads no database and it calls no model.
"""

from __future__ import annotations

import dataclasses
import datetime as _dt
import unicodedata as _unicodedata
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Collection, Iterable, Sequence

from sqlglot import expressions as exp

from autorag.engine import formula_ast as fa
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_resolve as kr
from autorag.engine.config import get_engine_setting, get_message

MSG_FINER_GRAIN = "MSG-SEM-04"
MSG_NON_ADDITIVE = "MSG-GRD-01"
MSG_SEMI_ADDITIVE = "MSG-GRD-02"
MSG_ROW_RATIO = "MSG-GRD-03"
MSG_FAN_OUT = "MSG-GRD-04"
MSG_LINK_UNCONFIRMED = "MSG-GRD-05"
MSG_NO_LINK = "MSG-SEM-107"  # no way at all between the two tables: nothing an admin could confirm
MSG_UNKNOWN_NAME = "MSG-GRD-06"
MSG_CANNOT_PLAN = "MSG-GRD-07"
MSG_BAD_PERIOD = "MSG-GRD-08"
MSG_ROW_RATIO_TOTAL = "MSG-GRD-09"
MSG_WHY_PERIOD = "MSG-GRD-WHY-period"
MSG_WHY_SEMI = "MSG-GRD-WHY-semi"
MSG_WHY_MIXED = "MSG-GRD-WHY-mixed"
MSG_WHY_NOT_METRIC = "MSG-GRD-WHY-not-metric"
MSG_GRAIN_AND = "MSG-GRD-AND"
# M1 rule 8: two accepted ways to reach a table = refuse and ask the admin. The kit has no "two ways" text yet (MSG-GRD-10 is only
# proposed in the M1 report), so the "link not confirmed" text stands in; the reason tells the two cases apart.
MSG_PATH_AMBIGUOUS = MSG_LINK_UNCONFIRMED
REASON_AMBIGUOUS = "ambiguous_path"

REASON_FINER = "finer_than_grain"
REASON_NON_ADDITIVE = "non_additive_sum"
REASON_SEMI = "semi_additive_over_time"
REASON_ROW_RATIO = "row_ratio_average"
REASON_ROW_RATIO_TOTAL = "row_ratio_aggregate"
REASON_FAN_OUT = "fan_out"
REASON_LINK = "link_not_confirmed"
REASON_NO_LINK = "no_link"
MEASURED_KEY_DUPLICATE_PREFIX = "__measured_key_duplicate_"
WITHOUT_PARTNER_PREFIX = "__rows_without_partner_"
UNMATCHED_PREFIX = "__unmatched_rows_"
CHECK_DUPLICATE, CHECK_UNMATCHED = "duplicate_key", "unmatched_rows"
EMPTY_PREFIX = "__empty_link_rows_"
CHECK_EMPTY = "empty_link_value"
CHECK_SPELLING = "key_written_differently"  # SQL Server joins two text keys whose bytes differ
SPELLING_PREFIX = "__key_spelling_"
REASON_WITHOUT_VALUE, REASON_LINK_FOUND = "rows_without_value", "link_found"
REASON_USUAL_WAY = "usual_way"
REASON_WITHOUT_PARTNER = "rows_without_partner"
REASON_UNKNOWN = "unknown_name"
REASON_CANNOT = "cannot_plan"
REASON_PERIOD = "bad_period"
REASON_CONFLICT = kr.REASON_CONFLICT
REASON_COLUMN_TYPE = "unknown_column_type"

VALUE_COLUMN = "value"
_SEMI_PREFIX = "semi_additive:"
_SEMI_LAST, _SEMI_FIRST, _SEMI_AVG = "last", "first", "avg"
_NON_ADDITIVE = "non_additive"
_DISTINCT_COUNT = "distinct_count"
_EDGE = "e"
_EDGE_ROWS = "r"
_EDGE_COLUMN = "edge_time"
_DIM_PREFIX = "g3_dim_"
_GROUP_PREFIX = "g3_grp_"
_AVG_PREFIX = "g3_avg_"
_MEASURE_PREFIX = "m"
_BLOCK_PREFIX = "b"
_KEYS_ALIAS = "k"
_DOUBLE = "DOUBLE"
_BIGINT = "BIGINT"
# declared source column types (lower case, size suffix removed); any other declared type fails closed
_INTEGER_TYPES = frozenset({"int", "integer", "bigint", "smallint", "tinyint", "bit"})
_NUMERIC_TYPES = _INTEGER_TYPES | {"float", "double", "real", "decimal", "decimal_scaled", "numeric", "money", "smallmoney"}
_OTHER_TYPES = frozenset({"date", "datetime", "datetime2", "smalldatetime", "timestamp", "datetimeoffset", "time", "char", "varchar", "nchar", "nvarchar", "text", "ntext", "uniqueidentifier", "bool", "boolean", "private_code_text"})
_SUMMING = frozenset({"SUM", "AVG"})
_COMPLETE, _SAMPLE, _UNKNOWN = "complete", "sample", "unknown"
MSG_INCOMPLETE = "MSG-SEM-03"
MSG_UNKNOWN_TYPE = "MSG-SEM-08"
REASON_COMPLETENESS = "incompatible_completeness"
_TSQL_NAMES = frozenset({"tsql", "mssql"})
_END_MARK = "# end:"
_QUOTE_PAIRS = frozenset({("[", "]"), ("\"", "\""), ("`", "`")})
# Transact-SQL reserved keywords (data file, one per line): an identifier spelled like one must be quoted, on every dialect.
_RESERVED_FILE = Path(__file__).resolve().parent.parent / "config" / "tsql_reserved_words.txt"
_TEXT = "g3_text"  # meta mark of a text column of a SQL Server source ("var" or "fixed" width)
_DAY_LITERAL = "g3_day"  # meta flag of a period boundary: an ISO day that must stay unambiguous on SQL Server
_ROW_LEVEL_ONLY = frozenset({"SUM", "MIN", "MAX"})  # adding up / comparing row-by-row ratios is never a ratio of totals
_SOURCE_PREFIX = "t"  # alias of a schema-qualified table (`dbo.sales` is not one identifier)

_AGGREGATES: dict[str, Callable[..., exp.Expression]] = {
    "SUM": exp.Sum, "AVG": exp.Avg, "MIN": exp.Min, "MAX": exp.Max, "COUNT": exp.Count,
}
_ARITHMETIC: dict[str, Callable[..., exp.Expression]] = {"add": exp.Add, "sub": exp.Sub, "mul": exp.Mul}
# the only positions where a bare (aggregate-free) division can still become a ratio of totals: directly under + - * / and negation
_TOP_LEVEL_TAGS = frozenset({*_ARITHMETIC, "div", "neg"})
_COMPARISONS: dict[str, Callable[..., exp.Expression]] = {
    "eq": exp.EQ, "ne": exp.NEQ, "gt": exp.GT, "ge": exp.GTE, "lt": exp.LT, "le": exp.LTE,
}


# ------------------------------------------------------------------------------------------------ the model and the request

@dataclass(frozen=True)
class Table:
    """A table as the guards need it: the columns that make one row unique, and its date column (if any) with the unit it is stored in."""
    name: str
    grain: tuple[str, ...]
    time_column: str | None = None
    time_unit: str | None = None
    label: str = ""
    completeness: str = _COMPLETE  # "complete" or "sample" (SEMANTIC_CONTRACT fact declaration, R7)
    entity_columns: tuple[str, ...] | None = None  # explicit proof of the stable entity grain for stock-level measures
    # rows without a date of their own: (own link column, parent table, parent key, parent date column); time_column is then ROW_DATE
    date_via: tuple[str, str, str, str] | None = None
    parts: tuple[str, ...] = ()  # other tables that hold rows of this one table (kept in parts)
    keep: tuple[str, ...] = ()  # the columns the calculation reads, when the rows are read through `derived_source`
    gaps: tuple[tuple[str, str, str, str], ...] = ()  # (column made, kind, from, to): times between two dates of one row


ROW_DATE = "gm_row_date"  # the column that carries the parent row's date (Table.date_via)


def dated_source(table: Table, alias: str) -> exp.Expression:
    """The rows of `table`, each with the date of the one row it belongs to. LEFT JOIN: a row without a parent has no date."""
    column, parent, key, date = table.date_via  # type: ignore[misc]
    if not parent:  # the table's own column of months (`date` names its form): each row dated by the first day of its month
        def put(into: exp.Expression, mark: str, value: exp.Expression) -> exp.Expression:
            return exp.Replace(this=into, expression=exp.Literal.string(mark), replacement=value)  # the guard allows no "||"

        month = exp.column(column, table="gm_c")
        if date == "month_number":  # "201207"
            part = lambda start, length: exp.Substring(this=month.copy(), start=exp.Literal.number(start),  # noqa: E731
                                                       length=exp.Literal.number(length))
            day = put(put(exp.Literal.string("yyyy-mm-01"), "yyyy", part(1, 4)), "mm", part(5, 2))
        else:
            day = put(exp.Literal.string("gm-01"), "gm", month)
        rows = exp.select(exp.Column(this=exp.Star(), table=exp.to_identifier("gm_c")), exp.alias_(day, ROW_DATE))
        return rows.from_(_table_node(table.name).as_("gm_c")).subquery(alias)
    rows = exp.select(exp.Column(this=exp.Star(), table=exp.to_identifier("gm_c")),
                      exp.alias_(exp.column(date, table="gm_p"), ROW_DATE))
    rows = rows.from_(_table_node(table.name).as_("gm_c")).join(
        _table_node(parent).as_("gm_p"), on=exp.EQ(this=exp.column(column, table="gm_c"), expression=exp.column(key, table="gm_p")),
        join_type="left")
    return rows.subquery(alias)


def derived_source(table: Table, alias: str) -> exp.Expression:
    """The rows of a table kept in parts, all of them together (UNION ALL: every row once, as the parts hold it)."""
    rows: exp.Expression | None = None
    for index, name in enumerate((table.name, *table.parts)):
        own = f"gm_u{index}"
        # parts name their columns (their order may differ); a single table hands on every column, as a row rule may need it
        read = [exp.alias_(exp.column(c, table=own), c) for c in table.keep] if table.parts else [exp.Star()]
        read += [exp.alias_(exp.Anonymous(this=GAP, expressions=[exp.Literal.string(kind), exp.column(a, table=own),
                                                                exp.column(b, table=own)]), made)
                 for made, kind, a, b in table.gaps]
        read = read or [exp.alias_(exp.Literal.number(1), "gm_one")]
        one = exp.select(*read).from_(_table_node(name).as_(own))
        rows = one if rows is None else exp.union(rows, one, distinct=False)
    assert rows is not None
    return rows.subquery(alias)


ROW_COUNT = "row_count"  # the rows of the table: COUNT(*), never the count of one column (a value left empty later)
FOLDED = "folded"  # a text counted for its different values: letter case and outer spaces do not make a second one


@dataclass(frozen=True)
class Measure:
    id: str
    table: str
    column: str
    additivity: str  # always given (G-3): no measure is ever summed by default; unknown = "non_additive"
    aggregate: str | None = None  # "distinct_count" for a field whose base aggregate is a distinct count
    column_type: str | None = None  # declared source type; drives safe integer widening
    generated: bool = False  # made by the Build itself (generated_measures): its own rules decide what may be summed or averaged


@dataclass(frozen=True)
class Dimension:
    id: str
    table: str
    column: str
    column_type: str | None = None
    persons: str = ""  # describes many persons: the key that counts them ("*" = one row each); small groups are not shown


@dataclass(frozen=True)
class Link:
    """Many rows of `child_table` point to one row of `parent_table` (many-to-one). Only `accepted` links are used."""
    child_table: str
    child_column: str
    parent_table: str
    parent_column: str
    accepted: bool  # always given (G-3): a link is never confirmed by default
    parent_key_origin: str | None = None
    rel_id: str | None = None
    orphans: bool = False  # a few child rows have no parent row (tolerated): kept, shown apart, never filtered over
    # the admin accepted the link knowing rows have no partner: shown apart in a breakdown, a filter answered with their number
    noted: bool = field(default=False, compare=False)
    coverage: bool = field(default=False, compare=False)  # count the rows without a partner again with every query over this link
    private: bool = field(default=False, compare=False)  # over a hidden column: no name and no count is ever shown
    evidenced: bool = field(default=False, compare=False)  # a name, a view or a declaration of the database points here
    chance: bool = field(default=False, compare=False)  # open, and dense running numbers explain the overlap by chance
    found: bool = field(default=False, compare=False)  # live by the link search alone: the answer names it
    # count31: found AND proven by the data (no row without its partner, a key that never repeats, the names say the same,
    # one target only): no Yes is needed
    proven: bool = field(default=False, compare=False)
    more: tuple[tuple[str, str], ...] = ()  # a link over several columns together: the further (child, parent) pairs

    def pairs(self) -> tuple[tuple[str, str], ...]:
        return ((self.child_column, self.parent_column), *self.more)


@dataclass(frozen=True)
class Model:
    tables: tuple[Table, ...]
    measures: tuple[Measure, ...]
    dimensions: tuple[Dimension, ...]
    links: tuple[Link, ...]
    time_units: tuple[str, ...] = ()  # finest first
    usual_ways: tuple[tuple[str, str, str], ...] = ()  # (from table, to table, way_key) the admin chose
    # declared links over several columns. Kept apart: only the planner follows them; whatever reads `links` never sees half
    composites: tuple[Link, ...] = ()
    # SQL Server sources only: (table, column, "var" or "fixed") of every text column. There a text means its bytes (`_exact_texts`),
    # not what the column's collation calls equal. Empty for file sources: their plans are unchanged.
    text_columns: tuple[tuple[str, str, str], ...] = field(default=(), compare=False)


def model_record(model: Model) -> dict[str, Any]:
    """The model as its fingerprint reads it. `text_columns` says how a server compares, not what was modelled: left out."""
    record = dataclasses.asdict(model)
    del record["text_columns"]
    return record


@dataclass(frozen=True)
class Filter:
    dimension: str
    value: str
    raw_values: tuple[str, ...] = ()  # exact source spellings for this canonical member, read under the user's current rights
    number: bool = False  # the column holds numbers (or true/false): compared as a number, never as a text
    op: str = "="  # = != < <= > >= (a row without a value meets none of them)


class MemberListLimitExceeded(RuntimeError):
    """The principal-visible distinct member set exceeds its configured query row limit."""


_ORDER = {"<": exp.LT, "<=": exp.LTE, ">": exp.GT, ">=": exp.GTE}


def member_filter_predicate(column: exp.Expression, item: Filter) -> exp.Expression:
    """Match one canonical member through the exact raw spellings found in the source; keep the predicate indexable."""
    if item.op == "filled":
        return exp.Not(this=exp.Is(this=column.copy(), expression=exp.Null()))
    values = tuple(dict.fromkeys(item.raw_values or (item.value,)))
    literal = exp.Literal.number if item.number else exp.Literal.string
    if item.op in _ORDER:
        return _ORDER[item.op](this=column.copy(), expression=literal(values[0]))
    among = exp.In(this=column.copy(), expressions=[literal(value) for value in values])
    return exp.Not(this=among) if item.op == "!=" else among


def group_member_expression(column: exp.Expression, dimension: str,
                            group_members: Sequence[tuple[str, str, tuple[str, ...]]]) -> exp.Expression:
    """Merge empty values and known spellings before aggregation; collapse unknown spellings to a message-key label."""
    if not any(dim == dimension for dim, _, _ in group_members):
        return column.copy()
    empty = exp.Or(this=exp.Is(this=column.copy(), expression=exp.Null()),
                   expression=exp.EQ(this=exp.Trim(this=column.copy()), expression=exp.Literal.string("")))
    branches = [exp.If(this=empty, true=exp.Literal.string("MSG-SEM-23"))]
    branches.extend(exp.If(this=member_filter_predicate(column, Filter(dimension, label, spellings)),
                           true=exp.Literal.string(label))
                    for dim, label, spellings in group_members if dim == dimension and spellings)
    grouped = fa.BRANCH_NODE(ifs=branches, default=exp.Literal.string("MSG-SEM-24"))
    if column.meta.get(_TEXT):
        grouped.meta[_TEXT] = "var"  # its results are labels, never padded
    return grouped


@dataclass(frozen=True)
class Request:
    metric: str
    formula: str
    where: str | None = None
    additivity: str | None = None
    row_ratio_average: bool = False
    group_by: tuple[str, ...] = ()
    time_unit: str | None = None
    period: tuple[_dt.date, _dt.date] | None = None  # half-open [start, end)
    sum_across: tuple[str, ...] = ()  # the caller wants to add already-grouped values up across these dimensions
    sum_across_time: bool = False  # ... or across time
    filters: tuple[Filter, ...] = ()
    group_members: tuple[tuple[str, str, tuple[str, ...]], ...] = ()  # dimension, canonical label, exact source spellings
    join_tables: tuple[str, ...] = ()  # tables a view or the planner joined without needing a column from them
    require_column_types: bool = False  # the answer path: an undeclared type is as unknown as an unrecognised one
    parameters: tuple[tuple[str, int | float], ...] = ()  # declared pack parameters with validated numbers
    row_filters: tuple[tuple[str, exp.Expression], ...] = ()  # (table, ACL row predicate over that table's columns)


@dataclass(frozen=True)
class Check:
    """A column of the final result that must be there and be read before a number is released."""
    column: str
    kind: str  # CHECK_DUPLICATE, CHECK_UNMATCHED or CHECK_EMPTY
    link: Link
    refuse: bool = True  # CHECK_UNMATCHED only: rows without a partner refuse; else they are noted with their number


@dataclass(frozen=True)
class Decision:
    allowed: bool
    message_id: str | None = None
    message: str = ""
    reason: str | None = None
    plan: exp.Select | None = None
    columns: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    side_ids: tuple[str, ...] = ()
    details: tuple[tuple[str, str], ...] = ()  # message fields or admin record: names and types, never values
    checks: tuple[Check, ...] = ()

    def sql(self, dialect: str) -> str:
        if self.plan is None:
            raise ValueError(self.reason or "refused")
        if str(dialect).lower() in _TSQL_NAMES:
            return _for_tsql(_gaps(self.plan, tsql=True)).sql(dialect=dialect)
        if str(dialect).lower() == "sqlite":
            return _count_by_value_index(_gaps(self.plan, tsql=False)).sql(dialect=dialect)
        return self.plan.sql(dialect=dialect)


GAP = "GM_GAP"  # the time from one date of a row to another, written per database when the query is sent
GAP_SECONDS = {"second": 1, "minute": 60, "hour": 3600}  # elapsed time; "day" counts calendar days


def _gaps(plan: exp.Expression, *, tsql: bool) -> exp.Expression:
    """GM_GAP(kind, from, to) as the database calculates it. Empty when one of the two is empty; negative when `to` is first."""
    def seconds(start: exp.Expression, end: exp.Expression) -> exp.Expression:
        if tsql:
            return exp.Anonymous(this="DATEDIFF", expressions=[exp.var("second"), start, end])

        def at(value: exp.Expression) -> exp.Expression:  # whole seconds: a float difference of days is never cut off
            day = exp.Anonymous(this="julianday", expressions=[value])
            return exp.cast(exp.Paren(this=exp.Add(this=exp.Mul(this=day, expression=exp.Literal.number(86400)),
                                                   expression=exp.Literal.number("0.5"))), "BIGINT")

        return exp.Paren(this=exp.Sub(this=at(end), expression=at(start)))

    def convert(node: exp.Expression) -> exp.Expression:
        if not (isinstance(node, exp.Anonymous) and str(node.this) == GAP):
            return node
        kind, start, end = node.expressions[0].this, node.expressions[1].copy(), node.expressions[2].copy()
        if kind != "day":
            found = seconds(start, end)
            size = GAP_SECONDS[kind]
            return found if size == 1 else exp.Paren(this=exp.Div(this=found, expression=exp.Literal.number(f"{size}.0")))
        if tsql:
            return exp.Anonymous(this="DATEDIFF", expressions=[exp.var("day"), start, end])

        def day(value: exp.Expression) -> exp.Expression:
            return exp.Anonymous(this="julianday", expressions=[exp.Anonymous(this="date", expressions=[value])])

        return exp.cast(exp.Paren(this=exp.Sub(this=day(end), expression=day(start))), "BIGINT")

    if not any(str(node.this) == GAP for node in plan.find_all(exp.Anonymous)):
        return plan
    return plan.copy().transform(convert)


def _count_by_value_index(plan: exp.Expression) -> exp.Expression:
    """"How many different" over a long range of days. SQLite would search by the day and then sort every value, many times
    slower than walking the index that holds the values in order. There the day columns are written so that no index of
    theirs is taken (COALESCE(day, NULL)) in the SQL sent; a short range keeps its day index. The plan is not changed."""
    if not any(isinstance(node.this, exp.Distinct) for node in plan.find_all(exp.Count)):
        return plan

    def day_tests(tree: exp.Expression):
        for test in list(tree.find_all(exp.GT, exp.GTE, exp.LT, exp.LTE)):
            column, value = test.this, test.expression
            if isinstance(column, exp.Column) and isinstance(value, exp.Literal) and value.meta.get(_DAY_LITERAL):
                yield test, column, _dt.date.fromisoformat(value.this)

    bounds: dict[str, list[_dt.date]] = {}
    for _test, column, day in day_tests(plan):
        bounds.setdefault(column.sql(), []).append(day)
    most = int(get_engine_setting("topic_table", "distinct_by_value_days"))
    long = {name for name, days in bounds.items() if len(days) < 2 or (max(days) - min(days)).days > most}
    if not long:
        return plan
    out = plan.copy()
    for test, column, _day_value in day_tests(out):
        if column.sql() in long:
            test.set("this", exp.Coalesce(this=column.copy(), expressions=[exp.Null()]))
    return out


def _link_text(link: Link) -> str:
    """A link as written into refusal details (they reach the audit): a hidden column is never named."""
    if link.private:
        return f"{link.child_table} -> {link.parent_table}"
    return f"{link.child_table}.{link.child_column} -> {link.parent_table}.{link.parent_column}"


def way_key(path: Sequence[Link]) -> str:
    """One stretch of links as a digest: it is stored with the admin's choice, and a hidden column name is never written there."""
    text = "|".join(f"{k.child_table}.{k.child_column}>{k.parent_table}.{k.parent_column}" for k in path)
    return km.sha256_hex(text)


def _stretch(path: Sequence[Link], source: str, target: str) -> str:
    """The key of the part of `path` from table `source` to table `target`; "" when the path does not pass both in this order."""
    starts = next((i for i, link in enumerate(path) if link.child_table == source), None)
    if starts is None:
        return ""
    ends = next((i for i, link in enumerate(path) if i >= starts and link.parent_table == target), None)
    return "" if ends is None else way_key(path[starts:ends + 1])


def usual_way_questions(model: "Model") -> tuple[tuple[str, str, tuple[tuple[Link, ...], ...]], ...]:
    """(from table, to table, the certain ways) wherever two ways share no table in between: the places where the admin can say
    which one is meant. Every longer way through such a place follows the same choice."""
    world = _World(model)
    out = []
    tables = sorted({link.child_table for link in model.links if link.accepted})
    goals = sorted({link.parent_table for link in model.links if link.accepted})
    for start in tables:
        for goal in goals:
            if start == goal:
                continue
            paths, _complete = world._up_paths(start, goal, every=True)  # noqa: SLF001
            between = [{link.parent_table for link in path[:-1]} for path in paths]
            if any(not between[i] & between[j] for i in range(len(paths)) for j in range(i + 1, len(paths))):
                out.append((start, goal, tuple(tuple(path) for path in paths)))
    return tuple(out)


def recommended_ways(model: "Model") -> tuple[tuple[str, str], ...]:
    """(subject, way key) wherever one way of declared or confirmed links is strictly the shortest: "accept all recommended"
    stores it as the usual way, so that no guess and no longer way competes with it. A link found by values is never part of it."""
    world = _World(model)
    links = [link for link in model.links if link.accepted]
    chosen = {(source, target) for source, target, _ in model.usual_ways}
    out = []
    for start in sorted({link.child_table for link in links}):
        for goal in sorted({link.parent_table for link in links}):
            if start == goal or (start, goal) in chosen:
                continue
            paths, complete = world._up_paths(start, goal, every=True)  # noqa: SLF001
            certain = sorted((path for path in paths if not any(link.found for link in path)), key=len)
            if not complete or not certain or (len(certain) > 1 and len(certain[0]) == len(certain[1])):
                continue
            out.append((f"{start}>{goal}", way_key(certain[0])))
    return tuple(out)


def _without_partner_note(link: Link) -> str:
    return _link_note(REASON_WITHOUT_PARTNER, link)


def _link_note(reason: str, link: Link) -> str:
    return f"{reason}:{link.child_table}.{link.child_column}->{link.parent_table}"


def check_result(decision: Decision, rows: Sequence[Any]) -> tuple[Check | None, tuple[str, ...]]:
    """(the check that forbids releasing these rows, the notes to show). A check column that is missing or empty forbids it too."""
    notes = list(decision.notes)
    for check in decision.checks:
        values = [row[check.column] if check.column in row.keys() else None for row in rows]
        if any(value is None for value in values):
            return check, tuple(notes)
        found = max((int(value) for value in values), default=0)
        if not found:
            continue
        if check.kind == CHECK_EMPTY:  # not a fault: rows that name no parent at all, said as a number of their own
            notes.append(f"{_link_note(REASON_WITHOUT_VALUE, check.link)}:{found}")
            continue
        if check.kind in (CHECK_DUPLICATE, CHECK_SPELLING) or check.refuse or check.link.private:
            return check, tuple(notes)
        plain = _without_partner_note(check.link)
        notes = [note for note in notes if note != plain] + [f"{plain}:{found}"]
    return None, tuple(notes)


class _Refusal(Exception):
    def __init__(self, decision: Decision) -> None:
        super().__init__(decision.reason)
        self.decision = decision


def _load_reserved(path: Path) -> frozenset[str]:
    """The reserved words from the data file. The file ends with a line `# end: <number of words>`; a missing, unreadable, empty,
    damaged or cut-short file (no end line, or a different count) refuses, so the quoting is never silently reduced."""
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    entries = [line for line in lines if not line.startswith("#")]
    words = frozenset(line.upper() for line in entries)
    marker = lines[-1].partition(_END_MARK)[2].strip() if lines and lines[-1].startswith(_END_MARK) else ""
    if not marker.isdigit() or int(marker) != len(entries) or len(words) != len(entries):
        raise ValueError(path)
    if not words or any(not word.replace("_", "").isalpha() for word in words):
        raise ValueError(path)
    return words


_RESERVED = _load_reserved(_RESERVED_FILE)


def _table_parts(name: str) -> tuple[str, ...] | None:
    """A physical table name is data, never SQL: `table` or `schema.table`, split at the dot, each part kept exactly (spaces, case,
    quotes). None when the spelling cannot be read exactly: an empty part, more than two parts, a control character, or a part
    that is itself spelled as a quoted name (`[x]`, `"x"`, backticks), which could mean two things."""
    parts = tuple(name.split("."))
    if len(parts) > 2 or any(not part or any(_unicodedata.category(ch) == "Cc" for ch in part) for part in parts):
        return None
    if any((part[0], part[-1]) in _QUOTE_PAIRS for part in parts):
        return None
    return parts


def _table_node(name: str) -> exp.Table:
    """The FROM / JOIN item of a validated table name, built from identifiers (never parsed); an unsafe part is quoted."""
    parts = _table_parts(name)
    if parts is None:
        raise ValueError(name)  # unreachable: plan_metric refuses such a table before any plan is built
    node = exp.Table(this=exp.to_identifier(parts[-1]))
    if len(parts) == 2:
        node.set("db", exp.to_identifier(parts[0]))
    return node


def _text_kind(node: exp.Expression) -> str | None:
    """"var" or "fixed" when `node` is the text of a marked column (possibly wrapped), else None."""
    kind = node.meta.get(_TEXT)
    if kind is None and isinstance(node, (exp.Paren, exp.Lower, exp.Upper, exp.Trim)):
        return _text_kind(node.this)
    return kind


def _is_text_literal(node: exp.Expression) -> bool:
    return isinstance(node, exp.Literal) and node.is_string and not node.meta.get(_DAY_LITERAL)


def _bytes_of(node: exp.Expression, fixed: bool) -> exp.Expression:
    """The text as its bytes: letter case, accents and trailing spaces all count. `fixed`: the padding of a char(n) column does not."""
    if _is_text_literal(node):
        node = exp.National(this=str(node.this).rstrip(" ") if fixed else str(node.this))
    else:
        node = node.copy()
        if fixed:
            node = exp.Trim(this=node, position="TRAILING")
    unicode_text = exp.Cast(this=node, to=exp.DataType.build("NVARCHAR(MAX)", dialect="tsql"))
    return exp.Cast(this=unicode_text, to=exp.DataType.build("VARBINARY(MAX)", dialect="tsql"))


def _exact_texts(plan: exp.Expression) -> exp.Expression:
    """SQL Server compares, groups and counts a text by the column's collation (cafe = café on many databases) and ignores trailing
    spaces in every collation; the member lists the user chooses from do not. Every comparison, group, distinct count and union of a
    marked text column therefore goes by its bytes. The collation comparison is kept beside it where it can only narrow (= and IN),
    so an index still serves."""
    for node in reversed(list(plan.find_all(exp.EQ, exp.NEQ, exp.In))):
        if isinstance(node, exp.In):
            left, others = node.this, list(node.expressions)
            if not others or not all(_is_text_literal(other) for other in others):
                continue
        else:
            left, others = node.this, [node.expression]
            if _text_kind(left) is None:
                left, others = others[0], [left]
            if not (_is_text_literal(others[0]) or _text_kind(others[0])):
                continue
        kind = _text_kind(left)
        if kind is None:
            continue
        fixed = "fixed" in (kind, *(_text_kind(other) for other in others))
        wanted = [_bytes_of(other, fixed) for other in others]
        if isinstance(node, exp.In):
            exact: exp.Expression = exp.In(this=_bytes_of(left, fixed), expressions=wanted)
        else:
            exact = type(node)(this=_bytes_of(left, fixed), expression=wanted[0])
        if not isinstance(node, exp.NEQ):
            exact = exp.Paren(this=exp.And(this=node.copy(), expression=exact))
        node.replace(exact)
    for count in list(plan.find_all(exp.Count)):
        distinct = count.this
        if isinstance(distinct, exp.Distinct) and len(distinct.expressions) == 1:
            kind = _text_kind(distinct.expressions[0])
            if kind:
                distinct.set("expressions", [_bytes_of(distinct.expressions[0], kind == "fixed")])
    for select in list(plan.find_all(exp.Select)):
        group = select.args.get("group")
        if group is not None:
            extra = [_bytes_of(item, kind == "fixed") for item in group.expressions if (kind := _text_kind(item))]
            group.set("expressions", [*group.expressions, *extra])
    place = 0
    for union in list(plan.find_all(exp.Union)):
        for select in (union.this, union.expression):
            if not isinstance(select, exp.Select):
                continue
            extra = []
            for item in select.expressions:
                value = item.this if isinstance(item, exp.Alias) else item
                if kind := _text_kind(value):
                    extra.append(exp.alias_(_bytes_of(value, kind == "fixed"), f"gm_bytes_{(place := place + 1)}"))
            select.set("expressions", [*select.expressions, *extra])
    return plan


def text_outputs(plan: exp.Expression) -> dict[str, str]:
    """Output name -> "var" / "fixed" for the columns of `plan` that hand on a marked text."""
    found = {}
    for item in getattr(plan, "selects", ()):
        kind = _text_kind(item.this if isinstance(item, exp.Alias) else item)
        if kind:
            found[item.alias_or_name] = kind
    return found


def marked_text(expression: exp.Expression, kind: str | None) -> exp.Expression:
    if kind:
        expression.meta[_TEXT] = kind
    return expression


def _for_tsql(plan: exp.Expression) -> exp.Expression:
    """The plan as SQL Server must read it. A plain string literal goes through the database's code page, so a literal with any
    character outside ASCII (`'北'`) can silently become `'?'` and match other rows: it is sent as a Unicode literal (`N'北'`, quotes
    escaped as before). ASCII text is the same in every SQL Server code page and stays a plain literal (it keeps the column's own type).
    A period boundary is `CAST('YYYY-MM-DD' AS date)`: a bare 'YYYY-MM-DD' compared with a datetime column is read with the session's
    DATEFORMAT (day and month swap under `dmy`), a `date` never is. SQLite output is not touched."""
    def convert(node: exp.Expression) -> exp.Expression:
        if isinstance(node, exp.Literal) and node.is_string:
            if node.meta.get(_DAY_LITERAL):
                return exp.Cast(this=node, to=exp.DataType.build("DATE"))
            if not str(node.this).isascii():
                return exp.National(this=node.this)
        return node

    return _exact_texts(plan.copy()).transform(convert)


def _quote_reserved(plan: exp.Expression) -> exp.Expression:
    """Quote every identifier spelled like a reserved word (`order`, `group`, ...): unquoted it is a syntax error. Other identifiers
    that need quoting (spaces, odd characters) are already quoted when they are built."""
    for identifier in plan.find_all(exp.Identifier):
        if not identifier.args.get("quoted") and str(identifier.this).upper() in _RESERVED:
            identifier.set("quoted", True)
    return plan


def _day(value: _dt.date) -> exp.Literal:
    literal = exp.Literal.string(value.isoformat())
    literal.meta[_DAY_LITERAL] = True
    return literal


def _refuse(reason: str, message_id: str, **fields: Any) -> _Refusal:
    return _Refusal(Decision(allowed=False, message_id=message_id, message=get_message(message_id, **fields), reason=reason))


# ------------------------------------------------------------------------------------------------ lookups and paths

class _Names:
    """The one alias allocator of a plan. Every name a generated query projects (and every generated table alias) comes from here:
    it never repeats (case-insensitively, SQL Server is case-insensitive by default) and never equals a physical column or table
    name or dimension id of the model, so a generated name can not shadow a real column, output label, or another generated one."""

    def __init__(self, model: Model) -> None:
        taken: set[str] = set()
        for table in model.tables:
            taken.add(table.name)
            taken.update(table.grain)
            if table.time_column:
                taken.add(table.time_column)
        taken.update(m.column for m in model.measures)
        taken.update(d.id for d in model.dimensions)
        taken.update(d.column for d in model.dimensions)
        for link in model.links:
            taken.update((link.child_column, link.parent_column))
        self._taken = {name.casefold() for name in taken}
        self._next: dict[str, int] = {}

    def take(self, base: str) -> str:
        """`base` itself when it is free, else `base_1`, `base_2` ..."""
        name, number = base, 0
        while name.casefold() in self._taken:
            number += 1
            name = f"{base}_{number}"
        self._taken.add(name.casefold())
        return name

    def indexed(self, prefix: str, first: int = 0) -> str:
        """`prefix` + the next free number (counting from `first`)."""
        number = self._next.get(prefix, first)
        while f"{prefix}{number}".casefold() in self._taken:
            number += 1
        self._next[prefix] = number + 1
        name = f"{prefix}{number}"
        self._taken.add(name.casefold())
        return name


def _base_type(declared: str) -> str:
    return declared.split("(", 1)[0].strip().lower()


def is_integer_type(declared: str | None) -> bool:
    return declared is not None and _base_type(declared) in _INTEGER_TYPES


def is_numeric_type(declared: str | None) -> bool:
    return declared is not None and _base_type(declared) in _NUMERIC_TYPES


class _World:
    def __init__(self, model: Model) -> None:
        self.model = model
        self.widen = frozenset(m.id for m in model.measures if is_integer_type(m.column_type))
        self.names = _Names(model)
        self._aliases: dict[str, str] = {}
        self.tables = {t.name: t for t in model.tables}
        self.measures = {m.id: m for m in model.measures}
        self.dimensions = {d.id: d for d in model.dimensions}
        self.texts = {(table, column): kind for table, column, kind in model.text_columns}
        self.up: dict[str, list[Link]] = {}
        self.down: dict[str, list[Link]] = {}
        self.step_limit = int(get_engine_setting("answer_model", "route_step_limit"))
        self.joined: dict[Link, None] = {}  # every link any part of the plan joins over
        # the admin's usual way where two certain ways exist: (from table, to table, key of that stretch); unknown keys count for nothing
        self.usual = tuple(model.usual_ways)
        self.usual_taken: list[tuple[str, str, list[Link]]] = []
        # one column of a declared link over several is no way of its own while nobody has confirmed it as one
        halves = {(k.child_table, child, k.parent_table, parent) for k in model.composites for child, parent in k.pairs()}
        singles = [k for k in model.links
                   if k.accepted or (k.child_table, k.child_column, k.parent_table, k.parent_column) not in halves]
        for link in dict.fromkeys((*singles, *model.composites)):  # the same link listed twice is one way, not two
            self.up.setdefault(link.child_table, []).append(link)
            self.down.setdefault(link.parent_table, []).append(link)

    def alias_of(self, table: str) -> str:
        """The name every column reference and derived table uses for a physical table: its own name, except a schema-qualified
        table (`dbo.sales`), which gets a generated alias because `dbo.sales` as one quoted qualifier binds to nothing."""
        if table not in self._aliases:
            self._aliases[table] = self.names.take(_SOURCE_PREFIX) if len(_table_parts(table) or ()) > 1 else table
        return self._aliases[table]

    def source(self, table: str) -> exp.Table:
        """The FROM / JOIN item of a physical table (a fresh node each call), aliased when `alias_of` differs from its name."""
        node = _table_node(table)
        alias = self.alias_of(table)
        dated = self.tables.get(table)
        if dated is not None and dated.date_via:
            return dated_source(dated, alias)  # type: ignore[return-value]
        if dated is not None and (dated.parts or dated.keep or dated.gaps):
            return derived_source(dated, alias)  # type: ignore[return-value]
        return node if alias == table else node.as_(alias)

    def as_text(self, expression: exp.Expression, table: str, column: str) -> exp.Expression:
        """Marks a reference to a text column of a SQL Server source (`_exact_texts`)."""
        kind = self.texts.get((table, column))
        if kind:
            expression.meta[_TEXT] = kind
        return expression

    def column_home(self, name: str) -> tuple[str, str]:
        if name in self.measures:
            return self.measures[name].table, self.measures[name].column
        return self.dimensions[name].table, self.dimensions[name].column

    def _walk(self, start: str, goal: str, edges: dict[str, list[Link]], *, accepted_only: bool, forward: bool) -> list[Link] | None:
        pending: deque[tuple[str, list[Link]]] = deque([(start, [])])
        seen = {start}
        while pending:
            here, path = pending.popleft()
            if here == goal:
                return path
            for link in edges.get(here, ()):
                if accepted_only and not link.accepted:
                    continue
                nxt = link.parent_table if forward else link.child_table
                if nxt not in seen:
                    seen.add(nxt)
                    pending.append((nxt, [*path, link]))
        return None

    def _up_paths(self, start: str, goal: str, *, every: bool = False) -> tuple[list[list[Link]], bool]:
        """Accepted up-paths from `start` to `goal` (no table twice), stopping at the second: (paths, searched to the end). The search
        takes at most `answer_model.route_step_limit` steps; a search cut short proves nothing."""
        found: list[list[Link]] = []
        budget = [self.step_limit]

        def walk(here: str, path: list[Link], seen: frozenset[str]) -> None:
            for link in self.up.get(here, ()):
                if (len(found) > 1 and not every) or budget[0] <= 0:
                    return
                if not link.accepted or link.parent_table in seen:
                    continue
                budget[0] -= 1
                if link.parent_table == goal:
                    found.append([*path, link])
                else:
                    walk(link.parent_table, [*path, link], seen | {link.parent_table})

        walk(start, [], frozenset({start}))
        return found, budget[0] > 0 or (len(found) > 1 and not every)

    def _by_usual_way(self, paths: list[list[Link]]) -> list[list[Link]]:
        """The one path that follows every usual way the admin chose; anything else leaves all paths (the question stays open)."""
        kept = paths
        for source, target, key in self.usual:
            kept = [path for path in kept if (_stretch(path, source, target) or key) == key]
        return kept if len(kept) == 1 else paths

    def _unconfirmed_up_paths(self, start: str, goal: str, *, chance_ignored: bool) -> tuple[list[list[Link]], bool]:
        """Find bounded upward alternatives containing at least one link the admin has not confirmed. `chance_ignored`: every step
        of the live way has name, view or declared evidence, so an open step that chance explains is not an alternative."""
        found: list[list[Link]] = []
        budget = [self.step_limit]

        def walk(here: str, path: list[Link], seen: frozenset[str], unconfirmed: bool) -> None:
            for link in self.up.get(here, ()):
                if len(found) > 1 or budget[0] <= 0:
                    return
                if link.parent_table in seen or (chance_ignored and link.chance and not link.accepted):
                    continue
                budget[0] -= 1
                candidate = [*path, link]
                has_unconfirmed = unconfirmed or not link.accepted
                if link.parent_table == goal:
                    if has_unconfirmed:
                        found.append(candidate)
                else:
                    walk(link.parent_table, candidate, seen | {link.parent_table}, has_unconfirmed)

        walk(start, [], frozenset({start}), False)
        return found, budget[0] > 0 or len(found) > 1

    def bridge(self, table: str, goal: str) -> tuple[Link, Link] | None:
        """Many-to-many: the ONE linking table whose rows name a row of `table` and a row of `goal`, as (its link to
        `table`, its link to `goal`). None: none, or several could be meant. A row of `table` is only asked whether it HAS
        such a row, or is paired with each different value once: the linking rows never multiply it."""
        links = [k for k in self.model.links if k.accepted and not k.private and not k.orphans]
        found = []
        for name in dict.fromkeys(k.child_table for k in links if k.child_table not in (table, goal)):
            ours = [k for k in links if k.child_table == name and k.parent_table == table]
            theirs = [k for k in links if k.child_table == name and k.parent_table == goal]
            if len(ours) == 1 and len(theirs) == 1:
                found.append((ours[0], theirs[0]))
        return found[0] if len(found) == 1 and table != goal else None

    def route(self, start: str, goal: str) -> tuple[str, list[Link]]:
        """How a column of `goal` is reached from rows of `start`: same, up (safe, exactly one accepted way), ambiguous (two accepted
        ways, or a search cut short: the admin must choose; M1 rule 8, never "the shortest"), down (multiplies rows), unconfirmed or
        none. For "ambiguous" the list holds the first link of each way found."""
        if start == goal:
            return "same", []
        # no upward way at all, confirmed or not: nothing to search, so a search limit can not turn this into a waiting link
        if self._walk(start, goal, self.up, accepted_only=False, forward=True) is None:
            downward = self._walk(start, goal, self.down, accepted_only=False, forward=False)
            return ("down" if downward is not None else "none"), []
        paths, complete = self._up_paths(start, goal, every=bool(self.usual))
        if self.usual and complete and len(paths) > 1:
            paths = self._by_usual_way(paths)
            if len(paths) == 1:
                self.usual_taken.append((start, goal, paths[0]))
        if len(paths) == 1 and complete and (start, goal, way_key(paths[0])) in self.usual:
            return "up", paths[0]  # this very way is the chosen one: a way nobody confirmed is no rival to it
        # the confirmed way of this request: upward, or (no upward one) the downward way the fan-out refusal names
        down = None if paths else self._walk(start, goal, self.down, accepted_only=True, forward=False)
        live = paths or ([down] if down else [])
        unconfirmed, unconfirmed_complete = self._unconfirmed_up_paths(
            start, goal, chance_ignored=bool(live) and all(link.evidenced for path in live for link in path)
        )
        if down and not unconfirmed and unconfirmed_complete:
            return "down", []
        if len(paths) > 1:
            return "ambiguous", list(dict.fromkeys([*(path[0] for path in paths), *(path[0] for path in unconfirmed)]))
        if paths and unconfirmed:
            first_links = [paths[0][0], *(path[0] for path in unconfirmed)]
            return "unconfirmed", list(dict.fromkeys(first_links))
        if paths and not unconfirmed_complete:
            return "unconfirmed", [paths[0][0]]
        if len(paths) == 1 and complete:
            return "up", paths[0]
        if paths:
            return "ambiguous", [path[0] for path in paths]
        if unconfirmed:
            return "unconfirmed", list(dict.fromkeys(path[0] for path in unconfirmed))
        if not unconfirmed_complete:
            return "unconfirmed", []
        if self._walk(start, goal, self.up, accepted_only=False, forward=True) is not None:
            return "unconfirmed", []
        if self._walk(start, goal, self.down, accepted_only=False, forward=False) is not None:
            return "down", []
        return "none", []


# ------------------------------------------------------------------------------------------------ AST helpers

def _walk_nodes(node: Any) -> Iterable[dict[str, Any]]:
    if isinstance(node, dict):
        if "t" in node:
            yield node
        for value in node.values():
            yield from _walk_nodes(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk_nodes(value)


def _names(node: Any) -> list[str]:
    return [n["n"] for n in _walk_nodes(node) if n.get("t") == "col"]


def _is_aggregate(node: Any) -> bool:
    return isinstance(node, dict) and node.get("t") == "fn" and node.get("n") in _AGGREGATES


def _has_aggregate(node: Any) -> bool:
    return any(_is_aggregate(n) for n in _walk_nodes(node))


def _has_division(node: Any) -> bool:
    return any(n.get("t") == "div" for n in _walk_nodes(node))


def _bare_ratio_misplaced(node: Any, top_level: bool = True) -> bool:
    """True when a division with no aggregate in either operand sits below anything but + - * / and negation (a CASE branch or
    condition, a comparison, and / or / not / in, ABS, COALESCE, NULLIF, CAST ...). Such a division can not be turned into a ratio
    of totals, and summing it row by row gives the wrong answer. Aggregates are opaque here (SUM / MIN / MAX of a ratio and the
    average of ratios have their own rules)."""
    if isinstance(node, list):
        return any(_bare_ratio_misplaced(item, top_level) for item in node)
    if not isinstance(node, dict) or _is_aggregate(node):
        return False
    tag = node.get("t")
    if tag == "div" and not top_level and not any(_has_aggregate(operand) for operand in node.get("a", [])):
        return True
    below = top_level and tag in _TOP_LEVEL_TAGS
    return any(_bare_ratio_misplaced(value, below) for key, value in node.items() if key != "t")


def _grouped_dimensions(world: _World, group_by: Sequence[str]) -> dict[tuple[str, str], str]:
    """The dimensions of the request's group-by, keyed by the physical column they read (the first id wins for a shared column)."""
    grouped: dict[tuple[str, str], str] = {}
    for name in group_by:
        if name in world.dimensions:
            grouped.setdefault(world.column_home(name), name)
    return grouped


def _ground(node: Any, world: _World, metric: str, grouped: dict[tuple[str, str], str]) -> Any:
    """A column read outside every aggregate has one value only if it is a group column. Every such read in `node` must therefore be
    a dimension that the request groups by (the same physical column counts: it is renamed to the grouped dimension's id); a measure,
    or a dimension that is not grouped, would be neither aggregated nor grouped (SQL Server rejects it, SQLite reads an arbitrary row),
    so the whole metric is refused."""
    if isinstance(node, list):
        return [_ground(item, world, metric, grouped) for item in node]
    if not isinstance(node, dict) or _is_aggregate(node):
        return node
    if node.get("t") == "col":
        name = node["n"]
        mapped = None if name in world.measures else grouped.get(world.column_home(name))
        if mapped is None:
            raise _refuse(REASON_CANNOT, MSG_CANNOT_PLAN, metric=metric, why=get_message(MSG_WHY_MIXED))
        return node if mapped == name else {**node, "n": mapped}
    return {key: value if key == "t" else _ground(value, world, metric, grouped) for key, value in node.items()}


def _lift(node: Any, world: _World, metric: str, group_by: Sequence[str] = ()) -> Any:
    """Every measure must sit inside an aggregate. A row-level piece is summed (or counted distinct for a distinct-count field);
    a division is never lifted as a whole: each side is aggregated, so a ratio is always sum over sum. A division that is not
    directly under + - * / and negation can not be lifted that way, so it is refused here, never wrapped (the plan checks it first;
    this is the second line of defence)."""
    if not isinstance(node, dict) or node.get("t") in {"num", "str"}:
        return node
    if _is_aggregate(node):
        return node
    if not _has_aggregate(node):
        if node.get("t") == "col":
            measure = world.measures.get(node["n"])
            if measure is not None and measure.aggregate == _DISTINCT_COUNT:
                return {"t": "fn", "n": "COUNT", "d": True, "a": [node]}
            return {"t": "fn", "n": "SUM", "a": [node]}
        if not _has_division(node):
            return {"t": "fn", "n": "SUM", "a": [node]}
        if node.get("t") not in _TOP_LEVEL_TAGS:
            raise _refuse(REASON_ROW_RATIO_TOTAL, MSG_ROW_RATIO_TOTAL, metric=metric)
    if "w" in node:
        # a CASE that also holds an aggregate stays as it is, so whatever it reads outside the aggregates must be a group column
        return _ground(node, world, metric, _grouped_dimensions(world, group_by))
    lifted = dict(node)
    lifted["a"] = [_lift(child, world, metric, group_by) for child in node.get("a", [])]
    return lifted


# ------------------------------------------------------------------------------------------------ SQL building

class _Scope:
    """Column references of one block: the block's own table, plus parent tables joined (many-to-one) on demand."""

    def __init__(self, world: _World, table: str, metric: str, *, aliased: dict[str, str] | None = None) -> None:
        self.world, self.table, self.metric = world, table, metric
        self.joins: dict[str, Link] = {}
        self.members: dict[str, tuple[Link, Link, dict[str, None]]] = {}  # grouped over a linking table: its columns
        self.has: dict[str, tuple[Link, Link]] = {}  # filtered over a linking table
        self.aliased = aliased  # semi-additive outer query: dimension id -> projected alias

    def ref(self, name: str, *, purpose: str = "filter") -> exp.Expression:
        found = self._ref(name, purpose=purpose)
        return found if isinstance(found, exp.Star) else self.world.as_text(found, *self.world.column_home(name))

    def _ref(self, name: str, *, purpose: str) -> exp.Expression:
        table, column = self.world.column_home(name)
        if table == self.table and any(m.id == name and m.aggregate == ROW_COUNT for m in self.world.model.measures):
            return exp.Star()
        if any(m.id == name and m.aggregate == FOLDED for m in self.world.model.measures):
            return exp.Lower(this=exp.Trim(this=exp.column(column, table=self.world.alias_of(table))))
        if self.aliased is not None and name in self.aliased:
            return exp.column(self.aliased[name], table=self.world.alias_of(self.table))
        if table == self.table:
            return exp.column(column, table=self.world.alias_of(table))
        how, path = self.world.route(self.table, table)
        if how in ("down", "none") and self.aliased is None and (pair := self.world.bridge(self.table, table)) is not None:
            if purpose == "group":
                self.members.setdefault(table, (*pair, {}))[2][column] = None
            else:
                self.has[table] = pair
            return exp.column(column, table=self.world.alias_of(table))
        if how == "up":
            if purpose != "group" and any(link.orphans for link in path):
                raise self._without_partner(name, table, path)
            for link in path:
                self.joins.setdefault(link.parent_table, link)
            return exp.column(column, table=self.world.alias_of(table))
        if how == "ambiguous":  # admin record: table and column names only, never a value
            ways = "; ".join(_link_text(k) for k in path)
            text = get_message(MSG_PATH_AMBIGUOUS, metric=self.metric, other=name, table_a=self.table, table_b=table)
            raise _Refusal(Decision(False, MSG_PATH_AMBIGUOUS, text, REASON_AMBIGUOUS,
                                    details=(("table_a", self.table), ("table_b", table), ("first_links", ways))))
        if how == "unconfirmed":
            candidates = "; ".join(_link_text(link) for link in path)
            text = get_message(MSG_LINK_UNCONFIRMED, metric=self.metric, other=name, table_a=self.table, table_b=table)
            raise _Refusal(Decision(
                False, MSG_LINK_UNCONFIRMED, text, REASON_LINK,
                details=(("table_a", self.table), ("table_b", table),
                         ("candidate_links", candidates), ("missing_link", candidates)),
            ))
        label = self.world.tables[self.table].label or ", ".join(self.world.tables[self.table].grain)
        if how == "down":
            if purpose == "group":
                raise _refuse(REASON_FINER, MSG_FINER_GRAIN, metric=self.metric, source_grain=label, requested_grain=name)
            raise _refuse(REASON_FAN_OUT, MSG_FAN_OUT, metric=self.metric, source_grain=label, other=table)
        if how == "none":
            raise _refuse(REASON_NO_LINK, MSG_NO_LINK, metric=self.metric, other=name, table_a=self.table, table_b=table)
        raise _refuse(REASON_LINK, MSG_LINK_UNCONFIRMED, metric=self.metric, other=name, table_a=self.table, table_b=table)

    def _without_partner(self, name: str, table: str, path: list[Link]) -> "_Refusal":
        """A filter or calculation over a link with tolerated orphan rows cannot keep those rows: refused."""
        missing = "; ".join(_link_text(k) for k in path if k.orphans)
        text = get_message(MSG_LINK_UNCONFIRMED, metric=self.metric, other=name, table_a=self.table, table_b=table)
        return _Refusal(Decision(False, MSG_LINK_UNCONFIRMED, text, REASON_WITHOUT_PARTNER,
                                 details=(("table_a", self.table), ("table_b", table), ("links", missing))))

    def without_partner(self, select: exp.Select) -> tuple[exp.Select, list[exp.Expression]]:
        """For a breakdown: one marker per joined link with orphans (the group of the rows without a partner) and their count."""
        markers: list[exp.Expression] = []
        for index, link in enumerate(link for link in self.joins.values() if link.orphans or link.noted):
            child = exp.column(link.child_column, table=self.world.alias_of(link.child_table))
            parent = exp.column(link.parent_column, table=self.world.alias_of(link.parent_table))
            marker = exp.If(
                this=exp.and_(exp.Not(this=exp.Is(this=child, expression=exp.Null())), exp.Is(this=parent, expression=exp.Null())),
                true=exp.Literal.number(1), false=exp.Literal.number(0),
            )
            markers.append(marker)
            select = select.select(exp.Sum(this=marker.copy()).as_(f"{WITHOUT_PARTNER_PREFIX}{index}"))
        return select, markers

    def attach(self, select: exp.Select) -> exp.Select:
        world = self.world
        for parent, link in self.joins.items():
            on = exp.EQ(
                this=exp.column(link.parent_column, table=world.alias_of(parent)),
                expression=exp.column(link.child_column, table=world.alias_of(link.child_table)),
            )
            for child_column, parent_column in link.more:
                on = exp.and_(on, exp.EQ(this=exp.column(parent_column, table=world.alias_of(parent)),
                                         expression=exp.column(child_column, table=world.alias_of(link.child_table))))
            select = select.join(world.source(parent), on=on, join_type="left")
        world.joined.update(dict.fromkeys(self.joins.values()))
        for goal, (ours, theirs, columns) in self.members.items():  # each pair (row, value) once
            alias = world.alias_of(goal)
            pairs = self.linked(ours, theirs, [exp.alias_(exp.column(ours.child_column, table=world.alias_of(ours.child_table)),
                                                          "gm_of"),
                                               *(exp.column(c, table=alias) for c in columns)]).distinct()
            on = exp.EQ(this=exp.column("gm_of", table=alias),
                        expression=exp.column(ours.parent_column, table=world.alias_of(self.table)))
            select = select.join(pairs.subquery(alias), on=on)
        return select

    def linked(self, ours: Link, theirs: Link, picked: list[exp.Expression]) -> exp.Select:
        """The linking table with the table it points at."""
        world = self.world
        on = exp.EQ(this=exp.column(theirs.parent_column, table=world.alias_of(theirs.parent_table)),
                    expression=exp.column(theirs.child_column, table=world.alias_of(theirs.child_table)))
        return exp.select(*picked).from_(world.source(ours.child_table)).join(world.source(theirs.parent_table), on=on)


def _floating(expression: exp.Expression) -> exp.Expression:
    """`CAST(x AS DOUBLE)` (FLOAT on SQL Server). Every average the guards build averages a floating value: SQL Server's AVG of an
    integer column returns an integer (AVG(1, 2) = 1), SQLite's does not, so the plan casts first, as every division already does."""
    return exp.Cast(this=expression, to=exp.DataType.build(_DOUBLE))


def _paren(expression: exp.Expression) -> exp.Expression:
    return exp.Paren(this=expression) if isinstance(expression, exp.Binary) else expression


class _Compiler:
    def __init__(
        self, ref: Callable[[str], exp.Expression], hook: Callable[[dict[str, Any]], exp.Expression | None] | None = None,
        widen: frozenset[str] = frozenset(),
    ) -> None:
        self.ref, self.hook, self.widen = ref, hook, widen

    def inner(self) -> "_Compiler":
        return _Compiler(self.ref, widen=self.widen)

    def _widened(self) -> "_Compiler":
        """Inside SUM every integer measure is read as BIGINT, so neither the row arithmetic nor the total can overflow 32 bits."""
        def ref(name: str) -> exp.Expression:
            column = self.ref(name)
            return exp.Cast(this=column, to=exp.DataType.build(_BIGINT)) if name in self.widen else column

        return _Compiler(ref, widen=self.widen)

    def sql(self, node: dict[str, Any]) -> exp.Expression:
        tag = node["t"]
        args = node.get("a", [])
        if tag == "col":
            return self.ref(node["n"])
        if tag == "num":
            return exp.Literal.number(node["v"])
        if tag == "str":
            return exp.Literal.string(node["v"])
        if tag == "neg":
            return exp.Neg(this=_paren(self.sql(args[0])))
        if tag in _ARITHMETIC:
            parts = [_paren(self.sql(a)) for a in args]
            out = parts[0]
            for part in parts[1:]:
                out = _ARITHMETIC[tag](this=out, expression=part)
            return out
        if tag == "div":
            double = exp.DataType.build(_DOUBLE)
            top = exp.Cast(this=self.sql(args[0]), to=double)
            bottom = exp.Cast(this=self.sql(args[1]), to=exp.DataType.build(_DOUBLE))
            return exp.Div(this=top, expression=exp.Nullif(this=bottom, expression=exp.Literal.number(0)))
        if tag == "fn":
            return self._function(node)
        if tag == "switch":
            ifs = [exp.If(this=self.sql(w["c"]), true=self.sql(w["v"])) for w in node["w"]]
            default = self.sql(node["e"]) if node.get("e") else None
            return fa.BRANCH_NODE(ifs=ifs, default=default)
        if tag in _COMPARISONS:
            return _COMPARISONS[tag](this=self.sql(args[0]), expression=self.sql(args[1]))
        if tag in {"and", "or"}:
            cls = exp.And if tag == "and" else exp.Or
            parts = [self.sql(a) for a in args]
            parts = [exp.Paren(this=p) if isinstance(p, (exp.And, exp.Or)) and not isinstance(p, cls) else p for p in parts]
            out = parts[0]
            for part in parts[1:]:
                out = cls(this=out, expression=part)
            return out
        if tag == "not":
            return exp.Not(this=exp.Paren(this=self.sql(args[0])))
        if tag == "in":
            return exp.In(this=self.sql(args[0]), expressions=[self.sql(v) for v in node["v"]])
        raise ValueError(tag)

    def _function(self, node: dict[str, Any]) -> exp.Expression:
        name = node["n"]
        if name in _AGGREGATES:
            if self.hook is not None:
                hooked = self.hook(node)
                if hooked is not None:
                    return hooked
            inner = self._widened() if name == "SUM" and not node.get("d") else self.inner()
            argument = inner.sql(node["a"][0])
            if node.get("d"):
                return exp.Count(this=exp.Distinct(expressions=[argument]))
            return _AGGREGATES[name](this=_floating(argument) if name == "AVG" else argument)
        args = [self.sql(a) for a in node.get("a", [])]
        if name == "ABS":
            return exp.Abs(this=args[0])
        if name == "NULLIF":
            return exp.Nullif(this=args[0], expression=args[1])
        if name == "COALESCE":
            return exp.Coalesce(this=args[0], expressions=args[1:])
        if name == "CAST":
            return exp.Cast(this=args[0], to=exp.DataType.build(node.get("ty") or node["to"]))
        raise ValueError(name)


@dataclass
class _Term:
    key: int
    node: dict[str, Any]
    table: str
    semi: str | None
    alias: str


@dataclass
class _Block:
    table: str
    semi: str | None
    terms: list[_Term] = field(default_factory=list)


# ------------------------------------------------------------------------------------------------ the planner

def _semi_form(measure: Measure, request: Request) -> str | None:
    for source in (request.additivity, measure.additivity):
        if source and source.startswith(_SEMI_PREFIX):
            return source[len(_SEMI_PREFIX):]
    return None


def _check_period(request: Request) -> None:
    if request.period is not None and request.period[0] >= request.period[1]:
        raise _refuse(REASON_PERIOD, MSG_BAD_PERIOD, metric=request.metric)


def _metric_additivity(request: Request, world: _World, names: Iterable[str]) -> str:
    if request.additivity:
        return request.additivity
    kinds = [world.measures[n].additivity for n in names if n in world.measures]
    for kind in kinds:
        if kind.startswith(_NON_ADDITIVE):
            return kind
    for kind in kinds:
        if kind.startswith(_SEMI_PREFIX):
            return kind
    return kinds[0] if kinds else ""


def _check_column_types(world: _World, request: Request, ast: Any, where_ast: Any) -> None:
    """Fail closed before any SQL is built: every measure and filter column has a recognised type; SUM / AVG need a numeric one."""
    summed = {n for node in _walk_nodes(ast) if _is_aggregate(node) and node.get("n") in _SUMMING and not node.get("d") for n in _names(node)}
    used = {*_names(ast), *_names(where_ast), *request.group_by, *(f.dimension for f in request.filters)}
    for name in sorted(used):
        item = world.measures.get(name) or world.dimensions.get(name)
        if item is None or (item.column_type is None and not request.require_column_types):
            continue
        kind = _base_type(item.column_type or "")
        allowed = _NUMERIC_TYPES if name in summed and name in world.measures else _NUMERIC_TYPES | _OTHER_TYPES
        if kind not in allowed:
            record = (("table", item.table), ("column", item.column), ("column_type", item.column_type or ""))
            raise _Refusal(Decision(False, MSG_UNKNOWN_TYPE, get_message(MSG_UNKNOWN_TYPE), REASON_COLUMN_TYPE, details=record))


def _is_rate(node: Any) -> bool:
    """Every summed or counted value sits over a column denominator (or is averaged): a total divided by a constant is a total."""
    if not _names(node):
        return True
    tag = node.get("t")
    if tag == "div" and _names(node["a"][1]):
        return True
    if tag == "fn" and node.get("n") == "AVG":
        return True
    if tag == "col" or _is_aggregate(node) or "a" not in node:
        return False
    return _is_rate(node["a"][0]) if tag == "div" else all(_is_rate(child) for child in node["a"] if isinstance(child, dict))


def _check_completeness(world: _World, request: Request, blocks: list[_Block], ast: Any) -> tuple[str, ...]:
    """R7: sample and complete facts are never combined, and a sample is never presented as a total; a rate inside one
    sample is allowed and labelled."""
    tables = [b.table for b in blocks]
    kinds = {world.tables[t].completeness for t in tables}
    if kinds == {_COMPLETE}:
        return ()
    if kinds == {_SAMPLE} and _is_rate(ast):
        return (_SAMPLE,)
    if kinds <= {_COMPLETE, _UNKNOWN} and _UNKNOWN in kinds:
        return ("unknown_completeness",)
    names = [n for n in _names(ast) if n in world.measures]
    fields = (("metric_a", request.metric), ("metric_b", names[-1] if names else request.metric),
              ("table_a", tables[0]), ("table_b", tables[-1]))
    message = get_message(MSG_INCOMPLETE, **dict(fields))
    raise _Refusal(Decision(False, MSG_INCOMPLETE, message, REASON_COMPLETENESS, details=fields))


def _check_row_filter_reach(world: _World, request: Request, blocks: list[_Block], built: list[_Built]) -> None:
    """A row predicate is applied to a block's own table only; a filtered table reached by a join would be read unfiltered: refuse."""
    restricted = {name for name, _ in request.row_filters}
    if not restricted:
        return
    for block, query in zip(blocks, built):
        names = [f"g{n}" for n in range(len(request.group_by))]
        read = {f"{t.db}.{t.name}" if t.db else t.name for t in query.blockwise(names).find_all(exp.Table)}
        if (read & restricted) - {block.table}:
            raise _refuse(REASON_CANNOT, MSG_CANNOT_PLAN, metric=request.metric, why=get_message(MSG_WHY_MIXED))


def _finish(decision: Decision, hidden_names: Collection[str], *, message_done: bool = False) -> Decision:
    """The ONE exit every decision leaves through: every owner-visible text (message, notes, side ids) is redacted with the caller's
    hidden-name registry, whatever refusal built it and whatever parameter carried the name. `message_done` is for a message the
    resolver already rendered: it redacted the source text BEFORE inserting its generated definition IDs, so a second pass would
    erase those IDs (and never finds more); only the other fields are redacted then."""
    if not hidden_names:
        return decision
    hide = lambda text: km.redact_hidden(text, hidden_names)  # noqa: E731
    return dataclasses.replace(
        decision, message=decision.message if message_done else hide(decision.message),
        notes=tuple(hide(n) for n in decision.notes), side_ids=tuple(hide(i) for i in decision.side_ids),
        details=tuple((key, hide(value)) for key, value in decision.details),
    )


def plan_metric(model: Model, request: Request, *, dialect: str | None = None, hidden_names: Collection[str] = ()) -> Decision:
    """Decide one metric request: a refusal (message, no plan) or the allowed plan. Never reads data. `hidden_names` is the caller's
    registry of names that must never be shown; an empty collection means none are hidden."""
    try:
        decision = _plan(_World(model), request, dialect)
    except _Refusal as refusal:
        decision = refusal.decision
    return _finish(decision, hidden_names)


def _check_tables(model: Model, request: Request) -> None:
    """Refuse (plain message, no raw error) every table name that cannot be read exactly as `table` or `schema.table`."""
    named = [t.name for t in model.tables]
    named += [m.table for m in model.measures] + [d.table for d in model.dimensions]
    named += [n for link in model.links for n in (link.child_table, link.parent_table)]
    for name in named:
        if _table_parts(name) is None:
            raise _refuse(REASON_UNKNOWN, MSG_UNKNOWN_NAME, metric=request.metric, name=name)


def _plan(world: _World, request: Request, dialect: str | None) -> Decision:
    _check_period(request)
    _check_tables(world.model, request)
    values = dict(request.parameters)
    check = fa.check_formula(
        request.formula, measures=world.measures, dimensions=world.dimensions, dialect=dialect, where=request.where,
        parameters=values, parameter_values=values,
    )
    if not check.ok or check.ast is None:
        reason = REASON_UNKNOWN if check.reason == fa.REASON_UNKNOWN_IDENTIFIER else REASON_CANNOT
        if reason == REASON_UNKNOWN:
            raise _refuse(reason, MSG_UNKNOWN_NAME, metric=request.metric, name=check.detail)
        raise _refuse(reason, MSG_CANNOT_PLAN, metric=request.metric, why=check.message)
    if check.row_ratio_average and not request.row_ratio_average:
        raise _refuse(REASON_ROW_RATIO, MSG_ROW_RATIO, metric=request.metric)
    for node in _walk_nodes(check.ast):
        if node.get("t") == "fn" and node.get("n") in _ROW_LEVEL_ONLY and any(_has_division(a) for a in node.get("a", [])):
            raise _refuse(REASON_ROW_RATIO_TOTAL, MSG_ROW_RATIO_TOTAL, metric=request.metric)
    if _bare_ratio_misplaced(check.ast):
        raise _refuse(REASON_ROW_RATIO_TOTAL, MSG_ROW_RATIO_TOTAL, metric=request.metric)
    names = _names(check.ast)
    additivity = _metric_additivity(request, world, names)
    if request.row_ratio_average and (request.sum_across or request.sum_across_time):
        raise _refuse(REASON_ROW_RATIO, MSG_ROW_RATIO, metric=request.metric)
    if additivity.startswith(_NON_ADDITIVE) and (request.sum_across or request.sum_across_time):
        raise _refuse(REASON_NON_ADDITIVE, MSG_NON_ADDITIVE, metric=request.metric)
    if additivity.startswith(_SEMI_PREFIX) and request.sum_across_time:
        raise _refuse(REASON_SEMI, MSG_SEMI_ADDITIVE, metric=request.metric)
    for name in (*request.group_by, *request.sum_across, *(f.dimension for f in request.filters)):
        if name not in world.dimensions:
            raise _refuse(REASON_UNKNOWN, MSG_UNKNOWN_NAME, metric=request.metric, name=name)

    lifted = _lift(check.ast, world, request.metric, request.group_by)
    _check_column_types(world, request, lifted, check.where_ast)
    blocks, terms = _blocks(world, request, lifted)
    completeness = _check_completeness(world, request, blocks, check.ast)
    where_ast = check.where_ast
    open_links = _group_orphan_links(world, request, blocks)
    plan_blocks = [_build_block(world, request, block, where_ast) for block in blocks]
    _check_row_filter_reach(world, request, blocks, plan_blocks)
    notes = completeness + tuple(f"pre_aggregated:{t}" for t in request.join_tables if world.route(blocks[0].table, t)[0] == "down")
    notes += tuple(_without_partner_note(k) for k in open_links if not k.private)
    group_output_names = tuple(world.names.indexed(_GROUP_PREFIX, 1)
                               if name.casefold() == VALUE_COLUMN.casefold() else name for name in request.group_by)
    if len(blocks) == 1:
        select = plan_blocks[0].single(lifted, group_output_names)
    else:
        select = _combine(request, lifted, blocks, plan_blocks, world.names, group_output_names, world)
    select, checks = _result_checks(world, request, blocks, check.ast, select)
    notes += tuple(_link_note(REASON_LINK_FOUND, k) for k in world.joined if k.found and not k.private)
    notes += tuple(dict.fromkeys(f"{REASON_USUAL_WAY}:{start}->{', '.join(link.parent_table for link in path)}"
                                 for start, _goal, path in world.usual_taken if all(link in world.joined for link in path)))
    return Decision(True, plan=_quote_reserved(select), columns=(*group_output_names, VALUE_COLUMN), notes=notes, checks=checks)


def _result_checks(world: _World, request: Request, blocks: list[_Block], ast: Any,
                   select: exp.Select) -> tuple[exp.Select, tuple[Check, ...]]:
    """What the data must still show NOW, as independent scalar columns of the final result, so no step of the plan can lose
    them: a measured key is still unique, and how many child rows of a joined link have no parent row."""
    # Rows without a partner fall out of the calculation itself when: several facts are put side by side, a first / last row
    # is picked per entity, or the formula reads a column over the link (a share of a total).
    whole = len(blocks) > 1 or any(block.semi is not None for block in blocks)
    for name in _names(ast):
        if name in world.dimensions:
            table = world.column_home(name)[0]
            whole = whole or any(block.table != table for block in blocks)
    checks: list[Check] = []
    for index, link in enumerate(world.joined):
        suffix = link.rel_id if link.rel_id is not None else str(index)
        if link.parent_key_origin == "measured":
            twice = (
                exp.select(exp.Literal.number(1)).from_(world.source(link.parent_table))
                .group_by(*(exp.column(p, table=world.alias_of(link.parent_table)) for _, p in link.pairs()))
                .having(exp.GT(this=exp.Count(this=exp.Star()), expression=exp.Literal.number(1)))
            )
            guard = exp.If(this=exp.Exists(this=twice), true=exp.Literal.number(1), false=exp.Literal.number(0))
            checks.append(Check(MEASURED_KEY_DUPLICATE_PREFIX + suffix, CHECK_DUPLICATE, link))
            select = select.select(exp.alias_(guard, checks[-1].column))
        if any((link.child_table, c) in world.texts or (link.parent_table, p) in world.texts for c, p in link.pairs()):
            guard = exp.If(this=exp.Exists(this=_written_differently(world, link)),
                           true=exp.Literal.number(1), false=exp.Literal.number(0))
            checks.append(Check(f"{SPELLING_PREFIX}{index}", CHECK_SPELLING, link))
            select = select.select(exp.alias_(guard, checks[-1].column))
        if link.coverage:
            checks.append(Check(f"{UNMATCHED_PREFIX}{index}", CHECK_UNMATCHED, link, refuse=whole))
            select = select.select(exp.alias_(exp.Subquery(this=_unmatched(world, request, link)), checks[-1].column))
            if not link.private:
                checks.append(Check(f"{EMPTY_PREFIX}{index}", CHECK_EMPTY, link, refuse=False))
                select = select.select(exp.alias_(exp.Subquery(this=_unmatched(world, request, link, empty=True)), checks[-1].column))
    return select, tuple(checks)


def _written_differently(world: _World, link: Link) -> exp.Select:
    """Rows SQL Server joins over this link although the two keys are not the same text."""
    child, parent = world.alias_of(link.child_table), world.alias_of(link.parent_table)
    on = exp.and_(*(exp.EQ(this=exp.column(c, table=child), expression=exp.column(p, table=parent)) for c, p in link.pairs()))
    unequal = exp.or_(*(exp.NEQ(this=world.as_text(exp.column(c, table=child), link.child_table, c),
                                expression=world.as_text(exp.column(p, table=parent), link.parent_table, p))
                        for c, p in link.pairs()))
    return (exp.select(exp.Literal.number(1)).from_(world.source(link.child_table))
            .join(world.source(link.parent_table), on=on, join_type="inner").where(unequal))


def _unmatched(world: _World, request: Request, link: Link, *, empty: bool = False) -> exp.Select:
    """How many rows of the child table hold a value that has no parent row (`empty`: hold no value at all), within the asked
    period and the row rule."""
    child = world.alias_of(link.child_table)
    value = exp.column(link.child_column, table=child)
    parents = (
        exp.select(exp.column(link.parent_column, table=world.alias_of(link.parent_table)))
        .from_(world.source(link.parent_table))
        .where(exp.Not(this=exp.Is(this=exp.column(link.parent_column, table=world.alias_of(link.parent_table)), expression=exp.Null())))
    )
    values = [exp.column(c, table=child) for c, _ in link.pairs()]
    if empty:  # one empty part and the row names no parent
        conditions = [exp.or_(*(exp.Is(this=v.copy(), expression=exp.Null()) for v in values))]
        if link.more:
            conditions = [exp.Paren(this=conditions[0])]
    elif link.more:
        named = parents.copy().where(*(exp.EQ(this=exp.column(p, table=world.alias_of(link.parent_table)),
                                              expression=exp.column(c, table=child)) for c, p in link.pairs()))
        conditions = [exp.Not(this=exp.Exists(this=named))]
        conditions += [exp.Not(this=exp.Is(this=v.copy(), expression=exp.Null())) for v in values[1:]]
    else:
        conditions = [exp.Not(this=exp.In(this=value.copy(), query=parents.subquery()))]
    table = world.tables[link.child_table]
    if request.period is not None and table.time_column is not None:
        column = exp.column(table.time_column, table=child)
        conditions.append(exp.GTE(this=column, expression=_day(request.period[0])))
        conditions.append(exp.LT(this=column.copy(), expression=_day(request.period[1])))
    for name, predicate in request.row_filters:
        if name == link.child_table:
            own = predicate.copy()
            for found in own.find_all(exp.Column):
                found.set("table", exp.to_identifier(child))
            conditions.append(exp.Paren(this=own))
    if not empty:
        conditions.insert(0, exp.Not(this=exp.Is(this=value, expression=exp.Null())))
    return exp.select(exp.Count(this=exp.Star())).from_(world.source(link.child_table)).where(*conditions)


def _group_orphan_links(world: _World, request: Request, blocks: list[_Block]) -> list[Link]:
    """The links with orphan rows that a breakdown goes over. Only one plain block can show those rows as an own group."""
    found: dict[Link, None] = {}
    for block in blocks:
        for name in request.group_by:
            table = world.column_home(name)[0]
            how, path = world.route(block.table, table) if table != block.table else ("same", [])
            open_links = [link for link in path if how == "up" and (link.orphans or link.noted)]
            if open_links and (len(blocks) > 1 or block.semi is not None):
                raise _Scope(world, block.table, request.metric)._without_partner(name, table, path)
            found.update(dict.fromkeys(open_links))
    return list(found)


def _blocks(world: _World, request: Request, lifted: Any) -> tuple[list[_Block], dict[int, _Term]]:
    blocks: dict[tuple[str, str | None], _Block] = {}
    terms: dict[int, _Term] = {}
    for node in _walk_nodes(lifted):
        if not _is_aggregate(node):
            continue
        referenced = _names(node)
        measure_tables = {world.measures[n].table for n in referenced if n in world.measures}
        dimension_tables = {world.dimensions[n].table for n in referenced if n in world.dimensions}
        tables = measure_tables or dimension_tables
        if len(tables) != 1:
            raise _refuse(REASON_FAN_OUT, MSG_CANNOT_PLAN, metric=request.metric, why=get_message(MSG_WHY_MIXED))
        table = next(iter(tables))
        semi_forms = {f for n in referenced if n in world.measures for f in [_semi_form(world.measures[n], request)] if f}
        for n in referenced:
            measure = world.measures.get(n)
            if measure is None:
                continue
            if node["n"] == "SUM" and not node.get("d") and (measure.additivity.startswith(_NON_ADDITIVE) or measure.aggregate == _DISTINCT_COUNT):
                raise _refuse(REASON_NON_ADDITIVE, MSG_NON_ADDITIVE, metric=request.metric)
        semi = None
        if semi_forms:
            if node["n"] != "SUM" or len(semi_forms) != 1:
                raise _refuse(REASON_CANNOT, MSG_CANNOT_PLAN, metric=request.metric, why=get_message(MSG_WHY_SEMI))
            semi = next(iter(semi_forms))
        block = blocks.setdefault((table, semi), _Block(table, semi))
        term = _Term(id(node), node, table, semi, world.names.indexed(_MEASURE_PREFIX))
        block.terms.append(term)
        terms[id(node)] = term
    if not blocks:
        raise _refuse(REASON_CANNOT, MSG_CANNOT_PLAN, metric=request.metric, why=get_message(MSG_WHY_NOT_METRIC))
    ordered = list(blocks.values())
    for block in ordered:
        _check_grain(world, request, block)
    return ordered, terms


def _check_grain(world: _World, request: Request, block: _Block) -> None:
    table = world.tables[block.table]
    label = table.label or get_message(MSG_GRAIN_AND).join(table.grain)
    units = world.model.time_units
    if request.time_unit is not None:
        if request.time_unit not in units:
            raise _refuse(REASON_UNKNOWN, MSG_UNKNOWN_NAME, metric=request.metric, name=request.time_unit)
        if table.time_unit in units and units.index(request.time_unit) < units.index(table.time_unit):
            raise _refuse(REASON_FINER, MSG_FINER_GRAIN, metric=request.metric, source_grain=label, requested_grain=request.time_unit)
    if request.period is not None:
        # data stored month by month answers whole months exactly, and no part of a month
        whole = table.date_via is not None and not table.date_via[1] and all(day.day == 1 for day in request.period)
        if table.time_column is None or (table.time_unit != (units[0] if units else None) and not whole):
            raise _refuse(REASON_CANNOT, MSG_CANNOT_PLAN, metric=request.metric, why=get_message(MSG_WHY_PERIOD))
    if block.semi is not None and (table.time_column is None or table.time_column not in table.grain or len(table.grain) < 2):
        raise _refuse(REASON_CANNOT, MSG_CANNOT_PLAN, metric=request.metric, why=get_message(MSG_WHY_SEMI))


def _stock_entity(world: _World, request: Request, table: Table) -> list[str]:
    """The entity columns of a stock (semi-additive) measure. `entity_columns` given (the answer model's proof, n9 point 7): used
    as given, and () means NOT proven, so the measure is refused (never guessed from the dimensions). Not given (None, a model
    built by hand): the dimension columns of the grain besides the time column."""
    if table.time_column is None or table.time_column not in table.grain:
        raise _refuse(REASON_CANNOT, MSG_CANNOT_PLAN, metric=request.metric, why=get_message(MSG_WHY_SEMI))
    entity_columns = table.entity_columns if table.entity_columns is not None else tuple(dict.fromkeys(
        dimension.column for dimension in world.dimensions.values()
        if dimension.table == table.name and dimension.column in table.grain and dimension.column != table.time_column
    ))
    if not entity_columns or any(column not in table.grain or column == table.time_column for column in entity_columns):
        raise _refuse(REASON_CANNOT, MSG_CANNOT_PLAN, metric=request.metric, why=get_message(MSG_WHY_SEMI))
    return list(entity_columns)


class _Built:
    """One block ready to be put together: it produces its own select, or the final select when it is the only block."""

    def __init__(self, world: _World, request: Request, block: _Block, where_ast: dict[str, Any] | None) -> None:
        self.world, self.request, self.block, self.where_ast = world, request, block, where_ast

    def _conditions(self, scope: _Scope, *, include_filters: bool = True) -> list[exp.Expression]:
        table = self.world.tables[self.block.table]
        conditions: list[exp.Expression] = []
        if self.request.period is not None and table.time_column is not None:
            column = exp.column(table.time_column, table=self.world.alias_of(table.name))
            start, end = self.request.period
            conditions.append(exp.GTE(this=column, expression=_day(start)))
            conditions.append(exp.LT(this=column.copy(), expression=_day(end)))
        if include_filters:
            for item in self.request.filters:
                condition = member_filter_predicate(scope.ref(item.dimension), item)
                goal = self.world.column_home(item.dimension)[0]
                if goal in scope.has:  # "has a linked row with this value": the row counts once
                    ours, theirs = scope.has[goal]
                    if any(name in (ours.child_table, goal) for name, _ in self.request.row_filters):
                        raise _refuse(REASON_CANNOT, MSG_CANNOT_PLAN, metric=self.request.metric,
                                      why=get_message(MSG_WHY_NOT_METRIC))
                    own = exp.EQ(this=exp.column(ours.child_column, table=self.world.alias_of(ours.child_table)),
                                 expression=exp.column(ours.parent_column, table=self.world.alias_of(table.name)))
                    condition = exp.Exists(this=scope.linked(ours, theirs, [exp.Literal.number(1)]).where(own, condition))
                conditions.append(condition)
        if self.where_ast is not None:
            conditions.append(_Compiler(scope.ref).sql(self.where_ast))
        for name, predicate in self.request.row_filters:
            if name == table.name:
                own = predicate.copy()
                for column in own.find_all(exp.Column):
                    column.set("table", exp.to_identifier(self.world.alias_of(name)))
                conditions.append(exp.Paren(this=own))
        return conditions

    def query(
        self, projections: Callable[[Callable[[str], exp.Expression]], list[exp.Expression]], group_names: Sequence[str],
    ) -> exp.Select:
        """The block's select; `projections` gets the column resolver of the aggregate query and returns the value columns;
        `group_names` are the output names of the group columns (one per `request.group_by`)."""
        block, request, world = self.block, self.request, self.world
        scope = _Scope(world, block.table, request.metric)
        conditions = self._conditions(scope, include_filters=block.semi is None)
        group_refs = [group_member_expression(scope.ref(name, purpose="group"), name, request.group_members)
                      for name in request.group_by]
        needed = sorted({n for term in block.terms for n in _names(term.node) if n in world.dimensions})
        if block.semi is None:
            dims = [exp.alias_(ref.copy(), name) for ref, name in zip(group_refs, group_names)]
            select = exp.select(*dims, *projections(scope.ref)).from_(world.source(block.table))
            select = scope.attach(select)
            if conditions:
                select = select.where(*conditions)
            if not group_refs:
                return select
            select, markers = scope.without_partner(select)
            return select.group_by(*[ref.copy() for ref in group_refs], *markers)
        return self._semi(scope, conditions, projections, needed, group_names)

    def _semi(
        self, scope: _Scope, conditions: list[exp.Expression], projections: Callable[..., list[exp.Expression]], needed: list[str],
        group_names: Sequence[str],
    ) -> exp.Select:
        """Semi-additive: take the declared first / last / average per entity inside the period, THEN add up across entities.
        Every generated name comes from the plan's allocator; a physical column used for two roles is projected once."""
        block, world, request = self.block, self.world, self.request
        table = world.tables[block.table]
        names = world.names
        alias = world.alias_of(table.name)  # what the columns of this table are called inside the plan
        entity = _stock_entity(world, request, table)
        filter_dimensions = [item.dimension for item in request.filters]
        wanted = [*request.group_by, *filter_dimensions,
                  *(n for n in needed if n not in request.group_by and n not in filter_dimensions)]
        foreign = {n: names.indexed(_DIM_PREFIX, 1) for n in wanted if world.column_home(n)[0] != block.table}
        foreign_refs = [exp.alias_(scope.ref(n), name) for n, name in foreign.items()]
        used_measures = sorted({n for t in block.terms for n in _names(t.node) if n in world.measures})
        aliased = dict(foreign)
        if block.semi == _SEMI_AVG:
            measure_columns = sorted({world.column_home(n)[1] for n in used_measures})
            if len(measure_columns) != 1:
                raise _refuse(REASON_CANNOT, MSG_CANNOT_PLAN, metric=request.metric, why=get_message(MSG_WHY_SEMI))
            average_name = names.indexed(_AVG_PREFIX, 1)
            aliased.update({n: average_name for n in used_measures})
            local = [world.column_home(n)[1] for n in wanted if n not in foreign]
            plain = list({c.casefold(): c for c in [*entity, *local]}.values())
            plain_refs = [world.as_text(exp.column(c, table=alias), table.name, c) for c in plain]
            average = exp.alias_(exp.Avg(this=_floating(exp.column(measure_columns[0], table=alias))), average_name)
            inner = exp.select(*plain_refs, *foreign_refs, average).from_(world.source(table.name))
            inner = scope.attach(inner)
            if conditions:
                inner = inner.where(*conditions)
            inner = inner.group_by(*[r.copy() for r in plain_refs], *[scope.ref(n) for n in foreign])
        else:
            # first / last per entity without a window function: the rows of the period, joined to each entity's earliest / latest date
            time_column = table.time_column or ""
            local = [world.column_home(n)[1] for n in wanted if n not in foreign]
            measure_cols = [world.column_home(n)[1] for n in used_measures]
            kept = list({c.casefold(): c for c in [*entity, time_column, *measure_cols, *local]}.values())
            rows_alias, edge_alias, edge_name = names.take(_EDGE_ROWS), names.take(_EDGE), names.take(_EDGE_COLUMN)
            rows = exp.select(*[exp.column(c, table=alias) for c in kept], *foreign_refs).from_(world.source(table.name))
            rows = scope.attach(rows)
            if conditions:
                rows = rows.where(*conditions)
            pick = exp.Max if block.semi == _SEMI_LAST else exp.Min
            keys = [world.as_text(exp.column(c, table=rows_alias), table.name, c) for c in entity]
            edge = exp.select(*keys, exp.alias_(pick(this=exp.column(time_column, table=rows_alias)), edge_name))
            edge = edge.from_(rows.subquery(rows_alias)).group_by(*[key.copy() for key in keys])
            on = exp.and_(
                *[_same_group(world.as_text(exp.column(c, table=alias), table.name, c),
                              world.as_text(exp.column(c, table=edge_alias), table.name, c)) for c in entity],
                exp.EQ(this=exp.column(time_column, table=alias), expression=exp.column(edge_name, table=edge_alias)),
            )
            inner = exp.select(*[exp.column(c, table=alias) for c in kept], *[exp.column(a, table=alias) for a in foreign.values()])
            inner = inner.from_(rows.subquery(alias)).join(edge.subquery(edge_alias), on=on)
        outer_scope = _Scope(world, block.table, request.metric, aliased=aliased)
        group_refs = [group_member_expression(outer_scope.ref(name, purpose="group"), name, request.group_members)
                      for name in request.group_by]
        dims = [exp.alias_(ref.copy(), name) for ref, name in zip(group_refs, group_names)]
        outer = exp.select(*dims, *projections(outer_scope.ref)).from_(inner.subquery(alias))
        for item in request.filters:
            outer = outer.where(member_filter_predicate(outer_scope.ref(item.dimension), item))
        return outer.group_by(*[ref.copy() for ref in group_refs]) if group_refs else outer

    def single(self, lifted: Any, group_names: Sequence[str]) -> exp.Select:
        widen = self.world.widen
        return self.query(lambda ref: [exp.alias_(_Compiler(ref, widen=widen).sql(lifted), VALUE_COLUMN)], group_names)

    def blockwise(self, group_names: Sequence[str]) -> exp.Select:
        widen = self.world.widen
        return self.query(lambda ref: [exp.alias_(_Compiler(ref, widen=widen).sql(t.node), t.alias) for t in self.block.terms], group_names)


def _build_block(world: _World, request: Request, block: _Block, where_ast: dict[str, Any] | None) -> _Built:
    return _Built(world, request, block, where_ast)


def _same_group(left: exp.Expression, right: exp.Expression) -> exp.Expression:
    """Group keys are equal when both are the same value or both are NULL (a NULL group is a real group, never dropped)."""
    both_null = exp.and_(exp.Is(this=left.copy(), expression=exp.Null()), exp.Is(this=right.copy(), expression=exp.Null()))
    return exp.Paren(this=exp.or_(exp.EQ(this=left, expression=right), exp.Paren(this=both_null)))


def _combine(request: Request, lifted: Any, blocks: list[_Block], built: list[_Built], names: _Names,
             output_group_names: Sequence[str], world: _World) -> exp.Select:
    """Several facts of different grain: each is aggregated on its own, then the blocks are put side by side per group."""
    aliases = [names.indexed(_BLOCK_PREFIX) for _ in blocks]
    keys_alias = names.take(_KEYS_ALIAS)
    place = {term.key: (aliases[n], term.alias) for n, block in enumerate(blocks) for term in block.terms}

    def hook(node: dict[str, Any]) -> exp.Expression | None:
        alias, column = place[id(node)]
        return exp.column(column, table=alias)  # no zero-fill: a missing or all-NULL aggregate stays NULL, as in plain SQL

    dims = list(request.group_by)
    group_names = [names.indexed(_GROUP_PREFIX, 1) for _ in dims]  # the group columns of the derived tables; the final select renames them
    # a grouped dimension read outside the aggregates (a CASE condition) is the group column of the keys table, never a bare name
    def key(n: str, alias: str) -> exp.Expression:
        return world.as_text(exp.column(group_names[dims.index(n)], table=alias), *world.column_home(n))

    value = exp.alias_(_Compiler(lambda n: key(n, keys_alias), hook).sql(lifted), VALUE_COLUMN)
    queries = [(alias, b.blockwise(group_names)) for alias, b in zip(aliases, built)]
    if not dims:
        select = exp.select(value).from_(queries[0][1].subquery(queries[0][0]))
        for alias, query in queries[1:]:
            select = select.join(query.subquery(alias), join_type="cross")
        return select
    keys: exp.Expression | None = None
    for _, query in queries:
        part = exp.select(*[key(n, keys_alias) for n in dims]).from_(query.subquery(keys_alias))
        keys = part if keys is None else exp.union(keys, part, distinct=True)
    assert keys is not None
    select = exp.select(*[exp.alias_(key(n, keys_alias), d) for n, d in zip(dims, output_group_names)], value).from_(keys.subquery(keys_alias))
    for alias, query in queries:
        on = exp.and_(*[_same_group(key(n, keys_alias), key(n, alias)) for n in dims])
        select = select.join(query.subquery(alias), on=on, join_type="left")
    return select


# ------------------------------------------------------------------------------------------------ probes of a certified plan

@dataclass(frozen=True)
class ProbeSource:
    """The rows ONE block of the plan reads (n9 point 6): the same FROM, joins and WHERE as the plan (period, the question's
    filters, the metric's own filter and the row rule), without its aggregates. Every check about the number (newest day, rows
    today, data range, empty rows, entities of a stock) is one probe query over exactly these rows, so it can not see other rows
    than the number does. `measures` are the block's measure ids with their column inside the frame; `entities` the entity
    columns of a stock block (else ()). Every generated name comes from the plan's allocator (never a company column's name)."""
    table: str
    time: exp.Expression | None
    measures: tuple[tuple[str, exp.Expression], ...]
    entities: tuple[exp.Expression, ...]
    frame: exp.Select
    names: _Names
    groups: tuple[exp.Expression, ...] = ()  # n10 point C: the group expressions of a breakdown, as the plan groups them

    def take(self, base: str) -> str:
        return self.names.take(base)

    def query(self, projections: Sequence[tuple[str, exp.Expression]], *, where: Sequence[exp.Expression] = (),
              group: Sequence[exp.Expression] = ()) -> tuple[exp.Select, tuple[str, ...]]:
        """The frame with these projections (base name -> expression), extra conditions and grouping; the output names."""
        columns = tuple(self.names.take(base) for base, _ in projections)
        select = self.frame.copy().select(*[exp.alias_(expression.copy(), name) for (_, expression), name in zip(projections, columns)])
        if where:
            select = select.where(*[condition.copy() for condition in where])
        if group:
            select = select.group_by(*[item.copy() for item in group])
        return select, columns


def probe_decision(select: exp.Select, columns: Sequence[str]) -> Decision:
    """A probe query as a decision of its own (quoted like every plan, read through the same connector and release)."""
    return Decision(True, plan=_quote_reserved(select), columns=tuple(columns))


def plan_probes(model: Model, request: Request, *, dialect: str | None = None) -> tuple[Decision, tuple[ProbeSource, ...]]:
    """The plan of `request` and the rows each of its blocks reads. A refused request gives its refusal and no source."""
    world = _World(model)
    try:
        decision = _plan(world, request, dialect)
        values = dict(request.parameters)
        check = fa.check_formula(request.formula, measures=world.measures, dimensions=world.dimensions, dialect=dialect,
                                 where=request.where, parameters=values, parameter_values=values)
        lifted = _lift(check.ast, world, request.metric, request.group_by)
        blocks, _ = _blocks(world, request, lifted)
        sources = tuple(_probe_source(world, request, block, check.where_ast) for block in blocks)
    except _Refusal as refusal:
        return refusal.decision, ()
    return decision, sources


def _probe_source(world: _World, request: Request, block: _Block, where_ast: dict[str, Any] | None) -> ProbeSource:
    table = world.tables[block.table]
    alias = world.alias_of(table.name)
    scope = _Scope(world, block.table, request.metric)
    conditions = _Built(world, request, block, where_ast)._conditions(scope)  # filters included: the rows of the asked members
    measure_ids = sorted({n for term in block.terms for n in _names(term.node) if n in world.measures})
    measures = tuple((n, exp.column(world.column_home(n)[1], table=alias)) for n in measure_ids)
    time = exp.column(table.time_column, table=alias) if table.time_column else None
    entities = tuple(exp.column(c, table=alias) for c in _stock_entity(world, request, table)) if block.semi is not None else ()
    groups = tuple(group_member_expression(scope.ref(name, purpose="group"), name, request.group_members) for name in request.group_by)
    frame = scope.attach(exp.Select().from_(world.source(table.name)))
    if conditions:
        frame = frame.where(*conditions)
    return ProbeSource(table.name, time, measures, entities, frame, world.names, groups)


# ------------------------------------------------------------------------------------------------ resolver glue

def plan_resolved(
    out: kr.Resolution, items: Sequence[km.KnowledgeItem], model: Model, *, metric: str, dialect: str | None = None,
    hidden_names: Collection[str] = (), period: tuple[_dt.date, _dt.date] | None = None, group_by: tuple[str, ...] = (),
    time_unit: str | None = None, filters: tuple[Filter, ...] = (), sum_across: tuple[str, ...] = (), sum_across_time: bool = False,
    join_tables: tuple[str, ...] = (),
) -> Decision:
    """Plan the winner of a resolution. A refusal of the resolver (conflict, unknown, expired, ...) is passed on with its own message
    and the ids of the sides it lists; nothing is planned."""
    if out.status != kr.STATUS_RESOLVED:
        return _finish(Decision(
            allowed=False, message_id=out.message_id, message=kr.render_message(out, hidden_names=hidden_names),
            reason=out.reason or out.status, side_ids=tuple(side.item_id for side in out.sides),
        ), hidden_names, message_done=True)
    by_id = {item.item_id: item for item in items}
    item = by_id[out.winner_ids[0]]
    formula = item.content.get("formula_text")
    if not formula:
        refusal = Decision(False, MSG_CANNOT_PLAN, get_message(MSG_CANNOT_PLAN, metric=metric, why=get_message(MSG_WHY_NOT_METRIC)), REASON_CANNOT)
        return _finish(refusal, hidden_names)
    request = Request(
        metric=metric, formula=str(formula), where=item.content.get("where"), additivity=item.additivity,
        row_ratio_average=bool(item.content.get("row_ratio_average")), group_by=group_by, time_unit=time_unit, period=period,
        sum_across=sum_across, sum_across_time=sum_across_time, filters=filters, join_tables=join_tables,
    )
    return plan_metric(model, request, dialect=dialect, hidden_names=hidden_names)
