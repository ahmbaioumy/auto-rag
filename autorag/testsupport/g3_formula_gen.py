"""WO-G3-KNOW S5b test support: a seeded random formula generator and an INDEPENDENT reference evaluator for the metric guards.

The generator builds small formula trees (columns, numbers, + - * /, CASE WHEN col > 0 THEN sub ELSE 0 END, ABS / COALESCE / NULLIF /
CAST of a sub-tree, SUM / AVG / MIN / MAX / COUNT of a sub-tree) with the standard library `random.Random` only. The evaluator reads
the same tree over plain Python rows and applies the documented meaning (SEMANTIC_CONTRACT 10.5) with standard SQL NULL rules:

* an aggregate skips NULLs; SUM / AVG / MIN / MAX of nothing is NULL; COUNT of nothing is 0;
* a piece of the formula that is outside every aggregate and has no division is summed over the rows;
* a division outside every aggregate is a ratio of totals (total of the top over total of the bottom), never a sum of row ratios;
  it is only defined directly under + - * / (a bare division under CASE, a comparison, ABS, COALESCE, NULLIF or CAST has no
  defined meaning: the guards must refuse it); a division by zero or by NULL is NULL;
* a CASE that also holds an aggregate, a nested aggregate, SUM / AVG / MIN / MAX of a row ratio, and a piece with no column at all
  have no defined meaning either (`UNDEFINED`: the guards must refuse).

This module shares no code with `autorag.engine.metric_guards` (or the formula checker) on purpose: it is the second opinion.
"""

from __future__ import annotations

import random
from typing import Any

Tree = tuple  # ("col", id) | ("num", text) | ("bin", op, left, right) | ("case", id, sub) | ("fn", NAME, sub, number_text|None) | ("agg", NAME, sub)

MEASURES = ("a", "b", "c")
AGGREGATES = ("SUM", "AVG", "MIN", "MAX", "COUNT")
UNDEFINED = object()  # the contract gives this tree no meaning: a plan for it must be a refusal


class _Undefined(Exception):
    pass


# ------------------------------------------------------------------------------------------------ generator

def generate(rng: random.Random, depth: int = 3, *, in_agg: bool = False) -> Tree:
    """A random tree at most `depth` levels deep. Nested aggregates are rare (they are refused by design, and still worth testing)."""
    if depth <= 0 or rng.random() < 0.12:
        if rng.random() < 0.25:
            return ("num", rng.choice(["0", "1", "2", "3", "2.5"]))
        return ("col", rng.choice(MEASURES))
    kind = rng.choices(["bin", "case", "fn", "agg"], weights=[38, 10, 17, 35 if not in_agg else 1])[0]
    if kind == "bin":
        op = rng.choices(["+", "-", "*", "/"], weights=[20, 15, 15, 50])[0]
        return ("bin", op, generate(rng, depth - 1, in_agg=in_agg), generate(rng, depth - 1, in_agg=in_agg))
    if kind == "case":
        return ("case", rng.choice(MEASURES), generate(rng, depth - 1, in_agg=in_agg))
    if kind == "fn":
        name = rng.choice(["ABS", "COALESCE", "NULLIF", "CAST"])
        number = rng.choice(["0", "1", "2"]) if name in {"COALESCE", "NULLIF"} else None
        return ("fn", name, generate(rng, depth - 1, in_agg=in_agg), number)
    return ("agg", rng.choice(AGGREGATES), generate(rng, depth - 1, in_agg=True))


def render(tree: Tree) -> str:
    kind = tree[0]
    if kind in {"col", "num"}:
        return tree[1]
    if kind == "bin":
        return f"({render(tree[2])} {tree[1]} {render(tree[3])})"
    if kind == "case":
        return f"CASE WHEN {tree[1]} > 0 THEN {render(tree[2])} ELSE 0 END"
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

def evaluate(tree: Tree, rows: list[dict[str, Any]]) -> Any:
    """The value of the formula over `rows` (one group), or `UNDEFINED`."""
    try:
        return _total(tree, rows, True)
    except _Undefined:
        return UNDEFINED


def evaluate_by_group(tree: Tree, rows: list[dict[str, Any]]) -> dict[Any, Any] | object:
    """One value per distinct `group` label (None is a group of its own), or `UNDEFINED`."""
    out: dict[Any, Any] = {}
    for label in {r["group"] for r in rows}:
        value = evaluate(tree, [r for r in rows if r["group"] == label])
        if value is UNDEFINED:
            return UNDEFINED
        out[label] = value
    return out


def _has(tree: Tree, kind: str) -> bool:
    if tree[0] == kind or (kind == "div" and tree[0] == "bin" and tree[1] == "/"):
        return True
    return any(_has(part, kind) for part in tree[1:] if isinstance(part, tuple))


def _columns(tree: Tree) -> bool:
    if tree[0] == "col" or tree[0] == "case":
        return True
    return any(_columns(part) for part in tree[1:] if isinstance(part, tuple))


def _number(text: str) -> float | int:
    return float(text) if "." in text else int(text)


def _total(tree: Tree, rows: list[dict[str, Any]], top: bool) -> Any:
    """The value of `tree` over all `rows`. `top` is true while only + - * / sit between the root and this node."""
    kind = tree[0]
    if kind == "num":
        return _number(tree[1])
    if kind == "agg":
        return _aggregate(tree, rows)
    has_aggregate = _has(tree, "agg")
    has_division = _has(tree, "div")
    if not has_aggregate and not has_division:
        if not _columns(tree):
            raise _Undefined()
        return _sum([_row(tree, row) for row in rows])
    if kind == "bin":
        if tree[1] == "/" and not has_aggregate and not top:
            raise _Undefined()  # a bare division below CASE / a function: no ratio of totals exists
        if tree[1] in {"+", "*"}:
            # + and * are associative: a chain `x + y + z` is a list of terms, each read on its own (outside the first branch above)
            values = [_total(term, rows, top) for term in _chain(tree, tree[1])]
            out = values[0]
            for value in values[1:]:
                out = _binary(tree[1], out, value)
            return out
        return _binary(tree[1], _total(tree[2], rows, top), _total(tree[3], rows, top))
    if kind == "fn" and has_aggregate:
        return _function(tree, _total(tree[2], rows, False))
    raise _Undefined()  # a CASE holding an aggregate, or a bare division below a function / CASE


def _chain(tree: Tree, op: str) -> list[Tree]:
    if tree[0] == "bin" and tree[1] == op:
        return [*_chain(tree[2], op), *_chain(tree[3], op)]
    return [tree]


def _aggregate(tree: Tree, rows: list[dict[str, Any]]) -> Any:
    inner = tree[2]
    if _has(inner, "agg") or not _columns(inner):
        raise _Undefined()  # nested aggregate, or an aggregate over nothing from the data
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
        flag = row[tree[1]]
        return _row(tree[2], row) if flag is not None and flag > 0 else 0
    if kind == "fn":
        return _function(tree, _row(tree[2], row))
    raise _Undefined()
