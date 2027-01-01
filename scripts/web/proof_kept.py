"""Kept rows and the Build button, in the STARTED app, by its own pages: 100 rows vanish at the source, the administrator
keeps them, Build twice, a Build stopped in between, an update, and at last a Build that drops them after the own
confirmed choice. After every step the published figures (the app's answer data) equal a calculation made from the source.

    python scripts/web/proof_kept.py sqlite|sqlserver|csv OUTPUT-FOLDER     the proof (starts the app itself)
    python scripts/web/proof_kept.py serve sqlite|sqlserver|csv FLAG-FILE    the app with a scripted model

The tables of the databases have their own key as their only record number."""
from __future__ import annotations

import contextlib
import csv
import datetime as dt
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "web")]

import real_start as rs  # noqa: E402
import walk_build as wb  # noqa: E402
import walk_update as wu  # noqa: E402

MONTHS, EACH, DATABASE = 12, 200, "shopproof"


def serve(kind: str, flag: str) -> int:
    from autorag import app_main
    from autorag.engine import refresh_wire
    from autorag.engine.config import _PROOF_OVERRIDE_ALLOWLIST, ConfigService
    from autorag.tests.test_build_layer import Scripted

    read, factory, made = ConfigService.engine_setting, app_main.web_server_factory, ConfigService.__init__
    keep, build = refresh_wire.keep_published_rows, ConfigService._validate_and_build  # noqa: SLF001

    def engine_setting(self, section, key):
        return True if (section, key) == ("build_route", "new_build") else read(self, section, key)

    def proof_init(self, *args, **kwargs):  # SQL Server is switched on for proofs only
        kwargs.setdefault("proof_override_path", ROOT / "autorag" / "proofs" / "live_sql_proof_overrides.yaml")
        made(self, *args, **kwargs)

    def held(*args, **kwargs):  # while the flag file is there a Build waits here, the kept rows already written
        kept = keep(*args, **kwargs)
        while Path(flag).exists():
            time.sleep(0.5)
        return kept

    def scripted_server(parts):
        server = factory(parts)
        model = Scripted()
        server._source_controller.model_service = model  # noqa: SLF001 - only the Build asks it
        parts.update_service.layer.adapter = model.answering_adapter
        return server

    def proof_build(self, merged, unlocked_proof_keys=frozenset()):  # saving the connection keeps the switch too
        return build(self, merged, unlocked_proof_keys=_PROOF_OVERRIDE_ALLOWLIST)

    ConfigService.engine_setting = engine_setting
    if kind == "sqlserver":
        ConfigService.__init__ = proof_init
        ConfigService._validate_and_build = proof_build  # noqa: SLF001
    refresh_wire.keep_published_rows = held
    app_main.web_server_factory = scripted_server
    return app_main.main([])


# ---- the three sources: what they hold, what vanishes, what is added, and the own calculation --------------------------------

def shop_row(month: int, i: int) -> tuple[int, str, int]:
    return month * 100_000 + i, f"2024-{month:02d}-{i % 27 + 1:02d}", i % 90


class Sqlite:
    prefix, whole = "", "amount"

    def __init__(self, folder: Path) -> None:
        folder.mkdir(parents=True)
        self.path = folder / "shop.sqlite"
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:
            for month in range(1, MONTHS + 1):
                db.execute(f"CREATE TABLE sale_2024_{month:02d} (line_id INTEGER PRIMARY KEY, sale_date TEXT, amount INTEGER)")
                db.executemany(f"INSERT INTO sale_2024_{month:02d} VALUES(?,?,?)",
                               (shop_row(month, i) for i in range(1, EACH + 1)))

    def connect(self, pages, url: str) -> None:
        wb.connect(pages, url, "shop", self.path)

    def run(self, sql: str) -> list:
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:
            return db.execute(sql).fetchall()

    def totals(self, table: str = "", where: str = "") -> tuple[int, float]:
        tables = [table] if table else [f"sale_2024_{m:02d}" for m in range(1, MONTHS + 1)]
        parts = " UNION ALL ".join(f"SELECT {self.whole} AS amount FROM {self.prefix}{name} {where}" for name in tables)
        count, total = self.run(f"SELECT COUNT(*),COALESCE(SUM(amount),0) FROM ({parts}) a")[0]
        return int(count), float(total)

    def vanish(self) -> tuple[int, float]:
        where = "WHERE line_id BETWEEN 500001 AND 500100"
        gone = self.totals("sale_2024_05", where)
        self.run(f"DELETE FROM {self.prefix}sale_2024_05 {where}")
        return gone

    def add(self, number: int) -> None:
        self.run(f"INSERT INTO {self.prefix}sale_2024_12 VALUES " + ",".join(
            str(shop_row(12, number * 1000 + i)) for i in range(1, 11)))


class SqlServer(Sqlite):
    prefix, whole = "dbo.", "CAST(amount AS BIGINT)"

    def __init__(self, folder: Path) -> None:
        from scripts.coredata import sqlserver_check as server

        self.server = server
        server.drop(DATABASE)
        server.sqlsrv._admin(f"CREATE DATABASE [{DATABASE}];")  # noqa: SLF001
        server.sqlsrv._admin(f"ALTER DATABASE [{DATABASE}] SET ALLOW_SNAPSHOT_ISOLATION ON;")  # noqa: SLF001
        for month in range(1, MONTHS + 1):
            server.sqlsrv._admin(  # noqa: SLF001
                f"CREATE TABLE dbo.sale_2024_{month:02d} (line_id INT PRIMARY KEY, sale_date DATE, amount INT);\n"
                f"INSERT INTO dbo.sale_2024_{month:02d} VALUES "
                + ",".join(str(shop_row(month, i)) for i in range(1, EACH + 1)) + ";", DATABASE)
        server.give_read(DATABASE)
        rs.SECRETS.append(server.sqlsrv.PASSWORDS[server.sqlsrv.READER])

    def connect(self, pages, url: str) -> None:
        sqlsrv, page = self.server.sqlsrv, pages.page
        page.goto(url + "/admin/sources")
        pages.press(page.locator("a[href*='kind=database']").first)
        pages.press(page.locator("a[href*='kind=sql_server']").first)
        page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        for name, value in (("name", "shop"), ("server", sqlsrv.HOST), ("port", str(sqlsrv.PORT)), ("database", DATABASE),
                            ("username", sqlsrv.READER), ("tls_cafile", sqlsrv.CA), ("expected_hostname", "localhost"),
                            ("password", sqlsrv.PASSWORDS[sqlsrv.READER])):
            page.fill(f"#sql-{name}", value)
        pages.press(page.locator("#sql-source-form button[type=submit]"))
        page.goto(url + "/admin/sources?connection=shop&edit_tables=1")
        pages.press(page.get_by_role("button", name=rs.text("UI-SOURCE-SAVE-TABLES"), exact=True))

    def run(self, sql: str) -> list:
        out = self.server.sqlcmd(["-d", DATABASE, "-h", "-1", "-W", "-s", "|", "-Q", "SET NOCOUNT ON; " + sql])
        return [tuple(line.split("|")) for line in out.splitlines() if line.strip()]


class Csv:
    def __init__(self, folder: Path) -> None:
        folder.mkdir(parents=True)
        self.path = folder / "sales.csv"
        start = dt.date(2024, 1, 1)
        self.rows = [(i + 1, ("north", "south", "east")[i % 3], (start + dt.timedelta(i % 60)).isoformat(), 1000 + i)
                     for i in range(400)]
        self.write()

    def write(self) -> None:
        with self.path.open("w", encoding="utf-8-sig", newline="") as handle:
            out = csv.writer(handle)
            out.writerow(("order_id", "region", "order_date", "amount"))
            out.writerows(self.rows)
        time.sleep(1.1)  # a new modification time

    def connect(self, pages, url: str) -> None:
        page = pages.page
        page.goto(url + "/admin/sources?kind=excel")
        page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        page.fill("#excel-workbook-path", f'"{self.path}"')
        pages.press(page.locator("form[action='/admin/sources/excel/path-preview'] button"))
        pages.press(page.locator("form[action='/admin/sources/excel/confirm'] button"))
        page.goto(url + "/admin/sources?select=all")
        pages.press(page.locator("form[action='/admin/sources/choice'] button"))

    def totals(self) -> tuple[int, float]:
        with self.path.open(encoding="utf-8-sig", newline="") as handle:
            found = [float(row["amount"]) for row in csv.DictReader(handle)]
        return len(found), float(sum(found))

    def vanish(self) -> tuple[int, float]:
        gone = self.rows[2::4]
        self.rows = [row for place, row in enumerate(self.rows) if place % 4 != 2]
        self.write()
        return len(gone), float(sum(row[3] for row in gone))

    def add(self, number: int) -> None:
        self.rows += [(number * 10_000 + i, "north", "2024-12-15", number * 10_000 + i) for i in range(10)]
        self.write()


KINDS = {"sqlite": Sqlite, "sqlserver": SqlServer, "csv": Csv}


# ---- what the app holds -----------------------------------------------------------------------------------------------------

def published() -> tuple[int, float]:
    """Rows and total of `amount` in the answer data of the generation the app answers from."""
    from autorag.engine import topic_answers
    from autorag.engine.config import ConfigService
    from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings

    store = KnowledgeStore(replace(StoreSettings.from_config(ConfigService()),
                                   store_folder=str(rs.app_folder("knowledge.store_folder"))))
    path = store.gen_dir(store.active_generation()) / topic_answers.FILE_NAME
    with contextlib.closing(sqlite3.connect(path)) as db:
        found = [name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
                 if "amount" in [c[1] for c in db.execute(f'PRAGMA table_info("{name}")')]]
        if not found:
            raise RuntimeError("no published table with an amount")
        counted = [db.execute(f'SELECT COUNT(*),COALESCE(SUM(amount),0) FROM "{name}"').fetchone() for name in found]
    print(f"published tables: {dict(zip(found, counted))}", flush=True)
    count, total = max(counted)
    return int(count), round(float(total), 2)


class Walk:
    def __init__(self, pages: wb.Pages, url: str, source) -> None:
        self.pages, self.page, self.url, self.source = pages, pages.page, url, source
        self.kept = (0, 0.0)

    def words(self) -> str:
        return " ".join(self.page.locator("main").inner_text().split())

    def check(self, what: str) -> None:
        count, total = self.source.totals()
        wanted = (count + self.kept[0], round(total + self.kept[1], 2))
        got = published()
        print(f"CHECK {what}: published {got} independent {wanted} {'OK' if got == wanted else 'WRONG'}", flush=True)
        if got != wanted:
            self.pages.finding(what, f"published {got}, the source and the kept rows give {wanted}")

    def answer_build(self) -> None:
        """The question pages until there is nothing left to press: answers, prepare the figures, publish."""
        page, pages, done = self.page, self.pages, False
        for _ in range(80):
            page.goto(self.url + wb.PATH)
            if page.locator("input[name=question_id]").count():
                if page.locator("input[name^='include:']").count():
                    pages.press(page.get_by_role("button", name=rs.text("BUILD-REVIEW-BATCH-CONFIRM"), exact=True))
                    continue
                buttons = page.locator("button[name=choice]")
                values = [buttons.nth(i).get_attribute("value") for i in range(buttons.count())]
                choice = "complete" if "complete" in values else values[0]
                asked = self.words()
                if "tell that two lines are about the same event" in asked:  # true only of a table's own key
                    choice = "yes" if 'Can "line_id"' in asked or 'Can "order_id"' in asked else "no"
                print(f"ASKED {asked[:220]} -> {choice} of {values}", flush=True)
                pages.press(page.locator(f"button[name=choice][value='{choice}']").first)
                if page.locator("input[name=confirmed]").count():
                    pages.press(page.get_by_role("button", name=rs.text("BUILD-REVIEW-CONFIRM"), exact=True))
                continue
            finish = page.get_by_role("button", name=rs.text("BUILD-REVIEW-FINISH"), exact=True)
            publish = page.get_by_role("button", name=rs.text("BUILD-REVIEW-PUBLISH"), exact=True)
            if finish.count():
                pages.press(finish)
                publish = page.get_by_role("button", name=rs.text("BUILD-REVIEW-PUBLISH"), exact=True)
            if publish.count():
                pages.press(publish)
                done = rs.text("BUILD-REVIEW-PUBLISHED") in self.words()
            break
        if not done:
            raise RuntimeError("not published: " + self.words()[:600])

    def wait_build(self, wanted: tuple[str, ...]) -> str:
        began = time.monotonic()
        while time.monotonic() - began < 900:
            state = str(rs.build_state().get("state"))
            if state in wanted:
                return state
            if state == "failed":
                break
            time.sleep(1)
        self.page.goto(self.url + "/admin/data")
        raise RuntimeError(f"Build {rs.build_state().get('state')} {rs.build_state().get('reason')}: " + self.words()[:600])

    def press_build(self, name: str, drop: bool = False) -> None:
        page, pages = self.page, self.pages
        page.goto(self.url + "/admin/data")
        words = self.words()
        box = page.locator("input[name=drop_history]")
        if self.kept[0]:
            if rs.text("UI-SOURCE-BUILD-KEPT-ROWS").format(count=self.kept[0]) not in words:
                pages.finding(name, f"the page does not say that {self.kept[0]} kept rows are in the Build")
            if not box.count() or box.is_checked():
                pages.finding(name, "the choice to drop the kept rows is not there, or it is ticked by itself")
        elif box.count():
            pages.finding(name, "a choice to drop kept rows although none are kept")
        if drop:
            box.check()
        pages.look(name, own=False)
        before = rs.build_state().get("started_at")
        pages.press(page.locator("form[action='/admin/sources/build'] button"))
        began = time.monotonic()
        while rs.build_state().get("started_at") == before:
            if time.monotonic() - began > 60:
                raise RuntimeError("the Build did not start: " + self.words()[:600])
            time.sleep(0.2)

    def build(self, name: str, drop: bool = False) -> None:
        self.press_build(name, drop)
        self.wait_build(("ready",))
        self.answer_build()

    def update_to_published(self, name: str) -> None:
        words = ""
        for turn in range(3):
            words = wu.run_now(self.pages, self.url, f"{name}-{turn}")
            if not self.page.locator("main a[href='/admin/build-review']").count():
                break
            self.answer_build()
        if not any(rs.text(key) in words for key in ("UI-UPDATE-DONE-PUBLISHED", "UI-UPDATE-DONE-UNCHANGED")):
            self.pages.finding(name, "the update did not publish: " + words[:400])

    def red(self, name: str) -> None:
        red = self.pages.red()
        if len(red) != 1:
            self.pages.finding(name, f"{len(red)} red buttons: {red}")


def scenario(walk: Walk, flag: Path, data_root: Path) -> None:
    from autorag.engine.refresh_wire import kept_count

    pages, page, url, source = walk.pages, walk.page, walk.url, walk.source
    walk.check("first Publish")

    gone = source.vanish()
    print(f"VANISHED {gone[0]} rows at the source", flush=True)
    words = wu.run_now(pages, url, "asked")
    for key in ("UI-ADMIN-UPDATE-WAITING-ANSWER", "UI-UPDATE-ANSWER-DELETED", "UI-UPDATE-ANSWER-KEPT"):
        wu.expect(pages, "asked", words, key)
    if not page.locator("td a[href='#update-question']").count():
        pages.finding("asked", "the run in the history does not lead to the question")
    if page.locator("td", has_text=rs.text("UI-ADMIN-UPDATE-OK")).count():
        pages.finding("asked", "a run of the history says Completed")
    walk.red("asked")
    walk.kept = gone
    walk.check("question open: the old answers")

    page.select_option("select[name=choice]", "kept")
    pages.press(page.locator("form[action='/admin/update/missing'] button"))
    running = rs.text("UI-ADMIN-UPDATE-RUNNING").split("{")[0]
    for _ in range(200):
        time.sleep(3)
        page.goto(url + "/admin/update")
        if running not in walk.words():
            break
    if page.locator("main a[href='/admin/build-review']").count():
        walk.answer_build()
        walk.update_to_published("kept")
    words = wu.said(pages, "answered-kept")
    pages.look("answered-kept", own=False)
    wu.expect(pages, "answered-kept", words, "UI-ADMIN-UPDATE-ASKED")
    walk.check("kept")

    source.add(1)
    walk.build("build-1")
    walk.check("Build 1")
    walk.build("build-2")
    walk.check("Build 2")

    source.add(2)
    flag.write_text("hold", encoding="utf-8")
    before = published()
    walk.press_build("build-to-stop")
    time.sleep(15)  # the Build reads the source and waits at the flag
    page.goto(url + "/admin/data")
    pages.press(page.locator("form[action='/admin/sources/stop'] button"))
    flag.unlink()
    state = walk.wait_build(("stopped", "ready"))
    print(f"STOPPED Build ends {state}", flush=True)
    if state != "stopped" or published() != before:
        pages.finding("stop", f"the stopped Build ends {state}; published {published()} before {before}")
    walk.update_to_published("after-stop")
    walk.check("update after the stopped Build")

    walk.build("build-drop", drop=True)
    walk.kept = (0, 0.0)
    walk.check("Build with the confirmed drop")
    if kept_count(data_root):
        pages.finding("drop", f"{kept_count(data_root)} rows are still marked as kept")

    # the rule per table, on the update page
    page.goto(url + "/admin/update")
    rule = page.locator("select[name^='mode:']").first
    if not rule.count():
        pages.finding("rules", "no rule per table on the update page")
        return
    table = rule.get_attribute("name").split(":", 1)[1]
    rule.select_option("retain_history")
    page.locator(f"input[name='days:{table}']").fill("90")
    pages.press(page.locator("form[action='/admin/update/missing-rows'] button"))
    page.goto(url + "/admin/update")
    if page.locator(f"select[name='mode:{table}']").input_value() != "retain_history" \
            or page.locator(f"input[name='days:{table}']").input_value() != "90":
        pages.finding("rules", "the saved rule of the table is not shown")
    walk.red("rules")
    words = wu.said(pages, "rules")
    pages.look("rules", own=False)
    wu.expect(pages, "rules", words, "UI-ADMIN-UPDATE-MISSING-HEADING")


def main(kind: str, out_arg: str) -> int:
    from playwright.sync_api import sync_playwright

    from autorag import app_main
    from autorag.engine.config import ConfigService

    out = Path(out_arg).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="proof_kept_", dir=os.environ.get("RUNNER_TEMP") or None))
    password = "Aa1-" + secrets.token_urlsafe(18)
    rs.SECRETS.append(password)
    app = pages = None
    try:
        source = KINDS[kind](work / "user_data")
        rs.make_pack(work / "packs" / rs.PACK_ID)
        cfg = rs.write_settings(rs.pack_settings(work / "packs"))
        svc = ConfigService()
        root = app_main.app_root(svc)
        token_file = root / str(svc.engine_setting("app_main", "first_admin_token_file"))
        url = f"http://127.0.0.1:{int(cfg.get('network.engine_port'))}"
        flag = work / "hold.flag"
        app = rs.App(work / "server.log", url, command=(str(Path(__file__).resolve()), "serve", kind, str(flag)))
        app.start(limit=600)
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
            source.connect(pages, url)
            walk = Walk(pages, url, source)
            page.goto(url + "/admin/data")
            consent = page.locator("form[action='/admin/sources/storage-consent'] button")
            if consent.count():
                pages.press(consent)
            build = page.locator("form[action='/admin/sources/build'] button")
            if build.count():
                pages.press(build)
            walk.wait_build(("ready",))
            walk.answer_build()
            scenario(walk, flag, next(root.rglob("build_journal.sqlite")).parent)
            browser.close()
        print(f"FINDINGS {len(pages.findings)}", flush=True)
        for line in pages.findings:
            print(line, flush=True)
        (out / "findings.txt").write_text("\n".join(pages.findings) + "\n", encoding="utf-8")
        return 1 if pages.findings else 0
    except Exception as exc:  # noqa: BLE001
        print(f"PROOF RED {type(exc).__name__}: {rs.redact(str(exc))}", flush=True)
        if pages is not None:
            for line in pages.findings:
                print(line, flush=True)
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
    if len(sys.argv) == 4 and sys.argv[1] == "serve":
        raise SystemExit(serve(sys.argv[2], sys.argv[3]))
    if len(sys.argv) != 3 or sys.argv[1] not in KINDS:
        raise SystemExit("usage: proof_kept.py sqlite|sqlserver|csv output-folder")
    raise SystemExit(main(sys.argv[1], sys.argv[2]))
