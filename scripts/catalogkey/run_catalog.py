"""Run every plan of one database through AnswerEngine.calculate of the checked-out app (GitHub runner only).

The app is installed as in the result test (first admin, connect, all tables, build, all rights, the clear figures and
links confirmed), stopped, and started again inside this process so that the engine object itself can be called.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import sqlite3
import sys
import tempfile
import time
import traceback
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "result"))
import result_test as rt  # noqa: E402

real = rt.real

FILES = {
    "chinook": ("https://github.com/lerocha/chinook-database/releases/download/v1.4.5/Chinook_Sqlite.sqlite",
                "bdf635be69850bd3be09c9a2dbeef7ddfb80036bd3ef3381383cd03b61e4a61a"),
    "northwind": ("https://raw.githubusercontent.com/jpwhite3/northwind-SQLite3/4f56e7f5906dfd23b25244c5bfe8fb5da6402efd/dist/northwind.db",
                  "2f4f5c68dfcd33ba27373eae48c7a4869800c68095ee0f9f0da494f83382a877"),
    "sakila": ("https://raw.githubusercontent.com/bradleygrant/sakila-sqlite3/9394b42d13888c3d3d3d56cd7e9c84fadafb71c7/sakila_master.db",
               "88c91a4a1a6b61f9d3f35904c0a173c887b25e73f20c3c2fdb073818c06f4268"),
}
BIRD = ("https://bird-bench.oss-cn-beijing.aliyuncs.com/dev.zip",
        "cdd6d19faeb45a23970b98d3ef6c40a87987c95459c2cf12076897a60cf5a630")
BIRD_INNER = "dev_20240627/dev_databases.zip"
BIRD_DB = {
    "california_schools": "986817d793479801ed55133e55aa27e335422c0cd3866b54a3d6317b7c5f09c1",
    "debit_card_specializing": "b3d149ad05746dbbe5116e229e17e18f09c39db43cf117d9ef3441753608b691",
    "european_football_2": "e4d361dbeec6591a4b315877c0c481da05c8ff5a3d389b34d6e17b6f15bee4e0",
}


def _get(source: tuple[str, str], target: Path, settings: dict) -> None:
    if rt._download(source[0], target, settings) != source[1]:  # noqa: SLF001
        raise RuntimeError(f"download differs from the pinned SHA-256: {source[0]}")


def fetch(name: str, folder: Path, settings: dict) -> Path:
    target = folder / f"{name}.sqlite"
    if name in FILES:
        _get(FILES[name], target, settings)
        return target
    outer, inner = folder / "dev.zip", folder / "dev_databases.zip"
    _get(BIRD, outer, settings)
    with zipfile.ZipFile(outer) as z, z.open(BIRD_INNER) as src, open(inner, "wb") as out:
        shutil.copyfileobj(src, out)
    outer.unlink()
    with zipfile.ZipFile(inner) as z:
        member = next(i for i in z.namelist() if i.endswith(f"{name}/{name}.sqlite") and "__MACOSX" not in i)
        with z.open(member) as src, open(target, "wb") as out:
            shutil.copyfileobj(src, out)
    inner.unlink()
    if rt.hashlib.sha256(target.read_bytes()).hexdigest() != BIRD_DB[name]:
        raise RuntimeError(f"{name}: database differs from the one the key was computed on")
    return target


def install(name: str, database: Path, app_root: Path, settings: dict, strings: dict, info: dict) -> None:
    """The set-up of the result test with the recommended choices; the app process is stopped at the end."""
    loaded = real.write_settings({"sources": {"sql_connections": []}})
    from autorag import app_main
    from autorag.engine.config import ConfigService

    url = f"http://127.0.0.1:{int(loaded.get('network.engine_port'))}"
    token = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    app = real.App(app_root / "server.log", url)
    app.start(float(settings["startup_timeout_seconds"]))
    try:
        client = rt.HttpPerson(url, settings)
        client.get("/first-run")
        rt._new_admin(client, token, "Aa1-" + secrets.token_urlsafe(18), str(settings["admin_username"]))  # noqa: SLF001
        _page, connected = rt._connect(client, database, name)  # noqa: SLF001
        if not connected:
            raise RuntimeError("the database could not be connected")
        _page, info["tables"] = rt._save_all_tables(client)  # noqa: SLF001
        _page, info["build_seconds"], info["build_state"] = rt._build(client, settings, strings)  # noqa: SLF001
        print(f"build {info['build_state']} {info['build_seconds']}s tables {info['tables']}", flush=True)
        if info["build_state"] != "ready":
            raise RuntimeError(f"build not ready: {json.dumps(real.build_state(), default=str)}")
        rt._grant_all_rights(client)  # noqa: SLF001
        info["measures"] = rt._own_measures(str(settings["admin_username"]), True, False)  # noqa: SLF001
        if info["measures"] is None:
            data_page, _offers = rt._page_offers(client, strings)  # noqa: SLF001
            rt._apply_admin_policy(client, data_page, HERE, strings["policy_recommended"], strings)  # noqa: SLF001
    finally:
        app.stop()


def reply_of(entry: dict, out: object) -> dict:
    reply = {"id": entry["id"]}
    if hasattr(out, "answer"):  # Calculation(answer, rows): the text is what the user sees, the rows are kept beside it
        reply["rows"] = getattr(out, "rows", None)
        out = out.answer
    if hasattr(out, "kind"):
        for name in ("kind", "message_id", "message", "text", "labels", "evidence", "scope", "admin_message", "note_texts"):
            reply[name] = getattr(out, name, None)
    else:
        reply["kind"], reply["text"] = type(out).__name__, ""
        reply["error"] = f"calculate returned {type(out).__name__}, not an answer: {out!r}"[:2000]
    return reply


def ask_all(entries: list[dict], info: dict) -> list[dict]:
    """Start the app in this process; its server slot calls the engine once per plan."""
    from autorag import app_main
    from autorag.engine.config import ConfigService

    replies: list[dict] = []

    class Caller:
        def __init__(self, parts) -> None:
            self.parts = parts

        def serve(self) -> None:
            root = self.parts.data_root
            auth = root / str(self.parts.config_service.engine_setting("app_main", "auth_file"))
            with sqlite3.connect(auth) as con:
                principal = con.execute("select principal_id from users").fetchone()[0]
            engine = self.parts.answers._engine  # noqa: SLF001
            if engine is None:
                raise RuntimeError("the restarted app has no answer engine")
            for entry in entries:
                began = time.monotonic()
                try:
                    reply = reply_of(entry, engine.calculate(dict(entry["plan"]), principal))
                except Exception as exc:  # noqa: BLE001 - a fault is a result
                    reply = {"id": entry["id"], "error": f"{type(exc).__name__}: {exc}"[:600],
                             "trace": traceback.format_exc()[-3000:]}
                reply["seconds"] = round(time.monotonic() - began, 3)
                replies.append(reply)
                print(f"{reply['id']} {reply.get('kind')} {reply.get('message_id') or ''} "
                      f"{str(reply.get('text') or reply.get('error') or '')[:300]!r}", flush=True)

        def shutdown(self) -> None:
            pass

    code = app_main.run(Caller, settings_file=app_main.settings_path(None, ConfigService()), watchdog=False)
    if code != 0 or len(replies) != len(entries):
        info["setup_error"] = f"in-process start ended with {code}, {len(replies)} of {len(entries)} plans run"
    return replies


NEEDS = ("sum", "last", "average")  # one decision per column: the first operation its plans need wins


def true_links(database: Path) -> set[tuple[str, str]]:
    """(child table, parent table) of every link that is true in the data: declared ones, and the two debit card ones
    the database does not declare."""
    with sqlite3.connect(database) as con:
        tables = [r[0] for r in con.execute("select name from sqlite_master where type='table'")]
        found = {(t.casefold(), r[2].casefold()) for t in tables for r in con.execute(f'pragma foreign_key_list("{t}")')}
    return found | {("transactions_1k", "gasstations"), ("transactions_1k", "customers")}


def admin_confirms(entries: list[dict], info: dict, database: Path) -> None:
    """A correct admin, with the product's own functions: the clear and the declared links, then only the columns the
    key's answerable plans use. Nothing a plan expects to be refused is confirmed."""
    from autorag.engine import answer_model as am
    from autorag.engine import app_sources as src
    from autorag.engine import generated_measures as gm
    from autorag.engine import knowledge_build as kb

    svc, cfg, _root, _logs, audit, store, _settings = rt._app_data()  # noqa: SLF001
    source = src.source_id_of(src.configured_entry(cfg, svc))
    build = gm.current_build(store, source, config_service=svc)
    true = true_links(database)
    info["link_states"] = [f"{s.child}.{s.child_column}>{s.parent}.{s.parent_column} {s.state} {s.why} "
                           f"can_accept={s.can_accept} clear={s.clear}" for s in build.link_states]
    print(json.dumps(info["link_states"], indent=1), flush=True)
    links = [s for s in build.link_states
             if s.state != "confirmed" and (s.clear or (s.can_accept and (s.child.casefold(), s.parent.casefold()) in true))]
    if links:
        kb.save_confirmations(store, [am.Confirmation(am.Q_LINK, s.subject, am.ACCEPT) for s in links])
        build = gm.current_build(store, source, config_service=svc)
    wanted: dict[str, set[str]] = {}
    for entry in entries:
        if entry["expect"] not in ("value", "groups"):
            continue
        plan = entry["plan"]
        wanted.setdefault(plan["column"].casefold(), set()).add(plan["operation"])
        for name in [f["column"] for f in plan["filters"]] + [x for x in plan["split"] if x not in ("year", "month")]:
            wanted.setdefault(name.casefold(), set()).add("use")
    done, failed = [], []
    for proposal in gm.list_proposals(build):
        names = {proposal.subject.casefold(), f"{proposal.table}.{proposal.column}".casefold()}
        ops = set().union(*(wanted.get(n, set()) for n in names))
        if not ops:
            continue
        first = next((o for o in NEEDS if o in ops), "use")
        choice = next((c for c in ({"average": "avg"}.get(first, first), "use", "sum", "avg") if c in proposal.allowed), None)
        if choice is None or proposal.decision == choice:
            continue
        try:
            dates = proposal.date_columns
            gm.confirm_one(store, gm.current_build(store, source, config_service=svc), proposal.subject, choice,
                           by=info["admin"], time_column=dates[0] if len(dates) == 1 else "", audit=audit, config_service=svc)
            done.append(f"{proposal.subject}={choice}")
        except Exception as exc:  # noqa: BLE001 - listed, the plan then shows what the app says
            failed.append(f"{proposal.subject}={choice}: {type(exc).__name__}")
    info["admin_confirmed"] = {"links": len(links), "columns": done, "failed": failed}
    print(json.dumps(info["admin_confirmed"]), flush=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("runs on the GitHub runner only (it downloads the database)")
    settings, strings = rt._config()  # noqa: SLF001
    settings["build_timeout_seconds"] = 3600
    key = json.loads((HERE / "key.json").read_text(encoding="utf-8"))
    entries = [e for e in key["plans"] if e["database"] == args.database]
    args.out.mkdir(parents=True, exist_ok=True)
    app_root = Path(tempfile.mkdtemp(prefix="catalog-key-", dir=os.environ.get("RUNNER_TEMP") or None)).resolve()
    os.environ["LOCALAPPDATA"] = str(app_root / "localappdata")
    os.environ["PYTHONUTF8"] = "1"
    info: dict = {"database": args.database, "commit": os.environ.get("APP_COMMIT", ""), "replies": []}
    try:
        database = fetch(args.database, app_root, settings)
        install(args.database, database, app_root, settings, strings, info)
        info["replies"] = ask_all(entries, info)
        info["admin"] = str(settings["admin_username"])
        print("second pass: after the admin's confirmations", flush=True)
        admin_confirms(entries, info, database)
        info["confirmed_replies"] = ask_all(entries, info)
    except Exception as exc:  # noqa: BLE001 - public data only: the trace is the only trace on the runner
        traceback.print_exc()
        info["setup_error"] = f"{type(exc).__name__}: {exc}"[:1500]
        log = app_root / "server.log"
        if log.exists():
            print(log.read_text(encoding="utf-8", errors="replace")[-6000:], flush=True)
    finally:
        (args.out / f"raw-{args.database}.json").write_text(json.dumps(info, indent=1, default=str), encoding="utf-8")
    return 1 if info.get("setup_error") else 0


if __name__ == "__main__":
    raise SystemExit(main())
