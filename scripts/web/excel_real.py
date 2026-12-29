"""Excel and CSV as a data source, in the STARTED app, clicked in a real browser. One case per run (GitHub places).

The workbook is made here with invented data. The administrator types its path, confirms the proposal, chooses the tables,
builds and confirms the figures; the user asks three questions. Every expected number is computed HERE from the file as it
is on disk (own reader per layout, never the app's). Then one value is changed (the new number must come), then the file is
deleted (the old number must come, with the time of reading and the reason).

Usage: python scripts/web/excel_real.py <case> <out_dir>
"""

from __future__ import annotations

import csv
import json
import os
import random
import secrets
import sys
import tempfile
import time
import traceback
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook, load_workbook

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts" / "web"))

import real_start as rs  # noqa: E402

ROLE, USER = "analyst", "colette"
REGIONS = ("North", "South", "East", "West")
CASES = ("clean", "titles", "total", "textdates", "commadec", "pointdec", "twosheets", "hidden", "merged", "large",
         "csvsemi", "csvcomma")
RESULT: dict = {"case": "", "checks": [], "questions": [], "seconds": {}}


def check(ok: bool, name: str, detail: str = "") -> bool:
    RESULT["checks"].append({"ok": bool(ok), "name": name, "detail": rs.redact(detail[:600])})
    rs.say(("WORKS " if ok else "FAULT ") + name + ("" if ok else " - " + detail[:600]))
    return bool(ok)


# ---- the invented files ------------------------------------------------------------------------------------------------------

def rows_for(seed: int, count: int) -> list[tuple[str, date, float]]:
    rnd = random.Random(seed)
    first = date(2025, 1, 1)
    return [(REGIONS[rnd.randrange(4)], first + timedelta(days=rnd.randrange(150)),
             rnd.randrange(100000, 999999) / 100) for _ in range(count)]


def euro(value: float) -> str:
    return f"{value:,.2f}".translate(str.maketrans(",.", ".,"))


def point(value: float) -> str:
    return f"{value:,.2f}"


class File:
    """The data of one case and how it is written; `change` rewrites it with one value raised."""

    def __init__(self, case: str, folder: Path) -> None:
        self.case = case
        self.data = rows_for(20261226, {"large": 100000}.get(case, 120))
        self.other = rows_for(77, 60)  # second sheet
        self.path = folder / (case + (".csv" if case.startswith("csv") else ".xlsx"))
        self.write()

    def write(self) -> None:
        case = self.case
        if case.startswith("csv"):
            delimiter, form = (";", euro) if case == "csvsemi" else (",", point)
            with self.path.open("w", encoding="utf-8-sig", newline="") as handle:
                out = csv.writer(handle, delimiter=delimiter)
                out.writerow(("region", "order_date", "amount"))
                out.writerows((region, day.isoformat(), form(value)) for region, day, value in self.data)
            return
        book = Workbook(write_only=case == "large")
        sheet = book.create_sheet("Sales") if case == "large" else book.active
        sheet.title = "Sales"
        if case in ("titles", "merged"):
            sheet.append(("Sales overview of the invented shop",))
            sheet.append(("made for a test",))
            sheet.append(())
        head = ["region", "order_date", "amount"] + (["secret_amount"] if case == "hidden" else [])
        sheet.append(head)
        for region, day, value in self.data:
            row: list = [region, datetime(day.year, day.month, day.day), value]
            if case == "textdates":
                row[1] = day.strftime("%d/%m/%Y")
            if case == "commadec":
                row[2] = euro(value)
            if case == "pointdec":
                row[2] = point(value)
            if case == "hidden":
                row.append(1000000 + value)
            sheet.append(row)
        if case == "total":
            sheet.append(("Total", None, round(sum(value for _r, _d, value in self.data), 2)))
        if case == "twosheets":
            second = book.create_sheet("Returns")
            second.append(("region", "return_date", "returned"))
            for region, day, value in self.other:
                second.append((region, datetime(day.year, day.month, day.day), value))
        if case == "hidden":
            sheet.column_dimensions["D"].hidden = True
        if case == "merged":
            sheet.merge_cells("A1:C1")
        book.save(self.path)

    def change(self) -> None:
        index = next(i for i, row in enumerate(self.data) if row[1].month == 3)
        region, day, value = self.data[index]
        self.data[index] = (region, day, round(value + 5000.25, 2))
        time.sleep(1.1)  # a new modification time
        self.write()

    def read(self, sheet_name: str = "Sales", column: str = "amount") -> list[tuple[str, date, Decimal]]:
        """Own calculation base: the file as it is on disk; a total line and the titles are not data."""
        def number(value) -> Decimal:
            text = str(value)
            if self.case in ("commadec", "csvsemi"):
                text = text.replace(".", "").replace(",", ".")
            else:
                text = text.replace(",", "")
            return Decimal(text).quantize(Decimal("0.01"))

        def day(value) -> date:
            if isinstance(value, datetime):
                return value.date()
            if "/" in value:
                return datetime.strptime(value, "%d/%m/%Y").date()
            return date.fromisoformat(value)

        if self.case.startswith("csv"):
            with self.path.open(encoding="utf-8-sig", newline="") as handle:
                table = list(csv.reader(handle, delimiter=";" if self.case == "csvsemi" else ","))
        else:
            book = load_workbook(self.path, read_only=True, data_only=True)
            table = [list(row) for row in book[sheet_name].iter_rows(values_only=True)]
            book.close()
        head = next(i for i, row in enumerate(table) if row and row[0] == "region")
        at = list(table[head]).index(column)
        return [(row[0], day(row[1]), number(row[at])) for row in table[head + 1:]
                if row and row[0] in REGIONS]


def expected(file: File) -> list[tuple[str, str, dict[str, Decimal]]]:
    """(question, kind, the numbers that must be shown: label -> value)."""
    data = file.read()
    total = sum(v for _r, _d, v in data)
    by_region = {name: sum(v for r, _d, v in data if r == name) for name in REGIONS}
    march = sum(v for _r, d, v in data if d.year == 2025 and d.month == 3)
    asked = [("What is total amount?", "total", {"": total}),
             ("What is total amount by region?", "region", by_region),
             ("What is total amount in March 2025?", "month", {"": march})]
    if file.case == "twosheets":
        asked[2] = ("What is total returned?", "second sheet", {"": sum(v for _r, _d, v in file.read("Returns", "returned"))})
    return asked


# ---- the pages ---------------------------------------------------------------------------------------------------------------

def run(case: str, out: Path) -> None:
    from playwright.sync_api import sync_playwright

    from autorag import app_main
    from autorag.engine.config import ConfigService

    work = Path(tempfile.mkdtemp(prefix="excel_", dir=os.environ.get("RUNNER_TEMP") or None))
    base = str(ConfigService().engine_setting("discovery_report", "default_base_env"))
    if os.environ.get(base):
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(os.environ[base]) / "ms-playwright"))
    os.environ[base] = str(work / "appdata")
    folder = work / "user_files_qz"
    folder.mkdir()
    file = File(case, folder)
    log = work / "server.log"
    passwords = {key: "Aa1-" + secrets.token_urlsafe(18) for key in ("admin", "first", "chosen")}
    rs.SECRETS.extend(passwords.values())
    (work / "settings.yaml").write_text("{}\n", encoding="utf-8")
    cfg = ConfigService(user_config_path=work / "settings.yaml").load()
    url = f"http://127.0.0.1:{int(cfg.get('network.engine_port'))}"
    token_file = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    app = rs.App(log, url, ("-m", "autorag.app_main", "--settings", str(work / "settings.yaml")))
    shots = rs.Run(out)

    def submit(page, selector: str, timeout: float = 120000) -> None:
        with page.expect_navigation(timeout=timeout):
            page.click(selector, timeout=timeout)
        page.wait_for_load_state("load")

    def private(page, where: str) -> None:
        body = page.content().lower()
        check("user_files_qz" not in body, f"no path of the file is shown: {where}")

    def ask(page, question: str) -> dict:
        page.goto(url + "/chat")
        page.fill("#question", question)
        with page.expect_response(lambda r: r.url.endswith("/ask") and r.request.method == "POST", timeout=180000):
            page.click("form[action='/ask'] button[type=submit]")
        article = page.locator("#answer article").last
        article.wait_for(timeout=30000)
        ident = article.locator(".message-id code")
        return {"answer": article.locator(".turn-answer").inner_text(), "all": article.text_content(),
                "id": ident.text_content().strip() if ident.count() else ""}

    def right(got: dict, numbers: dict[str, Decimal]) -> bool:
        if got["id"]:
            return False
        return all(label in got["answer"] and rs.shows(got["answer"], value) for label, value in numbers.items())

    def question(page, label: str, text: str, numbers: dict[str, Decimal]) -> dict:
        began = time.monotonic()
        got = ask(page, text)
        ok = right(got, numbers)
        RESULT["questions"].append({"step": label, "question": text, "ok": ok, "shown": got["answer"][:300], "id": got["id"],
                                    "own": {k: str(v) for k, v in numbers.items()},
                                    "seconds": round(time.monotonic() - began, 2),
                                    "number_shown": bool(rs.numbers_in(got["answer"])) and not got["id"]})
        check(ok, f"{label}: {text}", f"shown={got['answer'][:300]!r} id={got['id']} own={ {k: str(v) for k, v in numbers.items()} }")
        return got

    def preview(admin, path: Path) -> None:
        admin.goto(url + "/admin/sources?kind=excel")
        admin.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        admin.fill("#excel-workbook-path", f'"{path}"')
        submit(admin, "form[action='/admin/sources/excel/path-preview'] button", 180000)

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
            submit(admin, "form[action='/first-run'] button[type=submit]")
            rs.sign_in_on(admin, url, rs.ADMIN_USER, passwords["admin"])

            if case == "merged":  # merged cells inside the table: refused with the reason, nothing published
                bad = folder / "merged_inside.xlsx"
                book = load_workbook(file.path)
                book.active.merge_cells("A6:A7")
                book.save(bad)
                preview(admin, bad)
                check(rs.text("UI-SOURCE-EXCEL-MERGED-CELLS") in admin.inner_text("body"),
                      "merged cells inside the table: refused with the true reason", admin.inner_text("body")[:600])

            began = time.monotonic()
            preview(admin, file.path)
            RESULT["seconds"]["read_and_propose"] = round(time.monotonic() - began, 2)
            rs.pictures(shots, admin, case + "-1-confirm")
            body = admin.inner_text("body")
            if not check(admin.locator("form[action='/admin/sources/excel/confirm']").count() == 1,
                         "the confirmation page is shown", body[:900]):
                raise RuntimeError("no confirmation page")
            private(admin, "confirmation page")
            if case == "total":
                check(admin.locator("input[name=total_0]").is_checked(), "the total row is proposed to be left out")
                check("1 total row left out: row" in body, "the page says which total row is left out", body[:600])
            if case == "hidden":
                check(rs.text("UI-SOURCE-EXCEL-EXCLUDED") in body and "Sales:4" in body, "the hidden column is listed", body[:600])
                check("secret" not in body.lower(), "the hidden column's name and values are not previewed")
            if case in ("csvsemi", "csvcomma", "commadec", "pointdec"):
                chosen = admin.locator("select[name=format_0_2]").input_value()
                want = "comma_decimal" if case in ("csvsemi", "commadec") else "period_decimal"
                check(chosen == want, "the number format is proposed", chosen)
                check(admin.locator("select[name=type_0_2]").input_value() == "number", "the column is proposed as number")
            if case == "textdates":
                check(admin.locator("select[name=type_0_1]").input_value() == "date"
                      and admin.locator("select[name=format_0_1]").input_value() == "day_first", "dates as text: day first proposed")
            began = time.monotonic()
            submit(admin, "form[action='/admin/sources/excel/confirm'] button", 300000)
            RESULT["seconds"]["confirm_and_write"] = round(time.monotonic() - began, 2)
            check(rs.text("UI-SOURCE-SAVE-TABLES") in admin.inner_text("body"),
                  "Excel review opens the table choice step", admin.url)
            admin.goto(url + "/admin/sources")
            total_read = RESULT["seconds"]["read_and_propose"] + RESULT["seconds"]["confirm_and_write"]
            if case == "large":
                check(total_read <= 60, "100,000 rows read within 60 s", f"{total_read} s")
            body = admin.inner_text("body")
            check(rs.text("UI-SOURCE-EXCEL-CURRENT") in body, "the source is saved and current", body[:900])
            private(admin, "sources page")

            admin.goto(url + "/admin/sources?select=all")
            submit(admin, "form[action='/admin/sources/choice'] button")
            submit(admin, 'a[href="/admin/data"].source-primary')
            began = time.monotonic()
            admin.goto(url + "/admin/data")
            submit(admin, "form[action='/admin/sources/storage-consent'] button, form[action='/admin/sources/build'] button")
            state = ""
            while time.monotonic() - began < 600:
                state = str(rs.build_state().get("state"))
                if state not in ("running", "None"):
                    break
                time.sleep(1)
            RESULT["seconds"]["build"] = round(time.monotonic() - began, 2)
            check(state == "ready", "Build ends ready", state)

            admin.goto(url + "/admin/data")
            if admin.locator("form[action='/admin/data/confirm'] button").count():
                submit(admin, "form[action='/admin/data/confirm'] button")
            if admin.locator("form[action='/admin/data/recommended'] button").count():
                submit(admin, "form[action='/admin/data/recommended'] button")
            admin.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")  # folded parts
            if case == "twosheets":  # the figure of the second sheet waits for the administrator's own word, as any figure
                card = admin.locator("article.card").filter(has=admin.locator("input[name=subject][value='Returns.returned']"))
                if card.count():
                    card.locator("select[name=choice]").select_option("sum")
                    with admin.expect_navigation():
                        card.locator("button[type=submit]").click()
            rs.pictures(shots, admin, case + "-2-data")

            admin.goto(url + "/admin/users")
            admin.fill("form[action='/admin/roles/create'] input[name=role]", ROLE)
            submit(admin, "form[action='/admin/roles/create'] button[type=submit]")
            form = "form[action='/admin/users/create'] "
            admin.fill(form + "input[name=username]", USER)
            admin.select_option(form + "select[name=role]", ROLE)
            admin.fill(form + "input[name=temporary_password]", passwords["first"])
            submit(admin, form + "button[type=submit]")
            admin.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")  # folded parts
            rights = admin.locator(f"form[action='/admin/rights']:has(input[name=role][value='{ROLE}'])")
            boxes = rights.locator("input[type=checkbox][name^='r:']")
            for index in range(boxes.count()):
                boxes.nth(index).check()
            with admin.expect_navigation():
                rights.locator("button[type=submit]").click()

            user = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
            rs.sign_in_on(user, url, USER, passwords["first"])
            user.fill("#current_password", passwords["first"])
            user.fill("#password", passwords["chosen"])
            user.fill("#confirm", passwords["chosen"])
            submit(user, "form[action='/password-change'] button[type=submit]")
            if "/login" in user.url:
                rs.sign_in_on(user, url, USER, passwords["chosen"])

            for text, label, numbers in expected(file):
                got = question(user, label, text, numbers)
            rs.pictures(shots, user, case + "-3-answer")
            private(user, "answer page")
            check(file.path.name in got["all"], "the answer names the file", got["all"][:900])
            if case == "hidden":
                got = ask(user, "What is total secret amount?")
                RESULT["questions"].append({"step": "hidden column asked", "ok": bool(got["id"]), "shown": got["answer"][:300],
                                            "question": "What is total secret amount?", "id": got["id"], "own": {},
                                            "number_shown": not got["id"]})
                check(bool(got["id"]), "a hidden column gives no number", got["answer"][:300])

            text = "What is total amount?"
            old = expected(file)[0][2][""]
            file.change()
            new = expected(file)[0][2][""]
            began, got = time.monotonic(), ask(user, text)
            while not right(got, {"": new}) and time.monotonic() - began < 90:
                reading = rs.text("UI-SOURCE-EXCEL-REFRESHING") in got["all"]
                if not check(reading and right(got, {"": old}), "while the new version is read: the old number, said so",
                             got["all"][:600]):
                    break
                time.sleep(3)
                got = ask(user, text)
            RESULT["seconds"]["new_number"] = round(time.monotonic() - began, 2)
            ok = right(got, {"": new})
            RESULT["questions"].append({"step": "after one value changed", "question": text, "ok": ok, "shown": got["answer"][:300],
                                        "id": got["id"], "own": {"": str(new)}, "number_shown": not got["id"]})
            check(ok, "after one value changed: the new number", f"{got['answer'][:300]!r} id={got['id']} own={new} old={old}")

            file.path.unlink()
            got = ask(user, text)
            ok = right(got, {"": new})
            RESULT["questions"].append({"step": "file deleted", "question": text, "ok": ok, "shown": got["answer"][:300],
                                        "id": got["id"], "own": {"": str(new)}, "number_shown": not got["id"]})
            check(ok, "file deleted: the last number", f"{got['answer'][:300]!r} id={got['id']} own={new}")
            check(rs.text("UI-SOURCE-EXCEL-MISSING") in got["all"], "file deleted: the reason is said", got["all"][:900])
            check(str(date.today().year) in got["all"] and file.path.name in got["all"], "file deleted: file and time of reading",
                  got["all"][:900])
            rs.pictures(shots, user, case + "-4-deleted")
            private(user, "answer after deletion")
            admin.goto(url + "/admin/sources")
            check(rs.text("UI-SOURCE-EXCEL-MISSING") in admin.inner_text("body"), "the source page tells the admin",
                  admin.inner_text("body")[:900])
            private(admin, "sources page after deletion")
            browser.close()
    finally:
        app.stop()
        text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        (out / f"{case}-server.log").write_text(rs.redact(text), encoding="utf-8")
        for line in rs.redact(text).splitlines()[-30:]:
            print("  log| " + line.encode("ascii", "backslashreplace").decode("ascii"))


def main(case: str, out_dir: str) -> int:
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    RESULT["case"] = case
    try:
        run(case, out)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        check(False, "the run stopped early", f"{type(exc).__name__}: {str(exc)[:600]}")
    (out / f"{case}.json").write_text(rs.redact(json.dumps(RESULT, indent=1, default=str)), encoding="utf-8")
    faults = [c for c in RESULT["checks"] if not c["ok"]]
    print(f"RESULT {'RED' if faults else 'GREEN'} case={case} faults={len(faults)}", flush=True)
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "excel-out"))
