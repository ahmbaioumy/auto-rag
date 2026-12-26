"""pages2: clicks from the first start to the first answer in the really started app (CI only), with pictures at 1100 and 360 px.
Reuses the loop proof (app start, first admin, keyless database). Every press of a link or button counts; typing does not."""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

import loop_proof as lp
import nokeys

rt, real = lp.rt, lp.real
QUESTION = "What is the number of tracks per genre name?"
OWN_SQL = "SELECT g.Name, COUNT(*) FROM Track t JOIN Genre g ON g.GenreId = t.GenreId GROUP BY g.Name"
TRUE_LINK = ("Track.GenreId", "Genre.GenreId")


def walk(loop, keyless: bool, notes: list) -> None:
    page = loop.page

    def shot(name: str) -> None:
        real.pictures(loop, page, f"{loop.part}-{name}")

    def mark(what: str) -> None:
        notes.append(f"{loop.clicks:>3}  {what}")
        print(notes[-1], flush=True)

    loop.first_admin()
    mark(f"first administrator made and signed in; lands on {page.url.split('/', 3)[-1]}")
    shot("01-after-sign-in")
    loop.click("a[href='/admin']")
    shot("02-admin-home")
    mark("Administration")
    loop.click("main a.button-link[href='/admin/sources']")  # the start page's "Connect the data"
    shot("03-sources")
    mark("Connect the data")
    if loop.has("a[href*='add=1']") and not loop.has("a[href*='kind=sqlite']"):
        loop.click("a[href*='add=1']")
    loop.click("a[href*='kind=sqlite']")
    page.fill("#sqlite-name", "public_db")
    page.fill("#sqlite-database", str(loop.database))
    loop.click("#sqlite-source-form button[type=submit]")
    shot("04-connected")
    mark("source connected")
    boxes = "form[action='/admin/sources/choice'] input[type=checkbox]"  # all chosen already: nothing to press
    if page.locator(boxes + ":not(:checked)").count() or not page.locator(boxes).count():
        loop.click("a[href*='select=all']")
        loop.click("form[action='/admin/sources/choice'] button")
        shot("04b-tables")
        mark("Select all shown, Save table choice")
    loop.click("form[action='/admin/sources/build'] button")
    end = time.monotonic() + 300
    while time.monotonic() < end and str(real.build_state().get("state") or "") in ("", "running"):
        time.sleep(1)
    assert real.build_state().get("state") == "ready", real.build_state()
    page.reload()
    shot("05-built")
    mark("Build")
    loop.go("/admin/data")
    shot("06-confirm")
    mark("Confirm data page")
    if loop.has("form[action='/admin/data/confirm']"):
        loop.click("form[action='/admin/data/confirm'] button")
        mark("source review confirmed")
    loop.click("form[action='/admin/data/recommended'] button")
    shot("07-after-accept-all")
    mark("Accept all recommended")
    if loop.has("form[action='/admin/data/links/recommended']"):
        loop.click("form[action='/admin/data/links/recommended'] button")
        mark("Accept all of these (links)")
    for item in page.locator("li[data-state]").all():
        line = item.locator("p").first.text_content() or ""
        if f"{TRUE_LINK[0]} \u2192 {TRUE_LINK[1]}" in line:
            state = item.get_attribute("data-state")
            notes.append(f"true link {TRUE_LINK} is {state}")
            yes = item.locator("form:has(input[name=choice][value=accept]) button")
            if state != "confirmed" and yes.count():
                if not yes.is_visible():  # every closed fold around it is one click of a person
                    loop.clicks += item.evaluate("""el => { let n = 0; for (let d = el.closest('details'); d;
                        d = d.parentElement.closest('details')) { if (!d.open) { d.open = true; n++ } } return n }""")
                loop.clicks += 1
                with page.expect_navigation():
                    yes.click()
                mark("Yes on the link")
            break
    shot("08-confirmed")
    loop.go("/admin/users")
    shot("09-rights")
    mark("rights page")
    admin = page.locator("form[action='/admin/rights']:has(input[name=role][value='admin'])")
    loop.clicks += 2  # open the role, then the button
    page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
    with page.expect_navigation():
        admin.locator("button[name=all_source]").click()
    shot("10-rights-given")
    mark("All tables of this source")
    loop.go("/admin")
    shot("11-home-again")
    loop.go("/chat")
    mark("Chat")
    page.fill("#question", QUESTION)
    loop.clicks += 1
    page.click("form.ask-form button[type=submit]")
    page.wait_for_selector("#answer .card-title, #answer .answer-text, #answer table", timeout=120000)
    mark("question sent")
    shot("12-first-reply")
    with contextlib.closing(sqlite3.connect(loop.database)) as conn:
        key = conn.execute(OWN_SQL).fetchall()

    def right() -> bool:
        cells = [c.strip() for c in page.inner_text("#answer").replace("\t", "\n").replace(":", "\n").replace(",", "").splitlines() if c.strip()]
        return all(name in cells and str(count) in cells[cells.index(name):cells.index(name) + 2] + cells[cells.index(name):][:3]
                   for name, count in key)

    if not right() and page.locator("#answer button[name=question]").count():
        notes.append("asked back: " + page.inner_text("#answer")[:300].replace("\n", " "))
        loop.clicks += 1
        page.locator("#answer button[name=question]").first.click()
        time.sleep(5)
        mark("chose the offered reading")
        shot("13-chosen")
    notes.append("ANSWER " + page.inner_text("#answer")[:400].replace("\n", " | "))
    notes.append(f"RIGHT={right()}  CLICKS TO FIRST ANSWER={loop.clicks}  BAR={25 if keyless else 20}")


def main() -> int:
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    part, out = sys.argv[1], Path(sys.argv[2]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="pages2-", dir=os.environ.get("RUNNER_TEMP"))).resolve()
    old = os.environ["LOCALAPPDATA"]
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(old) / "ms-playwright"))
    os.environ["LOCALAPPDATA"] = str(root / "localappdata")
    os.environ["PYTHONUTF8"] = "1"
    loop = lp.Loop(part, out, root)
    notes: list = []
    keyless = part == "keyless"
    try:
        if keyless:
            nokeys.prepare(loop, "nokeys-chinook")
        else:
            rt._download_source(rt._read_yaml(rt.ROOT / lp.SET["dataset"] / "source.yaml"), loop.database, loop.settings)
        loaded = real.write_settings({"sources": {"sql_connections": []}})
        loop.url = f"http://127.0.0.1:{int(loaded.get('network.engine_port'))}"
        loop.app = real.App(loop.root / "server.log", loop.url, ("scripts/result/loop_start.py", str(loop.clock)))
        loop.app.start(float(loop.settings["startup_timeout_seconds"]))
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            loop.page = browser.new_context().new_page()
            loop.page.set_default_timeout(int(lp.SET["page_wait_seconds"]) * 1000)
            try:
                walk(loop, keyless, notes)
            except Exception:
                real.pictures(loop, loop.page, f"{part}-failed")
                raise
            finally:
                browser.close()
    finally:
        (out / f"clicks-{part}.txt").write_text(real.redact("\n".join(notes + loop.picture_faults)), encoding="utf-8")
        if loop.app is not None:
            loop.app.stop()
        log = root / "server.log"
        if log.exists():
            (out / f"server-{part}.log").write_text(real.redact(log.read_text(encoding="utf-8", errors="replace")[-100000:]),
                                                    encoding="utf-8")
        os.environ["LOCALAPPDATA"] = old
        shutil.rmtree(root, ignore_errors=True)
    return 0 if any(n.startswith("RIGHT=True") for n in notes) else 1


if __name__ == "__main__":
    sys.exit(main())
