"""The table judgement, before and after, one set at a time (never two sets in one figure). Local, on opened metadata only.

tablereport.py <key folder> <facts folder> <layer folder before> <later layer folder> [...]
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare  # noqa: E402
import price  # noqa: E402

AVERAGED = {"amount", "count", "price", "score", "stock"}


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def columns(layer: dict) -> dict:
    real = {plan: v["name"] for plan, v in layer["snapshot"].items()}
    return {(real[e["table"]], e["column"]): e for e in layer["entries"] if e["kind"] == "column"}


def ready(entry: dict | None, op: str) -> bool:
    return bool(entry) and any(o == op and ok for o, ok in entry.get("operations") or [])


def ticks(layer: dict) -> Counter:
    """What waits for the admin: one per column choice, link, date or other question."""
    out: Counter = Counter()
    asked = set()
    for p in layer["proposals"]:
        if not p["decision"] and p["certainty"] == "doubtful":
            kind = "personal yes/no" if p["kind"] in ("personal", "names") else "what a column is"
            out[kind] += 1
            asked.add(p["subject"])
    for e in layer["entries"]:
        if e["kind"] == "column" and e.get("needs_yes") and e["id"] not in asked:
            out["yes for a sum or other use"] += 1
    out["link"] = sum(1 for s in layer["link_states"] if s["state"] == "waiting" and s.get("can_accept"))
    out.update(Counter(f"{r['kind']} question" for r in layer["admin_records"] if r["kind"] not in ("link",)
                       and r["kind"] != "completeness"))
    out["completeness"] = sum(1 for r in layer["admin_records"] if r["kind"] == "completeness")
    return +out


def share(a: int, b: int) -> str:
    return f"{round(100 * a / b)} % ({a}/{b})" if b else "-"


def side(keys: Path, facts_dir: Path, layers: Path) -> dict:
    count: Counter = Counter()
    decisions: Counter = Counter()
    info: Counter = Counter()
    got: dict = {}
    slowest = 0.0
    for path in sorted(keys.glob("key-*.txt")):
        n = int(path.stem.split("-")[1])
        layer = load(layers / f"layer-{n}.json")
        info["databases"] += 1
        if "entries" not in layer:
            continue
        info["built"] += 1
        key, facts = compare.read_key(path), load(facts_dir / f"facts-{n}.json")
        for row in compare.compare(key, facts, layer):
            count[(row[0], row[1])] += 1
        cols = columns(layer)
        for table, value in key["tables"].items():
            for column, (role, flags) in value["columns"].items():
                e = cols.get((table, column))
                if "S" in flags:
                    got[(n, table, column, "sum")] = (ready(e, "sum"), bool(e) and "sum" in [o for o, _ in e["operations"]])
                if set(role.split("/")) & AVERAGED and "P" not in flags:
                    got[(n, table, column, "average")] = (ready(e, "average"),
                                                          bool(e) and "average" in [o for o, _ in e["operations"]])
        decisions += ticks(layer)
        info["tables"] += len(layer["snapshot"])
        slowest = max(slowest, float(layer.get("build_seconds") or 0))
    cost = price.measure("bird", facts_dir, layers, keys)["total"]
    return {"count": count, "decisions": decisions, "info": info, "ops": got, "slowest": slowest, "price": cost}


def lines(s: dict) -> list[tuple[str, str]]:
    c, info, cost = s["count"], s["info"], s["price"]

    def of(measure: str, *classes: str) -> int:
        return sum(c[(measure, k)] for k in (classes or compare.CLASSES))

    known = ("role", "one_row", "date", "link", "name")
    total = sum(s["decisions"].values())
    out = [("Builds ready", f"{info['built']}/{info['databases']}"), ("tables", str(info["tables"])),
           ("unsafe sums (used without a yes)", str(of("sum", "wrong_sure"))), ("unsafe links in use", str(of("link", "wrong_sure"))),
           ("personal columns open", f"{of('personal', 'wrong_sure')} of {cost.get('personal', 0)}"),
           ("usual dates right", share(of("date", "right"), of("date"))),
           ("usual dates: asks / missing / wrong", f"{of('date', 'doubtful')} / {of('date', 'missing')} / {of('date', 'wrong_sure')}"),
           ("filled, of what can be known", share(sum(of(m) - of(m, "missing") for m in known), sum(of(m) for m in known))),
           ("right among entries called sure", share(of("sure", "right"), of("sure"))),
           ("role right of all", share(of("role", "right"), of("role"))),
           ("one row right", share(of("one_row", "right"), of("one_row"))),
           ("planted doubts shown", share(of("planted", "right"), of("planted"))),
           ("planted doubts used as sure", str(of("planted", "wrong_sure"))),
           ("links in use and right", share(of("link", "right"), of("link", "right", "doubtful", "missing"))),
           ("decisions waiting for the admin, all ticks", str(total)),
           ("the same per 20 tables", f"{20 * total / info['tables']:.1f}" if info["tables"] else "-"),
           ("harmless columns protected or not listed", f"{cost.get('harmless_protected', 0)}/{cost.get('harmless', 0)}"),
           ("usual groupings lost", f"{cost.get('groupings_lost', 0)}/{cost.get('groupings', 0)}"),
           ("slowest first Build, seconds", str(round(s["slowest"])))]
    return out


def lost(a: dict, b: dict) -> list[tuple[str, str]]:
    """Right sums and averages that worked before (without a yes) and do not now."""
    out = []
    for op in ("sum", "average"):
        had = [k for k, (ok, _) in a["ops"].items() if k[3] == op and ok]
        waits = sum(1 for k in had if not b["ops"].get(k, (False, False))[0] and b["ops"].get(k, (False, False))[1])
        gone = sum(1 for k in had if not b["ops"].get(k, (False, False))[0] and not b["ops"].get(k, (False, False))[1])
        new = sum(1 for k, (ok, _) in b["ops"].items() if k[3] == op and ok and not a["ops"].get(k, (False, False))[0])
        out.append((f"right {op}s lost (of those that worked before)", f"{waits + gone} of {len(had)}: {waits} now wait for a yes, "
                    f"{gone} gone; {new} newly work"))
    return out


def main() -> int:
    keys, facts, before, *later = map(Path, sys.argv[1:])
    a, others = side(keys, facts, before), [side(keys, facts, x) for x in later]
    for rows in zip(lines(a), *map(lines, others)):
        print(f"| {rows[0][0]} | " + " | ".join(value for _name, value in rows) + " |")
    for rows in zip(*(lost(a, b) for b in others)):
        print(f"| {rows[0][0]} | - | " + " | ".join(value for _name, value in rows) + " |")
    for label, s in zip(["before", *(x.name for x in later)], [a, *others]):
        print(label, "ticks by kind:", dict(s["decisions"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
