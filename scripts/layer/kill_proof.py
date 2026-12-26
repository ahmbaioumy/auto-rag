"""run-layer L6b: the process of the really started app is ended during an update; after the next start the layer is whole (the
old one or the new one), a question is answered and the next update runs.

    python scripts/layer/kill_proof.py
"""
from __future__ import annotations

import contextlib, json, os, secrets, sqlite3, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "names4b")]
import run as names4b  # noqa: E402

rt, real, SETTINGS, STRINGS = names4b.rt, names4b.real, names4b.SETTINGS, names4b.STRINGS
# No admin has said Yes to any figure here: the first of these that the app answers BEFORE anything is ended is the one
# asked after every restart.
QUESTIONS = (("How many crumb sales are there?", "SELECT COUNT(*) FROM crumb_sale"),
             ("How many crumb sale rows are there?", "SELECT COUNT(*) FROM crumb_sale"),
             ("What is the total sale amount?", "SELECT SUM(sale_amount) FROM crumb_sale"),
             ("How many loaves in total?", "SELECT SUM(loaves) FROM crumb_sale"))


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="layer6k-", dir=os.environ.get("RUNNER_TEMP"))).resolve()
    db = work / "source.sqlite"
    names4b.make_bakery(db)
    os.environ["PYTHONUTF8"] = "1"
    os.environ["LOCALAPPDATA"] = str(work / "localappdata")
    loaded = real.write_settings({"sources": {"sql_connections": []}})
    from autorag import app_main
    from autorag.engine import knowledge_layer as kl
    from autorag.engine.config import ConfigService

    url = f"http://127.0.0.1:{int(loaded.get('network.engine_port'))}"
    token = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    user, password = str(SETTINGS["admin_username"]), "Aa1-" + secrets.token_urlsafe(18)
    limit = float(SETTINGS["startup_timeout_seconds"])

    def started(command=None):
        app = real.App(work / "server.log", url) if command is None else real.App(work / "server.log", url, command)
        app.start(limit)
        return app

    def signed_in():
        client = rt.HttpPerson(url, SETTINGS)
        page = client.get("/login")
        client.submit(page, rt._find_form(rt.parse(page), "/login"), {"username": user, "password": password})  # noqa: SLF001
        return client

    def update_now(client):
        page = client.get("/admin/update")
        client.submit(page, rt._find_form(rt.parse(page), "/admin/update/run"), {})  # noqa: SLF001

    def waited(done, what):
        end = time.monotonic() + 600
        while not done():
            assert time.monotonic() < end, what
            time.sleep(1)

    app = started()
    try:
        client = rt.HttpPerson(url, SETTINGS)
        client.get("/first-run")
        rt._new_admin(client, token, password, user)  # noqa: SLF001
        _page, connected = rt._connect(client, db, "bakery")  # noqa: SLF001
        assert connected, "not connected"
        rt._save_all_tables(client)  # noqa: SLF001
        _page, _seconds, state = rt._build(client, SETTINGS, STRINGS)  # noqa: SLF001
        assert state == "ready", state
        rt._grant_all_rights(client)  # noqa: SLF001 - nobody may see a table before this
        rt._own_measures(user, True, False)  # noqa: SLF001 - the admin's Yes to the clear figures, so that a sum is answered
    finally:
        app.stop()
    _svc, _cfg, _r, _l, _a, store, _s = rt._app_data()  # noqa: SLF001

    def whole() -> int:
        generation = store.active_generation()
        folder = store.gen_dir(generation)
        with store.reader_for(generation) as reader:  # refuses a generation whose files do not match its list
            assert reader.read_items()
        held = json.loads((folder / kl.FILE).read_text(encoding="utf-8"))
        assert held["version"] == kl.program_version() and held["sources"], "no layer"
        return generation

    def asked(client, question, sql):
        with contextlib.closing(sqlite3.connect(db)) as conn:
            own = conn.execute(sql).fetchone()[0]
        reply, _asked, text, _sec, message = rt._chat(client, {"question": question}, SETTINGS)  # noqa: SLF001
        found = rt.judge.numbers(text)
        right = bool(found) and rt.judge.same(found[-1][0], found[-1][1], own, "plain")
        return right, (question, message, reply["text"][:300], own)

    def answered(client) -> str:
        right, seen = asked(client, *chosen[0])
        assert right, seen
        return "right"

    chosen = []
    app = started()
    try:
        client = signed_in()
        for question, sql in QUESTIONS:
            right, seen = asked(client, question, sql)
            print("BEFORE", right, seen, flush=True)
            if right:
                chosen.append((question, sql))
                break
    finally:
        app.stop()
    assert chosen, "no question is answered even before the first kill"

    for number, where in enumerate(("reading", "before_commit", "after_commit"), 1):
        with contextlib.closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(f"ALTER TABLE crumb_sale ADD COLUMN extra_{number} INTEGER")
        before = whole()
        marker = work / f"marker-{where}"
        os.environ.update(L6_KILL_AT=where, L6_MARKER=str(marker))
        app = started(("scripts/layer/kill_app.py",))
        try:
            update_now(signed_in())
            waited(marker.is_file, f"{where}: the point was never reached")
        finally:
            app.kill()  # TerminateProcess: nothing is closed, released or cleaned up
        app = started()
        try:
            client = signed_in()
            found = whole()
            assert found == before + (1 if where == "after_commit" else 0), (where, before, found)
            first = answered(client)
            update_now(client)
            waited(lambda: store.active_generation() > found, f"{where}: the next update did not run")
            after = whole()
            second = answered(client)
        finally:
            app.stop()
        print(f"RESULT kill at {where}: generation {before} -> after restart {found} -> after next update {after}; "
              f"answer {first}, then {second}", flush=True)


if __name__ == "__main__":
    main()
