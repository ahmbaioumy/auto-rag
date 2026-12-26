"""run-layer L3: on one database, Connect + Build in the started app, then the app's own learner with the pinned 4B model.
Writes out/NAMES-<database>.md: every reply unchanged and what the app holds. Prints per call the reused tokens and line
breaks, per table the learned words, the minutes, and the calls of a second learning after a second Build.
No rows leave.

    python scripts/layer/learn_proof.py <database> --out out
"""
from __future__ import annotations

import argparse, dataclasses, json, os, shutil, sys, tempfile, time, types, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "names4b")]
import run as names4b  # noqa: E402  (build_one: Connect + Build in the really started app)

rt, real, SETTINGS = names4b.rt, names4b.real, names4b.SETTINGS


def main(database: str, out: Path) -> None:
    work = Path(tempfile.mkdtemp(prefix="layer3-", dir=os.environ.get("RUNNER_TEMP"))).resolve()
    out.mkdir(parents=True, exist_ok=True)
    os.environ["PYTHONUTF8"] = "1"
    built = names4b.build_one(database, work)

    model = work / str(SETTINGS["model_file"])
    real.fetch(str(SETTINGS["model_url"]), model, str(SETTINGS["model_sha256"]))
    real.fetch(real.LLAMA_ZIP_URL, work / "llama.zip", real.LLAMA_ZIP_SHA256)
    with zipfile.ZipFile(work / "llama.zip") as packed:
        packed.extractall(work / "llama")
    shutil.copytree(next((work / "llama").rglob("llama-server.exe")).parent, ROOT / "autorag_staging" / "llama_cpp",
                    dirs_exist_ok=True)
    from autorag.engine import app_sources as src, generated_measures as gm, knowledge_layer as kl, layer_learn as ll
    from autorag.engine.ai_path import AiRunner
    from autorag.engine.app_model import AppModelService
    from autorag.engine.egress_guard import EgressGuard

    svc, cfg, _r, logs, audit, store, _s = rt._app_data()  # noqa: SLF001
    sid = src.source_id_of(src.configured_entry(cfg, svc))
    kl.attach(store, sid, svc, {})
    egress = EgressGuard.from_config(cfg, config_service=svc,
                                     audit_db_path=logs / str(svc.engine_setting("app_main", "audit_file")),
                                     last_block_path=logs / str(svc.engine_setting("app_main", "egress_block_file")))
    (work / "model-data").mkdir()
    service = AppModelService(config_service=svc, egress_guard=egress, audit_store=audit, vault=None, data_dir=work / "model-data")
    server, adapter, _print = service._local_candidate(model)  # noqa: SLF001 - the app's own model service
    runner = AiRunner(types.SimpleNamespace(get_adapter=lambda: adapter), svc)
    calls: list[dict] = []
    ask = runner.learn_form
    raws: list[dict] = []
    complete = adapter.complete_json

    def traced(*args, **options):
        try:
            return complete(*args, **options)
        finally:
            raws.extend(dict(r) for r in options.get("trace") or ())

    adapter.complete_json = traced

    def timed(text, **options):
        started = time.monotonic()
        first = len(raws)
        reply = ask(text, **options)
        sent = json.loads(text) if text.startswith(("{", "[")) else None
        if isinstance(sent, list):
            kind, about = "table prompt", ",".join(t["table"] for t in sent)
        else:
            kind = "choice" if sent is None else "thing prompt" if "thing" in sent else "table prompt"
            about = text.splitlines()[0] if sent is None else sent.get("thing", sent.get("table"))
        for r in raws[first:]:
            t, raw = r.get("timings") or {}, r.get("raw") or ""
            print(f"RAW {database} {kind} reused={t.get('cache_n')} read={t.get('prompt_n')} "
                  f"wrote={t.get('predicted_n')} linebreaks={raw.count(chr(10))} chars={len(raw)} "
                  f"end={r.get('finish_reason')}", flush=True)
        calls.append({"kind": kind, "table": about, "seconds": round(time.monotonic() - started, 1), "sent": text,
                      "reply": reply})
        print(f"CALL {database} {kind} {about} seconds={calls[-1]['seconds']} form={'ok' if reply else 'none'}",
              flush=True)
        return reply

    runner.learn_form = timed
    knowledge = types.SimpleNamespace(store=store, source_id=sid, _pack={})
    learner = ll.Learner(lambda: knowledge, runner, svc)
    began = time.monotonic()
    try:
        published = learner.step()
    finally:
        server.stop()
    total = round(time.monotonic() - began)
    build = gm.current_build(store, sid, config_service=svc, pack={})
    status = learner.status()

    def said(entry) -> str:
        names = ", ".join(f"{w} [{origin}/{state}]" for w, origin, state in entry.names)
        return f"meaning: {entry.meaning}" + (f" | one row: {entry.row}" if entry.row else "") + f"\n  names: {names}"

    def learned(entry) -> list[str]:
        return [w for w, origin, _state in entry.names if origin == kl.AI]

    entries = sorted((e for e in build.entries if e.kind in (gm.TABLE, gm.COLUMN)),
                     key=lambda e: (e.table, e.kind != gm.TABLE, e.column))
    asked = [e for e in entries if e.kind == gm.TABLE or e.role in ll._FIGURE_ROLES]  # noqa: SLF001
    seconds = {k: round(sum(c["seconds"] for c in calls if c["kind"] == k)) for k in
               ("table prompt", "thing prompt", "choice")}
    tables = sorted({e.table for e in entries})
    words = {t: sum(len(learned(e)) for e in entries if e.table == t) for t in tables}
    sums = {k: sum((r.get("timings") or {}).get(k) or 0 for r in raws) for k in ("cache_n", "prompt_n", "predicted_n")}
    for table in tables:
        print(f"WORDS {database} {table} {words[table]}", flush=True)
    for entry in asked:
        print(f"NAMES {database} {entry.id}: {', '.join(learned(entry)) or '-'}", flush=True)
    lines = [f"# {database}: {status['text']}", "",
             f"tables published {published}; WHOLE LEARNING {total / 60:.1f} minutes ({len(calls)} calls; seconds: {seconds}); "
             f"build {built['build_seconds']} s", "",
             f"Words per table: {words}", "", "## Names (tables and figures)", "",
             *(f"- {e.id}: {', '.join(learned(e)) or '-'}" for e in asked), "",
             "## What the app now holds (after the code checks)", ""]
    for entry in entries:
        if entry.kind in (gm.TABLE, gm.COLUMN):
            lines.append(f"- {entry.id} ({entry.role}): {said(entry)}" + (f"\n  evidence: {entry.evidence}"
                         if entry.role == gm.R_UNKNOWN else ""))
    lines += ["", "## Every call, unchanged", ""]
    for call in calls:
        lines += [f"### {call['kind']}: {call['table']} ({call['seconds']} s)", "", "Sent:", "```", call["sent"], "```", "Reply:",
                  "```json", json.dumps(call["reply"], ensure_ascii=False), "```", ""]
    (out / f"NAMES-{database}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    made = len(calls)
    names4b.build_again(database, work, built["password"])
    ll.Learner(lambda: knowledge, runner, svc).step()  # the model server is stopped; a call would still be counted
    again = gm.current_build(store, sid, config_service=svc, pack={})
    kept = sum(len(learned(e)) for e in again.entries if e.kind in (gm.TABLE, gm.COLUMN))
    print(f"SECOND {database} calls={len(calls) - made} words_kept={kept} of {sum(words.values())}", flush=True)
    print(f"SUMMARY {database} tables={len(tables)} minutes={total / 60:.1f} minutes_per_table={total / 60 / len(tables):.2f} "
          f"words={sum(words.values())} words_per_table={sum(words.values()) / len(tables):.1f} calls={made} "
          f"seconds={seconds} tokens={sums} {status['text']}", flush=True)
    print(f"DONE {database} {status['text']} seconds={total}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("database")
    parser.add_argument("--out", required=True)
    options = parser.parse_args()
    main(options.database, Path(options.out))
