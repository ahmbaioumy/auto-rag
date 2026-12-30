"""Walk the report rules in the real app: one call list, Build with a scripted model, Publish, add a workbook with
macros, the questions by their buttons, Publish, one chat question by the rule's name. Pictures wide and phone.

    python scripts/web/walk_rules.py OUTPUT-FOLDER        the walk (starts the app itself)
    python scripts/web/walk_rules.py serve                the app with the scripted model and the rules switched on
"""
from __future__ import annotations

import contextlib
import json
import os
import secrets
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "web")]

import real_start as rs  # noqa: E402
import walk_build as wb  # noqa: E402

PATH = "/admin/report-rules"
WIDTHS = (1100, 390)


def serve() -> int:
    return wb.serve()  # the rules are on as the app ships


class Pages(wb.Pages):
    def picture(self, name: str) -> None:
        self.number += 1
        name = f"{self.number:02d}-{name}"
        for width in WIDTHS:
            self.page.set_viewport_size({"width": width, "height": 800})
            self.page.screenshot(path=str(self.out / f"{name}-{width}.png"), full_page=True)
            for what in self.page.evaluate(wb.LAYOUT):
                self.finding(name, f"at {width} px {what}")
        self.page.set_viewport_size({"width": 1100, "height": 800})
        print(f"PAGE {name}: " + " ".join(self.page.locator("main").inner_text().split())[:900], flush=True)


def open_question(pages: Pages, url: str, words: str) -> None:
    """The overview's own link of the calculation `words`, page by page."""
    page = pages.page
    for number in range(5):
        page.goto(url + PATH + f"?page={number}")
        card = page.locator("section.card").filter(has=page.get_by_role("heading", name=words, exact=True))
        link = card.locator("a.button-link")
        if link.count():
            pages.press(link.first)
            return
    raise RuntimeError(f"no question for {words!r} on the overview")


def grant(pages: Pages, url: str) -> None:
    page = pages.page
    page.goto(url + "/admin/users")
    forms = page.locator("form[action='/admin/rights']").count()
    for number in range(forms):
        page.goto(url + "/admin/users")
        page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        rights = page.locator("form[action='/admin/rights']").nth(number)
        boxes = rights.locator("input[type=checkbox][name^='r:calls']")
        for place in range(boxes.count()):
            boxes.nth(place).check()
        if boxes.count():
            pages.press(rights.locator("button[type=submit]"))


def cards(pages: Pages, url: str) -> list[str]:
    """The text of every card of the overview, page by page."""
    found: list[str] = []
    for number in range(8):
        pages.page.goto(url + PATH + f"?page={number}")
        here = pages.page.locator("main section.card").all_inner_texts()
        if not here or all(text in found for text in here):
            break
        found += [text for text in here if text not in found]
    return [" ".join(text.split()) for text in found]


def planted(pages: Pages, url: str, work: Path, fixture) -> None:
    """A workbook with six planted errors and 200 equal formulas, through the pages; then one right figure in the chat."""
    page = pages.page
    book = work / "data" / fixture.PLANTED
    book.write_bytes(fixture.planted_workbook())
    page.goto(url + PATH + "/add")
    page.set_input_files("#report", str(book))
    pages.press(page.locator("#rule-add button[type=submit]"))
    pages.picture("planted-overview")
    said = cards(pages, url)
    for text in said:
        print("CARD " + text[:400], flush=True)

    def expect(what: str, *words: str) -> None:
        if not any(all(word.casefold() in text.casefold() for word in words) for text in said):
            pages.finding("planted", f"{what}: no card says {words}")

    expect("range too short", "does not cover the whole list", "799")
    expect("total counted twice", "does not cover the whole list", "901")
    expect("typed number", "typed value at B3")
    expect("wrong condition limit", "quick calls", "Differs from your report")
    expect("wrong column", "caller talk time", "Differs from your report")
    expect("old saved result", "waiting seconds", "Differs from your report")
    expect("a count the app cannot calculate is said on its card", "talk entries", "cannot count")
    groups = [text for text in said if "number of rows" in text.casefold() and "Answer" in text]
    print(f"QUESTIONS for the 200 equal formulas: {len(groups)}", flush=True)
    if len(groups) != 1:
        pages.finding("planted", f"200 equal formulas make {len(groups)} questions, not 1")
    open_question(pages, url, "overall talk time")
    pages.picture("planted-question")
    pages.press(page.locator("button[name=choice][value=yes]"))
    page.goto(url + PATH)
    pages.press(page.locator(f"form[action='{PATH}/publish'] button"))
    page.goto(url + "/chat")
    page.fill("#question", "What is the overall talk time?")
    with page.expect_response(lambda r: r.url.endswith("/ask") and r.request.method == "POST", timeout=600000):
        page.locator("form[action='/ask'] button[type=submit]").first.click()
    page.wait_for_timeout(1500)
    pages.picture("chat-by-formula")
    said_now = page.locator("body").inner_text()
    if str(fixture.TALK) not in said_now.replace(",", "") or fixture.PLANTED not in said_now:
        pages.finding("chat", f"the chat does not show {fixture.TALK} with the report's name")


def main(out_arg: str) -> int:
    from playwright.sync_api import sync_playwright

    from autorag import app_main
    from autorag.engine.config import ConfigService
    from autorag.tests import report_rules_fixture as fixture

    out = Path(out_arg).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="walk_rules_", dir=os.environ.get("RUNNER_TEMP") or None))
    password = "Aa1-" + secrets.token_urlsafe(18)
    rs.SECRETS.append(password)
    app = pages = None
    try:
        (work / "data").mkdir()
        database = fixture.database(work / "data" / "calls.sqlite")
        book = work / "data" / fixture.BOOK
        book.write_bytes(fixture.workbook())
        rs.make_pack(work / "packs" / rs.PACK_ID)
        cfg = rs.write_settings(rs.pack_settings(work / "packs"))
        svc = ConfigService()
        root = app_main.app_root(svc)
        token_file = root / str(svc.engine_setting("app_main", "first_admin_token_file"))
        url = f"http://127.0.0.1:{int(cfg.get('network.engine_port'))}"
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
            wb.connect(pages, url, "calls", database)
            page.goto(url + "/admin/data")
            consent = page.locator("form[action='/admin/sources/storage-consent'] button")
            if consent.count():
                pages.press(consent)
            build = page.locator("form[action='/admin/sources/build'] button")
            if build.count():
                pages.press(build)
            began = time.monotonic()
            while not page.locator(f"main a[href='{wb.PATH}']").count():
                if time.monotonic() - began > 900:
                    raise RuntimeError("no questions after 900 s: " + page.locator("main").inner_text()[:800])
                time.sleep(2)
                page.goto(url + "/admin/data")
            data_root = next(root.rglob("build_journal.sqlite")).parent
            pages.press(page.locator(f"main a[href='{wb.PATH}']"))
            wb.answer_pages(pages, url, data_root)  # ends with the first Publish
            pages.findings.clear()  # the Build pages have their own walk
            grant(pages, url)

            page.goto(url + "/admin/sources")
            pages.picture("data-sources")
            page.goto(url + PATH)
            pages.picture("nothing-added")
            page.goto(url + PATH + "/add")
            pages.picture("add")
            page.set_input_files("#report", str(book))
            pages.press(page.locator("#rule-add button[type=submit]"))
            pages.picture("overview")
            show = page.locator("main summary")
            if show.count():
                show.first.click()
                pages.picture("overview-lines")
            else:
                pages.finding("overview", "no 'Show the lines' on a calculation that was not understood")

            open_question(pages, url, "calls offered")
            pages.picture("question-same")
            pages.press(page.locator("button[name=choice][value=yes]"))
            open_question(pages, url, "answer rate")
            pages.picture("question-two-numbers")
            if "secondary" not in (page.locator("button[name=choice][value=yes]").get_attribute("class") or ""):
                pages.finding("question", "Yes is the red button although the numbers differ")
            pages.press(page.locator("button[name=choice][value=yes]"))
            if "Differs from your report." not in page.locator("main").inner_text():
                pages.finding("overview", "after the Yes it is not said that the figure differs from the report")
            open_question(pages, url, "answered fast")
            pages.picture("question-which-way")
            pages.press(page.get_by_role("button", name="Use the way of ForClient", exact=True))
            page.goto(url + PATH)
            pages.picture("overview-before-publish")
            if page.locator("main a[href*='question=']").count():
                pages.finding("overview", "a question is still open after every question was answered")
            pages.press(page.locator(f"form[action='{PATH}/publish'] button"))
            pages.picture("published")

            page.goto(url + "/chat")
            page.fill("#question", "What is the answered fast?")
            with page.expect_response(lambda r: r.url.endswith("/ask") and r.request.method == "POST", timeout=600000):
                page.locator("form[action='/ask'] button[type=submit]").first.click()
            page.wait_for_timeout(1500)
            pages.picture("chat-by-rule")
            said = page.locator("body").inner_text()
            wanted = sum(1 for row in fixture.rows() if row[2] <= 30)
            if str(wanted) not in said.replace(",", "") or fixture.BOOK not in said:
                pages.finding("chat", f"the chat does not show {wanted} with the report's name")
            planted(pages, url, work, fixture)
            browser.close()
        print(f"FINDINGS {len(pages.findings)}", flush=True)
        (out / "findings.txt").write_text("\n".join(pages.findings) + "\n", encoding="utf-8")
        return 1 if pages.findings else 0
    except Exception as exc:  # noqa: BLE001
        print(f"WALK RED {type(exc).__name__}: {rs.redact(exc)}", flush=True)
        if pages is not None:
            with contextlib.suppress(Exception):
                pages.picture("failed")
                print("FAILED PAGE " + rs.redact(pages.page.locator("body").inner_text())[:1500], flush=True)
        return 1
    finally:
        if app is not None:
            app.stop()
            with contextlib.suppress(OSError):
                log = (work / "server.log").read_text(encoding="utf-8", errors="replace")
                (out / "server.log").write_text(rs.redact(log), encoding="utf-8")
                for line in [ln for ln in log.splitlines() if "Traceback" in ln or "Error" in ln or "reason=" in ln][-30:]:
                    print("APP LOG " + rs.redact(line)[:500], flush=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: walk_rules.py output-folder | serve")
    raise SystemExit(serve() if sys.argv[1] == "serve" else main(sys.argv[1]))
