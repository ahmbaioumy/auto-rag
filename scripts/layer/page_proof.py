"""run-layer L6c: in the really started app, with a real browser, the admin takes a Yes back and reads "New since" after an
update; one picture of each.

    python scripts/layer/page_proof.py <out folder>
"""
from __future__ import annotations

import contextlib, os, secrets, sqlite3, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "names4b")]
import run as names4b  # noqa: E402

rt, real, SETTINGS, STRINGS = names4b.rt, names4b.real, names4b.SETTINGS, names4b.STRINGS


def main(out_dir: str) -> None:
    from playwright.sync_api import sync_playwright

    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="layer6p-", dir=os.environ.get("RUNNER_TEMP"))).resolve()
    db = work / "source.sqlite"
    names4b.make_bakery(db)
    os.environ["PYTHONUTF8"] = "1"
    os.environ["LOCALAPPDATA"] = str(work / "localappdata")
    loaded = real.write_settings({"sources": {"sql_connections": []}})
    from autorag import app_main
    from autorag.engine.config import ConfigService

    url = f"http://127.0.0.1:{int(loaded.get('network.engine_port'))}"
    token = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    user, password = str(SETTINGS["admin_username"]), "Aa1-" + secrets.token_urlsafe(18)
    app = real.App(work / "server.log", url)
    app.start(float(SETTINGS["startup_timeout_seconds"]))
    try:
        client = rt.HttpPerson(url, SETTINGS)
        client.get("/first-run")
        rt._new_admin(client, token, password, user)  # noqa: SLF001
        _page, connected = rt._connect(client, db, "bakery")  # noqa: SLF001
        assert connected, "not connected"
        rt._save_all_tables(client)  # noqa: SLF001
        _page, _seconds, state = rt._build(client, SETTINGS, STRINGS)  # noqa: SLF001
        assert state == "ready", state
        _svc, _cfg, _r, _l, _a, store, _s = rt._app_data()  # noqa: SLF001

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 1100, "height": 800})

            def press(button) -> None:
                with page.expect_navigation():
                    button.click()

            def unfolded(css: str):
                block = page.locator(css).first
                block.evaluate("node => { node.open = true }")
                return block

            def understood(picture: str = "") -> str:
                page.goto(url + "/admin/understood")
                if picture:
                    page.screenshot(path=str(out / picture))
                return page.content()

            page.goto(url + "/login")
            page.fill("#username", user)
            page.fill("#password", password)
            press(page.locator("button[type=submit]"))

            assert "New since" not in understood(), "a list with nothing new"
            assert page.locator(".u-taken").count() == 0
            doubts = page.locator("article.u-doubt").count()
            assert doubts, "no question on the page"
            press(page.locator("article.u-doubt").first.get_by_role("button", name="Yes"))
            assert page.locator(".u-taken").count() == 1
            block = unfolded("details:has(> .u-taken)")
            block.screenshot(path=str(out / "1-take-back-1100.png"))
            press(block.get_by_role("button", name="Take back"))
            assert page.locator(".u-taken").count() == 0
            assert page.locator("article.u-doubt").count() == doubts, "the question is not asked again"
            print(f"RESULT take back: {doubts} questions, one answered Yes, taken back, {doubts} questions", flush=True)

            before = store.active_generation()
            with contextlib.closing(sqlite3.connect(db)) as conn, conn:
                conn.execute("ALTER TABLE crumb_sale ADD COLUMN tip_amount DECIMAL(8,2)")
                conn.execute("UPDATE crumb_sale SET tip_amount = 1.5")
            page.goto(url + "/admin/update")
            press(page.locator('form[action="/admin/update/run"] button'))
            end = time.monotonic() + 600
            while store.active_generation() == before:
                assert time.monotonic() < end, "no update"
                time.sleep(2)
            understood()
            block = unfolded("details.u-new")
            listed = block.inner_text()
            assert "tip amount" in listed, listed
            page.screenshot(path=str(out / "2-new-since-1100.png"))
            print("RESULT " + " | ".join(listed.splitlines()), flush=True)

            page.goto(url + "/admin/data")
            page.screenshot(path=str(out / "3-confirm-data-1100.png"), full_page=True)
            browser.close()
    finally:
        app.stop()


if __name__ == "__main__":
    main(sys.argv[1])
