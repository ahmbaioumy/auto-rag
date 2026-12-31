"""A figure that is CALCULATED FROM several plain figures: a ratio of two sums, a sum of several columns, shares with OR and
NOT, a difference of two classes, a weighted average by a confirmed base.

Every part is a plain SELECT that goes through the same translator and the same guarded calculation as any other statement;
here the parts are only added, taken away and divided. A zero or empty divisor gives no figure and is said; never the mean of
ratios (a division inside AVG or SUM is refused by the translator)."""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from decimal import Decimal
from itertools import combinations
from typing import Any, Mapping

from sqlglot import exp

from autorag.engine import answer_verifier as av
from autorag.engine import compound
from autorag.engine import generated_measures as gm
from autorag.engine import metric_guards as mg
from autorag.engine import shapes
from autorag.engine.config import get_engine_setting, get_message

CALC = "calc"
MOST_CONDITIONS = 5  # alternatives of one OR: each combination of them is one more calculation
_NEGATED = {exp.EQ: exp.NEQ, exp.NEQ: exp.EQ, exp.LT: exp.GTE, exp.GTE: exp.LT, exp.GT: exp.LTE, exp.LTE: exp.GT}
_ARITHMETIC = {exp.Add: "+", exp.Sub: "-", exp.Mul: "*", exp.Div: "/"}
_AGGREGATES = (exp.Sum, exp.Count, exp.Avg, exp.Min, exp.Max)


def _mape_of(node: exp.Expression) -> tuple[exp.Expression, exp.Expression] | None:
    """(actual, plan) of MAPE(actual, plan)."""
    if isinstance(node, exp.Anonymous) and str(node.this).upper() == "MAPE" and len(node.expressions) == 2:
        return node.expressions[0], node.expressions[1]
    return None


def mape_confirmed(table: str, actual: str, plan: str) -> bool:
    """The administrator has named this percentage error: "table: actual / plan" in the settings."""
    wanted = f"{table.split('.')[-1]}:{actual}/{plan}".casefold()
    said = get_engine_setting("generated_measures", "mape_figures") or ()
    return any("".join(str(one).split()).casefold() == wanted for one in said)


def _mape(tree: exp.Select, figure: exp.Expression, columns: Mapping[str, Any]) -> Formula | None:
    """The mean, over the rows that have both figures and an actual that is not 0, of |actual - plan| / |actual|."""
    ends = [_unwrapped(end) for end in _mape_of(figure)]
    reader = _Reader(tree, columns)
    found = [reader.column(end) for end in ends]
    if any(column is None or column.per_row for column in found) or found[0].name == found[1].name \
            or found[0].id.rsplit(".", 1)[0] != found[1].id.rsplit(".", 1)[0] or tree.args.get("limit") is not None:
        return None
    table, actual, plan = found[0].id.rsplit(".", 1)[0], found[0].id.rsplit(".", 1)[1], found[1].id.rsplit(".", 1)[1]
    if not mape_confirmed(table, actual, plan):
        return Formula(("num", Decimal(0)), (), refused="CALC-MAPE-NOT-CONFIRMED")
    try:
        total, rows, zeros = (reader.leaf(exp.Sum(this=_derived(kind, *ends))) for kind in ("ape", "apen", "apez"))
    except _Not:
        return None
    return Formula(("*", ("num", Decimal(100)), ("/", total, rows)), tuple(reader.leaves), True, 0, False,
                   (), mape=(found[0].name, found[1].name), left_out=zeros[1])


def _rank_of(node: exp.Expression) -> tuple[exp.Expression, Decimal] | None:
    """(column, per cent) of MEDIAN(column) or PERCENTILE(column, per cent); None for anything else."""
    if isinstance(node, exp.Median):
        return node.this, Decimal(50)
    if not isinstance(node, exp.Anonymous) or str(node.this).upper() != "PERCENTILE" or len(node.expressions) != 2:
        return None
    said = compound._number(node.expressions[1])  # noqa: SLF001
    if said is None:
        return None
    share = Decimal(said)
    if 0 < share < 1:  # 0.9 is the 90th
        share *= 100
    return (node.expressions[0], share) if 0 <= share <= 100 else None


class _Not(Exception):
    """Not a calculation of this kind: the statement goes the plain way, whose reader says what it can not do."""


@dataclass(frozen=True)
class Leaf:
    terms: tuple[tuple[int, str], ...]  # (+1 | -1, plain statement); none: no row can meet the condition
    narrowed: bool  # it has a condition of its own: a group it does not hold counts 0, else it has no figure
    where: str  # the condition of its own that is not plain "and", as written ("" = the statement itself says all)
    rank: Decimal | None = None  # the middle (50) or another per cent point of a column; the statements count each value


@dataclass(frozen=True)
class Formula:
    tree: tuple  # ("leaf", i) | ("num", Decimal) | (operator, left, right)
    leaves: tuple[Leaf, ...]
    percent: bool = False
    top: int = 0
    low: bool = False
    empties: tuple[str, ...] = ()  # columns added up that may hold empty values
    window: int | None = None  # over periods in order: 0 = the running total, n = the average of the last n periods
    refused: str = ""  # a message id: the statement is understood and may not be calculated
    mape: tuple[str, str] = ()  # (actual, plan) columns of a mean absolute percentage error
    left_out: int | None = None  # the leaf that counts the rows left out of it (actual = 0); not part of the figure


def _unwrapped(node: exp.Expression) -> exp.Expression:
    while True:
        if isinstance(node, (exp.Paren, exp.Alias)) or isinstance(node, exp.Cast) and compound._keeps(node):  # noqa: SLF001
            node = node.this
        elif isinstance(node, exp.Round):  # the answer writes its own decimals
            node = node.this
        elif isinstance(node, exp.Nullif) and compound._number(node.expression) == "0":  # noqa: SLF001
            node = node.this  # a zero divisor gives no figure here anyway
        elif isinstance(node, exp.Coalesce) and [compound._number(e) for e in node.expressions] == ["0"]:  # noqa: SLF001
            node = node.this
        else:
            return node


# ---- conditions --------------------------------------------------------------------------------------------------------------

def _alternatives(node: exp.Expression, negated: bool = False) -> list[list[exp.Expression]]:
    """The condition as alternatives of comparisons joined by AND. NOT is carried down to the comparisons; this holds for
    empty values too (a row is counted only where the condition is true)."""
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.Not):
        return _alternatives(node.this, not negated)
    if isinstance(node, (exp.And, exp.Or)):
        left, right = _alternatives(node.this, negated), _alternatives(node.expression, negated)
        if isinstance(node, exp.Or) != negated:
            return [*left, *right]
        made = [[*a, *b] for a in left for b in right]
        if len(made) > MOST_CONDITIONS:
            raise _Not
        return made
    if isinstance(node, exp.Between):
        low = exp.GTE(this=node.this.copy(), expression=node.args["low"].copy())
        high = exp.LTE(this=node.this.copy(), expression=node.args["high"].copy())
        return _alternatives(exp.And(this=low, expression=high), negated)
    if isinstance(node, exp.In) and node.expressions and not node.args.get("query"):
        each = [exp.EQ(this=node.this.copy(), expression=value.copy()) for value in node.expressions]
        joined = each[0]
        for one in each[1:]:
            joined = exp.Or(this=joined, expression=one)
        return _alternatives(joined, negated)
    if negated:
        if type(node) not in _NEGATED:
            raise _Not
        node = _NEGATED[type(node)](this=node.this.copy(), expression=node.expression.copy())
    return [[node]]


def _literal(node: exp.Expression) -> tuple[str, type, Any] | None:
    """(column, comparison, value) of "column comparison number|word"; None for anything else (a date function, ...)."""
    if type(node) not in _NEGATED or not isinstance(node.this, exp.Column) or not isinstance(node.expression, exp.Literal):
        return None
    value: Any = node.expression.this
    if not node.expression.is_string:
        value = Decimal(value)
    return node.this.sql().casefold(), type(node), value


def _holds(value: Any, comparison: type, limit: Any) -> bool:
    return {exp.EQ: value == limit, exp.NEQ: value != limit, exp.LT: value < limit, exp.LTE: value <= limit,
            exp.GT: value > limit, exp.GTE: value >= limit}[comparison]


def _plain(conditions: list[exp.Expression], sign: int = 1, whole: frozenset = frozenset()) -> list[tuple[int, list[exp.Expression]]]:
    """A conjunction with several comparisons of one column, as signed conjunctions with one each (the plan's form)."""
    found: dict[str, list[tuple[exp.Expression, type, Any]]] = {}
    for node in conditions:
        if one := _literal(node):
            found.setdefault(one[0], []).append((node, one[1], one[2]))

    def without(*drop: exp.Expression) -> list[exp.Expression]:
        return [c for c in conditions if not any(c is d for d in drop)]

    for items in found.values():
        if len(items) < 2 or len({type(v) for _, _, v in items}) != 1:
            continue
        equal = next((i for i in items if i[1] is exp.EQ), None)
        if equal is not None:
            if not all(_holds(equal[2], comparison, value) for _, comparison, value in items):
                return []
            return _plain(without(*(n for n, _, _ in items if n is not equal[0])), sign, whole)
        differs = next((i for i in items if i[1] is exp.NEQ), None)
        if differs is not None:  # the others already leave out the empty values
            rest = without(differs[0])
            value = exp.EQ(this=differs[0].this.copy(), expression=differs[0].expression.copy())
            return [*_plain(rest, sign, whole),
                    *_plain([*without(*(n for n, _, _ in items)), *_both(items, differs[0]), value], -sign, whole)]
        if not isinstance(items[0][2], Decimal):  # two days of one date column are the period, read by the translator
            continue
        lower = [i for i in items if i[1] in (exp.GT, exp.GTE)]
        upper = [i for i in items if i[1] in (exp.LT, exp.LTE)]
        low = max(lower, key=lambda i: (i[2], i[1] is exp.GT), default=None)
        high = min(upper, key=lambda i: (i[2], i[1] is exp.LTE), default=None)
        spare = [n for n, _, _ in items if (low is None or n is not low[0]) and (high is None or n is not high[0])]
        if spare:
            return _plain(without(*spare), sign, whole)
        if low is None or high is None:
            continue
        if low[2] > high[2] or low[2] == high[2] and (low[1] is exp.GT or high[1] is exp.LT):
            return []
        above = _NEGATED[high[1]](this=high[0].this.copy(), expression=high[0].expression.copy())
        return [*_plain(without(high[0]), sign, whole), *_plain([*without(low[0], high[0]), above], -sign, whole)]
    for node in conditions:  # "not this word": every row less the rows with it (only where no row is empty)
        if _other_word(node, whole):
            equal = exp.EQ(this=node.this.copy(), expression=node.expression.copy())
            return [*_plain(without(node), sign, whole), *_plain([*without(node), equal], -sign, whole)]
    return [(sign, conditions)]


def _other_word(node: exp.Expression, whole: frozenset) -> bool:
    return isinstance(node, exp.NEQ) and isinstance(node.this, exp.Column) and isinstance(node.expression, exp.Literal) \
        and node.expression.is_string and node.this.name.casefold() in whole


def _both(items: list, dropped: exp.Expression) -> list[exp.Expression]:
    return [n for n, _, _ in items if n is not dropped]


def _terms(alternatives: list[list[exp.Expression]], whole: frozenset) -> list[tuple[int, list[exp.Expression]]]:
    """Rows that meet ANY alternative: added, less those counted twice (inclusion and exclusion)."""
    made: list[tuple[int, list[exp.Expression]]] = []
    for size in range(1, len(alternatives) + 1):
        for chosen in combinations(alternatives, size):
            joined: dict[str, exp.Expression] = {}
            for conditions in chosen:
                for condition in conditions:
                    joined.setdefault(condition.sql(), condition)
            made += _plain(list(joined.values()), 1 if size % 2 else -1, whole)
    return made


# ---- the statement -----------------------------------------------------------------------------------------------------------

class _Reader:
    def __init__(self, select: exp.Select, columns: Mapping[str, Any]) -> None:
        self.select, self.columns = select, columns
        self.leaves: list[Leaf] = []
        self.empties: list[str] = []
        self.group = [f.copy() for f in (select.args["group"].expressions if select.args.get("group") else ())]
        where = select.args.get("where")
        self.where = where.this if where is not None else None
        self.whole = frozenset(name for name, column in columns.items() if not column.nullable)  # never empty
        self.special = where is not None and (where.find(exp.Or, exp.Not, exp.In) is not None
                                              or any(_other_word(n, self.whole) for n in where.find_all(exp.NEQ)))

    def column(self, node: exp.Expression) -> Any:
        return self.columns.get(node.name.casefold()) if isinstance(node, exp.Column) else None

    def said_empty_never(self, condition: exp.Expression | None) -> exp.Expression | None:
        """`condition` without "x IS NOT NULL" for a column that is never empty (true of every row)."""
        if isinstance(condition, exp.Paren):
            inner = self.said_empty_never(condition.this)
            return condition if inner is condition.this else inner
        if isinstance(condition, exp.And):
            left, right = self.said_empty_never(condition.this), self.said_empty_never(condition.expression)
            if left is condition.this and right is condition.expression:
                return condition
            return right if left is None else left if right is None else exp.and_(left.copy(), right.copy(), wrap=True)
        if isinstance(condition, exp.Not) and isinstance(condition.this, exp.Is) and isinstance(condition.this.this, exp.Column) \
                and isinstance(condition.this.expression, exp.Null) and condition.this.this.name.casefold() in self.whole:
            return None
        return condition

    def leaf(self, figure: exp.Expression, own: exp.Expression | None = None, value: exp.Expression | None = None,
             rank: Decimal | None = None) -> tuple:
        own = self.said_empty_never(own)
        conditions = [c for c in (self.said_empty_never(self.where), own) if c is not None]
        alternatives = _alternatives(exp.and_(*(c.copy() for c in conditions), wrap=True)) if conditions else [[]]
        terms = _terms(alternatives, self.whole) if conditions else [(1, [])]
        if (len(alternatives) > 1 or len(terms) != 1) and not isinstance(figure, (exp.Count, exp.Sum)):
            raise _Not  # only counts and sums may be added and taken away
        if len(alternatives) > 1 and isinstance(figure, exp.Count) and isinstance(figure.this, exp.Distinct):
            raise _Not
        made = []
        for sign, found in terms:
            one = self.select.copy()
            groups = [*self.group, *([value] if value is not None else ())]
            one.set("expressions", [*(g.copy() for g in groups), figure.copy()])
            if value is not None:
                one.set("group", exp.Group(expressions=[g.copy() for g in groups]))
            one.set("where", exp.Where(this=exp.and_(*(c.copy() for c in found))) if found else None)
            one.set("order", None)
            one.set("limit", None)
            made.append((sign, compound._written(one)))  # noqa: SLF001
        said = own if own is not None else (self.where if self.special else None)
        if said is not None:
            said = self.said_empty_never(said)
        if own is not None and self.special:
            said = exp.and_(self.where.copy(), own.copy(), wrap=True)
        leaf = Leaf(tuple(made), own is not None, said.sql() if said is not None else "", rank)
        if leaf not in self.leaves:
            self.leaves.append(leaf)
        return ("leaf", self.leaves.index(leaf))

    def read(self, node: exp.Expression) -> tuple:
        node = _unwrapped(node)
        if isinstance(node, exp.Div) and (made := self.error_share(node)):
            return made
        if type(node) in _ARITHMETIC:
            return (_ARITHMETIC[type(node)], self.read(node.this), self.read(node.expression))
        if isinstance(node, exp.Literal) and not node.is_string:
            return ("num", Decimal(node.this))
        if isinstance(node, exp.Neg):
            return ("-", ("num", Decimal(0)), self.read(node.this))
        if found := _rank_of(node):
            return self.ranked(*found)
        if isinstance(node, _AGGREGATES):
            return self.aggregate(node)
        if isinstance(node, exp.Subquery):
            return self.other(node.this)
        raise _Not

    def ranked(self, node: exp.Expression, share: Decimal) -> tuple:
        """The rows counted by each value of the column: the middle of them is found from these counts."""
        inner = _unwrapped(node)
        column = self.column(inner)
        if column is None or column.per_row:
            raise _Not
        if column.nullable and column.name not in self.empties:
            self.empties.append(column.name)
        return self.leaf(exp.Count(this=exp.Star()), value=_derived("valueof_0_0", inner, inner), rank=share)

    def other(self, select: exp.Expression) -> tuple:
        """A figure of its own table and conditions, written as (SELECT ...): plan and actual kept in two tables."""
        if not isinstance(select, exp.Select) or select.args.get("from_") is None or len(select.expressions) != 1 \
                or any(select.args.get(key) for key in ("group", "having", "order", "limit", "distinct")) or self.group:
            raise _Not
        inner = _Reader(select, self.columns)
        inner.leaves = self.leaves
        made = inner.read(select.expressions[0])
        self.empties += [name for name in inner.empties if name not in self.empties]
        return made

    def error_share(self, node: exp.Div) -> tuple | None:
        """SUM(ABS(a - b)) / SUM(a): the base is the total of the same rows that have both figures."""
        above, below = _unwrapped(node.this), _unwrapped(node.expression)
        times = ("num", Decimal(1))
        if isinstance(above, exp.Mul):
            for factor, other in ((above.this, above.expression), (above.expression, above.this)):
                if compound._number(factor):  # noqa: SLF001
                    times, above = ("num", Decimal(compound._number(factor))), _unwrapped(other)  # noqa: SLF001
        if not (isinstance(above, exp.Sum) and isinstance(below, exp.Sum)):
            return None
        gap, base = _unwrapped(above.this), _unwrapped(below.this)
        if not (isinstance(gap, exp.Abs) and isinstance(_unwrapped(gap.this), exp.Sub) and isinstance(base, exp.Column)):
            return None
        ends = [_unwrapped(gap.this).this, _unwrapped(gap.this).expression]
        others = [e for e in ends if isinstance(e, exp.Column) and e.name.casefold() != base.name.casefold()]
        if len(others) != 1 or self.column(base) is None or self.column(others[0]) is None:
            return None
        top = self.aggregate(above)
        under = self.leaf(exp.Sum(this=_derived("paired", others[0], base)))
        made = ("/", top, under)
        return made if times[1] == 1 else ("*", times, made)

    def aggregate(self, node: exp.Expression) -> tuple:
        inner = _unwrapped(node.this)
        if isinstance(inner, exp.Case):
            return self.case(node, inner)
        if isinstance(node, exp.Sum) and isinstance(inner, exp.Abs):  # the size of the difference in each row
            pair = _unwrapped(inner.this)
            if not (isinstance(pair, exp.Sub) and self.column(pair.this) is not None
                    and self.column(pair.expression) is not None):
                raise _Not
            return self.leaf(exp.Sum(this=_derived("absgap", pair.this, pair.expression)))
        if isinstance(node, exp.Sum) and isinstance(inner, (exp.Add, exp.Sub)):  # several columns: each summed on its own
            left, right = exp.Sum(this=inner.this.copy()), exp.Sum(this=inner.expression.copy())
            return (_ARITHMETIC[type(inner)], self.aggregate(left), self.aggregate(right))
        if isinstance(node, exp.Sum) and isinstance(inner, exp.Mul):
            for factor, other in ((inner.this, inner.expression), (inner.expression, inner.this)):
                if compound._number(factor):  # noqa: SLF001
                    return ("*", ("num", Decimal(compound._number(factor))),  # noqa: SLF001
                            self.aggregate(exp.Sum(this=other.copy())))
            first, second = self.column(_unwrapped(inner.this)), self.column(_unwrapped(inner.expression))
            for share, base, a, b in ((first, second, inner.this, inner.expression),
                                      (second, first, inner.expression, inner.this)):
                if share is not None and base is not None and share.base and share.base == base.name.casefold():
                    return self.leaf(exp.Sum(this=_derived("times", a, b)))
        column = self.column(inner)
        if column is not None and isinstance(node, (exp.Sum, exp.Avg)):
            if column.per_row and isinstance(node, exp.Sum):
                raise _Not  # a result per row is never added up
            if column.nullable and column.name not in self.empties:
                self.empties.append(column.name)
            if isinstance(node, exp.Avg) and column.per_row and column.base:  # weighted by the confirmed base
                base = self.columns.get(column.base)
                if base is None:
                    raise _Not
                weight = exp.column(base.name, table=inner.table or None, quoted=True)
                return ("/", self.leaf(exp.Sum(this=_derived("times", inner, weight))),
                        self.leaf(exp.Sum(this=_derived("filled", inner, weight))))
            if isinstance(node, exp.Avg) and column.per_row:
                raise _Not
        return self.leaf(node.copy())

    def case(self, node: exp.Expression, case: exp.Case) -> tuple:
        """SUM/COUNT/AVG(CASE WHEN c THEN x [ELSE 0] END)."""
        if case.this is not None or len(case.args.get("ifs") or ()) != 1:
            raise _Not
        when, default = case.args["ifs"][0], case.args.get("default")
        then = _unwrapped(when.args["true"])
        nothing = default is None or isinstance(default, exp.Null)
        zero = not nothing and compound._number(default) == "0"  # noqa: SLF001
        star = exp.Count(this=exp.Star())
        if isinstance(node, exp.Count) and nothing and isinstance(then, (exp.Literal, exp.Column)):
            if isinstance(then, exp.Column):
                raise _Not
            return self.leaf(star, when.this)
        said = compound._number(then)  # noqa: SLF001
        if isinstance(node, exp.Sum) and (zero or nothing):
            if said:
                part = self.leaf(star, when.this)
                return part if said == "1" else ("*", ("num", Decimal(said)), part)
            if isinstance(then, exp.Column):
                return self.leaf(exp.Sum(this=then.copy()), when.this)
        if isinstance(node, exp.Avg) and zero and said:
            return ("/", ("*", ("num", Decimal(said)), self.leaf(star, when.this)), self.leaf(star))
        raise _Not


def _derived(kind: str, share: exp.Expression, base: exp.Expression) -> exp.Expression:
    ends = [share.copy(), base.copy()]
    for column in ends:  # a name may be a word of the language
        column.this.set("quoted", True)
    return exp.Anonymous(this="GM_GAP", expressions=[exp.column(kind), *ends])


def _leaf_of(tree: tuple, leaves: list[Leaf]) -> Leaf | None:
    if tree[0] == "leaf":
        return leaves[tree[1]]
    if tree[0] == "*":
        return next((found for side in tree[1:] if (found := _leaf_of(side, leaves)) is not None), None)
    return None


def _points(tree: tuple, leaves: list[Leaf]) -> bool:
    """A class of rows less another class: the figure is a difference in points, not a percentage."""
    if tree[0] == "-":
        one, two = _leaf_of(tree[1], leaves), _leaf_of(tree[2], leaves)
        if one is not None and two is not None and one.narrowed and two.narrowed:
            return True
        return _points(tree[1], leaves) or _points(tree[2], leaves)
    return tree[0] in "+*/" and (_points(tree[1], leaves) or _points(tree[2], leaves))


def _hundred(tree: tuple) -> bool:
    if tree[0] == "num":
        return tree[1] == 100
    return tree[0] in ("*", "/") and (_hundred(tree[1]) or _hundred(tree[2]))


def _divides(tree: tuple) -> bool:
    return tree[0] not in ("leaf", "num") and (tree[0] == "/" or _divides(tree[1]) or _divides(tree[2]))


def _bare_number(tree: exp.Expression, columns: Mapping[str, Any], flags: frozenset) -> bool:
    """"CASE WHEN booked THEN": a column that is no yes/no stands where a condition belongs. Read as "not 0" it would
    count something nobody asked for."""
    for case in tree.find_all(exp.If):
        said = [case.this]
        while said:
            node = said.pop()
            if isinstance(node, (exp.And, exp.Or, exp.Not, exp.Paren)):
                said += [side for side in (node.this, node.args.get("expression")) if side is not None]
            elif isinstance(node, exp.Column) and node.name.casefold() in columns and node.name.casefold() not in flags:
                return True
    return False


def take(sql: str, columns: Mapping[str, Any], flags: frozenset = frozenset()) -> Formula | None:
    """`columns`: lower-case name -> the card's column (name, nullable, per_row, base). None: a plain statement, or a form
    this can not calculate (the plain reader then says so)."""
    tree = compound._parse(sql)  # noqa: SLF001
    if not isinstance(tree, exp.Select) or tree.args.get("having") is not None or tree.args.get("distinct") is not None:
        return None
    if tree.args.get("from_") is None:  # only figures written as (SELECT ...), put together
        if any(tree.args.get(key) for key in ("where", "group", "order", "limit", "joins")) or not tree.find(exp.Subquery):
            return None
    elif isinstance(tree.args["from_"].this, exp.Subquery) or len(list(tree.find_all(exp.Select))) != 1:
        return None
    figures = [f for f in tree.expressions
               if f.find(*_AGGREGATES, exp.Median) is not None
               or any(_rank_of(n) or _mape_of(n) for n in f.find_all(exp.Anonymous))]
    if len(figures) != 1:
        return None
    figure = _unwrapped(figures[0])
    if _bare_number(tree, columns, flags):
        return Formula(("num", Decimal(0)), (), refused="CALC-NOT-THIS")
    if _mape_of(figure):
        return _mape(tree, figure, columns)
    window, figure = _window(tree, figure, columns)
    reader = _Reader(tree, columns)
    plain = isinstance(figure, _AGGREGATES)
    if plain and not reader.special and window is None:
        inner = _unwrapped(figure.this)
        column = reader.column(inner)
        two = isinstance(figure, exp.Sum) and isinstance(inner, (exp.Add, exp.Sub))
        weighted = isinstance(figure, exp.Avg) and column is not None and column.per_row and column.base
        if not (two or weighted or isinstance(inner, exp.Case)):
            return None
    try:
        made = reader.read(figure)
        if not reader.leaves or window is not None and not (
                figure is not None and isinstance(figure, (exp.Sum, exp.Count)) and len(reader.leaves) == 1):
            return None
        top, low = _ranking(tree, figures[0])
        if window is not None and top:
            return None
    except _Not:
        return None
    divides = _divides(made)
    percent = divides and _hundred(made) and not _points(made, reader.leaves)
    return Formula(made, tuple(reader.leaves), percent, top, low, tuple(reader.empties), window)


def _in_order(window: exp.Window) -> bool:
    """A window over the whole result in rising order, from the first row to this one: nothing that changes the figure."""
    said, spec = window.args.get("order"), window.args.get("spec")
    if window.args.get("partition_by") or said is None or any(o.args.get("desc") for o in said.expressions):
        return False
    return spec is None or str(spec.args.get("start")).upper() == "UNBOUNDED" \
        and str(spec.args.get("end")).upper().replace(" ", "") == "CURRENTROW"


def _window(select: exp.Select, figure: exp.Expression, columns: Mapping[str, Any]) -> tuple[int | None, exp.Expression]:
    """RUNNING_TOTAL(figure) or ROLLING_AVG(figure, n) of figures by day, week or month."""
    if isinstance(figure, exp.Window) and _in_order(figure):  # "OVER (ORDER BY the period)" says what the two words say
        figure = figure.this
    if not isinstance(figure, exp.Anonymous) or str(figure.this).upper() not in ("RUNNING_TOTAL", "ROLLING_AVG"):
        return None, figure
    running, said = str(figure.this).upper() == "RUNNING_TOTAL", figure.expressions
    group = select.args.get("group")
    if group and len(group.expressions) == 1 and isinstance(group.expressions[0], exp.Column):  # grouped by the date itself
        date = columns.get(group.expressions[0].name.casefold())
        if date is not None and date.date:
            day = _derived("dayof_0_0", group.expressions[0], group.expressions[0])
            for item in list(select.expressions):
                if isinstance(item, exp.Column) and item.name.casefold() == date.name.casefold():
                    item.replace(day.copy())
            group.set("expressions", [day])
            select.set("order", None)
    pieces = [g for g in (group.expressions if group else ()) if isinstance(g, exp.Anonymous) and str(g.this) == mg.GAP
              and g.expressions[0].name.split("_")[0] in ("dayof", "weekof", "monthof")]
    if len(said) != (1 if running else 2) or len(pieces) != 1 or len(group.expressions) != 1:
        return None, figure
    size = 0 if running else compound._number(said[1])  # noqa: SLF001
    if not running and (not size or not size.isdigit() or int(size) < 2):
        return None, figure
    return int(size), _unwrapped(said[0])


def windowed(rows: list, window: int, piece: str) -> tuple[list, int]:
    """(rows, how many periods have no figure): a rolling window that misses a period is never averaged over fewer."""
    ordered = sorted(rows, key=lambda row: row[0])
    if not window:
        total, made = Decimal(0), []
        for labels, value in ordered:
            total += value
            made.append((labels, total))
        return made, 0
    found = {_dt.date.fromisoformat(labels[0]): value for labels, value in ordered}
    if piece == "dayof" and _monthly(found):  # figures kept by month, written as the first day of each
        piece = "monthof"

    def back(day: _dt.date, steps: int) -> _dt.date:
        if piece == "monthof":
            index = day.year * 12 + day.month - 1 - steps
            return _dt.date(index // 12, index % 12 + 1, 1)
        return day - _dt.timedelta(days=steps * (7 if piece == "weekof" else 1))

    made = []
    for labels, _value in ordered:
        day = _dt.date.fromisoformat(labels[0])
        values = [found.get(back(day, n)) for n in range(window)]
        if all(v is not None for v in values):
            made.append((labels, sum(values, Decimal(0)) / window))
    return made, len(ordered) - len(made)


def _monthly(days: Any) -> bool:
    return len(days) > 1 and all(day.day == 1 for day in days)


def _ranking(select: exp.Select, figure: exp.Expression) -> tuple[int, bool]:
    order, limit = select.args.get("order"), select.args.get("limit")
    if order is None:
        if limit is not None:
            raise _Not
        return 0, False
    if limit is None:
        return 0, False  # the order of a whole result changes no number
    first = order.expressions[0]
    by = first.this
    named = figure.alias.casefold() if isinstance(figure, exp.Alias) else ""
    said = limit.expression
    ranked = isinstance(by, exp.Column) and by.name.casefold() == named or \
        by.sql() == (figure.this if isinstance(figure, exp.Alias) else figure).sql()
    if not ranked or len(order.expressions) != 1 or not isinstance(said, exp.Literal) or not str(said.this).isdigit():
        raise _Not
    return int(said.this), not first.args.get("desc")


def point_of(counts: Mapping[Decimal, Decimal], share: Decimal) -> Decimal:
    """The value below which `share` per cent of the rows lie, between two rows in a straight line (as MEDIAN and
    PERCENTILE.INC of a spreadsheet). `counts`: {value: how many rows hold it}."""
    ordered = sorted((value, int(n)) for value, n in counts.items() if n > 0)
    place = (sum(n for _, n in ordered) - 1) * share / 100
    low = int(place)

    def at(position: int) -> Decimal:
        seen = 0
        for value, n in ordered:
            seen += n
            if position < seen:
                return value
        return ordered[-1][0]

    return at(low) + (at(low + 1) - at(low)) * (place - low) if place != low else at(low)


def _ranked(found: Mapping[tuple, Decimal], share: Decimal) -> dict[tuple, Decimal]:
    """{group labels: the point} from {(*group labels, value in letters): rows}. A row without a value is left out."""
    back = {letter: written for written, letter in mg.VALUE_LETTERS.items()}
    groups: dict[tuple, dict[Decimal, Decimal]] = {}
    for labels, n in found.items():
        said = str(labels[-1])
        if said != mg.NO_VALUE and n > 0:
            value = Decimal(said.translate(back))
            counts = groups.setdefault(labels[:-1], {})
            counts[value] = counts.get(value, Decimal(0)) + n
    return {labels: point_of(counts, share) for labels, counts in groups.items()}


def value_of(tree: tuple, values: list[dict], labels: tuple, leaves: tuple[Leaf, ...]) -> Decimal | None:
    """None: a part has no value for these labels, or a divisor is zero."""
    kind = tree[0]
    if kind == "num":
        return tree[1]
    if kind == "leaf":
        found = values[tree[1]].get(labels)
        return Decimal(0) if found is None and leaves[tree[1]].narrowed else found
    one, two = (value_of(side, values, labels, leaves) for side in tree[1:])
    if one is None or two is None or kind == "/" and not two:
        return None
    return one + two if kind == "+" else one - two if kind == "-" else one * two if kind == "*" else one / two


# ---- the chat ----------------------------------------------------------------------------------------------------------------

def figures(way: Any, reading: Any, principal_id: str) -> tuple[Any, tuple]:
    """(the answer, its rows): every part through the guarded calculation, then the arithmetic."""
    from dataclasses import replace

    from autorag.engine import answer_engine as ae

    e, formula = way.engine, reading.formula
    access = e._ask_back._access(principal_id)  # noqa: SLF001
    before = e._store.active_generation()  # noqa: SLF001
    values: list[dict] = []
    last = None
    resources: list[str] = []
    for leaf, terms in zip(formula.leaves, reading.parts):  # per leaf: (sign, [(form, joins), ...] added together)
        total: dict[tuple, Decimal] = {}
        for sign, adds in terms:
            for form, joins in adds:
                e._tls.catalogue, e._tls.cut = None, False  # noqa: SLF001
                got = e.calculate(form, principal_id, joins)
                if got.answer.message_id and got.answer.message_id != ae.MSG_NO_DATA:
                    return got.answer, ()
                if getattr(e._tls, "cut", False):  # noqa: SLF001 - a part that is not shown whole is never calculated with
                    return way._refuse(principal_id, "CAT-REFUSE-TOO-MANY"), ()  # noqa: SLF001
                if got.answer.message_id:
                    continue
                last = got.answer
                resources += got.answer.resources
                for labels, value in got.rows:
                    if value is not None:
                        total[tuple(labels)] = total.get(tuple(labels), Decimal(0)) + sign * av.exact_number(value)
        values.append(total if leaf.rank is None else _ranked(total, leaf.rank))
    after = e._store.active_generation()  # noqa: SLF001
    if access != e._ask_back._access(principal_id) or (before != after  # noqa: SLF001
                                                      and not e._store.only_words_since(before, after)):  # noqa: SLF001
        return way._refuse(principal_id, "PLAN-SAY-CHANGED"), ()  # noqa: SLF001
    if last is None:
        return way._refuse(principal_id, "CALC-NOTHING"), ()  # noqa: SLF001
    every = sorted({labels for found in values for labels in found}) or [()]
    rows, without = [], []
    for labels in every:
        value = value_of(formula.tree, values, labels, formula.leaves)
        if value is None:
            without.append(", ".join(labels))
        else:
            rows.append((labels, value))
    short = 0
    if formula.window is not None:
        split = list(reading.form.get("split") or ())
        if len(split) != 1:
            return way._refuse(principal_id, "CALC-NOT-THIS"), ()  # noqa: SLF001
        rows, short = windowed(rows, formula.window, shapes.piece_of(split[0]))
    if not rows:
        return way._refuse(principal_id, "CALC-NO-BASE"), ()  # noqa: SLF001
    zeros = int(sum(values[formula.left_out].values(), Decimal(0))) if formula.left_out is not None else 0
    rows = ae.cg_top(rows, formula.top, lambda row: row[1], formula.low)
    settings = av.VerifierSettings.from_config(e._config)  # noqa: SLF001
    whole = all(value == value.to_integral_value() for _, value in rows)
    shown = e._combined(last, rows, None if whole else settings.display_percent_decimals, percent=formula.percent)  # noqa: SLF001
    shown = replace_resources(shown, resources)
    if without and without != [""]:
        shown = ae._noted(shown, ae.AnswerNote("calc_no_base", (("groups", "; ".join(without)),), "CALC-NOTE-NO-BASE"))  # noqa: SLF001
    if short:
        note = ae.AnswerNote("calc_window", (("count", short), ("size", formula.window)), "CALC-NOTE-WINDOW")
        shown = ae._noted(shown, note)  # noqa: SLF001
    if formula.mape:  # what is said about the three sums behind it is not said about the figure
        kept = tuple(n for n in shown.answer_notes if n.message_id not in (ae.MSG_INPUT_EMPTY, ae.MSG_UNDATED_PART, "MEA-DEF-NOTE"))
        shown = replace(shown, answer_notes=kept, note_texts=ae.note_sentences(kept))
        note = ae.AnswerNote("calc_mape", (("count", zeros), ("actual", formula.mape[0])), "CALC-NOTE-MAPE")
        shown = ae._noted(shown, note)  # noqa: SLF001
    if formula.empties:
        note = ae.AnswerNote("calc_empty", (("columns", ", ".join(formula.empties)),), "CALC-NOTE-EMPTY")
        shown = ae._noted(shown, note)  # noqa: SLF001
    return shown, tuple(rows)


def replace_resources(answer: Any, resources: list[str]) -> Any:
    """The answer names every table and column of every part: a right taken away later hides it in the history too."""
    from dataclasses import replace

    return replace(answer, resources=tuple(dict.fromkeys([*answer.resources, *resources])))


def words(tree: tuple, said: list[str]) -> str:
    kind = tree[0]
    if kind == "num":
        return str(tree[1].normalize() if tree[1] != tree[1].to_integral_value() else int(tree[1]))
    if kind == "leaf":
        return f"[{said[tree[1]]}]"
    if kind == "*" and ("num", Decimal(1)) in tree[1:]:
        return words(tree[2] if tree[1] == ("num", Decimal(1)) else tree[1], said)
    sign = {"+": "+", "-": "\u2212", "*": "\u00d7", "/": "\u00f7"}[kind]
    sides = [f"({words(side, said)})" if side[0] in ("+", "-") else words(side, said) for side in tree[1:]]
    return f"{sides[0]} {sign} {sides[1]}"


def offer(way: Any, layer: Any, question: str, principal_id: str, key: tuple[str, str], formula: Formula,
          parts: list, reply: str, confirmed: Mapping[str, Any] | None) -> Any:
    """One reading of the calculation, said part by part; at once only when nothing in it was assumed."""
    from autorag.engine import catalogue as cg
    from autorag.engine import confirm_way, question_plan as qp

    e = way.engine
    said, marks, lost, forms, joins_of = [], [], [], [], ()
    for leaf, terms in zip(formula.leaves, parts):
        for _sign, adds in terms:
            for form, joins in adds:
                e._tls.catalogue = layer.catalogue  # noqa: SLF001
                try:
                    plan = cg.read_plan(form)
                    e._plan_rights(layer.catalogue, plan, principal_id)  # noqa: SLF001
                    cg.prepare(layer.catalogue, plan, operation_words=plan.operation)
                except cg.Refused:
                    e._tls.catalogue = None  # noqa: SLF001
                    return e.calculate(form, principal_id, joins).answer  # the true reason
                forms.append(form)
                plain = _without_gaps(form)
                if leaf.rank is not None:  # what was assumed is the column the middle is of, never "that rows are counted"
                    column, rest = _rank_form(form)
                    plain = {**rest, "column": column, "operation": gm.OP_AVG}
                marks += [m for m in confirm_way.assumed(layer, plain, confirmed, left_out=False)]
                lost.append({(word, what) for word, _kind, what in confirm_way.unused(layer, plain)
                             if not (leaf.rank is not None and word.isdigit() and Decimal(word) == leaf.rank)})
                joins_of = joins_of or tuple(joins)
        if not terms:
            said.append(get_message("CALC-NO-ROWS", where=leaf.where))
            continue
        first = _without_gaps(terms[0][1][0][0])
        if leaf.rank is not None:
            column, rest = _rank_form(terms[0][1][0][0])
            name = layer.raw[column].name
            what = get_message("CALC-MEDIAN", name=name) if leaf.rank == 50 \
                else get_message("CALC-PERCENTILE", name=name, share=f"{leaf.rank.normalize():f}")
            if leaf.where:
                rest = {**rest, "filters": []}
            rows = qp.plan_words(rest, shapes.said_entries(layer.entries, rest))
            what = get_message("CALC-RANK-OF", what=what, rows=rows)
            said.append(get_message("CALC-ONLY", what=what, where=_readable(layer, leaf.where)) if leaf.where else what)
        elif (made := shapes._GAP.fullmatch(str(terms[0][1][0][0]["column"]))) and made["kind"] in shapes.MADE:  # noqa: SLF001
            names = {end: layer.raw[f"{made['table']}.{made[end]}"].name for end in ("start", "end")}
            key_ = f"CALC-{made['kind'].upper()}"
            said.append(get_message("CALC-ONLY", what=get_message(key_, share=names["start"], base=names["end"]),
                                    where=_readable(layer, leaf.where)) if leaf.where
                        else get_message(key_, share=names["start"], base=names["end"]))
        elif leaf.where:
            first = {**first, "filters": []}
            said.append(get_message("CALC-ONLY", what=qp.plan_words(first, shapes.said_entries(layer.entries, first)), where=_readable(layer, leaf.where)))
        else:
            said.append(qp.plan_words(first, shapes.said_entries(layer.entries, first)))
    if not forms:
        return way._refuse(principal_id, "CALC-NOTHING")  # noqa: SLF001
    named = {w for name in formula.mape for w in gm.words_of(name.casefold())} | {name.casefold() for name in formula.mape}
    for word, what in sorted(lost[0].intersection(*lost[1:]), key=str):
        if set(str(word).casefold().split()) <= named:  # a word of the two columns the percentage error is made of
            continue
        marks.append(get_message("CONFIRM-M-UNUSED", word=word))
    made_of = words(formula.tree, said)
    if formula.mape:  # said as what it is, never as its three sums
        rest = {**_without_gaps(forms[0]), "operation": gm.ROWS, "column": layer.table_of(_without_gaps(forms[0])["column"])}
        made_of = get_message("CALC-MAPE", actual=formula.mape[0], plan=formula.mape[1],
                              rows=qp.plan_words(rest, shapes.said_entries(layer.entries, rest)))
    sentence = get_message("CALC-SAY", formula=made_of) if formula.window is None else \
        get_message("CALC-RUNNING", formula=made_of) if not formula.window else \
        get_message("CALC-ROLLING", formula=made_of, size=formula.window)
    if formula.percent and not formula.mape:
        sentence += " " + get_message("CALC-PERCENT")
    if formula.top:
        sentence += ", " + get_message("PLAN-SAY-BOTTOM" if formula.low else "PLAN-SAY-TOP", top=formula.top)
    sentence += f" ({layer.row_words(layer.table_of(_without_gaps(forms[0])['column']))})"
    marks = tuple(dict.fromkeys(marks))
    if marks:
        sentence = f"{sentence}. {get_message('CONFIRM-ASSUMED', what='; '.join(marks))}"
    reading = confirm_way.Reading(forms[0], joins_of, sentence, marks, CALC, tuple(parts), formula.top, formula.low, formula)
    if not marks and way._on("confirm_at_once"):  # noqa: SLF001
        return way._figure(principal_id, key, question, reading, reply)  # noqa: SLF001
    return way._buttons(principal_id, key, question, [reading], reply, get_message("CONFIRM-ASK"),  # noqa: SLF001
                        not confirm_way.other_date(layer, reading.form))


def _rank_form(form: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """(the column the middle is taken of, the plan without the grouping by its own values)."""
    split, column = [], ""
    for name in form.get("split") or ():
        if shapes.piece_of(name) == shapes.VALUE:
            found = shapes._GAP.fullmatch(str(name))  # noqa: SLF001
            column = f"{found['table']}.{found['start']}"
        else:
            split.append(name)
    return column, {**form, "split": split}


def _without_gaps(form: Mapping[str, Any]) -> dict[str, Any]:
    """The form as words are made of it: a column made from two is said by its first one."""
    found = shapes._GAP.fullmatch(str(form["column"]))  # noqa: SLF001
    if not found or found["kind"] not in shapes.MADE:
        return dict(form)
    column = found["start" if found["kind"] in ("times", "absgap", "ape", "apen", "apez") else "end"]
    return {**form, "column": f"{found['table']}.{column}"}


def _readable(layer: Any, where: str) -> str:
    """The condition as written, with the columns called by their names and the words of the language for and, or, not."""
    tree = compound.sqlglot.parse_one(where, read="sqlite")
    names = {entry["id"].rsplit(".", 1)[-1].casefold(): entry.get("name") for entry in layer.entries if "id" in entry}
    for column in list(tree.find_all(exp.Column)):
        name = names.get(column.name.casefold()) or column.name
        column.replace(exp.column(exp.to_identifier(str(name), quoted=False)))
    return tree.sql(dialect="sqlite")


def days_named(reading: Any, rows: tuple, answer: Any, service: Any) -> Any:
    """Grouped by day: the days of the period without any row are named, never left out without a word."""
    from autorag.engine import answer_engine as ae

    split = list(reading.form.get("split") or ())
    if answer.message_id or reading.top or len(split) != 1 or shapes.piece_of(split[0]) != "dayof" or not rows:
        return answer
    try:
        found = {_dt.date.fromisoformat(str(labels[0])) for labels, _ in rows}
    except ValueError:
        return answer
    if _monthly(found):
        return answer
    first, last = min(found), max(found)
    if reading.form.get("from"):  # the period asked for, its end not included
        first, last = (_dt.date.fromisoformat(str(reading.form["from"])[:10]),
                       _dt.date.fromisoformat(str(reading.form["to"])[:10]) - _dt.timedelta(days=1))
    missing = [first + _dt.timedelta(days=n) for n in range((last - first).days + 1)]
    missing = [day for day in missing if day not in found]
    if not missing:
        return answer
    most = int(service.engine_setting("generated_measures", "named_days"))
    said = ", ".join(day.isoformat() for day in missing[:most]) + (f" (+{len(missing) - most})" if len(missing) > most else "")
    return ae._noted(answer, ae.AnswerNote("calc_missing_days", (("days", said),), "CALC-NOTE-MISSING-DAYS"))  # noqa: SLF001
