"""Real check of the slow-PC message on the started app with the real model: missing file, time-out, slow PC."""
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "corecheck"))
import run as core  # noqa: E402
import yaml  # noqa: E402

real, SETTINGS = core.real, core.SETTINGS
S = yaml.safe_load((REPO / "autorag" / "ui" / "strings.proposal.yaml").read_text(encoding="utf-8"))
G1 = REPO / "autorag" / "config" / "g1_config.yaml"


def threads(old: int, new: int) -> None:
    text = G1.read_text(encoding="utf-8")
    was = f"  cpu_threads:\n    default: {old}\n"
    assert text.count(was) == 1
    G1.write_text(text.replace(was, f"  cpu_threads:\n    default: {new}\n"), encoding="utf-8")


def sentence(text: str) -> None:
    (REPO / "autorag" / "ui" / "strings.proposal.yaml").write_text(text, encoding="utf-8")


def main() -> int:
    from playwright.sync_api import sync_playwright

    out = Path("out/slowpc").resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="slowpc-", dir=os.environ.get("RUNNER_TEMP") or None)).resolve()
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(Path(os.environ["LOCALAPPDATA"]) / "ms-playwright")
    os.environ["LOCALAPPDATA"] = str(work / "localappdata")
    loaded = real.write_settings({"sources": {"sql_connections": []}, "model": {"request_timeout_sec": 10, "malformed_output_retries": 0}})
    from autorag import app_main
    from autorag.engine.config import ConfigService

    url = f"http://127.0.0.1:{int(loaded.get('network.engine_port'))}"
    token_file = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    model = core.install_local_model_assets(work)
    model_path = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_model", "model_folder")) / model
    user, password = str(SETTINGS["admin_username"]), "Aa1-" + secrets.token_urlsafe(18)
    real.SECRETS.append(password)
    app = real.App(work / "server.log", url)
    wrong = []

    def check(name: str, page, wanted: list, unwanted: list) -> None:
        body = page.inner_text("body")
        page.screenshot(path=str(out / f"{name}.png"), full_page=True)
        (out / f"{name}.txt").write_text(body, encoding="utf-8")
        for key in wanted:
            if S[key].split("{")[0] not in body:
                wrong.append(f"{name}: {key} is not on the page")
        for key in unwanted:
            if S[key].split("{")[0] in body:
                wrong.append(f"{name}: {key} is on the page")
        print(f"== {name}\n" + body[:900], flush=True)

    def test(page, before=None) -> None:
        page.goto(url + "/admin/model")
        page.select_option("select[name=model_file]", model)
        if before:
            before()
        with page.expect_navigation(timeout=900000):
            page.click("form[action='/admin/model/test'] button")

    try:
        threads(4, 1)  # a model that answers slowly: one thread, and the lowest time limit the admin can set
        # a fast runner still answered inside that limit: the sentence to copy is made long, so no runner can
        short = (REPO / "autorag" / "ui" / "strings.proposal.yaml").read_text(encoding="utf-8")
        was = S["UI-ADMIN-MODEL-TEST-SENTENCE"]
        assert short.count(was) == 1
        sentence(short.replace(was, " ".join([was] * 12)))
        app.start(float(SETTINGS["startup_timeout_seconds"]))
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
            page.set_default_timeout(120000)
            page.goto(url + "/first-run")
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            real.SECRETS.append(token)
            for field, value in (("#setup_code", token), ("#username", user), ("#password", password), ("#confirm", password)):
                page.fill(field, value)
            with page.expect_navigation():
                page.click("button[type=submit]")
            real.sign_in_on(page, url, user, password)
            away = model_path.with_suffix(".away")
            test(page, before=lambda: model_path.rename(away))  # the file named on the page is gone when Test is pressed
            away.rename(model_path)
            check("1-missing-file", page, ["UI-ADMIN-MODEL-MISSING-FILE"],
                  ["UI-ADMIN-MODEL-TIMEOUT", "UI-ADMIN-MODEL-TEST-MEASURED", "UI-ADMIN-MODEL-SLOW"])
            test(page)
            check("2-time-out", page, ["UI-ADMIN-MODEL-TIMEOUT"],
                  ["UI-ADMIN-MODEL-MISSING-FILE", "UI-ADMIN-MODEL-TEST-MEASURED", "UI-ADMIN-MODEL-SLOW"])
            app.stop()
            threads(1, 4)
            sentence(short)
            real.write_settings({"sources": {"sql_connections": []}})
            app.start(float(SETTINGS["startup_timeout_seconds"]))
            real.sign_in_on(page, url, user, password)
            page.goto(url + "/admin/model")
            page.click("#ai-profile summary")  # the limit stands under "Show details" of the AI profile
            page.fill("input[name=slow_words_per_second]", "100")  # the speed limit set so that this PC counts as slow
            with page.expect_navigation():
                page.click("form[action='/admin/model/settings'] button")
            test(page)
            page.goto(url + "/admin/model")
            check("3-slow", page, ["UI-ADMIN-MODEL-TEST-MEASURED", "UI-ADMIN-MODEL-SLOW"],
                  ["UI-ADMIN-MODEL-MISSING-FILE", "UI-ADMIN-MODEL-TIMEOUT"])
            if page.input_value("select[name=answers_questions]") != "off":
                wrong.append("3-slow: the AI switch was changed by itself")
            browser.close()
    finally:
        app.stop()
        log = work / "server.log"
        if log.exists():
            tail = log.read_text(encoding="utf-8", errors="replace")[-6000:]
            for secret in real.SECRETS:
                tail = tail.replace(secret, "***")
            (out / "server.txt").write_text(tail, encoding="utf-8")
    print("RED " + "; ".join(wrong) if wrong else "GREEN", flush=True)
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
