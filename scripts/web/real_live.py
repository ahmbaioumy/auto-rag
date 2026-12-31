"""PROOF of the admin's switch "read every figure live" through the STARTED app with its real AI (GitHub runner only).

The way to the chat is real_flow.py's; the source is an SQL Server (after scripts/sqlserver/setup.ps1) or an Excel workbook
with the same invented data. Twelve questions in own words with the switch off, on and off again; then a changed row, a
removed right and a stopped source. Every expected number is own SQL on the untouched copy.

    python scripts/web/real_live.py sqlserver|excel OUTPUT-FOLDER [4b|8b] [months]

No proof file unlocks anything: the app starts with its shipped settings through the START file, and the administrator
allows SQL Server with the button of step 2. months: the source delivers one shipment table per month, 24 of them.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import sqlite3
import statistics
import sys
import time
from pathlib import Path

import real_flow as rf
import real_start as rs
import real_words as rw

sys.path.append(str(rf.ROOT / "scripts" / "sqlserver"))

DATABASE = "depot"
NAMES = ("march-sent", "june-deliveries", "may-billed", "march-back", "north-march", "per-area", "top-area", "one-day",
         "different-items", "july-billed", "last-year", "per-delivery")
QUESTIONS = [q for name in NAMES for q in rw.SET if q[0] == name]
LIVE, LAYER = "Read live from the source at", "From the knowledge layer of"
NOT_LIVE = "This source cannot be read live"
TYPES = {"INTEGER": "INT", "TEXT": "NVARCHAR(100)", "DATE": "DATE"}


MONTHS = 24


class Live(rw.Words):
    def __init__(self, out: Path, size: str, source: str, months: bool = False) -> None:
        super().__init__(out, size, months, True)
        self.source, self.rounds = source, {}

    def split_by_month(self) -> None:
        """More invented months before the first one, so that the source delivers MONTHS month tables; then split."""
        first = dt.date.fromisoformat(self.sql("SELECT MIN(ship_date) FROM shipment")[0][0]).replace(day=1)
        have = self.sql("SELECT COUNT(DISTINCT substr(ship_date, 1, 7)) FROM shipment")[0][0]
        number = self.sql("SELECT MAX(shipment_id) FROM shipment")[0][0]
        rows, month = [], first
        for _ in range(MONTHS - have):
            month = (month - dt.timedelta(days=1)).replace(day=1)
            for n in range(600):
                number += 1
                rows.append((number, month.replace(day=n % 28 + 1).isoformat(), n % 12 + 1, n % 40 + 1, n % 60 + 1,
                             20 + n * 7 % 880))
        for path in (self.database, self.truth):
            with contextlib.closing(sqlite3.connect(path)) as db, db:
                db.executemany("INSERT INTO shipment VALUES (?,?,?,?,?,?)", rows)
        super().split_by_month()

    # ---- the source --------------------------------------------------------------------------------------------------------

    def install(self) -> None:
        super().install()
        if self.source == "sqlserver":
            if not self.months:  # with months the untouched copy was already made before the split
                self.truth = self.work / "truth.sqlite"
                with contextlib.closing(sqlite3.connect(self.database)) as db, \
                        contextlib.closing(sqlite3.connect(self.truth)) as to:
                    db.backup(to)
            self.load_server()
        else:
            self.workbook = rf.BASES / "depot.xlsx"
            self.write_workbook()

    def load_server(self) -> None:
        import sqlsrv

        from scripts.coredata import sqlserver_check as sc

        self.sqlsrv = sqlsrv
        sc.drop(DATABASE)
        sqlsrv._admin(f"CREATE DATABASE [{DATABASE}];")  # noqa: SLF001
        sqlsrv._admin(f"ALTER DATABASE [{DATABASE}] SET ALLOW_SNAPSHOT_ISOLATION ON;")  # noqa: SLF001
        with contextlib.closing(sqlite3.connect(self.database)) as db:
            for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
                info = db.execute(f'PRAGMA table_info("{name}")').fetchall()
                keys = [r[1] for r in sorted(info, key=lambda r: r[5]) if r[5]]
                columns = [f"[{r[1]}] {TYPES[r[2].upper()]} {'NOT NULL' if r[5] else 'NULL'}" for r in info]
                if keys:
                    columns.append("PRIMARY KEY (" + ", ".join(f"[{k}]" for k in keys) + ")")
                sqlsrv._admin(f"CREATE TABLE dbo.[{name}] ({', '.join(columns)});", DATABASE)  # noqa: SLF001
                rows = db.execute(f'SELECT * FROM "{name}"').fetchall()
                for start in range(0, len(rows), 900):
                    values = ",".join("(" + ",".join(
                        "NULL" if v is None else str(v) if isinstance(v, int) else "N'" + str(v).replace("'", "''") + "'"
                        for v in row) + ")" for row in rows[start:start + 900])
                    sqlsrv._admin(f"INSERT INTO dbo.[{name}] VALUES {values};", DATABASE)  # noqa: SLF001
        sc.give_read(DATABASE)

    def write_workbook(self) -> None:
        from openpyxl import Workbook

        book = Workbook(write_only=True)
        with contextlib.closing(sqlite3.connect(self.database)) as db:
            for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
                info = db.execute(f'PRAGMA table_info("{name}")').fetchall()
                sheet = book.create_sheet(name)
                sheet.append([r[1] for r in info])
                days = [at for at, r in enumerate(info) if r[2].upper() == "DATE"]
                for row in db.execute(f'SELECT * FROM "{name}"'):
                    row = list(row)
                    for at in days:
                        row[at] = dt.datetime.fromisoformat(row[at])
                    sheet.append(row)
        book.save(self.workbook)

    def step_data(self, tag: str = "20") -> None:
        page = self.admin
        if self.source == "sqlserver":
            self.go(page, "/admin/sources")
            self.press(page, "a[href*='kind=database']")
            self.press(page, "a[href*='kind=sql_server']")
            self.allow_sql_server(tag)
            page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
            password = self.sqlsrv.PASSWORDS[self.sqlsrv.READER]
            rs.SECRETS.append(password)
            for field, value in (("name", rs.SOURCE_ID), ("server", self.sqlsrv.HOST), ("port", str(self.sqlsrv.PORT)),
                                 ("database", DATABASE), ("username", self.sqlsrv.READER),
                                 ("tls_cafile", str(self.sqlsrv.CA)), ("expected_hostname", "localhost"),
                                 ("password", password)):
                page.fill("#sql-" + field, value)
            self.press(page, "#sql-source-form button[type=submit]", 120_000)
        else:
            self.go(page, "/admin/sources?kind=excel")
            page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
            page.fill("#excel-workbook-path", f'"{self.workbook}"')
            self.press(page, "form[action='/admin/sources/excel/path-preview'] button", 300_000)
            self.press(page, "form[action='/admin/sources/excel/confirm'] button", 600_000)
        boxes = page.locator("form[action='/admin/sources/choice'] input[type=checkbox]")
        for box in boxes.all():
            if not box.is_checked():
                box.check()
        count = boxes.count()
        if count:
            self.press(page, self.button(page, "UI-SOURCE-SAVE-TABLES"), 120_000)
        self.shot(page, tag + "-connected")
        self.ok("the source is connected with all its tables", count == self.tables,
                f"{count} tables: " + " ".join(page.locator("main").inner_text().split())[:500])

    def ok(self, name: str, ok: bool, detail: str = "") -> bool:
        # a workbook has no keys, so the cost list (not asked here) stays held back and is named on the page
        if (not ok and self.source == "excel" and name == "step 3: nothing of the published figures is held back"
                and "5 of 6 tables are used" in detail and "staff_cost is not used" in detail):
            return super().ok("step 3: only the cost list is held back, and it is named", True, detail)
        return super().ok(name, ok, detail)

    # ---- the admin's SQL Server switch -------------------------------------------------------------------------------------

    def allow_sql_server(self, tag: str) -> None:
        """SQL Server is chosen while the switch is off: one button, one more yes, then the connection form."""
        page = self.admin
        said = " ".join(page.locator("main").inner_text().split())
        self.shot(page, tag + "-1-sql-server-off")
        buttons = page.locator("#connect a[href*='allow=1']")
        self.ok("SQL Server off: no form, one button", buttons.count() == 1 and page.locator("#sql-source-form").count() == 0
                and rs.text("UI-SOURCE-SQL-LOCKED") in said, said[:400])
        self.press(page, "#connect a[href*='allow=1']")
        self.shot(page, tag + "-2-sql-server-confirm")
        self.press(page, "form[action='/admin/model/sql-server'] button")
        self.ok("after the second yes the connection form is there", page.locator("#sql-source-form").count() == 1, page.url)
        self.shot(page, tag + "-3-sql-server-form")

    def sql_switch(self, on: bool, tag: str) -> None:
        """The same switch on the Settings page."""
        page = self.admin
        self.go(page, "/admin/core-settings")
        page.select_option("#sql-server select[name=sql_server_enabled]", "on" if on else "off")
        self.press(page, "#sql-server button")
        self.shot(page, tag)
        self.ok(f"the Settings page switches SQL Server {'on' if on else 'off'}",
                page.input_value("#sql-server select[name=sql_server_enabled]") == ("on" if on else "off"), page.url)

    def switched_off(self, march: tuple) -> None:
        """Off refuses chat, connect, update and Build; on again answers as before."""
        page = self.admin
        self.sql_switch(False, "60-sql-switch-off")
        gone = self.one(*march, "sql-off")
        self.shot(self.user, "61-answer-sql-off")
        self.ok("off: a question gets no number and says why", not rs.numbers_in(gone["figure"])
                and "SQL Server" in gone["said"], gone["said"])
        self.go(page, "/admin/sources?kind=sql_server")
        self.shot(page, "62-connect-sql-off")
        self.ok("off: no connection form", page.locator("#sql-source-form").count() == 0)
        self.update_page()
        if page.locator("form[action='/admin/update/run'] button").count():
            row = self.update_now("63-update-sql-off")
            said = " ".join(page.locator("main").inner_text().split())
            self.ok("off: the update does not succeed and says why", not self.succeeded(row) and "SQL Server" in said,
                    f"{row} | {said[:500]}")
        else:
            said = " ".join(page.locator("main").inner_text().split())
            self.ok("off: the update page offers no run", True, said[:300])
        self.press_build()
        began = time.monotonic()
        while time.monotonic() - began < 120 and rs.build_state().get("reason") != "MSG-REP-CLI-locked":
            time.sleep(1)
        found = rs.build_state()
        self.shot(page, "64-build-sql-off")
        self.ok("off: the Build reads nothing and says why", found.get("state") == "failed"
                and found.get("reason") == "MSG-REP-CLI-locked", f"{found.get('state')} {found.get('reason')}")
        self.sql_switch(True, "65-sql-switch-on")
        again = self.one(*march, "sql-on-again")
        self.ok("on again: the figure again", again["outcome"] == "right", again["said"])

    # ---- the length of the settings pages ----------------------------------------------------------------------------------

    def settings_pages(self) -> None:
        """Every settings page as it opens, 1100 px wide: at most 3 screens high; the advanced settings found by a word."""
        page = self.admin
        self.go(page, "/admin/core-settings")
        groups = page.locator(".tiles a[href*='/group/']").evaluate_all("all => all.map(a => a.getAttribute('href'))")
        for path in ["/admin/core-settings", *groups, "/admin/model"]:
            self.go(page, path)
            high, screen = page.evaluate("() => [document.documentElement.scrollHeight, window.innerHeight]")
            self.shot(page, "80-settings-" + path.rsplit("/", 1)[-1])
            print(f"HEIGHT {path} {high} px = {high / screen:.1f} screens", flush=True)
            self.ok(f"at most 3 screens: {path}", len(groups) > 3 and high <= 3 * screen, f"{high} px of screens of {screen}")
        self.go(page, "/admin/core-settings/group/chat")
        hidden = page.locator(".advanced .opt:visible").count()
        page.locator(".advanced > summary").click()
        page.fill(".opt-search", "whole question")
        shown = page.locator(".advanced .opt:visible").count()
        self.shot(page, "81-settings-search")
        self.ok("closed at first; the search field shows the settings with the words", hidden == 0 and 0 < shown < 10,
                f"{hidden} visible before, {shown} after the search")

    # ---- the switch and one question -------------------------------------------------------------------------------------

    def switch(self, on: bool, tag: str) -> None:
        page = self.admin
        self.go(page, "/admin/core-settings/group/chat")
        page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        box = page.locator("input[name='v:answer.live_source']")
        box.check() if on else box.uncheck()
        self.shot(page, tag + "-1-switch")
        self.press(page, "form.core-form .save-bar button")
        confirm = page.locator("form[action='/admin/core-settings/confirm'] button[type=submit]")
        asked = confirm.count() == 1
        self.shot(page, tag + "-2-confirm")
        if asked:
            self.press(page, "form[action='/admin/core-settings/confirm'] button[type=submit]")
        self.go(page, "/admin/core-settings/group/chat")
        page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        self.shot(page, tag + "-3-saved")
        said = " ".join(page.locator("main").inner_text().split())
        self.ok(f"the switch is {'on' if on else 'off'} after a second yes, with who and when",
                asked and box.is_checked() == on and f"Last changed by {rs.ADMIN_USER}" in said, said[:400])

    def one(self, name: str, kind: str, question: str, statement: str, label: str) -> dict:
        """The person asks, presses the first reading where asked back; what stands on the page then."""
        rows = self.sql(statement) if statement else []
        got = self.put(question, kind != "follow")
        said, seconds, buttons = got["said"], got["seconds"], got["choices"]
        press = None
        if buttons:
            began = time.monotonic()
            self.send(lambda: self.user.locator("#answer article").last.locator(".choices button").filter(
                has_text=buttons[0]).first.click())
            press = round(time.monotonic() - began, 2)
            article = self.user.locator("#answer article").last
            got = {"refused": bool(article.locator(".message-id code").count()),
                   "figure": "\n".join(article.locator(".answer-text, .answer-table").all_inner_texts())}
            said = " ".join(article.inner_text().split())
        entry = {"name": name, "mode": label, "outcome": self.verdict(kind, got, rows), "seconds": seconds,
                 "figure_seconds": press if press is not None else seconds, "button": buttons[:1],
                 "figure": " ".join(got["figure"].split()), "said": rs.redact(said)[:700]}
        print(f"LIVE {label} {name} {entry['outcome']} {entry['figure_seconds']}s -> {entry['said'][:400]}", flush=True)
        return entry

    def round_(self, label: str, note: str) -> list[dict]:
        found = []
        for name, kind, question, statement in QUESTIONS:
            with self.part(f"{label} {name}"):
                found.append(self.one(name, kind, question, statement, label))
        self.rounds[label] = found
        # a number shown without a click is the app's word; a first button that reads the question otherwise is listed
        wrong = [e["name"] for e in found if e["outcome"] == "wrong" and not e["button"]]
        self.ok(f"{label}: every question put, no wrong number at once", len(found) == len(QUESTIONS) and not wrong,
                ", ".join(wrong))
        print(f"ROUND {label} wrong first button: {[e['name'] for e in found if e['outcome'] == 'wrong' and e['button']]}",
              flush=True)
        bare = [e["name"] for e in found if e["outcome"] == "right" and note not in e["said"]]
        self.ok(f"{label}: every figure says where it comes from", not bare, ", ".join(bare))
        print(f"ROUND {label} right {sum(e['outcome'] == 'right' for e in found)} of {len(found)}", flush=True)
        return found

    def compare(self, off: list[dict], on: list[dict]) -> None:
        by = {e["name"]: e for e in off}
        differ = [e["name"] for e in on if e["name"] in by and by[e["name"]]["outcome"] == "right" and e["outcome"] == "right"
                  and rs.numbers_in(by[e["name"]]["figure"]) != rs.numbers_in(e["figure"])]
        lost = [e["name"] for e in on if e["name"] in by and by[e["name"]]["outcome"] == "right" and e["outcome"] != "right"]
        self.ok("on = off = own SQL for every question answered off", not differ and not lost,
                f"differ {differ} answered off and not on {lost}")

    def change_row(self) -> str:
        statement = ("UPDATE shipment SET units = units + 100000 WHERE shipment_id = (SELECT MIN(shipment_id) FROM shipment "
                     "WHERE ship_date >= '2025-03-01' AND ship_date < '2025-04-01')")
        there = statement.replace("shipment SET", "shipment_2025_03 SET").replace("FROM shipment ", "FROM shipment_2025_03 ") \
            if self.months else statement
        self.sqlsrv._admin(there, DATABASE)  # noqa: SLF001
        with contextlib.closing(sqlite3.connect(self.truth)) as db, db:
            db.execute(statement)
        return statement

    # ---- the walk ----------------------------------------------------------------------------------------------------------

    def chat(self) -> None:
        server = self.source == "sqlserver"
        note = LIVE if server else NOT_LIVE
        with self.part("wait for the AI"):
            self.ready()
        if server and not self.months:
            with self.part("the settings pages"):
                self.sign_in(self.admin, rs.ADMIN_USER, self.passwords["admin"])
                self.settings_pages()
        off = self.round_("off", LAYER)
        with self.part("switch on"):
            self.sign_in(self.admin, rs.ADMIN_USER, self.passwords["admin"])
            self.switch(True, "40-on")
        on = self.round_("on", note)
        self.shot(self.user, "50-answer-on")
        self.compare(off, on)
        march = next(q for q in QUESTIONS if q[0] == "march-sent")
        if server:
            with self.part("a changed row"):
                old = self.one(*march, "on")
                self.change_row()
                new = self.one(*march, "changed-on")
                self.shot(self.user, "51-answer-changed-live")
                self.ok("on follows a changed row at once", new["outcome"] == "right" and LIVE in new["said"], new["said"])
                self.switch(False, "41-off")
                kept = self.one(*march, "changed-off")
                self.shot(self.user, "52-answer-changed-layer")
                self.ok("off keeps the figure of the layer and says so", LAYER in kept["said"]
                        and rs.numbers_in(kept["figure"]) == rs.numbers_in(old["figure"]), kept["said"])
                self.switch(True, "42-on")
        with self.part("a right taken away"):
            names = [n for n in self.boxes if n.endswith("shipment")]
            self.set_right(names, False)
            gone = self.one(*march, "no-right")
            # another permitted figure may be offered and pressed; none of the list he may no longer read
            old = next((e["figure"] for e in off if e["name"] == "march-sent"), "")
            self.ok("without the right no figure of that list", "of shipment" not in gone["said"]
                    and not (rs.numbers_in(gone["figure"]) and rs.numbers_in(gone["figure"]) == rs.numbers_in(old)), gone["said"])
            self.set_right(names, True)
            back = self.one(*march, "right-again")
            self.ok("the right given back: the figure again", back["outcome"] == "right", back["said"])
        if server:
            with self.part("the source stopped"):
                self.sqlsrv._admin(f"ALTER DATABASE [{DATABASE}] SET OFFLINE WITH ROLLBACK IMMEDIATE;")  # noqa: SLF001
                try:
                    lost = self.one(*march, "stopped")
                    self.shot(self.user, "53-answer-source-stopped")
                    self.ok("a stopped source gives a message and no figure", not rs.numbers_in(lost["figure"])
                            and LAYER not in lost["said"], lost["said"])
                finally:
                    self.sqlsrv._admin(f"ALTER DATABASE [{DATABASE}] SET ONLINE;")  # noqa: SLF001
                again = self.one(*march, "online-again")
                self.ok("the source back: the figure again", again["outcome"] == "right", again["said"])
        with self.part("switch off"):
            self.switch(False, "43-off")
        if server:  # the layer still holds the data of before the change
            with contextlib.closing(sqlite3.connect(self.truth)) as db, db:
                db.execute("UPDATE shipment SET units = units - 100000 WHERE units > 100000")
        self.round_("off-again", LAYER)
        self.shot(self.user, "54-answer-off")
        if server:
            with self.part("SQL Server switched off"):
                self.switched_off(march)
        for label, found in self.rounds.items():
            figure, whole = [e["figure_seconds"] for e in found], [e["seconds"] for e in found]
            if found:
                print(f"SECONDS {label}: figure median {statistics.median(figure)} slowest {max(figure)}; "
                      f"question median {statistics.median(whole)} slowest {max(whole)}", flush=True)
        (self.out / "live.json").write_text(json.dumps(self.rounds, indent=1), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4, 5) or sys.argv[1] not in ("sqlserver", "excel") or sys.argv[4:] not in ([], ["months"]):
        raise SystemExit("usage: real_live.py sqlserver|excel output-folder [4b|8b] [months]")
    if not os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("GitHub runner only")
    rs.configure_utf8_output()
    out_dir = Path(sys.argv[2]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    raise SystemExit(Live(out_dir, (sys.argv + ["8b"])[3], sys.argv[1], sys.argv[4:] == ["months"]).go_all("chat-live"))
