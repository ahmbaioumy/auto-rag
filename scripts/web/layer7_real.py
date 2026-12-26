"""The knowledge layer over a database, PDF files and an Excel file, in the STARTED app, clicked in a real browser.

The app takes ONE database at a time, so there are two Builds: (1) a small invented database with three PDF files, (2) an
Excel file made here in place of the database, with the same PDF files. After each, the page "This is what I understood" is
read and a picture is taken of the sheet's card and of the list of PDF files.

Usage: python scripts/web/layer7_real.py <out_dir>
"""

from __future__ import annotations

import datetime as dt
import json
import os
import secrets
import sys
import tempfile
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts" / "web"))

from openpyxl import Workbook  # noqa: E402

import real_start as rs  # noqa: E402
from autorag.tests.fixtures.g6 import builders  # noqa: E402
from pdf_real import make_database  # noqa: E402

TITLE = "Orchard harvest log"
RESULT: dict = {"checks": []}


def check(ok: bool, name: str, detail: str = "") -> bool:
    RESULT["checks"].append({"ok": bool(ok), "name": name, "detail": rs.redact(detail[:900])})
    rs.say(("WORKS " if ok else "FAULT ") + name + ("" if ok else " - " + detail[:900]))
    return bool(ok)


def workbook(path: Path) -> None:
    book = Workbook()
    sheet = book.active
    sheet.title = "Harvests"
    sheet.append([TITLE])
    sheet.append([])
    sheet.append(["harvest_no", "plot_no", "picked_on", "kilos"])
    for n in range(1, 61):
        sheet.append([n, n % 6 + 1, dt.date(2026, n % 3 + 1, n % 27 + 1), n * 7 % 90 + 0.5])
    plots = book.create_sheet("Plots")
    plots.append(["plot_no", "soil"])
    for n in range(1, 7):
        plots.append([n, ("clay", "sand", "loam")[n % 3]])
    book.save(path)


def run(out: Path) -> None:
    from playwright.sync_api import sync_playwright

    from autorag import app_main
    from autorag.engine.config import ConfigService

    work = Path(tempfile.mkdtemp(prefix="layer7_", dir=os.environ.get("RUNNER_TEMP") or None))
    base = str(ConfigService().engine_setting("discovery_report", "default_base_env"))
    if os.environ.get(base):
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(os.environ[base]) / "ms-playwright"))
    os.environ[base] = str(work / "appdata")
    folder = work / "user_docs_qz"
    folder.mkdir()
    builders.make_text_pdf(folder / "ladders.pdf", pages=["Every ladder is checked in spring.", "Store it dry."],
                           title="Ladder safety rules", headings=("Before climbing", "Storage"))
    builders.make_text_pdf(folder / "frost.pdf", pages=["Cover the young trees.", "Water them."])
    builders.make_image_only_pdf(folder / "photo.pdf")
    database = work / "shop.sqlite"
    make_database(database)
    orchard = work / "orchard.xlsx"
    workbook(orchard)
    log = work / "server.log"
    passwords = {"admin": "Aa1-" + secrets.token_urlsafe(18)}
    rs.SECRETS.extend(passwords.values())
    (work / "settings.yaml").write_text("{}\n", encoding="utf-8")
    cfg = ConfigService(user_config_path=work / "settings.yaml").load()
    url = f"http://127.0.0.1:{int(cfg.get('network.engine_port'))}"
    token_file = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    app = rs.App(log, url, ("-m", "autorag.app_main", "--settings", str(work / "settings.yaml")))
    shots = rs.Run(out)

    def submit(page, selector: str, timeout: float = 300000) -> None:
        with page.expect_navigation(timeout=timeout):
            page.click(selector, timeout=timeout)
        page.wait_for_load_state("load")

    def build(admin) -> str:
        admin.goto(url + "/admin/sources?select=all")
        submit(admin, "form[action='/admin/sources/choice'] button")
        began = time.monotonic()
        submit(admin, "form[action='/admin/sources/build'] button")
        state = ""
        while time.monotonic() - began < 600:
            state = str(rs.build_state().get("state"))
            if state not in ("running", "None"):
                break
            time.sleep(1)
        return state

    def understood(admin, name: str) -> str:
        admin.goto(url + "/admin/understood")
        rs.pictures(shots, admin, name)
        return admin.inner_text("body")

    def one(admin, selector: str, name: str, has_text: str = "") -> None:
        found = admin.locator(selector, has_text=has_text) if has_text else admin.locator(selector)
        if check(found.count() >= 1, f"picture: {name}", f"{found.count()} found for {selector}"):
            found.first.screenshot(path=str(out / f"{name}.png"))

    def pdf_list(admin, body: str, when: str) -> None:
        listed = admin.locator("ul.u-docs li")
        check(listed.count() == 3, f"{when}: three PDF files in a list of their own", str(listed.count()))
        for text in ("Ladder safety rules | Before climbing | Storage", "PDF file with 2 pages",
                     "No readable text: not used.", "Right needed: PDF files: "):
            check(text in body, f"{when}: the list says '{text}'", body[-1500:])
        check("checked in spring" not in body, f"{when}: no running text of a PDF on the page")

    try:
        app.start(limit=600)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            admin = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
            admin.goto(url + "/first-run")
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            rs.SECRETS.append(token)
            admin.fill("#setup_code", token)
            admin.fill("#username", rs.ADMIN_USER)
            admin.fill("#password", passwords["admin"])
            admin.fill("#confirm", passwords["admin"])
            submit(admin, "button[type=submit]")
            rs.sign_in_on(admin, url, rs.ADMIN_USER, passwords["admin"])

            rs.fill_connection(admin, url, "shop_db", database)
            admin.goto(url + "/admin/sources")
            admin.fill("#pdf-folder", str(folder))
            submit(admin, "form:has(#pdf-folder) button")
            boxes = admin.locator("form[action='/admin/sources/pdfs'] input[type=checkbox]")
            for index in range(boxes.count()):
                boxes.nth(index).check()
            submit(admin, "form[action='/admin/sources/pdfs'] button")
            state = build(admin)
            check(state == "ready", "database and PDF files: Build ends ready", state)
            body = understood(admin, "1-database-and-pdf")
            check("sales" in body, "the database table is on the page", body[:900])
            pdf_list(admin, body, "database and PDF files")
            one(admin, "ul.u-docs", "1-pdf-list")

            # several sources, stage S1: the understanding page shows the FIRST source only, so the database is removed
            # before the workbook is added (database and Excel side by side are proven in the started app from S2 on)
            admin.goto(url + "/admin/sources")
            admin.check("form[action='/admin/sources/remove'] input[name=confirmed]")
            submit(admin, "form[action='/admin/sources/remove'] button")
            admin.goto(url + "/admin/sources")
            admin.fill("#excel-workbook-path", f'"{orchard}"')
            submit(admin, "form[action='/admin/sources/excel/path-preview'] button")
            submit(admin, "form[action='/admin/sources/excel/confirm'] button")
            state = build(admin)
            check(state == "ready", "Excel file and PDF files: Build ends ready", state)
            body = understood(admin, "2-excel-and-pdf")
            for text in ("From the file orchard.xlsx, sheet Harvests, read on ", "From the file orchard.xlsx, sheet Plots",
                         TITLE):
                check(text in body, f"the sheets say their source: '{text}'", body[:1500])
            pdf_list(admin, body, "Excel file and PDF files")
            one(admin, "article.card", "2-excel-sheet-card", TITLE)
            one(admin, "ul.u-docs", "2-pdf-list")
            browser.close()
    finally:
        app.stop()
        if log.exists():
            text = rs.redact(log.read_text(encoding="utf-8", errors="replace"))
            (out / "server.log").write_text(text, encoding="utf-8")
            for line in text.splitlines()[-40:]:
                print("  log| " + line.encode("ascii", "backslashreplace").decode("ascii"))


def main(out_dir: str) -> int:
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    try:
        run(out)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        check(False, "the run stopped early", f"{type(exc).__name__}: {str(exc)[:900]}")
    (out / "layer7.json").write_text(rs.redact(json.dumps(RESULT, indent=1, default=str)), encoding="utf-8")
    faults = [c for c in RESULT["checks"] if not c["ok"]]
    print(f"RESULT {'RED' if faults else 'GREEN'} faults={len(faults)}", flush=True)
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "layer7-out"))
