"""WO-G3-KNOW S5b test support: a seeded random formula generator and an INDEPENDENT reference evaluator for the metric guards.

The generator builds small formula trees (columns, numbers, + - * /, CASE WHEN <condition> THEN sub ELSE 0 END, ABS / COALESCE /
NULLIF / CAST of a sub-tree, SUM / AVG / MIN / MAX / COUNT of a sub-tree) with the standard library `random.Random` only. A CASE
condition is either `<measure> > 0` or a test of the dimension `region` (`=`, `<>`, `IN`). The evaluator reads the same tree over
plain Python rows (each row has the measures a, b, c and the label of its region) and applies the documented meaning
(SEMANTIC_CONTRACT 10.5) with standard SQL NULL rules:

* an aggregate skips NULLs; SUM / AVG / MIN / MAX of nothing is NULL; COUNT of nothing is 0;
* a piece of the formula that is outside every aggregate and has no division is summed over the rows;
* a division outside every aggregate is a ratio of totals (total of the top over total of the bottom), never a sum of row ratios;
  it is only defined directly under + - * / (a bare division under CASE, a comparison, ABS, COALESCE, NULLIF or CAST has no
  defined meaning: the guards must refuse it); a division by zero or by NULL is NULL;
* a CASE that also holds an aggregate is read once per group: whatever it reads outside the aggregates has one value only if it is
  the dimension the request groups by. A measure there, or the dimension when the request does not group by it, has no defined
  meaning (the guards must refuse: SQL Server rejects it, SQLite would read an arbitrary row);
* a nested aggregate, SUM / AVG / MIN / MAX of a row ratio, and a piece with no column at all have no defined meaning either
  (`UNDEFINED`: the guards must refuse);
* an aggregate that reads only the dimension (no measure) is an aggregate over the dimension's own table: the contract of this
  property does not cover it (`UNSPECIFIED`: refused or planned, but never a crash).

This module shares no code with `autorag.engine.metric_guards` (or the formula checker) on purpose: it is the second opinion.
"""

from __future__ import annotations

import random
from typing import Any

Tree = tuple  # ("col", id) | ("num", text) | ("bin", op, l, r) | ("case", cond, sub) | ("fn", NAME, sub, number_text|None) | ("agg", NAME, sub)
# a condition is ("gt", measure_id) | ("eq", label) | ("ne", label) | ("in", (label, ...)) -- the last three read the dimension `region`

MEASURES = ("a", "b", "c")
LABELS = ("N", "S")
AGGREGATES = ("SUM", "AVG", "MIN", "MAX", "COUNT")
UNDEFINED = object()  # the contract gives this tree no meaning: a plan for it must be a refusal
UNSPECIFIED = object()  # outside what this property specifies: any outcome except a crash
NOT_GROUPED = object()  # the request does not group by region


class _Undefined(Exception):
    pass


class _Unspecified(Exception):
    pass


# ------------------------------------------------------------------------------------------------ generator

def _condition(rng: random.Random) -> tuple:
    kind = rng.choices(["gt", "eq", "ne", "in"], weights=[25, 35, 20, 20])[0]
    if kind == "gt":
        return ("gt", rng.choice(MEASURES))
    if kind == "in":
        return ("in", tuple(rng.sample(LABELS, rng.randint(1, 2))))
    return (kind, rng.choice(LABELS))


def generate(rng: random.Random, depth: int = 3, *, in_agg: bool = False) -> Tree:
    """A random tree at most `depth` levels deep. Nested aggregates are rare (they are refused by design, and still worth testing)."""
    if depth <= 0 or rng.random() < 0.12:
        if rng.random() < 0.25:
            return ("num", rng.choice(["0", "1", "2", "3", "2.5"]))
        return ("col", rng.choice(MEASURES))
    kind = rng.choices(["bin", "case", "fn", "agg"], weights=[36, 18, 16, 30 if not in_agg else 1])[0]
    if kind == "bin":
        op = rng.choices(["+", "-", "*", "/"], weights=[20, 15, 15, 50])[0]
        return ("bin", op, generate(rng, depth - 1, in_agg=in_agg), generate(rng, depth - 1, in_agg=in_agg))
    if kind == "case":
        return ("case", _condition(rng), generate(rng, depth - 1, in_agg=in_agg))
    if kind == "fn":
        name = rng.choice(["ABS", "COALESCE", "NULLIF", "CAST"])
        number = rng.choice(["0", "1", "2"]) if name in {"COALESCE", "NULLIF"} else None
        return ("fn", name, generate(rng, depth - 1, in_agg=in_agg), number)
    return ("agg", rng.choice(AGGREGATES), generate(rng, depth - 1, in_agg=True))


def _render_condition(cond: tuple) -> str:
    if cond[0] == "gt":
        return f"{cond[1]} > 0"
    if cond[0] == "eq":
        return f"region = '{cond[1]}'"
    if cond[0] == "ne":
        return f"region <> '{cond[1]}'"
    return "region IN (" + ", ".join(f"'{label}'" for label in cond[1]) + ")"


def render(tree: Tree) -> str:
    kind = tree[0]
    if kind in {"col", "num"}:
        return tree[1]
    if kind == "bin":
        return f"({render(tree[2])} {tree[1]} {render(tree[3])})"
    if kind == "case":
        return f"CASE WHEN {_render_condition(tree[1])} THEN {render(tree[2])} ELSE 0 END"
    if kind == "fn":
        inner = render(tree[2])
        if tree[1] == "CAST":
            return f"CAST({inner} AS DOUBLE)"
        return f"{tree[1]}({inner})" if tree[3] is None else f"{tree[1]}({inner}, {tree[3]})"
    return f"{tree[1]}({render(tree[2])})"


def random_rows(rng: random.Random, groups: tuple[str | None, ...] = ("N", "S", None)) -> list[dict[str, Any]]:
    """1-7 rows; every measure may be NULL or zero; `group` is the label of the row's region (None = no region)."""
    values = [None, 0, 1, 2, 3, 5, 8, -2, -4]
    return [
        {"a": rng.choice(values), "b": rng.choice(values), "c": rng.choice(values), "group": rng.choice(groups)}
        for _ in range(rng.randint(1, 7))
    ]


# ------------------------------------------------------------------------------------------------ evaluator

def evaluate(tree: Tree, rows: list[dict[str, Any]], label: Any = NOT_GROUPED) -> Any:
    """The value of the formula over `rows`, `UNDEFINED` or `UNSPECIFIED`. `label` is the region of the group these rows form, or
    NOT_GROUPED when the request does not group by region."""
    try:
        return _total(tree, rows, True, label)
    except _Undefined:
        return UNDEFINED
    except _Unspecified:
        return UNSPECIFIED


def evaluate_by_group(tree: Tree, rows: list[dict[str, Any]]) -> dict[Any, Any] | object:
    """One value per distinct `group` label (None is a group of its own), or `UNDEFINED` / `UNSPECIFIED`."""
    out: dict[Any, Any] = {}
    for label in {r["group"] for r in rows}:
        value = evaluate(tree, [r for r in rows if r["group"] == label], label)
        if value is UNDEFINED or value is UNSPECIFIED:
            return value
        out[label] = value
    return out


def _has(tree: Tree, kind: str) -> bool:
    if tree[0] == kind or (kind == "div" and tree[0] == "bin" and tree[1] == "/"):
        return True
    return any(_has(part, kind) for part in tree[1:] if isinstance(part, tuple) and part and part[0] in _KINDS)


_KINDS = frozenset({"col", "num", "bin", "case", "fn", "agg"})


def _measures(tree: Tree) -> bool:
    """Does the tree read a measure anywhere (a column, or a measure condition)?"""
    if tree[0] == "col" or (tree[0] == "case" and tree[1][0] == "gt"):
        return True
    return any(_measures(part) for part in tree[1:] if isinstance(part, tuple) and part and part[0] in _KINDS)


def _dimension(tree: Tree) -> bool:
    if tree[0] == "case" and tree[1][0] != "gt":
        return True
    return any(_dimension(part) for part in tree[1:] if isinstance(part, tuple) and part and part[0] in _KINDS)


def _number(text: str) -> float | int:
    return float(text) if "." in text else int(text)


def _nothing_to_read(tree: Tree) -> None:
    """A piece that reads no measure: constants alone have no table (undefined); a dimension alone is unspecified here."""
    raise _Unspecified() if _dimension(tree) else _Undefined()


def _total(tree: Tree, rows: list[dict[str, Any]], top: bool, label: Any) -> Any:
    """The value of `tree` over all `rows`. `top` is true while only + - * / sit between the root and this node."""
    kind = tree[0]
    if kind == "num":
        return _number(tree[1])
    if kind == "agg":
        return _aggregate(tree, rows)
    has_aggregate = _has(tree, "agg")
    has_division = _has(tree, "div")
    if not has_aggregate and not has_division:
        if not _measures(tree):
            _nothing_to_read(tree)
        return _sum([_row(tree, row) for row in rows])
    if kind == "bin":
        if tree[1] == "/" and not has_aggregate and not top:
            raise _Undefined()  # a bare division below CASE / a function: no ratio of totals exists
        if tree[1] in {"+", "*"}:
            # + and * are associative: a chain `x + y + z` is a list of terms, each read on its own (outside the first branch above)
            values = [_total(term, rows, top, label) for term in _chain(tree, tree[1])]
            out = values[0]
            for value in values[1:]:
                out = _binary(tree[1], out, value)
            return out
        return _binary(tree[1], _total(tree[2], rows, top, label), _total(tree[3], rows, top, label))
    if kind == "fn" and has_aggregate:
        return _function(tree, _total(tree[2], rows, False, label))
    if kind == "case" and has_aggregate:
        return _case_scalar(tree, rows, label)
    raise _Undefined()  # a bare division below a function / CASE


def _chain(tree: Tree, op: str) -> list[Tree]:
    if tree[0] == "bin" and tree[1] == op:
        return [*_chain(tree[2], op), *_chain(tree[3], op)]
    return [tree]


def _case_scalar(tree: Tree, rows: list[dict[str, Any]], label: Any) -> Any:
    """A CASE that holds an aggregate is not summed: it is read once, for the group. Everything in it outside the aggregates must
    be a constant or the grouped dimension; the branch not taken is still checked."""
    cond = tree[1]
    if cond[0] == "gt" or label is NOT_GROUPED:
        raise _Undefined()  # a measure, or an ungrouped dimension, outside every aggregate
    chosen = _scalar(tree[2], rows, label)
    return chosen if _holds(cond, label) else 0


def _scalar(tree: Tree, rows: list[dict[str, Any]], label: Any) -> Any:
    """A piece of a CASE branch that is not lifted: constants, aggregates, arithmetic and functions of them, nested CASEs."""
    kind = tree[0]
    if kind == "num":
        return _number(tree[1])
    if kind == "agg":
        return _aggregate(tree, rows)
    if kind == "col":
        raise _Undefined()  # a bare measure inside a CASE that holds an aggregate
    if kind == "case":
        return _case_scalar(tree, rows, label)
    if kind == "fn":
        return _function(tree, _scalar(tree[2], rows, label))
    if tree[1] == "/" and not (_has(tree[2], "agg") or _has(tree[3], "agg")):
        raise _Undefined()  # a bare division below CASE
    return _binary(tree[1], _scalar(tree[2], rows, label), _scalar(tree[3], rows, label))


def _holds(cond: tuple, label: Any) -> bool:
    if label is None:
        return False  # NULL = 'N' is not true
    if cond[0] == "eq":
        return label == cond[1]
    if cond[0] == "ne":
        return label != cond[1]
    return label in cond[1]


def _aggregate(tree: Tree, rows: list[dict[str, Any]]) -> Any:
    inner = tree[2]
    if _has(inner, "agg"):
        raise _Undefined()  # nested aggregate
    if not _measures(inner):
        _nothing_to_read(inner)
    if _has(inner, "div") and tree[1] != "COUNT":
        raise _Undefined()  # SUM / AVG / MIN / MAX of row ratios: never a ratio of totals
    values = [v for v in (_row(inner, row) for row in rows) if v is not None]
    name = tree[1]
    if name == "COUNT":
        return len(values)
    if not values:
        return None
    if name == "SUM":
        return sum(values)
    if name == "AVG":
        return sum(values) / len(values)
    return min(values) if name == "MIN" else max(values)


def _sum(values: list[Any]) -> Any:
    kept = [v for v in values if v is not None]
    return sum(kept) if kept else None


def _binary(op: str, left: Any, right: Any) -> Any:
    if left is None or right is None:
        return None
    if op == "+":
        return left + right
    if op == "-":
        return left - right
    if op == "*":
        return left * right
    return None if right == 0 else float(left) / float(right)


def _function(tree: Tree, value: Any) -> Any:
    name, number = tree[1], tree[3]
    if name == "COALESCE":
        return value if value is not None else _number(number)
    if name == "NULLIF":
        return None if value == _number(number) else value
    if value is None:
        return None
    return abs(value) if name == "ABS" else float(value)


def _row(tree: Tree, row: dict[str, Any]) -> Any:
    """The value of a piece of the formula on one row."""
    kind = tree[0]
    if kind == "num":
        return _number(tree[1])
    if kind == "col":
        return row[tree[1]]
    if kind == "bin":
        return _binary(tree[1], _row(tree[2], row), _row(tree[3], row))
    if kind == "case":
        cond = tree[1]
        if cond[0] == "gt":
            flag = row[cond[1]]
            taken = flag is not None and flag > 0
        else:
            taken = _holds(cond, row["group"])
        return _row(tree[2], row) if taken else 0
    if kind == "fn":
        return _function(tree, _row(tree[2], row))
    raise _Undefined()
