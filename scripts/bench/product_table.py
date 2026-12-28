"""The product figures of bench runs, from the raw shard files:  python scripts/bench/product_table.py <base> <new>"""
from __future__ import annotations

import glob
import json
import sys
from pathlib import Path

import judge
import yaml

STRINGS = yaml.safe_load((Path(__file__).parent / "strings.yaml").read_text(encoding="utf-8"))
SIX = ("s03", "s08", "s10", "s22", "s32", "s75")


def load(folder: str) -> dict[str, dict]:
    out = {}
    for path in glob.glob(folder + "/**/SHARD-*.json", recursive=True):
        with open(path, encoding="utf-8") as handle:
            out.update({r["id"]: r for r in json.load(handle)["records"]})
    return out


def right(reply: dict, key: list) -> bool:
    return bool(reply.get("text")) and judge._reply_matches({}, reply, [tuple(r) for r in key])  # noqa: SLF001


def figures(rows: dict[str, dict]) -> dict[str, list[str]]:
    names = ("right at once", "right after one click (first)", "right only on a later button", "WRONG at once",
             "wrong reading offered on a card", "rightly refused", "refused although answerable")
    out: dict[str, list[str]] = {n: [] for n in names}
    for i, r in sorted(rows.items()):
        replies, choices = r.get("replies") or [], (r.get("card") or {}).get("choices") or []
        answerable = r["expected_kind"] == "answer"
        good = [answerable and right(x, r["key"]) for x in replies]
        wrong = [bool(x.get("text")) and not ok for x, ok in zip(replies, good)]
        if not choices and good[:1] == [True]:
            out["right at once"].append(i)
        if not choices and wrong[:1] == [True]:
            out["WRONG at once"].append(i)
        if choices and good[:1] == [True]:
            out["right after one click (first)"].append(i)
        elif choices and any(good):
            out["right only on a later button"].append(i)
        if choices and any(wrong):
            out["wrong reading offered on a card"].append(i)
        if not answerable and not any(wrong):
            out["rightly refused"].append(i)
        if answerable and not any(good) and not any(wrong):
            out["refused although answerable"].append(i)
    return out


def main(folders: list[str]) -> None:
    for folder in folders:
        rows = load(folder)
        seconds = sorted(r.get("seconds", 0) for r in rows.values())
        calls = sorted((r.get("card") or {}).get("seconds", 0) for r in rows.values())
        print(f"== {folder}: sentences {len(rows)}")
        for name, ids in figures(rows).items():
            print(f"  {name}: {len(ids)} {' '.join(ids) if name != 'refused although answerable' else ''}")
        if seconds:
            print(f"  seconds (question+click) median {seconds[len(seconds) // 2]} slowest {seconds[-1]} over30: "
                  f"{[i for i, r in rows.items() if r.get('seconds', 0) > 30]} | first reply median {calls[len(calls) // 2]} "
                  f"slowest {calls[-1]}")
        for i in SIX:
            r = rows.get(i)
            if r:
                shown = [(x.get("text") or x.get("message_id"), right(x, r["key"])) for x in r.get("replies") or []]
                print(f"  {i} card={(r.get('card') or {}).get('choices')} -> {shown}")
        pairs: dict[str, list] = {}
        for r in rows.values():
            if r.get("pair"):
                pairs.setdefault(r["pair"], []).append(r)
        danger = []
        for pair in pairs.values():
            for one, other in ((pair[0], pair[-1]), (pair[-1], pair[0])):
                first = (one.get("replies") or [{}])[0]
                if one is not other and (one.get("card") or {}).get("choices") and first.get("text") \
                        and other["key"] and one["key"] != other["key"] and right(first, other["key"]) \
                        and not right(first, one["key"]):
                    danger.append(one["id"])
        print(f"  pairs {len(pairs)}: card with the OTHER meaning first: {sorted(danger)}")


if __name__ == "__main__":
    main(sys.argv[1:])
