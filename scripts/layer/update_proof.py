"""run-layer L6: one update in the really started app. Connect + Build, stop, set the planned time, change the database file,
start the app and wait for the planned update; then read what the admin sees.

    python scripts/layer/update_proof.py
"""
from __future__ import annotations

import contextlib, datetime as dt, os, secrets, sqlite3, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "names4b")]
import run as names4b  # noqa: E402  (make_bakery and the real-app helpers)

rt, real, SETTINGS, STRINGS = names4b.rt, names4b.real, names4b.SETTINGS, names4b.STRINGS


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="layer6-", dir=os.environ.get("RUNNER_TEMP"))).resolve()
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
    finally:
        app.stop()

    svc, _cfg, _r, _l, _a, store, _s = rt._app_data()  # noqa: SLF001
    before = store.active_generation()
    planned = (dt.datetime.now() + dt.timedelta(minutes=3)).strftime("%H:%M")
    svc.save({"refresh": {"daily_time": planned}})
    with contextlib.closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("ALTER TABLE crumb_sale ADD COLUMN tip_amount DECIMAL(8,2)")
        conn.execute("UPDATE crumb_sale SET tip_amount = 1.5")
    print(f"planned {planned}, generation {before}; file changed", flush=True)

    app = real.App(work / "server.log", url)
    app.start(float(SETTINGS["startup_timeout_seconds"]))
    try:
        client = rt.HttpPerson(url, SETTINGS)
        login = client.get("/login")
        client.submit(login, rt._find_form(rt.parse(login), "/login"), {"username": user, "password": password})  # noqa: SLF001
        limit = time.monotonic() + 600
        page = client.get("/admin/update")
        while "new columns 1" not in page:
            assert time.monotonic() < limit, "no update with the new column:\n" + page[-3000:]
            time.sleep(10)
            page = client.get("/admin/update")
    finally:
        app.stop()
    now = store.active_generation()
    assert now > before, (before, now)
    said = page[page.index("The last update:"):].split("<")[0]
    print(f"RESULT generation {before} -> {now}; the admin reads: {said}")


if __name__ == "__main__":
    main()
