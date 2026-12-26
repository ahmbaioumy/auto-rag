"""Which figure contains which, seen from the NUMBERS (names never prove anything).

Pure functions on a bounded number of rows (settings `generated_measures.amounts_*`):
`row_identities` total = sub + tax + freight - discount inside one row, `product_identities` line total = price x quantity (also
less a discount as rate or amount), `line_identities` header figure = sum of its lines over a proven link. An identity counts
only when it holds on nearly all rows, on enough rows with differing values, and no part can be left out; two explanations of
one figure give nothing. `measure` reads the rows at Build time, `apply` writes the finding on the catalogue entries and into
ONE proposal line per table (never a decision, never a Yes).

Costs: rows C(n,k)*2^(k-1) for k = 3..5 numeric columns (12 columns: 17,512 tries, each given up after the first 2 % of misses);
products n^3 (and n^4 with a discount); both stop at `amounts_max_combinations` (the longer sums are not searched then).

Where the words of a column are used: only to choose the SIDE of an equation that has a deduction (gross = net + discount is read
as net = gross - discount) and never to claim one.
"""

from __future__ import annotations

import dataclasses
import itertools
import json
import logging
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from autorag.engine import generated_measures as gm

FILE = "amounts.json"
SUM, PRODUCT, LINES = "sum", "product", "lines"
_SECTION = "generated_measures"
_LOG = logging.getLogger(__name__)
_SLACK = 1e-6


@dataclass(frozen=True)
class Settings:
    rows: int = 1000
    strong_share: float = 0.98
    min_rows: int = 30
    min_distinct: int = 10
    max_combinations: int = 100000
    max_decimals: int = 6
    deduction_words: frozenset[str] = frozenset()
    whole_words: frozenset[str] = frozenset()

    @classmethod
    def read(cls, service: Any) -> Settings:
        get = lambda key: service.engine_setting(_SECTION, "amounts_" + key)  # noqa: E731
        words = lambda key: frozenset(str(w).casefold() for w in get(key))  # noqa: E731
        return cls(int(get("rows")), float(get("strong_share")), int(get("min_rows")), int(get("min_distinct")),
                   int(get("max_combinations")), int(get("max_decimals")), words("deduction_words"), words("whole_words"))


@dataclass(frozen=True)
class Identity:
    """`whole` = the sum of `plus` minus the sum of `minus`; PRODUCT: whole = factors (`plus`) less the discount (`minus`, a
    rate when `rate` is 1 or 100); LINES: whole = sum over `child` rows of `plus`."""
    kind: str
    table: str
    whole: str
    plus: tuple[str, ...]
    minus: tuple[str, ...] = ()
    child: str = ""
    rate: int = 0


Columns = Mapping[str, Sequence[float | None]]


def number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        found = float(value)
    except (TypeError, ValueError):
        return None
    return found if math.isfinite(found) else None


def _decimals(values: Sequence[float | None], most: int) -> int:
    worst = 0
    for value in values:
        if value is None:
            continue
        while worst < most and abs(value - round(value, worst)) > 1e-9 * max(1.0, abs(value)):
            worst += 1
    return worst


def _allowed(rows: int, settings: Settings) -> int:
    return int(rows * (1 - settings.strong_share) + 1e-9)


def _holds(rows: Sequence[tuple[float, ...]], test: Callable[[tuple[float, ...]], bool], settings: Settings) -> bool:
    left = _allowed(len(rows), settings)
    for row in rows:
        if not test(row):
            left -= 1
            if left < 0:
                return False
    return True


def _complete(columns: Columns, names: Sequence[str]) -> list[tuple[float, ...]]:
    return [row for row in zip(*(columns[n] for n in names)) if None not in row]  # type: ignore[misc]


def _varying(columns: Columns) -> list[str]:
    """Columns that say something: not all empty, not one single value (all 0 included)."""
    return sorted(n for n, values in columns.items() if len({v for v in values if v is not None}) > 1)


def _copies(columns: Columns, names: Sequence[str], settings: Settings) -> frozenset[str]:
    found: set[str] = set()
    for a, b in itertools.combinations(names, 2):
        rows = _complete(columns, (a, b))
        if len(rows) >= settings.min_rows and _holds(rows, lambda r: abs(r[0] - r[1]) <= _SLACK, settings):
            found |= {a, b}
    return frozenset(found)


def _enough(rows: Sequence[tuple[float, ...]], at: int, settings: Settings) -> bool:
    return len(rows) >= settings.min_rows and len({row[at] for row in rows}) >= settings.min_distinct


def _zero_sums(columns: Columns, names: Sequence[str], places: Mapping[str, int], settings: Settings) -> list[dict[str, int]]:
    """Every smallest set of 3 to 5 columns with signs whose sum is 0 (first sign +, so each equation is found once)."""
    sizes, spent = [], 0
    for size in (3, 4, 5):
        spent += math.comb(len(names), size) * 2 ** (size - 1)
        if spent > settings.max_combinations:
            break
        sizes.append(size)
    out: list[dict[str, int]] = []
    for size in sizes:
        for group in itertools.combinations(names, size):
            rows = _complete(columns, group)
            if len(rows) < settings.min_rows:
                continue
            digits = [places[n] for n in group]
            allowed = _allowed(len(rows), settings)
            for tail in itertools.product((1, -1), repeat=size - 1):
                signs = (1, *tail)
                if -1 not in signs:
                    continue
                tol = _SLACK if not max(digits) else 0.5 * 10.0 ** -max(digits) * (size - 1) + _SLACK
                if not _holds(rows, lambda r: abs(sum(s * v for s, v in zip(signs, r))) <= tol, settings):
                    continue
                if all(sum(1 for r in rows if abs(sum(s * v for i, (s, v) in enumerate(zip(signs, r)) if i != left)) > tol)
                       > allowed for left in range(size)) and all(_enough(rows, i, settings) for i in range(size)):
                    out.append(dict(zip(group, signs)))
    return out


def _derived(one: dict[str, int], found: Sequence[dict[str, int]]) -> bool:
    """The equation is only two shorter ones put together (total = sub + tax, grand = total + freight)."""
    for a, b in itertools.combinations([f for f in found if len(f) < len(one)], 2):
        for x, y in itertools.product((1, -1), repeat=2):
            joined = {n: x * a.get(n, 0) + y * b.get(n, 0) for n in {*a, *b}}
            if {n: s for n, s in joined.items() if s} == one:
                return True
    return False


def _side(terms: Mapping[str, int], columns: Columns, settings: Settings) -> str:
    """The figure the others make up; "" = the numbers do not say which."""
    taken = [n for n in terms if gm._has(n, settings.deduction_words)  # noqa: SLF001
             and sum(1 for v in columns[n] if v is not None and v < 0) == 0]
    if taken:
        signs = {terms[n] for n in taken}
        rest = [n for n, s in terms.items() if s in signs and n not in taken]
        return rest[0] if len(signs) == 1 and len(rest) == 1 else ""
    for sign in (1, -1):
        side = [n for n, s in terms.items() if s == sign]
        if len(side) == 1:
            return side[0]
    return ""


def row_identities(table: str, columns: Columns, settings: Settings) -> list[Identity]:
    names = _varying(columns)
    copies = _copies(columns, names, settings)
    places = {n: _decimals(columns[n], settings.max_decimals) for n in names}
    found = _zero_sums(columns, names, places, settings)
    out: dict[str, list[Identity]] = {}
    for terms in (f for f in found if not _derived(f, found)):
        whole = _side(terms, columns, settings)
        if not whole:
            continue
        plus = tuple(sorted(n for n, s in terms.items() if s != terms[whole]))
        minus = tuple(sorted(n for n, s in terms.items() if s == terms[whole] and n != whole))
        out.setdefault(whole, []).append(Identity(SUM, table, whole, plus, minus))
    return [same[0] for whole, same in sorted(out.items())
            if len(same) == 1 and not copies & {whole, *same[0].plus, *same[0].minus}]


def product_identities(table: str, columns: Columns, settings: Settings) -> list[Identity]:
    names = _varying(columns)
    copies = _copies(columns, names, settings)
    places = {n: _decimals(columns[n], settings.max_decimals) for n in names}
    rates = {}
    for n in names:
        values = [v for v in columns[n] if v is not None]
        if values and min(values) >= 0 and max(values) <= 100:
            rates[n] = 1 if max(values) <= 1 else 100
    spent, out = 0, []
    for whole in names:
        tol = 0.5 * 10.0 ** -places[whole] + _SLACK
        others = [n for n in names if n != whole]
        plain: list[Identity] = []
        for p, q in itertools.combinations(others, 2):
            spent += 1
            rows = _complete(columns, (whole, p, q))
            if spent > settings.max_combinations or not _enough(rows, 0, settings):
                continue
            if (_holds(rows, lambda r: abs(r[1] * r[2] - r[0]) <= tol, settings)
                    and all(not _holds(rows, lambda r, i=i: abs(r[i] - r[0]) <= tol, settings) for i in (1, 2))):
                plain.append(Identity(PRODUCT, table, whole, (p, q)))
        if not plain:
            for (p, q), d in itertools.product(itertools.combinations(others, 2), others):
                spent += 1
                if d in (p, q) or spent > settings.max_combinations:
                    continue
                rows = _complete(columns, (whole, p, q, d))
                if not _enough(rows, 0, settings):
                    continue
                if math.fsum(abs(r[3]) for r in rows) >= math.fsum(abs(r[0]) for r in rows):
                    continue  # a discount is smaller than what is left: else the two only changed places
                forms: list[tuple[int, Callable[[tuple[float, ...]], float]]] = [(0, lambda r: r[1] * r[2] - r[3])]
                if d in rates:
                    forms.append((rates[d], lambda r, k=rates[d]: r[1] * r[2] * (1 - r[3] / k)))
                for rate, value in forms:
                    if (_holds(rows, lambda r: abs(value(r) - r[0]) <= tol, settings)
                            and not _holds(rows, lambda r: abs(r[1] * r[2] - r[0]) <= tol, settings)
                            and all(not _holds(rows, lambda r, i=i: abs(r[i] - r[0]) <= tol, settings) for i in (1, 2))):
                        plain.append(Identity(PRODUCT, table, whole, (p, q), (d,), rate=rate))
        if len(plain) == 1 and not copies & {whole, *plain[0].plus, *plain[0].minus}:
            out.append(plain[0])
    return out


def line_identities(table: str, header: Mapping[Any, Mapping[str, float | None]], child: str,
                    lines: Mapping[Any, Sequence[Mapping[str, float | None]]], settings: Settings) -> list[Identity]:
    """`header`: {key: {column: value}}; `lines`: {key: the line rows of it, whole (never cut)}."""
    head_columns = sorted({c for row in header.values() for c in row})
    line_columns = sorted({c for rows in lines.values() for row in rows for c in row})
    out = []
    for h in head_columns:
        matches = []
        for c in line_columns:
            pairs = []
            for key, row in header.items():
                found = [r.get(c) for r in lines.get(key, ())]
                if row.get(h) is not None and found and None not in found:
                    pairs.append((row[h], math.fsum(found), found))
            if len(pairs) < settings.min_rows or sum(1 for p in pairs if len(p[2]) > 1) < settings.min_rows:
                continue  # one line per header is a copy, not a sum
            if len({p[0] for p in pairs}) < settings.min_distinct:
                continue
            places = max(_decimals([p[0] for p in pairs], settings.max_decimals),
                         _decimals([v for p in pairs for v in p[2]], settings.max_decimals))
            unit = 0.5 * 10.0 ** -places if places else 0.0
            if _holds(pairs, lambda p: abs(p[0] - p[1]) <= unit * (len(p[2]) + 1) + _SLACK, settings):  # type: ignore[arg-type]
                matches.append(c)
        if len(matches) == 1:
            out.append(Identity(LINES, table, h, (matches[0],), child=child))
    taken = [i.plus for i in out]
    return [i for i in out if taken.count(i.plus) == 1]  # two header figures for one line column: a copy, no evidence


# ------------------------------------------------------------------------------------------------ reading the rows, at Build time

def _quote(dialect: str, name: str) -> str:
    return "[" + name.replace("]", "]]") + "]" if dialect == "tsql" else '"' + name.replace('"', '""') + '"'


def _select(connector: Any, ref: str, columns: Sequence[str], rows: int, *, order: str = "", where: str = "") -> list[dict[str, Any]]:
    d = connector.dialect
    cols = ", ".join(_quote(d, c) for c in dict.fromkeys(columns))
    tail = (f" WHERE {where}" if where else "") + (f" ORDER BY {_quote(d, order)}" if order else "")
    sql = f"SELECT TOP {rows} {cols} FROM {ref}{tail}" if d == "tsql" else f"SELECT {cols} FROM {ref}{tail} LIMIT {rows}"
    return connector.execute_query(sql)


def _literal(value: Any) -> str:
    return str(value) if isinstance(value, int) else "'" + str(value).replace("'", "''") + "'"


def measure(connect: Callable[[Sequence[str]], Any], snapshot: Any, build: Any, settings: Settings) -> list[Identity]:
    """Only columns the catalogue lists as neither personal, key nor date are read; links only as far as they are proven."""
    from autorag.engine import answer_model as am

    tables = {am.physical_name(snapshot.dialect, t.schema_name, t.name): t for t in snapshot.tables}
    numeric: dict[str, list[str]] = {}
    for e in build.entries:
        if e.kind != gm.COLUMN or e.role in (gm.R_PERSONAL, gm.R_ID, gm.R_DATE, gm.R_YESNO) or e.table not in tables:
            continue
        info = next((c for c in tables[e.table].columns if c.name == e.column), None)
        if info is not None and not info.sensitive and not info.unreadable and gm.mg.is_numeric_type(info.type_name):
            numeric.setdefault(e.table, []).append(e.column)
    links = [s for s in build.link_states if s.state == am.L_CONFIRMED and s.child_column and s.parent_column
             and s.child != s.parent and s.child in tables and s.parent in tables and s.parent in numeric and s.child in numeric]
    wanted = sorted({*(t for t, cols in numeric.items() if len(cols) >= 3), *(s.child for s in links), *(s.parent for s in links)})
    if not wanted:
        return []
    connector = connect(wanted)
    out: list[Identity] = []
    try:
        if not connector.test_connection().ok:
            raise ConnectionError("amounts")
        ref = lambda t: ".".join(_quote(connector.dialect, p) for p in (  # noqa: E731
            (tables[t].name,) if connector.dialect == "sqlite" and tables[t].schema_name == "main"
            else (tables[t].schema_name, tables[t].name)))
        for table, names in sorted(numeric.items()):
            if len(names) < 3:
                continue
            rows = _select(connector, ref(table), names, settings.rows)
            columns = {n: [number(r[n]) for r in rows] for n in names}
            out += row_identities(table, columns, settings) + product_identities(table, columns, settings)
        for s in links:
            key = s.child_column
            found = _select(connector, ref(s.child), [key, *numeric[s.child]], settings.rows, order=key,
                            where=f"{_quote(connector.dialect, key)} IS NOT NULL")
            if not found:
                continue
            last = found[-1][key]  # the last key may be cut by the row limit: left out
            lines: dict[Any, list[dict[str, float | None]]] = {}
            for r in found:
                if r[key] != last:
                    lines.setdefault(r[key], []).append({n: number(r[n]) for n in numeric[s.child] if n != key})
            if not lines:
                continue
            header: dict[Any, dict[str, float | None]] = {}
            keys = list(lines)
            for start in range(0, len(keys), 100):
                part = keys[start:start + 100]
                where = "{} IN ({})".format(_quote(connector.dialect, s.parent_column), ", ".join(map(_literal, part)))
                for r in _select(connector, ref(s.parent), [s.parent_column, *numeric[s.parent]], len(part), where=where):
                    header[r[s.parent_column]] = {n: number(r[n]) for n in numeric[s.parent] if n != s.parent_column}
            out += line_identities(s.parent, header, s.child, lines, settings)
    finally:
        close = getattr(connector, "close", None)
        if close is not None:
            close()
    return out


def measured_file(connect: Callable[[Sequence[str]], Any], source_id: str, snapshot: Any, build: Any, service: Any) -> dict[str, bytes]:
    """The one Build-time call: {FILE: what was found}; a failure means no evidence, never a failed Build."""
    if build is None:
        return {}
    try:
        found = measure(connect, snapshot, build, Settings.read(service))
    except Exception:  # noqa: BLE001 - evidence is extra: the Build stands without it
        _LOG.warning("amounts_not_measured", exc_info=True)
        return {}
    return {FILE: json.dumps({source_id: [dataclasses.asdict(i) for i in found]}, sort_keys=True).encode("utf-8")}


def stored(store: Any, generation: int, source_id: str) -> list[Identity]:
    try:
        path = store.gen_dir(generation) / FILE
        if not path.exists():
            return []
        return [Identity(**{**d, "plus": tuple(d["plus"]), "minus": tuple(d["minus"])})
                for d in json.loads(path.read_text(encoding="utf-8")).get(source_id, ())]
    except Exception:  # noqa: BLE001
        _LOG.warning("amounts_not_read", exc_info=True)
        return []


# ------------------------------------------------------------------------------------------------ what the finding says

def apply(build: Any, found: Sequence[Identity], service: Any) -> Any:
    """Evidence on the column entries, one proposal line per table; no state, role or operation changes. A finding that names a
    column the catalogue does not show (hidden, protected) is left out whole."""
    if build is None or not found:
        return build
    settings = Settings.read(service)
    say = lambda key, **values: str(service.get_message(key, **values))  # noqa: E731
    shown = {e.id: e for e in build.entries if e.kind == gm.COLUMN and e.role != gm.R_PERSONAL}
    said: dict[str, list[str]] = {}
    proposals: dict[str, list[tuple[int, int, str, str]]] = {}
    wholes: dict[str, set[str]] = {}
    parts_of = [(i, [f"{i.child or i.table}.{c}" for c in i.plus], [f"{i.table}.{c}" for c in i.minus]) for i in found]
    for identity, plus, minus in parts_of:
        whole = f"{identity.table}.{identity.whole}"
        if not all(x in shown for x in (whole, *plus, *minus)):
            continue
        name = gm.spoken(identity.whole)
        up, down = [gm.spoken(c) for c in identity.plus], [gm.spoken(c) for c in identity.minus]
        if identity.kind == SUM:
            formula = " + ".join(up) + "".join(f" - {d}" for d in down)
        elif identity.kind == PRODUCT:
            formula = " x ".join(up)
            if down:
                formula = say("AMT-RATE" if identity.rate else "AMT-LESS", formula=formula, discount=down[0])
        else:
            formula = say("AMT-LINES", column=up[0], table=gm.spoken(identity.child.split(".")[-1]))
        key = {SUM: "AMT-EV-CONTAINS", PRODUCT: "AMT-EV-PRODUCT", LINES: "AMT-EV-LINES"}[identity.kind]
        said.setdefault(whole, []).append(say(key, whole=name, formula=formula))
        if identity.kind != PRODUCT:
            for part in plus:
                said.setdefault(part, []).append(say("AMT-EV-PART", whole=name))
                wholes.setdefault(part, set()).add(name.casefold())
            for part in minus if identity.kind == SUM else ():
                said.setdefault(part, []).append(say("AMT-EV-TAKEN", whole=name))
                wholes.setdefault(part, set()).add(name.casefold())
        rank = {SUM: 0, LINES: 1, PRODUCT: 2}[identity.kind]
        proposals.setdefault(identity.table, []).append(
            (rank, -len(up) - len(down), whole, say("AMT-PROPOSE", whole=name, formula=formula)))
    if not said:
        return build
    parts = {p for i, plus, _ in parts_of if i.kind == SUM for p in plus}
    chosen: dict[str, str] = {}
    for lines in proposals.values():
        top = sorted(line for line in lines if line[2] not in parts)
        if top and not (len(top) > 1 and top[0][:2] == top[1][:2]):
            chosen[top[0][2]] = top[0][3]

    def entry(e: Any) -> Any:
        if e.id not in said:
            return e
        names = e.names
        if e.id in wholes:  # a part is never offered for a word that means the whole (the admin's own word stays)
            barred = wholes[e.id] | settings.whole_words
            names = tuple(n for n in e.names if n[1] == "admin" or n[0].casefold() not in barred)
        return dataclasses.replace(e, names=names, evidence="; ".join([e.evidence, *said[e.id]]).strip("; "))

    return dataclasses.replace(build, entries=tuple(entry(e) for e in build.entries), proposals=tuple(
        dataclasses.replace(p, reason=f"{p.reason} {chosen[p.subject]}") if p.subject in chosen and not p.decision else p
        for p in build.proposals))
