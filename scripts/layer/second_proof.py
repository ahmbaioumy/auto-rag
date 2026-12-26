"""Core fault "second Build fails": on one public practice database, in the really started app, Build, Build, the update and
Build again are all ready and keep the same items, layer and hidden names.

    python scripts/layer/second_proof.py <database of scripts/catalog/databases.yaml>
"""
from __future__ import annotations

import json, os, secrets, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "names4b"), str(ROOT / "scripts" / "catalog")]
import prove  # noqa: E402
import run as names4b  # noqa: E402

rt, real, SETTINGS, STRINGS = names4b.rt, names4b.real, names4b.SETTINGS, names4b.STRINGS


def main(name: str) -> None:
    work = Path(tempfile.mkdtemp(prefix="second-", dir=os.environ.get("RUNNER_TEMP"))).resolve()
    db = Path(prove.database(name)).resolve()
    os.environ["PYTHONUTF8"] = "1"
    os.environ["LOCALAPPDATA"] = str(work / "localappdata")
    loaded = real.write_settings({"sources": {"sql_connections": []}})
    from autorag import app_main
    from autorag.engine import knowledge_build as kb
    from autorag.engine.config import ConfigService

    url = f"http://127.0.0.1:{int(loaded.get('network.engine_port'))}"
    token = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    user, password = str(SETTINGS["admin_username"]), "Aa1-" + secrets.token_urlsafe(18)

    def state(step: str) -> tuple:
        _svc, _cfg, _r, _l, _a, store, _s = rt._app_data()  # noqa: SLF001
        generation = store.active_generation()
        with store.reader_for(generation) as reader:
            items = sorted((i.item_id, json.dumps(i.content, sort_keys=True), i.usable) for i in reader.read_items())
        layer = json.loads((store.gen_dir(generation) / "layer.json").read_text(encoding="utf-8"))
        for source in layer["sources"].values():
            source.pop("key", None)  # reading time and generation number
        hidden = tuple(kb.read_hidden_names(store, generation))
        print(f"STATE {name} {step}: generation {generation}, {len(items)} items, {len(hidden)} hidden names", flush=True)
        return items, layer, hidden

    def session(step: str, act) -> None:
        app = real.App(work / "server.log", url)
        app.start(float(SETTINGS["startup_timeout_seconds"]))
        try:
            client = rt.HttpPerson(url, SETTINGS)
            act(client)
        finally:
            app.stop()

    def signed_in(client) -> None:
        page = client.get("/login")
        client.submit(page, rt._find_form(rt.parse(page), "/login"), {"username": user, "password": password})  # noqa: SLF001

    def build(client) -> None:
        _page, _seconds, status = rt._build(client, SETTINGS, STRINGS)  # noqa: SLF001
        assert status == "ready", f"{name}: Build {status}"

    def first(client) -> None:
        client.get("/first-run")
        rt._new_admin(client, token, password, user)  # noqa: SLF001
        _page, connected = rt._connect(client, db, name)  # noqa: SLF001
        assert connected, "not connected"
        rt._save_all_tables(client)  # noqa: SLF001
        build(client)

    def again(client) -> None:
        signed_in(client)
        build(client)

    def update(client) -> None:
        signed_in(client)
        _svc, _cfg, _r, _l, _a, store, _s = rt._app_data()  # noqa: SLF001
        before = store.active_generation()
        page = client.get("/admin/update")
        client.submit(page, rt._find_form(rt.parse(page), "/admin/update/run"), {})  # noqa: SLF001
        end = time.monotonic() + 900
        while store.active_generation() == before:
            assert time.monotonic() < end, f"{name}: no update:\n" + client.get("/admin/update")[-2000:]
            time.sleep(5)

    session("Build 1", first)
    kept = state("Build 1")
    for step, act in (("Build 2", again), ("update", update), ("Build 3", again)):
        session(step, act)
        now = state(step)
        for part, old, new in zip(("items", "layer", "hidden names"), kept, now):
            assert old == new, (f"{name}: {part} changed at {step}",
                                [x for x in old if x not in new][:3] if isinstance(old, (list, tuple)) else "")
    print(f"RESULT {name}: Build, Build, update, Build all ready; items, layer and hidden names equal", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
