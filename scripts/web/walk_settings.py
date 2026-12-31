"""Walk the settings pages of the new core in the real app: every page, change values, save, start the app again, see that
the values are still there and that the Build uses them; export, import with its preview; the data page of the new way
with 24 months and 120 columns. Pictures at 1100 and 1400 px; what a person must not see is checked on every page.

    python scripts/web/walk_settings.py OUTPUT-FOLDER        the walk (starts the app itself)
    python scripts/web/walk_settings.py serve                the app with a scripted model that notes what it was asked
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "web")]

import real_start as rs  # noqa: E402
from walk_watch import Watched, print_slow, timed_sources  # noqa: E402

BASE = "/admin/core-settings"
MARK = "WALK-OWN-SENTENCE"
USED = "WALK_SETTINGS_USED"  # where the served app notes, per call of the Build, what it was asked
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
    // a phone lets a wide table scroll inside its own box; on a desk screen it has to fit
    if (window.innerWidth > 500 && el.classList.contains('table-scroll') && el.scrollWidth > el.clientWidth + 2)
      found.push('a table does not fit');
  }
  return found;
}"""


class Noting:
    """The app's model adapter as far as the Build uses it: replies of the scripted good model, and a note per call."""

    def __init__(self) -> None:
        from scripts.coredata.step2_scripted import GoodModel

        self.model = GoodModel()

    def answering_adapter(self):
        return self

    def count_tokens(self, text):
        return None

    def complete_json(self, user_prompt, required_keys, *, system_prompt, schema, cancel, **_rest):
        items = schema["properties"]["items"]
        columns = set()
        if schema["title"] == "TableReply":
            columns = {v["properties"]["subject"]["enum"][0] for v in items["items"]["anyOf"]} - {"T1"}
        with open(os.environ[USED], "a", encoding="utf-8") as out:
            out.write(json.dumps({"mark": MARK in system_prompt, "columns": len(columns)}) + "\n")
        return {"parsed": json.loads(self.model.complete(system_prompt, user_prompt, schema, {}))}


def serve() -> int:
    from autorag import app_main

    factory = app_main.web_server_factory

    def noting_server(parts):
        server = factory(parts)
        server.app = Watched(server.app)
        server._source_controller.model_service = Noting()  # noqa: SLF001 - only the Build asks it
        return server

    app_main.web_server_factory = noting_server
    return app_main.main([])


class Pages:
    def __init__(self, out: Path, page) -> None:
        self.out, self.page, self.findings, self.number = out, page, [], 0

    def finding(self, name: str, what: str) -> None:
        line = f"FINDING {name}: {what}"
        if line not in self.findings:
            self.findings.append(line)
            print(line, flush=True)

    def check(self, name: str, ok: bool, what: str) -> None:
        print(f"{'OK' if ok else 'RED'} {name}: {what}", flush=True)
        if not ok:
            self.finding(name, what)

    def press(self, locator) -> None:
        with self.page.expect_navigation(timeout=120000):
            locator.click()
        self.page.wait_for_load_state("load")

    def button(self, key: str):
        return self.page.get_by_role("button", name=rs.text(key), exact=True)

    def red(self) -> list[str]:
        self.page.mouse.move(0, 0)
        found = self.page.locator("main button:visible:enabled, main a.button-link:visible")
        return [" ".join(b.inner_text().split()) for b in (found.nth(i) for i in range(found.count())) if b.evaluate(
            "el => { const p=document.createElement('i'); p.style.backgroundColor=getComputedStyle(document.documentElement)"
            ".getPropertyValue('--button'); document.body.append(p); const red=getComputedStyle(p).backgroundColor; p.remove();"
            " return getComputedStyle(el).backgroundColor===red; }")]

    def look(self, name: str, keys=(), one_red: bool = True) -> None:
        self.number += 1
        name = f"{self.number:02d}-{name}"
        for width in (390, 1100, 1400):
            self.page.set_viewport_size({"width": width, "height": 800})
            self.page.screenshot(path=str(self.out / f"{name}-{width}.png"), full_page=True)
            self.page.screenshot(path=str(self.out / f"{name}-{width}-top.png"))
            for what in self.page.evaluate(LAYOUT):
                self.finding(name, f"at {width} px {what}")
        self.page.set_viewport_size({"width": 1100, "height": 800})
        red = self.red()
        if one_red and len(red) != 1:
            self.finding(name, f"{len(red)} red buttons: {red}")
        words = self.page.locator("main").inner_text()
        for key in keys:
            if re.search(rf"\b{key}\b", words):
                self.finding(name, f"internal name on the page: {key}")
        for found in set(re.findall(r"\b(?:CORE|BUILD|UI|MSG)-[A-Z][A-Z0-9-]{2,}\b", words)):
            self.finding(name, f"text id on the page: {found}")


def build(pages: Pages, url: str, database: Path) -> None:
    """Connect one database and start the Build of the new way; wait until it has ended."""
    page = pages.page
    rs.fill_connection(page, url, "calls", database)
    page.goto(url + "/admin/sources?connection=calls&edit_tables=1")
    pages.press(page.get_by_role("button", name=rs.text("UI-SOURCE-SAVE-TABLES"), exact=True))
    page.goto(url + "/admin/data")
    consent = page.locator("form[action='/admin/sources/storage-consent'] button")
    if consent.count():
        pages.press(consent)
    start = page.locator("form[action='/admin/sources/build'] button")
    if start.count():
        pages.press(start)
    began = time.monotonic()
    used = Path(os.environ[USED])
    while time.monotonic() - began < 600:
        time.sleep(3)
        timed_sources(pages, url)
        if used.is_file() and not page.locator("form[action='/admin/sources/stop']").count():
            return
    raise RuntimeError("the build did not end: " + page.locator("main").inner_text()[:800])


def main(out_arg: str) -> int:
    from playwright.sync_api import sync_playwright

    from autorag import app_main
    from autorag.engine import core_options, finished_layer
    from autorag.engine.config import ConfigService
    from autorag.tests.test_finished_layer_map import invented
    from scripts.coredata import make_data

    out = Path(out_arg).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="walk_settings_", dir=os.environ.get("RUNNER_TEMP") or None))
    os.environ[USED] = str(work / "used.jsonl")
    password = "Aa1-" + secrets.token_urlsafe(18)
    rs.SECRETS.append(password)
    keys = sorted({rule.key for rule in core_options.rules().values() if "_" in rule.key})
    app = pages = None
    try:
        database = Path(make_data.build(work / "data", 200)["outputs"][0]["sqlite"])
        rs.make_pack(work / "packs" / rs.PACK_ID)
        cfg = rs.write_settings(rs.pack_settings(work / "packs"))
        svc = ConfigService()
        root = app_main.app_root(svc)
        settings_file = app_main.settings_path(None, svc)
        token_file = root / str(svc.engine_setting("app_main", "first_admin_token_file"))
        url = f"http://127.0.0.1:{int(cfg.get('network.engine_port'))}"
        app = rs.App(work / "server.log", url, command=(str(Path(__file__).resolve()), "serve"))
        app.start()

        def saved(section: str, key: str):
            return ConfigService(user_config_path=settings_file).engine_setting(section, key)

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
            # every page
            page.goto(url + "/admin")
            pages.press(page.locator(f"main a[href='{BASE}']"))
            pages.look("start", keys)
            for group in ("reading", "joining", "checks", "chat", "copy", "pages"):
                page.goto(f"{url}{BASE}/group/{group}")
                pages.look(f"group-{group}", keys)
            page.goto(f"{url}{BASE}/group/chat")
            pages.check("chat-groups-closed", page.locator("main article.opt:visible").count() <= 8
                        and page.locator("main details.more").count() > 0,
                        "no more than eight chat settings are open by default")
            page.goto(f"{url}{BASE}?q=whole+question")
            chat_hit = page.locator("main a[href*='/group/chat?at=']").first
            pages.check("chat-search", chat_hit.count() == 1, "search finds a setting inside a closed chat group")
            if chat_hit.count():
                chat_hit.click()
                pages.check("chat-search-open", page.locator("main details.chat-more[open]").count() > 0,
                            "search opens the group containing the setting")
                pages.look("chat-search-open")
            # an error inside a closed list: open, in view, nothing lost
            page.goto(f"{url}{BASE}/group/chat")
            page.locator("main details.advanced > summary").click()
            group = page.locator("main details.chat-more:has(input[type=number])").first
            field = group.locator("input[type=number]").first.get_attribute("name")
            group.locator("summary").first.click()
            page.locator(f"input[name='{field}']").fill("100000000")
            group.locator("summary").first.click()
            pages.press(pages.button("CORE-SAVE"))
            wrong = page.locator(f"input[name='{field}']")
            page.wait_for_timeout(300)
            pages.check("error-in-list", wrong.is_visible() and wrong.input_value() == "100000000" and wrong.evaluate(
                "el => { const box=el.getBoundingClientRect(); return box.top >= 0 && box.bottom <= innerHeight; }"),
                "a refused value inside a list is open, in view and still as typed")
            page.screenshot(path=str(out / "error-in-list-1100-view.png"))
            pages.look("error-in-list", keys)
            # two clicks on Save before the answer is there: one request
            sent = []
            page.on("request", lambda request: sent.append(request.url) if request.method == "POST" else None)
            page.goto(f"{url}{BASE}/group/reading")
            with page.expect_navigation():
                page.evaluate("setTimeout(() => { const f = document.querySelector('form.core-form');"
                              " f.requestSubmit(); f.requestSubmit(); }, 0)")
            page.wait_for_load_state("load")
            pages.check("sent-once", len(sent) == 1, f"a second click does not send the form again ({len(sent)} sent)")
            # without JavaScript every list is open
            plain = browser.new_context(java_script_enabled=False, storage_state=page.context.storage_state(),
                                        viewport={"width": 390, "height": 800}).new_page()
            plain.goto(f"{url}{BASE}/group/chat")
            pages.check("no-script", plain.locator("main article.opt:visible").count()
                        == plain.locator("main article.opt").count() > 8, "without JavaScript every chat setting is shown")
            plain.context.close()
            page.goto(f"{url}{BASE}/group/checks")
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            pages.check("sticky-save", page.locator("main form.core-form .save-bar > button").evaluate(
                "el => { const box=el.getBoundingClientRect(); return box.top >= 0 && box.bottom <= innerHeight; }"),
                "the single save button stays on screen at the end of a long settings page")
            pages.look("sticky-save")
            page.goto(f"{url}{BASE}/group/checks?open=1")
            pages.look("group-checks-more-open", keys)
            page.goto(url + BASE + "/instructions")
            pages.look("instructions")
            page.goto(url + BASE + "?q=people")
            pages.look("search", keys)
            # change and save
            page.goto(url + BASE + "/group/checks")
            page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
            page.fill("input[name='v:generated_measures.person_value_share']", "5")
            pages.press(pages.button("CORE-SAVE"))
            pages.look("share-confirm", keys)
            pages.check("share-confirm", abs(saved("generated_measures", "person_value_share") - 0.8) < 1e-12,
                        "the protected percent waits for confirmation")
            pages.press(pages.button("CORE-CONFIRM"))
            page.goto(url + BASE + "/group/checks")
            pages.look("share-percent", keys)
            pages.check("share-percent", abs(saved("generated_measures", "person_value_share") - 0.05) < 1e-12,
                        "five percent is stored as the original fraction")
            page.goto(url + BASE + "/group/checks")
            page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
            page.fill("input[name='v:generated_measures.person_value_share']", "101")
            pages.press(pages.button("CORE-SAVE"))
            pages.look("share-refused", keys)
            pages.check("share-refused", abs(saved("generated_measures", "person_value_share") - 0.05) < 1e-12,
                        "a percentage outside the allowed range is refused")
            page.goto(url + BASE + "/group/reading")
            page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
            page.fill("input[name='v:build.read_columns']", "99")
            pages.press(pages.button("CORE-SAVE"))
            pages.look("refused", keys)
            pages.check("refused", saved("build", "read_columns") == 4, "a value out of range saves nothing")
            page.fill("input[name='v:build.read_columns']", "2")
            page.check("input[name='v:build_route.new_build']")
            pages.press(pages.button("CORE-SAVE"))
            pages.look("saved", keys)
            page.goto(url + BASE + "/group/checks")
            page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
            page.fill("input[name='v:generated_measures.min_persons_in_group']", "7")
            pages.press(pages.button("CORE-SAVE"))
            pages.look("second-yes", keys)
            pages.check("second-yes", saved("generated_measures", "min_persons_in_group") == 5, "not saved before the yes")
            pages.press(pages.button("CORE-CONFIRM"))
            page.goto(url + BASE + "/instructions")
            page.locator("details.opt").first.locator("summary").click()
            box = page.locator("textarea[name='v:build_read_table_prompt']")
            box.fill(box.input_value() + " " + MARK)
            pages.press(pages.button("CORE-SAVE"))
            pages.press(pages.button("CORE-CONFIRM"))
            # start the app again
            app.stop()
            app.start()
            rs.sign_in_on(page, url, "walk_admin", password)
            page.goto(url + BASE + "/group/reading")
            pages.look("after-start-again", keys)
            kept = (page.input_value("input[name='v:build.read_columns']") == "2"
                    and page.is_checked("input[name='v:build_route.new_build']")
                    and saved("generated_measures", "min_persons_in_group") == 7
                    and abs(saved("generated_measures", "person_value_share") - 0.05) < 1e-12)
            pages.check("start-again", kept, "the saved values are still there")
            # a second yes for a setting inside a closed list leads back to it
            page.goto(url + BASE + "/group/checks")
            page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
            page.fill("input[name='v:generated_measures.person_distinct_share']", "33")
            pages.press(pages.button("CORE-SAVE"))
            pages.press(pages.button("CORE-CONFIRM"))
            back = page.locator("input[name='v:generated_measures.person_distinct_share']")
            page.wait_for_timeout(300)
            pages.check("back-to-setting", back.is_visible() and back.input_value() == "33" and back.evaluate(
                "el => { const box=el.getBoundingClientRect(); return box.top >= 0 && box.bottom <= innerHeight; }"),
                "after the second yes the setting is open and in view")
            page.screenshot(path=str(out / "back-to-setting-1100-view.png"))
            # export, import with its preview
            page.goto(url + BASE + "/file")
            pages.look("file", keys)
            exported = json.loads(page.request.get(url + BASE + "/export").text())
            pages.check("export", exported["build"]["read_columns"] == 2, "the file holds the saved value")
            exported["build"]["max_codes"] = 20
            exported["generated_measures"]["min_persons_in_group"] = 2
            page.fill("#core-payload", json.dumps(exported))
            pages.press(pages.button("CORE-IMPORT-SHOW"))
            pages.look("import-preview", keys)
            pages.press(pages.button("CORE-IMPORT-CONFIRM"))
            pages.check("import", saved("build", "max_codes") == 20
                        and saved("generated_measures", "min_persons_in_group") == 7,
                        "the plain value came in, the protected one stayed")
            # the Build uses the saved values
            build(pages, url, database)
            calls = [json.loads(line) for line in Path(os.environ[USED]).read_text(encoding="utf-8").splitlines()]
            read = [c for c in calls if c["mark"]]
            pages.check("build", bool(read), f"the saved instruction reached the AI in {len(read)} of {len(calls)} calls")
            pages.check("build", bool(read) and max(c["columns"] for c in read) <= 2,
                        f"columns in one call of the Build: {sorted({c['columns'] for c in read})}")
            # the data page of the new way, 24 months and 120 columns
            finished_layer.save(settings_file, finished_layer.facts(*invented()))
            page.goto(url + "/admin/data")
            pages.look("data-page")
            pages.check("data-columns", page.locator("details.layer-table:not([open])").count() == 1
                        and page.locator("details.layer-column").count() == 120
                        and page.locator("details.layer-column:visible").count() == 1,
                        "the column that needs attention is visible, the 119 finished ones are closed")
            pages.check("data-search", page.locator("input.layer-search").count() == 1,
                        "the finished table has a column search")
            page.locator("input.layer-search").fill("Order figure 119")
            pages.check("data-search-result", page.locator("details.layer-column:visible").count() == 1,
                        "column search filters the closed list")
            pages.look("data-search")
            page.locator("input.layer-search").fill("")
            page.locator("details.layer-table > summary").click()
            pages.look("data-list-open")
            page.locator("details.layer-column", has_text="Order figure 0").first.locator("summary").click()
            pages.look("data-page-column-open")
            plain = browser.new_context(java_script_enabled=False, storage_state=page.context.storage_state()).new_page()
            plain.goto(url + "/admin/data")
            pages.check("no-script-data", plain.locator("details.layer-column:visible").count() == 120
                        and not plain.locator("input.layer-search").is_visible(),
                        "without JavaScript the list is open and there is no dead search box")
            plain.context.close()
            browser.close()
        print(f"FINDINGS {len(pages.findings)}", flush=True)
        (out / "findings.txt").write_text("\n".join(pages.findings) + "\n", encoding="utf-8")
        return 1 if pages.findings else 0
    except Exception as exc:  # noqa: BLE001
        print(f"WALK RED {type(exc).__name__}: {rs.redact(exc)}", flush=True)
        if pages is not None:
            with contextlib.suppress(Exception):
                pages.look("failed", one_red=False)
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
        raise SystemExit("usage: walk_settings.py output-folder | serve")
    raise SystemExit(serve() if sys.argv[1] == "serve" else main(sys.argv[1]))
