"""A true test of the STARTED app, the present way (GitHub Windows runner; never shipped).

The app is started and closed by the START file an administrator uses (scripts/web/start_auto_rag.cmd, a copy of it; only
its Python path and program folder are filled in). The administrator then sets the first password, goes through the six
steps with the new Build and its question pages, publishes, a normal user signs in and asks. Every expected number is
handwritten SQL run here, apart from the app. No test doubles, no scripted model: a real pinned model on 127.0.0.1
(with the smallest one the new Build reads too little to ask anything; the job "small" keeps that in sight).

    python scripts/web/real_flow.py chat|months|life OUTPUT-FOLDER [small|4b|8b]   (exit 0 = every check of that part is right)

chat: the whole way, the questions of the invented topic, a right taken away, the AI model's own page and faults.
months: the same way on a database that holds the shipments as one table per month, 12 questions.
life: first Build killed, second Build (question during it, stopped, app closed, app killed), "Update now", the daily
      time, a lost and a returned database file, a killed update, the app's own users file, the connection removed.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "web")]

import real_start as rs  # noqa: E402
import walk_build as wb  # noqa: E402
from walk2 import stage_walk_model  # noqa: E402

DATA, BASES = Path(str(ROOT) + "-data"), Path(str(ROOT) + "-databases")  # where the START file looks
REVIEW = "/admin/build-review"
MAILS = "invented-mail-"  # how every value of the personal column begins
SHORT, SLOW = 15_000, 600_000  # ms: a page or a button; the work of a model or a Build
MARCH = "ship_date >= '2025-03-01' AND ship_date < '2025-04-01'"
LATEST = "ship_date = (SELECT MAX(ship_date) FROM shipment)"
# the invented topic: question, own SQL (one number, or label -> number)
ASKED = (
    ("month", "What is total units in March 2025?", f"SELECT SUM(units) FROM shipment WHERE {MARCH}"),
    ("by-zone", "What is total units by zone in March 2025?",
     f"SELECT d.zone_label, SUM(s.units) FROM shipment s JOIN depot d ON d.depot_id = s.depot_id WHERE {MARCH} GROUP BY d.zone_label"),
    ("average", "What is the average charge amount in March 2025?", f"SELECT AVG(charge_amount) FROM shipment WHERE {MARCH}"),
    ("latest-day", "What is total units on the latest day?", f"SELECT SUM(units) FROM shipment WHERE {LATEST}"),
    ("one-zone", "What is total units for North in March 2025?",
     f"SELECT SUM(s.units) FROM shipment s JOIN depot d ON d.depot_id = s.depot_id WHERE d.zone_label = 'North' AND {MARCH}"),
    ("returned", "What is total returned units in March 2025?",
     "SELECT SUM(returned_units) FROM return_note WHERE return_date >= '2025-03-01' AND return_date < '2025-04-01'"),
    ("latest-stock", "What is the latest total stock units?",
     "SELECT SUM(stock_units) FROM stock_level WHERE level_date = (SELECT MAX(level_date) FROM stock_level)"),
    ("year", "What is total units in 2025?",
     "SELECT SUM(units) FROM shipment WHERE ship_date >= '2025-01-01' AND ship_date < '2026-01-01'"),
    ("charge-january", "What is total charge amount in January 2026?",
     "SELECT SUM(charge_amount) FROM shipment WHERE ship_date >= '2026-01-01' AND ship_date < '2026-02-01'"),
    ("one-day", "What is total units on 15 March 2025?", "SELECT SUM(units) FROM shipment WHERE ship_date = '2025-03-15'"),
    ("count", "How many shipments were there in March 2025?", f"SELECT COUNT(*) FROM shipment WHERE {MARCH}"),
    ("returned-by-zone", "What is total returned units by zone in 2025?",
     "SELECT d.zone_label, SUM(r.returned_units) FROM return_note r JOIN depot d ON d.depot_id = r.depot_id "
     "WHERE r.return_date >= '2025-01-01' AND r.return_date < '2026-01-01' GROUP BY d.zone_label"),
)
STAFF = ("What is total staff cost in March 2025?",
         "SELECT SUM(cost_amount) FROM staff_cost WHERE cost_date >= '2025-03-01' AND cost_date < '2025-04-01'")
MONTHLY = ("month", "by-zone", "average", "latest-day", "one-zone", "year", "charge-january", "one-day", "count")
ASKED_MONTHS = tuple(a for a in ASKED if a[0] in MONTHLY) + (
    ("february", "What is total units in February 2025?",
     "SELECT SUM(units) FROM shipment WHERE ship_date >= '2025-02-01' AND ship_date < '2025-03-01'"),
    ("charge-march", "What is total charge amount in March 2025?", f"SELECT SUM(charge_amount) FROM shipment WHERE {MARCH}"),
    ("zone-year", "What is total units by zone in 2025?",
     "SELECT d.zone_label, SUM(s.units) FROM shipment s JOIN depot d ON d.depot_id = s.depot_id "
     "WHERE s.ship_date >= '2025-01-01' AND s.ship_date < '2026-01-01' GROUP BY d.zone_label"),
)
HOW = {"month": ("unit", "2025"), "returned": ("return", "2025"), "latest-stock": ("stock", "2026")}


def numbers(text: str) -> list[str]:
    """Figures of an answer: not years, not the days of a date."""
    found = re.findall(r"(?<![\w:.,-])\d[\d,]*(?:\.\d+)?(?![\w:-])", re.sub(
        r"\b\d{1,2} (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w* \d{4}\b|\b(?:19|20)\d\d\b", " ", text))
    return [n.rstrip(",") for n in found if Decimal(n.rstrip(",").replace(",", "")) >= 100]


class Flow:
    most_questions = 80

    def __init__(self, out: Path, size: str, months: bool = False) -> None:
        self.out, self.run, self.size, self.published = out, rs.Run(out), size, False
        self.months, self.granted, self.tables = months, list(rs.GRANTED), 6
        self.work = Path(tempfile.mkdtemp(prefix="realflow_", dir=os.environ.get("RUNNER_TEMP") or None))
        self.database = BASES / "depot.sqlite"
        self.passwords = {k: "Aa1-" + secrets.token_urlsafe(18) for k in ("admin", "first", "chosen")}
        rs.SECRETS.extend(self.passwords.values())
        self.url = self.token_file = self.admin = self.user = self.browser = None
        self.boxes: list[str] = []
        self.began = time.monotonic()

    # ---- results -------------------------------------------------------------------------------------------------------
    def ok(self, name: str, ok: bool, detail: str = "") -> bool:
        return self.run.step(name, ok, " ".join(str(detail).split())[:500])

    @contextlib.contextmanager
    def part(self, name: str):
        """The first fault ends this part; the next parts go on."""
        print(f"PART {name} at {time.monotonic() - self.began:.0f} s", flush=True)
        try:
            yield
        except Exception as exc:  # noqa: BLE001 - every fault is listed
            slug = re.sub(r"\W+", "-", name)
            for label, page in (("admin", self.admin), ("user", self.user)):
                if page is not None:
                    with contextlib.suppress(Exception):
                        page.screenshot(path=str(self.out / f"error-{slug}-{label}.png"), full_page=True)
                        print(f"FAILED PAGE {name} ({label}) {page.url}: " +
                              rs.redact(" ".join(page.locator("body").inner_text(timeout=3000).split()))[:900], flush=True)
            self.run.crashed(name, exc)

    def sql(self, statement: str) -> list[tuple]:
        with contextlib.closing(sqlite3.connect(self.truth)) as db:
            return db.execute(statement).fetchall()

    def change(self, *statements: str) -> None:
        with contextlib.closing(sqlite3.connect(self.database)) as db, db:
            for one in statements:
                db.execute(one)

    # ---- the installation and the START file -----------------------------------------------------------------------------
    def install(self) -> None:
        for folder in (DATA, BASES):
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir(parents=True)
        rs.make_database(self.database)
        self.change("ALTER TABLE depot ADD COLUMN contact_email TEXT",
                    f"UPDATE depot SET contact_email = '{MAILS}' || depot_id || '@example.invalid'")
        self.truth = self.database
        if self.months:  # the own SQL reads the untouched copy, the app reads one table per month
            self.truth = self.work / "truth.sqlite"
            shutil.copyfile(self.database, self.truth)
            self.split_by_month()
        rs.make_pack(BASES / "packs" / rs.PACK_ID)
        rs.make_pack(BASES / "packs" / "shop_pack")  # the START file names this one while nothing is connected
        manifest = BASES / "packs" / "shop_pack" / "manifest.yaml"
        manifest.write_text(yaml.safe_dump({**yaml.safe_load(manifest.read_text(encoding="utf-8")), "id": "shop_pack"}),
                            encoding="utf-8")
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"))
        os.environ.update(LOCALAPPDATA=str(DATA), AUTORAG_QUIET="1")
        lines = (ROOT / "scripts" / "web" / "start_auto_rag.cmd").read_text(encoding="utf-8").splitlines()
        lines[0] = re.sub(r'"[^"]*python\.exe"', lambda _: f'"{sys.executable}"', lines[0])
        lines = [f'APP = r"{ROOT}"' if line.startswith("APP = ") else line for line in lines]
        (self.work / "start.cmd").write_text("\r\n".join(lines) + "\r\n", encoding="utf-8", newline="")

        from autorag import app_main
        from autorag.engine.config import ConfigService

        svc = ConfigService()
        root = app_main.app_root(svc)
        self.token_file = root / str(svc.engine_setting("app_main", "first_admin_token_file"))
        self.models = root / str(svc.engine_setting("app_model", "model_folder"))
        self.url = f"http://127.0.0.1:{int(svc.load().get('network.engine_port'))}"
        os.environ["WALK2_MODEL"] = self.size  # a pinned, hash-checked model of scripts/bench/settings.yaml
        self.model = stage_walk_model(self.work, self.models)

    def split_by_month(self) -> None:
        found = [m for m, in self.sql("SELECT DISTINCT substr(ship_date, 1, 7) FROM shipment ORDER BY 1")]
        names = []
        for month in found:
            name = "shipment_" + month.replace("-", "_")
            names.append(name)
            self.change(f"CREATE TABLE {name} (shipment_id INTEGER PRIMARY KEY, ship_date DATE, depot_id INTEGER, "
                        f"item_id INTEGER, units INTEGER, charge_amount INTEGER)",
                        f"INSERT INTO {name} SELECT * FROM shipment WHERE substr(ship_date, 1, 7) = '{month}'")
        self.change("DROP TABLE shipment")
        self.tables += len(names) - 1

    def start_file(self, *words: str, limit: float = 300.0) -> int:
        said = self.work / "start-file.txt"
        with said.open("ab") as handle:
            done = subprocess.run(["cmd", "/c", str(self.work / "start.cmd"), *words], stdin=subprocess.DEVNULL,
                                  stdout=handle, stderr=subprocess.STDOUT, timeout=limit, cwd=self.work)
        print("START FILE " + " ".join(words) + ": " + rs.redact(said.read_text(encoding="utf-8", errors="replace")[-300:]),
              flush=True)
        return done.returncode

    def start(self) -> None:
        began = time.monotonic()
        code = self.start_file()
        if code:
            raise RuntimeError(f"the START file ended with code {code}")
        self.run.timing.setdefault("start_seconds", round(time.monotonic() - began, 1))

    def stop(self) -> float:
        began = time.monotonic()
        self.start_file("stop", limit=90)
        return round(time.monotonic() - began, 2)

    def kill(self) -> None:
        """Power cut or task manager: the app process ends in the middle of its work."""
        import psutil

        process = psutil.Process(json.loads((DATA / "process.json").read_text(encoding="utf-8"))["pid"])
        process.kill()
        process.wait(20)

    # ---- the browser ---------------------------------------------------------------------------------------------------
    def new_page(self):
        context = self.browser.new_context(viewport={"width": 1100, "height": 800})
        context.set_default_timeout(SHORT)
        page = context.new_page()

        def seen(request) -> None:
            parts = urlsplit(request.url)
            if parts.scheme in ("http", "https", "ws", "wss") and parts.hostname != "127.0.0.1":
                self.run.external.append(request.url)

        page.on("request", seen)
        return page

    def press(self, page, target, limit: int = SHORT) -> None:
        locator = page.locator(target).first if isinstance(target, str) else target
        with page.expect_navigation(timeout=limit):
            locator.click(timeout=limit)
        page.wait_for_load_state("load")

    def button(self, page, key: str):
        return page.get_by_role("button", name=rs.text(key), exact=True)

    def go(self, page, path: str) -> str:
        for attempt in range(8):
            try:
                page.goto(self.url + path)
                break
            except Exception as exc:  # noqa: BLE001 - a running Build's page loads itself again at the same moment
                if "interrupted by another navigation" not in str(exc) or attempt == 7:
                    raise
                page.wait_for_timeout(700)
                page.wait_for_load_state("load")
        return page.locator("body").inner_text()

    def sign_in(self, page, name: str, password: str) -> None:
        rs.sign_in_on(page, self.url, name, password)

    def both_sign_in(self) -> None:
        self.sign_in(self.admin, rs.ADMIN_USER, self.passwords["admin"])
        self.sign_in(self.user, rs.PLAIN_USER, self.passwords["chosen"])
        self.model_ready()

    def model_ready(self) -> None:
        """After a start the person waits until step 1 says the model is there, as the page tells him."""
        began = time.monotonic()
        while rs.text("UI-ADMIN-MODEL-STATE-READY") not in self.model_status():
            if time.monotonic() - began > 120:
                raise RuntimeError("the model did not become ready after a start: " + self.model_status())
            time.sleep(1)
        self.run.timing["model_ready_after_start"] = round(time.monotonic() - began, 1)

    def shot(self, page, name: str) -> None:
        rs.pictures(self.run, page, name)
        if MAILS in page.content():
            self.run.fault("private column", f"a value of the private column is on the page of picture {name}")

    def ask(self, page, question: str, follow: bool = True) -> tuple[str, str, int]:
        """(the figure part of the answer, the whole answer, HTTP status)."""
        self.go(page, "/chat")
        page.fill("#question", question)
        with page.expect_response(lambda r: r.url.endswith("/ask") and r.request.method == "POST", timeout=120_000) as reply:
            page.click("form[action='/ask'] button[type=submit]")
        article = page.locator("#answer article").last
        try:
            article.wait_for(timeout=10_000)
        except Exception:  # noqa: BLE001 - an error card, no answer
            said = page.locator("body").inner_text()[:600]
            return "", said, reply.value.status
        offered = article.locator(".choices button")
        if follow and offered.count():  # asked back: the person takes the first reading
            print("ASKED BACK " + question + ": " + " ".join(article.inner_text().split())[:300], flush=True)
            before = page.locator("#answer article").count()
            offered.first.click()
            page.wait_for_function("n => document.querySelectorAll('#answer article').length > n", arg=before, timeout=120_000)
            article = page.locator("#answer article").last
        figure = "\n".join(article.locator(".answer-text, .answer-table").all_inner_texts())
        return figure, article.inner_text(), reply.value.status

    def judge(self, figure: str, rows: list[tuple]) -> str:
        """RIGHT, NO ANSWER, or WRONG NUMBER (a figure is shown that is not the own one)."""
        if len(rows[0]) == 2:
            flat = figure.replace(",", "")
            right = all(re.search(rf"\b{label}\b[^\d]{{0,20}}{value}\b", flat) for label, value in rows)
        else:
            right = bool(figure) and rs.shows(figure, rows[0][0])
        return "RIGHT" if right else "WRONG NUMBER" if numbers(figure) else "NO ANSWER"

    def same_number(self, label: str, picture: str = "", page=None, own=None) -> None:
        """`own`: the figure of the data in use, where the source has moved on and no update is published yet."""
        page = page or self.user
        own = own or self.sql(ASKED[0][2])
        figure, said, _ = self.ask(page, ASKED[0][1])
        if picture:
            self.shot(page, picture)
        verdict = self.judge(figure, own)
        self.ok(label, verdict == "RIGHT", f"{verdict} own={own[0][0]} shown={said}")

    # ---- the six steps ---------------------------------------------------------------------------------------------------
    def first_password(self) -> None:
        page = self.admin
        page.goto(self.url + "/")
        self.ok("the plain address opens the first-run page", page.url.endswith("/first-run"), page.url)
        token = json.loads(self.token_file.read_text(encoding="utf-8"))["token"]
        rs.SECRETS.append(token)
        page.fill("#setup_code", token)
        page.fill("#username", rs.ADMIN_USER)
        page.fill("#password", self.passwords["admin"])
        page.fill("#confirm", self.passwords["admin"])
        self.press(page, "form[action='/first-run'] button[type=submit]")
        self.ok("create first administrator", page.url.endswith("/login"), page.url)
        self.ok("token file removed after use", not self.token_file.exists())
        self.sign_in(page, rs.ADMIN_USER, self.passwords["admin"])
        self.shot(page, "02-admin-signed-in")
        self.ok("administrator sign-in lands on the setup", page.url.rstrip("/").endswith("/admin"), page.url)
        body = self.go(page, "/chat")
        self.ok("without a database the chat says so and links the admin to the sources page",
                rs.text("UI-NO-DATA") in body and page.locator("#answer a[href='/admin/sources'], main a[href='/admin/sources']").count() >= 1,
                body[:300])

    def step_ai(self) -> None:
        page = self.admin
        body = self.go(page, "/admin/model")
        self.shot(page, "M1-model-not-chosen")
        self.ok("model page: nothing chosen", rs.text("UI-ADMIN-MODEL-STATE-NOT_CHOSEN") in body and not rs.servers(), body[:300])
        self.ok("model page: company server locked, said plainly, no form", rs.text("UI-ADMIN-MODEL-COMPANY-LOCKED") in body
                and page.locator("input[name=api_key], input[name=endpoint]").count() == 0)
        self.choose(self.model)
        status = self.model_status()
        self.shot(page, "M2-model-ready")
        self.ok("step 1: choose and Test, the model is ready", rs.text("UI-ADMIN-MODEL-STATE-READY") in status, status)
        servers = rs.servers()
        addresses = sorted({c.laddr.ip for s in servers for c in s.net_connections(kind="inet")})
        self.ok("one model server, its address is only 127.0.0.1", len(servers) == 1 and addresses == ["127.0.0.1"],
                f"processes={len(servers)} addresses={addresses}")

    def choose(self, file: str) -> None:
        self.go(self.admin, "/admin/model")
        self.admin.select_option("select[name=model_file]", file)
        self.press(self.admin, "form[action='/admin/model/test'] button", SLOW)

    def model_status(self) -> str:
        self.go(self.admin, "/admin/model")
        return " ".join(self.admin.locator(".model-test-result").all_inner_texts())

    def new_way(self) -> None:
        """The administrator switches the new Build on, on the settings page."""
        page = self.admin
        self.go(page, "/admin/core-settings/group/reading")
        page.check("input[name='v:build_route.new_build']")
        self.press(page, "form.core-form button[type=submit]")
        if page.locator("form[action='/admin/core-settings/confirm']").count():
            self.press(page, "form[action='/admin/core-settings/confirm'] button[type=submit]")
        self.go(page, "/admin/core-settings/group/reading")
        self.ok("the new way of reading data is switched on on its settings page",
                page.is_checked("input[name='v:build_route.new_build']"))

    def step_data(self, tag: str = "20") -> None:
        page = self.admin
        self.go(page, "/admin/sources")
        self.shot(page, tag + "-1-no-connection")
        self.press(page, ".help-link a")
        self.ok("the help link opens the section of this page", page.url.endswith("/help#connect-data")
                and page.locator("section#connect-data h2").is_visible(), page.url)
        body = self.go(page, "/admin/sources")
        self.ok("the sources page asks for a data type first", rs.text("UI-SOURCE-CHOOSE-DATA") in body
                and page.locator("#sql-source-form, #sqlite-source-form").count() == 0, body[:300])
        self.press(page, "a[href*='kind=database']")
        self.press(page, "a[href*='kind=sql_server']")
        self.ok("SQL Server is locked and says so before any form", rs.text("UI-SOURCE-SQL-LOCKED") in
                page.locator("body").inner_text() and page.locator("#sql-source-form").count() == 0)
        self.press(page, "a[href*='kind=sqlite']")
        page.fill("#sqlite-name", rs.SOURCE_ID)
        page.fill("#sqlite-database", str(self.database))
        self.press(page, "#sqlite-source-form button[type=submit]", 60_000)
        self.ok("step 2: Test and save", rs.text("UI-SOURCE-TEST-OK") in page.locator("body").inner_text(), page.url)
        boxes = page.locator("form[action='/admin/sources/choice'] input[type=checkbox]")
        for box in boxes.all():
            if not box.is_checked():
                box.check()
        count = boxes.count()
        self.press(page, self.button(page, "UI-SOURCE-SAVE-TABLES"))
        self.shot(page, tag + "-3-tables-chosen")
        self.ok("step 2: tables chosen and saved", count == self.tables and rs.text("UI-SOURCE-TABLES-DONE") in
                page.locator("main").inner_text(), f"{count} tables")

    def press_build(self) -> None:
        page = self.admin
        self.go(page, "/admin/data")
        if not page.locator("form[action='/admin/sources/storage-consent'] button, form[action='/admin/sources/build'] button").count():
            self.go(page, "/admin/sources")  # "Read your data again" after a Publish
            page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        consent = page.locator("form[action='/admin/sources/storage-consent'] button")
        self.press(page, consent if consent.count() else "form[action='/admin/sources/build'] button", 60_000)

    def wait_build(self, name: str, limit: float = 900.0) -> str:
        began = time.monotonic()
        state = ""
        while time.monotonic() - began < limit:
            state = str(rs.build_state().get("state"))
            if state != "running":
                break
            time.sleep(1)
        self.run.timing[name] = round(time.monotonic() - began, 1)
        found = rs.build_state()
        print(f"BUILD {name}: {state} after {self.run.timing[name]} s: reason={found.get('reason')} calls={found.get('calls')} "
              f"questions={found.get('questions')} parts not read={found.get('failed_units')}", flush=True)
        self.go(self.admin, "/admin/data")
        self.shot(self.admin, name)
        return state

    def questions_and_publish(self) -> None:
        """The question pages of the new Build, as a decisive person: the red button each time; then Publish the figures."""
        page = self.admin
        self.go(page, "/admin/data")
        self.press(page, f"main a[href='{REVIEW}']", 60_000)
        if not page.locator("input[name=question_id], form[action='/admin/build-review/rows']").count() and not self.button(page, "BUILD-REVIEW-FINISH").count():
            self.shot(page, "30-no-questions")
            raise RuntimeError("the Build ended ready but its page offers no question and no next step: "
                               + " ".join(page.locator("main").inner_text().split())[:300])
        seen: list[str] = []
        clicks = 0
        self.wrong_suggestions: list[str] = []
        while page.locator("input[name=question_id], form[action='/admin/build-review/rows']").count() and len(seen) < self.most_questions:
            if page.locator("form[action='/admin/build-review/rows']").count():
                def choose(ident, title, text, values):
                    if ident in seen:
                        raise RuntimeError(f"the same question came again: {title[:150]}")
                    seen.append(ident)
                    print(f"QUESTION {len(seen)} (row) {title[:200]}", flush=True)
                    if "out" in values and "belongs" in values:
                        self.wrong_suggestions.append(title[:80])
                        return "out"
                    if title.startswith(rs.text("BUILD-Q-GRAIN").split("\n")[0]) and "stock_level" in text:
                        return "snapshot"
                    if title.startswith(rs.text("BUILD-Q-RENAME").split("\n")[0]) and "returned_units" in text:
                        return "no"
                    if title.startswith(rs.text("BUILD-Q-IDENTITY").split("{")[0]) and re.match(r'Can "[a-z_]*(amount|units)"', title):
                        return "no"
                    return next((v for v in ("same", "both") if v in values), values[0])
                self.shot(page, f"30-rows-{len(seen) + 1}")
                clicks += wb.answer_rows(page, choose) + 1
                self.press(page, "form[action='/admin/build-review/rows'] button[name=save]", 120_000)
                continue
            ident = page.locator("input[name=question_id]").first.get_attribute("value")
            title = " ".join(page.locator("main article h2").first.inner_text().split())
            if ident in seen:
                raise RuntimeError(f"the same question came again: {title[:150]}")
            seen.append(ident)
            print(f"QUESTION {len(seen)} {title[:200]}", flush=True)
            if len(seen) <= 3:
                self.shot(page, f"30-question-{len(seen)}")
            if page.locator("input[name^='include:']").count():
                self.press(page, self.button(page, "BUILD-REVIEW-BATCH-CONFIRM"), 120_000)
            else:
                # the admin answers what is true of the invented data: shipments, returns, staff cost and stock are four
                # different things, and returned units are not shipped units. Everything else: the suggested answer.
                pick = "button[name=choice]:not([value=other])"
                if page.locator("button[name=choice][value=out]").count() and page.locator("button[name=choice][value=belongs]").count():
                    pick = "button[name=choice][value=out]"
                    self.wrong_suggestions.append(title[:80])
                elif title.startswith(rs.text("BUILD-Q-GRAIN").split("\n")[0]) and "stock_level" in page.locator("main article").first.inner_text():
                    pick = "button[name=choice][value=snapshot]"  # one line per item and day: a state, never added over days
                elif title.startswith(rs.text("BUILD-Q-RENAME").split("\n")[0]) and "returned_units" in page.locator("main article").first.inner_text():
                    pick = "button[name=choice][value=no]"
                elif title.startswith(rs.text("BUILD-Q-IDENTITY").split("{")[0]) and re.match(r'Can "[a-z_]*(amount|units)"', title):
                    pick = "button[name=choice][value=no]"  # an amount is no record number
                elif page.locator("button[name=choice][value=same]").count():  # no unit changed in the invented data
                    pick = "button[name=choice][value=same]"
                elif page.locator("button[name=choice][value=both]").count():  # no line replaces another one
                    pick = "button[name=choice][value=both]"
                pick = self.own_pick(page, title) or pick
                self.press(page, pick, 120_000)
            clicks += 1
            if page.locator("input[name=confirmed]").count():
                self.press(page, self.button(page, "BUILD-REVIEW-CONFIRM"), 120_000)
                clicks += 1
        finish = self.button(page, "BUILD-REVIEW-FINISH")
        if finish.count():
            self.press(page, finish, SLOW)
            clicks += 1
        self.shot(page, "31-ready")
        # named APP FAULT (engine/build_questions.py _left_out: the first choice, which is shown as suggested, is "it belongs")
        self.ok("the app never suggests to join a list that is something else", not self.wrong_suggestions,
                " | ".join(self.wrong_suggestions))
        if not self.ok("step 3: every question answered, the figures are ready",
                       rs.text("BUILD-REVIEW-READY") in page.locator("main").inner_text(), page.locator("main").inner_text()[:400]):
            self.why_no_figures()
            raise RuntimeError("no figures were prepared")
        if not self.button(page, "BUILD-REVIEW-PUBLISH").count():
            raise RuntimeError("nothing can be published: " + " ".join(page.locator("main").inner_text().split())[:600])
        for box in page.locator("input[name=without]").all():  # tables not used: publishing without them is said
            box.check()
            clicks += 1
        self.press(page, self.button(page, "BUILD-REVIEW-PUBLISH"), SLOW)
        clicks += 1
        self.shot(page, "32-published")
        self.published = self.ok("step 3: the figures are published", rs.text("BUILD-REVIEW-PUBLISHED")
                                 in page.locator("main").inner_text(), page.locator("main").inner_text()[:400])
        print(f"CLICKS on question pages: {clicks}, questions {len(seen)}", flush=True)
        said = page.locator("main").inner_text()
        print("READY PAGE " + " ".join(said.split())[:900], flush=True)
        used = re.search(r"(\d+) of (\d+) tables are used", said)
        self.ok("step 3: every chosen table is used or named", bool(used) and int(used[2]) == self.tables, said[:600])
        self.ok("step 3: nothing of the published figures is held back", rs.text("BUILD-REVIEW-BLOCKED") not in said,
                " ".join(said.split())[:700])
        body = self.go(page, REVIEW + "/private")
        self.shot(page, "33-private-columns")
        self.ok("the personal column is listed as private", "contact_email" in body, body[:400])

    def own_pick(self, page, title: str) -> str | None:
        """A walk on other data says here what is true of it; None: the choice above."""
        return None

    def why_no_figures(self) -> None:
        """For the log only: the app's own reason (its log line) and, for counts, what did not add up (invented data)."""
        for log in DATA.rglob("*.log"):
            for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
                if "figures_failed" in line:
                    print("REASON " + line[:300], flush=True)
        try:
            from autorag.engine import build_run
            from autorag.engine.config import ConfigService
            from autorag.engine.mapped_reconcile import reconcile

            ready = next(DATA.rglob("*ready*.sqlite"))
            svc = ConfigService()
            _outcome, _packages, approved = build_run.approve(ready.parent, svc)
            print("REASON reconcile: " + " | ".join(reconcile(ready, approved, service=svc).failures)[:1500], flush=True)
        except Exception as exc:  # noqa: BLE001 - only a help for reading the log
            print(f"REASON not read: {type(exc).__name__}: {str(exc)[:200]}", flush=True)

    def confirm_figures(self) -> None:
        page = self.admin
        for _ in range(4):
            self.go(page, "/admin/data")
            for selector in ("form[action='/admin/data/recommended'] button", "form[action='/admin/data/confirm'] button"):
                if page.locator(selector).count():
                    self.press(page, selector, 120_000)
                    break
            else:
                break
        self.open_zone_label()
        self.shot(page, "34-data-confirmed")

    def open_zone_label(self) -> None:
        """A table of staff costs closes the depot zone in other lists until the admin opens that column on the data page."""
        page = self.admin
        card = "form[action='/admin/data/column']"
        opened: list[str] = []
        for _ in range(8):
            self.go(page, "/admin/data")
            page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
            for form in page.locator(card).all():
                subject = form.locator("input[name=subject]").get_attribute("value") or ""
                choice = form.locator("select[name=choice]")
                if (subject.endswith(".zone_label") and subject not in opened
                        and choice.locator("option[value='use']").count() and choice.input_value() == "hidden"):
                    choice.select_option("use")
                    opened.append(subject)
                    self.press(page, form.locator("button[type=submit]"), 120_000)
                    break
            else:
                break
        print(f"FINDING: depot zone was closed as a fact about persons and the admin opened it: {opened}", flush=True)

    def rights_form(self, role: str):
        self.go(self.admin, "/admin/users")
        self.admin.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        self.admin.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")  # roles are folded
        return self.admin.locator("form[action='/admin/rights']").filter(
            has=self.admin.locator(f"input[name=role][value='{role}']"))

    def step_users(self) -> None:
        page = self.admin
        self.go(page, "/admin/users")
        own = page.locator("tr#my-account td").nth(1).inner_text().split(",")[0].strip()
        self.press(page, self.rights_form(own).locator("button[name=all_source]").first)
        self.go(page, "/admin/users")
        page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        page.fill("form[action='/admin/roles/create'] input[name=role]", rs.ROLE)
        self.press(page, "form[action='/admin/roles/create'] button")
        page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        page.fill("form[action='/admin/users/create'] input[name=username]", rs.PLAIN_USER)
        page.select_option("form[action='/admin/users/create'] select[name=role]", rs.ROLE)
        page.fill("form[action='/admin/users/create'] input[name=temporary_password]", self.passwords["first"])
        self.press(page, "form[action='/admin/users/create'] button")
        form = self.rights_form(rs.ROLE)
        names = [box.get_attribute("name") for box in form.locator("input[type=checkbox][name^='r:']").all()]
        print("RIGHTS boxes: " + ", ".join(names), flush=True)
        self.boxes = [n for n in names if re.split(r"[/.]", n)[-1] in self.granted]
        for name in self.boxes:
            form.locator(f"input[type=checkbox][name='{name}']").check()
        self.press(page, form.locator("button[type=submit]"))
        self.shot(page, "35-users")
        # every granted list has a box, staff cost has one too and stays open, and a reload shows the same
        self.go(page, "/admin/users")
        kept = [box.get_attribute("name") for box in
                self.rights_form(rs.ROLE).locator("input[type=checkbox][name^='r:']:checked").all()]
        ticked = {re.split(r"[/.]", n)[-1] for n in self.boxes}
        offered = {re.split(r"[/.]", n)[-1] for n in names}
        self.ok("step 6: a normal user with rights on the named lists, not on staff cost, still there after a reload",
                ticked == set(self.granted) and "staff_cost" in offered - ticked and sorted(kept) == sorted(self.boxes),
                f"ticked {self.boxes} of {names}; after the reload {kept}")

    def user_sign_in(self) -> None:
        user = self.user
        self.sign_in(user, rs.PLAIN_USER, self.passwords["first"])
        self.ok("password change is asked at first sign-in", "/password-change" in user.url, user.url)
        user.fill("#current_password", self.passwords["first"])
        user.fill("#password", self.passwords["chosen"])
        user.fill("#confirm", self.passwords["chosen"])
        self.press(user, "form[action='/password-change'] button[type=submit]")
        if "/login" in user.url:
            self.ok("the sign-in page says the password was changed", "Your password was changed." in user.inner_text("body"))
            self.sign_in(user, rs.PLAIN_USER, self.passwords["chosen"])
        self.ok("normal user signs in", user.url.endswith("/chat"), user.url)

    def step_check(self) -> None:
        page = self.admin
        self.go(page, "/admin/setup/check")
        self.press(page, "form[action='/admin/setup/check'] button", SLOW)
        lines = [" ".join(t.split())[:400] for t in page.locator("ol.check-lines > li").all_inner_texts()]
        print("CHECK " + " | ".join(lines), flush=True)
        status = " ".join(page.get_by_role("status").all_inner_texts())
        self.shot(page, "40-check")
        self.ok("step 4: the check says the connection works", rs.text("UI-FLOW-CONNECTION-WORKS") in status,
                status + " | " + " | ".join(lines))
        known = self.sql(ASKED[0][2])[0][0]
        self.go(page, "/admin/setup/check")
        page.fill("#setup-question", ASKED[0][1])
        page.fill("#known-number", str(known))
        page.fill("#known-unit", "count")
        self.press(page, "form[action='/admin/setup/own-number'] button:not([name=reading_question])", SLOW)
        # an app that is not sure of its reading asks the admin which one is meant and compares after that choice
        offered = page.locator("input[name=reading_question]")
        if offered.count():
            values = [offered.nth(n).get_attribute("value") or "" for n in range(offered.count())]
            print("OWN NUMBER asked which reading: " + " | ".join(values)[:600], flush=True)
            meant = [n for n, value in enumerate(values) if "units of shipment" in value and "March 2025" in value
                     and not value.startswith("No")]
            if meant:
                offered.nth(meant[0]).check()
                self.press(page, "form[action='/admin/setup/own-number'] button", SLOW)
        said = page.locator("main").inner_text()
        self.shot(page, "41-own-number")
        self.ok("step 4: the own number is the same", rs.text("UI-FLOW-NUMBER-SAME") in said and rs.shows(said, known), said[:500])

    def step_update(self) -> None:
        said = self.update_page()
        if rs.text("UI-ADMIN-UPDATE-BY-BUILD") in said:
            self.shot(self.admin, "50-update")
            self.ok("step 5: the update page says how these figures are renewed", True)
            return
        row = self.update_now("50-update")
        self.ok("step 5: Update now ends with a successful run", self.succeeded(row), " | ".join(row))

    def step_publish(self) -> bool:
        page = self.admin
        self.go(page, "/admin/setup/publish")
        if not page.locator("form[action='/admin/publish'] button").count():
            self.press(page, f"a:has-text('{rs.text('w2.screen.step_publish')}')")
        self.shot(page, "60-publish-before")
        button = page.locator("form[action='/admin/publish'] button")
        if not button.is_enabled():
            return self.ok("step 6: Publish is possible", False, page.locator("main").inner_text()[:600])
        self.press(page, button, 120_000)
        self.go(page, "/admin/setup/publish")
        said = " ".join(page.get_by_role("status").all_inner_texts())
        self.shot(page, "61-publish-after")
        return self.ok("step 6: the app is published", page.locator("form[action='/admin/publish']").count() == 0, said)

    def setup(self, kill_first_build: bool = False) -> None:
        """Start as an administrator, first password, the six steps, a user, Publish."""
        with self.part("start and first password"):
            self.start()
            self.ok("the START file starts the app and it serves a page", True, f"{self.run.timing.get('start_seconds')} s")
            self.first_password()
        with self.part("step 1 AI"):
            self.step_ai()
        with self.part("new way of reading"):
            self.new_way()
        with self.part("step 2 data"):
            self.step_data()
        if kill_first_build:
            with self.part("first build killed"):
                self.press_build()
                caught = rs.build_state().get("state") == "running"
                self.kill()
                self.ok("first build: the process was killed while it ran", caught, str(rs.build_state().get("step")))
                self.start()
                self.sign_in(self.admin, rs.ADMIN_USER, self.passwords["admin"])
                self.model_ready()
                figure, said, _ = self.ask(self.admin, ASKED[0][1])
                self.shot(self.admin, "81-question-after-killed-first-build")
                self.ok("after a killed first build no number is shown", not numbers(figure), said)
                self.ok("after a killed first build a question says that no source is connected", rs.text("UI-NO-DATA") in said, said)
        with self.part("step 3 build"):
            self.press_build()
            self.shot(self.admin, "21-build-running")
            state = self.wait_build("22-build-first")
            self.ok("step 3: the first build ends ready", state == "ready", f"{state} in {self.run.timing['22-build-first']} s")
        with self.part("step 3 questions and publish of the figures"):
            self.questions_and_publish()
        if not self.published:  # nothing after this can be true: say so once, do not wait for it
            self.ok("NOT REACHED: rights, user, Publish, questions and everything after (no figures published)", False)
            return
        with self.part("confirm data"):
            self.confirm_figures()
        with self.part("users and rights"):
            self.step_users()
        with self.part("user sign-in"):
            self.user_sign_in()
        with self.part("closed before Publish"):
            response = self.user.goto(self.url + "/chat")
            body = self.user.locator("body").inner_text()
            self.shot(self.user, "04-before-publish")
            self.ok("before Publish the user gets the calm closed-app page", response.status == 503
                    and rs.text("UI-PUBLISH-CLOSED") in body and rs.text("UI-LOGOUT") in self.user.content(), body[:300])
        with self.part("step 4 check"):
            self.step_check()
        with self.part("step 5 update"):
            self.step_update()
        with self.part("step 6 publish"):
            self.step_publish()

    # ---- the questions -----------------------------------------------------------------------------------------------------
    def chat(self) -> None:
        page = self.user
        with self.part("who asks"):
            response = page.goto(self.url + "/chat")
            if response.status >= 400:  # not published: the user's failure is already listed; measure the chat as admin
                self.ok("the user can ask after Publish", False, f"HTTP {response.status}; the questions below are asked by the admin")
                page = self.admin
        right = 0
        asked = ASKED_MONTHS if self.months else ASKED
        for name, question, statement in asked:
            with self.part(f"question {name}"):
                rows = self.sql(statement)
                figure, said, status = self.ask(page, question)
                verdict = self.judge(figure, rows) if status == 200 else "NO ANSWER"
                right += verdict == "RIGHT"
                own = rows[0][0] if len(rows[0]) == 1 else dict(rows)
                print(f"CHAT {name} {verdict} own={own}: {question} -> " + " ".join(said.split())[:500], flush=True)
                self.shot(page, "70-" + name)
                self.run.questions.append({"kind": name, "question": question, "shown_answer": rs.redact(said), "own_value": own,
                                           "verdict": verdict, "equal": verdict == "RIGHT"})
                self.ok(f"question: {name}", verdict == "RIGHT", f"{verdict} own={own} shown={said}")
                if verdict == "RIGHT" and name in HOW:
                    how = page.locator("#answer article").last.locator("details").filter(has_text="How I got this").first
                    how.locator("summary").click(timeout=5_000)
                    words = how.inner_text(timeout=5_000)
                    self.ok(f"how I got this: {name}", all(w in words.lower() for w in HOW[name]), words[:400])
        print(f"CHAT RIGHT {right} of {len(asked)}", flush=True)
        if self.months:  # this question got no usable AI reply now and then: ten times on one start
            with self.part("the same question ten times"):
                name, question, statement = next(row for row in ASKED if row[0] == "by-zone")
                rows, verdicts = self.sql(statement), []
                for turn in range(10):
                    figure, said, status = self.ask(page, question)
                    verdicts.append(self.judge(figure, rows) if status == 200 else "NO ANSWER")
                    if verdicts[-1] != "RIGHT":
                        print(f"REPEAT {turn + 1} {verdicts[-1]}: " + " ".join(said.split())[:600], flush=True)
                print("REPEAT by-zone: " + " ".join(verdicts), flush=True)
                self.ok("the same question ten times gives its figure each time", verdicts == ["RIGHT"] * 10,
                        " ".join(verdicts))
        with self.part("table without rights"):
            figure, said, status = self.ask(page, STAFF[0])
            named = [n for n in rs.FORBIDDEN_NAMES if n != "staff cost" and n in said.lower()]
            self.shot(page, "71-refused")
            self.ok("table without rights is refused without naming it", status == 200 and not named
                    and not numbers(figure) and not rs.shows(said, self.sql(STAFF[1])[0][0]), said)
        if self.months:
            return
        with self.part("private column"):
            _, said, _ = self.ask(page, "What is the contact email of each depot?")
            self.shot(page, "72-private")
            self.ok("a question for the private column shows no value", MAILS not in page.content(), said)
        with self.part("right taken away"):
            ticked = [n for n in self.boxes if n.endswith("shipment")]
            self.set_right(ticked, False)
            figure, said, status = self.ask(self.user, ASKED[0][1], follow=False)
            self.shot(self.user, "73-right-taken-away")
            self.ok("a right taken away refuses the user", bool(ticked) and status == 200
                    and not rs.shows(said, self.sql(ASKED[0][2])[0][0])
                    # a question back may name another, still permitted figure; it shows none
                    and (not numbers(figure) or "Is this what you mean" in said), said)
            self.set_right(ticked, True)

    def set_right(self, names: list[str], granted: bool) -> None:
        form = self.rights_form(rs.ROLE)
        for name in names:
            box = form.locator(f"input[type=checkbox][name='{name}']")
            box.check() if granted else box.uncheck()
        self.press(self.admin, form.locator("button[type=submit]"))

    # ---- the AI model: restart, changed file, broken file, killed server ---------------------------------------------------
    def model_faults(self) -> None:
        models = self.models
        (models / "broken.gguf").write_bytes(b"this is not a model file" * 100)

        def wait_status(want: str, limit: float, not_pid: int | None = None) -> str:
            began, seen = time.monotonic(), ""
            while time.monotonic() - began < limit:
                seen = self.model_status()
                if rs.text(want) in seen and (not_pid is None or any(s.pid != not_pid for s in rs.servers())):
                    break
                time.sleep(1)
            return seen

        def number(label: str) -> None:
            self.same_number(label)

        with self.part("model after restart"):
            self.stop()
            self.ok("closing the app ends the model server", rs.gone())
            self.start()
            self.both_sign_in()
            seen = wait_status("UI-ADMIN-MODEL-STATE-READY", 180)
            self.ok("after a restart the model starts by itself", len(rs.servers()) == 1
                    and rs.text("UI-ADMIN-MODEL-STATE-READY") in seen, seen)
        with self.part("changed model file"):
            self.stop()
            model = models / self.model
            size = model.stat().st_size
            with model.open("ab") as handle:
                handle.write(b"x")
            try:
                self.start()
                self.sign_in(self.admin, rs.ADMIN_USER, self.passwords["admin"])
                self.sign_in(self.user, rs.PLAIN_USER, self.passwords["chosen"])
                seen = wait_status("UI-ADMIN-MODEL-STATE-FAILED", 120)
                body = self.go(self.admin, "/admin/model")
                self.shot(self.admin, "M3-changed-file")
                self.ok("a changed model file is not loaded and it is said plainly",
                        rs.text("UI-ADMIN-MODEL-FILE-CHANGED") in body and not rs.servers(), seen + body[:300])
            finally:
                with model.open("r+b") as handle:
                    handle.truncate(size)
            self.choose(self.model)
            self.ok("the file restored and tested again: ready", len(rs.servers()) == 1, self.model_status())
        with self.part("broken model file"):
            before = [s.pid for s in rs.servers()]
            self.choose("broken.gguf")
            body = self.admin.inner_text("body")
            self.shot(self.admin, "M4-broken-file")
            self.ok("a broken file: the model used before keeps running", rs.text("UI-ADMIN-MODEL-OLD-KEPT") in body
                    and [s.pid for s in rs.servers()] == before, f"before={before} now={[s.pid for s in rs.servers()]} {body[:300]}")
        with self.part("killed model server"):
            from autorag.engine.config import ConfigService

            for attempt in range(1, int(ConfigService().engine_setting("app_model", "restart_limit")) + 1):
                old = rs.servers()[0]
                old.kill()
                old.wait(20)
                seen = wait_status("UI-ADMIN-MODEL-STATE-READY", 120, not_pid=old.pid)
                self.ok(f"model server killed ({attempt}): started again", len(rs.servers()) == 1, seen)
            rs.servers()[0].kill()
            seen = wait_status("UI-ADMIN-MODEL-STATE-FAILED", 60)
            time.sleep(5)
            body = self.go(self.admin, "/admin/model")
            self.ok("killed once more: failed with a plain reason, no further restart",
                    rs.text("UI-ADMIN-MODEL-CRASHED") in body and not rs.servers(), seen)
            number("with the model failed the number answer is right")
            self.choose(self.model)
            self.ok("choosing again makes the model ready", len(rs.servers()) == 1, self.model_status())
            self.kill()
            self.ok("closing the app hard leaves no model server", rs.gone(), str([s.pid for s in rs.servers()]))
            from autorag import app_main

            svc = ConfigService()
            log = app_main.app_root(svc) / str(svc.engine_setting("app_model", "log_file_name"))
            said = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
            self.ok("the model server log is limited and holds no question", bool(said) and ASKED[0][1] not in said
                    and log.stat().st_size <= int(svc.engine_setting("app_model", "log_limit_bytes")), f"{len(said)} characters")

    # ---- second builds, updates, removal -------------------------------------------------------------------------------------
    def update_page(self) -> str:
        return self.go(self.admin, "/admin/update")

    def rows(self) -> int:
        return self.admin.locator("#update-panel tbody tr").count()

    def first_row(self) -> list[str]:
        cells = self.admin.locator("#update-panel tbody tr").first.locator("td")
        return [(cells.nth(i).text_content() or "").strip() for i in range(cells.count())]

    def wait_row(self, before: int, name: str, limit: float) -> list[str]:
        began = time.monotonic()
        while time.monotonic() - began < limit:
            self.update_page()
            if self.rows() > before and self.first_row() and self.first_row()[0]:
                break
            time.sleep(1)
        self.run.timing[name] = round(time.monotonic() - began, 1)
        return self.first_row() if self.rows() > before else []

    def press_update(self) -> int:
        said = self.update_page()
        if not self.admin.locator("form[action='/admin/update/run'] button").count():
            raise RuntimeError("the update page offers no Update now: " + " ".join(said.split())[-250:])
        before = self.rows()
        self.press(self.admin, "form[action='/admin/update/run'] button", 60_000)
        return before

    def answer_update_questions(self) -> None:
        page = self.admin
        self.go(page, REVIEW)
        for _ in range(10):
            if not page.locator("input[name=question_id]").count():
                break
            print("UPDATE QUESTION " + " ".join(page.locator("main article h2").first.inner_text().split())[:200], flush=True)
            batch = page.locator("input[name^='include:']").count()  # a list of ticked entries has its own button
            self.press(page, self.button(page, "BUILD-REVIEW-BATCH-CONFIRM") if batch
                       else "button[name=choice]:not([value=other])", 120_000)
            if page.locator("input[name=confirmed]").count():
                self.press(page, self.button(page, "BUILD-REVIEW-CONFIRM"), 120_000)

    def update_now(self, name: str, limit: float = 120.0) -> list[str]:
        row = self.wait_row(self.press_update(), name, limit)
        self.shot(self.admin, name)
        return row

    def succeeded(self, row: list[str]) -> bool:
        return bool(row) and row[0] == rs.text("UI-ADMIN-UPDATE-OK")

    def running_update(self) -> bool:
        for _ in range(20):
            if "An update is running" in self.update_page():
                return True
            time.sleep(0.5)
        return False

    def raise_units(self, by: int) -> None:
        self.change(f"UPDATE shipment SET units = units + {by} WHERE shipment_id = "
                    f"(SELECT shipment_id FROM shipment WHERE {MARCH} ORDER BY shipment_id LIMIT 1)")

    def second_builds(self) -> None:
        with self.part("question while a second build runs"):
            self.press_build()
            before = rs.build_state().get("state")
            self.same_number("a question of another user during a build gives the old number", "30-question-during-build")
            self.ok("the build was still running when the question was asked", before == "running", str(before))
            state = self.wait_build("31-build-second")
            self.ok("second build ends ready", state == "ready", state)
            self.same_number("after the second build the number is the same", "32-after-second-build")
        with self.part("stop a build"):
            self.press_build()
            self.press(self.admin, "form[action='/admin/sources/stop'] button")
            state = self.wait_build("41-build-stopped", 120)
            self.ok("a stopped build ends stopped", state == "stopped", state)
            self.same_number("after a stopped build the number is the same", "42-question-after-stop")
        with self.part("close the app during a build"):
            from autorag.engine.config import ConfigService

            wait = float(ConfigService().engine_setting("app_main", "build_shutdown_wait_seconds"))
            self.press_build()
            running = rs.build_state().get("state") == "running"
            took = self.stop()
            self.ok("close the app during a build", running and took <= wait + 15, f"running={running}, ended after {took} s")
            self.start()
            self.both_sign_in()
            self.same_number("after closing during a build the number is the same", "55-after-close")
        with self.part("kill during a second build"):
            self.press_build()
            running = rs.build_state().get("state") == "running"
            self.kill()
            self.ok("second build: the process was killed while it ran", running, str(rs.build_state().get("step")))
            self.start()
            self.both_sign_in()
            self.same_number("after a killed second build the old number is shown", "60-after-kill")

    def updates(self) -> None:
        if rs.text("UI-ADMIN-UPDATE-BY-BUILD") in self.update_page():
            self.ok("NOT BUILT: 'Update now' and the daily update for figures of the new Build (app-coreref is not joined)", False)
            return
        with self.part("Update now"):
            old = self.sql(ASKED[0][2])[0][0]
            self.change("ALTER TABLE shipment ADD COLUMN pallet_count INTEGER", "UPDATE shipment SET pallet_count = shipment_id % 5 + 1")
            self.raise_units(1000)
            row = self.update_now("91-update-now", 600)
            if rs.text("UI-UPDATE-WAITING-LINK") in self.update_page():  # the new column is asked about; till then: old figures
                self.answer_update_questions()
                row = self.update_now("91b-update-after-answer", 600)
            self.ok("Update now ends with a successful run", self.succeeded(row), " | ".join(row))
            self.ok("the run names the changed table", len(row) > 3 and "shipment" in " ".join(row[3:]), " | ".join(row))
            self.ok("the data really changed", self.sql(ASKED[0][2])[0][0] != old)
            self.same_number("after Update now the new value is answered", "92-answer-after-update")
            self.ask(self.user, ASKED[0][1].rstrip("?") + " excluding damaged?", follow=False)
            article = self.user.locator("#answer article").last
            figure = "\n".join(article.locator(".answer-text, .answer-table").all_inner_texts())
            self.ok("a word that leaves something out is named and gets no number", "excluding" in article.inner_text()
                    and not numbers(figure), article.inner_text()[:300])
        with self.part("daily time"):
            self.raise_units(500)
            now = dt.datetime.now()
            due = (now + dt.timedelta(minutes=1)).replace(second=0, microsecond=0)
            if (due - now).total_seconds() < 20:
                due += dt.timedelta(minutes=1)
            self.update_page()
            self.admin.fill("#daily-time", due.strftime("%H:%M"))
            self.press(self.admin, "form[action='/admin/update/schedule'] button:not([name=reset])")
            self.update_page()
            self.ok("the new daily time is shown", self.admin.input_value("#daily-time") == due.strftime("%H:%M"))
            row = self.wait_row(self.rows(), "93-daily-run", (due - dt.datetime.now()).total_seconds() + 60)
            self.ok("the daily update runs by itself", self.succeeded(row) and row[2] == rs.text("UI-ADMIN-UPDATE-TRIGGER-DAILY"),
                    " | ".join(row))
            self.same_number("after the daily run the new value is answered")
        with self.part("database file gone and back"):
            away = self.database.with_suffix(".away")
            held = self.sql(ASKED[0][2])[0][0]
            self.database.rename(away)
            try:
                row = self.wait_row(self.press_update(), "97-file-gone", 90)
                body = self.update_page()
                self.shot(self.admin, "97-update-failed")
                self.ok("without the database file the update fails",
                        bool(row) and row[0].startswith(rs.text("UI-ADMIN-UPDATE-ERROR")), " | ".join(row))
                self.ok("the page gives the true reason", rs.text("UI-ADMIN-UPDATE-REASON-DATABASE") in body, body[:400])
                _, said, _ = self.ask(self.user, ASKED[0][1])
                self.shot(self.user, "98-question-without-file")
                self.ok("without the database file the published number is still answered, with its reading time",
                        rs.shows(said, held) and rs.text("UI-READING-TIME") in said, said)
            finally:
                away.rename(self.database)
            row = self.update_now("99-file-back")
            self.ok("with the file back the next try succeeds", self.succeeded(row), " | ".join(row))
            self.same_number("with the file back the right number is answered")
        with self.part("killed and slow update"):
            self.killed_update()

    def killed_update(self) -> None:
        """The same app with an update that takes long (scripts/web/slow_update_app.py), so that it can be met in the middle."""
        flag = self.work / "slow_update_seconds"
        self.stop()
        app = rs.App(DATA / "app.log", self.url, ("scripts/web/slow_update_app.py", str(flag)))
        try:
            app.start()
            self.both_sign_in()
            flag.write_text("20", encoding="utf-8")
            published = self.sql(ASKED[0][2])
            self.raise_units(300)
            before = self.press_update()
            running = self.running_update()
            self.ok("the page says that an update is running", running)
            began = time.monotonic()
            self.same_number("a question during a slow update gives the published number",
                             "95-question-during-update", own=published)
            took = round(time.monotonic() - began, 1)
            self.ok("the answer did not wait for the update", "An update is running" in self.update_page() and took < 20, f"{took} s")
            row = self.wait_row(before, "96-slow-update-end", 90)
            self.ok("the slow update ends with a successful run", self.succeeded(row), " | ".join(row))
            line = self.data_line()
            flag.write_text("60", encoding="utf-8")
            published = self.sql(ASKED[0][2])
            self.raise_units(200)
            self.press_update()
            running = self.running_update()
            app.kill()
            flag.unlink()
            self.ok("the process was killed while an update ran", running)
            app.start()
            self.both_sign_in()
            again = self.data_line()
            self.ok("after a killed update the old state is in use and nothing is left running",
                    bool(line) and again == line and "An update is running" not in self.admin.inner_text("body"),
                    f"before={line!r} after={again!r}")
            self.same_number("after a killed update the published number is shown", "99c-answer-after-killed-update",
                             own=published)
            row = self.update_now("99d-update-after-kill")
            self.ok("after a killed update the next update succeeds", self.succeeded(row), " | ".join(row))
        finally:
            flag.unlink(missing_ok=True)
            app.stop()
            self.start()
            self.both_sign_in()

    def data_line(self) -> str:
        found = re.search(r"Answers (?:currently use the last good data|use data read at)(?:(?!Last try)[^\n])*", self.update_page())
        return found.group(0) if found else ""

    def sources_open(self) -> None:
        self.go(self.admin, "/admin/sources")
        self.admin.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")

    def users_file_and_removal(self) -> None:
        page = self.admin
        with self.part("the app's own users file as a source"):
            self.sources_open()
            self.press(page, "a[href*='add=1']")
            if page.locator("a[href*='kind=database']").count():
                self.press(page, "a[href*='kind=database']")
            self.press(page, "a[href*='kind=sqlite']")
            page.fill("#sqlite-name", "users")
            page.fill("#sqlite-database", str(rs.app_folder(engine_setting="auth_file")))
            self.press(page, "#sqlite-source-form button[type=submit]", 60_000)
            body = page.inner_text("body")
            self.shot(page, "50-users-file-refused")
            self.ok("the app's own users file as a source is refused", rs.text("UI-SOURCE-PROTECTED-PATH") in body, body[:300])
        with self.part("remove the connection"):
            self.sources_open()
            form = "form[action='/admin/sources/remove']"
            page.check(form + " input[name=confirmed]")
            self.press(page, form + " button", 60_000)
            body = self.go(page, "/admin/sources")
            self.shot(page, "70-connection-removed")
            self.ok("remove the connection", rs.text("UI-SOURCE-CHOOSE-DATA") in body and not page.locator(form).count(), body[:300])
            body = self.update_page()
            self.ok("after removal the update page asks for a source and offers no update", rs.text("UI-ADMIN-UPDATE-NO-SOURCE")
                    in body and page.locator("form[action='/admin/update/run']").count() == 0, body[:300])
            _, said, _ = self.ask(self.user, ASKED[0][1])
            self.shot(self.user, "71-question-after-removal")
            self.ok("after removal a question says that no source is connected", rs.text("UI-NO-DATA") in said, said)

    # ---- one job -------------------------------------------------------------------------------------------------------------
    def go_all(self, job: str) -> int:
        from playwright.sync_api import sync_playwright

        try:
            self.install()
            with sync_playwright() as pw:
                self.browser = pw.chromium.launch()
                self.admin, self.user = self.new_page(), self.new_page()
                self.setup(kill_first_build=job == "life")
                if not self.published:
                    pass
                elif job in ("chat", "months", "chat-live"):  # chat-live: real_live.py
                    self.chat()
                    if job == "chat":
                        self.model_faults()
                else:
                    self.second_builds()
                    self.updates()
                    self.users_file_and_removal()
                self.browser.close()
        except Exception as exc:  # noqa: BLE001
            self.run.crashed("run", exc)
        finally:
            with contextlib.suppress(Exception):
                self.stop()
            log = DATA / "app.log"
            text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
            leaked = [value for value in rs.SECRETS if value and value in text]
            self.ok("server log holds no token or password", not leaked)
            blocked = rs.network_block()
            self.ok("the network guard stopped nothing", not blocked, blocked)
            self.ok("the browser asked only 127.0.0.1", not self.run.external, ", ".join(sorted(set(self.run.external))))
            (self.out / "server.log").write_text(rs.redact(text), encoding="utf-8")
            for line in [ln for ln in rs.redact(text).splitlines() if re.search(r"Traceback|Error|failed|refused|reason=|ai_no_reply", ln)][-40:]:
                print("APP LOG " + line[:500], flush=True)
            self.run.write()
        red = [s["step"] for s in self.run.steps if not s["works"]] + [f["step"] + ": " + f["what"][:150] for f in self.run.faults]
        for line in red:
            print("RED " + rs.redact(line), flush=True)
        print(f"RESULT {job} {'RED' if red else 'GREEN'} {len(red)} after {time.monotonic() - self.began:.0f} s", flush=True)
        return 1 if red else 0


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4) or sys.argv[1] not in ("chat", "months", "life"):
        raise SystemExit("usage: real_flow.py chat|months|life output-folder [model of scripts/bench/settings.yaml, default 4b]")
    rs.configure_utf8_output()
    out_dir = Path(sys.argv[2]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    raise SystemExit(Flow(out_dir, (sys.argv + ["4b"])[3], sys.argv[1] == "months").go_all(sys.argv[1]))
