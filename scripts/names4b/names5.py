"""PM check names5 (26 Dec): the same local 4B model, another method - many candidates, then the model chooses. Measuring tool only.

Runs on ANY SQLite database, on a GitHub Windows runner:
    python scripts/names4b/names5.py --databases chinook,some/own.sqlite --out out
    python scripts/names4b/names5.py --report <folder with replies.jsonl> --out <folder>
Candidates: (a) the prompt of L3 (layer_words.md, copied), (b) the prompt of names4b2, (c) Open English WordNet noun synonyms of
the entry's head word (tables only). Code checks, then ONE short choice call per entry, with two planted wrong words."""
from __future__ import annotations

import argparse, contextlib, dataclasses, json, os, random, re, shutil, statistics, tempfile, time, zipfile
from pathlib import Path

import run
import run2

HERE, ROOT, rt, real, SETTINGS = run.HERE, run.ROOT, run.rt, run.real, run.SETTINGS
# Open English WordNet 2025, licence CC BY 4.0 (built on Princeton WordNet, WordNet licence); loaded on the runner only
WORDNET = ("https://github.com/globalwordnet/english-wordnet/releases/download/2025-edition/english-wordnet-2025-json.zip",
           "7d749f6e2c39e6970e4997839dcf6e42fd281f3c2fae0171d2192bae8cfa4b51")
LIMITS = {"tokens_base": 600, "tokens_per_column": 110, "tokens_max": 6000, "length": 40, "meaning": 240,
          "table_names": 8, "column_names": 4, "verbs": 4, "dictionary_words": 40}  # the L3 limits, and a cap for c
PLANTED = 2
FALLBACK = ["umbrella", "volcano", "bicycle", "violin", "glacier"]  # planted when the database offers no unrelated word
CHOOSE = ("You check words for one entry of a company's figures. Some of the words may be wrong or mean something else. Choose "
          "only the words a colleague would really use in a talk for exactly this entry. Choosing none is allowed.")
ASK_THING = "Which of these words would a colleague use for exactly THIS? Answer with the numbers."
ASK_FIGURE = ('This entry is a figure. People ask for figures in talk such as "how much did we make / earn / take in / spend". '
              "Which of these words would a colleague use when asking for exactly THIS figure? Answer with the numbers.")
VARIANTS = {"with": "abc", "without": "ab"}


def wordnet(path: Path) -> dict[str, list[str]]:
    """lemma (lower case) -> noun synonyms of all its senses, from the JSON release."""
    synsets: dict[str, list[str]] = {}
    senses: dict[str, list[str]] = {}
    with zipfile.ZipFile(path) as packed:
        for name in packed.namelist():
            if not name.endswith(".json"):
                continue
            data = json.loads(packed.read(name))
            if Path(name).name.startswith("entries"):
                for lemma, parts in data.items():
                    for pos, value in parts.items():
                        if pos.startswith("n"):
                            senses.setdefault(lemma.casefold(), []).extend(s["synset"] for s in value.get("sense", []))
            else:
                synsets.update({key: value["members"] for key, value in data.items()
                                if isinstance(value, dict) and "members" in value})
    return {lemma: list(dict.fromkeys(w for i in ids for w in synsets.get(i, []) if w.casefold() != lemma))
            for lemma, ids in senses.items()}


def synonyms(book: dict[str, list[str]], own: str) -> list[str]:
    words = own.casefold().split()
    heads = dict.fromkeys([own.casefold(), words[-1], run2.singular(words[-1])]) if words else {}
    found = list(dict.fromkeys(w.replace("_", " ") for h in heads for w in book.get(h, [])))
    return found[:LIMITS["dictionary_words"]]


def layer_input(data: dict, table: str) -> tuple[dict, list[str]]:
    """What L3 (layer_learn.table_inputs) sends: no personal column, no role "unknown", linked tables."""
    def columns(name: str) -> list[dict]:
        return [{"name": c["name"], "type": c["type"], **({"role": c["role"]} if c["role"] != "unknown" else {})}
                for c in data["tables"].get(name, []) if c["role"] != "personal"]

    sent: dict = {"table": table, "columns": columns(table)}
    linked = [{"link": f"{a}.{b} -> {c}.{d}", "table": c if a == table else a, "columns": columns(c if a == table else a)}
              for a, b, c, d in data["links"] if table in (a, c)]
    if linked:
        sent["linked_tables"] = linked
    return sent, [c["name"] for c in sent["columns"]]


def layer_schema(columns: list[str]) -> dict:
    text = {"type": "string", "minLength": 1, "maxLength": LIMITS["meaning"]}
    words = lambda most: {"type": "array", "maxItems": most,  # noqa: E731
                          "items": {"type": "string", "minLength": 1, "maxLength": LIMITS["length"]}}
    column = {"type": "object", "properties": {
        "column": {"type": "string", **({"enum": columns} if columns else {})}, "meaning": text,
        "everyday_names": words(LIMITS["column_names"]), "asked_as": words(LIMITS["verbs"])},
        "required": ["column", "meaning", "everyday_names", "asked_as"], "additionalProperties": False}
    props = {"table_is": text, "one_row_is": text, "table_names": words(LIMITS["table_names"]),
             "columns": {"type": "array", "minItems": len(columns), "maxItems": len(columns), "items": column}}
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def entries_of(data: dict) -> list[dict]:
    """Tables that hold a thing (not pure link tables) and figures: the entries of the pass rule."""
    out = []
    for table, columns in data["tables"].items():
        linked = {b for a, b, _c, _d in data["links"] if a == table} | {d for _a, _b, c, d in data["links"] if c == table}
        _given, figures, _groups = run2.thing_input(data, table)
        known = {e["column"]: e for e in data["entries"] if e["table"].casefold() == table.casefold() and
                 (e["kind"] == "column" or e["kind"] == "table")}
        spoken = known.get("", {}).get("name") or run2.norm(table)
        if [c for c in columns if c["name"] not in linked and c["name"] != "last_update"]:
            out.append({"table": table, "column": "", "own": spoken, "meaning": known.get("", {}).get("meaning", ""),
                        "columns": [c["name"] for c in columns]})
        for column in figures:
            entry = known.get(column, {})
            out.append({"table": table, "column": column, "own": entry.get("name") or run2.norm(column),
                        "meaning": entry.get("meaning", ""), "columns": [c["name"] for c in columns]})
    return out


def candidates(data: dict, entry: dict, a: dict, b: dict, book: dict) -> tuple[dict[str, dict], list[dict]]:
    """Checked candidates of one entry {key: {word, sources}} and what the checks refused."""
    table, column = entry["table"], entry["column"]
    said: dict[str, list[str]] = {"a": [], "b": [], "c": []}
    if column:
        for row in a.get("columns", []):
            if row.get("column") == column:
                said["a"] = [*row.get("everyday_names", []), *row.get("asked_as", [])]
        for row in b.get("figures", []):
            if row.get("column") == column:
                said["b"] = list(row.get("words", []))
    else:
        said["a"] = list(a.get("table_names", []))
        said["b"] = [*b.get("one", []), *b.get("many", [])]
        said["c"] = synonyms(book, entry["own"])
    found: dict[str, dict] = {}
    refused = []
    for source, words in said.items():
        reply = {"figures": [{"column": column, "words": words}]} if column else {"one": words}
        for n in run2.check_names(data, table, reply):
            if n["refused"]:
                refused.append({"source": source, "term": n["term"], "why": n["refused"]})
                continue
            text = " ".join(n["name"].replace("_", " ").split()).strip(" .,;:\"'").casefold()
            item = found.setdefault(run2.norm(text), {"word": text, "sources": ""})
            if len(text) < len(item["word"]):
                item["word"] = text
            if source not in item["sources"]:
                item["sources"] += source
    return found, refused


def ask(args: argparse.Namespace) -> None:
    work = Path(tempfile.mkdtemp(prefix="names5-", dir=os.environ.get("RUNNER_TEMP"))).resolve()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    os.environ["PYTHONUTF8"] = "1"
    real.fetch(WORDNET[0], work / "wordnet.zip", WORDNET[1])
    book = wordnet(work / "wordnet.zip")
    print(f"WORDNET lemmas={len(book)} customer={book.get('customer')}", flush=True)
    assert book.get("customer"), "the dictionary was not read"
    built = [run.build_one(name, work) for name in args.databases.split(",")]
    model = work / str(SETTINGS["model_file"])
    real.fetch(str(SETTINGS["model_url"]), model, str(SETTINGS["model_sha256"]))
    real.fetch(real.LLAMA_ZIP_URL, work / "llama.zip", real.LLAMA_ZIP_SHA256)
    with zipfile.ZipFile(work / "llama.zip") as packed:
        packed.extractall(work / "llama")
    shutil.copytree(next((work / "llama").rglob("llama-server.exe")).parent, ROOT / "autorag_staging" / "llama_cpp",
                    dirs_exist_ok=True)
    from autorag.engine.app_model import AppModelService
    from autorag.engine.egress_guard import EgressGuard

    svc, cfg, _r, logs, audit, _store, _s = rt._app_data()
    egress = EgressGuard.from_config(cfg, config_service=svc,
                                     audit_db_path=logs / str(svc.engine_setting("app_main", "audit_file")),
                                     last_block_path=logs / str(svc.engine_setting("app_main", "egress_block_file")))
    (work / "model-data").mkdir()
    service = AppModelService(config_service=svc, egress_guard=egress, audit_store=audit, vault=None, data_dir=work / "model-data")
    server, adapter, _print = service._local_candidate(model)  # noqa: SLF001 - the app's own model service
    adapter.swap_slot(dataclasses.replace(adapter.slot, temperature=0.0))

    def call(user: str, system: str, schema: dict, room: int) -> tuple[dict, str, float, str]:
        trace: list = []
        fault, started = "", time.monotonic()
        try:
            adapter.complete_json(user, set(schema["required"]), system_prompt=system, schema_name="words", schema=schema,
                                  max_tokens=room, call_timeout_sec=1500, retry_limit=0,
                                  template_args={"enable_thinking": False}, trace=trace)
        except Exception as exc:  # noqa: BLE001 - a wrong form is a result
            fault = f"{type(exc).__name__}: {str(exc)[:300]}"
        raw, reply = (trace[-1] if trace else {}).get("raw"), {}
        with contextlib.suppress(Exception):
            reply = json.loads(raw)
        if not isinstance(reply, dict) or not reply:
            reply, fault = {}, fault or "not JSON"
        return reply, raw or "", round(time.monotonic() - started, 1), fault

    try:
        with (out / "replies.jsonl").open("w", encoding="utf-8") as sink:
            run_all(built, book, call, sink)
    finally:
        server.stop()


def run_all(built: list, book: dict, call, sink) -> None:
    system_a = (HERE / "prompt_layer3.md").read_text(encoding="utf-8")
    system_b = (HERE / "prompt2.md").read_text(encoding="utf-8")

    def keep(record: dict) -> None:
        sink.write(json.dumps(record, ensure_ascii=False) + "\n")
        sink.flush()

    for data in built:
        replies = {}
        for table in data["tables"]:
            sent, names = layer_input(data, table)
            room = min(LIMITS["tokens_base"] + LIMITS["tokens_per_column"] * len(names), LIMITS["tokens_max"])
            a, raw_a, seconds_a, fault_a = call(json.dumps(sent, ensure_ascii=False), system_a, layer_schema(names), room)
            given, figures, groups = run2.thing_input(data, table)
            room = min(500 + 180 * len(figures) + 60 * len(groups), 6000)
            b, raw_b, seconds_b, fault_b = call(given, system_b, run2.schema_for(figures, groups), room)
            replies[table] = (a, b)
            keep({"kind": "table", "database": data["database"], "table": table, "seconds_a": seconds_a, "seconds_b": seconds_b,
                  "fault_a": fault_a, "fault_b": fault_b, "raw_a": raw_a, "raw_b": raw_b})
            print(f"TABLE {data['database']} {table} a={seconds_a} b={seconds_b} {fault_a!r} {fault_b!r}", flush=True)

        entries = entries_of(data)
        checked = [candidates(data, e, *replies[e["table"]], book) for e in entries]
        for entry, (found, refused) in zip(entries, checked):
            a = replies[entry["table"]][0]
            if entry["column"]:
                meaning = next((r.get("meaning", "") for r in a.get("columns", []) if r.get("column") == entry["column"]), "")
            else:
                meaning = a.get("table_is", "")
            rnd = random.Random(f"{data['database']}/{entry['table']}/{entry['column']}")
            near = {entry["table"]} | {x for p, _b, c, _d in data["links"] if entry["table"] in (p, c) for x in (p, c)}
            pool = sorted({v["word"] for other, (words, _r) in zip(entries, checked) if other["table"] not in near
                           for k, v in words.items() if k not in found and set(v["sources"]) & {"a", "b"}
                           and k != run2.norm(entry["own"])})
            planted = rnd.sample(pool if len(pool) >= PLANTED else [w for w in FALLBACK if w not in found], PLANTED)
            record = {"kind": "entry", "database": data["database"], "table": entry["table"], "column": entry["column"],
                      "own": entry["own"], "catalogue_meaning": entry["meaning"], "meaning_given": meaning or entry["meaning"],
                      "candidates": list(found.values()), "refused": refused, "planted": planted}
            done: dict = {}
            for variant, sources in VARIANTS.items():
                words = [v["word"] for v in found.values() if set(v["sources"]) & set(sources)]
                mixed = list(dict.fromkeys([*words, *planted]))
                random.Random(f"{variant}/{data['database']}/{entry['table']}/{entry['column']}").shuffle(mixed)
                if tuple(sorted(mixed)) not in done:  # the same words = the same question
                    what = "a figure" if entry["column"] else "one row of it, and many"
                    user = (f"Entry: {entry['own']} ({what})\nMeaning: {record['meaning_given']}\nIts columns: "
                            f"{', '.join(entry['columns'])}\n{ASK_FIGURE if entry['column'] else ASK_THING}\n"
                            + "\n".join(f"{i}. {w}" for i, w in enumerate(mixed, 1)))
                    schema = {"type": "object", "properties": {"numbers": {"type": "array", "maxItems": len(mixed), "items": {
                        "type": "integer", "enum": list(range(1, len(mixed) + 1))}}}, "required": ["numbers"],
                        "additionalProperties": False}
                    reply, raw, seconds, fault = call(user, CHOOSE, schema, 30 + 5 * len(mixed))
                    chosen = [mixed[i - 1] for i in dict.fromkeys(reply.get("numbers", [])) if 0 < i <= len(mixed)]
                    done[tuple(sorted(mixed))] = {"asked": user, "raw": raw, "seconds": seconds, "fault": fault, "chosen": chosen}
                record[variant] = done[tuple(sorted(mixed))]
            keep(record)
            print(f"ENTRY {data['database']} {entry['table']} {entry['column']} candidates={len(found)} "
                  f"with={len(record['with']['chosen'])} without={len(record['without']['chosen'])}", flush=True)


def report(folder: str, out: str) -> None:
    rows = [json.loads(line) for f in sorted(Path(folder).rglob("replies.jsonl")) for line in f.read_text(encoding="utf-8").splitlines()]
    order = {name: i for i, name in enumerate(run2.ALL)}
    rows.sort(key=lambda r: (order.get(r["database"], len(order)), r["database"], r["table"].casefold(), r.get("column", "")))
    entries = [r for r in rows if r["kind"] == "entry"]
    tables = [r for r in rows if r["kind"] == "table"]
    target = Path(out)
    target.mkdir(parents=True, exist_ok=True)

    def kept(r: dict, variant: str) -> list[str]:
        return [w for w in r[variant]["chosen"] if w not in r["planted"]]

    rnd = random.SystemRandom()
    blind = ["# Everyday names: two methods, mixed", "", "For every entry: its own name and meaning, then the names of X and Y. "
             "X and Y are mixed anew for every entry.", ""]
    keys = []
    for number, r in enumerate(entries, 1):
        pair = list(VARIANTS)
        rnd.shuffle(pair)
        where = f"{r['database']} / {r['table']}" + (f" / {r['column']}" if r["column"] else "")
        blind += [f"## {number}. {where}", f"Own name: {r['own']}. Meaning: {r['catalogue_meaning']}",
                  *(f"- {mark}: {', '.join(sorted(kept(r, v))) or '(none)'}" for mark, v in zip("XY", pair)), ""]
        keys.append(f"{number}. {where}: X={pair[0]} Y={pair[1]}")
    (target / "BLIND.md").write_text("\n".join(blind) + "\n", encoding="utf-8")
    (target / "KEY.txt").write_text("\n".join(["with = with the dictionary (sources a, b, c)",
                                               "without = without the dictionary (sources a, b)", "", *keys]) + "\n", encoding="utf-8")

    things = sum(not r["column"] for r in entries)
    result = ["# names5: result (numbers only, no judgement)", "",
              f"Model Qwen3-4B Q4_K_M, thinking off, temperature 0. Entries: {len(entries)} = {things} tables that hold a thing + "
              f"{len(entries) - things} figures.", "",
              "| | with dictionary | without |", "|---|---:|---:|"]
    cells: dict[str, list] = {}

    def add(label: str, value) -> None:
        cells.setdefault(label, []).append(value)

    for variant, sources in VARIANTS.items():
        names = [(r, w) for r in entries for w in kept(r, variant)]
        source_of = [next(c["sources"] for c in r["candidates"] if c["word"] == w) for r, w in names]
        offered = sum(len([c for c in r["candidates"] if set(c["sources"]) & set(sources)]) for r in entries)
        planted = sum(len(r["planted"]) for r in entries)
        hit = sum(w in r[variant]["chosen"] for r in entries for w in r["planted"])
        add("candidates offered (after the code checks)", offered)
        add("kept names", len(names))
        add("kept of offered, %", f"{100 * len(names) / max(offered, 1):.0f}")
        add("entries with a name", f"{sum(bool(kept(r, variant)) for r in entries)} of {len(entries)}")
        add("names per entry", f"{len(names) / max(len(entries), 1):.1f}")
        add("planted wrong words chosen", f"{hit} of {planted} ({100 * hit / max(planted, 1):.0f} %)")
        add("choice calls with a wrong form", sum(bool(r[variant]["fault"]) for r in entries))
        for key, label in (("a", "L3 prompt"), ("b", "names4b2 prompt"), ("c", "dictionary")):
            add(f"kept names proposed by {label}", sum(key in s for s in source_of))
            add(f"kept names proposed ONLY by {label}", sum(s == key for s in source_of))
        times = [r[variant]["seconds"] for r in entries]
        generation = sum(t["seconds_a"] + t["seconds_b"] for t in tables)
        add("choice call, seconds median / longest", f"{statistics.median(times):.0f} / {max(times):.0f}")
        add("all model seconds per entry (two candidate calls per table + choice)", f"{(generation + sum(times)) / len(entries):.0f}")
    result += [f"| {label} | {v[0]} | {v[1]} |" for label, v in cells.items()]
    result += ["", "The dictionary lookup itself takes no model time. Figures get no dictionary words (order), so their two columns "
               "are the same. A name proposed by several sources counts for each.",
               f"Candidate calls: L3 prompt median {statistics.median(t['seconds_a'] for t in tables):.0f} s per table, names4b2 "
               f"prompt {statistics.median(t['seconds_b'] for t in tables):.0f} s; wrong form "
               f"{sum(bool(t['fault_a']) for t in tables)} / {sum(bool(t['fault_b']) for t in tables)} of {len(tables)} tables.",
               "Dictionary: Open English WordNet 2025 (CC BY 4.0, built on Princeton WordNet), " + WORDNET[0],
               f"SHA-256 {WORDNET[1]}, loaded on the GitHub runner only.", "", "## Planted wrong words that were chosen", ""]
    for r in entries:
        wrong = sorted({w for v in VARIANTS for w in r["planted"] if w in r[v]["chosen"]})
        if wrong:
            result.append(f"- {r['database']}.{r['table']}{'.' + r['column'] if r['column'] else ''} ({r['own']}): {', '.join(wrong)}")
    result += ["", "## Choice prompt", "", "```", CHOOSE, "", ASK_THING, "", ASK_FIGURE, "```", "",
               "Candidate prompts: scripts/names4b/prompt_layer3.md and prompt2.md."]
    (target / "RESULT.md").write_text("\n".join(result) + "\n", encoding="utf-8")
    print("\n".join(result[:24]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--databases")
    parser.add_argument("--out", required=True)
    parser.add_argument("--report", help="folder of downloaded replies")
    options = parser.parse_args()
    report(options.report, options.out) if options.report else ask(options)
