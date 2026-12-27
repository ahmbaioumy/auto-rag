"""Personal columns found and the price of protecting them. Local, on opened metadata only.

price.py <facts folder> <layer folder> <mode: bird KEYFOLDER | fresh KEYFOLDER> [<before layer folder>]
Protected = the layer calls the column personal or does not list it at all.
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare  # noqa: E402

GROUPING = re.compile(r"city|town|categor|status|type|segment|country|county|state|region|district|nationality|major|college|"
                      r"department|product|description|name|genre|league|team|canton|commune|libell|title|position|park|"
                      r"speciality|class", re.I)
ASKING = {"personal", "names"}


def key_of(kind: str, folder: Path, n: int) -> tuple[set, set]:
    """(personal columns, columns not counted)."""
    if kind == "fresh":
        data = json.loads((folder / f"key-{n}.json").read_text(encoding="utf-8"))
        return {tuple(x) for x in data["personal"]}, {tuple(x) for x in data["open"]}
    key = compare.read_key(folder / f"key-{n}.txt")
    personal = {(t, c) for t, v in key["tables"].items() for c, (_r, flags) in v["columns"].items() if "P" in flags}
    return personal, {(t, c) for t, v in key["tables"].items() for c, (_r, flags) in v["columns"].items() if "Q" in flags}


def state(layer: dict) -> tuple[dict, dict]:
    """(table, column) -> role of every listed column; (table, column or card) -> the question asked about a person."""
    real = {plan: v["name"] for plan, v in layer["snapshot"].items()}
    roles = {(real[e["table"]], e["column"]): e["role"] for e in layer["entries"] if e["kind"] == "column"}
    asked = {(real.get(p["table"], p["table"]), p["column"]): p["kind"] for p in layer["proposals"]
             if p["kind"] in ASKING and not p["decision"]}
    return roles, asked


def measure(kind: str, facts: Path, layers: Path, keys: Path) -> dict:
    total: Counter = Counter()
    lists: dict[str, list] = {"leaking": [], "harmless_protected": [], "groupings_lost": []}
    per_db = []
    for path in sorted(layers.glob("layer-*.json")):
        n = int(path.stem.split("-")[1])
        layer = json.loads(path.read_text(encoding="utf-8"))
        meta = json.loads((facts / f"facts-{n}.json").read_text(encoding="utf-8"))
        if "entries" not in layer:
            per_db.append((n, "no layer", layer.get("build_state")))
            continue
        personal, skipped = key_of(kind, keys, n)
        roles, asked = state(layer)
        one: Counter = Counter(tables=len(layer["snapshot"]))
        for table, value in meta["tables"].items():
            for column, facts_of in value["columns"].items():
                place = (table, column)
                protected = roles.get(place, "personal") == "personal"
                one["columns"] += 1
                if place in personal:
                    one["personal"] += 1
                    one["found" if protected else "wrong_sure"] += 1
                    if not protected:
                        lists["leaking"].append((n, table, column, roles[place], place in asked, value["rows"]))
                elif place not in skipped:
                    one["harmless"] += 1
                    one["harmless_protected"] += protected
                    grouping = bool(GROUPING.search(column)) and facts_of["type"].upper()[:3] not in ("REA",)
                    one["groupings"] += grouping
                    one["groupings_lost"] += grouping and protected
                    if protected:
                        lists["harmless_protected"].append((n, table, column, roles.get(place, "not listed")))
                        if grouping:
                            lists["groupings_lost"].append((n, table, column, roles.get(place, "not listed")))
        one["questions"] = len(asked)
        one["questions_needless"] = sum(1 for (t, c) in asked if c != "*names" and (t, c) not in personal and (t, c) not in skipped)
        total += one
        per_db.append((n, dict(one)))
    return {"total": dict(total), "per_db": per_db, "lists": lists}


if __name__ == "__main__":
    facts_dir, layer_dir, kind_, key_dir = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4])
    result = measure(kind_, facts_dir, layer_dir, key_dir)
    print("total", result["total"])
    for row in result["per_db"]:
        print(row)
    for name, rows in result["lists"].items():
        print(name, len(rows))
        for row in rows:
            print("  ", row)
