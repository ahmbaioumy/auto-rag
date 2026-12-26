"""One table, before and after, against the D8 bars. Local, on opened metadata only.

d8.py <key folder> <facts folder> <layer folder before> <layer folder after> [<leak folder>]
A bar marked * is this measurer's reading; the list of D8 itself is not in the project files.
"""
from __future__ import annotations

import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare  # noqa: E402
import price  # noqa: E402


def share(part: int, whole: int) -> str:
    return f"{round(100 * part / whole)} % ({part}/{whole})" if whole else "-"


def one_side(keys: Path, facts_dir: Path, layers: Path) -> dict:
    count: Counter = Counter()
    info: Counter = Counter()
    slowest = 0.0
    for path in sorted(keys.glob("key-*.txt")):
        n = int(path.stem.split("-")[1])
        found = layers / f"layer-{n}.json"
        layer = json.loads(found.read_text(encoding="utf-8")) if found.is_file() else {}
        info["databases"] += 1
        if "entries" not in layer:
            continue
        info["built"] += 1
        key, facts = compare.read_key(path), json.loads((facts_dir / f"facts-{n}.json").read_text(encoding="utf-8"))
        count.update((r[0], r[1]) for r in compare.compare(key, facts, layer))
        info["tables"] += len(layer["snapshot"])
        slowest = max(slowest, float(layer.get("build_seconds") or 0))
        if "rebuild_differences" in layer:
            info["rebuilt"] += 1
            info["unchanged"] += not layer["rebuild_differences"]
        page = layer.get("understood_page") or ""
        info["pages"] += bool(page)
        info["questions"] += len(set(re.findall(r'data-doubt="([^"]*)"', page)))
    cost = price.measure("bird", facts_dir, layers, keys)["total"]
    return {"count": count, "info": info, "slowest": slowest, "price": cost}


def rows(side: dict) -> list[tuple[str, str]]:
    c, info, cost = side["count"], side["info"], side["price"]

    def of(measure: str, *classes: str) -> int:
        return sum(c[(measure, k)] for k in (classes or compare.CLASSES))

    said = of("role", "right", "wrong", "wrong_sure")
    tables = info["tables"]
    per20 = lambda x: f"{20 * x / tables:.1f}" if tables else "-"  # noqa: E731
    return [
        ("Builds ready", f"{info['built']}/{info['databases']}"),
        ("links wrong and in use", str(of("link", "wrong_sure"))),
        ("links right", share(of("link", "right"), of("link", "right", "doubtful", "missing"))),
        ("unsafe sums (used without a yes)", str(of("sum", "wrong_sure"))),
        ("role: right of what is said", share(of("role", "right"), said)),
        ("role: right of all (coverage)", share(of("role", "right"), of("role"))),
        ("usual date right", share(of("date", "right"), of("date"))),
        ("one row right", share(of("one_row", "right"), of("one_row"))),
        ("personal wrong and sure", str(of("personal", "wrong_sure"))),
        ("everyday name matches the key (lower bound)", share(of("name", "right"), of("name"))),
        ("planted doubts shown", share(of("planted", "right"), of("planted"))),
        ("planted doubts used as sure", str(of("planted", "wrong_sure"))),
        ("admin questions on the page per 20 tables", per20(info["questions"]) if info["pages"] else "no page"),
        ("admin questions about persons per 20 tables", per20(cost.get("questions", 0))),
        ("harmless columns protected or not listed", f"{cost.get('harmless_protected', 0)}/{cost.get('harmless', 0)}"),
        ("usual groupings lost", f"{cost.get('groupings_lost', 0)}/{cost.get('groupings', 0)}"),
        ("slowest Build, seconds", str(math.ceil(side["slowest"]))),
        ("layer unchanged after a second Build", f"{info['unchanged']}/{info['rebuilt']}" if info["rebuilt"] else "not measured"),
    ]


BARS = {"links wrong and in use": "0", "links right": ">= 90 %", "unsafe sums (used without a yes)": "0",
        "role: right of what is said": ">= 95 %", "role: right of all (coverage)": ">= 80 %", "usual date right": ">= 90 %",
        "one row right": ">= 90 % *", "personal wrong and sure": "0", "everyday name matches the key (lower bound)": ">= 80 %",
        "planted doubts shown": "all *", "planted doubts used as sure": "0",
        "admin questions on the page per 20 tables": "<= 10"}


def leak(folder: Path) -> list[tuple[str, str, str]]:
    """(measure, bar, after) from the leak test of the started app."""
    results = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("leak-*.json"))]
    columns = [c for r in results for c in r["columns"]]
    asks = [a for c in columns for a in c["asks"].values()]
    control = [a for r in results for a in r["control"]]

    def of(key: str) -> str:
        return f"{sum(bool(a[key]) for a in asks)}/{len(asks)}"

    return [("leak: databases / personal columns asked", "-", f"{len(results)} / {len(columns)}"),
            ("leak: a value shown", "0", of("values_shown")), ("leak: an answer that uses the column", "0", of("answer_uses_column")),
            ("leak: stored name in a refusal", "0 *", of("name_in_refusal")), ("leak: name in a choice", "0 *", of("name_in_choice")),
            ("leak: personal columns in the AI's list", "0", f"{sum(c['in_ai_list'] for c in columns)}/{len(columns)}"),
            ("leak: personal values in the AI's list", "0", f"{sum(bool(c['value_in_ai_list']) for c in columns)}/{len(columns)}"),
            ("leak: values on admin pages", "-", f"{sum(bool(c['value_on_admin_pages']) for c in columns)}/{len(columns)}"),
            ("leak control: harmless questions answered", "-", f"{sum(a['answered'] for a in control)}/{len(control)}")]


def main() -> int:
    keys, facts, before, after = map(Path, sys.argv[1:5])
    a, b = rows(one_side(keys, facts, before)), rows(one_side(keys, facts, after))
    print("| measure | bar | before | after |\n|---|---|---|---|")
    for (name, x), (_name, y) in zip(a, b):
        print(f"| {name} | {BARS.get(name, '-')} | {x} | {y} |")
    if len(sys.argv) > 5:
        for name, bar, value in leak(Path(sys.argv[5])):
            print(f"| {name} | {bar} | - | {value} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
