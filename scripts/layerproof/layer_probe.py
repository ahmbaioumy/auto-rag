"""Layer proof: measure the knowledge layer a Build makes, on public databases described by other people. GitHub runner only.

`facts`: for the chosen databases, the outside material of the key (description files, declared keys, measured facts; no rows).
`app`: connect one database, Build with the settings as delivered (nothing confirmed), write what the layer holds.
Public log: numbers only. Everything with a name in it goes into the output folder, which the workflow encrypts.
Runner and page driving come from scripts/result (reuse); nothing of the app is changed.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import dataclasses
import hashlib
import io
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

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
ROOT = HERE.parents[1]
SETTINGS = yaml.safe_load((HERE / "settings.yaml").read_text(encoding="utf-8"))
sys.path.insert(0, str(ROOT))


def _result_module():
    sys.path.insert(0, str(ROOT / "scripts" / "result"))
    import result_test  # noqa: E402

    return result_test


def fetch(work: Path) -> Path:
    """Download the public archive, unpack it (inner archives too) into an empty folder of its own."""
    rt = _result_module()
    settings = dict(rt._config()[0], **SETTINGS["download"])
    archive = work / "source.zip"
    digest = rt._download(SETTINGS["source"]["address"], archive, settings)
    print(f"archive bytes {archive.stat().st_size} sha256 {digest}", flush=True)
    data = work / "data"
    data.mkdir()
    with zipfile.ZipFile(archive) as z:
        z.extractall(data)
    archive.unlink()
    for inner in list(data.rglob("*.zip")):
        if "__MACOSX" not in inner.parts:
            with zipfile.ZipFile(inner) as z:
                z.extractall(inner.parent)
            inner.unlink()
    (work / "sha256.txt").write_text(digest, encoding="utf-8")
    return data


def databases(data: Path) -> list[Path]:
    """Every database folder that has a description folder, in name order (the index is all the log says)."""
    found = {p.name: p for p in data.rglob("*") if p.is_dir() and "__MACOSX" not in p.parts
             and (p / f"{p.name}.sqlite").is_file() and (p / "database_description").is_dir()}
    return [found[name] for name in sorted(found)]


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _descriptions(folder: Path) -> dict[str, dict[str, dict[str, str]]]:
    out: dict[str, dict[str, dict[str, str]]] = {}
    for path in sorted((folder / "database_description").glob("*.csv")):
        raw = path.read_bytes()
        for encoding in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                text = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        rows = {}
        for row in csv.DictReader(io.StringIO(text)):
            clean = {str(k or "").strip(): str(v or "").strip() for k, v in row.items() if k}
            column = clean.get("original_column_name", "")
            if column:
                rows[column.casefold()] = clean
        out[path.stem.casefold()] = rows
    return out


def _declared_from_authors(data: Path, name: str) -> tuple[list, list]:
    """Primary and foreign keys the benchmark's authors wrote down (*_tables.json)."""
    for path in data.rglob("*_tables.json"):
        if "__MACOSX" in path.parts:
            continue
        for entry in json.loads(path.read_text(encoding="utf-8")):
            if entry.get("db_id") != name:
                continue
            tables = entry["table_names_original"]
            columns = entry["column_names_original"]

            def at(index):
                table, column = columns[index]
                return [tables[table], column]

            keys = [[at(i) for i in (k if isinstance(k, list) else [k])] for k in entry.get("primary_keys", [])]
            return keys, [[*at(child), *at(parent)] for child, parent in entry.get("foreign_keys", [])]
    return [], []


def facts(database: Path, name: str, described: dict, authors: tuple[list, list]) -> dict:
    out: dict = {"name": name, "tables": {}}
    keys, links = authors
    out["authors_primary_keys"], out["authors_links"] = keys, links
    with contextlib.closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.text_factory = lambda b: b.decode("utf-8", "replace")
        tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        own_links = []
        for table in tables:
            rows = db.execute(f"SELECT COUNT(*) FROM {_q(table)}").fetchone()[0]
            columns = {}
            for _cid, column, kind, notnull, _default, pk in db.execute(f"PRAGMA table_info({_q(table)})").fetchall():
                c = _q(column)
                distinct, filled, length, ints, numbers, days, stamps = db.execute(
                    f"SELECT COUNT(DISTINCT {c}), COUNT({c}), AVG(LENGTH({c})), "
                    f"SUM(typeof({c})='integer'), SUM(typeof({c}) IN ('integer','real')), "
                    f"SUM({c} GLOB '[12][0-9][0-9][0-9]-[01][0-9]-[0-3][0-9]*'), "
                    f"SUM({c} GLOB '[0-9][0-9]:[0-9][0-9]*') FROM {_q(table)}").fetchone()
                columns[column] = {"type": kind, "pk": pk, "notnull": notnull, "distinct": distinct, "filled": filled,
                                   "avg_length": round(length or 0, 1), "integers": ints or 0, "numbers": numbers or 0,
                                   "iso_days": days or 0, "clock": stamps or 0,
                                   "description": described.get(table.casefold(), {}).get(column.casefold(), {})}
            for row in db.execute(f"PRAGMA foreign_key_list({_q(table)})").fetchall():
                own_links.append([table, row[3], row[2], row[4] or ""])
            out["tables"][table] = {"rows": rows, "columns": columns}
        out["declared_links"] = own_links
        measured = []
        for link in {tuple(x) for x in own_links + links}:
            child, column, parent, key = link
            with contextlib.suppress(sqlite3.Error):
                total, orphan = db.execute(
                    f"SELECT COUNT(*), SUM({_q(column)} NOT IN (SELECT {_q(key)} FROM {_q(parent)} WHERE {_q(key)} IS NOT NULL)) "
                    f"FROM {_q(child)} WHERE {_q(column)} IS NOT NULL").fetchone()
                rows_, distinct = db.execute(f"SELECT COUNT(*), COUNT(DISTINCT {_q(key)}) FROM {_q(parent)}").fetchone()
                measured.append({"link": list(link), "child_values": total, "orphans": orphan or 0,
                                 "parent_unique": rows_ == distinct})
        out["measured_links"] = measured
    return out


def layer(database: Path, work: Path, out: Path) -> dict:
    """Connect, choose all tables, Build; nothing confirmed. Returns what the layer of the active generation holds."""
    rt = _result_module()
    real = rt.real
    settings, strings = rt._config()
    settings.update(SETTINGS["app"])
    app_root = work / "app"
    app_root.mkdir()
    os.environ["LOCALAPPDATA"] = str(app_root / "localappdata")
    os.environ["PYTHONUTF8"] = "1"
    result: dict = {"connected": False, "tables_selected": 0, "build_state": "not_run", "build_seconds": 0}
    app = None
    try:
        loaded = real.write_settings({"sources": {"sql_connections": []}})
        from autorag import app_main
        from autorag.engine.config import ConfigService

        url = f"http://127.0.0.1:{int(loaded.get('network.engine_port'))}"
        token = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
        with_model = bool(os.environ.get("LAYER_MODEL"))
        app = (real.App(out / "server.log", url, command=(str(HERE / "counted_app.py"),)) if with_model
               else real.App(out / "server.log", url))
        app.start(float(settings["startup_timeout_seconds"]))
        client = rt.HttpPerson(url, settings)
        client.get("/first-run")
        rt._new_admin(client, token, "Aa1-" + secrets.token_urlsafe(18), str(settings["admin_username"]))
        _page, result["connected"] = rt._connect(client, database, "probe")
        if not result["connected"]:
            return result
        _page, result["tables_selected"] = rt._save_all_tables(client)
        _page, result["build_seconds"], result["build_state"] = rt._build(client, settings, strings)
        result["build_detail"] = real.build_state()
        if result["build_state"] != "ready":
            rt._explain_build_failure(app_root / "diagnosis")
            return result
        result.update(read_layer(rt))
        try:  # the admin's page of open questions, where the measured version has one (names only, no values)
            page = client.get("/admin/understood")
            result["understood_page"] = page if client.last_status == 200 else ""
        except Exception as fault:
            traceback.print_exc()
            result["understood_page"] = ""
        if with_model:  # what is above is the state by the rules alone; now a model becomes ready
            try:
                result["with_model"] = model_phase(rt, client, work, out, result)
            except Exception as fault:
                traceback.print_exc()
                result["with_model"] = {"model": {"fault": type(fault).__name__}}
            return result
        try:  # nothing changed: a second Build must leave the same layer
            _page, result["rebuild_seconds"], result["rebuild_state"] = rt._build(client, settings, strings)
            if result["rebuild_state"] == "ready":
                result["rebuild_differences"] = differences(result, read_layer(rt))
            else:
                result["rebuild_detail"] = real.build_state()
                print("REBUILD", {k: result["rebuild_detail"].get(k) for k in ("step", "reason", "done", "tables_done")})
                rebuild_again(rt)
        except Exception as fault:
            traceback.print_exc()
            result["rebuild_state"] = f"harness fault {type(fault).__name__}"
        return result
    finally:
        if app is not None:
            app.stop()


def model_phase(rt, client, work: Path, out: Path, rules: dict) -> dict:
    """The pinned model into the places the app reads, chosen and tested on the admin's page, "Learn now", then the app is
    left alone until its judging of the columns has ended and the update it asks for is published."""
    import re

    from autorag import app_main
    from autorag.engine.config import ConfigService

    real = rt.real
    pin = json.loads((ROOT / "scripts" / "person6" / "model.json").read_text(encoding="utf-8"))
    svc, cfg, root, _logs, _audit, store, _settings = rt._app_data()
    folder = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_model", "model_folder"))
    folder.mkdir(parents=True, exist_ok=True)
    real.fetch(pin["model"]["url"], folder / pin["model"]["file"], pin["model"]["sha256"])
    archive = work / "llama.zip"
    real.fetch(pin["llama"]["zip_url"], archive, pin["llama"]["zip_sha256"])
    with zipfile.ZipFile(archive) as packed:
        packed.extractall(work / "llama")
    shutil.copytree(next((work / "llama").rglob("llama-server.exe")).parent, ROOT / "autorag_staging" / "llama_cpp",
                    dirs_exist_ok=True)
    began = time.monotonic()
    page = client.get("/admin/model")
    form = rt._find_form(rt.parse(page), "/admin/model/test")
    if form is None:
        raise RuntimeError("the model page shows no form")
    client.submit(page, form, {"model_file": pin["model"]["file"]})
    ready = False
    while time.monotonic() - began < 900 and not ready:
        ready = "Status: Ready" in re.sub(r"<[^>]+>", "", client.get("/admin/model"))
        time.sleep(0 if ready else 5)
    info = {"ready": ready, "ready_seconds": round(time.monotonic() - began)}
    page = client.get("/admin/understood")
    form = rt._find_form(rt.parse(page), "/admin/understood/learn")
    info["learn_now"] = form is not None
    if form is not None:
        client.submit(page, form, {})
    log = out / "server.log"
    memory = root / str(svc.engine_setting("generated_measures", "person_model_memory_file"))

    def held() -> dict:
        try:
            return json.loads(memory.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def finds() -> dict:
        return {subject: item for of_source in (held().get("found") or {}).values() for subject, item in of_source.items()}

    began, seen, changed = time.monotonic(), 0, time.monotonic()
    while not held().get("judged"):  # no page is asked while the model judges: the learning gives way to a person
        lines = log.read_text(encoding="utf-8", errors="replace").count("\nCALL ")
        if lines != seen:
            seen, changed = lines, time.monotonic()
        if time.monotonic() - changed > 1800 or time.monotonic() - began > 9000:
            break
        time.sleep(10)
    info["ended"] = "judged" if held().get("judged") else "gave up waiting"
    info["judging_seconds"] = round(time.monotonic() - began)
    time.sleep(20)
    listed = finds()
    info["listed"] = len(listed)
    info["listed_states"] = sorted({str(i.get("state")) for i in listed.values()})
    off = read_layer(rt)  # the switch is off: the finds are only listed
    info["changed_while_listed"] = len([x for x in differences(rules, off) if x[0] == "entries"])
    # the admin's switch, on the model page
    began = time.monotonic()
    page = client.get("/admin/model")
    form = rt._find_form(rt.parse(page), "/admin/model/settings")
    if form is None:
        raise RuntimeError("the model page shows no settings form")
    client.submit(page, form, {"closes_columns": "on"})
    first = all_in = None
    state, waiting = off, list(listed)
    while listed and time.monotonic() - began < 5400:
        time.sleep(15)
        with contextlib.suppress(Exception):  # a generation being written: read at the next turn
            state = read_layer(rt)
            open_now = {f"{e['table']}.{e['column']}" for e in state["entries"]
                        if e["kind"] == "column" and e["role"] != "personal"}
            waiting = [x for x in listed if x in open_now or finds().get(x, {}).get("state") == "suggested"]
            if len(waiting) < len(listed) and first is None:
                first = round(time.monotonic() - began)
            if not waiting:
                all_in = round(time.monotonic() - began)
                break
    info.update(first_in_force_seconds=first, all_in_force_seconds=all_in, not_in_force=len(waiting))
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    calls = [x for x in lines if x.startswith("CALL ok")]
    info["calls"] = len(calls)
    info["gave_way"] = sum(x.startswith("CALL gaveway") for x in lines)
    info["columns_asked"] = sum(int(re.search(r"columns=(\d+)", x)[1]) for x in calls)
    info["unanswered"] = sum(int(re.search(r"columns=(\d+)", x)[1]) - int(re.search(r"answered=(\d+)", x)[1]) for x in calls)
    info["call_seconds"] = round(sum(float(re.search(r" s=([\d.]+)", x)[1]) for x in calls))
    info["tables_asked"] = len({x[x.index("Table: "):] for x in calls})
    info["learn_failures"] = sum("layer_learn_failed" in x or "column_model_failed" in x for x in lines)
    print("MODELPHASE", json.dumps(info))
    result = {k: v for k, v in rules.items() if k not in ("understood_page", "with_model")}
    result.update(state)
    result["model"] = dict(info, found=listed, found_after=finds())
    return result


def rebuild_again(rt) -> None:
    """The failed second Build once more in this process, on the app's own store, so that the fault has a traceback."""
    from autorag.engine import app_sources as src
    from autorag.engine import knowledge_build as kb
    from autorag.engine.egress_guard import EgressGuard

    svc, cfg, root, logs, audit, store, _settings = rt._app_data()
    from autorag.engine import item_gate
    from autorag.engine import knowledge_store as ks

    def watched(kind):
        """Print where a refusal is made and the simple local values there (encrypted output only)."""
        first = kind.__init__

        def init(self, *args, **kwargs):
            first(self, *args, **kwargs)
            frame = sys._getframe(1)
            print("REFUSAL", kind.__name__, args)
            for _ in range(4):
                if frame is None:
                    break
                simple = {k: str(v)[:300] for k, v in frame.f_locals.items() if k in (
                    "name", "low", "item", "side", "key", "names", "columns", "hidden", "sensitive_names", "fields", "cols",
                    "used_then", "source_id", "value", "path")}
                print("AT", frame.f_code.co_filename.rsplit("autorag", 1)[-1], frame.f_lineno, frame.f_code.co_name, simple)
                frame = frame.f_back

        kind.__init__ = init

    watched(item_gate.GateRefused)
    watched(ks.StoreRefusedError)
    try:
        egress = EgressGuard.from_config(cfg, config_service=svc,
                                         audit_db_path=logs / str(svc.engine_setting("app_main", "audit_file")),
                                         last_block_path=logs / str(svc.engine_setting("app_main", "egress_block_file")))
        source = src.knowledge_source(cfg, svc, audit=audit, egress=egress, data_root=root)
        kb.build_knowledge(source, store=store, config_service=svc, config=cfg, audit_store=audit)
        print("REBUILD again: no fault")
    except Exception:
        traceback.print_exc()


def differences(first: dict, second: dict) -> list:
    """(section, "gone" or "new", item) for every item of the layer that is not the same after the second Build."""
    out = []
    for section in ("tables", "links", "link_states", "entries", "proposals", "admin_records"):
        old, new = ({json.dumps({k: v for k, v in item.items() if "generation" not in k and not k.endswith("_at")},
                                sort_keys=True, ensure_ascii=False, default=str) for item in side.get(section, [])}
                    for side in (first, second))
        out += [(section, "gone", item) for item in sorted(old - new)] + [(section, "new", item) for item in sorted(new - old)]
    return out


def read_layer(rt) -> dict:
    from autorag.engine import answer_model as am
    from autorag.engine import app_sources as src
    from autorag.engine import generated_measures as gm
    from autorag.engine import knowledge_build as kb

    svc, cfg, _root, _logs, _audit, store, _settings = rt._app_data()
    source_id = src.source_id_of(src.configured_entry(cfg, svc))
    build = gm.current_build(store, source_id, config_service=svc)
    snapshot = kb.read_structure(store, store.active_generation(), source_id)
    model = build.model
    words = gm.Settings.read(svc)
    state = {t.name: {"persons": getattr(t, "persons", None), "judgment": getattr(t, "table_judgment", None),
                      "facts": getattr(t, "table_facts", None),
                      "columns": {c.name: {"person": c.person, "crowd": c.crowd, "cleared": c.cleared, "sensitive": c.sensitive,
                                           "reason": getattr(c, "sensitive_reason", None), "looks": c.looks,
                                           "distinct": c.distinct_count,
                                           "personal": gm.is_personal(c.name, words, t.name, c.about_a_person, c.cleared)}
                                  for c in t.columns}} for t in snapshot.tables}
    return {
        "state": state,
        "snapshot": {am.physical_name(snapshot.dialect, t.schema_name, t.name): {"name": t.name, "columns": [c.name for c in t.columns]}
                     for t in snapshot.tables},
        "tables": [dataclasses.asdict(t) for t in model.tables],
        "links": [dataclasses.asdict(x) for x in model.links],
        "link_states": [dataclasses.asdict(x) for x in build.link_states],
        "entries": [dataclasses.asdict(x) for x in build.entries],
        "proposals": [dataclasses.asdict(x) for x in build.proposals],
        "admin_records": [dataclasses.asdict(x) for x in build.admin_records],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("facts", "app"))
    parser.add_argument("--out", required=True)
    parser.add_argument("--index", type=int)
    parser.add_argument("--set", default="bird", choices=("bird", "fresh", "new", "twin", "twinb"))
    args = parser.parse_args()
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("databases are loaded on the GitHub runner only")
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="layer-", dir=os.environ.get("RUNNER_TEMP") or None)).resolve()
    quiet = (out / "run.log").open("w", encoding="utf-8")  # names stay in here
    code = 0
    public = sys.stdout
    try:
        material: list = []  # per database: (SQLite file, name, descriptions, authors' keys)
        if args.set.startswith("twin"):  # invented tables only: built here from the twin script, nothing is downloaded
            import importlib

            sys.path.insert(0, str(HERE / "twin"))
            make_twin = importlib.import_module("make_twin2" if args.set == "twinb" else "make_twin")

            for path in make_twin.build(work / "twin")[args.index:args.index + 1]:
                material.append((args.index, Path(path), f"twin-{args.index}", {}, ([], []),
                                 hashlib.sha256(Path(path).read_bytes()).hexdigest()))
        elif args.set != "bird":
            os.environ["LAYER_SET"] = args.set
            import fresh

            rt = _result_module()
            settings = dict(rt._config()[0], **SETTINGS["download"])
            wanted = range(len(fresh.SOURCES)) if args.index is None else [args.index]
            for number in wanted:
                database, digest = fresh.build(number, work, lambda a, p: rt._download(a, p, settings))
                material.append((number, database, f"{args.set}-{number}", {}, ([], []), digest))
        else:
            data = fetch(work)
            found = databases(data)
            print(f"databases with descriptions: {len(found)}", flush=True)
            chosen = SETTINGS["source"]["chosen"]
            digest = (work / "sha256.txt").read_text(encoding="utf-8")
            for number in (range(len(chosen)) if args.mode == "facts" else [args.index]):
                folder = found[chosen[number]]
                material.append((number, folder / f"{folder.name}.sqlite", folder.name, _descriptions(folder),
                                 _declared_from_authors(data, folder.name), digest))
        if args.mode == "facts":
            for number, database, name, described, authors, digest in material:
                got = facts(database, name, described, authors)
                got["sha256"] = digest
                (out / f"facts-{number}.json").write_text(json.dumps(got, ensure_ascii=False, default=str), encoding="utf-8")
                print(f"db {number}: tables {len(got['tables'])} columns "
                      f"{sum(len(t['columns']) for t in got['tables'].values())}", flush=True)
        else:
            _number, source, _name, _described, _authors, digest = material[0]
            database = work / "source.sqlite"
            shutil.copyfile(source, database)
            source.unlink()
            planted = HERE / "plant-bird.b64"
            if args.set == "bird" and planted.is_file() and os.environ.get("LAYER_PLANT_BIRD"):  # trial of the planted-doubt measure on the old set
                import base64

                import fresh

                with contextlib.closing(sqlite3.connect(database)) as db:
                    fresh._plant(db, json.loads(base64.b64decode(planted.read_text(encoding="utf-8")))[str(args.index)])
                    db.commit()
            began = time.monotonic()
            with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
                got = layer(database, work, out)
            got["archive_sha256"] = digest
            judged = got.pop("with_model", None)
            if judged is not None:
                (out / "with_model").mkdir(exist_ok=True)
                (out / "with_model" / f"layer-{args.index}.json").write_text(
                    json.dumps(judged, ensure_ascii=False, default=str), encoding="utf-8")
                numbers = {k: v for k, v in judged.get("model", {}).items() if not k.startswith("found")}
                print(f"db {args.index}: model {json.dumps(numbers)}", file=public)
            (out / f"layer-{args.index}.json").write_text(json.dumps(got, ensure_ascii=False, default=str), encoding="utf-8")
            print(f"db {args.index}: connected {got['connected']} tables {got['tables_selected']} build {got['build_state']} "
                  f"build_s {got['build_seconds']} total_s {round(time.monotonic() - began)} "
                  f"entries {len(got.get('entries', []))} links {len(got.get('links', []))} rebuild {got.get('rebuild_state')} "
                  f"rebuild_s {got.get('rebuild_seconds')} "
                  f"changed {len(got['rebuild_differences']) if 'rebuild_differences' in got else 'unknown'}", file=public)
            code = 0 if got["build_state"] == "ready" else 1
    except Exception as fault:
        traceback.print_exc(file=quiet)
        print(f"fault: {type(fault).__name__} (details in the encrypted output)", file=public)
        code = 1
    finally:
        quiet.close()
        shutil.rmtree(work, ignore_errors=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
