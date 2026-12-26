"""PM check names4b2 (26 Dec): second try for everyday names, three runs (4B, 4B thinking, 8B), one prompt. Measuring tool only."""
from __future__ import annotations

import argparse, contextlib, dataclasses, json, os, random, re, shutil, tempfile, threading, time, zipfile
from pathlib import Path

import psutil
import run  # the Build and the catalogue of the first try

HERE, ROOT, rt, real, lw, SETTINGS = run.HERE, run.ROOT, run.rt, run.real, run.lw, run.SETTINGS
EIGHT_B = {"file": "Qwen3-8B-Q4_K_M.gguf",  # official Qwen page, licence Apache-2.0
           "url": "https://huggingface.co/Qwen/Qwen3-8B-GGUF/resolve/7c41481f57cb95916b40956ab2f0b139b296d974/Qwen3-8B-Q4_K_M.gguf",
           "sha256": "d98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785"}
RUNS = {"A": ("4B", False), "B": ("4B", True), "C": ("8B", False)}
ALL = ["chinook", "northwind", "sakila", "bakery", "clinic"]
FIGURES = {"amount", "quantity", "price_or_rate", "score", "stock"}
KINDS = {**dict.fromkeys(FIGURES, "figure"), "date": "date", "group": "group", "yes_no": "group"}
FILLER = {"table", "list", "record", "data", "database", "info", "information", "detail", "log", "directory", "entry",
          "tracking", "link", "mapping"}


def field_list(data: dict, table: str) -> list[dict]:
    dims = {(t.casefold(), c.casefold()) for t, c in data["dimensions"]}
    out = []
    for c in data["tables"].get(table, []):
        kind = KINDS.get(c["role"]) or ("group" if (table.casefold(), c["name"].casefold()) in dims and c["role"] == "unknown" else "")
        out.append({"name": c["name"], "type": c["type"], **({"kind": kind} if kind else {})})
    return out


def thing_input(data: dict, table: str) -> tuple[str, list[str], list[str]]:
    fields = field_list(data, table)
    body: dict = {"thing": table, "fields": fields}
    linked = []
    for child, column, parent, key in data["links"]:
        if table in (child, parent):
            other = parent if child == table else child
            linked.append({"by": f"{child}.{column} -> {parent}.{key}", "thing": other, "fields": field_list(data, other)})
    if linked:
        body["linked"] = linked
    return (json.dumps(body, ensure_ascii=False), [f["name"] for f in fields if f.get("kind") == "figure"],
            [f["name"] for f in fields if f.get("kind") in ("group", "date")])


def schema_for(figures: list[str], groups: list[str]) -> dict:
    words = lambda most, long=40: {"type": "array", "maxItems": most, "items": {"type": "string", "minLength": 1, "maxLength": long}}  # noqa: E731

    def each(columns: list[str], extra: dict) -> dict:
        item = {"type": "object", "properties": {"column": {"type": "string", "enum": columns}, **extra},
                "required": ["column", *extra], "additionalProperties": False}
        return {"type": "array", "minItems": len(columns), "maxItems": len(columns), "items": item}

    props: dict = {"one": words(4), "many": words(4)}
    if figures:
        props["figures"] = each(figures, {"questions": words(3, 100), "words": words(4)})
    if groups:
        props["groups"] = each(groups, {"words": words(3)})
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def singular(word: str) -> str:
    if len(word) > 3 and word.endswith("ies"):
        return word[:-3] + "y"
    return word[:-1] if len(word) > 2 and word.endswith("s") and not word.endswith("ss") else word


def norm(name: str) -> str:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)
    return " ".join(singular(w) for w in re.findall(r"[^\W_]+", spaced.casefold()))


def check_names(data: dict, table: str, reply: dict) -> list[dict]:
    """Filler words dropped; only the own name left = dropped; refused when EQUAL to another entry's name; the other
    checks of run-learnwords (1 to 3 words, condition / time / quantity word, stored value) as they are."""
    from autorag.engine.config import get_engine_setting

    words = get_engine_setting("answer", "question_plan_words")
    conditions = get_engine_setting("answer", "condition_words")
    entries = data["entries"]
    wanted = [("", n) for n in [*reply.get("one", []), *reply.get("many", [])]] + \
        [(c["column"], n) for key in ("figures", "groups") for c in reply.get(key, []) for n in c.get("words", [])]
    out = []
    for column, term in wanted:
        own = next((e for e in entries if e["table"].casefold() == table.casefold() and e["column"].casefold() == column.casefold()
                    and (e["kind"] == "table") == (not column)), None)
        target = own["id"] if own else f"{table}.{column}" if column else table
        clean = " ".join(w for w in str(term).split() if singular(w.casefold().strip(".,;:")) not in FILLER)
        own_names = {norm(x) for x in ((column, own["name"] if own else column) if column else (table, own["name"] if own else table))}
        others = {norm(x) for e in entries if e["id"] != target for x in (e["id"], e["name"]) if x}
        why = ""
        if not clean:
            why = "only filler words"
        elif norm(clean) in own_names:
            why = "only the entry's own name"
        elif norm(clean) in others:
            why = "equals another entry's name"
        else:
            probe = [{"id": target, "name": column or table, "role": "unknown", "group": True}]
            ok = lw.validate_reply({"items": [{"target": target, "words": [clean], "verbs": []}]}, probe, max_terms=8,
                                   words=words, conditions=conditions, stored_values=data["stored"]) is not None
            if not ok:
                why = "not 1 to 3 words, or a condition / time / quantity word, or a stored value"
        out.append({"column": column, "term": term, "name": clean, "refused": why})
    return out


class Memory(threading.Thread):
    """Highest working set of the llama-server process, in bytes."""

    def __init__(self, pid: int) -> None:
        super().__init__(daemon=True)
        self.process, self.peak, self.stopped = psutil.Process(pid), 0, threading.Event()

    def run(self) -> None:
        while not self.stopped.wait(1):
            with contextlib.suppress(psutil.Error):
                info = self.process.memory_info()
                self.peak = max(self.peak, info.rss, getattr(info, "peak_wset", 0))


def ask(args: argparse.Namespace) -> None:
    size, think = RUNS[args.run]
    work = Path(tempfile.mkdtemp(prefix="names4b2-", dir=os.environ.get("RUNNER_TEMP"))).resolve()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    os.environ["PYTHONUTF8"] = "1"
    built = [run.build_one(name, work) for name in args.databases.split(",")]
    spec = EIGHT_B if size == "8B" else {"file": str(SETTINGS["model_file"]), "url": str(SETTINGS["model_url"]),
                                         "sha256": str(SETTINGS["model_sha256"])}
    model = work / spec["file"]
    real.fetch(spec["url"], model, spec["sha256"])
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
    memory = Memory(server.proc.pid)
    memory.start()
    system = (HERE / "prompt2.md").read_text(encoding="utf-8")
    try:
        with (out / "replies.jsonl").open("w", encoding="utf-8") as sink:
            for data in built:
                tables = list(data["tables"])[args.part::args.parts]
                for table in tables:
                    given, figures, groups = thing_input(data, table)
                    schema = schema_for(figures, groups)
                    room = 10000 if think else min(500 + 180 * len(figures) + 60 * len(groups), 6000)
                    trace: list = []
                    fault, started = "", time.monotonic()
                    try:
                        adapter.complete_json(given, set(schema["required"]), system_prompt=system, schema_name="thing_words",
                                              schema=schema, max_tokens=room, call_timeout_sec=2400, retry_limit=0,
                                              template_args={"enable_thinking": think}, trace=trace)
                    except Exception as exc:  # noqa: BLE001 - a wrong form is a result
                        fault = f"{type(exc).__name__}: {str(exc)[:300]}"
                    seconds = round(time.monotonic() - started, 1)
                    last = trace[-1] if trace else {}
                    raw, reply = last.get("raw"), None
                    with contextlib.suppress(Exception):
                        reply = json.loads(raw)
                    if reply is not None and (sorted(c["column"] for c in reply.get("figures", [])) != sorted(figures)
                                              or sorted(c["column"] for c in reply.get("groups", [])) != sorted(groups)):
                        fault = fault or "columns missing or twice"
                    if reply is None and not fault:
                        fault = "not JSON"
                    record = {"run": args.run, "database": data["database"], "table": table, "seconds": seconds, "fault": fault,
                              "finish": last.get("finish_reason"), "thinking_chars": last.get("reasoning_chars"),
                              "peak_bytes": memory.peak, "input": given, "figures": figures, "groups": groups, "raw": raw,
                              "names": check_names(data, table, reply) if reply else []}
                    sink.write(json.dumps(record, ensure_ascii=False) + "\n")
                    sink.flush()
                    print(f"TABLE {args.run} {data['database']} {table} seconds={seconds} fault={fault!r} thinking="
                          f"{record['thinking_chars']} peak_mb={memory.peak >> 20} names={len(record['names'])} "
                          f"refused={sum(bool(n['refused']) for n in record['names'])}", flush=True)
    finally:
        memory.stopped.set()
        server.stop()


def report(folder: str, out: str) -> None:
    records = [json.loads(line) for f in sorted(Path(folder).rglob("replies.jsonl")) for line in f.read_text(encoding="utf-8").splitlines()]
    records.sort(key=lambda r: (ALL.index(r["database"]), r["table"].casefold(), r["run"]))
    target = Path(out)
    target.mkdir(parents=True, exist_ok=True)
    system = (HERE / "prompt2.md").read_text(encoding="utf-8").strip()
    label = {"A": "Qwen3-4B Q4_K_M, thinking off", "B": "Qwen3-4B Q4_K_M, thinking on", "C": "Qwen3-8B Q4_K_M, thinking off"}
    for key in RUNS:
        lines = [f"# names4b2 run {key}: {label[key]}", "", "Temperature 0, one call per table, with linked tables, GitHub Windows "
                 "runner (CPU, 4 threads). The text of the thinking is not kept (its length is given).", ""]
        for r in (r for r in records if r["run"] == key):
            lines += [f"## {r['database']} / {r['table']} ({r['seconds']} s, thinking characters {r['thinking_chars']}"
                      + (f", WRONG FORM: {r['fault']}" if r["fault"] else "") + ")", "", "Input:", "```json", r["input"], "```",
                      "Reply:", "```json", r["raw"] or "(no reply)", "```", "", "Dropped or refused by the checks:"]
            lines += [f"- {n['column'] or '(thing)'} `{n['term']}`: {n['refused']}" for n in r["names"] if n["refused"]] or ["- none"]
            lines.append("")
        (target / f"NAMES-{key}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # entries: every table, and every figure / group / date column asked about
    entries: dict[tuple[str, str, str], dict[str, list[str]]] = {}
    for r in records:
        for column in ["", *r["figures"], *r["groups"]]:
            found = entries.setdefault((r["database"], r["table"], column), {k: [] for k in RUNS})
            seen = {x.casefold() for x in found[r["run"]]}
            for n in r["names"]:
                if n["column"] == column and not n["refused"] and n["name"].casefold() not in seen:
                    seen.add(n["name"].casefold())
                    found[r["run"]].append(n["name"])
    rnd = random.SystemRandom()
    blind = ["# names4b2: surviving names per entry, three writers in mixed order", "",
             "X, Y and Z are mixed anew for every entry.", ""]
    keys = []
    for number, ((database, table, column), found) in enumerate(entries.items(), 1):
        order = list(RUNS)
        rnd.shuffle(order)
        where = f"{database} / {table}" + (f" / {column}" if column else " (one row of it, and many)")
        blind += [f"## {number}. {where}", *(f"- {mark}: {', '.join(found[k]) or '(none)'}" for mark, k in zip("XYZ", order)), ""]
        keys.append(f"{number}. {where}: " + " ".join(f"{mark}={k}" for mark, k in zip("XYZ", order)))
    (target / "BLIND.md").write_text("\n".join(blind) + "\n", encoding="utf-8")
    (target / "KEY.txt").write_text("\n".join([*(f"{k} = {v}" for k, v in label.items()), "", *keys]) + "\n", encoding="utf-8")

    result = ["# names4b2: result (numbers only, no judgement)", "",
              "| run | tables answered | wrong form | seconds per table median / longest | seconds all tables | memory highest, GB (model server) |"
              " names written | names left | entries | entries with at least one name | names left per entry |",
              "|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|"]
    for key in RUNS:
        rows = [r for r in records if r["run"] == key]
        if not rows:
            continue
        times = sorted(r["seconds"] for r in rows)
        done = {(r["database"], r["table"]) for r in rows}
        mine = [found[key] for (database, table, _c), found in entries.items() if (database, table) in done]
        left = sum(len(x) for x in mine)
        result.append(f"| {key}: {label[key]} | {len(rows)} | {sum(bool(r['fault']) for r in rows)} | "
                      f"{times[len(times) // 2]:.0f} / {times[-1]:.0f} | {sum(times):.0f} | {max(r['peak_bytes'] for r in rows) / 2**30:.1f} | "
                      f"{sum(len(r['names']) for r in rows)} | {left} | {len(mine)} | {sum(bool(x) for x in mine)} | {left / len(mine):.1f} |")
    result += ["", "Seconds per table (s):", "", "| database | table | A | B | C |", "|---|---|---:|---:|---:|"]
    seconds: dict = {}
    for r in records:
        seconds.setdefault((r["database"], r["table"]), {})[r["run"]] = f"{r['seconds']:.0f}"
    result += [f"| {d} | {t} | " + " | ".join(v.get(k, "-") for k in RUNS) + " |" for (d, t), v in seconds.items()]
    result += ["", "Models: 4B is the app's pinned file (scripts/result/settings.yaml). 8B: " + EIGHT_B["url"],
               f"SHA-256 {EIGHT_B['sha256']}, licence Apache-2.0, downloaded on the GitHub runner only.",
               "Checks: filler words dropped; a name that is only the entry's own name dropped; refused when EQUAL to another entry's "
               "name, when not 1 to 3 words, with a condition / time / quantity word or a stored value.",
               "Not asked in this try: meanings of tables and columns (the seconds do not include them).", "",
               "## Prompt", "", "```", system, "```"]
    (target / "RESULT.md").write_text("\n".join(result) + "\n", encoding="utf-8")
    print("\n".join(result[:8]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", choices=tuple(RUNS))
    parser.add_argument("--databases")
    parser.add_argument("--part", type=int, default=0)
    parser.add_argument("--parts", type=int, default=1)
    parser.add_argument("--out", required=True)
    parser.add_argument("--report", help="folder of downloaded replies")
    options = parser.parse_args()
    report(options.report, options.out) if options.report else ask(options)
