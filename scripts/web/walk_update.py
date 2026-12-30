"""Walk the daily update in the real app with a scripted model: Build and Publish, "Plan the updates", run now, the last and
next time, the question about rows that are gone, the error message. Pictures at 1100 and 1400 px.

    python scripts/web/walk_update.py OUTPUT-FOLDER       the walk (starts the app itself)
    python scripts/web/walk_update.py serve               the app with the scripted model
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "web")]

import real_start as rs  # noqa: E402
import walk_build as wb  # noqa: E402


def serve() -> int:
    from autorag import app_main
    from autorag.engine.config import ConfigService

    read, factory = ConfigService.engine_setting, app_main.web_server_factory

    def engine_setting(self, section, key):
        return True if (section, key) == ("build_route", "new_build") else read(self, section, key)

    def scripted_server(parts):
        server = factory(parts)
        model = wb.Scripted()
        server._source_controller.model_service = model  # noqa: SLF001 - only the Build asks it
        parts.update_service.layer.adapter = model.answering_adapter
        return server

    ConfigService.engine_setting = engine_setting
    app_main.web_server_factory = scripted_server
    return app_main.main([])


def run_now(pages: wb.Pages, url: str, name: str) -> str:
    """Press "Update now", wait until it ended, take the pictures; the text of the page."""
    page = pages.page
    page.goto(url + "/admin/update")
    pages.press(page.locator("form[action='/admin/update/run'] button"))
    running = rs.text("UI-ADMIN-UPDATE-RUNNING").split("{")[0]
    began = time.monotonic()
    while True:
        time.sleep(3)
        page.goto(url + "/admin/update")
        if running not in page.locator("main").inner_text():
            break
        if time.monotonic() - began > 600:
            raise RuntimeError("the update did not end in 600 s")
    pages.look(name, own=False)
    return said(pages, name)


def said(pages: wb.Pages, name: str) -> str:
    words = " ".join(pages.page.locator("main").inner_text().split())
    print(f"PAGE {name}: {words[:900]}", flush=True)
    for width in (1100, 1400):
        pages.page.set_viewport_size({"width": width, "height": 800})
        for what in pages.page.evaluate(wb.LAYOUT):
            pages.finding(name, f"at {width} px {what}")
    pages.page.set_viewport_size({"width": 1100, "height": 800})
    for pattern in wb.INTERNAL:
        for found in set(re.findall(pattern, words)):
            pages.finding(name, f"internal word on the page: {found}")
    return words


def expect(pages: wb.Pages, name: str, words: str, key: str) -> None:
    wanted = rs.text(key).split("{")[0].strip()
    if wanted not in words:
        pages.finding(name, f"the page does not say: {wanted}")


def main(out_arg: str) -> int:
    from playwright.sync_api import sync_playwright

    from autorag import app_main
    from autorag.engine.config import ConfigService

    out = Path(out_arg).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="walk_update_", dir=os.environ.get("RUNNER_TEMP") or None))
    password = "Aa1-" + secrets.token_urlsafe(18)
    rs.SECRETS.append(password)
    app = pages = None
    try:
        database = wb.one_database(work / "data")
        rs.make_pack(work / "packs" / rs.PACK_ID)
        cfg = rs.write_settings(rs.pack_settings(work / "packs"))
        svc = ConfigService()
        root = app_main.app_root(svc)
        token_file = root / str(svc.engine_setting("app_main", "first_admin_token_file"))
        url = f"http://127.0.0.1:{int(cfg.get('network.engine_port'))}"
        app = rs.App(work / "server.log", url, command=(str(Path(__file__).resolve()), "serve"))
        app.start()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
            pages = wb.Pages(out, page)
            page.goto(url + "/first-run")
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            rs.SECRETS.append(token)
            page.fill("#setup_code", token)
            page.fill("#username", "walk_admin")
            page.fill("#password", password)
            page.fill("#confirm", password)
            pages.press(page.locator("form[action='/first-run'] button[type=submit]"))
            rs.sign_in_on(page, url, "walk_admin", password)
            wb.connect(pages, url, "calls", database)
            page.goto(url + "/admin/data")
            consent = page.locator("form[action='/admin/sources/storage-consent'] button")
            if consent.count():
                pages.press(consent)
            build = page.locator("form[action='/admin/sources/build'] button")
            if build.count():
                pages.press(build)
            began = time.monotonic()
            while not page.locator(f"main a[href='{wb.PATH}']").count():
                if time.monotonic() - began > 900:
                    raise RuntimeError("no questions after 900 s: " + page.locator("main").inner_text()[:800])
                time.sleep(2)
                page.goto(url + "/admin/data")
            data_root = next(root.rglob("build_journal.sqlite")).parent
            pages.press(page.locator(f"main a[href='{wb.PATH}']"))
            quiet = wb.Pages(out / "build", page)  # the question pages have their own walk
            (out / "build").mkdir(exist_ok=True)
            wb.answer_pages(quiet, url, data_root)

            page.goto(url + "/admin/update")
            pages.look("plan", own=False)
            words = said(pages, "plan")
            expect(pages, "plan", words, "UI-UPDATE-PLAN")
            page.locator("form[action='/admin/update/schedule'] button").first.click()
            page.wait_for_load_state("load")
            page.goto(url + "/admin/update")
            pages.look("planned", own=False)

            expect(pages, "unchanged", run_now(pages, url, "unchanged"), "UI-UPDATE-DONE-UNCHANGED")

            with contextlib.closing(sqlite3.connect(database)) as db, db:
                months = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'calls\\_2%' "
                                                   "ESCAPE '\\' ORDER BY name")]
                db.execute(f"DELETE FROM {months[-2]}")
            words = run_now(pages, url, "rows-gone")
            expect(pages, "rows-gone", words, "UI-UPDATE-ANSWER-DELETED")
            expect(pages, "rows-gone", words, "UI-UPDATE-ANSWER-KEPT")
            kept = page.locator("form[action='/admin/update/missing'] button")
            if kept.count():
                page.select_option("select[name=choice]", "kept")
                pages.press(kept)
                running = rs.text("UI-ADMIN-UPDATE-RUNNING").split("{")[0]
                for _ in range(200):
                    time.sleep(3)
                    page.goto(url + "/admin/update")
                    if running not in page.locator("main").inner_text():
                        break
                pages.look("answered-kept", own=False)
                words = said(pages, "answered-kept")
                if page.locator(f"main a[href='{wb.PATH}']").count():
                    pages.finding("answered-kept", "questions are open after rows were only cleaned up")
                expect(pages, "answered-kept", words, "UI-UPDATE-DONE-PUBLISHED")

            database.rename(database.with_suffix(".away"))
            expect(pages, "lost-source", run_now(pages, url, "lost-source"), "UI-UPDATE-SOURCE-FAILED")
            browser.close()
        print(f"FINDINGS {len(pages.findings)}", flush=True)
        (out / "findings.txt").write_text("\n".join(pages.findings) + "\n", encoding="utf-8")
        return 1 if pages.findings else 0
    except Exception as exc:  # noqa: BLE001
        print(f"WALK RED {type(exc).__name__}: {rs.redact(exc)}", flush=True)
        if pages is not None:
            with contextlib.suppress(Exception):
                pages.look("failed", own=False)
                print("FAILED PAGE " + rs.redact(pages.page.locator("body").inner_text())[:1500], flush=True)
        return 1
    finally:
        if app is not None:
            app.stop()
            with contextlib.suppress(OSError):
                log = (work / "server.log").read_text(encoding="utf-8", errors="replace").splitlines()
                for line in [ln for ln in log if re.search(r"Traceback|Error|failed|refused|reason=", ln)][-40:]:
                    print("APP LOG " + rs.redact(line)[:600], flush=True)
                shutil.copyfile(work / "server.log", out / "server.log")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: walk_update.py output-folder | serve")
    raise SystemExit(serve() if sys.argv[1] == "serve" else main(sys.argv[1]))
