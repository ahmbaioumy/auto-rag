"""A statement that is several plain statements: two periods side by side, a share, one table kept in equal parts.

Nothing here calculates or reads data. A statement is taken apart into plain SELECTs; each of them goes through the same
translator and the same guarded calculation as any other statement. A form that is not exactly one of these is left as it is,
and the translator then refuses it."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Collection, Mapping, Sequence

import sqlglot
from sqlglot import exp

from autorag.engine import sql_notation

ONE, COMPARE, SHARE, PARTS = "one", "compare", "share", "parts"
WITHOUT, LOOKUP = "without", "lookup"


@dataclass(frozen=True)
class Taken:
    kind: str
    statements: tuple[str, ...]  # compare: the two periods; share: (the part, the whole); parts: one statement per table;
    # without: (all things, those that have a row); lookup: (how many rows are meant, the value of the one)


def _parse(text: str) -> exp.Expression | None:
    text = re.sub(r"\bMINUS\b(?=\s+SELECT\b)", "EXCEPT", text, flags=re.IGNORECASE)
    try:
        found = sqlglot.parse(text, read=sql_notation._Notation)  # noqa: SLF001 - the one reading of the notation
    except Exception:  # noqa: BLE001 - the translator says why
        return None
    return found[0] if len(found) == 1 else None


def _written(node: exp.Expression) -> str:
    return node.sql(dialect=sql_notation._Notation)  # noqa: SLF001


def _short(name: str) -> str:
    return str(name).rsplit(".", 1)[-1].strip("[]`\"").casefold()


def renamed(select: exp.Expression, old: str, new: str) -> exp.Expression:
    """The same statement with the table `old` called `new` (its qualified columns with it)."""
    made = select.copy()
    for node in list(made.find_all(exp.Table)):
        if _short(node.name) == _short(old):
            node.set("this", exp.to_identifier(new, quoted=True))
    for node in list(made.find_all(exp.Column)):
        if node.table and _short(node.table) == _short(old):
            node.set("table", exp.to_identifier(new, quoted=True))
    return made


def _leaves(tree: exp.Expression) -> list[exp.Select] | None:
    """The SELECTs of UNION / EXCEPT, or None when a part is something else or the joining itself says more than that: a
    LIMIT or OFFSET over the whole would be lost, so such a statement is left as it is."""
    if isinstance(tree, exp.Select):
        return [tree]
    if isinstance(tree, (exp.Union, exp.Except)):
        said = {key for key, value in tree.args.items() if value not in (None, False, "", [])}
        if said - {"this", "expression", "distinct", "order"}:
            return None
        left, right = _leaves(tree.this), _leaves(tree.expression)
        return None if left is None or right is None else [*left, *right]
    return None


def take(sql: str, groups: Mapping[str, Sequence[str]], flags: Collection[str] = ()) -> Taken:
    """`groups`: name of a table kept in parts -> the names of its parts. `flags`: the columns that hold only 0 and 1.
    `sql` unchanged (kind ONE) when nothing applies."""
    tree = _parse(sql)
    same = Taken(ONE, (sql,))
    if tree is None:
        return same
    leaves = _leaves(tree)
    if leaves is None:
        return same
    for leaf in leaves:  # an order over the whole statement changes no figure
        if len(leaves) > 1:
            leaf.set("order", None)
    if len(leaves) > 1:
        for name, members in (groups.items() if not tree.find(exp.Except) else ()):  # "without that part" is no sum of parts
            normal, used = [], []
            for leaf in leaves:
                tables = [_short(t.name) for t in leaf.find_all(exp.Table)]
                found = [m for m in members if _short(m) in tables]
                if len(found) != 1:
                    break
                used.append(found[0])
                normal.append(_written(renamed(leaf, found[0], name)))
            else:
                if len(set(normal)) == 1 and len(set(used)) == len(used) == len(members):
                    return Taken(PARTS, tuple(_written(renamed(leaves[0], used[0], m)) for m in members))
        if len(leaves) == 2 and _written(leaves[0]) != _written(leaves[1]):
            return Taken(COMPARE, (_written(leaves[0]), _written(leaves[1])))
        return same
    select = leaves[0]
    found = _having_one(select) or _lookup(select)
    if found is not None:
        return found
    share = _share(select, {f.casefold() for f in flags})
    if share is not None:
        return share
    for name, members in groups.items():
        if any(_short(t.name) == _short(name) for t in select.find_all(exp.Table)):
            return Taken(PARTS, tuple(_written(renamed(select, name, m)) for m in members))
    return same


_EXACT_CASTS = (exp.DataType.Type.FLOAT, exp.DataType.Type.DOUBLE)  # what is written only to keep a division exact


def _keeps(cast: exp.Cast) -> bool:
    """A cast that cuts nothing off: to a float, or to a decimal with places. To a whole number (or a DECIMAL without
    places, which is one) it changes the figure and stays, so the statement is refused."""
    to = cast.to
    if isinstance(cast, exp.TryCast) or to is None:
        return False
    if to.this in _EXACT_CASTS or to.sql().upper() == "REAL":
        return True
    places = [str(p.this.this) for p in to.expressions]
    return to.this == exp.DataType.Type.DECIMAL and len(places) == 2 and places[1].isdigit() and int(places[1]) > 0


def _unwrapped(node: exp.Expression) -> exp.Expression:
    while isinstance(node, exp.Paren) or isinstance(node, exp.Cast) and _keeps(node):
        node = node.this
    return node


def _number(node: exp.Expression) -> str:
    """"0", "1" or "100" when the node is exactly that number (100.0 is, 100.5 is not)."""
    node = _unwrapped(node)
    if not isinstance(node, exp.Literal) or node.is_string:
        return ""
    found = re.fullmatch(r"(\d+)(?:\.0*)?", str(node.this))
    return found[1] if found else ""


def _hundreds(node: exp.Expression) -> int:
    """How often a factor 100 (or a CASE that says 100) is written: more than once is not a share any more."""
    return sum(1 for n in node.find_all(exp.Literal) if _number(n) == "100")


def _without_hundred(node: exp.Expression) -> exp.Expression:
    """x * 100, 100.0 * x and x written inside them."""
    node = _unwrapped(node)
    if isinstance(node, exp.Mul):
        for one, other in ((node.this, node.expression), (node.expression, node.this)):
            if _number(one) in ("100", "1"):
                return _without_hundred(other)
    return node


def _case_condition(node: exp.Expression, counted: bool) -> exp.Expression | None:
    """The condition of CASE WHEN c THEN 1|100 [ELSE 0] END. `counted`: inside COUNT, where ELSE must be nothing."""
    node = _unwrapped(node)
    if not isinstance(node, exp.Case) or node.this is not None or len(node.args.get("ifs") or ()) != 1:
        return None
    case, default = node.args["ifs"][0], node.args.get("default")
    if counted:
        fits = case.args.get("true") is not None and (default is None or isinstance(default, exp.Null))
    else:
        fits = _number(case.args["true"]) in ("1", "100") and default is not None and _number(default) == "0"
    return case.this if fits else None


def _conditions(node: exp.Expression | None) -> list[exp.Expression]:
    if node is None:
        return []
    node = node.this if isinstance(node, (exp.Where, exp.Paren)) else node
    if isinstance(node, exp.And):
        return [*_conditions(node.this), *_conditions(node.expression)]
    return [node]


def _share_order(select: exp.Select, ratio: exp.Expression, group: list[str]) -> bool | None:
    """True: the order is by the share and says which groups to take. False: it only sorts what is shown anyway.
    None: it picks by something else, or breaks ties in a way the app would not."""
    order, limit = select.args.get("order"), select.args.get("limit")
    if order is None:
        return False
    named = {f.alias.casefold() for f in select.expressions if isinstance(f, exp.Alias) and f.this is ratio}
    first = order.expressions[0]
    by = first.this
    ranked = _written(by) == _written(ratio) or isinstance(by, exp.Column) and by.name.casefold() in named \
        or _number(by) == str(1 + next(at for at, f in enumerate(select.expressions) if f is ratio or f.this is ratio))
    if first.args.get("nulls_first") is not None and bool(first.args["nulls_first"]) == bool(first.args.get("desc")):
        return None
    if limit is None:
        return ranked
    return True if ranked and len(order.expressions) == 1 else None


def _share(select: exp.Select, flags: set[str]) -> Taken | None:
    """The share of the rows that meet a condition, in the ways it is written."""
    fields = [f.this if isinstance(f, exp.Alias) else f for f in select.expressions]
    ratios = [f for f in fields if isinstance(_without_hundred(f), (exp.Div, exp.Avg))]
    if len(ratios) != 1:
        return None
    ratio = _without_hundred(ratios[0])
    if _hundreds(ratios[0]) > 1:
        return None
    top, condition, whole_where = None, None, None
    if isinstance(ratio, exp.Avg):
        condition = _case_condition(ratio.this, counted=False)
    else:
        top, bottom = _without_hundred(ratio.this), _unwrapped(ratio.expression)
        if isinstance(bottom, exp.Subquery) and isinstance(bottom.this, exp.Select):
            inner = bottom.this
            if {k for k, v in inner.args.items() if v not in (None, False, "", [])} - {"expressions", "from_", "where"} \
                    or len(inner.expressions) != 1 or not _all_rows(inner.expressions[0]) or not _all_rows(top) \
                    or _written(inner.args.get("from_")) != _written(select.args.get("from_")) \
                    or inner.args.get("joins") or select.args.get("joins") or inner.args.get("group"):
                return None
            outer = {_written(c): c for c in _conditions(select.args.get("where"))}
            kept = [_written(c) for c in _conditions(inner.args.get("where"))]
            if not set(kept) < set(outer):
                return None
            whole_where = [outer[c] for c in kept]
            condition = exp.and_(*[c for text, c in outer.items() if text not in kept]) if len(outer) > len(kept) else None
        elif _all_rows(bottom):
            if isinstance(top, exp.Count):
                condition = _case_condition(top.this, counted=True)
            elif isinstance(top, exp.Sum):
                condition = _case_condition(top.this, counted=False)
                if condition is None and isinstance(top.this, exp.Column) and top.this.name.casefold() in flags:
                    condition = exp.EQ(this=top.this.copy(), expression=exp.Literal.number(1))
    if condition is None:
        return None
    whole = select.copy()
    figure = exp.Count(this=exp.Star())
    place = fields.index(ratios[0])
    group = [_written(g) for g in (select.args.get("group").expressions if select.args.get("group") else ())]
    keep = [f.copy() for at, f in enumerate(select.expressions) if at != place]
    if any(_written(f.this if isinstance(f, exp.Alias) else f) not in group for f in keep):
        return None
    ranked_by = _share_order(select, ratios[0].this if isinstance(ratios[0], exp.Alias) else ratios[0], group)
    if ranked_by is None:
        return None
    whole.set("expressions", [*keep, figure])
    whole.set("order", None)
    whole.set("limit", None)
    if whole_where is not None:
        whole.set("where", exp.Where(this=exp.and_(*whole_where)) if whole_where else None)
        conditions = _conditions(select.args.get("where"))
    else:
        conditions = [*_conditions(select.args.get("where")), *_conditions(condition)]
    part = whole.copy()
    part.set("where", exp.Where(this=exp.and_(*(c.copy() for c in conditions))))
    for name in ("order", "limit") if ranked_by else ():  # "which has the highest share": the order and how many groups
        if select.args.get(name) is not None:
            part.set(name, select.args[name].copy())
    order = part.args.get("order")
    if order is not None:
        if not group:
            return None
        ranked = order.expressions[0]
        ranked.set("this", figure.copy())  # ranked by the share; the parts are only fetched in any order
    return Taken(SHARE, (_written(part), _written(whole)))


def _all_rows(node: exp.Expression) -> bool:
    """COUNT(*) as it stands: a factor on it (COUNT(*) * 100 below the line) would change the figure."""
    node = _unwrapped(node.this if isinstance(node, exp.Alias) else node)
    return isinstance(node, exp.Count) and isinstance(_unwrapped(node.this), exp.Star)


def _said(node: exp.Expression) -> set[str]:
    return {key for key, value in node.args.items() if value not in (None, False, "", [])}


def _lookup(select: exp.Select) -> Taken | None:
    """SELECT column FROM ... WHERE ...: one value of one thing. Two statements: how many rows the condition means (it must
    be one) and the value (of one row, its largest is itself)."""
    limit = select.args.get("limit")  # "LIMIT 1" changes nothing: exactly one record must fit, or no value is given
    if limit is not None and not (limit.expression is not None and limit.expression.sql() == "1"
                                  and not limit.args.get("offset")):
        return None
    if _said(select) - {"expressions", "from_", "joins", "where", "limit"} or len(select.expressions) != 1 \
            or select.args.get("where") is None:
        return None
    column = select.expressions[0]
    column = column.this if isinstance(column, exp.Alias) else column
    if not isinstance(column, exp.Column) or isinstance(column.this, exp.Star):
        return None
    counted, value = select.copy(), select.copy()
    counted.set("limit", None)
    value.set("limit", None)
    counted.set("expressions", [exp.Count(this=exp.Star())])
    value.set("expressions", [exp.Max(this=column.copy())])
    return Taken(LOOKUP, (_written(counted), _written(value)))


def _qualified(node: exp.Expression, name: str) -> exp.Expression:
    made = node.copy()
    for column in [made] if isinstance(made, exp.Column) else list(made.find_all(exp.Column)):
        if not column.table:
            column.set("table", exp.to_identifier(name, quoted=True))
    return made


def _having_one(select: exp.Select) -> Taken | None:
    """How many things of one table have at least one row in another one (EXISTS, IN), or none (NOT EXISTS, NOT IN). "At
    least one" counts each thing once however many rows it has; "none" is all things less those."""
    if _said(select) - {"expressions", "from_", "where"} or len(select.expressions) != 1 or select.args.get("where") is None:
        return None
    figure = select.expressions[0]
    figure = figure.this if isinstance(figure, exp.Alias) else figure
    parent = select.args["from_"].this
    if not isinstance(figure, exp.Count) or not isinstance(parent, exp.Table):
        return None
    tests, others = [], []
    for condition in _conditions(select.args["where"]):
        inner = condition.this if isinstance(condition, exp.Not) else condition
        while isinstance(inner, exp.Paren):
            inner = inner.this
        (tests if isinstance(inner, exp.Exists) or isinstance(inner, exp.In) and inner.args.get("query") is not None
         else others).append((isinstance(condition, exp.Not), inner) if isinstance(inner, (exp.Exists, exp.In)) else condition)
    if len(tests) != 1:
        return None
    negated, test = tests[0]
    sub = test.this if isinstance(test, exp.Exists) else test.args["query"]
    while isinstance(sub, (exp.Subquery, exp.Paren)):
        sub = sub.this
    if not isinstance(sub, exp.Select) or _said(sub) - {"expressions", "from_", "where", "distinct"} \
            or not isinstance(sub.args["from_"].this, exp.Table):
        return None
    child = sub.args["from_"].this
    outer, mine = parent.alias_or_name, child.alias_or_name
    if outer.casefold() == mine.casefold():
        return None
    inside = _conditions(sub.args.get("where"))
    if isinstance(test, exp.Exists):
        links = []
        for condition in inside:
            if isinstance(condition, exp.EQ) and isinstance(condition.this, exp.Column) \
                    and isinstance(condition.expression, exp.Column):
                ends = (condition.this, condition.expression)
                for one, two in (ends, ends[::-1]):
                    if two.table.casefold() == outer.casefold() and one.table.casefold() in (mine.casefold(), ""):
                        links.append((condition, one, two))
                        break
        if len(links) != 1:
            return None
        link, key, parent_key = links[0]
        inside = [c for c in inside if c is not link]
    else:
        if len(sub.expressions) != 1 or not isinstance(sub.expressions[0], exp.Column) \
                or not isinstance(test.this, exp.Column) or _said(test) - {"this", "query"}:
            return None
        key, parent_key = sub.expressions[0], test.this
    counted = figure.this
    if not isinstance(counted, exp.Star) \
            and not (isinstance(counted, exp.Column) and counted.name.casefold() == parent_key.name.casefold()):
        return None
    if any(c.table.casefold() == outer.casefold() for part in inside for c in part.find_all(exp.Column)) \
            or any(part.find(exp.Select) for part in (*inside, *others)):
        return None
    conditions = [*(_qualified(c, mine) for c in inside), *(_qualified(c, outer) for c in others)]
    key, parent_key = _qualified(key, mine), _qualified(parent_key, outer)
    rows = exp.select(key).from_(child.copy()).join(parent.copy(), on=exp.EQ(this=key.copy(), expression=parent_key))
    rows.set("distinct", exp.Distinct())
    if conditions:
        rows.set("where", exp.Where(this=exp.and_(*conditions)))
    part = exp.select(exp.Count(this=exp.Star())).from_(rows.subquery("_things"))
    if not negated:
        return Taken(ONE, (_written(part),))
    whole = exp.select(exp.Count(this=exp.Star())).from_(parent.copy())
    if others:
        whole.set("where", exp.Where(this=exp.and_(*(_qualified(c, outer) for c in others))))
    return Taken(WITHOUT, (_written(whole), _written(part)))


def reseated(sql: str, columns: Mapping[str, set[str]], links: Sequence[tuple[str, str, str, str]]) -> str:
    """A column qualified with a table that does not hold it, taken from the one table that does: one already in the
    statement, else the one parent over a link (joined in). `columns`: table name -> its column names; `links`: (child,
    column, parent, parent column). "" when there is nothing of this kind to repair or it is not clear."""
    tree = _parse(sql)
    if not isinstance(tree, exp.Select):
        return ""
    held = {_short(t): {c.casefold() for c in names} for t, names in columns.items()}
    names = {t.alias_or_name.casefold(): _short(t.name) for t in tree.find_all(exp.Table)}
    called = {short: alias for alias, short in names.items()}
    changed = False
    for node in list(tree.find_all(exp.Column)):
        table = names.get(node.table.casefold())
        column = node.name.casefold()
        if not table or column in held.get(table, {column}):
            continue
        present = [t for t in called if column in held.get(t, ())]
        if len(present) == 1:
            node.set("table", exp.to_identifier(called[present[0]], quoted=True))
            changed = True
            continue
        above = [k for k in links if _short(k[0]) in called and column in held.get(_short(k[2]), ())]
        if present or len(above) != 1:
            return ""
        child, key, parent, parent_key = above[0]
        short = _short(parent)
        tree.append("joins", exp.Join(this=exp.Table(this=exp.to_identifier(parent, quoted=True)), on=exp.EQ(
            this=exp.column(key, table=called[_short(child)], quoted=True),
            expression=exp.column(parent_key, table=parent, quoted=True))))
        called[short] = names[short] = parent
        node.set("table", exp.to_identifier(parent, quoted=True))
        changed = True
    return _written(tree) if changed else ""
