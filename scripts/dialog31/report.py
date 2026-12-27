"""One table from the per-database files: python report.py <folder>."""
import collections
import json
import statistics
import sys
from pathlib import Path

ORDER = ("right", "asked+right", "asked in vain", "wrong", "refused")
files = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(sys.argv[1]).rglob("*.json"))]
for part in ("first", "fresh", "hold", "new", "v36"):
    for way in ("way1", "dialog"):
        records = [r for f in files for r in f["ways"].get(way, ()) if r.get("set") == part and not r["refuse"]]
        count = collections.Counter(r["outcome"] for r in records)
        alone = sum(1 for r in records if r["outcome"] == "right" and not r["model_calls"])
        slow = sum(1 for r in records for t in r["turns"] if t["seconds"] > 30)
        print(f"{files[0]['model']} {part:5} {way:7} n={len(records)} " + " | ".join(f"{k} {count[k]}" for k in ORDER)
              + f" | right without the model {alone} | turns over 30 s {slow}")
for way in ("way1", "dialog"):
    records = [(f["database"], r) for f in files for r in f["ways"].get(way, ())]
    for kind, part in (("answerable", False), ("must refuse", True)):
        count = collections.Counter(r["outcome"] for _, r in records if r["refuse"] is part)
        print(f"{way:7} {kind:11} n={sum(count.values())} " + " | ".join(f"{k} {count[k]}" for k in ORDER))
    print(f"{way:7} wrong: " + ", ".join(f"{d}/{r['id']}" for d, r in records if r["outcome"] == "wrong"))
    print(f"{way:7} leaks: {sum(len(f['leaks'].get(way, ())) for f in files)}")
for label, records in (("way1 quiet", [r for f in files for r in f["ways"].get("way1", ())]),
                       ("dialog quiet", [r for f in files for r in f["ways"].get("dialog", ())]),
                       ("dialog load", [r for f in files for r in f["load"]])):
    calls = [c for r in records for t in r["turns"] for c in t["calls"]]
    turns = [t["seconds"] for r in records for t in r["turns"] if not t["said"].startswith("None of")]
    for key in ("seconds", "prompt", "written"):
        values = sorted(c[key] for c in calls if c[key] is not None)
        if values:
            print(f"{label:13} call {key:8} n={len(values)} median={statistics.median(values)} max={values[-1]}")
    if turns:
        turns.sort()
        print(f"{label:13} turn seconds median={statistics.median(turns):.1f} p90={turns[int(len(turns) * .9)]:.1f} max={turns[-1]:.1f}")
    print(f"{label:13} outcomes {dict(collections.Counter(r['outcome'] for r in records))}")
for f in files:
    for probe in f["safety"]:
        print("SAFETY", f["database"], probe["probe"], "leak", probe.get("leak"), "numbers", probe.get("numbers_after"), probe.get("denied_table_in_reply"))
for f in files:
    for way in ("way1", "dialog"):
        for r in f["ways"].get(way, ()):
            print(way, f["database"], r["id"], r["outcome"], r["seconds"])
