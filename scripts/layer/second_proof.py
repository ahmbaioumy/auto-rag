"""Second Build and update, on one public database in the really started app, twice, each time on a fresh copy and a fresh app:
Build, a second Build (nothing changed: items, layer, hidden names equal), the admin confirms, Build, Build (equal); rows of
one table taken away + update (the new number is right); one column added + update (in the layer); one table no longer
chosen + Build (not in the layer, not answered); Build again (equal). The confirmations are still there after every step.

    python scripts/layer/second_proof.py <database of scripts/catalog/databases.yaml, or a .sqlite file>
"""
from __future__ import annotations

import contextlib, json, os, re, secrets, shutil, sqlite3, sys, tempfile, time, traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "names4b"), str(ROOT / "scripts" / "catalog")]
import prove  # noqa: E402
import run as names4b  # noqa: E402

rt, real, SETTINGS, STRINGS = names4b.rt, names4b.real, names4b.SETTINGS, names4b.STRINGS
ADDED = "proof_added_amount"
ROUNDS = 2


def quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def sql(db: Path, statement: str) -> list:
    with contextlib.closing(sqlite3.connect(db)) as conn, conn:
        return conn.execute(statement).fetchall()


def count(db: Path, table: str) -> int:
    return sql(db, f"SELECT COUNT(*) FROM {quoted(table)}")[0][0]


def words(table: str) -> str:
    return " ".join(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", table).replace("_", " ").split()).lower()


def one_round(name: str, source: Path, number: int) -> None:
    work = Path(tempfile.mkdtemp(prefix=f"second{number}-", dir=os.environ.get("RUNNER_TEMP"))).resolve()
    db = work / "source.sqlite"
    shutil.copyfile(source, db)
    os.environ["PYTHONUTF8"] = "1"
    os.environ["LOCALAPPDATA"] = str(work / "localappdata")
    loaded = real.write_settings({"sources": {"sql_connections": []}})
    from autorag import app_main
    from autorag.engine import app_sources as src, knowledge_build as kb, knowledge_layer as kl, source_review as sr
    from autorag.engine.config import ConfigService

    url = f"http://127.0.0.1:{int(loaded.get('network.engine_port'))}"
    token = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    user, password = str(SETTINGS["admin_username"]), "Aa1-" + secrets.token_urlsafe(18)

    @contextlib.contextmanager
    def session(first: bool = False):
        app = real.App(work / "server.log", url)
        app.start(float(SETTINGS["startup_timeout_seconds"]))
        try:
            client = rt.HttpPerson(url, SETTINGS)
            if first:
                client.get("/first-run")
                rt._new_admin(client, token, password, user)  # noqa: SLF001
            else:
                page = client.get("/login")
                client.submit(page, rt._find_form(rt.parse(page), "/login"), {"username": user, "password": password})  # noqa: SLF001
            yield client
        except Exception:
            log = work / "server.log"
            lines = log.read_text(encoding="utf-8", errors="replace").splitlines() if log.is_file() else []
            found = [x for x in lines if re.search(r"Error|error|Traceback|WARNING|refus|failed|MSG-", x)]
            print("SERVER LOG", *[x[:600] for x in found[-40:]], sep="\n  ", flush=True)
            raise
        finally:
            app.stop()

    def app_data():
        svc, cfg, _r, _l, _a, store, _s = rt._app_data()  # noqa: SLF001
        return svc, store, src.source_id_of(src.configured_entry(cfg, svc))

    def state() -> tuple:
        _svc, store, _sid = app_data()
        generation = store.active_generation()
        with store.reader_for(generation) as reader:
            items = sorted((i.item_id, json.dumps(i.content, sort_keys=True), i.usable) for i in reader.read_items())
        layer = json.loads((store.gen_dir(generation) / "layer.json").read_text(encoding="utf-8"))
        for one in layer["sources"].values():
            one.pop("key", None)  # reading time and generation number
        return items, layer, tuple(kb.read_hidden_names(store, generation))

    def confirmed() -> set:
        _svc, store, _sid = app_data()
        with store.reader_for(store.active_generation()) as reader:
            return {repr(c) for c in kb.confirmations_from_items(reader.read_items())}

    def layer_columns() -> set:
        svc, store, sid = app_data()
        build = kl.current(store, store.active_generation(), sid, config_service=svc)
        return {(str(e.table).casefold(), str(getattr(e, "column", "")).casefold())
                for e in (*build.entries, *build.layer) if getattr(e, "table", None)}

    def same(label: str, old: tuple, new: tuple) -> None:
        for part, a, b in zip(("items", "layer", "hidden names"), old, new):
            assert a == b, f"{label}: {part} changed " + str([x for x in a if x not in b][:2] if not isinstance(a, dict) else "")

    def review_columns() -> set:
        _svc, store, sid = app_data()
        review = sr.read_reviews(store, store.active_generation()).get(sid) or {}
        return {str(path).casefold() for path in review.get("columns") or ()}

    def kept(label: str, saved: set) -> None:
        lost = saved - confirmed()
        assert not lost, f"{label}: {len(lost)} of {len(saved)} confirmations lost, e.g. {sorted(lost)[:1]}"

    def build(client) -> None:
        _page, _seconds, status = rt._build(client, SETTINGS, STRINGS)  # noqa: SLF001
        assert status == "ready", f"Build {status}: {real.build_state()}"

    def update(client) -> None:
        _svc, store, _sid = app_data()
        before = store.active_generation()
        page = client.get("/admin/update")
        client.submit(page, rt._find_form(rt.parse(page), "/admin/update/run"), {})  # noqa: SLF001
        end = time.monotonic() + 900
        while store.active_generation() == before:
            assert time.monotonic() < end, "no update: " + plain(client.get("/admin/update"))[:1500]
            time.sleep(5)

    def plain(page: str) -> str:
        return " ".join(" ".join(rt.parse(page).text_parts).split())

    def ask(client, question: str) -> tuple[list, str]:
        reply, _asked, text, _sec, message = rt._chat(client, {"question": question}, SETTINGS)  # noqa: SLF001
        found = [] if reply["refused"] else rt.judge.numbers(text)
        return found, f"{question!r} -> {message} {reply['text'][:300]!r}"

    def shows(found: list, value: int) -> bool:
        return bool(found) and rt.judge.same(found[-1][0], found[-1][1], value, "plain")

    def number_right(client, label: str, table: str, question: str) -> None:
        found, seen = ask(client, question)
        assert shows(found, count(db, table)), f"{label}: {'WRONG' if found else 'no'} number, own {count(db, table)}: {seen}"

    def choose_without(client, hidden: str) -> None:
        path, seen, done = "/admin/sources?select=all", {0}, False
        while path:
            page = client.get(path, click=True)
            parsed = rt.parse(page)
            form = rt._find_form(parsed, "/admin/sources/choice")  # noqa: SLF001
            assert form is not None, "no table choice on the page"
            for field in form["fields"]:
                if field["name"] == f"chosen:{hidden}":
                    field["checked"], done = False, True
            client.submit(page, form)
            path = ""
            for anchor in parsed.anchors:
                number_ = re.search(r"/admin/sources\?.*page=(\d+)", anchor["href"])
                if number_ and int(number_.group(1)) not in seen:
                    seen.add(int(number_.group(1)))
                    path = anchor["href"] + "&select=all"
                    break
        assert done, f"{hidden} is not on the table choice"

    tables = [r[0] for r in sql(db, "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]

    with session(first=True) as client:
        _page, connected = rt._connect(client, db, name)  # noqa: SLF001
        assert connected, "not connected"
        rt._save_all_tables(client)  # noqa: SLF001
        build(client)
    first = state()
    with session() as client:
        build(client)
    same("second Build", first, state())
    print(f"STEP {name} {number}: second Build equal, {len(first[0])} items, {len(tables)} tables", flush=True)

    with session() as client:
        rt._grant_all_rights(client)  # noqa: SLF001
        page = client.get("/admin/data")
        form = rt._find_form(rt.parse(page), "/admin/data/recommended")  # noqa: SLF001
        if form is not None:
            client.submit(page, form)
        rt._own_measures(user, True, False)  # noqa: SLF001
        saved = confirmed()
        assert saved, "nothing could be confirmed"
        build(client)
    after_yes = state()
    kept("Build after Yes", saved)
    with session() as client:
        build(client)
        same("second Build after Yes", after_yes, state())
        chosen, tried = None, []
        # a table of fewer rows than this is withheld by the privacy rule (too few values), so the change must leave as many
        smallest = int(app_data()[0].load().get("auto_build.min_value_check_rows")) + 3
        for table in sorted((t for t in tables if count(db, t) >= smallest), key=lambda t: count(db, t)):
            for question in (f"How many {words(table)} are there?", f"How many {words(table)} rows are there?"):
                found, seen = ask(client, question)
                if shows(found, count(db, table)):
                    chosen = (table, question)
                    break
                assert not found, f"WRONG number before any change, own {count(db, table)}: {seen}"
                tried.append(seen)
            if chosen or len(tried) >= 16:
                break
        assert chosen, "no table's rows are counted: " + " || ".join(tried[:3])
    table, question = chosen
    before = count(db, table)
    print(f"STEP {name} {number}: {len(saved)} confirmations; {question!r} = {before}", flush=True)

    sql(db, f"DELETE FROM {quoted(table)} WHERE rowid IN (SELECT rowid FROM {quoted(table)} LIMIT 3)")
    assert count(db, table) == before - 3, "the test change did not happen"
    with session() as client:
        update(client)
        number_right(client, "rows changed", table, question)
    kept("update of rows", saved)

    sql(db, f"ALTER TABLE {quoted(table)} ADD COLUMN {ADDED} DECIMAL(8,2)")
    sql(db, f"UPDATE {quoted(table)} SET {ADDED} = 1.5")
    with session() as client:
        update(client)
        number_right(client, "column added", table, question)
        page = plain(client.get("/admin/understood")).casefold()
    # a new column answers nothing by itself: it is listed for the admin's Yes, on Confirm data and on the layer page
    assert any(path.endswith(f"{table.casefold()}/{ADDED}") for path in review_columns()), "new column not on Confirm data"
    assert ADDED.replace("_", " ") in page, "new column not named on the layer page"
    kept("update with a new column", saved)

    assert table.casefold() in {t for t, _ in layer_columns()}, f"{table} is not in the layer"
    hidden = next(t for t in reversed(tables) if t != table and words(t) != words(table))
    with session() as client:
        choose_without(client, hidden)
        build(client)
        number_right(client, "table hidden", table, question)
        found, seen = ask(client, f"How many {words(hidden)} are there?")
        assert not (shows(found, count(db, hidden)) and count(db, hidden) != count(db, table)), f"hidden table answered: {seen}"
    now = state()
    assert hidden.casefold() not in {t for t, _ in layer_columns()}, f"{hidden} still in the layer"
    kept("Build without a table", saved)
    with session() as client:
        build(client)
        same("second Build without the table", now, state())
        number_right(client, "last Build", table, question)
    kept("last Build", saved)
    print(f"RESULT {name} round {number}: GREEN ({question!r} {before} -> {before - 3}, column added, {hidden} hidden, "
          f"{len(saved)} confirmations kept)", flush=True)


def main(name: str) -> int:
    given = Path(name)
    source = given.resolve() if given.suffix == ".sqlite" else Path(prove.database(name)).resolve()
    name, red = given.stem, 0
    for number in range(1, ROUNDS + 1):
        try:
            one_round(name, source, number)
        except Exception as error:  # noqa: BLE001 - the other round still runs
            red += 1
            traceback.print_exc()
            print(f"RESULT {name} round {number}: RED {type(error).__name__}: {str(error)[:900]}", flush=True)
    return 1 if red else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main(sys.argv[1]))
