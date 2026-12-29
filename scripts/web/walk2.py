"""Walk the six setup pages in a real GitHub Windows app, then ask as its first user."""
import contextlib, json, os, re, secrets, shutil, sqlite3, sys, tempfile, time, zipfile, yaml
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "web")); import real_start as rs  # noqa: E402
class Walk:
    def __init__(self, out: Path, page=None) -> None:
        self.out, self.page, self.rows, self.name, self.started, self.clicks = out, page, [], "", 0.0, 0
        self.findings, self.reds = [], []
    def attach(self, page) -> None:
        self.page = page
        original = page.click
        def tracked(selector, *args, **kwargs):
            self.clicks += 1
            return original(selector, *args, **kwargs)
        page.click = tracked
    def primary(self, scope: str = "") -> None:
        selector = "button:visible:enabled, a.button-link:visible:not(.secondary)"
        buttons = self.page.locator(selector)
        primary = [buttons.nth(index) for index in range(buttons.count()) if buttons.nth(index).evaluate(
            "el => { const p=document.createElement('i'); p.style.backgroundColor=getComputedStyle(document.documentElement).getPropertyValue('--button'); document.body.append(p); "
            "const red=getComputedStyle(p).backgroundColor; p.remove(); return getComputedStyle(el).backgroundColor===red; }")]
        if len(primary) != 1:
            texts = [" ".join(button.inner_text().split()) for button in primary]
            line = f"FINDING {self.name}: {len(primary)} red buttons: {texts}"
            print(line, flush=True)
            self.findings.append(line)
            self.shot(f"red-buttons-{len(self.findings)}")
            return
        print("PRIMARY " + primary[0].inner_text().strip(), flush=True)
    def begin(self, name: str, scope: str = "") -> None:
        self.name, self.started, self.clicks = name, time.monotonic(), 0
        self.primary(scope)
    def shot(self, name: str) -> None:
        rs.pictures(rs.Run(self.out), self.page, name)
        if any(not (self.out / f"{name}-{width}.png").is_file() for width in (1100, 360)): raise RuntimeError("picture missing")
    def failure_text(self) -> None:
        try: text = rs.redact(self.page.locator("body").inner_text()[:600])[:600]
        except Exception: text = "page text unavailable"
        print("FAILED PAGE " + text, flush=True)
    def excerpt(self, text: str | None = None) -> str:
        if text is None:
            try: text = self.page.locator("body").inner_text()
            except Exception: text = "page text unavailable"
        return " ".join(rs.redact(text).split())[:400]
    def done(self, ok: bool, picture: str, soft: bool = False, text: str | None = None, wrong: str = "") -> None:
        """soft: a red step is noted and the walk goes on. wrong (a number that must not be shown): the walk stops."""
        self.shot(picture)
        ok = bool(ok) and not wrong
        self.rows.append({"step": self.name, "done": ok, "clicks": self.clicks,
                          "seconds": round(time.monotonic() - self.started, 2), "picture": picture})
        print(f"{'OK' if ok else 'FAIL'} {self.name}", flush=True)
        if not ok:
            line = f"RED {self.name}: {wrong + ' ' if wrong else ''}{self.excerpt(text)}"
            print(line, flush=True)
            self.reds.append(line)
        if os.environ.get("WALK2_BREAK_STEP") == picture or wrong or (not ok and not soft):
            self.failure_text()
            raise RuntimeError(f"walk2 step failed: {self.name}")
    def report(self, first_answer: float = 0.0) -> None:
        expected = ("1 AI", "2 Source", "3 Build and confirm", "4 Check figures", "5 Update", "6 Rights and Publish")
        present = {row["step"] for row in self.rows}
        self.rows.extend({"step": name, "done": False, "clicks": 0, "seconds": 0, "picture": ""}
                         for name in expected if name not in present)
        table = ["| Step | Done | Clicks | Seconds | Picture |", "|---|---:|---:|---:|---|"]
        table.extend(f"| {r['step']} | {'yes' if r['done'] else 'no'} | {r['clicks']} | {r['seconds']} | {r['picture']} |"
                     for r in self.rows)
        table.append(f"| First answer | {'yes' if first_answer else 'no'} | 0 | {first_answer} | first-answer |")
        table.extend(["", f"Findings: {len(self.findings)}. Red steps: {len(self.reds)}.", *self.findings, *self.reds])
        text = "\n".join(table)
        print(text, flush=True)
        (self.out / "walk2-table.md").write_text(text + "\n", encoding="utf-8")
        (self.out / "walk2-results.json").write_text(json.dumps(self.rows, indent=2), encoding="utf-8")
def workbook(path: Path, database: Path) -> None:
    from openpyxl import Workbook
    book = Workbook(write_only=True)
    with contextlib.closing(sqlite3.connect(database)) as db:
        for table in ("shipment", "depot", "item", "return_note", "staff_cost", "stock_level"):
            sheet = book.create_sheet(table)
            cursor = db.execute(f'SELECT * FROM "{table}"')
            sheet.append([column[0] for column in cursor.description])
            for row in cursor:
                sheet.append(row)
    book.save(path)
def click(page, selector: str) -> None:
    with page.expect_navigation(timeout=300000):
        page.click(selector, timeout=300000)
    page.wait_for_load_state("load")

def menu(page, key: str, walk: Walk) -> None:
    links = page.locator(".app-menu nav").get_by_role("link", name=rs.text(key), exact=False)
    if links.count() != 1 or not links.first.is_visible(): raise RuntimeError(f"menu entry is missing or ambiguous: {rs.text(key)}")
    with page.expect_navigation(timeout=300000): links.first.click(timeout=300000)
    page.wait_for_load_state("load"); walk.clicks += 1

def visible_link(page, text: str, walk: Walk) -> None:
    links = page.get_by_role("link", name=text, exact=True)
    if links.count() != 1 or not links.first.is_visible(): raise RuntimeError(f"visible link is missing or ambiguous: {text}")
    with page.expect_navigation(timeout=300000): links.first.click(timeout=300000)
    page.wait_for_load_state("load"); walk.clicks += 1
def ask(page, url: str, question: str) -> float:
    page.fill("#question", question)
    before = page.locator("#answer article").count()
    began = time.monotonic()
    with page.expect_response(lambda response: response.url.endswith("/ask") and response.request.method == "POST",
                             timeout=120000):
        page.click("form[action='/ask'] button[type=submit]")
    page.wait_for_function("count => document.querySelectorAll('#answer article').length > count", arg=before, timeout=120000)
    return round(time.monotonic() - began, 2)
def other_number(text: str) -> bool:
    """A figure in an answer that does not show the expected one (years are not figures)."""
    found = re.findall(r"(?<![\w:.,-])(?:\d{1,3}(?:,\d{3})+|\d{3,})(?![\w:-])", text)
    return any(not re.fullmatch(r"(?:19|20)\d\d", item) for item in found)
def choose_source(page, database: Path, mode: str, walk: Walk, work: Path) -> str:
    if mode == "sqlite":
        visible_link(page, rs.text("UI-SOURCE-KIND-DATABASE"), walk)
        visible_link(page, rs.text("UI-SOURCE-KIND-SQLITE"), walk)
        walk.begin("2 Source", "#sqlite-source-form")
        page.fill("#sqlite-name", rs.SOURCE_ID)
        page.fill("#sqlite-database", str(database))
        button = page.get_by_role("button", name=rs.text("UI-SOURCE-TEST-AND-SAVE"), exact=True)
        if button.count() != 1: raise RuntimeError("the visible Test and save action is missing")
        with page.expect_navigation(timeout=300000): button.click(timeout=300000)
        page.wait_for_load_state("load"); walk.clicks += 1
    else:
        source = work / "depot.xlsx"
        workbook(source, database)
        visible_link(page, rs.text("UI-SOURCE-KIND-EXCEL"), walk)
        more = page.get_by_text(rs.text("UI-SOURCE-EXCEL-MORE-OPTIONS"), exact=True)
        if more.count() != 1: raise RuntimeError("Excel path options are missing")
        more.click(); walk.clicks += 1
        page.fill("#excel-workbook-path", str(source))
        walk.begin("2 Source")
        buttons = page.get_by_role("button", name=rs.text("UI-SOURCE-EXCEL-READ-PATH"), exact=True)
        if buttons.count() != 1: raise RuntimeError("the visible workbook preview action is missing")
        with page.expect_navigation(timeout=300000): buttons.first.click(timeout=300000)
        page.wait_for_load_state("load"); walk.clicks += 1
        acknowledgement = page.get_by_label(rs.text("UI-SOURCE-EXCEL-REPLACE-ACK"))
        if acknowledgement.count(): acknowledgement.check(); walk.clicks += 1
        publish = page.get_by_role("button", name=rs.text("UI-SOURCE-EXCEL-PUBLISH"), exact=True)
        if publish.count() != 1: raise RuntimeError("the visible workbook confirmation action is missing")
        with page.expect_navigation(timeout=300000): publish.click(timeout=300000)
        page.wait_for_load_state("load"); walk.clicks += 1
    source_field = page.locator("form[action='/admin/sources/choice'] input[name=id]")
    source_id = source_field.get_attribute("value") if source_field.count() == 1 else ""
    if not source_id: raise RuntimeError("the saved table choice did not identify its source")
    checkboxes = page.locator("form[action='/admin/sources/choice'] input[type=checkbox]")
    for box in checkboxes.all():
        if not box.is_checked(): box.check(); walk.clicks += 1
    if checkboxes.count():
        save_tables = page.get_by_role("button", name=rs.text("UI-SOURCE-SAVE-TABLES"), exact=True)
        if save_tables.count() != 1: raise RuntimeError("the visible table confirmation action is missing")
        with page.expect_navigation(timeout=300000): save_tables.click(timeout=300000)
        page.wait_for_load_state("load"); walk.clicks += 1
    pack = page.locator("form[action='/admin/sources/pack'] select")
    if pack.count():
        pack.first.select_option(rs.PACK_ID)
        buttons = page.get_by_role("button", name=rs.text("UI-SOURCE-SAVE"), exact=True)
        if buttons.count(): click(page, "form[action='/admin/sources/pack'] button")
    walk.primary()
    visible_link(page, rs.text("UI-SOURCE-GO-BUILD"), walk)
    return source_id

def stage_walk_model(work: Path, models: Path) -> str:
    spec = yaml.safe_load((ROOT / "scripts" / "bench" / "settings.yaml").read_text(encoding="utf-8"))
    choice = os.environ.get("WALK2_MODEL", spec["settings"]["model"]["default"])
    if choice == "small": return rs.stage_model(work, models)
    item = spec["models"][choice]
    archive = work / "llama.zip"
    rs.fetch(rs.LLAMA_ZIP_URL, archive, rs.LLAMA_ZIP_SHA256)
    with zipfile.ZipFile(archive) as packed: packed.extractall(work / "llama")
    found = next((work / "llama").rglob("llama-server.exe"))
    shutil.copytree(found.parent, ROOT / "autorag_staging" / "llama_cpp", dirs_exist_ok=True)
    name = item["file"]
    rs.fetch(item["url"], models / name, item["sha256"])
    return name
def grant_user(page, source_id: str, password: str, walk: Walk) -> None:
    for detail in page.locator("details").all():
        if detail.get_attribute("open") is None:
            detail.locator("summary").click(); walk.clicks += 1
    role = "walk_clerk"
    page.fill("form[action='/admin/roles/create'] input[name=role]", role)
    click(page, "form[action='/admin/roles/create'] button")
    page.fill("form[action='/admin/users/create'] input[name=username]", "walk_user")
    page.select_option("form[action='/admin/users/create'] select[name=role]", role)
    page.fill("form[action='/admin/users/create'] input[name=temporary_password]", password)
    click(page, "form[action='/admin/users/create'] button")
    for detail in page.locator("details").all():
        if detail.get_attribute("open") is None:
            detail.locator("summary").click(); walk.clicks += 1
    form = page.locator("form[action='/admin/rights']").filter(has=page.locator(f"input[name=role][value='{role}']"))
    for box in form.locator("input[type=checkbox][name^='r:']").all():
        name = box.get_attribute("name")
        if name.startswith(f"r:{source_id}/") and name.rsplit("/", 1)[-1] in rs.GRANTED:
            box.check()
            walk.clicks += 1
    with page.expect_navigation(timeout=300000):
        form.locator("button[type=submit]").click(timeout=300000)
    walk.clicks += 1
    page.wait_for_load_state("load")
def main(mode: str, out_arg: str) -> int:
    from playwright.sync_api import sync_playwright
    from autorag import app_main
    from autorag.engine.config import ConfigService
    out = Path(out_arg).resolve(); out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="walk2_", dir=os.environ.get("RUNNER_TEMP") or None))
    database = work / "depot.sqlite"
    passwords = {key: "Aa1-" + secrets.token_urlsafe(18) for key in ("admin", "user", "next")}
    rs.SECRETS.extend(passwords.values())
    app = pw = None; walk = Walk(out); first_answer = 0.0
    try:
        rs.make_database(database)
        rs.make_pack(work / "packs" / rs.PACK_ID)
        with contextlib.closing(sqlite3.connect(database)) as db:
            db.executemany("INSERT INTO shipment VALUES (?,?,?,?,?,?)",
                           ((30000 + i, "2025-03-15", i % 12 + 1, i % 40 + 1, i % 60 + 1, i % 900 + 20)
                            for i in range(170000)))
        cfg = rs.write_settings(rs.pack_settings(work / "packs"))
        svc = ConfigService()
        root = app_main.app_root(svc)
        model_dir = root / str(svc.engine_setting("app_model", "model_folder"))
        model_name = stage_walk_model(work, model_dir)
        url = f"http://127.0.0.1:{int(cfg.get('network.engine_port'))}"
        token_file = root / str(svc.engine_setting("app_main", "first_admin_token_file"))
        app = rs.App(work / "server.log", url)
        app.start()
        with contextlib.nullcontext(sync_playwright().start()) as pw:
            browser = pw.chromium.launch()
            context = browser.new_context(viewport={"width": 1100, "height": 800})
            page = context.new_page()
            walk.attach(page)
            page.goto(url + "/first-run")
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            rs.SECRETS.append(token)
            page.fill("#setup_code", token); page.fill("#username", "walk_admin")
            page.fill("#password", passwords["admin"]); page.fill("#confirm", passwords["admin"])
            click(page, "form[action='/first-run'] button[type=submit]")
            rs.sign_in_on(page, url, "walk_admin", passwords["admin"])
            menu(page, "UI-SETUP-MODEL", walk)
            walk.begin("1 AI")
            page.select_option("select[name=model_file]", model_name)
            click(page, "form[action='/admin/model/test'] button")
            ready_text = " ".join(page.get_by_role("status").all_text_contents())
            ready = rs.text("UI-ADMIN-MODEL-STATE-READY") in ready_text
            menu(page, "w2.screen.home", walk)
            walk.done(ready, "home")
            menu(page, "UI-SETUP-DATA", walk)
            source_id = choose_source(page, database, mode, walk, work)
            walk.done(bool(source_id) and rs.text("UI-SOURCE-TABLES-SAVED") in page.locator("body").inner_text(), "source")
            walk.begin("3 Build and confirm")
            build_started = time.monotonic()
            consent = page.get_by_role("button", name=rs.text("UI-SOURCE-STORAGE-CONSENT-YES"), exact=True)
            if consent.count() == 1: click(page, "form[action='/admin/sources/storage-consent'] button")
            else: click(page, "form[action='/admin/sources/build'] button")
            walk.shot("build-running")
            ends = tuple(rs.text(key) for key in ("UI-SOURCE-BUILD-READY", "UI-SOURCE-BUILD-FAILED", "UI-SOURCE-BUILD-STOPPED"))
            body = ""
            while time.monotonic() - build_started < 600:
                body = page.locator("body").inner_text()
                if any(end in body for end in ends): break
                time.sleep(1); page.reload(wait_until="domcontentloaded")
            state = "ready" if rs.text("UI-SOURCE-BUILD-READY") in body else "failed"
            for selector in ("form[action='/admin/data/confirm'] button", "form[action='/admin/data/recommended'] button"):
                if page.locator(selector).count():
                    click(page, selector)
            build_seconds = time.monotonic() - build_started
            walk.done(state == "ready" and build_seconds >= 20, "build-ready")
            menu(page, "w2.screen.step_check", walk)
            walk.begin("4 Check figures", "form[action='/admin/setup/check']")
            walk.primary("form[action='/admin/setup/check']")
            click(page, "form[action='/admin/setup/check'] button")
            status = page.get_by_role("status")
            check_ok = status.count() == 1 and rs.text("UI-FLOW-CONNECTION-WORKS") in status.first.inner_text()
            menu(page, "w2.screen.step_check", walk)
            walk.primary("form[action='/admin/setup/own-number']")
            with contextlib.closing(sqlite3.connect(database)) as db:
                known = db.execute("SELECT SUM(units) FROM shipment WHERE ship_date >= '2025-03-01' AND ship_date < '2025-04-01'").fetchone()[0]
            page.fill("#setup-question", "What is total units in March 2025?")
            page.fill("#known-number", str(known))
            page.fill("#known-unit", "count")
            click(page, "form[action='/admin/setup/own-number'] button:not([name=reading_question])")
            rights_link = page.get_by_role("link", name=rs.text("UI-FLOW-OWN-RIGHTS-LINK"), exact=True)
            if rights_link.count() == 1 and rights_link.first.is_visible():
                visible_link(page, rs.text("UI-FLOW-OWN-RIGHTS-LINK"), walk)
                grant_user(page, source_id, passwords["user"], walk)
            else:
                menu(page, "UI-ADMIN-USERS", walk)
                grant_user(page, source_id, passwords["user"], walk)
            menu(page, "w2.screen.step_check", walk)
            page.fill("#setup-question", "What is total units in March 2025?")
            page.fill("#known-number", str(known))
            page.fill("#known-unit", "count")
            click(page, "form[action='/admin/setup/own-number'] button:not([name=reading_question])")
            status = page.get_by_role("status")
            right_text = status.first.inner_text() if status.count() == 1 else ""
            right = rs.text("UI-FLOW-NUMBER-SAME") in right_text and rs.shows(right_text, known)
            walk.shot("compare-right")
            menu(page, "w2.screen.step_check", walk)
            walk.primary("form[action='/admin/setup/own-number']")
            page.fill("#setup-question", "What is total units in March 2025?")
            page.fill("#known-number", str(known + 1))
            page.fill("#known-unit", "count")
            click(page, "form[action='/admin/setup/own-number'] button:not([name=reading_question])")
            status = page.get_by_role("status")
            wrong_text = status.first.inner_text() if status.count() == 1 else ""
            wrong = rs.text("UI-FLOW-NUMBER-DIFFERENT") in wrong_text and rs.shows(wrong_text, known + 1) and rs.shows(wrong_text, known)
            # "different" for the true number, or "same" for a false one: the app's figure is wrong
            bad = rs.text("UI-FLOW-NUMBER-DIFFERENT") in right_text or rs.text("UI-FLOW-NUMBER-SAME") in wrong_text
            walk.done(check_ok and right and wrong, "compare-wrong", soft=True, wrong="WRONG NUMBER" if bad else "")
            menu(page, "UI-SETUP-UPDATE", walk)
            walk.begin("5 Update")
            click(page, "form[action='/admin/update/run'] button")
            until = time.monotonic() + 300
            status_text = ""
            while time.monotonic() < until:
                status = page.get_by_role("status")
                status_text = status.first.inner_text() if status.count() == 1 else ""
                if rs.text("UI-ADMIN-UPDATE-OK") in status_text: break
                time.sleep(1); page.reload(wait_until="domcontentloaded")
            update_ok = rs.text("UI-ADMIN-UPDATE-OK") in status_text
            walk.done(update_ok, "update", soft=True)
            menu(page, "w2.screen.step_publish", walk)
            walk.begin("6 Rights and Publish")
            walk.shot("publish-before")
            if not page.locator("form[action='/admin/publish'] button").is_enabled():
                walk.done(False, "publish-blocked")  # nobody else can get in: the walk cannot go on
            click(page, "form[action='/admin/publish'] button")
            menu(page, "w2.screen.step_publish", walk)
            status = page.get_by_role("status")
            published_template = rs.text("UI-PUBLISH-OPENED-DETAIL")
            published = status.count() == 1 and status.first.inner_text().startswith(
                published_template[:published_template.index("{at}")]) and \
                page.locator("form[action='/admin/publish']").count() == 0
            walk.done(published, "publish-after")
            user = context.new_page()
            walk.attach(user)
            walk.page = user
            user_sign_in_started, clicks_before_sign_in = time.monotonic(), walk.clicks
            rs.sign_in_on(user, url, "walk_user", passwords["user"])
            if user.url.endswith("/password-change"):
                user.fill("#current_password", passwords["user"])
                user.fill("#password", passwords["next"])
                user.fill("#confirm", passwords["next"])
                click(user, "form[action='/password-change'] button[type=submit]")
                if user.url.endswith("/login"):
                    rs.sign_in_on(user, url, "walk_user", passwords["next"])
            walk.name, walk.started, walk.clicks = "User sign-in", user_sign_in_started, walk.clicks - clicks_before_sign_in
            walk.done(True, "user-sign-in")
            if not user.url.endswith("/chat"): menu(user, "w2.screen.new_chat", walk)
            def question(name: str, text: str, picture: str, judge) -> float:
                walk.begin(name, "form[action='/ask']")
                seconds, wrong = 0.0, ""
                try:
                    seconds = ask(user, url, text)
                    answer = user.locator("#answer article").last.inner_text()
                    ok, wrong = judge(answer)
                except Exception as exc:  # no answer: noted, the next question is still asked
                    ok, answer = False, f"no answer ({type(exc).__name__}). {walk.excerpt()}"
                walk.done(ok, picture, soft=True, text=answer, wrong=wrong)
                return seconds
            def figures(ok: bool, answer: str):
                return ok, "" if ok or not other_number(answer) else "WRONG NUMBER"
            with contextlib.closing(sqlite3.connect(database)) as db:
                expected = db.execute("SELECT SUM(units) FROM shipment WHERE ship_date >= '2025-03-01' AND ship_date < '2025-04-01'").fetchone()[0]
                groups = db.execute("SELECT d.depot_label, SUM(s.units) FROM shipment s JOIN depot d ON d.depot_id=s.depot_id WHERE s.ship_date >= '2025-03-01' AND s.ship_date < '2025-04-01' GROUP BY d.depot_label").fetchall()
                forbidden = db.execute("SELECT SUM(cost_amount) FROM staff_cost WHERE cost_date >= '2025-03-01' AND cost_date < '2025-04-01'").fetchone()[0]
            first_answer = question("User 1 greeting", "Hello, what can you do?", "user-1-greeting",
                                    lambda answer: (bool(answer), ""))
            if first_answer:
                copies = user.locator("#answer article").last.locator("button[data-copy-answer]").count()
                walk.name = "First answer copy control"
                walk.done(copies > 0, "first-answer", soft=True)
            question("User 2 monthly total", "What is total units in March 2025?", "user-2-month",
                     lambda answer: figures(rs.shows(answer, expected), answer))
            question("User 3 breakdown by depot", "What is total units by depot in March 2025?", "user-3-depot",
                     lambda answer: figures(all(label in answer and rs.shows(answer, value) for label, value in groups), answer))
            walk.begin("User 4 asked back", "form[action='/ask']")
            asked_back, reply = False, None
            try:
                ask(user, url, "What is total units in March 2025 by blurfle?")
                choices = user.locator("#answer article").last.locator(".choices button")
                walk.shot("user-4-question-back")
                if choices.count():
                    walk.primary("#answer article:last-child .choices")
                    before = user.locator("#answer article").count(); choices.first.click(); walk.clicks += 1
                    user.wait_for_function("count => document.querySelectorAll('#answer article').length > count", arg=before, timeout=120000)
                    asked_back = True
                else:
                    reply = "the unknown word did not produce a question back: " + user.locator("#answer article").last.inner_text()
            except Exception as exc:
                reply = f"no answer ({type(exc).__name__}). {walk.excerpt()}"
            walk.done(asked_back, "user-4-choice", soft=True, text=reply)
            question("User 5 forbidden table", "What is total staff cost in March 2025?", "user-5-no-right",
                     lambda answer: (answer == svc.get_message("MSG-ACL-01"),
                                     "WRONG NUMBER (the user may not see it)" if rs.shows(answer, forbidden) else ""))
            print(f"FIRST ANSWER SECONDS {first_answer}", flush=True)
            browser.close()
        walk.report(first_answer)
        return 1 if walk.findings or walk.reds else 0
    except Exception as exc:
        if walk is not None:
            try: walk.shot("failed-page")
            except Exception: pass
            walk.failure_text()
            walk.report(first_answer)
        print(f"WALK2 RED {type(exc).__name__}: {exc}", flush=True)
        return 1
    finally:
        if pw is not None:
            with contextlib.suppress(Exception): pw.stop()
        if app is not None:
            app.stop()
if __name__ == "__main__":
    raise SystemExit("usage: walk2.py sqlite|excel output-folder" if len(sys.argv) != 3 or sys.argv[1] not in ("sqlite", "excel") else main(sys.argv[1], sys.argv[2]))
