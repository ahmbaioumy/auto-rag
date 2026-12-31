"""Walk the six setup pages in a real GitHub Windows app, then ask as its first user."""
import contextlib, json, os, re, secrets, shutil, sqlite3, sys, tempfile, threading, time, zipfile, yaml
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
        self.page.mouse.move(0, 0)  # a button under the pointer has its darker hover colour, not the red one
        selector = "button:visible:enabled, a.button-link:visible:not(.secondary)"
        buttons = self.page.locator(selector)
        primary = [buttons.nth(index) for index in range(buttons.count()) if buttons.nth(index).evaluate(
            "el => { const p=document.createElement('i'); p.style.backgroundColor=getComputedStyle(document.documentElement).getPropertyValue('--button'); document.body.append(p); "
            "const red=getComputedStyle(p).backgroundColor; p.remove(); return getComputedStyle(el).backgroundColor===red; }")]
        if len(primary) != 1:
            texts = [" ".join(button.inner_text().split()) for button in primary]
            line = f"FINDING {self.name}: {len(primary)} red buttons: {texts}"
            if line in self.findings: return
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
def check_lines(page) -> None:
    """What step 4 says about each of the three questions."""
    for line in page.locator("ol.check-lines > li").all_inner_texts():
        print("CHECK " + " ".join(rs.redact(line).split())[:600], flush=True)

def ask(page, url: str, question: str) -> float:
    page.fill("#question", question)
    before = page.locator("#answer article").count()
    began = time.monotonic()
    with page.expect_response(lambda response: response.url.endswith("/ask") and response.request.method == "POST",
                             timeout=120000) as reply:
        page.click("form.ask-form button[type=submit]")
    if reply.value.status >= 400:  # the error card replaces the chat: nothing more to wait for
        page.wait_for_timeout(1000)
        raise RuntimeError(f"the question ended in error {reply.value.status}")
    page.wait_for_function("count => document.querySelectorAll('#answer article').length > count", arg=before, timeout=120000)
    return round(time.monotonic() - began, 2)
def other_number(text: str) -> bool:
    """A figure in an answer that does not show the expected one (years are not figures)."""
    found = re.findall(r"(?<![\w:.,-])(?:\d{1,3}(?:,\d{3})+|\d{3,})(?![\w:-])", text)
    return any(not re.fullmatch(r"(?:19|20)\d\d", item) for item in found)
def shows_group(text: str, key: int, label: str, value: int) -> bool:
    """This depot's own figure stands beside it, named by its label or by its key."""
    return re.search(rf"\b(?:{re.escape(label)}|Depot {key})\b[\s:|]*{value}\b", text.replace(",", "")) is not None
def refused_without_naming(answer: str, sentences: tuple) -> bool:
    """A refusal in one of the app's sentences for it; no column or table name of the closed data (the person's words may return)."""
    return any(sentence in answer for sentence in sentences) and not any(
        name in answer.lower() for name in rs.FORBIDDEN_NAMES if name != "staff cost")
def fill_file_window(path: str, seen: list, limit: float = 50.0) -> None:
    """The Windows file window behind "Choose a file": type the file name and press Open, as a person does."""
    import ctypes
    from ctypes import wintypes
    user = ctypes.WinDLL("user32")
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.GetParent.restype = user.GetDlgItem.restype = wintypes.HWND
    user.GetParent.argtypes, user.GetDlgItem.argtypes = [wintypes.HWND], [wintypes.HWND, ctypes.c_int]
    user.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR]
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    def kind(handle) -> str:
        buffer = ctypes.create_unicode_buffer(128)
        if handle: user.GetClassNameW(wintypes.HWND(handle), buffer, 128)
        return buffer.value
    def windows(parent=None) -> list:
        found: list = []
        keep = callback(lambda handle, _: found.append(handle) or True)
        if parent is None: user.EnumWindows(keep, 0)
        else: user.EnumChildWindows(wintypes.HWND(parent), keep, 0)
        return found
    until = time.monotonic() + limit
    while time.monotonic() < until:
        for window in windows():
            if kind(window) != "#32770" or not user.IsWindowVisible(wintypes.HWND(window)): continue
            time.sleep(1)  # the window fills itself first
            for child in windows(window):
                parent = user.GetParent(child)
                if (kind(child) == "Edit" and kind(parent) == "ComboBox" and kind(user.GetParent(parent)) == "ComboBoxEx32") \
                        or user.GetDlgCtrlID(wintypes.HWND(child)) == 0x480:
                    user.SendMessageW(child, 0x000C, 0, path)  # WM_SETTEXT
                    user.PostMessageW(window, 0x0111, 1, user.GetDlgItem(window, 1) or 0)  # Open
                    seen.append(True)
                    return
        time.sleep(0.5)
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
        walk.begin("2 Source")
        choose = page.get_by_role("button", name=rs.text("UI-SOURCE-EXCEL-CHOOSE-WINDOW"), exact=True)
        if choose.count() != 1: raise RuntimeError("the Choose a file button is missing")
        seen: list = []
        helper = threading.Thread(target=fill_file_window, args=(str(source), seen), daemon=True)
        helper.start()
        with page.expect_navigation(timeout=300000): choose.click(timeout=300000)
        page.wait_for_load_state("load"); walk.clicks += 1
        helper.join(5)
        publish = page.get_by_role("button", name=rs.text("UI-SOURCE-EXCEL-PUBLISH"), exact=True)
        if publish.count() != 1:  # noted, and the walk goes on with the file field of the page
            line = f"FINDING 2 Source: Choose a file gave no preview (file window filled: {bool(seen)}). {walk.excerpt()}"
            print(line, flush=True); walk.findings.append(line); walk.shot("choose-a-file")
            if not page.locator("#excel-upload-form").count():  # the error page fell back to the choice of the kind
                walk.findings.append("FINDING 2 Source: after the error of Choose a file the Excel page is gone")
                print(walk.findings[-1], flush=True)
                visible_link(page, rs.text("UI-SOURCE-KIND-EXCEL"), walk)
            fold = page.locator("details:has(#excel-upload-form) > summary")
            fold.click(); walk.clicks += 1
            page.set_input_files("#excel-workbook", str(source)); walk.clicks += 1
            with page.expect_navigation(timeout=300000):
                page.get_by_role("button", name=rs.text("UI-SOURCE-EXCEL-PREVIEW"), exact=True).click(timeout=300000)
            page.wait_for_load_state("load"); walk.clicks += 1
        for radio in page.locator("input[type=radio][value=record]").all():  # "is this row a total?": it is data
            radio.check(); walk.clicks += 1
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
    return source_id

def confirm_link(page, walk: Walk) -> None:
    """A workbook declares no keys, so the page asks which depot a shipment belongs to; the person says yes."""
    waiting = page.locator("li[data-state=waiting]").filter(has_text="shipment.depot_id").filter(has_text="depot.depot_id")
    if not waiting.count():
        return
    for fold in page.locator("details").filter(has=waiting).all():
        if fold.get_attribute("open") is None:
            fold.locator(":scope > summary").click(); walk.clicks += 1
    with page.expect_navigation(timeout=300000):
        waiting.first.get_by_role("button", name=rs.text("UI-LINKS-YES"), exact=True).click(timeout=300000)
    page.wait_for_load_state("load"); walk.clicks += 1
    print("LINK confirmed shipment.depot_id -> depot.depot_id", flush=True)

class ReadyWatch:
    """Says while the walk runs when the app's model has read a list in advance; a question uses the AI only after that."""
    def __init__(self, log: Path) -> None:
        self.log, self.began, self.stop = log, time.monotonic(), threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
    def run(self) -> None:
        done = 0
        while not self.stop.wait(1):
            try: lines = self.log.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            except OSError: continue
            for line in lines[done:]:
                if not line.endswith("\n"): break
                done += 1
                if "call=warm" in line or "advance_reading" in line:
                    print(f"AI LIST {time.monotonic() - self.began:.0f} s after the start: {rs.redact(line.strip())[:300]}", flush=True)
def capability_examples(answer: str) -> list:
    """The example questions a friendly reply names (the text of w2.chat.capabilities)."""
    lead = rs.text("w2.chat.capabilities").split("{examples}")[0].rsplit("}", 1)[-1].strip()
    if lead not in answer: return []
    return [part.strip() for part in answer.split(lead, 1)[1].split(";") if part.strip().endswith("?")]
def app_faults(log: Path, out: Path) -> None:
    """What the app itself wrote about a fault, and the last Build's record: for the person who repairs it."""
    try: lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError: lines = []
    found = [line for line in lines if re.search(r"Traceback|Error|error_type|failed|refused|reason=|autorag.*line \d+", line)]
    with contextlib.suppress(Exception): found.append("BUILD STATE " + json.dumps(rs.build_state())[:1500])
    text = "\n".join("APP LOG " + rs.redact(line)[:1500] for line in found[-60:])
    print(text, flush=True)
    (out / "app-faults.txt").write_text(text + "\n", encoding="utf-8")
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
def open_role(page, role: str, walk: Walk):
    """The one fold a person opens: the rights of this role."""
    fold = page.locator("details.role").filter(has=page.locator(f"input[name=role][value='{role}']"))
    if fold.count() != 1: raise RuntimeError(f"the rights fold of role {role} is missing")
    if fold.get_attribute("open") is None:
        fold.locator(":scope > summary").click(); walk.clicks += 1
    return fold.locator("form[action='/admin/rights']")
def grant_user(page, source_id: str, password: str, walk: Walk) -> None:
    walk.primary()
    walk.shot("users-and-rights")
    own_role = page.locator("tr#my-account td").nth(1).inner_text().split(",")[0].strip()
    everything = open_role(page, own_role, walk).locator("button[name=all_source]")  # the administrator's own account
    with page.expect_navigation(timeout=300000): everything.click(timeout=300000)
    page.wait_for_load_state("load"); walk.clicks += 1
    role = "walk_clerk"
    page.fill("form[action='/admin/roles/create'] input[name=role]", role)
    click(page, "form[action='/admin/roles/create'] button")
    page.fill("form[action='/admin/users/create'] input[name=username]", "walk_user")
    page.select_option("form[action='/admin/users/create'] select[name=role]", role)
    page.fill("form[action='/admin/users/create'] input[name=temporary_password]", password)
    click(page, "form[action='/admin/users/create'] button")
    form = open_role(page, role, walk)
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
            db.commit()  # without it the rows are thrown away when the file is closed
        cfg = rs.write_settings(rs.pack_settings(work / "packs"))
        svc = ConfigService()
        root = app_main.app_root(svc)
        model_dir = root / str(svc.engine_setting("app_model", "model_folder"))
        model_name = stage_walk_model(work, model_dir)
        url = f"http://127.0.0.1:{int(cfg.get('network.engine_port'))}"
        token_file = root / str(svc.engine_setting("app_main", "first_admin_token_file"))
        app = rs.App(work / "server.log", url)
        app.start()
        watch = ReadyWatch(work / "server.log")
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
            walk.done(bool(source_id) and rs.text("UI-SOURCE-TABLES-DONE") in page.locator("main").inner_text(), "source")
            walk.begin("3 Build and confirm")
            visible_link(page, rs.text("UI-SOURCE-GO-BUILD"), walk)
            walk.primary()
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
                if time.monotonic() - build_started > 30 and not page.locator("form[action='/admin/sources/stop']").count(): break
                time.sleep(1); page.reload(wait_until="domcontentloaded")
            state = "ready" if rs.text("UI-SOURCE-BUILD-READY") in body else "failed"
            for selector in ("form[action='/admin/data/recommended'] button", "form[action='/admin/data/confirm'] button"):
                if page.locator(selector).count():
                    click(page, selector)
            confirm_link(page, walk)
            build_seconds = time.monotonic() - build_started
            print(f"BUILD SECONDS {build_seconds:.1f}", flush=True)
            walk.done(state == "ready", "build-ready")
            menu(page, "w2.screen.step_check", walk)
            walk.begin("4 Check figures")
            click(page, "form[action='/admin/setup/check'] button")
            check_lines(page)
            rights_link = page.get_by_role("link", name=rs.text("UI-FLOW-OWN-RIGHTS-LINK"), exact=True)
            granted = rights_link.count() == 1 and rights_link.first.is_visible()
            if granted:  # the page says so and leads there; afterwards the person runs the check again
                visible_link(page, rs.text("UI-FLOW-OWN-RIGHTS-LINK"), walk)
                grant_user(page, source_id, passwords["user"], walk)
                menu(page, "w2.screen.step_check", walk)
                click(page, "form[action='/admin/setup/check'] button")
                check_lines(page)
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
            if not granted:
                menu(page, "UI-ADMIN-USERS", walk)
                grant_user(page, source_id, passwords["user"], walk)
            menu(page, "w2.screen.step_check", walk)
            page.fill("#setup-question", "What is total units in March 2025?")
            page.fill("#known-number", str(known))
            page.fill("#known-unit", "count")
            click(page, "form[action='/admin/setup/own-number'] button:not([name=reading_question])")
            right_text = page.locator("main").inner_text()  # the verdict and both numbers
            right = rs.text("UI-FLOW-NUMBER-SAME") in right_text and rs.shows(right_text, known)
            walk.shot("compare-right")
            menu(page, "w2.screen.step_check", walk)
            walk.primary("form[action='/admin/setup/own-number']")
            page.fill("#setup-question", "What is total units in March 2025?")
            page.fill("#known-number", str(known + 1))
            page.fill("#known-unit", "count")
            click(page, "form[action='/admin/setup/own-number'] button:not([name=reading_question])")
            wrong_text = page.locator("main").inner_text()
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
                runs = page.locator("table.run-table tbody tr").filter(
                    has=page.locator("td:nth-child(3)", has_text=rs.text("UI-ADMIN-UPDATE-TRIGGER-MANUAL")))
                status_text = runs.first.locator("td").first.inner_text() if runs.count() else ""
                if status_text: break
                time.sleep(1); page.reload(wait_until="domcontentloaded")
            update_ok = status_text.strip() == rs.text("UI-ADMIN-UPDATE-OK")
            walk.done(update_ok, "update", soft=True)
            menu(page, "w2.screen.step_publish", walk)
            walk.begin("6 Rights and Publish")
            walk.shot("publish-before")
            if not page.locator("form[action='/admin/publish'] button").is_enabled():
                walk.done(False, "publish-blocked")  # nobody else can get in: the walk cannot go on
            click(page, "form[action='/admin/publish'] button")
            published_at = time.monotonic()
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
                if "/login" in user.url:  # the sign-in page says why it comes (?notice=...)
                    rs.sign_in_on(user, url, "walk_user", passwords["next"])
            walk.name, walk.started, walk.clicks = "User sign-in", user_sign_in_started, walk.clicks - clicks_before_sign_in
            walk.done(True, "user-sign-in")
            if not user.url.endswith("/chat"): menu(user, "w2.screen.new_chat", walk)
            def question(name: str, text: str, picture: str, judge) -> float:
                walk.begin(name, "form[action='/ask']")
                seconds, wrong = 0.0, ""
                try:
                    seconds = ask(user, url, text)
                    article = user.locator("#answer article").last
                    offered = article.locator(".choices button")
                    if offered.count():  # asked back: the person takes the first reading, then the number is checked
                        walk.shot(picture + "-question-back")
                        print(f"ASKED BACK {name}: {walk.excerpt(article.inner_text())}", flush=True)
                        before = user.locator("#answer article").count(); offered.first.click(); walk.clicks += 1
                        user.wait_for_function("count => document.querySelectorAll('#answer article').length > count", arg=before, timeout=120000)
                        article = user.locator("#answer article").last
                    answer = article.inner_text()
                    # the asked figure: the answer itself, not the sources and row counts beside it
                    ok, wrong = judge("\n".join(article.locator(".answer-text, .answer-table").all_inner_texts()), answer)
                except Exception as exc:  # no answer: noted, the next question is still asked
                    ok, answer = False, f"no answer ({type(exc).__name__}). {walk.excerpt()}"
                print(f"ANSWER {name}: {text} -> {walk.excerpt(answer)}", flush=True)
                walk.done(ok, picture, soft=True, text=answer, wrong=wrong)
                return seconds
            def figures(ok: bool, asked: str):
                return ok, "" if ok or not other_number(asked) else "WRONG NUMBER"
            with contextlib.closing(sqlite3.connect(database)) as db:
                expected = db.execute("SELECT SUM(units) FROM shipment WHERE ship_date >= '2025-03-01' AND ship_date < '2025-04-01'").fetchone()[0]
                groups = db.execute("SELECT d.depot_id, d.depot_label, SUM(s.units) FROM shipment s JOIN depot d ON d.depot_id=s.depot_id WHERE s.ship_date >= '2025-03-01' AND s.ship_date < '2025-04-01' GROUP BY d.depot_label").fetchall()
                forbidden = db.execute("SELECT SUM(cost_amount) FROM staff_cost WHERE cost_date >= '2025-03-01' AND cost_date < '2025-04-01'").fetchone()[0]
            print(f"EXPECTED month={expected} by_depot={sorted(groups)} staff_cost(forbidden)={forbidden}", flush=True)
            examples: list = []
            def greeted(asked: str, answer: str):
                examples.extend(capability_examples(asked))
                return bool(examples) and rs.text("UI-NOT-ANSWERED") not in answer, ""
            first_answer = question("User 1 greeting", "Hello, what can you do?", "user-1-greeting", greeted)
            if first_answer:
                copies = user.locator("#answer article").last.locator("button[data-copy-answer]").count()
                walk.name = "First answer copy control"
                walk.done(copies > 0, "first-answer", soft=True)
            if examples:  # what the reply names must be answerable for this user
                question("User 1b named example", examples[0], "user-1b-example",
                         lambda asked, answer: (any(c.isdigit() for c in asked) and rs.text("UI-NOT-ANSWERED") not in answer, ""))
            question("User 2 monthly total", "What is total units in March 2025?", "user-2-month",
                     lambda asked, answer: figures(rs.shows(asked, expected), asked))
            question("User 3 breakdown by depot", "What is total units by depot in March 2025?", "user-3-depot",
                     lambda asked, answer: figures(all(shows_group(asked, key, label, value) for key, label, value in groups), asked))
            def made_up_word(asked: str, answer: str):
                named = svc.get_message("PLAN-SAY-NO-SPLIT") in answer
                return named and not other_number(asked), "WRONG NUMBER" if other_number(asked) else ""
            question("User 4 made-up split word", "What is total units in March 2025 by blurfle?", "user-4-choice", made_up_word)
            question("User 5 forbidden table", "What is total staff cost in March 2025?", "user-5-no-right",
                     lambda asked, answer: (refused_without_naming(answer, (svc.get_message("MSG-ACL-01"), rs.text("PLAN-SAY-NOT-FOUND"))),
                                     "WRONG NUMBER (the user may not see it)" if rs.shows(answer, forbidden) else ""))
            # the saved chat opened again: the greeting has no line under it that speaks of a record
            walk.begin("User 5b saved greeting opened again", "form[action='/ask']")
            talk = user.locator("#answer input[name=conversation_id]").last.input_value()
            menu(user, "w2.screen.new_chat", walk)
            with user.expect_navigation(timeout=300000):  # the saved chat, clicked in the list as a person does
                user.locator(f'a[href="/chat?conversation_id={talk}"]').first.click(timeout=300000)
            walk.clicks += 1
            saved = user.locator("article").first.inner_text()
            walk.done(rs.text("UI-CHAT-HIDDEN-GONE") not in saved, "user-5b-saved-greeting", soft=True, text=saved)
            waiting = rs.text("MSG-AI-09")
            until, ready = time.monotonic() + float(os.environ.get("WALK2_AI_WAIT", "600")), False
            while time.monotonic() < until and not ready:  # the same question until the answer no longer says "getting ready"
                ask(user, url, "What is total units in March 2025?")
                article = user.locator("#answer article").last
                said = article.inner_text()
                ready = waiting not in said
                if not ready: time.sleep(15)
            now = time.monotonic()
            print(f"AI {'READY' if ready else 'NOT READY'} {now - watch.began:.0f} s after the start, {now - published_at:.0f} s after "
                  "Publish; a question waits until the model has read this user's list of tables and columns in advance", flush=True)
            if ready:
                figure = "\n".join(article.locator(".answer-text, .answer-table").all_inner_texts())
                print(f"ANSWER with the AI ready: {walk.excerpt(said)}", flush=True)
                walk.begin("User 6 monthly total, AI ready", "form[action='/ask']")
                walk.done(rs.shows(figure, expected), "user-6-ai-ready", soft=True, text=said,
                          wrong="" if rs.shows(figure, expected) or not other_number(figure) else "WRONG NUMBER")
            else:
                walk.findings.append("FINDING the AI was not ready within the wait"); print(walk.findings[-1], flush=True)
            watch.stop.set()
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
            app_faults(work / "server.log", out)
if __name__ == "__main__":
    raise SystemExit("usage: walk2.py sqlite|excel output-folder" if len(sys.argv) != 3 or sys.argv[1] not in ("sqlite", "excel") else main(sys.argv[1], sys.argv[2]))
