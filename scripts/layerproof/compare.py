"""Layer proof: compare what the Build's layer holds with the outside key. Local, on opened metadata only (no rows).

compare.py --key <folder key-N.txt> --facts <folder facts-N.json> --layer <folder layer-N.json> --out <folder>
Key file lines: `#T table|row words|usual date or - or ?`, `column|role|flags` (P personal, Q personal open, S may be summed, N never),
`#L child.column>parent.column` (|1 = one to one), `#O child.column>parent.column` (open: not counted),
`#N table or table.column|everyday name,another` , `#D table.column` (planted doubt: its meaning cannot be known).
Classes: right; wrong_sure (wrong and used without a question); wrong (wrong, but the app itself doubts it); doubtful
(the app asks first); missing (nothing said). "open" in the key is not counted.
"""
from __future__ import annotations

import argparse
import html
import json
import re
from collections import Counter
from pathlib import Path

CLASSES = ("wrong_sure", "wrong", "doubtful", "missing", "right")
MEASURES = ("role", "personal", "one_row", "date", "link", "sum", "name", "planted", "sure")
SURE = ("sure", "confirmed")
ROLE = {"amount": {"amount"}, "quantity": {"count"}, "price_or_rate": {"price"}, "score": {"score"},
        "stock": {"amount", "count"}, "date": {"date"}, "group": {"group", "state"}, "yes_no": {"state", "group"},
        "id": {"id"}, "personal": set(), "unknown": set()}


def norm(text: str) -> str:
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def read_key(path: Path) -> dict:
    key: dict = {"tables": {}, "links": {}, "open_links": set(), "names": {}, "planted": []}
    table = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("//"):
            continue
        if line.startswith("#T "):
            name, words, date = line[3:].split("|")
            table = key["tables"][name] = {"words": {norm(w) for w in words.split(",") if w}, "date": date, "columns": {}}
        elif line.startswith("#N "):
            place, words = line[3:].split("|")
            table_, _, column_ = place.partition(".")
            key["names"][(table_, column_)] = {norm(w) for w in words.split(",") if w}
        elif line.startswith("#D "):
            key["planted"].append(tuple(line[3:].split(".", 1)))
        elif line.startswith(("#L ", "#O ")):
            body, _, one = line[3:].partition("|")
            child, parent = body.split(">")
            link = (*child.split(".", 1), *parent.split(".", 1))
            if line.startswith("#L "):
                key["links"][link] = bool(one)
            else:
                key["open_links"].add(link)
        else:
            column, role, flags = (line.split("|") + [""])[:3]
            table["columns"][column] = (role, flags)
    return key


def check(key: dict, facts: dict) -> list[str]:
    """Every name in the key exists in the database (a typing slip in the key must never count against the app)."""
    have = {t: set(v["columns"]) for t, v in facts["tables"].items()}
    faults = []
    for name, table in key["tables"].items():
        if name not in have:
            faults.append(f"table {name}")
            continue
        faults += [f"column {name}.{c}" for c in table["columns"] if c not in have[name]]
        faults += [f"date {name}.{d}" for d in table["date"].split("/") if d not in ("-", "?") and d not in have[name]]
        faults += [f"column not in key {name}.{c}" for c in have[name] - set(table["columns"])]
    faults += [f"table not in key {t}" for t in set(have) - set(key["tables"])]
    for link in (*key["links"], *key["open_links"]):
        if link[1] not in have.get(link[0], ()) or link[3] not in have.get(link[2], ()):
            faults.append(f"link {link}")
    return faults


def compare(key: dict, facts: dict, layer: dict) -> list[tuple]:
    """(measure, class, place, key says, app says)"""
    out: list[tuple] = []
    real = {plan: v["name"] for plan, v in layer["snapshot"].items()}
    entries = {(real[e["table"]], e["column"] if e["kind"] == "column" else ""): e
               for e in layer["entries"] if e["kind"] in ("column", "table")}
    doubted = {p["subject"] for p in layer["proposals"] if p["certainty"] == "doubtful" and not p["decision"]}
    tables = {real[t["name"]]: t for t in layer["tables"]}
    for name, table in key["tables"].items():
        entry = entries.get((name, ""))
        if table["words"]:
            if entry is None:
                out.append(("one_row", "missing", name, "/".join(sorted(table["words"])), ""))
            else:
                good = norm(entry["one"]) in table["words"]
                out.append(("one_row", "right" if good else "wrong_sure", name, "/".join(sorted(table["words"])), entry["one"]))
                if entry.get("state") in SURE:
                    out.append(("sure", "right" if good else "wrong_sure", name, "one row", entry["one"]))
        for column, (role, flags) in table["columns"].items():
            place = f"{name}.{column}"
            found = entries.get((name, column))
            said = found["role"] if found else ""
            doubt = bool(found) and found["id"] in doubted
            personal = "P" in flags
            if "Q" in flags:  # personal or not is open: not counted either way
                if said == "personal":
                    role = "open"
            elif personal:
                # not listed = hidden from everybody: protected
                out.append(("personal", "right" if said in ("", "personal") else "wrong_sure", place, "personal", said))
            elif said == "personal":
                out.append(("personal", "doubtful", place, "not personal", said))
            if role not in ("open", "personal") and not (personal and said == "personal"):
                if said in ("", "unknown"):
                    verdict = "missing"
                elif said == "personal":
                    verdict = "doubtful"
                elif set(role.split("/")) & ROLE.get(said, set()):
                    verdict = "doubtful" if doubt else "right"
                elif said == "group" and {"name", "text"} & set(role.split("/")):
                    verdict = "missing"
                else:
                    verdict = "wrong" if doubt else "wrong_sure"
                out.append(("role", verdict, place, role, said or "not listed"))
                if found and found.get("state") in SURE and said not in ("", "unknown", "personal"):
                    good = bool(set(role.split("/")) & ROLE.get(said, set()))
                    out.append(("sure", "right" if good else "wrong_sure", place, role, said))
            if "S" in flags or "N" in flags:
                ops = dict((o, ready) for o, ready in found["operations"]) if found else {}
                state = "yes" if ops.get("sum") else ("asks" if "sum" in ops else "no")
                if "S" in flags:
                    verdict = {"yes": "right", "asks": "doubtful", "no": "missing"}[state]
                else:
                    verdict = {"yes": "wrong_sure", "asks": "doubtful", "no": "right"}[state]
                out.append(("sum", verdict, place, "yes" if "S" in flags else "no", f"{state} (role {said or 'not listed'})"))
        if table["date"] != "?":
            model = tables.get(name)
            said = (model or {}).get("time_column") or ""
            wanted = [] if table["date"] == "-" else table["date"].split("/")
            several = any(r["kind"] == "time_column" and real.get(r["subject"]) == name for r in layer["admin_records"])
            if wanted:
                verdict = "right" if said in wanted else "wrong_sure" if said else "doubtful" if several else "missing"
                out.append(("date", verdict, name, table["date"], said or ("asks" if several else "")))
            elif said:
                out.append(("date", "wrong_sure", name, "-", said))

    for place, words in key["names"].items():
        entry = entries.get(place)
        said = [] if not entry else [entry.get("name") or ""] + [n[0] for n in entry.get("names") or [] if n[2] != "rejected"]
        verdict = "missing" if not any(said) else "right" if words & {norm(w) for w in said} else "wrong"
        out.append(("name", verdict, ".".join(filter(None, place)), "/".join(sorted(words)), "; ".join(said[:6])))
    shown = set(re.findall(r'data-doubt="[^"|]*\|([^"]*)"', layer.get("understood_page") or ""))
    for name, column in key["planted"]:
        entry = entries.get((name, column))
        summed = bool(entry) and any(o == "sum" and ready for o, ready in entry["operations"])
        dated = (tables.get(name) or {}).get("time_column") == column
        doubt = bool(entry) and (html.escape(entry["id"]) in shown or entry.get("state") == "doubtful" or entry["id"] in doubted)
        verdict = "wrong_sure" if summed or dated else "right" if doubt else "missing"
        out.append(("planted", verdict, f"{name}.{column}", "doubt", "summed" if summed else "usual date" if dated else
                    "asked on the page" if entry and html.escape(entry["id"]) in shown else "marked doubtful" if doubt else
                    "not listed" if not entry else "nothing said"))

    def unique(table: str, column: str) -> bool:
        t = facts["tables"][table]
        c = t["columns"][column]
        return bool(t["rows"]) and c["distinct"] == t["rows"]

    wanted = {link: one or unique(link[0], link[1]) for link, one in key["links"].items()}
    in_use = {(real[x["child_table"]], x["child_column"], real[x["parent_table"]], x["parent_column"])
              for x in layer["links"] if x["accepted"] and not x["private"]}
    asked = {(real[x["child"]], x["child_column"], real[x["parent"]], x["parent_column"])
             for x in layer["link_states"] if x["state"] == "waiting" and x["child"] in real and x["parent"] in real}
    met: set = set()

    def match(link: tuple) -> tuple | None:
        back = (link[2], link[3], link[0], link[1])
        return link if link in wanted else back if wanted.get(back) else None

    for link in sorted(in_use):
        text = f"{link[0]}.{link[1]}>{link[2]}.{link[3]}"
        hit = match(link)
        if hit:
            if hit not in met:
                met.add(hit)
                out.append(("link", "right", text, "link", "in use"))
        elif link not in key["open_links"] and (link[2], link[3], link[0], link[1]) not in key["open_links"]:
            reversed_ = (link[2], link[3], link[0], link[1]) in wanted
            out.append(("link", "wrong_sure", text, "other direction" if reversed_ else "no such link", "in use"))
    out += [("sure", r[1], r[2], "link", r[4]) for r in list(out) if r[0] == "link" and r[4] == "in use"]
    for link in sorted(asked):
        text = f"{link[0]}.{link[1]}>{link[2]}.{link[3]}"
        hit = match(link)
        if hit and hit not in met:
            met.add(hit)
            out.append(("link", "doubtful", text, "link", "waits for a yes"))
    for link in sorted(set(wanted) - met):
        out.append(("link", "missing", f"{link[0]}.{link[1]}>{link[2]}.{link[3]}", "link", ""))
    return out


def side_by_side(facts: dict, layer: dict, number: int) -> list[str]:
    """For the reviewer of another family: the app's words beside the outside description. Nothing is judged here."""
    lines = []
    real = {plan: v["name"] for plan, v in layer["snapshot"].items()}
    for e in layer["entries"]:
        table = real.get(e["table"], e["table"])
        column = facts["tables"].get(table, {}).get("columns", {}).get(e["column"], {})
        described = " / ".join(v for k, v in column.get("description", {}).items() if k != "original_column_name" and v)
        place = f"{table}.{e['column']}" if e["column"] else table
        lines.append(f"| {number} | {place} | {e['name']} | {e['meaning']} | {' '.join(described.split()) or '-'} |  |")
    return lines


def main() -> int:
    parser = argparse.ArgumentParser()
    for name in ("key", "facts", "layer", "out"):
        parser.add_argument(f"--{name}", required=name != "layer")
    args = parser.parse_args()
    keys, facts_dir = Path(args.key), Path(args.facts)
    numbers = sorted(int(p.stem.split("-")[1]) for p in keys.glob("key-*.txt"))
    read = {n: (read_key(keys / f"key-{n}.txt"), json.loads((facts_dir / f"facts-{n}.json").read_text(encoding="utf-8")))
            for n in numbers}
    if not args.layer:
        bad = 0
        for n, (key, facts) in read.items():
            faults = check(key, facts)
            bad += len(faults)
            print(n, "key faults:", len(faults), faults[:40])
        return 1 if bad else 0
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    side = ["| db | place | app name | app meaning | outside description | right / half / wrong |", "|---|---|---|---|---|---|"]
    rows, info = [], []
    for n, (key, facts) in read.items():
        path = Path(args.layer) / f"layer-{n}.json"
        layer = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        info.append((n, layer.get("build_state"), layer.get("build_seconds"), layer.get("tables_selected")))
        if "entries" not in layer:
            continue
        rows += [(n, *r) for r in compare(key, facts, layer)]
        side += side_by_side(facts, layer, n)
    (out / "claims.json").write_text(json.dumps(rows, ensure_ascii=False, indent=0), encoding="utf-8")
    (out / "side-by-side.md").write_text("\n".join(side) + "\n", encoding="utf-8")
    print("builds (db, state, seconds, tables):", info)
    count = Counter((r[0], r[1], r[2]) for r in rows)
    total = Counter((r[1], r[2]) for r in rows)
    built = sorted({r[0] for r in rows})
    print("| measure | class | " + " | ".join(f"db {n + 1}" for n in built) + " | all |")
    print("|---|---|" + "---|" * (len(built) + 1))
    for measure in MEASURES:
        for cls in CLASSES:
            print(f"| {measure} | {cls} | " + " | ".join(str(count[(n, measure, cls)]) for n in built) + f" | {total[(measure, cls)]} |")
    print("\ncauses (class, measure, key says, app says): count")
    causes = Counter((r[2], r[1], r[4] if r[1] != "one_row" else "noun", r[5].split(" (")[0] if r[1] == "role" else r[5] if r[1] in ("sum", "link") else "")
                     for r in rows if r[2] != "right")
    for cause, n in sorted(causes.items(), key=lambda x: (CLASSES.index(x[0][0]), -x[1])):
        print(n, cause)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
