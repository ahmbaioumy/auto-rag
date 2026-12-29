"""First real start of the whole app, on a GitHub Windows runner (never shipped).

The app runs as its own process (`python -m autorag.app_main`) on 127.0.0.1 over an invented SQLite database; a real Chromium
does the first-run page, sign-in, password change and the questions. Every shown number is compared with handwritten SQL run
here, separately from the app. No test doubles, no TestClient, no added or changed browser headers.

The start has NO data source. The administrator connects the database on the pages (Test and save), chooses the tables and
builds with progress; then makes the normal user and the rights. Also: a question while a build runs, stopping a build, the
app's own users file, closing and killing the app during a build, and removing the connection. The admin's settings file is
written with the domain pack only (the pack has no page yet).

Usage: python scripts/web/real_start.py <out_dir>     (exit 0 = everything works and all comparisons agree)
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import random
import re
import secrets
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.request
import zipfile
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

import yaml

REPO = Path(__file__).resolve().parents[2]
SOURCE_ID = "depot_db"
PACK_ID = "depot_pack"
ROLE = "clerk"
ADMIN_USER = "admin_one"
PLAIN_USER = "clerk_one"
GRANTED = ("shipment", "depot", "item", "return_note", "stock_level")  # not staff_cost
FORBIDDEN_NAMES = ("staff_cost", "staff cost", "cost_amount", "cost_date")

SECRETS: list[str] = []


def configure_utf8_output() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def publish_test_app(config_service) -> bool:
    """Open the test installation through the production publication state object."""
    from autorag import app_main
    from autorag.engine.publish_state import PublishState

    name = Path(str(config_service.engine_setting("app_main", "publish_state_file")))
    if name.name != str(name) or name.is_absolute():
        raise ValueError("publish_state_file_must_be_local_name")
    state = PublishState(app_main.app_root(config_service) / name)
    return state.publish({"ai_tested": True, "data_built_read": True, "step_4a": True,
                          "update_succeeded": True, "user_with_rights": True})


configure_utf8_output()


def redact(text: object) -> str:
    out = str(text)
    for value in SECRETS:
        if value:
            out = out.replace(value, "[hidden]")
    return out


def say(text: str) -> None:
    print(redact(text).encode("ascii", "backslashreplace").decode("ascii"), flush=True)  # the runner console is cp1252


# ---- invented data -----------------------------------------------------------------------------------------------------------

def make_database(path: Path) -> dict[str, int]:
    """Plain generator with a fixed seed; invented neutral names only."""
    rnd = random.Random(20261224)
    zones = ("North", "South", "East", "West")
    groups = ("Alpha", "Bravo", "Gamma", "Delta", "Epsilon")
    first, last = dt.date(2025, 1, 1), dt.date(2026, 2, 28)
    days = [first + dt.timedelta(days=n) for n in range((last - first).days + 1)]

    def day(n: int, total: int) -> str:  # every day appears, more rows later in the period
        return days[n % len(days)].isoformat() if n < total // 2 else rnd.choice(days).isoformat()

    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE depot (depot_id INTEGER PRIMARY KEY, zone_label TEXT, depot_label TEXT);
        CREATE TABLE item (item_id INTEGER PRIMARY KEY, group_label TEXT, item_label TEXT);
        CREATE TABLE shipment (shipment_id INTEGER PRIMARY KEY, ship_date DATE, depot_id INTEGER,
                               item_id INTEGER, units INTEGER, charge_amount INTEGER);
        CREATE TABLE return_note (return_id INTEGER PRIMARY KEY, return_date DATE, depot_id INTEGER,
                                  returned_units INTEGER);
        CREATE TABLE staff_cost (cost_id INTEGER PRIMARY KEY, cost_date DATE, depot_id INTEGER,
                                 cost_amount INTEGER);
        CREATE TABLE stock_level (level_date DATE, item_id INTEGER, stock_units INTEGER,
                                  PRIMARY KEY (item_id, level_date));
    """)
    conn.executemany("INSERT INTO depot VALUES (?,?,?)", [(i, zones[i % 4], f"Depot {chr(64 + i)}") for i in range(1, 13)])
    conn.executemany("INSERT INTO item VALUES (?,?,?)", [(i, groups[i % 5], f"Item {i:03d}") for i in range(1, 41)])
    conn.executemany("INSERT INTO shipment VALUES (?,?,?,?,?,?)",
                     [(n + 1, day(n, 24000), rnd.randint(1, 12), rnd.randint(1, 40), rnd.randint(1, 60), rnd.randint(20, 900))
                      for n in range(24000)])
    conn.executemany("INSERT INTO return_note VALUES (?,?,?,?)",
                     [(n + 1, day(n, 3000), rnd.randint(1, 12), rnd.randint(1, 9)) for n in range(3000)])
    conn.executemany("INSERT INTO staff_cost VALUES (?,?,?,?)",
                     [(m * 12 + d, f"{2025 + m // 12}-{m % 12 + 1:02d}-01", d, rnd.randint(4000, 9000))
                      for m in range(14) for d in range(1, 13)])
    # a stock: one row per item and day, so only the newest day's rows may be added up, never the days
    conn.executemany("INSERT INTO stock_level VALUES (?,?,?)",
                     [(d.isoformat(), i, rnd.randint(5, 500)) for d in days for i in range(1, 41)])
    conn.commit()
    counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]  # noqa: S608 - fixed names
              for t in ("depot", "item", "shipment", "return_note", "staff_cost", "stock_level")}
    conn.close()
    return counts


def make_pack(folder: Path) -> None:
    """The domain pack an admin installs for this data (measure names only; no answers in it)."""
    folder.mkdir(parents=True, exist_ok=True)
    manifest = {"id": PACK_ID, "name": "Depot pack (invented)", "version": "1.0.0", "core_contract": ">=1.0 <2.0",
                "languages": {"ui": ["en"], "data": ["en"]}, "files": {"definitions": "definitions.yaml"}, "plugins": [],
                "golden_tests": {}}
    fields = {name: {"type": "amount", "unit": "count", "additivity": "additive"}
              for name in ("units", "charge_amount", "returned_units", "cost_amount")}
    fields["stock_units"] = {"type": "amount", "unit": "count", "additivity": "semi_additive:last"}
    kpis = [("TOTAL_UNITS", "total units", "count", "SUM(units)"),
            ("TOTAL_CHARGE", "total charge", "count", "SUM(charge_amount)"),
            ("AVG_CHARGE", "average charge", "currency", "SUM(charge_amount) / SUM(units)"),
            ("TOTAL_RETURNED", "total returned units", "count", "SUM(returned_units)"),
            ("TOTAL_STAFF_COST", "total staff cost", "count", "SUM(cost_amount)"),
            ("TOTAL_STOCK", "total stock", "count", "SUM(stock_units)")]
    definitions = {"pack": {"id": PACK_ID, "name": "Depot pack (invented)", "version": "1.0"}, "standard_fields": fields,
                   "time_grains": {}, "entities": {}, "relationships": [], "validation_rules": [],
                   "kpis": [{"id": i, "name": n, "unit": u, "formula": f} for i, n, u, f in kpis],
                   "answerable_metrics": [k[0] for k in kpis],
                   "glossary": [{"term": "zone", "kind": "dimension", "dimension": "zone_label"}],
                   "calendar": {"week_starts_on": "Monday"}, "answer_rules": {}}
    (folder / "manifest.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    (folder / "definitions.yaml").write_text(yaml.safe_dump(definitions, sort_keys=False), encoding="utf-8")


def admin_settings(database: Path, packs: Path) -> dict:
    """Settings WITH the source (ui_shots.py); the real start itself begins without one (`pack_settings`)."""
    return {"sources": {"sql_connections": [{"id": SOURCE_ID, "dialect": "sqlite", "server": "local", "database": str(database),
                                             "domain_pack": PACK_ID}]},
            **pack_settings(packs)}


def pack_settings(packs: Path) -> dict:
    return {"knowledge": {"domain_packs_folder": str(packs), "active_domain_pack": PACK_ID}}


def merge_into(target: dict, extra: dict) -> None:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            merge_into(target[key], value)
        else:
            target[key] = value


# ---- the question list, each with its own SQL ----------------------------------------------------------------------------------

_MARCH = "ship_date >= '2025-03-01' AND ship_date < '2025-04-01'"
QUESTIONS = (
    ("05-total-month", "total in one month", "What is total units in March 2025?",
     f"SELECT SUM(units) FROM shipment WHERE {_MARCH}"),
    ("06-breakdown", "breakdown by a dimension", "What is total units by zone in March 2025?",
     f"SELECT d.zone_label, SUM(s.units) FROM shipment s JOIN depot d ON d.depot_id = s.depot_id WHERE {_MARCH} "
     "GROUP BY d.zone_label ORDER BY d.zone_label"),
    ("07-ratio", "ratio of two measures", "What is average charge in March 2025?",
     f"SELECT CAST(SUM(charge_amount) AS REAL) / SUM(units) FROM shipment WHERE {_MARCH}"),
    ("08-latest-day", "latest day", "What is total units on the latest day?",
     "SELECT SUM(units) FROM shipment WHERE ship_date = (SELECT MAX(ship_date) FROM shipment)"),
    ("09-refused", "table without rights (must be refused)", "What is total staff cost in March 2025?",
     "SELECT SUM(cost_amount) FROM staff_cost WHERE cost_date >= '2025-03-01' AND cost_date < '2025-04-01'"),
    ("10-one-zone", "extra: one zone in one month", "What is total units for North in March 2025?",
     f"SELECT SUM(s.units) FROM shipment s JOIN depot d ON d.depot_id = s.depot_id WHERE d.zone_label = 'North' AND {_MARCH}"),
    ("11-second-fact", "extra: second fact table", "What is total returned units in March 2025?",
     "SELECT SUM(returned_units) FROM return_note WHERE return_date >= '2025-03-01' AND return_date < '2025-04-01'"),
    ("12-latest-short", "extra: latest, without the word day", "What is the latest total units?",
     "SELECT SUM(units) FROM shipment WHERE ship_date = (SELECT MAX(ship_date) FROM shipment)"),
    ("14-latest-stock", "stock: newest day only", "What is the latest total stock?",
     "SELECT SUM(stock_units) FROM stock_level WHERE level_date = (SELECT MAX(level_date) FROM stock_level)"),
)
_LATEST = ("08-latest-day", "12-latest-short", "14-latest-stock")  # the answer names the day of its number
_LATEST_DAY = "28 Feb 2026"
# "How I got this": question -> what the source line must name (measure, source, period)
_HOW = {"05-total-month": ("total units", "depot", "1 Mar 2025", "31 Mar 2025"),
        "07-ratio": ("average charge", "depot", "1 Mar 2025", "31 Mar 2025"),
        "14-latest-stock": ("total stock", "depot", _LATEST_DAY)}
_TAKEN = "shipment"  # the right the administrator takes away again
_NUMBER = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?(?![\w])")
_DATES = re.compile(r"\d{4}-\d{2}(?:-\d{2})?(?:T[\d:+.]*)?")


def numbers_in(text: str) -> list[str]:
    return [n.rstrip(",") for n in _NUMBER.findall(_DATES.sub(" ", text))]


def shows(text: str, value: object) -> bool:
    """The SQL value stands in the shown text, at the precision the text shows it."""
    want = Decimal(str(value))
    for found in numbers_in(text):
        shown = Decimal(found.replace(",", ""))
        step = Decimal(1).scaleb(shown.as_tuple().exponent)
        if shown == want or (step < 1 and abs(shown - want) <= step / 2):
            return True
    return False


# ---- the run ---------------------------------------------------------------------------------------------------------------------

class Run:
    def __init__(self, out: Path) -> None:
        self.out = out
        self.steps: list[dict] = []
        self.faults: list[dict] = []
        self.questions: list[dict] = []
        self.external: list[str] = []
        self.timing: dict[str, float] = {}

    def step(self, name: str, ok: bool, detail: str = "") -> bool:
        self.steps.append({"step": name, "works": bool(ok), "detail": redact(detail)})
        say(("WORKS " if ok else "FAILS ") + name + (" - " + detail if detail else ""))
        return bool(ok)

    def fault(self, step: str, what: str, where: str = "") -> None:
        self.faults.append({"step": step, "what": redact(what), "where": where})
        say(f"FAULT [{step}] {what} {where}")

    def crashed(self, step: str, exc: BaseException) -> None:
        frames = [f for f in traceback.extract_tb(exc.__traceback__) if "real_start" in f.filename or "autorag" in f.filename]
        frame = frames[-1] if frames else None
        where = f"{Path(frame.filename).name}:{frame.lineno}" if frame else ""
        self.fault(step, f"{type(exc).__name__}: {str(exc)[:600]}", where)
        self.step(step, False, type(exc).__name__)

    def write(self) -> None:
        body = {"steps": self.steps, "faults": self.faults, "questions": self.questions, "seconds": self.timing,
                "requests_to_other_hosts": sorted(set(self.external)), "language_model_in_answers": "no (the model is chosen and started; answers do not use it yet)"}
        (self.out / "results.json").write_text(redact(json.dumps(body, indent=2)), encoding="utf-8")


class App:
    """`python -m autorag.app_main` as its own process; output to a log file."""

    def __init__(self, log: Path, url: str, command: tuple[str, ...] = ("-m", "autorag.app_main")) -> None:
        self.log, self.url, self.proc, self.command = log, url, None, command

    def start(self, limit: float = 240.0) -> float:
        handle = self.log.open("ab")
        env = dict(os.environ, PYTHONPATH=str(REPO), PYTHONUNBUFFERED="1")
        began = time.monotonic()
        self.proc = subprocess.Popen([sys.executable, *self.command], cwd=REPO, env=env, stdout=handle,
                                     stderr=subprocess.STDOUT,
                                     creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        while time.monotonic() - began < limit:
            if self.proc.poll() is not None:
                raise RuntimeError(f"the app ended with code {self.proc.returncode} before it served a page")
            try:
                opener.open(self.url + "/login", timeout=2)
                return round(time.monotonic() - began, 2)
            except urllib.error.HTTPError:
                return round(time.monotonic() - began, 2)
            except OSError:
                time.sleep(0.2)
        raise RuntimeError("the app served no page in time")

    def kill(self) -> None:
        """The process is ended in the middle of whatever it does (power cut, task manager)."""
        self.proc.kill()
        self.proc.wait(20)

    def close(self, limit: float) -> float:
        """The person closes the app (Ctrl+Break in its window); returns the seconds until the process ended."""
        began = time.monotonic()
        os.kill(self.proc.pid, getattr(signal, "CTRL_BREAK_EVENT", signal.SIGTERM))
        self.proc.wait(limit)
        return round(time.monotonic() - began, 2)

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(20)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def add_plain_user(page, url: str, password: str, submit) -> None:
    """The administrator's own pages, as a person does it: role, user with a temporary password, then the table boxes."""
    page.goto(url + "/admin/users")
    page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
    role_form = "form[action='/admin/roles/create']"
    page.fill(role_form + " input[name=role]", ROLE)
    submit(page, role_form + " button[type=submit]")
    user_form = "form[action='/admin/users/create']"
    page.fill(user_form + " input[name=username]", PLAIN_USER)
    page.select_option(user_form + " select[name=role]", ROLE)
    page.fill(user_form + " input[name=temporary_password]", password)
    submit(page, user_form + " button[type=submit]")
    page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")  # roles are folded
    rights = page.locator("form[action='/admin/rights']").filter(has=page.locator(f"input[name=role][value='{ROLE}']"))
    for table in GRANTED:
        rights.locator(f"input[type=checkbox][name='r:{SOURCE_ID}/{table}']").check()
    with page.expect_navigation():
        rights.locator("button[type=submit]").click()
    page.wait_for_load_state("load")


def set_right(page, url: str, table: str, granted: bool) -> None:
    """The administrator ticks or clears one table box of the role and saves."""
    page.goto(url + "/admin/users")
    page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
    page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")  # roles are folded
    rights = page.locator("form[action='/admin/rights']").filter(has=page.locator(f"input[name=role][value='{ROLE}']"))
    box = rights.locator(f"input[type=checkbox][name='r:{SOURCE_ID}/{table}']")
    box.check() if granted else box.uncheck()
    with page.expect_navigation():
        rights.locator("button[type=submit]").click()
    page.wait_for_load_state("load")


def network_block() -> str:
    """The guard's own "last block" file of this run (address and port only); empty = it never stopped anything."""
    try:
        from autorag import app_main
        from autorag.engine.config import ConfigService

        svc = ConfigService()
        logs = app_main._under(app_main.app_root(svc), svc.load().get("logging.folder"))  # noqa: SLF001
        path = logs / str(svc.engine_setting("app_main", "egress_block_file"))
        return path.read_text(encoding="utf-8").strip()[:400] if path.exists() else ""
    except Exception as exc:  # noqa: BLE001
        return f"could not be read: {type(exc).__name__}"


MEASURED = (QUESTIONS[0][2], QUESTIONS[2][2], QUESTIONS[6][2], QUESTIONS[0][2])  # first after a start, then later ones


def measure(run: Run, work: Path, url: str, password: str) -> None:
    """Where the time of one answer goes (scripts/web/timed_app.py around the same app). Separate starts after the real
    run; it decides nothing about GREEN or RED. Four questions per start: the first one and three later ones."""
    from playwright.sync_api import sync_playwright

    results = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for label, mode, watchdog in (("timers only, watchdog on", "plain", "watchdog-on"),
                                      ("timers only, watchdog off", "plain", "watchdog-off"),
                                      ("profiler, watchdog on", "profile", "watchdog-on")):
            log = work / f"timing-{mode}-{watchdog}.jsonl"
            app = App(work / "measure.log", url, ("scripts/web/timed_app.py", str(log), mode, watchdog))
            entry = {"label": label, "questions": []}
            results.append(entry)
            try:
                app.start()
                context = browser.new_context()
                page = context.new_page()
                page.goto(url + "/login")
                page.fill("#username", PLAIN_USER)
                page.fill("#password", password)
                with page.expect_navigation():
                    page.click("form[action='/login'] button[type=submit]")
                for question in MEASURED:
                    began = time.monotonic()
                    page.goto(url + "/chat")
                    loaded = time.monotonic()
                    page.fill("#question", question)
                    clicked = time.monotonic()
                    with page.expect_response(lambda r: r.url.endswith("/ask") and r.request.method == "POST",
                                              timeout=120000):
                        page.click("form[action='/ask'] button[type=submit]")
                    answered = time.monotonic()
                    page.locator("#answer article").last.wait_for(timeout=30000)
                    entry["questions"].append({"question": question, "chat_page_load": round(loaded - began, 3),
                                               "click_to_response": round(answered - clicked, 3),
                                               "response_to_shown": round(time.monotonic() - answered, 3)})
                context.close()
            except Exception as exc:  # noqa: BLE001 - a measurement that fails is listed, never hidden
                entry["failed"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            finally:
                app.stop()
            if log.exists():
                entry["calls"] = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
            say(f"MEASURE {label}: {json.dumps(entry['questions'])} {entry.get('failed', '')}")
    (run.out / "timing.json").write_text(redact(json.dumps(results, indent=1)), encoding="utf-8")


# ---- the AI model on its page, with a real model ---------------------------------------------------------------------------------

LLAMA_ZIP_URL = "https://github.com/ggml-org/llama.cpp/releases/download/b13269/llama-b13269-bin-win-cpu-x64.zip"
LLAMA_ZIP_SHA256 = "a3e2427a5b3ad338328836e5a1567b3b93a0ac03a80551a3dc129255c45e5a8a"  # same pin as the loop-real workflow
MODEL_REPO = "Qwen/Qwen2.5-0.5B-Instruct-GGUF"  # the smallest model of the pinned list; size and SHA-256 come from that list


def fetch(url: str, target: Path, sha256: str) -> None:
    """Pinned download on the runner; a wrong checksum stops the run."""
    digest = hashlib.sha256()
    target.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=600) as source, target.open("wb") as out:  # noqa: S310 - fixed https address
        while chunk := source.read(1 << 20):
            digest.update(chunk)
            out.write(chunk)
    if digest.hexdigest().lower() != sha256.lower():
        raise RuntimeError(f"checksum of {target.name} does not match")


def stage_model(work: Path, models: Path) -> str:
    listed = json.loads((REPO / "autorag" / "manifests" / "offline_manifest.json").read_text(encoding="utf-8"))["assets"]
    model = next(a for a in listed if a["category"] == "gguf_model")
    name = Path(model["local_path"]).name
    fetch(f"https://huggingface.co/{MODEL_REPO}/resolve/{model['version']}/{name}", models / name, model["sha256"])
    archive = work / "llama.zip"
    fetch(LLAMA_ZIP_URL, archive, LLAMA_ZIP_SHA256)
    with zipfile.ZipFile(archive) as packed:
        packed.extractall(work / "llama")
    found = next((work / "llama").rglob("llama-server.exe"))
    shutil.copytree(found.parent, REPO / "autorag_staging" / "llama_cpp", dirs_exist_ok=True)
    return name


def servers() -> list:
    import psutil

    found = []
    for proc in psutil.process_iter(["name"]):
        if (proc.info["name"] or "").lower() == "llama-server.exe":
            found.append(proc)
    return found


def gone(limit: float = 20.0) -> bool:
    began = time.monotonic()
    while servers() and time.monotonic() - began < limit:
        time.sleep(0.5)
    return not servers()


def model_steps(run: Run, app: App, url: str, database: Path, work: Path, passwords: dict[str, str]) -> None:
    from playwright.sync_api import sync_playwright

    from autorag import app_main
    from autorag.engine.config import ConfigService

    svc = ConfigService()
    root = app_main.app_root(svc)
    models = root / str(svc.engine_setting("app_model", "model_folder"))
    name = stage_model(work, models)
    (models / "broken.gguf").write_bytes(b"this is not a model file" * 100)
    question, statement = QUESTIONS[0][2], QUESTIONS[0][3]
    with contextlib.closing(sqlite3.connect(database)) as conn:
        own = conn.execute(statement).fetchone()[0]

    app.start()
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        admin = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
        user = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()

        def sign_in_both() -> None:
            sign_in_on(admin, url, ADMIN_USER, passwords["admin"])
            sign_in_on(user, url, PLAIN_USER, passwords["chosen"])

        def page_text() -> str:
            admin.goto(url + "/admin/model")
            return admin.inner_text("body")

        def status() -> str:
            found = re.search(r"Status: ([^\n]+)", page_text())
            return found.group(1).strip() if found else ""

        def wait_status(want: str, limit: float, not_pid: int | None = None) -> str:
            began, seen = time.monotonic(), ""
            while time.monotonic() - began < limit:
                seen = status()
                if seen == want and (not_pid is None or any(s.pid != not_pid for s in servers())):
                    break
                time.sleep(1)
            return seen

        def number(label: str) -> None:
            user.goto(url + "/chat")
            user.fill("#question", question)
            user.click("form[action='/ask'] button[type=submit]")
            article = user.locator("#answer article").last
            article.wait_for(timeout=60000)
            run.step(label, shows(article.inner_text(), own), article.inner_text()[:200])

        def choose(file: str) -> float:
            admin.goto(url + "/admin/model")
            admin.select_option("select[name=model_file]", file)
            began = time.monotonic()
            with admin.expect_navigation(timeout=300000):
                admin.click("form[action='/admin/model/test'] button", timeout=300000)
            return round(time.monotonic() - began, 2)

        sign_in_both()
        admin.goto(url + "/admin")
        with admin.expect_navigation():
            admin.click("a[href='/admin/model']")
        body = admin.inner_text("body")
        pictures(run, admin, "M1-model-not-chosen")
        run.step("model page: reached by a click, nothing chosen", "Status: Not chosen" in body, body[:300])
        run.step("model page: company server locked, said plainly, no form",
                 text("UI-ADMIN-MODEL-COMPANY-LOCKED") in body and admin.locator("input[name=api_key], input[name=endpoint]").count() == 0)
        run.step("no model chosen: no model server runs", not servers())
        response = user.goto(url + "/chat")
        closed = user.locator("body").inner_text()
        run.step("before Publish, the user sees a calm closed-app page", response is not None and response.status == 503
                 and text("UI-PUBLISH-CLOSED") in closed and text("UI-LOGOUT") in user.content(), closed[:300])

        run.timing["model_test"] = choose(name)
        body = page_text()
        pictures(run, admin, "M2-model-ready")
        run.step("choose and Test: the model is ready", "Status: Ready" in body and name in body, body[body.find("Status:"):][:600])
        published = publish_test_app(svc)
        run.step("the tested installation opens through PublishState", published)
        running = servers()
        addresses = sorted({c.laddr.ip for s in running for c in s.net_connections(kind="inet")})
        run.step("one model server, its address is only 127.0.0.1", len(running) == 1 and addresses == ["127.0.0.1"],
                 f"processes={len(running)} addresses={addresses}")
        number("with the model ready the number answer is right")

        app.close(60)
        run.step("closing the app ends the model server", gone())
        app.start()
        sign_in_both()
        seen = wait_status("Ready", 180)
        pictures(run, admin, "M3-ready-after-restart")
        run.step("after a restart the model starts by itself", seen == "Ready" and len(servers()) == 1, seen)

        # a changed model file is not loaded by itself; the admin's next Test accepts it again
        app.close(60)
        model_file = models / name
        original_size = model_file.stat().st_size
        with model_file.open("ab") as handle:
            handle.write(b"x")
        app.start()
        sign_in_both()
        seen = wait_status("Failed", 180)
        body = page_text()
        pictures(run, admin, "M3b-changed-file")
        run.step("a changed model file is recognised: not loaded, said plainly, no model server",
                 seen == "Failed" and text("UI-ADMIN-MODEL-FILE-CHANGED") in body and not servers(), body[:500])
        with model_file.open("r+b") as handle:
            handle.truncate(original_size)
        choose(name)
        run.step("the file restored and tested again: ready", status() == "Ready" and len(servers()) == 1)

        before = [s.pid for s in servers()]
        choose("broken.gguf")
        body = admin.inner_text("body")
        pictures(run, admin, "M4-broken-file")
        run.step("a broken file: the model used before keeps running",
                 text("UI-ADMIN-MODEL-OLD-KEPT") in body and "Status: Ready" in body
                 and [s.pid for s in servers()] == before, f"before={before} now={[s.pid for s in servers()]} {body[:400]}")

        for attempt in range(1, int(svc.engine_setting("app_model", "restart_limit")) + 1):
            old = servers()[0]
            old.kill()
            old.wait(20)
            seen = wait_status("Ready", 180, not_pid=old.pid)
            run.step(f"model server killed ({attempt}): started again", seen == "Ready" and len(servers()) == 1, seen)
        servers()[0].kill()
        seen = wait_status("Failed", 60)
        time.sleep(5)
        body = page_text()
        pictures(run, admin, "M5-failed-after-kills")
        run.step("killed once more: failed with a plain reason, no further restart",
                 "Status: Failed" in body and text("UI-ADMIN-MODEL-CRASHED") in body and not servers(), body[:600])
        number("with the model failed the number answer is right")

        choose(name)
        run.step("choosing again makes the model ready", status() == "Ready" and len(servers()) == 1)
        app.kill()
        run.step("closing the app hard leaves no model server", gone(), str([s.pid for s in servers()]))
        log = root / str(svc.engine_setting("app_model", "log_file_name"))
        said = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        limit = int(svc.engine_setting("app_model", "log_limit_bytes"))
        run.step("the model server log is limited and holds no question",
                 bool(said) and log.stat().st_size <= limit and question not in said, f"{len(said)} characters")
        (run.out / "model-server.log").write_text(redact(said[-20000:]), encoding="utf-8")
        browser.close()


def main(out_dir: str) -> int:
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    run = Run(out)
    work = Path(tempfile.mkdtemp(prefix="realstart_", dir=os.environ.get("RUNNER_TEMP") or None))
    database = work / "depot.sqlite"
    log = work / "server.log"
    passwords = {key: "Aa1-" + secrets.token_urlsafe(18) for key in ("admin", "first", "chosen")}
    SECRETS.extend(passwords.values())
    app = None
    try:
        if os.environ.get("PRODUCT_REQUIREMENTS") == "failure":
            run.fault("install", "autorag/requirements-ci.txt alone does not install (--require-hashes: opentelemetry-api, needed by "
                      "fastapi, is not pinned); the job added scripts/web/requirements-real-start.txt", "autorag/requirements-ci.txt:10")
            run.step("the product's requirements install as they are", False)
        counts = make_database(database)
        make_pack(work / "packs" / PACK_ID)
        run.step("invented database", True, json.dumps(counts))
        with contextlib.closing(sqlite3.connect(database)) as conn:  # the connections between tables are to be found
            declared = [t for t in counts if conn.execute(f"PRAGMA foreign_key_list({t})").fetchall()]  # noqa: S608
        run.step("the database declares no link between tables", not declared, ", ".join(declared))

        settings = pack_settings(work / "packs")
        from autorag.engine.config import ConfigService

        from autorag import app_main

        cfg = write_settings(settings)
        url = f"http://127.0.0.1:{int(cfg.get('network.engine_port'))}"
        run.step("settings accepted, no data source in them", not cfg.get("sources.sql_connections"))

        token_file = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
        app = App(log, url)
        run.timing["first_start_without_source"] = app.start()
        run.step("app starts and serves a page", True, f"{run.timing['first_start_without_source']} s")
        browse(run, app, url, database, token_file, passwords)
        app.stop()
        run.timing["second_start_without_build"] = app.start()
        app.stop()
        # OWN-28: ask back in the started app, on the demo's shop data in an app data folder of its own (same artifact)
        asked_back = subprocess.run([sys.executable, str(REPO / "scripts" / "demo" / "askback_real.py"), str(out / "askback")],
                                    cwd=REPO, timeout=900, env=dict(os.environ, PYTHONPATH=str(REPO), PYTHONUTF8="1"))
        run.step("ask back in the started app (20 demo questions and the owner's cases)", asked_back.returncode == 0)
        # run-columns: use / keep hidden on the Confirm data page, no pack (its own app data folder and database)
        columns = subprocess.run([sys.executable, str(REPO / "scripts" / "web" / "columns_real.py"), str(out / "columns")],
                                 cwd=REPO, timeout=900, env=dict(os.environ, PYTHONPATH=str(REPO), PYTHONUTF8="1"))
        run.step("confirm data: hide and show a column, other words, no pack", columns.returncode == 0)
        # core2: links confirmed through the page and the clicks to the first right answer, on chinook and on 60 columns
        linked = subprocess.run([sys.executable, str(REPO / "scripts" / "web" / "links_real.py"), str(out / "links")],
                                cwd=REPO, timeout=900, env=dict(os.environ, PYTHONPATH=str(REPO), PYTHONUTF8="1"))
        run.step("confirm data: the links between tables, at most 25 clicks to the first right answer", linked.returncode == 0)
        try:
            measure(run, work, url, passwords["chosen"])
        except Exception as exc:  # noqa: BLE001
            say(f"MEASURE failed: {type(exc).__name__}: {str(exc)[:300]}")
        for part, call in (("AI model", lambda: model_steps(run, app, url, database, work, passwords)),
                           ("remove the connection", lambda: remove_connection(run, app, url, passwords)),
                           ("kill during the first build", lambda: kill_first_build(run, app, url, database, work, settings))):
            try:
                call()
            except Exception as exc:  # noqa: BLE001
                run.crashed(part, exc)
            finally:
                app.stop()
    except Exception as exc:  # noqa: BLE001 - every fault is listed, none hidden
        run.crashed("run", exc)
    finally:
        if app is not None:
            app.stop()
        text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        held = dict(passwords, token=SECRETS[3] if len(SECRETS) > 3 else "")
        leaked = [name for name, value in held.items() if value and value in text]
        if leaked:
            run.fault("server log", "the raw server log held: " + ", ".join(leaked))
        run.step("server log holds no token or password", not leaked)
        blocked = network_block()
        if blocked:
            run.fault("network guard", "the app's network guard recorded a block: " + blocked, "autorag/engine/egress_guard.py")
        run.step("the network guard stopped nothing", not blocked, blocked)
        (out / "server.log").write_text(redact(text), encoding="utf-8")
        for line in redact(text).splitlines()[-60:]:
            print("  log| " + line)
        run.write()
    works = all(s["works"] for s in run.steps) and bool(run.questions) and all(q["equal"] for q in run.questions)
    say("RESULT " + ("GREEN" if works else "RED"))
    return 0 if works else 1


# ---- the daily update on its page ------------------------------------------------------------------------------------------------

def daily_update(run: Run, app: App, url: str, database: Path, work: Path, page, user, passwords: dict[str, str],
                 sign_in, ask, sql) -> None:
    """Every number is compared with own SQL after the change; the person only presses the button and waits."""
    flag = work / "slow_update_seconds"
    question, statement = QUESTIONS[0][2], QUESTIONS[0][3]
    march = "SELECT shipment_id FROM shipment WHERE " + _MARCH + " ORDER BY shipment_id LIMIT 1"

    def change(*statements: str) -> None:
        with contextlib.closing(sqlite3.connect(database)) as conn, conn:
            for one in statements:
                conn.execute(one)

    def raise_units(by: int) -> None:
        change(f"UPDATE shipment SET units = units + {by} WHERE shipment_id = ({march})")

    def update_page() -> str:
        page.goto(url + "/admin/update")
        return page.inner_text("body")

    def rows() -> int:
        return page.locator("#update-panel tbody tr").count()

    def first_row() -> list[str]:
        cells = page.locator("#update-panel tbody tr").first.locator("td")
        return [(cells.nth(i).text_content() or "").strip() for i in range(cells.count())]

    def wait_row(before: int, name: str, limit: float) -> list[str]:
        """The page polls by itself; loaded again by hand only to tell "no run" from "page does not show it"."""
        began = time.monotonic()
        while time.monotonic() - began < limit:
            try:
                if rows() > before and first_row():
                    break
            except Exception:  # noqa: BLE001 - the panel is being replaced
                pass
            time.sleep(1)
        else:
            update_page()
            if rows() > before:
                run.fault(name, "the run ended but the page did not show it by itself; loaded again by hand")
        run.timing[name] = round(time.monotonic() - began, 2)
        headings = page.locator("h1").count()
        if headings != 1:
            run.fault(name, f"after the page refreshed itself it holds {headings} headings", "autorag/ui/update_pages.py")
        return first_row() if rows() > before else []

    def press_update() -> int:
        update_page()
        before = rows()
        press(page, "form[action='/admin/update/run'] button")
        return before

    def wait_running() -> bool:
        for _ in range(20):
            if "An update is running" in update_page():
                return True
            time.sleep(0.5)
        return False

    def same(label: str, picture: str = "") -> float:
        began = time.monotonic()
        got = ask(user, question)
        took = round(time.monotonic() - began, 2)
        if picture:
            pictures(run, user, picture)
        own = sql(statement)[0][0]
        run.step(label, not got["card"] and not got["message_id"] and shows(got["answer"], own),
                 f"shown={got['answer']!r} id={got['message_id']} own={own} after {took} s")
        return took

    def data_line() -> str:
        found = re.search(r"Answers currently use the last good data[^\n]*", update_page())
        return found.group(0) if found else ""

    def succeeded(row: list[str]) -> bool:
        return bool(row) and row[0] == text("UI-ADMIN-UPDATE-OK")

    app.close(60)
    app.command = ("scripts/web/slow_update_app.py", str(flag))
    app.start()
    sign_in(page, ADMIN_USER, passwords["admin"])
    sign_in(user, PLAIN_USER, passwords["chosen"])

    # 1 a changed row and a new column, then "Update now"
    old = sql(statement)[0][0]
    change("ALTER TABLE shipment ADD COLUMN pallet_count INTEGER", "UPDATE shipment SET pallet_count = shipment_id % 5 + 1")
    raise_units(1000)
    update_page()
    pictures(run, page, "90-update-normal")
    row = wait_row(press_update(), "91-update-now", 90)
    run.step("Update now ends with a successful run", succeeded(row), " | ".join(row))
    run.step("the run names the changed table",
             len(row) > 3 and "shipment" in row[3].split(text("UI-ADMIN-UPDATE-TABLES-CHANGED"))[-1], " | ".join(row[3:]))
    pictures(run, page, "91-update-done")
    run.step("the data really changed", sql(statement)[0][0] != old)
    same("after Update now the new value is answered", "92-answer-after-update")

    # 1b the new column waits under "Confirm data"; a question back ("Do you mean") and its click
    body = update_page()
    offered = text("UI-ADMIN-UPDATE-NEW-COLUMNS").format(count=1)
    run.step("the update page says one new column waits", offered in body, body[:400])
    if offered in body:
        press(page, "#update-panel a[href='/admin/data']")
        page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        pictures(run, page, "92b-confirm-new-column")
        run.step("Confirm data lists the new column", "pallet_count" in page.inner_text("body"))
        press(page, "form[action='/admin/data/confirm'] button")
        run.step("after the confirmation nothing new waits", offered not in update_page())
        same("after the confirmation the number is answered")
    ask(user, question.rstrip("?") + " excluding damaged?")
    choices = user.locator("#answer article").last.locator(".choices button")
    shown = user.locator("#answer article").last.inner_text()
    pictures(run, user, "92c-do-you-mean")
    run.step("a word that leaves something out is named and gets no number",
             "excluding" in shown and "Do you mean" not in shown and choices.count() == 0, shown[:300])

    # 2 the daily time, a minute ahead: nobody presses anything
    raise_units(500)
    now = dt.datetime.now()
    due = (now + dt.timedelta(minutes=1)).replace(second=0, microsecond=0)
    if (due - now).total_seconds() < 20:
        due += dt.timedelta(minutes=1)
    update_page()
    page.fill("#daily-time", due.strftime("%H:%M"))
    press(page, "form[action='/admin/update/schedule'] button:not([name=reset])")
    update_page()
    run.step("the new daily time is shown", page.input_value("#daily-time") == due.strftime("%H:%M"), page.input_value("#daily-time"))
    row = wait_row(rows(), "93-daily-run", (due - dt.datetime.now()).total_seconds() + 90)
    run.step("the daily update runs by itself", succeeded(row) and row[2] == text("UI-ADMIN-UPDATE-TRIGGER-DAILY"), " | ".join(row))
    pictures(run, page, "93-daily-run")
    same("after the daily run the new value is answered")

    # 3 a question while a slowed-down update runs
    flag.write_text("45", encoding="utf-8")
    raise_units(300)
    before = press_update()
    running = wait_running()
    pictures(run, page, "94-update-running")
    run.step("the page says that an update is running", running)
    took = same("a question during a slow update gives the right number", "95-question-during-update")
    still = "An update is running" in update_page()
    run.step("the answer did not wait for the update", still and took < 30, f"update still running={still}, answer {took} s")
    row = wait_row(before, "96-slow-update-end", 120)
    run.step("the slow update ends with a successful run", succeeded(row), " | ".join(row))
    flag.unlink()

    # 4 the database file is gone, then back
    away = database.with_suffix(".away")
    held = sql(statement)[0][0]
    database.rename(away)
    try:
        row = wait_row(press_update(), "97-file-gone", 90)
        body = update_page()
        pictures(run, page, "97-update-failed")
        run.step("without the database file the update fails", bool(row) and row[0].startswith(text("UI-ADMIN-UPDATE-ERROR")), " | ".join(row))
        run.step("the page gives the true reason", text("UI-ADMIN-UPDATE-REASON-DATABASE") in body, body[:400])
        got = ask(user, question)
        pictures(run, user, "98-question-without-file")
        run.step("without the database file no number is shown", not shows(got["all"], held), got["answer"][:200])
    finally:
        away.rename(database)
    row = wait_row(press_update(), "99-file-back", 90)
    run.step("with the file back the next try succeeds", succeeded(row), " | ".join(row))
    update_page()
    run.step("the failure is gone from the page", page.locator(".error-card").count() == 0)
    same("with the file back the right number is answered")

    # 5 the process is killed in the middle of an update
    line = data_line()
    flag.write_text("60", encoding="utf-8")
    raise_units(200)
    press_update()
    running = wait_running()
    app.kill()
    flag.unlink()
    run.step("the process was killed while an update ran", running)
    app.start()
    sign_in(page, ADMIN_USER, passwords["admin"])
    sign_in(user, PLAIN_USER, passwords["chosen"])
    again = data_line()
    pictures(run, page, "99b-page-after-killed-update")
    run.step("after a killed update the old state is in use and nothing is left running",
             bool(line) and again == line and "An update is running" not in page.inner_text("body"), f"before={line!r} after={again!r}")
    same("after a killed update no wrong number is shown", "99c-answer-after-killed-update")
    row = wait_row(press_update(), "99d-update-after-kill", 90)
    run.step("after a killed update the next update succeeds", succeeded(row), " | ".join(row))

    # 6 a right taken away after all of this
    set_right(page, url, _TAKEN, False)
    got = ask(user, question)
    pictures(run, user, "99e-right-taken-away")
    run.step("a right taken away refuses after the updates",
             got["status"] == 200 and bool(got["message_id"]) and not shows(got["all"], sql(statement)[0][0]), got["answer"][:200])
    set_right(page, url, _TAKEN, True)


# ---- the data source, set up on the administrator's page -----------------------------------------------------------------------

_STRINGS: dict[str, str] = {}


def text(key: str) -> str:
    if not _STRINGS:
        _STRINGS.update(yaml.safe_load((REPO / "autorag" / "ui" / "strings.proposal.yaml").read_text(encoding="utf-8")))
    return str(_STRINGS[key])


def write_settings(settings: dict):
    """The admin's settings file of this install (app data folder of the current LOCALAPPDATA)."""
    from autorag import app_main
    from autorag.engine.config import ConfigService

    path = app_main.settings_path(None, ConfigService())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(settings), encoding="utf-8")
    return ConfigService(user_config_path=path).load()  # refused settings stop here with their message id


def app_folder(setting_of_cfg: str = "", engine_setting: str = "") -> Path:
    from autorag import app_main
    from autorag.engine.config import ConfigService

    svc = ConfigService()
    value = svc.load().get(setting_of_cfg) if setting_of_cfg else svc.engine_setting("app_main", engine_setting)
    return app_main._under(app_main.app_root(svc), value)  # noqa: SLF001


def build_state() -> dict:
    from autorag.engine import knowledge_build as kb

    try:
        return json.loads((app_folder("knowledge.store_folder") / kb.BUILD_STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def pictures(run: Run, page, name: str) -> None:
    """The same page as a person sees it on a computer and on a narrow screen."""
    try:
        for width in (1100, 360):
            page.set_viewport_size({"width": width, "height": 800})
            page.screenshot(path=str(run.out / f"{name}-{width}.png"), full_page=True)
        page.set_viewport_size({"width": 1100, "height": 800})
    except Exception as exc:  # noqa: BLE001
        run.fault(name, f"no picture: {type(exc).__name__}")


def press(page, selector: str) -> None:
    with page.expect_navigation():
        page.click(selector)
    page.wait_for_load_state("load")


def sign_in_on(page, url: str, user: str, password: str) -> None:
    page.goto(url + "/login")
    page.fill("#username", user)
    page.fill("#password", password)
    press(page, "form[action='/login'] button[type=submit]")


def fill_connection(page, url: str, name: str, database: Path) -> None:
    page.goto(url + "/admin/sources")
    if page.locator("a[href*='add=1']").count():  # a connection exists: the empty forms are behind "Add"
        press(page, "a[href*='add=1']")
    if page.locator("a[href*='kind=database']").count():
        press(page, "a[href*='kind=database']")
    press(page, "a[href*='kind=sqlite']")  # the type first, then only its form
    page.fill("#sqlite-name", name)
    page.fill("#sqlite-database", str(database))
    press(page, "#sqlite-source-form button[type=submit]")


def connect_and_choose(run: Run, page, url: str, database: Path, tag: str) -> None:
    page.goto(url + "/admin/sources")
    pictures(run, page, tag + "-1-no-connection")
    press(page, ".help-link a")  # the "?" of an admin page leads to its own section of the manual
    pictures(run, page, tag + "-0-help-from-data-sources")
    wide = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
    run.step(tag + " the help link opens the section of this page",
             page.url.endswith("/help#connect-data") and page.locator("section#connect-data h2").is_visible(), page.url)
    run.step(tag + " the manual page does not scroll sideways", wide <= 0, str(wide))
    page.goto(url + "/admin/sources")
    run.step(tag + " the page asks for a data type first", text("UI-SOURCE-CHOOSE-DATA") in page.inner_text("body"))
    run.step(tag + " no form before a type is chosen", page.locator("#sql-source-form, #sqlite-source-form").count() == 0)
    press(page, "a[href*='kind=database']")
    press(page, "a[href*='kind=sql_server']")
    pictures(run, page, tag + "-1b-sql-server-chosen")
    run.step(tag + " SQL Server is locked and says so before any form",
             text("UI-SOURCE-SQL-LOCKED") in page.inner_text("body") and page.locator("#sql-source-form").count() == 0)
    fill_connection(page, url, SOURCE_ID, database)
    pictures(run, page, tag + "-2-test-and-save")
    run.step(tag + " Test and save", text("UI-SOURCE-TEST-OK") in page.inner_text("body"), page.url)
    page.goto(url + "/admin/sources?select=all")
    chosen = page.locator("form[action='/admin/sources/choice'] input[type=checkbox]:checked").count()
    press(page, "form[action='/admin/sources/choice'] button")
    pictures(run, page, tag + "-3-tables-chosen")
    run.step(tag + " choose tables and save", chosen == 6, f"{chosen} tables checked")
    page.goto(url + "/admin/sources")
    assign = page.locator("form[action='/admin/sources/pack'] select")
    if assign.count():  # the pack run: the administrator assigns the industry pack to this database
        page.locator(".source-options > summary").click()
        assign.first.select_option(PACK_ID)
        press(page, "form[action='/admin/sources/pack'] button")
        run.step(tag + " the industry pack is assigned to this database", assign.first.input_value() == PACK_ID)


def press_build(page, url: str) -> None:
    page.goto(url + "/admin/sources")
    choice = "form[action='/admin/sources/choice'] button"
    if not page.locator(choice).count() and page.locator('a[href*="edit_tables=1"]').count():
        page.goto(url + "/admin/sources?edit_tables=1")
    if page.locator(choice).count():
        page.goto(url + "/admin/sources?select=all")
        press(page, choice)
    press(page, 'a[href="/admin/data"].source-primary')
    press(page, "form[action='/admin/sources/storage-consent'] button, form[action='/admin/sources/build'] button")


def wait_build(run: Run, page, url: str, name: str, limit: float = 300.0) -> str:
    """The person only waits: the page itself must show the end. Returns the stored state."""
    began = time.monotonic()
    ends = tuple(text(k) for k in ("UI-SOURCE-BUILD-READY", "UI-SOURCE-BUILD-STOPPED", "UI-SOURCE-BUILD-FAILED"))
    seen = ""
    while time.monotonic() - began < limit:
        try:
            seen = page.locator("#source-build-progress").inner_text(timeout=2000)
        except Exception:  # noqa: BLE001 - the page is loading again
            seen = ""
        if any(end in seen for end in ends):
            break
        if build_state().get("state") != "running" and time.monotonic() - began > 30:
            run.fault(name, "the build ended but the page did not show it by itself; loaded again by hand")
            page.goto(url + "/admin/data")
            break
        time.sleep(0.5)
    run.timing[name] = round(time.monotonic() - began, 2)
    pictures(run, page, name)
    return str(build_state().get("state"))


def remove_connection(run: Run, app: App, url: str, passwords: dict[str, str]) -> None:
    from playwright.sync_api import sync_playwright

    app.start()
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        admin = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
        sign_in_on(admin, url, ADMIN_USER, passwords["admin"])
        admin.goto(url + "/admin/sources")
        admin.locator(".source-options > summary").click()
        form = "form[action='/admin/sources/remove']"
        admin.check(form + " input[name=confirmed]")
        press(admin, form + " button")
        pictures(run, admin, "70-connection-removed")
        run.step("remove the connection", text("UI-SOURCE-TABLES-NEED-CONNECTION") in admin.inner_text("body"), admin.url)
        admin.goto(url + "/admin/update")
        pictures(run, admin, "70b-update-page-without-source")
        run.step("after removal the update page asks for a source and offers no update",
                 text("UI-ADMIN-UPDATE-NO-SOURCE") in admin.inner_text("body")
                 and admin.locator("form[action='/admin/update/run']").count() == 0, admin.inner_text("body")[:200])
        user = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
        sign_in_on(user, url, PLAIN_USER, passwords["chosen"])
        user.goto(url + "/chat")
        user.fill("#question", QUESTIONS[0][2])
        user.click("form[action='/ask'] button[type=submit]")
        article = user.locator("#answer article").last
        article.wait_for(timeout=60000)
        pictures(run, user, "71-question-after-removal")
        run.step("after removal a question says that no source is connected",
                 text("UI-NO-DATA") in article.inner_text(), article.inner_text()[:200])
        browser.close()


def kill_first_build(run: Run, app: App, url: str, database: Path, work: Path, settings: dict) -> None:
    """A new install; the process is killed during its very first build."""
    from playwright.sync_api import sync_playwright

    from autorag import app_main
    from autorag.engine.config import ConfigService

    old = os.environ.get("LOCALAPPDATA", "")
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(old) / "ms-playwright"))  # the browsers stay where they are
    os.environ["LOCALAPPDATA"] = str(work / "second-install")
    try:
        write_settings(settings)
        password = "Aa1-" + secrets.token_urlsafe(18)
        SECRETS.append(password)
        app.start()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
            token_file = app_main.app_root(ConfigService()) / str(
                ConfigService().engine_setting("app_main", "first_admin_token_file"))
            page.goto(url + "/first-run")
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            SECRETS.append(token)
            page.fill("#setup_code", token)
            page.fill("#username", ADMIN_USER)
            page.fill("#password", password)
            page.fill("#confirm", password)
            press(page, "form[action='/first-run'] button[type=submit]")
            sign_in_on(page, url, ADMIN_USER, password)
            connect_and_choose(run, page, url, database, "80")
            press_build(page, url)
            caught = build_state().get("state") == "running"
            app.kill()
            run.step("first build: the process was killed while it ran", caught, str(build_state().get("step")))
            app.start()
            page = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
            sign_in_on(page, url, ADMIN_USER, password)
            page.goto(url + "/chat")
            page.fill("#question", QUESTIONS[0][2])
            page.click("form[action='/ask'] button[type=submit]")
            article = page.locator("#answer article").last
            article.wait_for(timeout=60000)
            pictures(run, page, "81-question-after-killed-first-build")
            run.step("after a killed first build a question says that no source is connected",
                     text("UI-NO-DATA") in article.inner_text(), article.inner_text()[:200])
            page.goto(url + "/admin/sources")
            pictures(run, page, "82-page-after-killed-first-build")
            app.stop()
            browser.close()
    finally:
        os.environ["LOCALAPPDATA"] = old


def browse(run: Run, app: App, url: str, database: Path, token_file: Path, passwords: dict[str, str]) -> None:
    from playwright.sync_api import sync_playwright
    from autorag.engine.config import ConfigService

    def watch(page) -> None:
        def on_request(req) -> None:
            parts = urlsplit(req.url)
            if parts.scheme in ("http", "https", "ws", "wss") and parts.hostname != "127.0.0.1":
                run.external.append(req.url)
        page.on("request", on_request)

        def on_response(resp) -> None:
            if resp.status >= 400:
                say(f"HTTP {resp.status} {resp.request.method} {resp.url}")
        page.on("response", on_response)

    def shot(page, name: str) -> None:
        pictures(run, page, name)

    def submit(page, selector: str) -> None:
        with page.expect_navigation():
            page.click(selector)
        page.wait_for_load_state("load")

    def sign_in(page, user: str, password: str) -> None:
        page.goto(url + "/login")
        page.fill("#username", user)
        page.fill("#password", password)
        submit(page, "form[action='/login'] button[type=submit]")

    def ask(page, question: str) -> dict:
        page.goto(url + "/chat")
        page.fill("#question", question)
        began = time.monotonic()
        with page.expect_response(lambda r: r.url.endswith("/ask") and r.request.method == "POST", timeout=90000) as waited:
            page.click("form[action='/ask'] button[type=submit]")
        status = waited.value.status
        article = page.locator("#answer article").last
        try:
            article.wait_for(timeout=15000)
        except Exception:  # noqa: BLE001 - an error card has no article
            return {"status": status, "answer": page.locator("body").inner_text()[:400], "message_id": "", "all": page.content(),
                    "seconds": round(time.monotonic() - began, 2), "card": True, "full": ""}
        seconds = round(time.monotonic() - began, 2)
        ident = article.locator(".message-id code")  # inside a folded block: read the text, not what is painted
        whole = article.inner_text()
        full = article.text_content()  # folded parts included
        return {"status": status, "answer": article.locator(".answer-text, .answer-table").first.inner_text(), "seconds": seconds, "card": False,
                "message_id": ident.text_content().strip() if ident.count() else "", "all": whole.split("\n", 1)[-1],
                "full": full}

    def sql(statement: str) -> list[tuple]:
        with contextlib.closing(sqlite3.connect(database)) as conn:  # `with connect()` alone never closes
            return conn.execute(statement).fetchall()

    def record(name: str, kind: str, question: str, statement: str, got: dict, equal: bool, note: str = "") -> None:
        rows = sql(statement)
        own = rows[0][0] if len(rows) == 1 and len(rows[0]) == 1 else dict(rows)
        run.questions.append({"picture": name, "kind": kind, "question": question, "shown_answer": redact(got["answer"]),
                              "message_id": got["message_id"], "http": got["status"], "own_sql": statement, "own_value": own,
                              "equal": bool(equal), "seconds": got["seconds"], "note": note})
        run.step(f"question: {kind}", equal, f"shown={got['answer']!r} id={got['message_id']} own={own}")

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        admin_context = browser.new_context(viewport={"width": 1100, "height": 800})
        page = admin_context.new_page()
        watch(page)
        current = page
        step = "first-run page"
        try:
            response = page.goto(url + "/")
            status = response.status if response else 0
            if status >= 400:
                shot(page, "00-root-address")
                run.step("the plain address opens a page", False, f"HTTP {status} on /")
                run.fault("first start", f"opening {url} (as the start steps say) answers HTTP {status}; there is no route for /",
                          "autorag/ui/server.py:352")
                page.goto(url + "/login")
            else:
                run.step("the plain address opens a page", True)
            opened = page.url.endswith("/first-run")
            shot(page, "01-first-run")
            run.step(step, opened, page.url)

            step = "create first administrator"
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            SECRETS.append(token)
            page.fill("#setup_code", token)
            page.fill("#username", ADMIN_USER)
            page.fill("#password", passwords["admin"])
            page.fill("#confirm", passwords["admin"])
            submit(page, "form[action='/first-run'] button[type=submit]")
            run.step(step, page.url.endswith("/login"), page.url)
            run.step("token file removed after use", not token_file.exists())

            step = "administrator sign-in"
            sign_in(page, ADMIN_USER, passwords["admin"])
            if "/password-change" in page.url:
                run.fault(step, "the first administrator is asked to change the password just chosen")
            shot(page, "02-admin-signed-in")
            run.step(step, page.url.endswith("/chat"), page.url)
        except Exception as exc:  # noqa: BLE001
            shot(current, "error-" + step.replace(" ", "-"))
            run.crashed(step, exc)

        step = "connect, choose tables, build"
        try:
            page.goto(url + "/chat")
            pictures(run, page, "15-chat-without-database")
            run.step("without a database the chat says so and links the admin to the sources page",
                     text("UI-NO-DATA") in page.inner_text("body") and page.locator("a[href='/admin/sources']").count() == 1)
            got = ask(page, QUESTIONS[0][2])
            run.step("without a source no number is shown", not shows(got["all"], sql(QUESTIONS[0][3])[0][0]), got["answer"][:200])
            connect_and_choose(run, page, url, database, "20")
            press_build(page, url)
            pictures(run, page, "21-build-running")
            state = wait_build(run, page, url, "22-build-first")
            run.step("first build ends ready", state == "ready", f"{state} in {run.timing['22-build-first']} s")
        except Exception as exc:  # noqa: BLE001
            shot(current, "error-" + step.replace(" ", "-"))
            run.crashed(step, exc)

        user_context = browser.new_context(viewport={"width": 1100, "height": 800})
        user = user_context.new_page()
        watch(user)
        step = "create normal user and grant rights"
        try:
            add_plain_user(page, url, passwords["first"], submit)
            shot(page, "02b-admin-users")
            run.step(step, page.url.endswith("/admin/users") and PLAIN_USER in page.inner_text("table"),
                     "on the admin pages: " + ", ".join(GRANTED))
            step = "normal user sign-in and password change"
            sign_in(user, PLAIN_USER, passwords["first"])
            shot(user, "03-password-change")
            run.step("password change is asked at first sign-in", "/password-change" in user.url, user.url)
            user.fill("#current_password", passwords["first"])
            user.fill("#password", passwords["chosen"])
            user.fill("#confirm", passwords["chosen"])
            submit(user, "form[action='/password-change'] button[type=submit]")
            note = user.url
            if "/login" in user.url:  # the change ends every session: the page says so, then sign in again as a person would
                shot(user, "03b-after-password-change")
                said = user.inner_text("body")
                run.step("the sign-in page says the password was changed", "Your password was changed." in said, said[:200])
                sign_in(user, PLAIN_USER, passwords["chosen"])
                note = "signed in again with the new password, then " + user.url
            run.step(step, user.url.endswith("/chat"), note)
        except Exception as exc:  # noqa: BLE001
            shot(user, "error-" + step.replace(" ", "-"))
            run.crashed(step, exc)

        step = "before Publish the user gets the calm closed-app page"
        try:
            response = user.goto(url + "/chat")
            shot(user, "04-before-review-refused")
            body = user.locator("body").inner_text()
            run.step(step, response is not None and response.status == 503 and text("UI-PUBLISH-CLOSED") in body
                     and text("UI-LOGOUT") in user.content(), f"http={response.status if response else ''} text={body[:300]!r}")
        except Exception as exc:  # noqa: BLE001
            shot(user, "error-before-review")
            run.crashed(step, exc)

        step = "review confirmed by a click on Confirm data"
        try:
            page.goto(url + "/admin/sources")
            submit(page, "a[href='/admin/data']")
            pictures(run, page, "04b-confirm-data")
            if page.locator("form[action='/admin/data/confirm'] button").count():
                submit(page, "form[action='/admin/data/confirm'] button")
            submit(page, "form[action='/admin/data/recommended'] button")
            pictures(run, page, "04c-data-confirmed")
            run.step(step, text("UI-ADMIN-DATA-NOTHING") in page.inner_text("body"), page.inner_text("body")[:300])
        except Exception as exc:  # noqa: BLE001
            shot(page, "error-confirm-data")
            run.crashed(step, exc)

        published = publish_test_app(ConfigService())
        run.step("the script opens through PublishState after the recorded review", published)

        for name, kind, question, statement in QUESTIONS:
            try:
                got = ask(user, question)
                shot(user, name)
                rows = sql(statement)
                note = ""
                if name == "09-refused":
                    # the reply may repeat the person's own words, never a name of ours (PM ruling words p3)
                    named = [n for n in FORBIDDEN_NAMES if n in got["all"].lower()]
                    equal = got["status"] == 200 and not got["card"] and bool(got["message_id"]) and not named \
                        and not shows(got["all"], rows[0][0])
                    note = "refused without naming the table" if equal else f"named: {named}"
                elif name == "06-breakdown":
                    equal = all(zone in got["all"] and shows(got["all"], value) for zone, value in rows)
                else:
                    equal = not got["card"] and not got["message_id"] and shows(got["answer"], rows[0][0])
                    if equal and name in _LATEST and _LATEST_DAY not in got["full"]:
                        equal, note = False, "the day of the latest value is not named"
                    if not equal and name in ("08-latest-day", "12-latest-short") and shows(got["answer"], sql("SELECT SUM(units) FROM shipment")[0][0]):
                        note = "WRONG NUMBER: shows the total of ALL days as the latest day"
                        run.fault("question: latest day", note, "autorag/engine/answer_engine.py:862")
                record(name, kind, question, statement, got, equal, note)
                if name in _HOW:
                    how = user.locator("#answer article").last.locator("details").filter(has_text="How I got this").first
                    how.locator("summary").click()
                    said = how.inner_text()
                    shot(user, name + "-how")
                    run.step(f"how I got this: {kind}", all(word.lower() in said.lower() for word in _HOW[name]), said[:400])
            except Exception as exc:  # noqa: BLE001
                shot(user, name)
                run.crashed(f"question: {kind}", exc)

        step = "a right taken away refuses the user"
        try:
            name, kind, question, statement = QUESTIONS[0]
            set_right(page, url, _TAKEN, False)
            shot(page, "15-right-taken-away")
            got = ask(user, question)
            shot(user, "16-user-refused")
            own = sql(statement)[0][0]
            run.step(step, got["status"] == 200 and not got["card"] and bool(got["message_id"]) and not shows(got["all"], own),
                     f"http={got['status']} id={got['message_id']} text={got['answer']!r}")
            set_right(page, url, _TAKEN, True)  # the timings after the restart ask the same question
        except Exception as exc:  # noqa: BLE001
            shot(user, "error-right-taken-away")
            run.crashed(step, exc)

        try:
            user.goto(url + "/status")
            shot(user, "13-status")
        except Exception as exc:  # noqa: BLE001
            run.crashed("status page", exc)

        name0, kind0, question0, statement0 = QUESTIONS[0]

        def same_number(label: str, picture: str, who) -> None:
            got = ask(who, question0)
            pictures(run, who, picture)
            own = sql(statement0)[0][0]
            run.step(label, not got["card"] and not got["message_id"] and shows(got["answer"], own),
                     f"shown={got['answer']!r} id={got['message_id']} own={own}")

        step = "question while a second build runs"
        try:
            press_build(page, url)
            before = build_state().get("state")
            got_at_start = time.monotonic()
            same_number("a question of another user during a build gives the old number", "30-question-during-build", user)
            run.step("the build was still running when the question was asked", before == "running",
                     f"state={before}, answer took {round(time.monotonic() - got_at_start, 2)} s")
            state = wait_build(run, page, url, "31-build-second")
            run.step("second build ends ready", state == "ready", state)
            same_number("after the second build the number is the same", "32-after-second-build", user)
        except Exception as exc:  # noqa: BLE001
            shot(user, "error-second-build")
            run.crashed(step, exc)

        step = "stop a build"
        try:
            press_build(page, url)
            pictures(run, page, "40-build-running-stop-button")
            press(page, "form[action='/admin/sources/stop'] button")
            state = wait_build(run, page, url, "41-build-stopped")
            run.step("a stopped build ends stopped", state == "stopped", state)
            same_number("after a stopped build the number is the same", "42-question-after-stop", user)
        except Exception as exc:  # noqa: BLE001
            shot(page, "error-stop")
            run.crashed(step, exc)

        step = "the app's own users file as a source"
        try:
            fill_connection(page, url, "users", app_folder(engine_setting="auth_file"))
            pictures(run, page, "50-users-file-refused")
            run.step(step, text("UI-SOURCE-PROTECTED-PATH") in page.inner_text("body"), page.inner_text("body")[:200])
        except Exception as exc:  # noqa: BLE001
            run.crashed(step, exc)

        step = "close the app during a build"
        from autorag.engine.config import ConfigService

        wait = float(ConfigService().engine_setting("app_main", "build_shutdown_wait_seconds"))
        try:
            press_build(page, url)
            running = build_state().get("state") == "running"
            took = app.close(wait * 3)
            run.step(step, running and took <= wait + 10, f"running={running}, ended after {took} s, set time {wait} s")
            app.start()
            sign_in(user, PLAIN_USER, passwords["chosen"])
            same_number("after closing during a build the number is the same", "55-after-close", user)
        except Exception as exc:  # noqa: BLE001
            run.crashed(step, exc)

        step = "kill during a second build"
        try:
            sign_in(page, ADMIN_USER, passwords["admin"])
            press_build(page, url)
            running = build_state().get("state") == "running"
            app.kill()
            run.step("second build: the process was killed while it ran", running, str(build_state().get("step")))
            app.start()
            sign_in(user, PLAIN_USER, passwords["chosen"])
            same_number("after a killed second build the old number is shown", "60-after-kill", user)
            sign_in(page, ADMIN_USER, passwords["admin"])
            page.goto(url + "/admin/sources")
            pictures(run, page, "61-page-after-kill")
        except Exception as exc:  # noqa: BLE001
            run.crashed(step, exc)
        try:
            daily_update(run, app, url, database, database.parent, page, user, passwords, sign_in, ask, sql)
        except Exception as exc:  # noqa: BLE001
            shot(page, "error-daily-update")
            run.crashed("daily update", exc)
        finally:
            (database.parent / "slow_update_seconds").unlink(missing_ok=True)
            app.stop()
            app.command = ("-m", "autorag.app_main")
        run.step("the browser asked only 127.0.0.1", not run.external, ", ".join(sorted(set(run.external))))
        browser.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "shots"))
