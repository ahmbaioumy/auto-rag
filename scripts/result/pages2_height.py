"""pages2 step 2: how tall the Confirm data page is at 1100 px (before and after the one button), chinook, northwind, sakila.
Reuses the loop proof's first admin, connect and Build. CI only."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import loop_proof as lp

rt, real = lp.rt, lp.real


def start(part: str, out: Path):
    """The really started app with one public database, and a browser page. Yields (loop, mark-less) for the caller."""
    root = Path(tempfile.mkdtemp(prefix="pages2-", dir=os.environ.get("RUNNER_TEMP"))).resolve()
    old = os.environ["LOCALAPPDATA"]
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(old) / "ms-playwright"))
    os.environ["LOCALAPPDATA"] = str(root / "localappdata")
    os.environ["PYTHONUTF8"] = "1"
    loop = lp.Loop(part, out, root)
    data = rt._read_yaml(rt.ROOT / "scripts/result/tuning" / part / "source.yaml")
    rt._download_source(data, loop.database, loop.settings)
    loaded = real.write_settings({"sources": {"sql_connections": []}})
    loop.url = f"http://127.0.0.1:{int(loaded.get('network.engine_port'))}"
    loop.app = real.App(loop.root / "server.log", loop.url, ("scripts/result/loop_start.py", str(loop.clock)))
    loop.app.start(float(loop.settings["startup_timeout_seconds"]))
    return loop, old


def finish(loop, old: str, out: Path) -> None:
    if loop.app is not None:
        loop.app.stop()
    log = loop.root / "server.log"
    if log.exists():
        (out / f"server-{loop.part}.log").write_text(real.redact(log.read_text(encoding="utf-8", errors="replace")[-100000:]),
                                                     encoding="utf-8")
    os.environ["LOCALAPPDATA"] = old
    shutil.rmtree(loop.root, ignore_errors=True)


def connect(loop) -> str:
    loop.click("a[href*='kind=sqlite']") if loop.has("a[href*='kind=sqlite']") else None
    loop.page.fill("#sqlite-name", "public_db")
    loop.page.fill("#sqlite-database", str(loop.database))
    loop.click("#sqlite-source-form button[type=submit]")
    return loop.choose_tables()  # every page of the table list


def build(loop) -> None:
    loop.page.goto(loop.url + "/admin/sources")
    loop.click("form[action='/admin/sources/build'] button")
    end = time.monotonic() + 600
    while time.monotonic() < end and str(real.build_state().get("state") or "") in ("", "running"):
        time.sleep(1)
    assert real.build_state().get("state") == "ready", real.build_state()
    loop.page.reload()


def main() -> int:
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    part, out = sys.argv[1], Path(sys.argv[2]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    loop, old = start(part, out)
    lines = []
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            loop.page = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
            loop.page.set_default_timeout(120000)
            loop.first_admin()
            loop.page.goto(loop.url + "/admin/sources")
            connect(loop)
            build(loop)

            def measure(what: str) -> None:
                loop.page.goto(loop.url + "/admin/data")
                lines.append(f"{part} {what}: {loop.page.evaluate('document.body.scrollHeight')} px at 1100")
                print(lines[-1], flush=True)
                real.pictures(loop, loop.page, f"{part}-confirm-{what}")

            measure("opened")
            loop.page.goto(loop.url + "/admin/data")
            loop.click("form[action='/admin/data/recommended'] button")
            measure("accepted")
            browser.close()
    finally:
        (out / f"heights-{part}.txt").write_text("\n".join(lines), encoding="utf-8")
        finish(loop, old, out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
