"""PM check names4b (26 Dec): can the pinned local 4B model write meanings and everyday names during a Build? Measuring tool only;
the app is not changed. GitHub runner: build each database with the started app, then ONE model call per table. No rows leave."""
from __future__ import annotations

import argparse, contextlib, dataclasses, datetime as dt, json, os, random, secrets, shutil, sqlite3, sys, tempfile, time, zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "result"), str(HERE)]
import result_test as rt  # noqa: E402
import learnwords_checks as lw  # noqa: E402  (verbatim copy of run-learnwords' checks, read only)
real = rt.real
SETTINGS, STRINGS = rt._config()
MAX_TABLE_NAMES, MAX_VERBS, MAX_COLUMN_NAMES = 8, 8, 4


def make_bakery(path: Path) -> None:
    """Invented, nothing declared (loop proof row 13c)."""
    kinds = ("plain loaf", "rye loaf", "seed loaf", "sour loaf", "milk loaf")
    staff = "Alder Birch Cedar Damson Elder Fir Gorse Hazel Ivy Juniper Larch Maple".split()
    with contextlib.closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE loaf_kind (loaf_kind_id INTEGER, kind_label TEXT)")
        conn.execute("CREATE TABLE crumb_sale (crumb_sale_id INTEGER, crumb_sale_date DATE, loaf_kind_id INTEGER, "
                     "oven_branch_id INTEGER, loaves INTEGER, sale_amount DECIMAL(10,2), paid_date DATE, rating INTEGER, "
                     "batch_code TEXT, served_by TEXT)")
        conn.executemany("INSERT INTO loaf_kind VALUES (?,?)", list(enumerate(kinds, 1)))
        conn.executemany("INSERT INTO crumb_sale VALUES (?,?,?,?,?,?,?,?,?,?)", [
            (i, f"{2024 + i % 2}-{1 + i % 12:02d}-{1 + i % 27:02d}", 1 + (i * i + i // 3) % 5, 1 + i % 7, 1 + i % 9,
             5 + (i * 37) % 90 + 0.25, f"{2024 + i % 2}-{1 + i % 12:02d}-28", 1 + i % 5, f"B{i % 40}", staff[i % 12])
            for i in range(1, 2001)])


def make_clinic(path: Path) -> None:
    """Invented (run-wording's clinic), the key NOT declared."""
    rnd, first = random.Random(20261227), dt.date(2023, 1, 1)
    with contextlib.closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE visits (visit_id INTEGER, visit_date DATE, department TEXT, town TEXT, fee REAL, visit_rows INTEGER)")
        conn.executemany("INSERT INTO visits VALUES (?,?,?,?,?,?)", [
            (n, (first + dt.timedelta(days=rnd.randrange(1095))).isoformat(),
             rnd.choices(("Dental", "Physio", "Eye care", "Hearing", "Skin"), (8, 5, 3, 1, 2))[0],
             rnd.choice(("Ashford", "Brackley", "Corby")), rnd.choice((20.0, 35.0, 50.0, 80.0)), 1) for n in range(1, 901)])


def build_one(name: str, work: Path) -> dict:
    """Connect + Build in the really started app; returns tables (names, types, roles, links) and the catalogue for the checks."""
    root = work / name
    root.mkdir(parents=True)
    db = root / "source.sqlite"
    if name == "bakery":
        make_bakery(db)
    elif name == "clinic":
        make_clinic(db)
    else:
        rt._download_source(rt._read_yaml(ROOT / "scripts" / "result" / "tuning" / name / "source.yaml"), db, SETTINGS)
    os.environ["LOCALAPPDATA"] = str(root / "localappdata")
    loaded = real.write_settings({"sources": {"sql_connections": []}})
    from autorag import app_main
    from autorag.engine import app_sources as src, generated_measures as gm, knowledge_build as kb
    from autorag.engine.config import ConfigService

    url = f"http://127.0.0.1:{int(loaded.get('network.engine_port'))}"
    token = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    app = real.App(root / "server.log", url)
    began = time.monotonic()
    app.start(float(SETTINGS["startup_timeout_seconds"]))
    try:
        client = rt.HttpPerson(url, SETTINGS)
        client.get("/first-run")
        password = "Aa1-" + secrets.token_urlsafe(18)
        rt._new_admin(client, token, password, str(SETTINGS["admin_username"]))
        _page, connected = rt._connect(client, db, name)
        assert connected, "not connected"
        rt._save_all_tables(client)
        _page, seconds, state = rt._build(client, SETTINGS, STRINGS)
        assert state == "ready", f"build {state}"
        rt._own_measures(str(SETTINGS["admin_username"]), True, False)
    finally:
        app.stop()
    svc, cfg, _r, _l, _a, store, _s = rt._app_data()
    sid = src.source_id_of(src.configured_entry(cfg, svc))
    build = gm.current_build(store, sid, config_service=svc)
    generation = store.active_generation()
    snapshot = kb.read_structure(store, generation, sid)
    hidden = {str(h).casefold() for h in kb.read_hidden_names(store, generation)}

    def plain(table: str) -> str:
        return table.split(".", 1)[1] if table.casefold().startswith("main.") else table

    roles = {(plain(e.table).casefold(), e.column.casefold()): e.role for e in build.entries if e.kind == gm.COLUMN}
    tables = {t.name: [{"name": c.name, "type": c.type_name, "role": roles.get((t.name.casefold(), c.name.casefold()), "unknown")}
                       for c in t.columns if c.name.casefold() not in hidden]
              for t in snapshot.tables if t.name.casefold() not in hidden}
    links = [[plain(x.child_table), x.child_column, plain(x.parent_table), x.parent_column] for x in build.model.links if x.accepted]
    # a link the Build only offers (no key declared) counts as linked too, unless nothing but chance points there
    for x in build.link_states:
        pair = [plain(x.child), x.child_column, plain(x.parent), x.parent_column]
        if x.state != "rejected" and x.why not in ("chance", "hidden_weak", "hidden") and x.child_column and x.parent_column \
                and pair not in links:
            links.append(pair)
    entries = [{"id": e.id, "kind": e.kind, "table": plain(e.table), "column": e.column, "name": e.name, "role": e.role,
                "operations": [op for op, ok in e.operations if ok], "waiting": [op for op, ok in e.operations if not ok],
                "group": bool(e.numbered)} for e in build.entries]
    stored: set[str] = set()
    with contextlib.closing(sqlite3.connect(db)) as conn:
        for table, columns in tables.items():
            for c in columns:
                for (value,) in conn.execute(f'SELECT DISTINCT "{c["name"]}" FROM "{table}" LIMIT 5000'):
                    if isinstance(value, str) and value.strip() and not value.strip()[0].isdigit():
                        stored.add(value.strip())
    print(f"BUILD {name} tables={len(tables)} links={len(links)} entries={len(entries)} seconds={time.monotonic() - began:.0f}", flush=True)
    return {"database": name, "password": password, "tables": tables, "links": links, "entries": entries, "stored": sorted(stored),
            "build_seconds": seconds,
            "dimensions": [[plain(d.table), d.column] for d in build.model.dimensions]}


def build_again(name: str, work: Path, password: str) -> None:
    """A second Build of the same connection in the started app."""
    from autorag import app_main
    from autorag.engine.config import ConfigService

    url = f"http://127.0.0.1:{int(ConfigService().load().get('network.engine_port'))}"
    app = real.App(work / name / "server2.log", url)
    app.start(float(SETTINGS["startup_timeout_seconds"]))
    try:
        client = rt.HttpPerson(url, SETTINGS)
        page = client.get("/login")
        client.submit(page, rt._find_form(rt.parse(page), "/login"),
                      {"username": str(SETTINGS["admin_username"]), "password": password})
        _page, _seconds, state = rt._build(client, SETTINGS, STRINGS)
        assert state == "ready", f"second build {state}"
    finally:
        app.stop()


def table_input(data: dict, table: str, variant: str) -> str:
    body: dict = {"table": table, "columns": data["tables"][table]}
    if variant == "b":
        linked = []
        for child, column, parent, key in data["links"]:
            if table in (child, parent):
                other = parent if child == table else child
                linked.append({"link": f"{child}.{column} -> {parent}.{key}", "table": other,
                               "columns": data["tables"].get(other, [])})
        body["linked_tables"] = linked
    return json.dumps(body, ensure_ascii=False)


def schema_for(columns: list[str]) -> dict:
    text = {"type": "string", "minLength": 1, "maxLength": 240}
    names = lambda most: {"type": "array", "maxItems": most, "items": {"type": "string", "minLength": 1, "maxLength": 40}}  # noqa: E731
    column = {"type": "object", "properties": {"column": {"type": "string", "enum": columns}, "meaning": text,
                                               "everyday_names": names(MAX_COLUMN_NAMES)},
              "required": ["column", "meaning", "everyday_names"], "additionalProperties": False}
    return {"type": "object", "properties": {
        "table_is": text, "one_row_is": text, "table_names": names(MAX_TABLE_NAMES), "verbs": names(MAX_VERBS),
        "columns": {"type": "array", "minItems": len(columns), "maxItems": len(columns), "items": column}},
        "required": ["table_is", "one_row_is", "table_names", "verbs", "columns"], "additionalProperties": False}


def check_names(data: dict, table: str, reply: dict) -> list[dict]:
    """Each name the model wrote, alone, through run-learnwords' checks."""
    from autorag.engine.config import get_engine_setting

    words = get_engine_setting("answer", "question_plan_words")
    conditions = get_engine_setting("answer", "condition_words")
    entries, stored = data["entries"], data["stored"]

    def find(column: str) -> dict | None:
        return next((e for e in entries if e["table"].casefold() == table.casefold() and e["column"].casefold() == column.casefold()
                     and (e["kind"] == "table") == (not column)), None)

    wanted = [("table name", "", n) for n in reply.get("table_names", [])] + [("verb", "", n) for n in reply.get("verbs", [])] + \
        [("column name", c.get("column", ""), n) for c in reply.get("columns", []) for n in c.get("everyday_names", [])]
    out = []
    for kind, column, term in wanted:
        entry = find(column)
        target = entry["id"] if entry else f"{table}.{column}" if column else table
        note = "" if entry and lw._usable(entry) else "no target in the catalogue" if not entry or entry["role"] != "personal" \
            else "personal column"
        others = [e for e in entries if e["id"] != target]
        probe = [*others, {"id": target, "name": column or table, "role": "unknown", "group": True}]
        clean = " ".join(str(term).split())
        ok = lw.validate_reply({"items": [{"target": target, "words": [clean], "verbs": []}]}, probe, max_terms=8,
                               words=words, conditions=conditions, stored_values=stored) is not None
        why = ""
        if not ok:
            tokens = lw._ENTRY_WORDS.findall(clean)
            if not tokens or len(tokens) > 3:
                why = "not 1 to 3 words"
            else:
                for label, blocked in (("stored value", stored),
                                       ("other entry's name", [x for e in others for x in (e["id"], e["name"]) if x]),
                                       ("condition / time / quantity / rank word", lw._blocked_terms([], target, conditions, words))):
                    hit = next((b for b in blocked if lw._contains(clean, b)), None)
                    if hit is not None:
                        why = f"{label}: {hit}"
                        break
        out.append({"kind": kind, "column": column, "term": term, "refused": why, "note": note})
    return out


def ask(args: argparse.Namespace) -> None:
    work = Path(tempfile.mkdtemp(prefix="names4b-", dir=os.environ.get("RUNNER_TEMP"))).resolve()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    os.environ["PYTHONUTF8"] = "1"
    built = [build_one(name, work) for name in args.databases.split(",")]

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
    system = (HERE / "prompt_first.md").read_text(encoding="utf-8") + "\n" + (HERE / "prompt_fields.md").read_text(encoding="utf-8")
    try:
        with (out / "replies.jsonl").open("w", encoding="utf-8") as sink:
            for data in built:
                for table, columns in data["tables"].items():
                    names = [c["name"] for c in columns]
                    given = table_input(data, table, args.variant)
                    trace: list = []
                    fault, started = "", time.monotonic()
                    try:
                        adapter.complete_json(given, {"table_is", "one_row_is", "table_names", "verbs", "columns"},
                                              system_prompt=system, schema_name="table_words", schema=schema_for(names),
                                              max_tokens=min(600 + 110 * len(names), 6000), call_timeout_sec=1500,
                                              retry_limit=0, template_args={"enable_thinking": False}, trace=trace)
                    except Exception as exc:  # noqa: BLE001 - a wrong form is a result
                        fault = f"{type(exc).__name__}: {str(exc)[:300]}"
                    seconds = round(time.monotonic() - started, 1)
                    last = trace[-1] if trace else {}
                    raw, reply = last.get("raw"), None
                    with contextlib.suppress(Exception):
                        reply = json.loads(raw)
                    if not fault and (reply is None or sorted(c["column"] for c in reply["columns"]) != sorted(names)):
                        fault = "columns missing or twice" if reply is not None else "not JSON"
                    record = {"database": data["database"], "variant": args.variant, "table": table, "seconds": seconds,
                              "fault": fault, "finish": last.get("finish_reason"), "timings": last.get("timings"),
                              "input": given, "raw": raw, "names": check_names(data, table, reply) if reply else []}
                    sink.write(json.dumps(record, ensure_ascii=False) + "\n")
                    sink.flush()
                    print(f"TABLE {data['database']} {args.variant} {table} seconds={seconds} fault={fault!r} "
                          f"names={len(record['names'])} refused={sum(bool(n['refused']) for n in record['names'])}", flush=True)
    finally:
        server.stop()


def report(folder: str, out: str) -> None:
    """Merge the replies of all places into NAMES.md (complete, unchanged) and CHECKS.md (what the code checks refused)."""
    records = [json.loads(line) for f in sorted(Path(folder).rglob("replies.jsonl")) for line in f.read_text(encoding="utf-8").splitlines()]
    order = ["chinook", "northwind", "sakila", "bakery", "clinic"]
    records.sort(key=lambda r: (order.index(r["database"]), r["table"].casefold(), r["variant"]))
    head = ["| database | variant | tables | seconds total | seconds per table (median / longest) | wrong form | names | refused | without a catalogue target |",
            "|---|---|---:|---:|---|---:|---:|---:|---:|"]
    for db in [*order, "all"]:
        for v in "ab":
            rows = [r for r in records if r["variant"] == v and db in (r["database"], "all")]
            if not rows:
                continue
            times = sorted(r["seconds"] for r in rows)
            names = [n for r in rows for n in r["names"]]
            head.append(f"| {db} | {v} | {len(rows)} | {sum(times):.0f} | {times[len(times) // 2]:.0f} / {times[-1]:.0f} | "
                        f"{sum(bool(r['fault']) for r in rows)} | {len(names)} | {sum(bool(n['refused']) for n in names)} | "
                        f"{sum(bool(n['note']) for n in names)} |")
    system = (HERE / "prompt_first.md").read_text(encoding="utf-8") + "\n" + (HERE / "prompt_fields.md").read_text(encoding="utf-8")
    lines = ["# names4b: everything the model wrote", "",
             "Model Qwen3-4B Q4_K_M (pinned), thinking off, temperature 0, one call per table, GitHub Windows runner (CPU, 4 threads).",
             "Variant a = the table alone; variant b = with its linked tables. Refused names: CHECKS.md.", "", *head, "",
             "## System prompt", "", "```", system.strip(), "```", ""]
    checks = ["# names4b: names the run-learnwords code checks refuse (each name checked alone)", ""]
    for r in records:
        lines += [f"## {r['database']} / {r['table']} / variant {r['variant']} ({r['seconds']} s"
                  + (f", WRONG FORM: {r['fault']}" if r["fault"] else "") + ")", "",
                  "Input:", "```json", r["input"], "```", "Reply:", "```json", r["raw"] or "(no reply)", "```", ""]
        for n in r["names"]:
            if n["refused"] or n["note"]:
                checks.append(f"- {r['database']}.{r['table']} [{r['variant']}] {n['kind']} {n['column']} `{n['term']}`: "
                              f"{n['refused'] or 'passes the word checks'}{' (' + n['note'] + ')' if n['note'] else ''}")
    Path(out).mkdir(parents=True, exist_ok=True)
    (Path(out) / "NAMES.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (Path(out) / "CHECKS.md").write_text("\n".join(checks) + "\n", encoding="utf-8")
    print("\n".join(head))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--databases")
    parser.add_argument("--variant", choices=("a", "b"))
    parser.add_argument("--out", required=True)
    parser.add_argument("--report", help="folder of downloaded replies")
    options = parser.parse_args()
    report(options.report, options.out) if options.report else ask(options)
