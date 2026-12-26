"""run-layer L3: on one database, Connect + Build in the started app, then the app's own learner with the pinned 4B model.
Writes out/NAMES-<database>.md: seconds per table, every reply unchanged and what stayed after the code checks. No rows leave.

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

    def timed(text, **options):
        started = time.monotonic()
        reply = ask(text, **options)
        calls.append({"table": json.loads(text)["table"], "seconds": round(time.monotonic() - started, 1), "sent": text,
                      "reply": reply})
        print(f"TABLE {database} {calls[-1]['table']} seconds={calls[-1]['seconds']} form={'ok' if reply else 'none'}",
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

    lines = [f"# {database}: {status['text']}", "",
             f"tables published {published}, learning {total} s, build {built['build_seconds']} s", "",
             "## What the app now holds (after the code checks)", ""]
    for entry in sorted(build.entries, key=lambda e: (e.table, e.kind != gm.TABLE, e.column)):
        if entry.kind in (gm.TABLE, gm.COLUMN):
            lines.append(f"- {entry.id} ({entry.role}): {said(entry)}" + (f"\n  evidence: {entry.evidence}"
                         if entry.role == gm.R_UNKNOWN else ""))
    lines += ["", "## Every call, unchanged", ""]
    for call in calls:
        lines += [f"### {call['table']} ({call['seconds']} s)", "", "Sent:", "```json", call["sent"], "```", "Reply:",
                  "```json", json.dumps(call["reply"], ensure_ascii=False), "```", ""]
    (out / f"NAMES-{database}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"DONE {database} {status['text']} seconds={total}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("database")
    parser.add_argument("--out", required=True)
    options = parser.parse_args()
    main(options.database, Path(options.out))
