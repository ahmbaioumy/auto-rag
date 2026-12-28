"""The table of read-only runs, printed from the raw shard files and nothing else:  python scripts/bench/table.py <folder>..."""
from __future__ import annotations

import collections
import glob
import json
import sys


def main(folders: list[str]) -> None:
    print("| run | variant | read | right | wrong | cannot | none | taken right | taken wrong |")
    print("|---|---|---|---|---|---|---|---|---|")
    for folder in folders:
        by: dict[str, list] = collections.defaultdict(list)
        for path in glob.glob(folder + "/**/SHARD-*.json", recursive=True):
            with open(path, encoding="utf-8") as handle:
                shard = json.load(handle)
            by[shard.get("variant", "")].extend(shard["records"])
        for variant, records in sorted(by.items()):
            count: collections.Counter = collections.Counter()
            taken_wrong = []
            for record in records:
                reading = next((g for g in record.get("readings_ai", []) if g.get("kind") in ("direct", "plan")), {})
                verdict = reading.get("verdict", "none")
                count[verdict] += 1
                if reading.get("taken"):
                    count["taken_" + verdict] += 1
                    if verdict == "wrong":
                        taken_wrong.append(record["id"])
            print(f"| {folder.rstrip('/').split('/')[-1]} | {variant} | {len(records)} | {count['right']} | {count['wrong']} | "
                  f"{count['cannot']} | {count['none']} | {count['taken_right']} | {count['taken_wrong']} "
                  f"{' '.join(sorted(taken_wrong))} |")


if __name__ == "__main__":
    main(sys.argv[1:])
