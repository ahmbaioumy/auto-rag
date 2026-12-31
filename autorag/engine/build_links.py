"""What the app measures itself about links over one or several columns, many-to-many tables and the amount of a sale.

A link is always one whole key: unique at the list it points to, with the share of lines that find their entry and the
number that find none. One column of a key alone never gives a link. The column names come from the data and the word
lists from the settings; no word of any topic stands here. Nothing here approves."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from itertools import combinations
from typing import Any, Mapping, Sequence

from autorag.engine import generated_measures as gm
from autorag.engine.config import ConfigService
from autorag.engine.join_evidence import name_fits_parent

_NUMBERS = ("int", "decimal", "float64")


def _family(kind: str) -> str:
    return "number" if kind in (*_NUMBERS, "bool") else "date" if kind in ("date", "datetime", "time") else kind


def _plain(value: Any) -> str:
    """One written form for equal values of two tables (1, 1.0 and 1.00 are one number; a code stays a text)."""
    text = str(value)
    if isinstance(value, (int, float)):
        try:
            return format(Decimal(text).normalize(), "f")
        except InvalidOperation:
            return text
    return text


def _norm(name: str) -> str:
    return "".join(ch for ch in name.casefold() if ch.isalnum())


# ---- links ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Measure:
    rows: int  # lines with every part of the key filled
    matched: int  # of those, the ones that find their entry
    unique: bool  # no key stands twice in the list it points to


@dataclass(frozen=True)
class Link:
    vias: tuple[str, ...]  # canonical ids, in the order of `keys`
    target: str  # list name
    keys: tuple[str, ...]  # its column names
    measure: Measure | None = None


def _lists(packages: Mapping[str, Any], name: str) -> list[Any]:
    return [p for p in packages.values() if p.payload_kind == "TABLE" and p.payload.table.name == name]


def measure(topic, vias: Sequence[str], target: str, keys: Sequence[str], packages, facts, limit: int) -> Measure | None:
    """Counted over every row of every source; None when a table could not be read within the limit."""
    if not hasattr(facts, "tuples"):
        return None
    canonicals = {c.id: c for c in topic.canonicals}
    lists = {p.source_id: p for p in _lists(packages, target)}
    rows = matched = 0
    unique, held = True, {}
    for source_id, package in lists.items():
        found = {c.resource.name: c.resource.id for c in package.payload.columns}
        if any(k not in found for k in keys):
            return None
        values = facts.tuples(package.resource_id, [found[k] for k in keys], limit)
        if values is None:
            return None
        filled = [tuple(map(_plain, v)) for v in values if None not in v]
        held[source_id] = set(filled)
        unique = unique and len(filled) == len(held[source_id])
    for member in topic.members:
        if member.id in topic.doubtful or member.package.source_id not in held:
            continue
        columns = [canonicals[v].members.get(member.id) for v in vias]
        if any(c is None for c in columns):
            continue
        values = facts.tuples(member.id, [c.resource.id for c in columns], limit)
        if values is None:
            return None
        for value in values:
            if None not in value:
                rows += 1
                matched += tuple(map(_plain, value)) in held[member.package.source_id]
    return Measure(rows, matched, unique)


def _named(column: str, target: str, key: str) -> bool:
    return _norm(column) == _norm(key) or name_fits_parent(column, target, key)


def _fitting(canonicals, package, key: str) -> list[Any]:
    """The columns of the topic that may stand for the column `key` of that list: by name and kind of values."""
    column = next((c for c in package.payload.columns if c.resource.name == key), None)
    if column is None:
        return []
    found = [c for c in canonicals if not c.private
             and all(_family(m.type.kind) == _family(column.type.kind) for m in c.members.values())
             and any(_named(n, package.payload.table.name, key) for n in c.names)]
    exact = [c for c in found if any(_norm(n) == _norm(key) for n in c.names)]
    return exact or found


def undeclared(topic, packages, facts, settings) -> tuple[list[Link], int]:
    """Links that no source declares (one column: only to the record number of a list, under the same name): (the proven ones, how many candidates were not examined).

    Names say where to look (cheap, also with many tables); only the data says yes: the whole key stands once in the list,
    and enough lines find their entry."""
    limit, most = int(settings["link_rows"]), int(settings["link_candidates"])
    share = float(settings["link_min_share"])
    inside = {m.package.payload.table.name for m in topic.members}
    declared = {(frozenset(link[0]), link[1]) for link in topic.links}
    wanted: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = []
    seen: set[str] = set()
    for _id, package in sorted(packages.items()):
        if package.payload_kind != "TABLE":
            continue
        name = package.payload.table.name
        if name in inside or name in seen:
            continue
        seen.add(name)
        by_id = {c.resource.id: c.resource.name for c in package.payload.columns}
        keys = [tuple(by_id[c] for c in key.columns if c in by_id) for key in package.payload.keys
                if len(key.columns) > 1 or key.kind == "primary" and [by_id.get(c, "").casefold() for c in key.columns] != ["id"]]
        if not keys and not package.payload.keys:
            # no key is declared (a file): a column the topic also names that carries the list's own name (its record
            # number), and pairs of shared columns; the data decides below: unique in the list, or no link
            shared = [c.resource.name for c in package.payload.columns if _fitting(topic.canonicals, package, c.resource.name)]
            own = _norm(name).rstrip("s")
            keys = [(k,) for k in shared if own and own in _norm(k)] + list(combinations(shared, 2))
        same = {c.resource.name.casefold() for m in topic.members for c in m.package.payload.columns}
        for key in keys:
            if len(key) == 1 and {n.casefold() for n in by_id.values()} & same - {key[0].casefold()}:
                continue  # a list that shares more than the number is another copy of the events, it explains nothing
            found = [_fitting(topic.canonicals, package, k) for k in key]
            if any(len(f) != 1 for f in found):
                continue  # a part has no column, or two that could be it: not guessed
            vias = tuple(f[0].id for f in found)
            if len(set(vias)) == len(vias) and (frozenset(vias), name) not in declared:
                wanted.append((name, key, vias))
    proven: list[Link] = []
    for name, key, vias in wanted[:most]:
        got = measure(topic, vias, name, key, packages, facts, limit)
        if got is None or not got.unique or not got.rows or got.matched < share * got.rows:
            continue
        if len(key) > 1 and _part_alone(name, key, packages, facts, limit):
            continue  # one of the columns is a key by itself: the pair says nothing more than it does
        if not any(p.target == name and set(p.vias) == set(vias) for p in proven):
            proven.append(Link(vias, name, key, got))
    return proven, max(0, len(wanted) - most)


def _part_alone(target: str, keys: Sequence[str], packages, facts, limit: int) -> bool:
    for key in keys:
        alone = True
        for package in _lists(packages, target):
            column = next((c.resource.id for c in package.payload.columns if c.resource.name == key), None)
            values = facts.tuples(package.resource_id, [column], limit) if column else None
            filled = [v for v in values or () if None not in v]
            alone = alone and bool(filled) and len(filled) == len(set(filled))
        if alone:
            return True
    return False


def bridges(packages: Sequence[Any]) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Many-to-many tables: (name, the lists it connects). Its key is made of links to two or more different lists, so
    going over it repeats rows; an amount is never added up over it."""
    packages = [p for p in packages if p.payload_kind == "TABLE" and getattr(p.payload, "table", None) is not None]
    names = {c.resource.id: p.payload.table.name for p in packages for c in p.payload.columns}
    found: dict[str, tuple[str, ...]] = {}
    for package in packages:
        if package.payload_kind != "TABLE":
            continue
        payload = package.payload
        links = [link for link in payload.links if link.kind == "foreign_key" and link.left_columns]
        for key in payload.keys:
            inside = [link for link in links if set(link.left_columns) <= set(key.columns)]
            targets = {names.get(link.right_columns[0]) for link in inside} - {None}
            if len(inside) >= 2 and len(targets) >= 2 and set(key.columns) <= {c for link in inside for c in link.left_columns}:
                found[payload.table.name] = tuple(sorted(targets))
    return tuple(sorted(found.items()))


# ---- the amount of a sale ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Amount:
    price: str  # canonical id
    quantity: str | None
    discount: str | None
    proposal: str  # piece | product | line
    examples: tuple[tuple[str, str, str], ...]  # (price, quantity, discount) of three lines, "" where there is none
    returns: bool  # some lines have a negative quantity or price: they are subtracted
    fits: str  # the column or list total the proposal agrees with; "" = no evidence in the data


def _number(value: Any) -> Decimal | None:
    try:
        return None if value is None or str(value).strip() == "" else Decimal(str(value))
    except InvalidOperation:
        return None


def _rows(topic, ids: Sequence[str], facts, limit: int) -> list[tuple] | None:
    """The values of these canonical columns, line by line over every member that has them all."""
    canonicals = {c.id: c for c in topic.canonicals}
    out: list[tuple] = []
    for member in topic.members:
        if member.id in topic.doubtful:
            continue
        columns = [canonicals[i].members.get(member.id) for i in ids]
        if any(c is None for c in columns):
            continue
        found = facts.tuples(member.id, [c.resource.id for c in columns], limit)
        if found is None:
            return None
        out.extend((member.package.source_id, *row) for row in found)
    return out


def amounts(topic, packages, facts, links: Sequence[Link], settings) -> list[Amount]:
    """One entry per price column that has to be asked about. Not asked (and so never added up): several currencies beside
    it, or a line that is negative twice (price and quantity), which no product can give a right sum for."""
    if not hasattr(facts, "tuples"):
        return []
    words = gm.Settings.read(ConfigService())
    limit, share = int(settings["link_rows"]), float(settings["link_min_share"])

    def has(canonical, listed) -> bool:
        return any(gm._has(name, listed) for name in canonical.names)  # noqa: SLF001 - the app's one word splitter

    numeric = [c for c in topic.canonicals if not c.private and all(m.type.kind in _NUMBERS for m in c.members.values())]
    discounts = [c for c in numeric if has(c, words.discount_words)]
    prices = [c for c in numeric if c not in discounts and has(c, words.price_words) and not has(c, words.average_words)]
    counted = [c for c in numeric if c not in discounts and c not in prices and has(c, words.quantity_words)
               and not has(c, words.stock_words)]
    totals = [c for c in numeric if c not in discounts and c not in prices and c not in counted
              and has(c, words.amount_words)]
    if not prices or _several_currencies(topic, facts, words, limit):
        return []
    quantity = counted[0] if len(counted) == 1 else None
    discount = None
    if len(discounts) == 1:
        rows = _rows(topic, [discounts[0].id], facts, limit)
        if rows is not None and all(0 <= n <= 1 for r in rows if (n := _number(r[1])) is not None):
            discount = discounts[0]
    found: list[Amount] = []
    for price in prices[:int(settings["amount_questions"])]:
        ids = [price.id, *(c.id for c in (quantity, discount) if c is not None)]
        rows = _rows(topic, ids, facts, limit)
        if rows is None:
            continue
        lines = []
        for row in rows:
            values = [_number(v) for v in row[1:]]
            p = values[0]
            q = values[1] if quantity is not None else None
            d = values[-1] if discount is not None else None
            lines.append((p, q, d))
        if any(p is not None and q is not None and p < 0 and q < 0 for p, q, _d in lines):
            continue
        fits, proposal = "", "product" if quantity is not None else "piece"
        if quantity is not None:
            done = _existing(topic, price, quantity, discount, totals, facts, limit, share)
            if done:
                continue  # a column holds price times quantity already: it is the amount, nothing is multiplied again
            head = _head_total(topic, ids, quantity is not None, discount is not None, packages, facts, links, limit, share)
            if head:
                proposal, fits = head
        returns = any((p is not None and p < 0) or (q is not None and q < 0) for p, q, _d in lines)
        shown = [r for r in lines if r[0] is not None and (quantity is None or r[1] is not None)]
        # the lines that tell the choices apart first: more than one piece, then returned ones
        shown.sort(key=lambda r: (not (r[1] is not None and r[1] < 0), not (r[1] is not None and abs(r[1]) > 1)))
        examples = tuple(tuple("" if v is None else format(v, "f") for v in r) for r in shown[:3])
        found.append(Amount(price.id, quantity.id if quantity else None, discount.id if discount else None, proposal,
                            examples, returns, fits))
    return found


def _several_currencies(topic, facts, words, limit: int) -> bool:
    for canonical in topic.canonicals:
        if canonical.private or not any(gm._has(n, words.currency_words) for n in canonical.names):  # noqa: SLF001
            continue
        rows = _rows(topic, [canonical.id], facts, limit)
        if rows is None or len({r[1] for r in rows if r[1] not in (None, "")}) > 1:
            return True
    return False


def _product(price, quantity, discount) -> Decimal:
    return price * quantity * (1 - (discount or 0))


def _close(a: Decimal, b: Decimal) -> bool:
    """Equal as written money: the difference is below what the finer of the two can say."""
    places = min(-a.normalize().as_tuple().exponent, -b.normalize().as_tuple().exponent)
    return abs(a - b) <= Decimal(1).scaleb(-max(places, 2))


def _existing(topic, price, quantity, discount, totals, facts, limit, share) -> str:
    for total in totals:
        ids = [price.id, quantity.id, total.id, *([discount.id] if discount else [])]
        rows = _rows(topic, ids, facts, limit)
        known = [[_number(v) for v in r[1:]] for r in rows or ()]
        known = [r for r in known if None not in r[:3]]
        if known and sum(_close(_product(r[0], r[1], r[3] if discount else None), r[2]) for r in known) >= share * len(known):
            return total.name
    return ""


def _head_total(topic, ids, has_quantity, has_discount, packages, facts, links, limit, share) -> tuple[str, str] | None:
    """Do the lines of one head add up to a total the head's list states? Which way of adding does."""
    words = gm.Settings.read(ConfigService())
    for link in links:
        vias = list(link.vias)
        rows = _rows(topic, [*vias, *ids], facts, limit)
        if rows is None:
            continue
        sums: dict[tuple, list[Decimal]] = {}
        for row in rows:
            key = (row[0], *map(_plain, row[1:1 + len(vias)]))
            values = [_number(v) for v in row[1 + len(vias):]]
            if None in values:
                continue
            price, quantity = values[0], values[1] if has_quantity else Decimal(1)
            discount = values[-1] if has_discount else None
            held = sums.setdefault(key, [Decimal(0), Decimal(0)])
            held[0] += price * (1 - (discount or 0))
            held[1] += _product(price, quantity, discount)
        for package in _lists(packages, link.target):
            found = {c.resource.name: c for c in package.payload.columns}
            for name, column in found.items():
                if column.privacy != "public" or column.type.kind not in _NUMBERS or name in link.keys \
                        or not gm._has(name, words.amount_words) or any(k not in found for k in link.keys):  # noqa: SLF001
                    continue
                values = facts.tuples(package.resource_id, [*(found[k].resource.id for k in link.keys),
                                                            column.resource.id], limit) or ()
                stated = {(package.source_id, *map(_plain, v[:-1])): _number(v[-1]) for v in values if None not in v}
                both = [(sums[key], total) for key, total in stated.items() if key in sums and total is not None]
                if not both:
                    continue
                plain = sum(_close(s[0], total) for s, total in both)
                times = sum(_close(s[1], total) for s, total in both)
                if max(plain, times) >= share * len(both) and plain != times:
                    return ("product" if times > plain else "line"), name
    return None
