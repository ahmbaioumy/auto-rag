"""What kind of value a measure's formula gives, so that the page may group its digits (52,786) or must not (year, number that
names a thing). Decided from the formula, never from the size of the number. Unsure = not an amount."""
from __future__ import annotations

from typing import Collection

import sqlglot
from sqlglot import expressions as exp
from sqlglot.errors import SqlglotError


def is_amount(formula: str, dimension_columns: Collection[str]) -> bool:
    """True for counts, sums and averages. False for a formula that PICKS a value (MIN, MAX: it can be a year or a number that
    names a thing), for one that reads a dimension column anywhere but inside COUNT, and for one that cannot be read."""
    try:
        tree = sqlglot.parse_one(formula)
    except SqlglotError:
        return False
    if tree is None or any(tree.find_all(exp.Min, exp.Max)):
        return False
    dimensions = {name.casefold() for name in dimension_columns}
    return all(column.name.casefold() not in dimensions or column.find_ancestor(exp.Count) is not None
               for column in tree.find_all(exp.Column))
