"""Walk in the real app (scripted model): a folder with a Word file and a text PDF is chosen, built, published, and the chat
quotes a passage of each with its place. Pictures of every page.

    python scripts/web/walk_documents.py OUTPUT-FOLDER
"""
from __future__ import annotations

import contextlib
import json
import os
import secrets
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "web"), str(ROOT / "scripts" / "layer")]

import completeness_sources as made  # noqa: E402
import real_start as rs  # noqa: E402
import walk_build as wb  # noqa: E402

ASKS = (("returns.docx", "Within how many days may a buyer return a kettle?", "30 days"),
        ("handbook.pdf", "What is the warranty period of the cobalt pump?", "18 months"))


class ReadsText(wb.Scripted):
    """The walk's scripted model, which also reads a piece of text: it finds nothing to say about it."""

    def complete_json(self, user_prompt, required_keys, *, system_prompt, schema, cancel, **rest):
        if schema["title"] != "TextReply":
            return super().complete_json(user_prompt, required_keys, system_prompt=system_prompt, schema=schema,
                                         cancel=cancel, **rest)
        items = schema["$defs"]["TextItem"]["properties"]["item"]["enum"]
        return {"parsed": {"version": "1.0", "slice": schema["properties"]["slice"]["enum"][0],
                           "items": [{"item": i, "statements": []} for i in items], "remaining": []}}


def again(page, address: str) -> None:
    """Opens a page that may be reloading itself while a Build runs: an aborted opening is tried again."""
    for left in reversed(range(5)):
        try:
            page.goto(address)
            return
        except Exception as exc:  # noqa: BLE001
            if not left or "ERR_ABORTED" not in str(exc):
                raise
            time.sleep(2)


def left_out_and_rules(pages: wb.Pages, url: str, database: Path) -> None:
    """A small database with a view and a column of pictures joins the files; after Publish the page lists what is left
    out, and why, and the rule texts."""
    with contextlib.closing(sqlite3.connect(database)) as db:
        db.execute("CREATE TABLE tool (tool_id INTEGER PRIMARY KEY, tool_name TEXT NOT NULL, shelf TEXT NOT NULL, "
                   "photo BLOB)")
        db.executemany("INSERT INTO tool VALUES (?,?,?,?)",
                       [(n, f"Tool {n}", f"Shelf {n % 4}", b"x") for n in range(1, 61)])
        db.execute("CREATE VIEW v_tool_count AS SELECT COUNT(*) AS tools FROM tool")
        db.commit()
    page = pages.page
    wb.connect(pages, url, "tools", database)
    page.goto(url + "/admin/data")
    consent = page.locator("form[action='/admin/sources/storage-consent'] button")
    if consent.count():
        pages.press(consent)
    build = page.locator("form[action='/admin/sources/build'] button")
    if build.count():
        pages.press(build)
    began = time.monotonic()
    while page.locator("form[action='/admin/sources/stop']").count() or \
            not page.locator(f"main a[href='{wb.PATH}']").count():
        if time.monotonic() - began > 600:
            raise RuntimeError("the second build did not end: " + page.locator("main").inner_text()[:800])
        time.sleep(2)
        again(page, url + "/admin/data")
    again(page, url + wb.PATH)
    for button in ("BUILD-REVIEW-FINISH", "BUILD-REVIEW-PUBLISH"):
        found = page.get_by_role("button", name=rs.text(button), exact=True)
        if found.count():
            pages.press(found)
    page.eval_on_selector_all("main details", "els => els.forEach(e => e.open = true)")
    pages.look("left-out-and-rules", own=False)
    said = page.locator("main").inner_text()
    print("LEFT OUT PAGE " + " ".join(said.split())[:900], flush=True)
    for wanted in ("Left out, and why", "tool.photo", "v_tool_count"):
        if wanted not in said:
            pages.finding("left-out", f"the published page does not show {wanted}")


def main(out_arg: str) -> int:
    from playwright.sync_api import sync_playwright

    from autorag import app_main
    from autorag.engine.config import ConfigService

    out = Path(out_arg).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="walk_documents_", dir=os.environ.get("RUNNER_TEMP") or None))
    password = "Aa1-" + secrets.token_urlsafe(18)
    rs.SECRETS.append(password)
    app = pages = None
    try:
        folder = work / "files"
        folder.mkdir()
        made.word_file(folder / "returns.docx")
        made.repair_pdf(folder / "handbook.pdf")
        made.shop_csv(folder / "visits.csv")
        (folder / "measures.py").write_text(made.CODE_FILE, encoding="utf-8")
        (folder / "notes.zip").write_bytes(b"PK")
        names = ("returns.docx", "handbook.pdf")
        cfg = rs.write_settings({})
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

            def open_folder() -> None:
                page.goto(url + "/admin/sources")
                page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
                page.fill("#pdf-folder", str(folder))
                pages.press(page.get_by_role("button", name=rs.text("UI-SOURCE-PDF-PREVIEW"), exact=True))
                page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")

            open_folder()
            for name in names:
                page.locator(f"input[name='pdf_chosen:{name}']").check()
            pages.look("files-chosen", own=False)
            pages.press(page.get_by_role("button", name=rs.text("UI-SOURCE-PDF-SAVE"), exact=True))
            page.goto(url + "/admin/data")
            consent = page.locator("form[action='/admin/sources/storage-consent'] button")
            if consent.count():
                pages.press(consent)
            build = page.locator("form[action='/admin/sources/build'] button")
            if build.count():  # the consent button has already started the first Build
                pages.press(build)
            elif not page.locator(f"main a[href='{wb.PATH}'], form[action='/admin/sources/stop']").count():
                pages.look("no-build-button", own=False)
                pages.finding("build", "no Build button for chosen files alone")
            began = time.monotonic()
            while not page.locator(f"main a[href='{wb.PATH}']").count():
                if time.monotonic() - began > 600:
                    raise RuntimeError("the build did not end: " + page.locator("main").inner_text()[:800])
                time.sleep(2)
                again(page, url + "/admin/data")
            open_folder()
            pages.look("files-after-build", own=False)
            page.goto(url + wb.PATH)
            if page.locator("form[action='/admin/build-review/finish']").count():
                pages.look("all-answered", own=False)
                pages.press(page.get_by_role("button", name=rs.text("BUILD-REVIEW-FINISH"), exact=True))
            pages.look("ready-to-publish")
            said = page.locator("main").inner_text()
            if "2 documents" not in said:
                pages.finding("ready", "the page does not say 2 documents")
            pages.press(page.get_by_role("button", name=rs.text("BUILD-REVIEW-PUBLISH"), exact=True))
            pages.look("published", own=False)
            page.goto(url + "/admin/users")
            for number in range(page.locator("form[action='/admin/rights']").count()):
                page.goto(url + "/admin/users")
                page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
                rights = page.locator("form[action='/admin/rights']").nth(number)
                boxes = rights.locator("input[type=checkbox][name^='r:pdf-files']")
                for place in range(boxes.count()):
                    boxes.nth(place).check()
                print(f"RIGHTS form {number}: {boxes.count()} boxes", flush=True)
                if boxes.count():
                    pages.press(rights.locator("button[type=submit]"))
            for name, question, figure in ASKS:
                page.goto(url + "/chat")
                page.fill("#question", question)
                with page.expect_response(lambda r: r.url.endswith("/ask") and r.request.method == "POST",
                                          timeout=600000):
                    page.locator("form[action='/ask'] button[type=submit]").first.click()
                page.wait_for_timeout(2000)
                said = page.locator("body").inner_text()
                print(f"CHAT {name}: " + " ".join(said.split())[:900], flush=True)
                pages.look(f"chat-{name.split('.')[0]}", own=False)
                if figure not in said or name not in said:
                    pages.finding(f"chat-{name}", "the passage with its file is not shown")
            left_out_and_rules(pages, url, work / "tools.sqlite")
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
                shutil.copyfile(work / "server.log", out / "server.log")
                print("\n".join((work / "server.log").read_text(encoding="utf-8", errors="replace").splitlines()[-40:]))


if __name__ == "__main__":
    if sys.argv[1] == "serve":
        wb.Scripted = ReadsText
        raise SystemExit(wb.serve())
    raise SystemExit(main(sys.argv[1]))
