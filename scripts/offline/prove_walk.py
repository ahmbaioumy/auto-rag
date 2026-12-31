"""GitHub only (proof job): the person's browser on the copied, offline running app. The six steps of the product (the
new Build switched on on its settings page, its question pages, publish), a normal user, one question whose number is
compared with own SQL. No measure pack: as installed. Every check must pass.

The steps are those of the app's own walk (scripts/web/real_flow.py); only what needs the app's files on the walking
side is different here (the app runs under another account, from the copied folder).

    python prove_walk.py <package folder> <out folder> <folder for the invented database>
"""
from __future__ import annotations

import contextlib
import json
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "web"))

import real_flow as rf  # noqa: E402
import real_start as rs  # noqa: E402

# the outdated count of real_flow (3 boxes; the page offers one per granted table): the names are checked instead
RIGHTS_STEP = "step 6: a normal user with rights on three lists, not on staff cost"


class Proof(rf.Flow):
    def __init__(self, package: Path, out: Path, data: Path) -> None:
        super().__init__(out, "small")
        self.package, self.url = package, "http://127.0.0.1:8765"
        self.database = self.truth = data / "depot.sqlite"
        rs.make_database(self.database)
        self.change("ALTER TABLE depot ADD COLUMN contact_email TEXT",
                    f"UPDATE depot SET contact_email = '{rf.MAILS}' || depot_id || '@example.invalid'")
        self.model = next((package / "app" / "autorag_staging" / "models").glob("qwen2.5-0.5b*.gguf")).name

    def ok(self, name: str, ok: bool, detail: str = "") -> bool:
        if name == RIGHTS_STEP:
            name = "step 6: rights on exactly the granted tables, not on staff cost"
            ok = sorted(box.rsplit("/", 1)[-1] for box in self.boxes) == sorted(rs.GRANTED)
        if not super().ok(name, ok, detail):
            raise RuntimeError("proof step failed: " + name)
        return True

    def only_local(self) -> None:
        """The running programs of the package: whose they are and where they listen."""
        import psutil

        mine, listening = [], []
        for proc in psutil.process_iter(["name", "exe", "username"]):
            if str(proc.info["exe"] or "").lower().startswith(str(self.package).lower()):
                mine.append(f"{proc.info['name']} of {proc.info['username']}")
                listening += [(proc.info["name"], c.laddr.ip) for c in proc.net_connections("inet")
                              if c.status == psutil.CONN_LISTEN]
        self.ok("app and model server listen on 127.0.0.1 only",
                {n for n, _ in listening} >= {"python.exe", "llama-server.exe"} and {ip for _, ip in listening} == {"127.0.0.1"},
                f"{mine} {listening}")
        self.ok("every program of the package runs as the normal user", all("appuser" in line for line in mine), str(mine))

    def sign_in_first(self) -> None:
        page = self.admin
        page.goto(self.url + "/")
        self.ok("the plain address opens the first-run page", page.url.endswith("/first-run"), page.url)
        token = json.loads((self.out / "first_admin.token").read_text(encoding="utf-8"))["token"]
        rs.SECRETS.append(token)
        page.fill("#setup_code", token)
        page.fill("#username", rs.ADMIN_USER)
        page.fill("#password", self.passwords["admin"])
        page.fill("#confirm", self.passwords["admin"])
        self.press(page, "form[action='/first-run'] button[type=submit]")
        self.sign_in(page, rs.ADMIN_USER, self.passwords["admin"])
        self.ok("administrator signs in", page.url.rstrip("/").endswith("/admin"), page.url)
        htmx = page.request.get(self.url + "/static/htmx.min.js")
        self.ok("the web asset htmx is served by the app", htmx.status == 200 and len(htmx.body()) > 10000, str(htmx.status))

    def wait_for_build(self, limit: float = 1500.0) -> None:
        """The Build page offers its question pages once the Build has ended; no file of the app is read."""
        page, began = self.admin, time.monotonic()
        while True:
            self.go(page, "/admin/data")
            if page.locator(f"main a[href='{rf.REVIEW}']").count():
                break
            if time.monotonic() - began > limit or (time.monotonic() - began > 30
                                                    and not page.locator("form[action='/admin/sources/stop']").count()):
                self.go(page, "/admin/data")
                if not page.locator(f"main a[href='{rf.REVIEW}']").count():
                    break
            time.sleep(3)
        self.ok("step 3: the Build ends with its questions", page.locator(f"main a[href='{rf.REVIEW}']").count(),
                page.locator("main").inner_text())
        print(f"BUILD seconds {time.monotonic() - began:.0f}", flush=True)

    def walk(self) -> None:
        self.sign_in_first()
        self.step_ai()
        self.only_local()
        self.new_way()
        self.step_data()
        self.press_build()
        self.wait_for_build()
        self.questions_and_publish()
        self.confirm_figures()
        self.step_users()
        self.user_sign_in()
        self.step_check()
        self.step_update()
        self.step_publish()
        name, question, statement = rf.ASKED[0]
        rows = self.sql(statement)
        figure, said, status = self.ask(self.user, question)
        self.shot(self.user, "70-" + name)
        self.ok("one question of the normal user: the right number", status == 200 and self.judge(figure, rows) == "RIGHT",
                f"own={rows[0][0]} shown={said}")
        self.only_local()
        self.ok("the browser called nothing but 127.0.0.1", not self.run.external, str(self.run.external[:5]))


def main(package_arg: str, out_arg: str, data_arg: str) -> int:
    from playwright.sync_api import sync_playwright

    rs.configure_utf8_output()
    proof = Proof(Path(package_arg).resolve(), Path(out_arg).resolve(), Path(data_arg).resolve())
    with sync_playwright() as pw:
        proof.browser = pw.chromium.launch()
        proof.admin, proof.user = proof.new_page(), proof.new_page()
        try:
            proof.walk()
        except Exception:
            for label, page in (("admin", proof.admin), ("user", proof.user)):
                with contextlib.suppress(Exception):
                    page.screenshot(path=str(proof.out / f"failed-{label}.png"), full_page=True)
                    print(f"FAILED PAGE ({label}) {page.url}: "
                          + rs.redact(" ".join(page.locator("body").inner_text().split()))[:900], flush=True)
            raise
        finally:
            proof.browser.close()
    print("PROOF GREEN", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:4]))
