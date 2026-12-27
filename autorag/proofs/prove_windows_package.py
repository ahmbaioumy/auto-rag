"""Proof of the Windows package on a clean Windows machine (GitHub), never shipped.

`build`: assemble the zip and print its size, its longest inner path and its parts.
`prove`: as a standard user, unpack into a folder with spaces and a long path, start with the package's own .cmd files, create the
first administrator, connect a practice database, Build, ask one question (number compared with own SQL, source and period read),
stop, check that nothing runs and nothing went outside, start again from a SECOND program folder over the same data folder.
With --model: the model file is put where READ ME FIRST says, chosen on /admin/model and must become ready.
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

import psutil
import yaml

from autorag.packaging.build_windows import build_release
from autorag.testsupport.native_tools import system_directory

CHECKOUT = Path(__file__).resolve().parents[2]
LONG_PATH_LIMIT = 260  # Windows without the long path option
LOOPBACK = ("127.0.0.1", "::1")


def _settings() -> dict:
    document = yaml.safe_load((CHECKOUT / "autorag" / "config" / "package_defaults.yaml").read_text(encoding="utf-8"))
    return {group: {name: item["default"] for name, item in values.items()} for group, values in document.items()}


def build(staging: Path, output: Path) -> None:
    archive = build_release(CHECKOUT, staging, output)
    settings = _settings()
    with zipfile.ZipFile(archive) as package:
        names = package.namelist()
        unpacked = sum(item.file_size for item in package.infolist())
        parts = package.read(f"{settings['package']['folder_name']}/{settings['package']['parts_file']}").decode("utf-8")
    if any(name.casefold().endswith(".gguf") for name in names):
        raise AssertionError("a model file is inside the package")
    print(parts)
    print(f"ZIP_BYTES={archive.stat().st_size} UNPACKED_BYTES={unpacked} FILES={len(names)} "
          f"LONGEST_INNER_PATH={max(map(len, names))}")


def under(root: Path) -> list[psutil.Process]:
    """Processes whose program file lies in the unpacked folder."""
    found, prefix = [], str(root).casefold() + os.sep
    for process in psutil.process_iter(["exe"]):
        if (process.info["exe"] or "").casefold().startswith(prefix):
            found.append(process)
    return found


class Watch(threading.Thread):
    """Every connection of the package's processes, sampled while the proof runs."""

    def __init__(self, root: Path) -> None:
        super().__init__(daemon=True)
        self.root, self.outside, self.samples, self.done = root, set(), 0, threading.Event()

    def run(self) -> None:
        while not self.done.wait(0.3):
            for process in under(self.root):
                with contextlib.suppress(psutil.Error):
                    for link in process.net_connections(kind="inet"):
                        self.samples += 1
                        remote = link.raddr.ip if link.raddr else ""
                        if (remote and remote not in LOOPBACK) or (link.status == "LISTEN" and link.laddr.ip not in LOOPBACK):
                            self.outside.add(f"{link.laddr} -> {remote} {link.status}")


def command_file(root: Path, name: str) -> None:
    """Exactly what a double-click does, without the double-click."""
    env = {key: value for key, value in os.environ.items() if key.upper() not in ("PYTHONPATH", "PYTHONHOME")}
    env["BROWSER"] = "cmd.exe /c rem %s"  # no desktop browser on the runner; the proof's own browser opens the page
    result = subprocess.run([str(Path(system_directory()) / "cmd.exe"), "/c", str(root / name)], cwd=root, env=env, stdin=subprocess.DEVNULL, check=False,
                            timeout=600)
    if result.returncode:
        raise RuntimeError(f"{name} ended with code {result.returncode}")


def prove(archive: Path, work: Path, out: Path, model: Path | None) -> None:
    from playwright.sync_api import sync_playwright

    from autorag import app_main
    from autorag.engine.config import ConfigService
    from scripts.web import real_start as rs

    settings = _settings()
    package = settings["package"]
    out.mkdir(parents=True, exist_ok=True)
    run = rs.Run(out)
    who = subprocess.run([str(Path(system_directory()) / "whoami.exe")], capture_output=True, text=True, check=False).stdout.strip()  # USERNAME is inherited
    run.step("the proof runs as a standard user without administrator rights",
             who.casefold().endswith("\\pkguser") and not ctypes.windll.shell32.IsUserAnAdmin(), who)
    svc = ConfigService()
    data = app_main.app_root(svc)
    with zipfile.ZipFile(archive) as packed:
        longest = max(map(len, packed.namelist()))
    deep = work / "My Auto RAG copies with spaces" / "a rather long second folder"
    roots = []
    for index, label in enumerate(("first", "second")):
        target = deep / label
        with zipfile.ZipFile(archive) as packed:
            packed.extractall(target)
        roots.append(target / package["folder_name"])
    total = len(str(deep / "second")) + 1 + longest
    run.step("unpacked into a folder with spaces and a long path", total < LONG_PATH_LIMIT,
             f"folder {len(str(deep / 'second'))} characters, longest file path {total}")
    first, second = roots

    database = work / "depot.sqlite"
    rs.make_database(database)
    rs.make_pack(work / "packs" / rs.PACK_ID)
    cfg = rs.write_settings(rs.pack_settings(work / "packs"))
    name0, kind0, question, statement = rs.QUESTIONS[0]
    with contextlib.closing(sqlite3.connect(database)) as conn:
        own = conn.execute(statement).fetchone()[0]
    passwords = {key: "Aa1-" + secrets.token_urlsafe(18) for key in ("admin", "first", "chosen")}
    rs.SECRETS.extend(passwords.values())
    if model is not None:
        folder = data / str(svc.engine_setting("app_model", "model_folder"))
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copy2(model, folder / model.name)

    watch = Watch(work)
    watch.start()
    state_path = data / settings["launcher"]["state_file"]

    def state() -> dict:
        return json.loads(state_path.read_text(encoding="utf-8"))

    def stop(root: Path) -> None:
        command_file(root, package["stop_file"])
        left = under(work)
        for _ in range(40):
            if not left:
                break
            time.sleep(0.5)
            left = under(work)
        run.step("after Stop nothing of the package is running", not left, ", ".join(f"{p.pid} {p.info['exe']}" for p in left))

    try:
        began = time.monotonic()
        command_file(first, package["start_file"])
        run.timing["first_start"] = round(time.monotonic() - began, 1)
        url = f"http://127.0.0.1:{state()['port']}"
        pid = state()["pid"]
        run.step("Start opens the app", True, f"{run.timing['first_start']} s")
        command_file(first, package["start_file"])
        apps = [p for p in under(first) if p.name().lower() == "python.exe"]
        run.step("a second Start opens the running app", state()["pid"] == pid and [p.pid for p in apps] == [pid],
                 f"recorded {pid}, running {[p.pid for p in apps]}")

        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            def new_page():
                page = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
                page.on("request", lambda req: run.external.append(req.url)
                        if urlsplit(req.url).scheme in ("http", "https", "ws", "wss") and urlsplit(req.url).hostname != "127.0.0.1"
                        else None)
                return page

            def submit(page, selector: str) -> None:
                with page.expect_navigation():
                    page.click(selector)
                page.wait_for_load_state("load")

            def ask(page, label: str) -> None:
                page.goto(url + "/chat")
                page.fill("#question", question)
                page.click("form[action='/ask'] button[type=submit]")
                article = page.locator("#answer article").last
                article.wait_for(timeout=180000)
                shown = article.locator(".answer-text, .answer-table").first.inner_text()
                run.step(f"{label}: the number is right", rs.shows(shown, own), f"shown={shown!r} own={own}")
                how = article.locator("details").filter(has_text="How I got this").first
                how.locator("summary").click()
                said = how.inner_text()
                run.step(f"{label}: source and period are named",
                         all(word.lower() in said.lower() for word in rs._HOW[name0]), said[:400])

            admin, user = new_page(), new_page()
            admin.goto(url + "/")
            run.step("first start shows the first administrator page", admin.url.endswith("/first-run"), admin.url)
            token_file = data / str(svc.engine_setting("app_main", "first_admin_token_file"))
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            rs.SECRETS.append(token)
            admin.fill("#setup_code", token)
            admin.fill("#username", rs.ADMIN_USER)
            admin.fill("#password", passwords["admin"])
            admin.fill("#confirm", passwords["admin"])
            submit(admin, "button[type=submit]")
            rs.sign_in_on(admin, url, rs.ADMIN_USER, passwords["admin"])
            admin.goto(url + "/chat")
            rs.pictures(run, admin, "01-first-page")
            link = admin.locator("a[href='/admin/model']")
            if model is None:
                run.step("the first page says no model is chosen and links to the model page",
                         rs.text("UI-NO-MODEL") in admin.inner_text("body") and link.count() == 1)
            rs.connect_and_choose(run, admin, url, database, "02")
            rs.press_build(admin, url)
            built = rs.wait_build(run, admin, url, "03-build")
            run.step("practice database connected and Build ends ready", built == "ready", built)
            rs.add_plain_user(admin, url, passwords["first"], submit)
            rs.sign_in_on(user, url, rs.PLAIN_USER, passwords["first"])
            user.fill("#current_password", passwords["first"])
            user.fill("#password", passwords["chosen"])
            user.fill("#confirm", passwords["chosen"])
            submit(user, "button[type=submit]")
            if "/login" in user.url:
                rs.sign_in_on(user, url, rs.PLAIN_USER, passwords["chosen"])
            admin.goto(url + "/admin/sources")
            submit(admin, "a[href='/admin/data']")
            if admin.locator("form[action='/admin/data/confirm'] button").count():
                submit(admin, "form[action='/admin/data/confirm'] button")
            submit(admin, "form[action='/admin/data/recommended'] button")

            if model is not None:
                admin.goto(url + "/admin/model")
                admin.select_option("select[name=model_file]", model.name)
                began = time.monotonic()
                with admin.expect_navigation(timeout=600000):
                    admin.click("form[action='/admin/model/test'] button", timeout=600000)
                run.timing["model_test"] = round(time.monotonic() - began, 1)
                admin.goto(url + "/admin/model")
                rs.pictures(run, admin, "04-model-ready")
                body = admin.inner_text("body")
                servers = [p for p in under(first) if p.name().lower() == "llama-server.exe"]
                run.step("the model chosen on /admin/model is ready", "Status: Ready" in body and len(servers) == 1,
                         f"{run.timing['model_test']} s, servers={len(servers)} {body[:500]}")

            ask(user, "one question")
            rs.pictures(run, user, "05-answer")
            stop(first)

            command_file(second, package["start_file"])
            url = f"http://127.0.0.1:{state()['port']}"
            admin, user = new_page(), new_page()
            admin.goto(url + "/")
            run.step("new program folder: no first administrator page again", not admin.url.endswith("/first-run"), admin.url)
            rs.sign_in_on(user, url, rs.PLAIN_USER, passwords["chosen"])
            run.step("new program folder: the user signs in with the same password", user.url.endswith("/chat"), user.url)
            ask(user, "new program folder, no new Build")
            rs.sign_in_on(admin, url, rs.ADMIN_USER, passwords["admin"])
            if model is not None:
                seen = ""
                for _ in range(300):
                    admin.goto(url + "/admin/model")
                    seen = admin.inner_text("body")
                    if "Status: Ready" in seen:
                        break
                    time.sleep(1)
                run.step("new program folder: the chosen model starts by itself", "Status: Ready" in seen, seen[:400])
            stop(second)
            browser.close()
    except Exception as exc:  # noqa: BLE001
        run.crashed("proof", exc)
    finally:
        for root in roots:
            with contextlib.suppress(Exception):
                if state_path.exists():
                    command_file(root, package["stop_file"])
        watch.done.set()
        watch.join(10)
        run.step("the browser asked no other host", not run.external, ", ".join(sorted(set(run.external))[:5]))
        run.step("no connection of the package left this computer", not watch.outside and watch.samples > 0,
                 f"samples={watch.samples} " + "; ".join(sorted(watch.outside)[:5]))
        blocked = rs.network_block()
        run.step("the app's network guard recorded no outside attempt", not blocked, str(blocked)[:400])
        for log_name in (settings["launcher"]["log_file"], str(svc.engine_setting("app_model", "log_file_name"))):
            log = data / log_name
            if log.exists():
                (out / log_name).write_text(rs.redact(log.read_text(encoding="utf-8", errors="replace")[-20000:]),
                                            encoding="utf-8")
        run.write()
    failed = [step["step"] for step in run.steps if not step["works"]]
    if failed:
        raise SystemExit("PACKAGE_PROOF_FAILED: " + "; ".join(failed))
    print("PACKAGE_PROOF_OK")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    one = actions.add_parser("build")
    one.add_argument("--staging", type=Path, required=True)
    one.add_argument("--output", type=Path, required=True)
    two = actions.add_parser("prove")
    two.add_argument("--zip", type=Path, required=True)
    two.add_argument("--work", type=Path, required=True)
    two.add_argument("--out", type=Path, required=True)
    two.add_argument("--model", type=Path, default=None)
    options = parser.parse_args(argv)
    if options.action == "build":
        build(options.staging, options.output)
    else:
        prove(options.zip.resolve(), options.work.resolve(), options.out.resolve(), options.model)


if __name__ == "__main__":
    main()
