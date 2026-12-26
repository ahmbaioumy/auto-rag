"""Which figure contains which, seen from the NUMBERS (names never prove anything).

Pure functions on a bounded number of rows (settings `generated_measures.amounts_*`):
`row_identities` total = sub + tax + freight - discount inside one row, `product_identities` line total = price x quantity (also
less a discount as rate or amount), `line_identities` header figure = sum of its lines over a proven link. An identity counts
only when it holds on nearly all rows, on enough rows with differing values, and no part can be left out; two explanations of
one figure give nothing. `measure` reads the rows at Build time, `apply` writes the finding on the catalogue entries and into
ONE proposal line per table (never a decision, never a Yes).

Costs: rows C(n,k)*2^(k-1) for k = 3..5 numeric columns (12 columns: 17,512 tries, each given up after the first 2 % of misses);
products n^3 (and n^4 with a discount); both stop at `amounts_max_combinations` (the longer sums are not searched then).

One equation can be read several ways (gross = net + x is also net = gross - x). The words of the columns only choose the side,
never claim an equation: at most one part may be neither a known addition (tax, freight) nor a known deduction (discount), else
the readings are equal and there is no evidence. Findings are measured at a Build; a data update marks them old.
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
    addition_words: frozenset[str] = frozenset()

    @classmethod
    def read(cls, service: Any) -> Settings:
        get = lambda key: service.engine_setting(_SECTION, "amounts_" + key)  # noqa: E731
        words = lambda key: frozenset(str(w).casefold() for w in get(key))  # noqa: E731
        return cls(int(get("rows")), float(get("strong_share")), int(get("min_rows")), int(get("min_distinct")),
                   int(get("max_combinations")), int(get("max_decimals")), words("deduction_words"), words("whole_words"),
                   words("addition_words"))


@dataclass(frozen=True)
class Identity:
    """`whole` = the sum of `plus` minus the sum of `minus`; PRODUCT: whole = factors (`plus`) less the discount (`minus`, a
    rate when `rate` is 1 or 100); LINES: whole = sum over `child` rows of `plus` (one column, or two factors, less the
    discount `minus`; empty = the lines make it up, but the numbers do not say from which columns). `old`: measured before the
    last data update."""
    kind: str
    table: str
    whole: str
    plus: tuple[str, ...]
    minus: tuple[str, ...] = ()
    child: str = ""
    rate: int = 0
    old: bool = False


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


def _may(columns: Columns, names: Sequence[str], test: Callable[[tuple[float, ...]], bool], settings: Settings) -> bool:
    """A quick no, before the rows are put together: most tries fail within the first rows."""
    left = _allowed(len(columns[names[0]]), settings)
    for row in zip(*(columns[n] for n in names)):
        if None not in row and not test(row):  # type: ignore[arg-type]
            left -= 1
            if left < 0:
                return False
    return True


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
    """The figure the others make up; "" = the numbers and the words do not say which."""
    has = gm._has  # noqa: SLF001
    taken = [n for n in terms if has(n, settings.deduction_words) and not any(v is not None and v < 0 for v in columns[n])]
    whole = ""
    if taken:
        signs = {terms[n] for n in taken}
        rest = [n for n, s in terms.items() if s in signs and n not in taken]
        whole = rest[0] if len(signs) == 1 and len(rest) == 1 else ""
    else:
        for sign in (1, -1):
            side = [n for n, s in terms.items() if s == sign]
            if len(side) == 1:
                whole = side[0]
                break
    unknown = [n for n in terms if n != whole and n not in taken and not has(n, settings.addition_words)]
    return whole if len(unknown) <= 1 else ""  # two unnamed parts: one of them may as well be taken off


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
            if spent > settings.max_combinations or not _may(columns, (whole, p, q),
                                                             lambda r: abs(r[1] * r[2] - r[0]) <= tol, settings):
                continue
            rows = _complete(columns, (whole, p, q))
            if not _enough(rows, 0, settings):
                continue
            if (_holds(rows, lambda r: abs(r[1] * r[2] - r[0]) <= tol, settings)
                    and all(not _holds(rows, lambda r, i=i: abs(r[i] - r[0]) <= tol, settings) for i in (1, 2))):
                plain.append(Identity(PRODUCT, table, whole, (p, q)))
        if not plain:
            for (p, q), d in itertools.product(itertools.combinations(others, 2), others):
                spent += 1
                if d in (p, q) or spent > settings.max_combinations:
                    continue
                values = [(0, lambda r: r[1] * r[2] - r[3])]
                if d in rates:
                    values.append((rates[d], lambda r, k=rates[d]: r[1] * r[2] * (1 - r[3] / k)))
                forms = [(rate, value) for rate, value in values
                         if _may(columns, (whole, p, q, d), lambda r: abs(value(r) - r[0]) <= tol, settings)]
                if not forms:
                    continue
                rows = _complete(columns, (whole, p, q, d))
                if not _enough(rows, 0, settings):
                    continue
                if math.fsum(abs(r[3]) for r in rows) >= math.fsum(abs(r[0]) for r in rows):
                    continue  # a discount is smaller than what is left: else the two only changed places
                for rate, value in forms:
                    if (_holds(rows, lambda r: abs(value(r) - r[0]) <= tol, settings)
                            and not _holds(rows, lambda r: abs(r[1] * r[2] - r[0]) <= tol, settings)
                            and all(not _holds(rows, lambda r, i=i: abs(r[i] - r[0]) <= tol, settings) for i in (1, 2))):
                        plain.append(Identity(PRODUCT, table, whole, (p, q), (d,), rate=rate))
        if len(plain) == 1 and not copies & {whole, *plain[0].plus, *plain[0].minus}:
            out.append(plain[0])
    return out


Line = Mapping[str, "float | None"]
_Term = tuple[tuple[str, ...], tuple[str, ...], int]  # (plus, minus, rate) of one line: a column, a product, a discounted product


def _value(line: Line, term: _Term) -> float | None:
    plus, minus, rate = term
    found = [line.get(c) for c in (*plus, *minus)]
    if None in found:
        return None
    if len(plus) == 1:
        return found[0]
    value = found[0] * found[1]  # type: ignore[operator]
    if not minus:
        return value
    return value * (1 - found[2] / rate) if rate else value - found[2]  # type: ignore[operator]


def _line_terms(lines: Sequence[Line], settings: Settings) -> list[_Term]:
    names = sorted({c for line in lines for c in line})
    seen = {c: {line.get(c) for line in lines} - {None} for c in names}
    pairs = [p for p in itertools.combinations([c for c in names if seen[c]], 2) if any(len(seen[c]) > 1 for c in p)]
    terms: list[_Term] = [((c,), (), 0) for c in names if len(seen[c]) > 1]
    terms += [(p, (), 0) for p in pairs]
    for p, d in itertools.product(pairs, names):
        if d in p or len(seen[d]) < 2 or min(seen[d]) < 0:  # type: ignore[type-var]
            continue
        top = max(seen[d])  # type: ignore[type-var]
        if top <= 100:
            terms.append((p, (d,), 1 if top <= 1 else 100))
        terms.append((p, (d,), 0))
    return terms[:settings.max_combinations]


def line_identities(table: str, header: Mapping[Any, Line], child: str, lines: Mapping[Any, Sequence[Line]],
                    settings: Settings) -> list[Identity]:
    """`header`: {key: {column: value}}; `lines`: {key: the line rows of it, whole (never cut)}."""
    every = [line for rows in lines.values() for line in rows]
    terms = _line_terms(every, settings)
    out = []
    for h in sorted({c for row in header.values() for c in row}):
        keys = [k for k, row in header.items() if row.get(h) is not None and lines.get(k)]
        if (sum(1 for k in keys if len(lines[k]) > 1) < settings.min_rows  # one line per header is a copy, not a sum
                or len({header[k][h] for k in keys}) < settings.min_distinct):
            continue
        heads = _decimals([header[k][h] for k in keys], settings.max_decimals)
        matches: list[_Term] = []
        for term in terms:
            places = max(heads, _decimals([line.get(c) for k in keys[:50] for line in lines[k] for c in term[0]],
                                          settings.max_decimals))
            unit = 0.5 * 10.0 ** -places if places else 0.0
            left, used = _allowed(len(keys), settings), 0
            for k in keys:
                found = [_value(line, term) for line in lines[k]]
                if None in found:
                    continue
                used += 1
                if abs(header[k][h] - math.fsum(found)) > unit * (len(found) + 1) + _SLACK:  # type: ignore[operator, arg-type]
                    left -= 1
                    if left < 0:
                        break
            if left >= 0 and used >= settings.min_rows:
                matches.append(term)
        if not matches:
            continue
        figures = {tuple(None if v is None else round(v, 6) for v in (_value(line, m) for line in every)) for m in matches}
        single = [m for m in matches if len(m[0]) == 1]
        if len(figures) != 1 or len(single) > 1:
            continue  # two different line figures, or two copies of one column
        unsure = any(len({line.get(c) for line in every}) == 1 for m in matches for c in m[0])  # a factor that is always 1
        chosen = ((), (), 0) if unsure else single[0] if single else matches[0] if len(matches) == 1 else ((), (), 0)
        out.append(Identity(LINES, table, h, chosen[0], chosen[1], child, chosen[2]))
    taken = [(i.plus, i.minus, i.rate) for i in out if i.plus]
    # two header figures for one line figure: a copy, no evidence
    return [i for i in out if not i.plus or taken.count((i.plus, i.minus, i.rate)) == 1]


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
    links = [s for s in build.link_states if (s.state == am.L_CONFIRMED or (s.state == am.L_UNCONFIRMED and s.why == am.W_DECLARED))
             and s.child_column and s.parent_column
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


def marked_old(raw: bytes, updated: Sequence[str]) -> bytes:
    """A data update: what was measured for an updated source is kept, but said to be old (the next Build measures again)."""
    try:
        doc = json.loads(raw.decode("utf-8"))
        return json.dumps({s: [{**d, "old": d.get("old", False) or s in updated} for d in found] for s, found in doc.items()},
                          sort_keys=True).encode("utf-8")
    except Exception:  # noqa: BLE001 - unreadable: nothing is kept as evidence
        return b"{}"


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
            of = gm.spoken(identity.child.split(".")[-1])
            figure = " x ".join(up)
            if down:
                figure = say("AMT-RATE" if identity.rate else "AMT-LESS", formula=figure, discount=down[0])
            formula = say("AMT-LINES", column=figure, table=of) if up else say("AMT-LINES-ANY", table=of)
        key = {SUM: "AMT-EV-CONTAINS", PRODUCT: "AMT-EV-PRODUCT", LINES: "AMT-EV-LINES"}[identity.kind]
        old = " " + say("AMT-OLD") if identity.old else ""
        said.setdefault(whole, []).append(say(key, whole=name, formula=formula) + old)
        if identity.kind != PRODUCT:
            goes_in = "AMT-EV-PART" if identity.kind == SUM or len(plus) == 1 else "AMT-EV-FACTOR"
            for part, said_key in (*((p, goes_in) for p in plus), *((m, "AMT-EV-TAKEN") for m in minus)):
                said.setdefault(part, []).append(say(said_key, whole=name) + old)
                wholes.setdefault(part, set()).add(name.casefold())
        rank = {SUM: 0, LINES: 1, PRODUCT: 2}[identity.kind]
        if identity.old:
            continue  # nothing is recommended from old figures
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
