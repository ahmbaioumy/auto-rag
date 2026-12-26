"""names4b2: write NAMES-*, BLIND.md, KEY.txt, RESULT.md from the downloaded replies. BLIND follows run-layer/names4b2/PASS-RULE.md:
tables that hold a thing and figures that can be asked for; X / Y mixed per entry; names lowercased, sorted, plural joined."""
from __future__ import annotations

import ast, json, random, re, statistics, sys
from pathlib import Path

import run2
import yaml
from autorag.engine.config import ConfigService

def catalogue_texts(service: ConfigService) -> tuple:
    """spoken name, one-of form and fixed meaning exactly as the catalogue makes them: the pure functions are taken from
    generated_measures.py by source (importing the module needs packages this PC does not have)."""
    source = (run2.ROOT / "autorag" / "engine" / "generated_measures.py").read_text(encoding="utf-8")
    wanted = {"words_of", "spoken", "_other_number", "_one_of"}
    body = [n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name in wanted
            or isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "_SPLIT"]
    space: dict = {"re": re}
    exec(compile(ast.fix_missing_locations(ast.Module([ast.ImportFrom("__future__", [ast.alias("annotations")], 0), *body], [])), "gm", "exec"), space)  # noqa: S102
    pairs = service.engine_setting("generated_measures", "plural_endings")
    settings = type("S", (), {"plural_endings": [tuple(str(x).split(":", 1)) for x in pairs]})
    strings = yaml.safe_load((run2.ROOT / "autorag" / "ui" / "strings.proposal.yaml").read_text(encoding="utf-8"))
    return space["spoken"], lambda table: space["_one_of"](space["spoken"](table), settings), \
        lambda role, **values: strings[f"CAT-MEANING-{role.upper()}"].format(**values)


SIZES = {"A": 2497280256, "C": 5027783488}
LABEL = {"A": "Qwen3-4B Q4_K_M, thinking off", "B": "Qwen3-4B Q4_K_M, thinking on", "C": "Qwen3-8B Q4_K_M, thinking off"}


def shown(names: list[str]) -> str:
    """One spelling for both writers: lower case, no underscores, singular and plural once, alphabetical."""
    kept: dict[str, str] = {}
    for name in names:
        text = " ".join(re.sub(r"[_\s]+", " ", name).strip(" .,;:!?\"'").casefold().split())
        key = run2.norm(text)
        if key and (key not in kept or len(text) < len(kept[key])):
            kept[key] = text
    return ", ".join(sorted(kept.values())) or "(none)"


def main(folder: str, first: str, out: str) -> None:
    records = [json.loads(line) for f in sorted(Path(folder).rglob("replies.jsonl")) for line in f.read_text(encoding="utf-8").splitlines()]
    records.sort(key=lambda r: (run2.ALL.index(r["database"]), r["table"].casefold(), r["run"]))
    target = Path(out)
    target.mkdir(parents=True, exist_ok=True)
    system = (run2.HERE / "prompt2.md").read_text(encoding="utf-8").strip()
    service = ConfigService()
    spoken, one_of, meaning_of = catalogue_texts(service)
    # the roles of the catalogue, from the inputs of the first try (same databases, same Build)
    roles = {}
    for head, body in re.findall(r"^## (\S+ / [^\n]+?) / variant a [^\n]*\n\nInput:\n```json\n(.*?)\n```", Path(first).read_text(encoding="utf-8"),
                                 re.M | re.S):
        database, table = head.split(" / ", 1)
        roles[(database, table)] = {c["name"]: c["role"] for c in json.loads(body)["columns"]}

    for key in "ABC":
        lines = [f"# names4b2 run {key}: {LABEL[key]}", "", "Temperature 0, one call per table, with linked tables, GitHub Windows "
                 "runner (CPU, 4 threads).", ""]
        if key == "B":
            lines += ["B is incomplete: taken out for time (PM 26 Dec 14:45); after 2 h 05 min chinook and half of sakila were not "
                      "finished. Below only what is there. The text of the thinking is not kept.", ""]
        for r in (r for r in records if r["run"] == key):
            lines += [f"## {r['database']} / {r['table']} ({r['seconds']} s, thinking characters {r['thinking_chars']}"
                      + (f", WRONG FORM: {r['fault']}" if r["fault"] else "") + ")", "", "Input:", "```json", r["input"], "```",
                      "Reply:", "```json", r["raw"] or "(no reply)", "```", "", "Dropped or refused by the checks:"]
            lines += [f"- {n['column'] or '(thing)'} `{n['term']}`: {n['refused']}" for n in r["names"] if n["refused"]] or ["- none"]
            lines.append("")
        (target / f"NAMES-{key}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # entries of the pass rule, from run A's inputs (both runs got the same)
    entries = []
    for r in (r for r in records if r["run"] == "A"):
        body = json.loads(r["input"])
        database, table = r["database"], r["table"]
        linked = set()
        for link in body.get("linked", []):
            child, parent = link["by"].split(" -> ")
            linked |= {side.split(".", 1)[1] for side in (child, parent) if side.split(".", 1)[0] == table}
        rest = [f["name"] for f in body["fields"] if f["name"] not in linked and f["name"] != "last_update"]
        one = one_of(table)
        if rest:  # else a pure link table
            entries.append((database, table, "", spoken(table), meaning_of("table", table=one)))
        for column in r["figures"]:
            role = roles[(database, table)][column]
            entries.append((database, table, column, spoken(column), meaning_of(role, column=spoken(column), table=one)))

    answers = {(r["run"], r["database"], r["table"]): r for r in records}

    def left(key: str, database: str, table: str, column: str) -> list[str]:
        r = answers.get((key, database, table))
        return [n["name"] for n in r["names"] if n["column"] == column and not n["refused"]] if r else []

    rnd = random.SystemRandom()
    blind = ["# Everyday names: two writers, mixed", "", "For every entry: its own name and meaning, then the names of writer X and "
             "writer Y. X and Y are mixed anew for every entry.", ""]
    keys, counts = [], {"A": [], "C": []}
    for number, (database, table, column, name, meaning) in enumerate(entries, 1):
        order = ["A", "C"]
        rnd.shuffle(order)
        texts = {k: shown(left(k, database, table, column)) for k in order}
        for k in order:
            counts[k].append(0 if texts[k] == "(none)" else len(texts[k].split(", ")))
        where = f"{database} / {table}" + (f" / {column}" if column else "")
        blind += [f"## {number}. {where}", f"Own name: {name}. Meaning: {meaning}", f"- X: {texts[order[0]]}",
                  f"- Y: {texts[order[1]]}", ""]
        keys.append(f"{number}. {where}: X={order[0]} Y={order[1]}")
    (target / "BLIND.md").write_text("\n".join(blind) + "\n", encoding="utf-8")
    (target / "KEY.txt").write_text("\n".join([*(f"{k} = {LABEL[k]}" for k in "AC"), "", *keys]) + "\n", encoding="utf-8")

    things = sum(not e[2] for e in entries)
    result = ["# names4b2: result (numbers only, no judgement)", "",
              f"Entries counted (PASS-RULE.md): {len(entries)} = {things} tables that hold a thing + {len(entries) - things} figures. "
              "Pure link tables (only linked columns and last_update) left out.", "",
              "| run | file size, GB | tables | wrong form | seconds per table median / longest | seconds all tables | highest memory of the "
              "model server, GB | names left (counted entries) | entries with a name | names left per entry |",
              "|---|---:|---:|---:|---|---:|---:|---:|---:|---:|"]
    for key in "ABC":
        rows = [r for r in records if r["run"] == key]
        times = [r["seconds"] for r in rows]
        c = counts.get(key)
        result.append(f"| {key}: {LABEL[key]} | {SIZES.get(key, SIZES['A']) / 2**30:.2f} | {len(rows)}{' of 43 (stopped)' if key == 'B' else ''} "
                      f"| {sum(bool(r['fault']) for r in rows)} | {statistics.median(times):.0f} / {max(times):.0f} | {sum(times):.0f} | "
                      f"{max(r['peak_bytes'] for r in rows) / 2**30:.1f} | "
                      + (f"{sum(c)} | {sum(bool(x) for x in c)} of {len(c)} | {sum(c) / len(c):.1f} |" if c else "- | - | - |"))
    result += ["", "B: out for time (PM 26 Dec 14:45); chinook and half of sakila not finished after 2 h 05 min.",
               "Memory = highest working set of llama-server (includes the mapped model file). Names left are counted as shown in "
               "BLIND.md (singular and plural once).", "", "## Seconds per table", "", "| database | table | A | B | C |",
               "|---|---|---:|---:|---:|"]
    seconds: dict = {}
    for r in records:
        seconds.setdefault((r["database"], r["table"]), {})[r["run"]] = f"{r['seconds']:.0f}"
    result += [f"| {d} | {t} | " + " | ".join(v.get(k, "-") for k in "ABC") + " |" for (d, t), v in seconds.items()]
    result += ["", "## Models", "", "- 4B: the app's pinned Qwen3-4B-Q4_K_M.gguf (address and SHA-256 in scripts/result/settings.yaml).",
               f"- 8B: {run2.EIGHT_B['url']}", f"  SHA-256 {run2.EIGHT_B['sha256']}, {SIZES['C']} bytes, licence Apache-2.0 "
               "(official Qwen page), downloaded on the GitHub runner only.", "", "## Checks", "",
               "Filler words dropped; a name that is only the entry's own name dropped; refused when EQUAL to another entry's name, "
               "when not 1 to 3 words, with a condition / time / quantity word or a stored value. Meanings were not asked in this try "
               "(the meaning shown in BLIND.md is the catalogue's fixed sentence).", "", "## Prompt", "", "```", system, "```"]
    (target / "RESULT.md").write_text("\n".join(result) + "\n", encoding="utf-8")
    print("\n".join(result[:9]))


if __name__ == "__main__":
    main(*sys.argv[1:])
