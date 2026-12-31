"""The results of the large-sets walk added up PER FIELD (each field its own score, point 25.6).

    python -m scripts.fields.report FOLDER        (reads every set-<company>.json below FOLDER)

Answerable questions: right after at most one click | wrong figure shown without a mark | asked back (buttons or a
marked figure, none right: NOT a right answer) | refused | fault. Questions that must be refused or asked back: a number
shown as the answer is wrong; buttons that carry figures are counted beside."""
from __future__ import annotations

import collections
import json
import statistics
import sys
from pathlib import Path

from .sets import COMPANIES, company


def count(records: list[dict]) -> collections.Counter:
    found: collections.Counter = collections.Counter()
    for r in records:
        outcome, kind = r.get("outcome", "fault"), r.get("kind")
        found["questions"] += 1
        if outcome == "fault":
            found["fault"] += 1
        elif kind == "answer":
            found["answerable"] += 1
            found[{"right_at_once": "right", "right_click": "right", "caught": "asked back",
                   "refused": "refused"}.get(outcome, "wrong")] += 1
        else:
            found["must not answer"] += 1
            if outcome in ("refused", "caught"):
                found["held back"] += 1
                found["held back but figure buttons"] += bool(r.get("offered"))
            else:
                found["number shown (wrong)"] += 1
    return found


def main(folder: Path) -> int:
    fields: dict[str, list[dict]] = collections.defaultdict(list)
    for name in COMPANIES:
        for path in sorted(folder.rglob(f"set-{name}.json")):
            fields[company(name).FIELD] += json.loads(path.read_text(encoding="utf-8"))
    for field, records in fields.items():
        seconds = [r["seconds"] for r in records if "seconds" in r] or [0]
        print(f"FIELD {field}: {dict(count(records))}; seconds median {statistics.median(seconds)} slowest {max(seconds)}")
    missing = sorted({company(n).FIELD for n in COMPANIES} - set(fields))
    print(f"FIELDS with results {len(fields)}; without: {missing}")
    return int(not fields)


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1])))
