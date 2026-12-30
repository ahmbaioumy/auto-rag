"""Pictures of "What the app will read" in the real app, wide and phone, and the proof that private values are nowhere.

Invented data only: a database with 4 tables, one with 200, a workbook with a hidden sheet and merged headings, a CSV file,
PDF files (a table and a scanned page, a damaged one, one with a password) and a page from a small server in this process.
After the walk every file of the app's data folder, the work folder and the server log is searched for the private values.

    python scripts/web/walk_preview.py OUTPUT-FOLDER
"""
from __future__ import annotations

import base64
import contextlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "web")]

import real_start as rs  # noqa: E402
import walk_build as wb  # noqa: E402
import walk_web  # noqa: E402

from autorag.tests.fixtures.g6.builders import make_pdf_streams  # noqa: E402

PRIVATE = [f"zq{secrets.token_hex(4)}{i}@private.invalid" for i in range(6)]
HTML = ("<html><head><title>Depot news</title></head><body><h1>Depot news</h1><p>The north depot opens at seven.</p>"
        f"<p>Write to {PRIVATE[0]} for a visit.</p><table><caption>parcels by day</caption><tr><th>day</th><th>parcels</th>"
        "</tr>" + "".join(f"<tr><td>2025-03-{i + 1:02d}</td><td>{40 + i}</td></tr>" for i in range(14))
        + "</table></body></html>")

SEND_WORKBOOK = """([name, data]) => {
  const form = document.createElement('form');
  form.method = 'post';
  form.action = '/admin/sources/excel/preview';
  const csrf = document.querySelector('input[name=csrf_token]').value;
  for (const [key, value] of [['csrf_token', csrf], ['workbook_name', name], ['workbook_data', data]]) {
    const field = document.createElement('input');
    field.type = 'hidden';
    field.name = key;
    field.value = value;
    form.appendChild(field);
  }
  document.body.appendChild(form);
  form.submit();
}"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = HTML.encode("utf-8") if self.path == "/news" else b""
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def databases(work: Path) -> tuple[Path, Path]:
    small, large = work / "data" / "depot.sqlite", work / "data" / "many.sqlite"
    with contextlib.closing(sqlite3.connect(small)) as db, db:
        db.execute("CREATE TABLE depot (depot_id INTEGER PRIMARY KEY, depot_name TEXT, region TEXT)")
        db.executemany("INSERT INTO depot VALUES (?, ?, ?)", [(i, f"Depot {i}", "north" if i % 2 else "south") for i in range(1, 13)])
        db.execute("CREATE TABLE shipment (shipment_id INTEGER PRIMARY KEY, depot_id INTEGER, ship_date DATE, units INTEGER, "
                   "charge_amount DECIMAL(10,2))")
        db.executemany("INSERT INTO shipment VALUES (?, ?, ?, ?, ?)",
                       [(i, i % 12 + 1, f"2025-03-{i % 28 + 1:02d}", i % 9 + 1, i * 1.25) for i in range(1, 301)])
        db.execute("CREATE TABLE contact (contact_id INTEGER PRIMARY KEY, email TEXT, note TEXT, depot_id INTEGER)")
        db.executemany("INSERT INTO contact VALUES (?, ?, ?, ?)",
                       [(i, PRIVATE[i % 6], "called about a parcel", i % 12 + 1) for i in range(1, 25)])
        db.execute("CREATE TABLE returns_log (day DATE, reason TEXT, units INTEGER)")
    with contextlib.closing(sqlite3.connect(large)) as db, db:
        for n in range(200):
            db.execute(f"CREATE TABLE stock_area_{n:03d} (item_id INTEGER PRIMARY KEY, amount INTEGER)")
            db.execute(f"INSERT INTO stock_area_{n:03d} VALUES (1, {n})")
    return small, large


def files(work: Path) -> dict[str, Path]:
    from openpyxl import Workbook

    folder = work / "files"
    pdfs = work / "pdfs"
    folder.mkdir()
    pdfs.mkdir()
    book = Workbook()
    sheet = book.active
    sheet.title = "March sales"
    sheet.append(["Shop", "Units", "Amount", "Customer email"])
    for i in range(14):
        sheet.append([f"Shop {i % 4 + 1}", i + 1, (i + 1) * 3.5, PRIVATE[i % 6]])
    sheet.append(["Shop 9", 2, "=B17*3", PRIVATE[1]])  # a formula that was never calculated
    hidden = book.create_sheet("Old prices")
    hidden.sheet_state = "hidden"
    hidden.append(["Item", "Price"])
    hidden.append(["Box", 4])
    hidden.append(["Bag", 2])
    heads = Workbook()
    heads.active.title = "March sales"
    heads.active.append(["Shop", "Sales", None])
    heads.active.append([None, "Units", "Amount"])
    heads.active.merge_cells("A1:A2")
    heads.active.merge_cells("B1:C1")
    for i in range(6):
        heads.active.append([f"Shop {i + 1}", i + 1, (i + 1) * 3.5])
    out = {"merged": folder / "merged-heads.xlsx", "excel": folder / "sales.xlsx", "csv": folder / "visits.csv", "damaged": folder / "damaged.xlsx",
           "locked": folder / "locked.xlsx", "pdfs": pdfs}
    book.save(out["excel"])
    heads.save(out["merged"])
    out["csv"].write_text("day;place;visitor email;count\n" + "".join(
        f"2025-03-{i + 1:02d};North;{PRIVATE[i % 6]};{i + 3}\n" for i in range(15)), encoding="utf-8")
    out["damaged"].write_bytes(b"PK\x03\x04 this is not a whole workbook")
    out["locked"].write_bytes(bytes.fromhex("d0cf11e0a1b11ae1") + b"\0" * 2048)

    def text(x, y, value):
        return f"BT /F1 11 Tf {x} {y} Td ({value}) Tj ET "

    grid = "".join(f"72 {600 - i * 20} m 432 {600 - i * 20} l S " for i in range(4)) + "".join(
        f"{72 + i * 120} 600 m {72 + i * 120} 540 l S " for i in range(4))
    grid += "".join(text(77 + c * 120, 586 - r * 20, value) for r, row in enumerate(
        (("Queue", "Calls", "Email"), ("North", "4", PRIVATE[2]), ("South", "5", PRIVATE[3]))) for c, value in enumerate(row))
    make_pdf_streams(pdfs / "operations.pdf", streams=[
        text(72, 700, "Calls are counted when they are answered.") + grid, "100 100 400 600 re f "])
    (pdfs / "broken.pdf").write_bytes(b"%PDF-1.7 this file was cut off")
    (pdfs / "secret.pdf").write_bytes(b"%PDF-1.7\ntrailer << /Encrypt 5 0 R >>\n%%EOF")
    return out


def main(out_arg: str) -> int:
    from playwright.sync_api import sync_playwright

    from autorag import app_main
    from autorag.engine.config import ConfigService

    out = Path(out_arg).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="walk_preview_", dir=os.environ.get("RUNNER_TEMP") or None))
    password = "Aa1-" + secrets.token_urlsafe(18)
    rs.SECRETS.append(password)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{httpd.server_port}"
    findings: list[str] = []
    number = [0]
    app = None

    def finding(name: str, what: str) -> None:
        line = f"FINDING {name}: {what}"
        if line not in findings:
            findings.append(line)
            print(line, flush=True)

    try:
        rs.make_pack(work / "packs" / rs.PACK_ID)
        cfg = rs.write_settings(rs.pack_settings(work / "packs"))
        svc = ConfigService()
        root = app_main.app_root(svc)
        (work / "data").mkdir()
        small, large = databases(work)
        made = files(work)
        token_file = root / str(svc.engine_setting("app_main", "first_admin_token_file"))
        url = f"http://127.0.0.1:{int(cfg.get('network.engine_port'))}"
        app = rs.App(work / "server.log", url, command=(str(Path(walk_web.__file__).resolve()), "serve"))
        app.start()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_context(viewport={"width": 1280, "height": 800}).new_page()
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
            preview = url + "/admin/sources/preview"

            def look(name: str, expect: tuple[str, ...] = ()) -> None:
                number[0] += 1
                stem = f"{number[0]:02d}-{name}"
                for width in (1280, 390):
                    page.set_viewport_size({"width": width, "height": 800})
                    page.screenshot(path=str(out / f"{stem}-{width}.png"), full_page=True)
                    for what in page.evaluate(wb.LAYOUT):
                        finding(stem, f"at {width} px {what}")
                page.set_viewport_size({"width": 1280, "height": 800})
                said = page.locator("main").inner_text()
                print(f"PAGE {stem}: " + rs.redact(" ".join(said.split()))[:700].encode("ascii", "replace").decode(), flush=True)
                content = page.content()
                for value in PRIVATE:
                    if value in content:
                        finding(stem, "a private value is in the page")
                for pattern in wb.INTERNAL:
                    for found in set(re.findall(pattern, said)):
                        finding(stem, f"internal word on the page: {found}")
                for part in expect:
                    if part.casefold() not in said.casefold():
                        finding(stem, f"missing on the page: {part}")

            def open_item(label: str) -> None:
                page.goto(preview)
                pages.press(page.get_by_role("link", name=label, exact=True))

            page.goto(preview)
            look("nothing-added", ("No source has been added yet",))

            rs.fill_connection(page, url, "depot", small)
            page.goto(url + "/admin/sources")
            look("sources-page-with-the-button", ("See what the app will read",))
            page.goto(preview)
            look("four-tables", ("depot", "shipment", "contact", "Will be used"))
            for table, expect in (("shipment", ("Rows: 300",)), ("contact", ("look private", "covered")),
                                  ("returns_log", ("no rows",)), ("depot", ("Depot 1",))):
                page.goto(preview)
                pages.press(page.locator("li a", has_text=table).first)
                look("table-" + table, expect)
            page.goto(preview)
            pages.press(page.locator("li", has_text="returns_log").locator("button"))
            look("after-leave-out", ("Left out",))
            pages.press(page.locator("li", has_text="returns_log").locator("button"))

            page.goto(url + "/admin/sources")  # one database at a time: the small one is removed first
            page.evaluate("() => document.querySelectorAll('details').forEach(fold => fold.open = true)")
            gone = page.locator("form[action='/admin/sources/remove']").first
            gone.locator("input[type=checkbox]").check()
            pages.press(gone.locator("button"))
            page.goto(url + "/admin/sources?add=1&kind=sqlite")
            page.fill("#sqlite-name", "many")
            page.fill("#sqlite-database", str(large))
            pages.press(page.locator("#sqlite-source-form button[type=submit]"))
            page.goto(preview)
            look("two-hundred-tables", ("Tables: 200",))
            pages.press(page.get_by_role("link", name="Next page"))
            look("two-hundred-page-2", ("Page 2",))
            page.fill("#preview-search", "area_17")
            pages.press(page.get_by_role("button", name="Search"))
            look("two-hundred-search", ("stock_area_17",))

            def upload(path: Path) -> None:
                page.goto(url + "/admin/sources?add=1&kind=excel")
                # the page offers no second file while one is being looked at, so the walk posts the form's own fields
                with page.expect_navigation():
                    page.evaluate(SEND_WORKBOOK, [path.name, base64.b64encode(path.read_bytes()).decode("ascii")])

            upload(made["merged"])  # merged headings: the app refuses the file at upload and says why
            look("excel-merged-heads-refused", ("merged cells",))
            upload(made["excel"])
            page.goto(preview + "?excel=1")
            look("excel-hidden-sheet", ("Old prices", "hidden sheet", "no saved value", "covered"))
            upload(made["csv"])
            page.goto(preview + "?excel=1")
            look("csv", ("semicolons", "covered"))
            for name in ("damaged", "locked"):
                upload(made[name])
                look(f"excel-{name}-answer")

            page.goto(url + "/admin/sources?pdf_folder=" + str(made["pdfs"]).replace("\\", "%5C").replace(":", "%3A"))
            page.evaluate("() => document.querySelectorAll('details').forEach(fold => fold.open = true)")
            for box in page.locator("form[action='/admin/sources/pdfs'] input[type=checkbox]").all():
                box.check()
            pages.press(page.locator("form[action='/admin/sources/pdfs'] button"))
            page.goto(preview)
            look("pdf-list", ("operations.pdf", "broken.pdf", "secret.pdf", "Not opened yet"))
            open_item("operations.pdf")
            look("pdf-table-and-scanned-page", ("Pages: 2", "scanned", "covered", "not shown here"))
            open_item("broken.pdf")
            look("pdf-damaged", ("damaged", "cannot be used"))
            open_item("secret.pdf")
            look("pdf-password", ("password", "cannot be used"))
            page.goto(preview)
            look("pdf-list-after-opening", ("Will be used", "cannot be used"))

            page.goto(url + "/admin/sources")
            page.fill("#web-address", site + "/news")
            pages.press(page.locator("form[action='/admin/sources/web/add'] button"))
            open_item(site + "/news")
            look("web-page", ("Depot news", "parcels"))
            browser.close()
    except Exception as exc:  # noqa: BLE001
        finding("walk", f"stopped: {type(exc).__name__}: {rs.redact(exc)}"[:600])
    finally:
        httpd.shutdown()
        if app is not None:
            app.stop()

    # the proof: nothing the preview showed or covered is on disk or in a log; the sources made above are not searched
    mine = {(work / name).resolve() for name in ("data", "files", "pdfs")}
    needles = [value.encode(encoding) for value in PRIVATE for encoding in ("utf-8", "utf-16-le")]
    searched = 0
    for base in {work.resolve(), Path(os.environ["LOCALAPPDATA"], "AutoRAG").resolve(),
                 Path(app_main.app_root(ConfigService())).resolve()}:
        for path in base.rglob("*") if base.is_dir() else ():
            if not path.is_file() or any(folder in path.resolve().parents for folder in mine):
                continue
            with contextlib.suppress(OSError):
                content = path.read_bytes()
                searched += 1
                if any(needle in content for needle in needles):
                    finding("disk", f"a private value is in {path.name}")
    with contextlib.suppress(OSError):
        shutil.copyfile(work / "server.log", out / "server.log")
    print(f"SEARCHED {searched} files for {len(PRIVATE)} private values", flush=True)
    print(f"FINDINGS {len(findings)}", flush=True)
    (out / "findings.txt").write_text(f"searched {searched} files\n" + "\n".join(findings) + "\n", encoding="utf-8")
    return 1 if findings or not searched else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: walk_preview.py output-folder")
    raise SystemExit(main(sys.argv[1]))
