"""Auto-discovery feasibility probe (NOT product code).

Purpose: show, with evidence, that the structure and maths of an unknown database can be
discovered from the data alone - no domain pack, no column-name dictionary, no LLM.
Every rule below is generic (works on any industry). Names are only printed, never used.

Usage:  python3 -I auto_discovery_probe.py <db.sqlite> [<db2.sqlite> ...]
Output: per table - grain (minimal unique column set), time columns, measures,
        discovered identities (a = b + c, a = b - c + d), ratio columns (a ~ b / c),
        snapshot pairs (close(t) = open(t+1)) and cross-table key links.
Thresholds are probe constants, not product settings (the product reads them from config).
"""
import itertools
import re
import sqlite3
import sys
from datetime import datetime

TOL = 1e-6          # absolute tolerance for identities
MATCH_SHARE = 0.995 # share of rows that must satisfy a rule
MAX_UCC = 3         # largest key size tested
DATE_RX = re.compile(r"^\d{4}-\d{2}(-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?)?$")


def load(con, table):
    cur = con.execute(f'SELECT * FROM "{table}"')
    cols = [d[0] for d in cur.description]
    return cols, cur.fetchall()


def profile_column(values):
    non_null = [v for v in values if v is not None]
    if not non_null:
        return "empty"
    if all(isinstance(v, (int, float)) for v in non_null):
        return "number"
    if all(isinstance(v, str) and DATE_RX.match(v) for v in non_null):
        return "time"
    return "text"


def minimal_ucc(cols, rows, candidates):
    for size in range(1, MAX_UCC + 1):
        for combo in itertools.combinations(candidates, size):
            idx = [cols.index(c) for c in combo]
            keys = {tuple(r[i] for i in idx) for r in rows}
            if len(keys) == len(rows):
                return list(combo)
    return None


SCREEN_ROWS = 300   # rules are screened on a sample, then confirmed on every row


def holds(rows, fn):
    return share(rows[:SCREEN_ROWS], fn) >= MATCH_SHARE and share(rows, fn) >= MATCH_SHARE


def share(rows, fn):
    ok = 0
    for r in rows:
        try:
            ok += bool(fn(r))
        except (TypeError, ZeroDivisionError):
            pass
    return ok / len(rows) if rows else 0


def identities(cols, rows, measures):
    found = []
    ix = {c: cols.index(c) for c in measures}
    nonzero = {c: share(rows, lambda r, i=ix[c]: r[i] not in (0, None)) for c in measures}
    usable = [c for c in measures if nonzero[c] > 0.2]
    for a in usable:
        for b, c in itertools.combinations([m for m in usable if m != a], 2):
            if holds(rows, lambda r: abs(r[ix[a]] - r[ix[b]] - r[ix[c]]) <= TOL):
                found.append(f"{a} = {b} + {c}")
    for a in usable:
        parts = [m for m in usable if m != a and share(rows[:SCREEN_ROWS], lambda r, i=ix[m]: r[i] <= r[ix[a]] + TOL) == 1]
        for k in (3, 4):
            for combo in itertools.combinations(parts, k):
                if holds(rows, lambda r: abs(r[ix[a]] - sum(r[ix[m]] for m in combo)) <= TOL):
                    found.append(f"{a} = " + " + ".join(combo))
    for a in usable:
        others = [m for m in usable if m != a]
        for b, c, d in itertools.permutations(others, 3):
            if c < d and holds(rows, lambda r: abs(r[ix[a]] - (r[ix[b]] + r[ix[c]] - r[ix[d]])) <= TOL):
                found.append(f"{a} = {b} + {c} - {d}")
    return found


def ratios(cols, rows, measures):
    found = []
    ix = {c: cols.index(c) for c in measures}
    for a in measures:
        for b, c in itertools.permutations([m for m in measures if m != a], 2):
            def ok(r):
                if not r[ix[c]]:
                    return True
                q = r[ix[b]] / r[ix[c]]
                return abs(r[ix[a]] - q) <= 1e-3 * max(1, abs(q)) or abs(r[ix[a]] - 100 * q) <= 1e-1
            if holds(rows, ok) and share(rows, lambda r: r[ix[c]] not in (0, None)) > 0.5:
                found.append(f"{a} ~ {b} / {c}  -> {a} is a ratio: never summed; computed as SUM({b})/SUM({c})")
    return found


def snapshot_pairs(cols, rows, grain, measures, time_cols):
    """close(t) = open(t+1) for the same entity -> a stock/level measure (semi-additive)."""
    found = []
    if not grain or not time_cols:
        return found
    t = next((c for c in grain if c in time_cols), None)
    ents = [c for c in grain if c != t]
    if t is None:
        return found
    ti = cols.index(t)
    ei = [cols.index(e) for e in ents]
    series = {}
    for r in rows:
        series.setdefault(tuple(r[i] for i in ei), []).append(r)
    for a, b in itertools.permutations(measures, 2):
        ai, bi = cols.index(a), cols.index(b)
        total = good = 0
        for s in series.values():
            s.sort(key=lambda r: r[ti])
            for prev, nxt in zip(s, s[1:]):
                total += 1
                good += abs(prev[ai] - nxt[bi]) <= TOL
        if total and good / total >= MATCH_SHARE:
            found.append(f"{a}(t) = {b}(t+1) -> {a}/{b} are stock levels: take LAST/FIRST over time, never SUM")
    return found


def key_links(tables):
    """Inclusion dependency: values of X.a are a subset of Y.b, and Y.b is unique."""
    links = []
    for (tx, (cx, rx)), (ty, (cy, ry)) in itertools.permutations(tables.items(), 2):
        for b in cy:
            vb = [r[cy.index(b)] for r in ry]
            if len(set(vb)) != len(vb) or len(vb) < 2 or isinstance(vb[0], float):
                continue
            sb = set(vb)
            for a in cx:
                va = {r[cx.index(a)] for r in rx if r[cx.index(a)] is not None}
                if len(va) >= 2 and va <= sb and not all(isinstance(v, str) and DATE_RX.match(v) for v in va):
                    links.append(f"{tx}.{a} -> {ty}.{b}  ({len(va)}/{len(sb)} values used)")
    return links


def main(path):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    tables = {t: load(con, t) for t in names}
    print(f"\n=== {path}: {len(names)} tables ===")
    for t, (cols, rows) in tables.items():
        if not rows:
            continue
        kinds = {c: profile_column([r[i] for r in rows]) for i, c in enumerate(cols)}
        time_cols = [c for c, k in kinds.items() if k == "time"]
        nums = [c for c, k in kinds.items() if k == "number"]
        low_card = [c for c in cols if len({r[cols.index(c)] for r in rows}) < len(rows)]
        ints = [c for c in nums if all(isinstance(r[cols.index(c)], int) for r in rows)]
        id_like = [c for c in cols if kinds[c] == "text" or c in ints]
        # accidental keys: a continuous measure that happens to be unique is never a grain
        grain = minimal_ucc(cols, rows, [c for c in id_like if c not in time_cols]) if not time_cols else None
        if time_cols:
            grain = minimal_ucc(cols, rows, time_cols + [c for c in id_like if c not in time_cols])
        measures = [c for c in nums if c not in (grain or [])]
        print(f"\n[{t}] rows={len(rows)} grain={grain} time={time_cols}")
        print(f"  measures({len(measures)}): {measures}")
        for line in identities(cols, rows, measures) + ratios(cols, rows, measures) + \
                snapshot_pairs(cols, rows, grain, measures, time_cols):
            print("   *", line)
    print("\n  key links (inclusion dependencies):")
    for line in key_links(tables):
        print("   ->", line)


if __name__ == "__main__":
    t0 = datetime.now()
    for p in sys.argv[1:]:
        main(p)
    print(f"\nelapsed {(datetime.now() - t0).total_seconds():.1f}s")
