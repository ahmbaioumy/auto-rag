"""Hunt for wrong numbers: the started app, asked the questions of hunt_questions.json in a real browser. Only records;
the judging is done afterwards against expected.json. The start of the app is scripts/corecheck's.

    python -u scripts/hunt/hunt.py --database northwind --ai off --out out
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import tempfile
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "corecheck"))
import run as core  # noqa: E402

real, rt, SETTINGS = core.real, core.rt, core.SETTINGS
LEARN_SECONDS = 2400


def main() -> int:
    from playwright.sync_api import sync_playwright

    args = argparse.ArgumentParser()
    args.add_argument("--database", required=True)
    args.add_argument("--ai", required=True)
    args.add_argument("--out", required=True)
    a = args.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    items = json.loads((HERE / "hunt_questions.json").read_text(encoding="utf-8"))[a.database]
    by_id = {i["id"]: i for i in items}
    work = Path(tempfile.mkdtemp(prefix="hunt-", dir=os.environ.get("RUNNER_TEMP") or None)).resolve()
    os.environ["PYTHONUTF8"] = "1"
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(os.environ["LOCALAPPDATA"]) / "ms-playwright"))
    os.environ["LOCALAPPDATA"] = str(work / "localappdata")
    admin_user, admin_pass = str(SETTINGS["admin_username"]), "Aa1-" + secrets.token_urlsafe(18)
    temporary, chosen = "Dd4-" + secrets.token_urlsafe(18), "Ee5-" + secrets.token_urlsafe(18)
    real.SECRETS.extend([admin_pass, temporary, chosen])
    sqlite_path, excel_path = work / "source.sqlite", work / "orchard_sales.xlsx"
    if a.database == "excel":
        core.make_excel_and_mirror(excel_path, sqlite_path)
    else:
        source = rt._read_yaml(HERE.parents[0] / "catalog" / "databases.yaml")["sources"][a.database]
        rt._download_source({"download_address": source["url"], "sha256": source["sha256"], "licence": source["licence"]},
                            sqlite_path, SETTINGS)
    loaded = real.write_settings({"sources": {"sql_connections": []}})
    from autorag import app_main
    from autorag.engine.config import ConfigService

    url = f"http://127.0.0.1:{int(loaded.get('network.engine_port'))}"
    token_file = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    log_path = work / "server.log"
    app = real.App(log_path, url)
    record: dict = {"database": a.database, "ai": a.ai, "setup": {}, "questions": []}

    def save() -> None:
        (out / "record.json").write_text(real.redact(json.dumps(record, indent=1, ensure_ascii=False)), encoding="utf-8")

    def submit(page, selector: str) -> None:
        with page.expect_navigation(timeout=300000):
            page.click(selector, timeout=300000)
        page.wait_for_load_state("load")

    try:
        model_file = core.install_local_model_assets(work)
        app.start(float(SETTINGS["startup_timeout_seconds"]))
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
            page.set_default_timeout(120000)
            page.goto(url + "/first-run")
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            real.SECRETS.append(token)
            page.fill("#setup_code", token)
            page.fill("#username", admin_user)
            page.fill("#password", admin_pass)
            page.fill("#confirm", admin_pass)
            submit(page, "button[type=submit]")
            real.sign_in_on(page, url, admin_user, admin_pass)

            page.goto(url + "/admin/model")
            page.select_option("select[name=model_file]", model_file)
            submit(page, "form[action='/admin/model/test'] button")
            deadline = time.monotonic() + 300
            while time.monotonic() < deadline:
                page.goto(url + "/admin/model")
                if "Status: Ready" in page.inner_text("body"):
                    break
                time.sleep(3)
            else:
                raise RuntimeError("model not ready")
            page.select_option("select[name=answers_questions]", a.ai)
            submit(page, "form[action='/admin/model/settings'] button")

            if a.database == "excel":
                page.goto(url + "/admin/sources")
                page.fill("#excel-workbook-path", f'"{excel_path}"')
                submit(page, "form[action='/admin/sources/excel/path-preview'] button")
                submit(page, "form[action='/admin/sources/excel/confirm'] button")
            else:
                real.fill_connection(page, url, a.database, sqlite_path)
            page.goto(url + "/admin/sources?select=all")
            if page.locator("form[action='/admin/sources/choice'] button").count():
                submit(page, "form[action='/admin/sources/choice'] button")
            submit(page, "form[action='/admin/sources/build'] button")
            record["setup"]["build"] = core.wait_for_build(timeout=900)
            record["setup"]["learned"] = core.wait_learned(page, url, LEARN_SECONDS)
            real.say(f"SETUP {record['setup']}")

            page.goto(url + "/admin/data")
            record["setup"]["data_before"] = page.inner_text("body")
            recommended = "form[action='/admin/data/recommended'] button"
            record["setup"]["recommended_buttons"] = page.locator(recommended).count()
            if record["setup"]["recommended_buttons"]:
                submit(page, recommended)
            tried: set = set()
            said = []
            while len(tried) < 60:
                page.goto(url + "/admin/understood")
                cards = page.locator("article.u-doubt:visible")
                keys = [cards.nth(i).get_attribute("data-doubt") for i in range(cards.count())]
                i = next((n for n, k in enumerate(keys) if k not in tried
                          and cards.nth(n).locator(".u-buttons button:not(.secondary)").count()), None)
                if i is None:
                    break
                tried.add(keys[i])
                button = page.locator(f'article.u-doubt[data-doubt="{keys[i]}"] .u-buttons button:not(.secondary)')
                said.append(" ".join(cards.nth(i).inner_text().split()))
                with page.expect_navigation():
                    button.click()
            record["setup"]["yes_pressed"] = said
            page.goto(url + "/admin/understood")
            record["setup"]["understood_after"] = page.inner_text("body")
            save()

            page.goto(url + "/admin/users")
            page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
            page.fill("form[action='/admin/roles/create'] input[name=role]", "reader")
            submit(page, "form[action='/admin/roles/create'] button[type=submit]")
            page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
            form = "form[action='/admin/users/create']"
            page.fill(form + " input[name=username]", "reader_one")
            page.select_option(form + " select[name=role]", "reader")
            page.fill(form + " input[name=temporary_password]", temporary)
            submit(page, form + " button[type=submit]")
            page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
            rights = page.locator("form[action='/admin/rights']").filter(has=page.locator("input[name=role][value='reader']"))
            boxes = rights.locator("input[type=checkbox][name^='r:']")
            for i in range(boxes.count()):
                boxes.nth(i).check()
            with page.expect_navigation():
                rights.locator("button[type=submit]").click()
            reader = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
            reader.set_default_timeout(120000)
            real.sign_in_on(reader, url, "reader_one", temporary)
            if reader.locator("#current_password").count():
                reader.fill("#current_password", temporary)
                reader.fill("#password", chosen)
                reader.fill("#confirm", chosen)
                submit(reader, "button[type=submit]")
                if reader.locator("#username").count():
                    real.sign_in_on(reader, url, "reader_one", chosen)

            def card() -> dict:
                """The newest card: its kind, what it says, the whole text and every button on it."""
                article = reader.locator("#answer article").last
                box = article.locator(".turn-answer")
                classes = (box.get_attribute("class") or "").split()
                answer = article.locator(".answer-text, .answer-table")
                return {"kind": next((k for k in ("result", "refusal", "ask-back") if k in classes), "other"),
                        "answer": "\n".join(answer.all_inner_texts()) if answer.count() else box.inner_text(),
                        "whole": article.inner_text(),
                        "choices": [t.strip() for t in article.locator(".choices button").all_inner_texts()],
                        "buttons": [t.strip() for t in article.locator("button").all_inner_texts()]}

            def chain(item: dict) -> list:
                return [*chain(by_id[item["after"]]), item] if "after" in item else [item]

            def walk(item: dict, presses: list) -> tuple[dict, list]:
                """A fresh chat page, the questions before, this question, then the buttons of `presses` one after another."""
                reader.goto(url + "/chat")
                before = []
                for earlier in chain(item)[:-1]:
                    core.ask_question(reader, earlier["q"])
                    seen = card()
                    if seen["kind"] == "ask-back" and core.offered(reader):
                        core.press(reader, core.offered(reader)[0])
                        seen["then"] = card()
                    before.append(seen)
                core.ask_question(reader, item["q"])
                seen = card()
                for place in presses:
                    core.press(reader, place)
                    seen = card()
                return seen, before

            if a.ai == "on":  # ask only once the AI takes part: until then the card says it is still getting ready
                deadline = time.monotonic() + 900
                while True:
                    reader.goto(url + "/chat")
                    core.ask_question(reader, items[0]["q"])
                    record["setup"]["ai_ready"] = "still getting ready" not in card()["whole"]
                    if record["setup"]["ai_ready"] or time.monotonic() > deadline:
                        break
                    time.sleep(20)
                real.say(f"AI ready {record['setup']['ai_ready']}")
            for item in items:
                entry = {"id": item["id"], "q": item["q"], "clicks": []}
                record["questions"].append(entry)
                try:
                    entry["first"], entry["before"] = walk(item, [])
                    todo = [[i] for i in range(len(entry["first"]["choices"]))]
                    while todo and len(entry["clicks"]) < 16:
                        presses = todo.pop(0)
                        try:
                            seen, _ = walk(item, presses)
                        except Exception as exc:  # noqa: BLE001
                            entry["clicks"].append({"presses": presses, "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
                            continue
                        labels, level = [], entry["first"]
                        for depth, place in enumerate(presses):
                            labels.append(level["choices"][place])
                            if depth + 1 < len(presses):
                                level = next(c["card"] for c in entry["clicks"] if c["presses"] == presses[:depth + 1])
                        entry["clicks"].append({"presses": presses, "labels": labels, "card": seen})
                        # buttons of the card that came: one level further, when they are new
                        if len(presses) < 2 and seen["choices"] and seen["choices"] != entry["first"]["choices"]:
                            todo.extend([*presses, i] for i in range(len(seen["choices"])))
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    entry["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
                real.say(f"Q {item['id']} {entry.get('first', {}).get('kind')} clicks={len(entry['clicks'])}")
                save()
            browser.close()
    finally:
        save()
        app.stop()
        if log_path.exists():
            (out / "server.log").write_text(real.redact(log_path.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
