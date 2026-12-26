"""L4c: the page of the really started app on one public database, before and after the app's own learner ran with the pinned 4B
model: pictures at 1100 and 360 px and the number of question cards per 20 tables. CI only.

    python scripts/result/l4c_pictures.py <database> out
"""
from __future__ import annotations

import re
import shutil
import sys
import tempfile
import time
import types
import zipfile
from pathlib import Path

import pages2_height as base

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "names4b")]
import run as names4b  # noqa: E402  (the pinned model and llama.cpp of the learning proof)

rt, real, SETTINGS = base.rt, base.real, names4b.SETTINGS
ROOT = Path(__file__).resolve().parents[2]


def make_utf8(path: Path) -> str:
    """AdventureWorksLT holds some names that are no valid UTF-8; the Build of this tree stops on them (reported). For the
    pictures the CI copy is re-written as UTF-8, and the number of changed values is said."""
    import sqlite3

    changed = 0
    with sqlite3.connect(path) as db:
        db.text_factory = bytes
        for (table,) in db.execute("select name from sqlite_master where type='table'").fetchall():
            name = table.decode()
            columns = [r[1].decode() for r in db.execute(f'pragma table_info("{name}")').fetchall()]
            for column in columns:
                found = db.execute(f'select rowid, "{column}" from "{name}" where typeof("{column}")=\'text\'').fetchall()
                for rowid, value in found:
                    try:
                        value.decode("utf-8")
                    except UnicodeDecodeError:
                        db.execute(f'update "{name}" set "{column}"=? where rowid=?', (value.decode("cp1252", "replace"), rowid))
                        changed += 1
    db.close()
    return f"test copy: {changed} values were no valid UTF-8 and were re-written"


def words_of(out: Path, part: str, store, sid, svc) -> str:
    """Every everyday word and row name the model left after the code checks, one line each."""
    from autorag.engine import generated_measures as gm, knowledge_layer as kl

    build = gm.current_build(store, sid, config_service=svc, pack={})
    lines, words = [], 0
    for e in sorted((*build.entries, *build.layer), key=lambda e: e.id):
        if e.kind in (gm.TABLE, gm.COLUMN):
            said = [w for w, origin, state in e.names if origin == kl.AI and state != kl.REJECTED]
            words += len(said)
            row = f" | one row: {e.row}" if e.kind == gm.TABLE else ""
            if said or row:
                lines.append(f"{e.id}: {', '.join(said)}{row}")
    (out / f"{part}-words.txt").write_text("\n".join(lines), encoding="utf-8")
    figures = [e for e in build.layer if e.kind == gm.FIGURE]
    named = sum(any(origin == kl.AI and state != kl.REJECTED for _, origin, state in e.names) for e in figures)
    tables = [e for e in build.entries if e.kind == gm.TABLE]
    held = sum(any(origin == kl.AI and state != kl.REJECTED for _, origin, state in e.names) for e in tables)
    return f"everyday words from the model: {words}; tables with one {held}/{len(tables)}; figures with one {named}/{len(figures)}"


def learn(out: Path, part: str) -> str:
    """The app's learner over the store of the running app (as scripts/layer/learn_proof.py does it)."""
    work = Path(tempfile.mkdtemp(prefix="l4c-model-")).resolve()
    model = work / str(SETTINGS["model_file"])
    real.fetch(str(SETTINGS["model_url"]), model, str(SETTINGS["model_sha256"]))
    real.fetch(real.LLAMA_ZIP_URL, work / "llama.zip", real.LLAMA_ZIP_SHA256)
    with zipfile.ZipFile(work / "llama.zip") as packed:
        packed.extractall(work / "llama")
    shutil.copytree(next((work / "llama").rglob("llama-server.exe")).parent, ROOT / "autorag_staging" / "llama_cpp",
                    dirs_exist_ok=True)
    from autorag.engine import app_sources as src, knowledge_layer as kl, layer_learn as ll
    from autorag.engine.ai_path import AiRunner
    from autorag.engine.app_model import AppModelService
    from autorag.engine.egress_guard import EgressGuard
    from autorag.engine.knowledge_store import StoreRefusedError

    svc, cfg, _r, logs, audit, store, _s = rt._app_data()  # noqa: SLF001
    sid = src.source_id_of(src.configured_entry(cfg, svc))
    kl.attach(store, sid, svc, {})
    egress = EgressGuard.from_config(cfg, config_service=svc,
                                     audit_db_path=logs / str(svc.engine_setting("app_main", "audit_file")),
                                     last_block_path=logs / str(svc.engine_setting("app_main", "egress_block_file")))
    (work / "model-data").mkdir()
    service = AppModelService(config_service=svc, egress_guard=egress, audit_store=audit, vault=None, data_dir=work / "model-data")
    server, adapter, _print = service._local_candidate(model)  # noqa: SLF001
    runner = AiRunner(types.SimpleNamespace(get_adapter=lambda: adapter), svc)
    learner = ll.Learner(lambda: types.SimpleNamespace(store=store, source_id=sid, _pack={}), runner, svc)
    began = time.monotonic()
    try:
        for left in (2, 1, 0):  # the running app may publish between the read and the write: the next round writes it
            try:
                published = learner.step()
                break
            except StoreRefusedError:
                if not left:
                    raise
    finally:
        server.stop()
    said = words_of(out, part, store, sid, svc)
    return f"{said}; learning: {published} tables, {round(time.monotonic() - began)} s, {learner.status()['text']}"


def main() -> int:
    part, out = sys.argv[1], Path(sys.argv[2]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    loop, old = base.start(part, out)
    lines, problems = [], []
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            loop.page = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
            page = loop.page
            page.set_default_timeout(120000)
            loop.first_admin()
            page.goto(loop.url + "/admin/sources")
            if part == "adventureworks":
                lines.append(make_utf8(Path(loop.database)))
            base.connect(loop)
            base.build(loop)

            def look(what: str) -> None:
                page.goto(loop.url + "/admin/understood")
                height = page.evaluate("document.body.scrollHeight")
                text = page.inner_text("main")
                questions = page.locator("article.u-doubt").count()
                tables = int(re.search(r"(\d+) tables", text).group(1))
                page.set_viewport_size({"width": 360, "height": 800})
                wide = page.evaluate("document.documentElement.scrollWidth")
                page.set_viewport_size({"width": 1100, "height": 800})
                lines.append(f"{part} {what}: questions={questions} tables={tables} per20={round(questions * 20 / tables, 1)} "
                             f"height={height} width360={wide}")
                print(lines[-1], flush=True)
                if wide > 360:
                    problems.append(f"{what}: side scrolling at 360 ({wide})")
                if "UI-" in text or "LAYER-" in text:
                    problems.append(f"{what}: a text id is shown")
                (out / f"{part}-{what}.txt").write_text(text, encoding="utf-8")
                real.pictures(loop, page, f"{part}-understood-{what}")

            look("before")
            lines.append(learn(out, part))
            print(lines[-1], flush=True)
            look("after")
            yes = 'article.u-doubt form[action="/admin/understood/sums"] button[value=yes]'
            ticked = 'article.u-doubt:has(input[type=checkbox]:checked) button[value=yes]'
            if page.locator(ticked).count():
                page.locator(ticked).first.click()
                page.wait_for_load_state()
                if "saved=1" not in page.url:
                    problems.append("Yes to all ticked was not saved")
                look("after-yes")
            elif page.locator(yes).count():
                lines.append("no pre-ticked question")
            browser.close()
    finally:
        (out / f"heights-{part}.txt").write_text("\n".join(lines + problems), encoding="utf-8")
        base.finish(loop, old, out)
    print("\n".join(problems))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
