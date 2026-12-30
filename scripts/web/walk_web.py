"""Pictures of the web part of the Sources page in the real app: add, test, a refused address, a page that does not exist,
a reading by the Build (scripted model), a later failed reading that keeps the last one. Invented pages from a small server
in this process; no other address is used.

    python scripts/web/walk_web.py OUTPUT-FOLDER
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
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "web")]

import real_start as rs  # noqa: E402
import walk_build as wb  # noqa: E402

PAGE = {"down": False}
HTML = ("<html><head><title>Sales</title></head><body><h1>Sales</h1><p>The amber warranty lasts twenty four months.</p>"
        "<table><caption>sales by day</caption><tr><th>sale_date</th><th>amount</th></tr>"
        + "".join(f"<tr><td>2024-01-{i + 1:02d}</td><td>{100 + i}</td></tr>" for i in range(20))
        + "</table><table><tr><th>queue</th><th>calls</th></tr><tr><td rowspan='2'>North</td><td>4</td></tr>"
          "<tr><td>5</td></tr></table></body></html>")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = HTML.encode("utf-8") if self.path == "/sales" else b""
        self.send_response(500 if PAGE["down"] else 200 if body else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def serve() -> int:
    from autorag.engine.config import ConfigService

    read = ConfigService.engine_setting
    ConfigService.engine_setting = lambda self, section, key: (
        True if (section, key) == ("web_read", "enabled") else read(self, section, key))
    return wb.serve()


def main(out_arg: str) -> int:
    from playwright.sync_api import sync_playwright

    from autorag import app_main
    from autorag.engine.config import ConfigService

    out = Path(out_arg).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="walk_web_", dir=os.environ.get("RUNNER_TEMP") or None))
    password = "Aa1-" + secrets.token_urlsafe(18)
    rs.SECRETS.append(password)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{httpd.server_port}"
    app = None
    try:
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
            pages = wb.Pages(out, page)
            page.goto(url + "/first-run")
            token = json.loads(token_file.read_text(encoding="utf-8"))["token"]
            rs.SECRETS.append(token)
            page.fill("#setup_code", token)
            page.fill("#username", "walk_admin")
            page.fill("#password", password)
            page.fill("#confirm", password)
            pages.press(page.locator("form[action='/first-run'] button[type=submit]"))
            rs.sign_in_on(page, url, "walk_admin", password)

            def look(name: str) -> None:
                pages.look(name, own=False)
                said = page.locator("#web").inner_text()
                print(f"PAGE {name}: " + " ".join(said.split())[:900], flush=True)
                for what in page.evaluate(wb.LAYOUT):
                    pages.finding(name, what)
                for pattern in wb.INTERNAL:
                    for found in set(re.findall(pattern, said)):
                        pages.finding(name, f"internal word on the page: {found}")

            def add(address: str) -> None:
                page.goto(url + "/admin/sources")
                page.fill("#web-address", address)
                pages.press(page.locator("form[action='/admin/sources/web/add'] button"))

            def test(number: int) -> None:
                pages.press(page.locator("form[action='/admin/sources/web/test'] button").nth(number))

            page.goto(url + "/admin/sources")
            look("web-empty")
            add(site + "/sales?token=Zk39fQ7pLm2XvB8sRt4yWn6c")
            look("web-address-with-a-key-refused")
            if "Zk39fQ7pLm2XvB8sRt4yWn6c" in page.content():
                pages.finding("key", "the key of a refused address is on the page")
            add(site + "/sales")
            add(site + "/nothing")
            look("web-added")
            test(0)
            test(1)
            look("web-tested")

            def build(name: str) -> None:
                page.goto(url + "/admin/data")
                consent = page.locator("form[action='/admin/sources/storage-consent'] button")
                if consent.count():
                    pages.press(consent)
                running = page.locator("form[action='/admin/sources/stop']")
                button = page.locator("form[action='/admin/sources/build'] button")
                if not running.count():  # the consent above may already have started it
                    if not button.count():
                        pages.look(f"{name}-no-build-button", own=False)
                        pages.finding(name, "no Build button with only web pages added")
                        return
                    pages.press(button)
                time.sleep(3)
                began = time.monotonic()
                while page.locator("form[action='/admin/sources/stop']").count() and time.monotonic() - began < 600:
                    time.sleep(2)
                    page.goto(url + "/admin/data")
                pages.look(name, own=False)
                print(f"BUILD {name}: " + " ".join(page.locator("main").inner_text().split())[:600], flush=True)

            build("build-result")
            page.goto(url + "/admin/sources")
            look("web-after-build")
            if "Read on" not in page.locator("#web").inner_text():
                pages.finding("web-after-build", "no last reading is shown")
            PAGE["down"] = True
            test(0)
            build("build-while-down")
            page.goto(url + "/admin/sources")
            look("web-server-down")
            if "is kept" not in page.locator("#web").inner_text():
                pages.finding("web-server-down", "the page does not say that the last reading is kept")
            browser.close()
        print(f"FINDINGS {len(pages.findings)}", flush=True)
        (out / "findings.txt").write_text("\n".join(pages.findings) + "\n", encoding="utf-8")
        return 1 if pages.findings else 0
    except Exception as exc:  # noqa: BLE001
        print(f"WALK RED {type(exc).__name__}: {rs.redact(exc)}", flush=True)
        return 1
    finally:
        httpd.shutdown()
        if app is not None:
            app.stop()
            with contextlib.suppress(OSError):
                log = (work / "server.log").read_text(encoding="utf-8", errors="replace").splitlines()
                for line in [ln for ln in log if re.search(r"Traceback|Error|failed|refused|reason=", ln)][-40:]:
                    print("APP LOG " + rs.redact(line)[:600], flush=True)
                shutil.copyfile(work / "server.log", out / "server.log")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: walk_web.py output-folder | serve")
    raise SystemExit(serve() if sys.argv[1] == "serve" else main(sys.argv[1]))
