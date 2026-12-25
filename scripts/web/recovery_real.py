"""Lost administrator password on the really started app (GitHub Windows runner, never shipped).

Called by real_start.py on its own installation, after the questions. The app and the recovery start run as their own processes;
a real Chromium does what an administrator does. Every code that appears on a page is remembered and searched afterwards in the
program output, the addresses, the pages that show errors, the audit file and every other file of the installation.

Pictures: rec-<name>-1100.png and rec-<name>-360.png in the out folder.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

SIZES = (1100, 360)
SECOND_ADMIN = "admin_two"
_CODE = re.compile(r"<pre>([^<]+)</pre>")


class Recovery:
    """`python -m autorag.app_main --administrator-lost-password`; its program window goes into a file."""

    def __init__(self, repo: Path, log: Path) -> None:
        self.repo, self.log, self.proc = repo, log, None

    def start(self, limit: float = 120.0) -> str:
        """Start and return the start key, or "" when the program ended by itself (see `said`)."""
        self.log.write_bytes(b"")
        env = dict(os.environ, PYTHONPATH=str(self.repo), PYTHONUNBUFFERED="1")
        with self.log.open("ab") as handle:
            self.proc = subprocess.Popen([sys.executable, "-m", "autorag.app_main", "--administrator-lost-password"],
                                         cwd=self.repo, env=env, stdout=handle, stderr=subprocess.STDOUT)
        began = time.monotonic()
        while time.monotonic() - began < limit:
            found = re.search(r"start key: (\S+)", self.said())
            if found:
                time.sleep(1.0)  # the listener is bound already; the server starts to accept
                return found[1]
            if self.proc.poll() is not None:
                return ""
            time.sleep(0.2)
        raise RuntimeError("the recovery start gave no start key in time")

    def said(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace") if self.log.exists() else ""

    def wait(self, limit: float = 30.0) -> int | None:
        try:
            return self.proc.wait(limit)
        except subprocess.TimeoutExpired:
            return None

    def kill(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(20)


def walk(run, app, url: str, work: Path, passwords: dict[str, str], rs) -> None:
    from playwright.sync_api import sync_playwright

    from autorag import app_main
    from autorag.engine.config import ConfigService

    svc = ConfigService()
    root = app_main.app_root(svc)
    code_file = root / str(svc.engine_setting("g9_security", "recovery_code_file"))
    auth_file = root / str(svc.engine_setting("app_main", "auth_file"))
    audit_file = app_main.audit_log_folder(svc.load(), root) / str(svc.engine_setting("app_main", "audit_file"))
    confirm_chars = int(svc.engine_setting("g9_security", "recovery_code_confirm_chars"))
    codes: list[str] = []
    addresses: list[str] = []
    error_texts: list[str] = []
    consoles: list[str] = []
    new_passwords = ["Bb2-" + secrets.token_urlsafe(18) for _ in range(5)]
    rs.SECRETS.extend(new_passwords)
    recovery = Recovery(rs.REPO, work / "recovery.log")

    def step(name: str, ok: bool, detail: str = "") -> bool:
        return run.step("recovery: " + name, ok, detail)

    def suffix(code: str) -> str:
        return code[-confirm_chars:]

    def doc() -> dict:
        return json.loads(code_file.read_text(encoding="utf-8"))

    def wait_out_backoff() -> None:
        time.sleep(max(0.0, float(doc().get("next_allowed_at", 0.0)) - time.time()) + 0.3)

    def rows_of_others() -> list[str]:
        """Accounts and rights of everybody except the recovered administrator, as they are stored."""
        with closing(sqlite3.connect(auth_file)) as conn:
            tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
            out = []
            for table in tables:
                if table.startswith(("meta", "sqlite")):
                    continue
                for row in conn.execute(f'SELECT * FROM "{table}"'):  # noqa: S608 - names from the database itself
                    if rs.ADMIN_USER not in [str(v) for v in row]:
                        out.append(f"{table}:{row}")
            return sorted(out)

    with sync_playwright() as pw:
        browser = pw.chromium.launch()

        def new_page():
            context = browser.new_context(viewport={"width": SIZES[0], "height": 800})
            page = context.new_page()
            page.on("request", lambda r: addresses.append(r.url))
            page.on("framenavigated", lambda f: addresses.append(f.url))
            return page

        def shot(page, name: str) -> None:
            for width in SIZES:
                page.set_viewport_size({"width": width, "height": 800})
                page.screenshot(path=str(run.out / f"rec-{name}-{width}.png"), full_page=True)
                wide = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
                if wide > 1:
                    step(f"picture {name} {width}px: no sideways scrolling", False, str(wide))
            page.set_viewport_size({"width": SIZES[0], "height": 800})

        def submit(page, selector: str = "main button[type=submit]"):
            with page.expect_navigation() as moved:
                page.click(selector)
            page.wait_for_load_state("load")
            status = moved.value.status if moved.value else 0
            if status >= 400:
                error_texts.append(page.content())
            return status

        def shown_code(page) -> str:
            code = _CODE.search(page.content())[1]
            codes.append(code)
            return code

        def sign_in(page, user: str, password: str) -> None:
            page.goto(url + "/login")
            page.fill("#username", user)
            page.fill("#password", password)
            submit(page, "button[type=submit]")

        def create_code(page, password: str) -> str:
            page.goto(url + "/admin/recovery-code")
            page.fill("#admin-password", password)
            submit(page, "form[action='/admin/recovery-code/rotate'] button")
            return shown_code(page)

        def confirm_on_admin_page(page, code: str) -> None:
            page.fill("#admin-confirmation", suffix(code))
            submit(page, "form[action='/admin/recovery-code/confirm'] button")

        def open_recovery(page, key: str) -> None:
            page.goto(url + "/")
            page.fill("#start_token", key)
            submit(page)

        def send_reset(page, name: str, code: str, password: str, again: str | None = None) -> int:
            page.fill("#administrator_name", name)
            page.fill("#recovery_code", code)
            page.fill("#password", password)
            page.fill("#confirm", password if again is None else again)
            return submit(page)

        def recover(code: str, password: str) -> tuple[object, str, str]:
            """A whole recovery up to the shown new code; returns (page, new code, start key)."""
            key = recovery.start()
            page = new_page()
            open_recovery(page, key)
            wait_out_backoff()
            status = send_reset(page, rs.ADMIN_USER, code, password)
            if status != 200:
                raise RuntimeError(f"recovery refused with status {status}: {page.inner_text('main')[:200]}")
            return page, shown_code(page), key

        def confirm_recovery(page, code: str) -> None:
            page.fill("#confirmation", suffix(code))
            submit(page)

        stage = "start"
        try:
            stage = "the normal app has no recovery page"
            probe = new_page()
            answers = [probe.request.get(url + path).status for path in ("/recover", "/open")]
            answers += [probe.request.post(url + path, form={"recovery_code": "x"}).status for path in ("/recover", "/open")]
            step(stage, answers == [404, 404, 404, 404], str(answers))
            probe.goto(url + "/login")
            shot(probe, "01-sign-in-with-help")

            stage = "recovery start while the app is running says so"
            key = recovery.start()
            consoles.append(recovery.said())
            step(stage, not key and "already running" in recovery.said() and "Traceback" not in recovery.said()
                 and recovery.wait() == 1, recovery.said()[-300:])

            stage = "second administrator"
            admin = new_page()
            sign_in(admin, rs.ADMIN_USER, passwords["admin"])
            with closing(sqlite3.connect(auth_file)) as conn:
                admin_role = conn.execute("SELECT name FROM roles WHERE can_admin = 1 ORDER BY name").fetchone()[0]
            admin.goto(url + "/admin/users")
            form = "form[action='/admin/users/create']"
            admin.fill(form + " input[name=username]", SECOND_ADMIN)
            admin.select_option(form + " select[name=role]", admin_role)
            admin.fill(form + " input[name=temporary_password]", new_passwords[3])
            submit(admin, form + " button[type=submit]")
            second = new_page()
            sign_in(second, SECOND_ADMIN, new_passwords[3])
            second.fill("#current_password", new_passwords[3])
            second.fill("#password", new_passwords[4])
            second.fill("#confirm", new_passwords[4])
            submit(second, "button[type=submit]")
            sign_in(second, SECOND_ADMIN, new_passwords[4])
            step(stage, second.url.endswith("/chat"), second.url)

            stage = "two administrators rotate at the same time: one code is valid, the other is told"
            for page, password in ((admin, passwords["admin"]), (second, new_passwords[4])):
                page.goto(url + "/admin/recovery-code")
                page.fill("#admin-password", password)
            shot(admin, "02-admin-new-code")
            for page in (admin, second):
                page.evaluate("document.querySelector(\"form[action='/admin/recovery-code/rotate']\").requestSubmit()")
            for page in (admin, second):
                page.wait_for_selector("pre")
            first, other = shown_code(admin), shown_code(second)
            shot(second, "03-admin-code-shown")
            outcome = {}
            for name, page, code in (("first", admin, first), ("second", second, other)):
                page.fill("#admin-confirmation", suffix(code))
                submit(page, "form[action='/admin/recovery-code/confirm'] button")
                outcome[name] = "replaced" if "replaced by a newer one" in page.inner_text("body") else page.url
                if outcome[name] == "replaced":
                    shot(page, "04-code-replaced")
            values = sorted(outcome.values())
            valid = first if outcome["first"] != "replaced" else other
            step(stage, values.count("replaced") == 1 and any(v.endswith("/admin") for v in values) and doc()["confirmed"],
                 str(outcome))

            stage = "wrong entry on the admin page can be typed again"
            valid = create_code(admin, passwords["admin"])
            admin.fill("#admin-confirmation", "wrong")
            submit(admin, "form[action='/admin/recovery-code/confirm'] button")
            shot(admin, "05-admin-confirm-wrong")
            confirm_on_admin_page(admin, valid)
            step(stage, admin.url.endswith("/admin") and doc()["confirmed"], admin.url)
            old_cookies = admin.context.cookies()

            app.stop()
            others_before = rows_of_others()

            stage = "recovery start gives an address and a start key; a wrong key keeps the form"
            key = recovery.start()
            page = new_page()
            page.goto(url + "/")
            shot(page, "06-start-key")
            page.fill("#start_token", "wrong")
            submit(page)
            shot(page, "07-start-key-wrong")
            again = page.locator("#start_token").count() == 1
            page.fill("#start_token", key)
            submit(page)
            step(stage, again and page.locator("#recovery_code").count() == 1 and url.split("//")[1] in recovery.said(),
                 recovery.said()[-400:])
            shot(page, "08-reset-form")

            stage = "the start key works once"
            thief = new_page()
            open_recovery(thief, key)
            step(stage, thief.locator("#recovery_code").count() == 0, thief.inner_text("main")[:200])
            shot(thief, "09-page-closed")

            stage = "two different passwords and a weak password say what is wrong and cost no try"
            tries = int(doc().get("attempts", 0))
            send_reset(page, rs.ADMIN_USER, valid, new_passwords[0], new_passwords[1])
            mismatch = page.inner_text("main")
            shot(page, "10-passwords-differ")
            send_reset(page, rs.ADMIN_USER, valid, "short")
            weak = page.inner_text("main")
            step(stage, "do not match" in mismatch and "at least" in weak and int(doc().get("attempts", 0)) == tries,
                 weak[:200])

            stage = "wrong code and wrong name read the same; the wait grows"
            waits = []
            texts = []
            for name, code in ((rs.ADMIN_USER, "wrong-code"), ("nobody_here", valid), (rs.ADMIN_USER, "wrong-again")):
                wait_out_backoff()
                before = time.time()
                send_reset(page, name, code, new_passwords[0])
                texts.append(page.inner_text("main"))
                waits.append(round(float(doc()["next_allowed_at"]) - before))
            shot(page, "11-not-accepted")
            step(stage, len(set(texts)) == 1 and waits[0] < waits[1] < waits[2], f"waits={waits} texts={len(set(texts))}")

            stage = "success with a new password, new code shown once and confirmed, the recovery program ends"
            wait_out_backoff()
            status = send_reset(page, rs.ADMIN_USER, valid, new_passwords[0])
            newer = shown_code(page)
            shot(page, "12-new-code")
            page.fill("#confirmation", "wrong")
            submit(page)
            shot(page, "13-confirm-wrong")
            retyped = page.locator("#confirmation").count() == 1 and newer not in page.content()
            confirm_recovery(page, newer)
            shot(page, "14-done")
            ended = recovery.wait()
            consoles.append(recovery.said())
            step(stage, status == 200 and retyped and ended == 0 and doc()["confirmed"], f"status={status} exit={ended}")
            step("accounts and rights of everybody else are unchanged", rows_of_others() == others_before)

            stage = "old password and old session are dead, the new password works"
            app.start()
            stale = new_page()
            stale.context.add_cookies(old_cookies)
            stale.goto(url + "/admin")
            dead = stale.url.endswith("/login")
            sign_in(stale, rs.ADMIN_USER, passwords["admin"])
            refused = stale.locator(".error-card").count() == 1
            sign_in(stale, rs.ADMIN_USER, new_passwords[0])
            step(stage, dead and refused and stale.url.endswith("/chat") and "never confirmed" not in stale.inner_text("body"),
                 f"dead={dead} refused={refused} {stale.url}")
            app.stop()

            stage = "a used code is refused"
            key = recovery.start()
            page = new_page()
            open_recovery(page, key)
            wait_out_backoff()
            status = send_reset(page, rs.ADMIN_USER, valid, new_passwords[1])
            step(stage, status == 400 and page.locator("#recovery_code").count() == 1, str(status))
            recovery.kill()

            stage = "program killed before the new code is confirmed: sign-in works and the administrator is told"
            page, unconfirmed, _key = recover(newer, new_passwords[1])
            recovery.kill()
            app.start()
            admin = new_page()
            sign_in(admin, rs.ADMIN_USER, new_passwords[1])
            told = admin.locator("main a[href='/admin/recovery-code']").count() == 1
            shot(admin, "15-chat-notice-unconfirmed")
            step(stage, admin.url.endswith("/chat") and told and not doc()["confirmed"], admin.url)
            app.stop()

            stage = "after the kill the shown code still works (no lock left behind)"
            page, newest, _key = recover(unconfirmed, new_passwords[2])
            confirm_recovery(page, newest)
            step(stage, recovery.wait() == 0 and doc()["confirmed"])

            stage = "old installation with a code (no 'confirmed' field): unchanged by the start, no notice, code still works"
            old = doc()
            old.pop("confirmed")
            code_file.write_text(json.dumps(old, sort_keys=True) + "\n", encoding="utf-8")
            kept = code_file.read_bytes()
            app.start()
            admin = new_page()
            sign_in(admin, rs.ADMIN_USER, new_passwords[2])
            quiet = admin.locator("main a[href='/admin/recovery-code']").count() == 0 and code_file.read_bytes() == kept
            app.stop()
            page, after, _key = recover(newest, new_passwords[0])
            confirm_recovery(page, after)
            step(stage, quiet and recovery.wait() == 0, f"quiet={quiet}")

            stage = "old installation without a code: the recovery start says so and the administrator can create one"
            code_file.unlink()
            key = recovery.start()
            consoles.append(recovery.said())
            said = not key and "no recovery code" in recovery.said() and "Traceback" not in recovery.said()
            recovery.kill()
            app.start()
            admin = new_page()
            sign_in(admin, rs.ADMIN_USER, new_passwords[0])
            told = admin.locator("main a[href='/admin/recovery-code']").count() == 1
            shot(admin, "16-chat-notice-missing")
            admin.goto(url + "/admin")
            shot(admin, "17-admin-home-missing")
            created = create_code(admin, new_passwords[0])
            confirm_on_admin_page(admin, created)
            step(stage, said and told and doc()["confirmed"], f"said={said} told={told}")
            app.stop()
        except Exception as exc:  # noqa: BLE001
            run.crashed("recovery: " + stage, exc)
            consoles.append(recovery.said())
        finally:
            recovery.kill()
            app.stop()
            browser.close()

    _search(run, step, root, audit_file, app.log, codes, addresses, error_texts, consoles)


def _search(run, step, root: Path, audit_file: Path, server_log: Path, codes: list[str], addresses: list[str],
            error_texts: list[str], consoles: list[str]) -> None:
    """Every code that was ever shown, searched everywhere a code must not be."""
    places = {"program output of the app": server_log.read_text(encoding="utf-8", errors="replace"),
              "program window of the recovery start": "\n".join(consoles), "addresses and history": "\n".join(addresses),
              "error pages": "\n".join(error_texts)}
    with closing(sqlite3.connect(audit_file)) as conn:
        rows = [str(row) for row in conn.execute("SELECT * FROM audit_events")]
    places["audit file"] = "\n".join(rows)
    for path in root.rglob("*"):
        if path.is_file():
            try:
                places["file " + path.relative_to(root).as_posix()] = path.read_bytes().decode("latin-1")
            except OSError:
                continue
    hits = [f"{name}: code {number + 1}" for name, text in places.items() for number, code in enumerate(codes) if code in text]
    step("no shown code in output, address, history, audit, error page or file", not hits and len(codes) >= 8,
         f"codes={len(codes)} places={len(places)} hits={hits}")
    wanted = ("recovery_start_opened", "recovery_password_reset_started", "password_reset", "recovery_code_changed",
              "recovery_code_confirmed", "recovery_code_rotate")
    missing = [word for word in wanted if word not in places["audit file"]]
    step("the app's own audit file holds start, reset and code change", not missing, str(missing))
