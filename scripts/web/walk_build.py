"""Walk the new Build in the real app with a scripted model: one database with 24 month tables, Build, every question page
by clicking, the map, "ready to publish", Publish. Pictures at 1100 and 1400 px; what a person must not see is checked on every page.

    python scripts/web/walk_build.py OUTPUT-FOLDER        the walk (starts the app itself)
    python scripts/web/walk_build.py serve                the app with the scripted model and the new Build switched on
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
from walk_watch import Watched, print_slow, timed_sources  # noqa: E402

PATH = "/admin/build-review"
PRIVATE = "invented-line-"  # how every value of the personal column of the invented data begins
INTERNAL = (r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}", r"\b(?:q|canon|decision|group|run|unit|answer):[\w-]+",
            r"\b[0-9a-f]{16,}\b", r"\b(?:set_[a-z_]+|select_members|dont_know|exact_cast|not_needed|unavailable_)\b",
            r"\b(?:BUILD|UI|MSG|PLAN)-[A-Z0-9-]{3,}\b", r"\b(?:float64|datetime|opaque_id|too_few_values)\b", r"\bfrom \d{4}-\d{2}-\d{2}\b")
LAYOUT = """() => {
  const found = [];
  const root = document.documentElement;
  if (root.scrollWidth > root.clientWidth + 1) found.push('the page is wider than the window');
  for (const el of document.querySelectorAll('body *')) {
    const box = el.getBoundingClientRect(), style = getComputedStyle(el);
    if (!box.width || !box.height || style.visibility === 'hidden' || el.closest('.sr-only')) continue;
    const own = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
    if (own && parseFloat(style.fontSize) < 16) found.push('text of ' + style.fontSize + ': ' + el.textContent.trim().slice(0, 60));
    if (['BUTTON', 'A', 'TD', 'TH', 'H1', 'H2', 'LABEL', 'LI', 'P'].includes(el.tagName) && el.scrollWidth > el.clientWidth + 2
        && el.clientWidth > 0) found.push('cut off: ' + el.textContent.trim().slice(0, 60));
    if (el.classList.contains('table-scroll') && el.scrollWidth > el.clientWidth + 2) found.push('a table does not fit');
  }
  return found;
}"""


class Scripted:
    """The app's model adapter as far as the Build uses it; the replies come from the scripted good model."""

    def __init__(self) -> None:
        from scripts.coredata.step2_scripted import GoodModel

        self.model = GoodModel()

    def answering_adapter(self):
        return self

    def count_tokens(self, text):
        return None

    def complete_json(self, user_prompt, required_keys, *, system_prompt, schema, cancel, **_rest):
        return {"parsed": json.loads(self.model.complete(system_prompt, user_prompt, schema, {}))}


def serve() -> int:
    from autorag import app_main
    from autorag.engine.config import ConfigService

    read, factory = ConfigService.engine_setting, app_main.web_server_factory

    def engine_setting(self, section, key):
        return True if (section, key) == ("build_route", "new_build") else read(self, section, key)

    def scripted_server(parts):
        server = factory(parts)
        server._source_controller.model_service = Scripted()  # noqa: SLF001 - only the Build asks it
        server.app = Watched(server.app)
        return server

    ConfigService.engine_setting = engine_setting
    app_main.web_server_factory = scripted_server
    return app_main.main([])


class Pages:
    def __init__(self, out: Path, page) -> None:
        self.out, self.page, self.findings, self.number = out, page, [], 0

    def finding(self, name: str, what: str) -> None:
        line = f"FINDING {name}: {what}"
        if line not in self.findings:
            self.findings.append(line)
            print(line, flush=True)

    def press(self, locator) -> None:
        with self.page.expect_navigation(timeout=600000):
            locator.click(timeout=600000)
        self.page.wait_for_load_state("load")

    def red(self) -> list[str]:
        self.page.mouse.move(0, 0)
        buttons = self.page.locator("button:visible:enabled, a.button-link:visible")
        return [" ".join(b.inner_text().split()) for b in (buttons.nth(i) for i in range(buttons.count())) if b.evaluate(
            "el => { const p=document.createElement('i'); p.style.backgroundColor=getComputedStyle(document.documentElement)"
            ".getPropertyValue('--button'); document.body.append(p); const red=getComputedStyle(p).backgroundColor; p.remove();"
            " return getComputedStyle(el).backgroundColor===red; }")]

    def look(self, name: str, own: bool = True) -> None:
        """Pictures, and on the pages of the Build questions (`own`) the rules a person sees them by."""
        self.number += 1
        name = f"{self.number:02d}-{name}"
        for width in (1100, 1400):
            self.page.set_viewport_size({"width": width, "height": 800})
            self.page.screenshot(path=str(self.out / f"{name}-{width}.png"), full_page=True)
            if own:
                for what in self.page.evaluate(LAYOUT):
                    self.finding(name, f"at {width} px {what}")
        self.page.set_viewport_size({"width": 1100, "height": 800})
        if PRIVATE in self.page.content():
            self.finding(name, "a value of the private column is in the page source")
        if not own:
            return
        red = self.red()
        if len(red) != 1:
            self.finding(name, f"{len(red)} red buttons: {red}")
        words = self.page.evaluate("() => { const m = document.querySelector('main') || document.body;"
                                   " return m.textContent; }")
        for pattern in INTERNAL:
            for found in set(re.findall(pattern, words)):
                self.finding(name, f"internal word on the page: {found}")
        print(f"PAGE {name}: " + " ".join(self.page.locator("main").inner_text().split())[:700], flush=True)


def connect(pages: Pages, url: str, name: str, database: Path) -> None:
    page = pages.page
    page.goto(url + "/admin/sources")
    for kind in ("database", "sqlite"):
        if page.locator(f"a[href*='kind={kind}']").count():
            pages.press(page.locator(f"a[href*='kind={kind}']").first)
    page.fill("#sqlite-name", name)
    page.fill("#sqlite-database", str(database))
    pages.press(page.get_by_role("button", name=rs.text("UI-SOURCE-TEST-AND-SAVE"), exact=True))
    page.goto(url + f"/admin/sources?connection={name}&edit_tables=1")
    form = page.locator("form[action='/admin/sources/choice']")
    if form.locator("input[name=id]").get_attribute("value") != name:
        raise RuntimeError(f"the table choice of {name} is not shown")
    pages.press(page.get_by_role("button", name=rs.text("UI-SOURCE-SAVE-TABLES"), exact=True))


def one_database(folder: Path) -> Path:
    """The app takes one database: the 24 month tables of both years and the lists they point to, in one file."""
    from scripts.coredata import make_data

    built = make_data.build(folder, 200)
    target = folder / "calls.sqlite"
    lists = (make_data.QUEUE_TABLE, make_data.AGENT_TABLE, make_data.COVERAGE_TABLE, make_data.CODE_MAP_TABLE)
    months = {make_data.month_table_name(year, month) for year, month in make_data.month_keys()}
    with contextlib.closing(sqlite3.connect(target)) as db:
        for output in built["outputs"]:
            db.execute("ATTACH DATABASE ? AS part", (str(output["sqlite"]),))
            found = db.execute("SELECT name, sql FROM part.sqlite_master WHERE type='table'").fetchall()
            for name, sql in sorted(found, key=lambda row: row[0] in months):  # the lists before what points to them
                if name not in months and name not in lists:
                    continue
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone():
                    db.execute(sql)
                db.execute(f'INSERT OR IGNORE INTO main."{name}" SELECT * FROM part."{name}"')
            db.commit()
            db.execute("DETACH DATABASE part")
    return target


def names_of(data_root: Path):
    """What the scripted admin knows of a question's columns: column id -> (table id, column name), from the packages."""
    lines = (data_root / "build_packages.jsonl").read_text(encoding="utf-8").splitlines()
    packages = [json.loads(line) for line in lines if line]
    return {c["resource"]["id"]: (p["resource_id"], c["resource"]["name"])
            for p in packages if p["payload_kind"] == "TABLE" for c in p["payload"]["columns"]}


def questions_of(data_root: Path) -> dict:
    from autorag.engine.build_contract import Question
    from autorag.engine.build_journal import BuildJournal

    rows = BuildJournal(data_root / "build_journal.sqlite").questions()
    return {q.id: q for q in (Question.model_validate_json(payload) for payload, _state in rows)}


ROWS_FORM = "form[action='/admin/build-review/rows']"


def answer_rows(page, choose) -> int:
    """A page that asks several questions of one kind as rows: every row gets what `choose(id, title, text, values)`
    says, by its tick where that is the proposal, by the cross and a choice where not. Returns the clicks before Save."""
    clicks = 0
    rows = page.locator(f"{ROWS_FORM} tbody tr[data-row]")
    for number in range(rows.count()):
        row = rows.nth(number)
        ident = row.get_attribute("data-row")
        radios = row.locator("input[name^='v:']")
        values = [radios.nth(i).get_attribute("value") for i in range(radios.count())]
        proposed = row.locator("input[name^='d:'][value=accept]").count()
        suggestion = (row.get_attribute("data-proposed") or "yes") if proposed else None
        values = [suggestion, *values] if proposed else values
        values = ["dont_know" if v == "__later" else v for v in values]
        wanted = choose(ident, row.locator("th").inner_text().split("\n")[0], row.inner_text(), values)
        value = "__later" if wanted == "dont_know" else wanted
        if proposed and wanted == suggestion:
            row.locator("input[name^='d:'][value=accept]").check()
            clicks += 1
            continue
        if proposed:
            row.locator("input[name^='d:'][value=cross]").check()
            clicks += 1
        row.locator(f"input[name^='v:'][value='{value}']").check()
        clicks += 1
    return clicks


def answer_pages(pages: Pages, url: str, data_root: Path) -> int:
    """Every question by its own buttons; returns the clicks up to "ready"."""
    from types import SimpleNamespace

    from scripts.coredata.step2_scripted import ScriptedAdmin

    page, clicks, seen = pages.page, 0, []
    admin = ScriptedAdmin(SimpleNamespace(column_name=names_of(data_root)))
    by_id = questions_of(data_root)
    private_shown = False
    while True:
        if page.locator(ROWS_FORM).count():
            pages.look("question-rows")
            clicks += answer_rows(page, lambda ident, *_row: admin.answer(by_id[ident])) + 1
            pages.press(page.locator(f"{ROWS_FORM} button[name=save]"))
            continue
        identity = page.locator("input[name=question_id]")
        if not identity.count():
            break
        question = by_id[identity.first.get_attribute("value")]
        if question.id in seen:
            raise RuntimeError(f"the same question came again: {question.wording[:80]}")
        seen.append(question.id)
        pages.look(f"question-{question.kind}")
        if not re.search(r"Question \d+ of \d+\.", page.locator("main").inner_text()):
            pages.finding("progress", "a question page does not say which of how many it is")
        if page.locator("nav a[aria-current='page'][href='/admin/data']").count() != 1:
            pages.finding("step", "a question page does not stand in step 3")
        private_shown = private_shown or rs.text("BUILD-REVIEW-PRIVATE-VALUE") in page.content()
        if page.locator("input[name^='include:']").count():
            pages.press(page.get_by_role("button", name=rs.text("BUILD-REVIEW-BATCH-CONFIRM"), exact=True))
            clicks += 1
            continue
        choice = admin.answer(question)
        if choice == "other":
            fold = page.locator("details:has(button[value=other]) > summary")
            if fold.count():
                fold.click()
                clicks += 1
            form = page.locator("form:has(button[value=other])")
            for field in form.locator("input:not([type=hidden])").all():
                if not field.input_value():
                    field.fill("60" if field.get_attribute("name") == "factor" else "as written")
        pages.press(page.locator(f"button[name=choice][value='{choice}']"))
        clicks += 1
        if page.locator("input[name=confirmed]").count():
            pages.look(f"confirm-{question.kind}")
            pages.press(page.get_by_role("button", name=rs.text("BUILD-REVIEW-CONFIRM"), exact=True))
            clicks += 1
    pages.look("all-answered")
    pages.press(page.get_by_role("button", name=rs.text("BUILD-REVIEW-FINISH"), exact=True))
    clicks += 1
    pages.look("ready")
    if rs.text("BUILD-REVIEW-READY") not in page.locator("main").inner_text():
        pages.finding("ready", "the page does not say ready to publish")
    for box in page.locator("input[name=without]").all():
        box.check()
    pages.press(page.get_by_role("button", name=rs.text("BUILD-REVIEW-PUBLISH"), exact=True))
    clicks += 1
    pages.look("published")
    if rs.text("BUILD-REVIEW-PUBLISHED") not in page.locator("main").inner_text():
        pages.finding("published", "the page does not say published")
    print(f"QUESTIONS {len(seen)}, private column shown as hidden: {private_shown}", flush=True)
    return clicks


def ask_chat(pages: Pages, url: str, model_name: str) -> None:
    """Right numbers in the chat: the admin confirms the figures and the rights, then asks in plain words. The expected
    figures are the generator's own, never read back from the app."""
    from scripts.coredata.expected import build_expected

    page = pages.page
    for _ in range(3):
        page.goto(url + "/admin/data")
        proposal = page.get_by_role("button", name="Confirm this proposal", exact=True)
        if not proposal.count():
            break
        pages.press(proposal.first)
    page.goto(url + "/admin/users")
    for number in range(page.locator("form[action='/admin/rights']").count()):
        page.goto(url + "/admin/users")
        page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")  # roles are folded
        rights = page.locator("form[action='/admin/rights']").nth(number)
        boxes = rights.locator("input[type=checkbox][name^='r:calls']")
        for place in range(boxes.count()):
            boxes.nth(place).check()
        print(f"RIGHTS form {number}: {boxes.count()} boxes", flush=True)
        if boxes.count():
            pages.press(rights.locator("button[type=submit]"))
    page.goto(url + "/admin/model")  # the real small model answers the chat; the Build above was scripted
    page.select_option("select[name=model_file]", model_name)
    with page.expect_navigation(timeout=600000):
        page.click("form[action='/admin/model/test'] button", timeout=600000)
    print("MODEL " + " ".join(" ".join(page.get_by_role("status").all_text_contents()).split())[:300], flush=True)
    wanted = {record["id"]: record for record in build_expected(calls_per_month=200)}
    def send(button) -> str:
        with page.expect_response(lambda r: r.url.endswith("/ask") and r.request.method == "POST", timeout=600000):
            button.click()
        page.wait_for_timeout(1000)
        article = page.locator("#answer article")
        return article.last.inner_text() if article.count() else page.locator("body").inner_text()

    def ask(question: str) -> str:
        page.goto(url + "/chat")
        page.fill("#question", question)
        return send(page.locator("form[action='/ask'] button[type=submit]").first)

    began = time.monotonic()
    for name in ("calls_2024", "calls_complete", "day_a"):
        record = wanted[name]
        said = ask(record["question"])
        # until the model has read the list, the app answers without it and says so: a user would ask again later
        while rs.text("MSG-AI-09") in said and time.monotonic() - began < 900:
            page.wait_for_timeout(20000)
            said = ask(record["question"])
        print(f"CHAT {name} after {time.monotonic() - began:.0f} s", flush=True)
        offered = page.locator("#answer article").last.locator(".choices button")
        if not rs.shows(said, record["answer"]) and offered.count():
            # the app says how it read the question and waits for one click
            print(f"CHAT {name} offered: " + " | ".join(offered.all_inner_texts())[:400], flush=True)
            said = send(offered.first)
        right = rs.shows(said, record["answer"])
        print(f"CHAT {name} wanted {record['answer']} {'RIGHT' if right else 'NOT'}: " + " ".join(said.split())[:600], flush=True)
        pages.look(f"chat-{name}", own=False)
        if not right:
            pages.finding(f"chat-{name}", f"the chat does not show {record['answer']}: " + " ".join(said.split())[:300])


def main(out_arg: str) -> int:
    from playwright.sync_api import sync_playwright

    from autorag import app_main
    from autorag.engine.config import ConfigService

    out = Path(out_arg).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="walk_build_", dir=os.environ.get("RUNNER_TEMP") or None))
    password = "Aa1-" + secrets.token_urlsafe(18)
    rs.SECRETS.append(password)
    app = pages = None
    try:
        database = one_database(work / "data")
        rs.make_pack(work / "packs" / rs.PACK_ID)
        cfg = rs.write_settings(rs.pack_settings(work / "packs"))
        svc = ConfigService()
        root = app_main.app_root(svc)
        token_file = root / str(svc.engine_setting("app_main", "first_admin_token_file"))
        url = f"http://127.0.0.1:{int(cfg.get('network.engine_port'))}"
        from walk2 import stage_walk_model

        model_name = stage_walk_model(work, root / str(svc.engine_setting("app_model", "model_folder")))
        app = rs.App(work / "server.log", url, command=(str(Path(__file__).resolve()), "serve"))
        app.start()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
            pages = Pages(out, page)
            page.goto(url + "/first-run")
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            rs.SECRETS.append(token)
            page.fill("#setup_code", token)
            page.fill("#username", "walk_admin")
            page.fill("#password", password)
            page.fill("#confirm", password)
            pages.press(page.locator("form[action='/first-run'] button[type=submit]"))
            rs.sign_in_on(page, url, "walk_admin", password)
            page.goto(url + PATH)
            pages.look("no-build-yet")
            connect(pages, url, "calls", database)
            page.goto(url + "/admin/data")
            pages.look("build-start", own=False)
            consent = page.locator("form[action='/admin/sources/storage-consent'] button")
            if consent.count():
                pages.press(consent)
            build = page.locator("form[action='/admin/sources/build'] button")
            if build.count():
                pages.press(build)
            began = time.monotonic()
            while not page.locator(f"main a[href='{PATH}']").count():
                if time.monotonic() - began > 900:
                    raise RuntimeError("no questions after 900 s: " + page.locator("main").inner_text()[:800])
                if time.monotonic() - began > 30 and not page.locator("form[action='/admin/sources/stop']").count():
                    page.goto(url + "/admin/data")
                    if not page.locator(f"main a[href='{PATH}']").count():
                        raise RuntimeError("the build ended without questions: " + page.locator("main").inner_text()[:800])
                    break
                time.sleep(2)
                timed_sources(pages, url)
                page.goto(url + "/admin/data")
            print(f"BUILD SECONDS {time.monotonic() - began:.0f}", flush=True)
            pages.look("build-done", own=False)
            data_root = next(root.rglob("build_journal.sqlite")).parent
            pages.press(page.locator(f"main a[href='{PATH}']"))
            clicks = answer_pages(pages, url, data_root)
            print(f"CLICKS {clicks}", flush=True)
            if clicks > 25:
                pages.finding("clicks", f"{clicks} clicks, at most 25")
            pages.press(page.locator(f"main a[href='{PATH}/private']"))
            pages.look("private-columns")
            if rs.text("BUILD-REVIEW-PRIVATE-COUNTED") not in page.locator("main").inner_text():
                pages.finding("private-columns", "no column is listed as used only for counting")
            page.goto(url + "/admin/data")
            pages.look("figures-after-publish", own=False)
            ask_chat(pages, url, model_name)
            browser.close()
        print(f"FINDINGS {len(pages.findings)}", flush=True)
        (out / "findings.txt").write_text("\n".join([f"clicks {clicks}", *pages.findings]) + "\n", encoding="utf-8")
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
                print_slow(work / "server.log")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: walk_build.py output-folder | serve")
    raise SystemExit(serve() if sys.argv[1] == "serve" else main(sys.argv[1]))
