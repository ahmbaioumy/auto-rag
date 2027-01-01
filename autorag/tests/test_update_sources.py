"""Order filesupd: a layer made from files, from a database with web pages, or from a database with files is updated like
one made from a database alone. All data is invented; the pages come from a small server inside the test.

The database parts run on a database file, or on SQL Server when CORE_REFRESH_SQLSERVER is set."""
from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import sqlite3
import threading
import time
import unittest
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import openpyxl
import pytest
from anyio.from_thread import start_blocking_portal
from docx import Document
from fastapi.testclient import TestClient

from autorag import app_main
from autorag.engine import build_layer, build_run, core_options, layer_publish, topic_answers, web_package_adapter
from autorag.engine import refresh_wire as rw
from autorag.engine.app_update import create_update_service
from autorag.engine.audit import AuditStore
from autorag.engine.auth_store import InMemoryVault
from autorag.engine.build_review_service import BuildReviewService
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.model_adapter import CancelToken
from autorag.tests import test_build_publish as bp
from autorag.tests.fixtures.g6.builders import make_pdf_streams
from autorag.tests.test_build_layer import Scripted
from autorag.tests.test_day_update_columns import FileSource, ServerSource
from autorag.tests.test_refresh_wire import SQL_SERVER

_PASSWORD = "Update page password 12"
_POST = {"Host": "127.0.0.1:8000", "Origin": "http://127.0.0.1:8000", "Content-Type": "application/x-www-form-urlencoded"}


# ---- invented files --------------------------------------------------------------------------------------------------------

def sales_rows(count: int = 120) -> list[tuple[int, str, int]]:
    return [(i, (dt.date(2025, 1, 1) + dt.timedelta(i % 200)).isoformat(), 10 + i % 37) for i in range(1, count + 1)]


def write_sales(folder: Path, rows: list[tuple[int, str, int]]) -> Path:
    path = folder / "sales.csv"
    path.write_text("sale_no,sale_date,amount\n" + "".join(f"{a},{b},{c}\n" for a, b, c in rows), encoding="utf-8")
    return path


def write_stock(folder: Path) -> Path:
    path = folder / "stock.xlsx"
    book = openpyxl.Workbook()
    book.active.title = "stock"
    book.active.append(["item_no", "counted_on", "pieces"])
    for i in range(1, 41):
        book.active.append([i, dt.date(2025, 1, 1) + dt.timedelta(i), i % 9 + 1])
    book.save(path)
    return path


def write_text(folder: Path, name: str, sentence: str) -> Path:
    path = folder / name
    if name.endswith(".docx"):
        made = Document()
        made.add_paragraph(sentence)
        made.save(str(path))
    elif name.endswith(".pdf"):
        make_pdf_streams(path, streams=[f"BT /F1 10 Tf 72 700 Td ({sentence}) Tj ET "])
    else:
        path.write_text(sentence + "\n", encoding="utf-8")
    return path


class Reader(Scripted):
    """The scripted model, which also reads a piece of text: it finds nothing to say about it."""

    def complete_json(self, user_prompt, required_keys, *, system_prompt, schema, cancel, **rest):
        if schema["title"] != "TextReply":
            return super().complete_json(user_prompt, required_keys, system_prompt=system_prompt, schema=schema,
                                         cancel=cancel, **rest)
        self.seen += 1
        items = schema["$defs"]["TextItem"]["properties"]["item"]["enum"]
        return {"parsed": {"version": "1.0", "slice": schema["properties"]["slice"]["enum"][0],
                           "items": [{"item": i, "statements": []} for i in items], "remaining": []}}


# ---- one published layer, updated by the object the button runs -------------------------------------------------------------

class Rig:
    def __init__(self, folder: Path, *, database: bool = False, files: list[Path] | None = None) -> None:
        self.case = unittest.TestCase()
        self.data = folder / "data"
        self.data.mkdir()
        extra = {}
        if SQL_SERVER:
            extra["proof_override_path"] = Path(__file__).resolve().parents[1] / "proofs" / "live_sql_proof_overrides.yaml"
        self.svc = ConfigService(user_config_path=folder / "settings.yaml", **extra)
        self.egress = EgressGuard.from_config(self.svc.load(), config_service=self.svc,
                                              audit_db_path=folder / "egress.sqlite",
                                              last_block_path=folder / "block.json")
        self.world = (ServerSource if SQL_SERVER else FileSource)(folder, self.svc, self.egress) if database else None
        self.store = KnowledgeStore(dataclasses.replace(StoreSettings.from_config(self.svc),
                                                        store_folder=str(folder / "store")))
        self.audit = AuditStore(folder / "audit.sqlite")
        self.files, self.addresses, self.model = list(files or []), [], Reader()
        self.updates = rw.LayerUpdates(self.data, svc=self.svc, store=self.store, sources=self.sources,
                                       adapter=lambda: self.model, publish=self.publish, files=lambda: self.files,
                                       audit=self.audit)
        self.updates.web = self.web

    def sources(self):
        return self.world.sources() if self.world else []

    def web(self):
        reads = self.addresses and self.svc.engine_setting("web_read", "enabled")
        return list(self.addresses), (web_package_adapter.reader_for(self.svc, self.addresses, self.egress)
                                      if reads else None)

    def settings(self, **changes: Any) -> None:
        core_options.write(core_options.options_file(self.svc.user_config_path), changes)

    def publish(self, actor: str) -> None:
        layer_publish.publish_run(self.data, svc=self.svc, store=self.store, egress=self.egress, actor=actor,
                                  audit=self.audit)

    def answer(self) -> None:
        service = BuildReviewService(self.data, svc=self.svc)
        service.publisher = self.publish
        service.served = lambda: str((layer_publish.served_record(self.store) or {}).get("map", ""))
        outcome = build_run.replay(self.data, self.svc)
        packages = [p for p in build_run.load_packages(self.data, self.svc) if p.payload_kind == "TABLE"]
        bp.answer_on_the_pages(service, SimpleNamespace(outcome=outcome, packages=packages))
        assert service.finish("admin") == "saved", service.overview()
        assert service.publish("admin") == "saved"

    def first_publish(self) -> None:
        addresses, web = self.web()
        with pytest.MonkeyPatch.context() as patched:
            patched.setattr(build_layer, "package_snapshot", bp.opening)
            build_layer.build_layer(self.sources(), svc=self.svc, config=self.svc.load(), data_root=self.data,
                                    adapter=self.model, token=CancelToken(), files=self.files, web=web,
                                    addresses=addresses)
        self.answer()

    def update(self) -> rw.Update:
        with pytest.MonkeyPatch.context() as patched:
            patched.setattr(build_layer, "package_snapshot", bp.opening)
            made = self.updates.run(lambda: False)
        print(f"update: {made.result} {made.key} {dict(made.values)} changed={made.tables_changed}", flush=True)
        return made

    def reads(self) -> dict[str, str]:
        return {r["name"] or r["id"]: r["result"] for r in rw.read_state(self.data).get("source_reads", ())}

    def generation(self) -> int:
        return self.store.active_generation()


def held_sum(store: KnowledgeStore, column: str) -> int:
    """The total of a column in the published layer, over every table that has it."""
    total, found = 0, False
    with closing(sqlite3.connect(store.gen_dir(store.active_generation()) / topic_answers.FILE_NAME)) as db:
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            if column in [r[1] for r in db.execute(f'PRAGMA table_info("{table}")')]:
                found = True
                total += int(db.execute(f'SELECT COALESCE(SUM("{column}"),0) FROM "{table}"').fetchone()[0])
    assert found, column
    return total


@pytest.fixture
def rigs(tmp_path):
    made: list[Rig] = []

    def make(**given: Any) -> Rig:
        made.append(Rig(tmp_path, **given))
        return made[-1]

    yield make
    for one in made:
        one.case.doCleanups()


# ---- 1 and 3 through the started app -----------------------------------------------------------------------------------------

class Started:
    """The app as `app_main.run` starts it; `serve` is the test: the pages are asked, no port is served."""

    def __init__(self, server: Any, root: Path, portal: Any) -> None:
        self.server, self.parts = server, server._parts  # noqa: SLF001
        self.controller = server._source_controller  # noqa: SLF001
        self.updates = self.parts.update_service.layer
        self.data = self.parts.data_root or self.parts.store.root.parent
        self.model = Reader()
        self.updates.adapter = lambda: self.model
        server.app.state.bound_port = 8000
        self.client = TestClient(server.app, base_url="http://127.0.0.1:8000", follow_redirects=False,
                                 client=("127.0.0.1", 50123))
        self.client.portal = portal  # made before the app: its guard refuses the event loop's own socket pair
        self.sign_in(root)

    def sign_in(self, root: Path) -> None:
        import json

        token = json.loads((root / str(self.parts.config_service.engine_setting("app_main", "first_admin_token_file")))
                           .read_text(encoding="utf-8"))["token"]
        self.client.get("/first-run", headers=_POST)
        sent = self.client.post("/first-run", headers=_POST, data={
            "setup_code": token, "username": "admin", "password": _PASSWORD, "confirm": _PASSWORD,
            "csrf_token": self.client.cookies["csrf"]})
        assert sent.status_code == 303, sent.text
        self.client.get("/login", headers=_POST)
        sent = self.client.post("/login", headers=_POST, data={"username": "admin", "password": _PASSWORD,
                                                               "csrf_token": self.client.cookies["csrf"]})
        assert sent.status_code == 303, sent.text

    def choose(self, folder: Path, names: list[str]) -> None:
        self.controller._state.update(pdf_folder=str(folder), pdf_files=names)  # noqa: SLF001 - what the choice saves
        self.controller._write_state()  # noqa: SLF001

    def first_publish(self) -> None:
        addresses, web = getattr(self.updates, "web", lambda: ((), None))()
        with pytest.MonkeyPatch.context() as patched:
            patched.setattr(build_layer, "package_snapshot", bp.opening)
            made = build_layer.build_layer(self.updates.sources(), svc=self.parts.config_service,
                                           config=self.parts.config_service.load(), data_root=self.data,
                                           adapter=self.model, token=CancelToken(), files=self.updates.files(),
                                           web=web, addresses=addresses)
        review = self.server.app.state.build_review
        packages = [p for p in build_run.load_packages(self.data, self.parts.config_service) if p.payload_kind == "TABLE"]
        bp.answer_on_the_pages(review, SimpleNamespace(outcome=made.outcome, packages=packages))
        assert review.finish("admin") == "saved", review.overview()
        assert review.publish("admin") == "saved"

    def press(self, path: str = "/admin/update/run", **data: str) -> str:
        """The button on the update page, then the page once the run has ended."""
        with pytest.MonkeyPatch.context() as patched:
            patched.setattr(build_layer, "package_snapshot", bp.opening)
            sent = self.client.post(path, headers=_POST, data={"csrf_token": self.client.cookies["csrf"], **data})
            assert sent.status_code == 303, sent.text
            began = time.monotonic()
            while self.parts.update_service.supervisor._run_lock.locked():  # noqa: SLF001
                assert time.monotonic() - began < 900, "the update did not end"
                time.sleep(0.2)
        said = self.client.get("/admin/update", headers=_POST)
        assert said.status_code == 200, said.text
        return said.text

    def result(self) -> str:
        return str(self.updates.status().get("status"))

    def publication(self) -> str:
        """Which Publish of the layer is in use (the PDF list makes versions of the store of its own)."""
        return str(layer_publish.served_record(self.parts.store)["revision"])


def run_app(tmp_path: Path, sources: dict[str, Any], body) -> None:
    root = tmp_path / "app"
    svc = ConfigService.for_settings_file(tmp_path / "settings.yaml")
    if sources:
        svc.save({"sources": sources})
    ran: list[bool] = []

    def factory(parts):
        server = app_main.WebServer(parts)

        def serve() -> None:
            try:
                body(Started(server, root, portal))
            finally:
                ran.append(True)

        server.serve = serve
        return server

    with start_blocking_portal() as portal:
        code = app_main.run(factory, config_service=svc, data_dir=root, vault=InMemoryVault(),
                            pack_loader=lambda _cfg: ({}, None), watchdog=False)
    assert code == 0 and ran, code


@pytest.mark.skipif(SQL_SERVER, reason="no database in it")
def test_a_layer_of_files_only_is_updated_from_the_page(tmp_path):
    folder = tmp_path / "files"
    folder.mkdir()
    rows = sales_rows()
    write_sales(folder, rows)
    write_stock(folder)
    write_text(folder, "notes.txt", "The depot opens at seven.")
    write_text(folder, "manual.docx", "A pallet is counted once a day.")
    write_text(folder, "visit.pdf", "Visits are counted at the front door.")
    names = ["sales.csv", "stock.xlsx", "notes.txt", "manual.docx", "visit.pdf"]
    total = sum(r[2] for r in rows)

    def body(app: Started) -> None:
        app.choose(folder, names)
        app.first_publish()
        assert held_sum(app.parts.store, "amount") == total
        generation, asked = app.publication(), app.model.seen

        page = app.press()  # nothing changed: no AI call, nothing published
        assert (app.result(), app.publication(), app.model.seen) == ("unchanged", generation, asked)
        assert all(name in page for name in names) and "no change" in page

        write_text(folder, "notes.txt", "The depot opens at eight.")  # text only
        page = app.press()
        assert app.result() == "published" and app.publication() != generation, app.updates.status()
        reads = {r["name"]: r["result"] for r in app.updates.status()["source_reads"]}
        assert reads == {**{n: "same" for n in names}, "notes.txt": "new"}
        assert "new content" in page

        more = [*rows, *[(i, "2025-07-21", 100) for i in range(121, 131)]]
        write_sales(folder, more)
        app.press()
        assert app.result() == "published" and held_sum(app.parts.store, "amount") == total + 1000, app.updates.status()

        generation = app.publication()
        write_sales(folder, more[40:])  # rows gone: the same question, for the comparison that is shown
        page = app.press()
        assert (app.result(), app.publication()) == ("question", generation) and "deleted on purpose" in page.lower()
        write_sales(folder, more[50:])  # more gone than shown: the answer does not count, asked again
        app.press("/admin/update/missing", choice="deleted")
        assert (app.result(), app.publication()) == ("question", generation), app.updates.status()
        app.press("/admin/update/missing", choice="deleted")
        assert app.result() == "published", app.updates.status()
        left = sum(r[2] for r in more[50:])
        assert held_sum(app.parts.store, "amount") == left

        generation = app.publication()
        stock = folder / "stock.xlsx"
        good = stock.read_bytes()
        import msvcrt  # the app runs on Windows: a file another program holds

        for what in ("missing", "locked", "damaged"):
            held = None
            if what == "missing":
                stock.unlink()
            elif what == "locked":
                held = stock.open("r+b")
                msvcrt.locking(held.fileno(), msvcrt.LK_NBLCK, len(good))
            else:
                stock.write_bytes(b"PK\x03\x04 broken")
            try:
                page = app.press()
            finally:
                if held is not None:
                    held.seek(0)
                    msvcrt.locking(held.fileno(), msvcrt.LK_UNLCK, len(good))
                    held.close()
                stock.write_bytes(good)
            status = app.updates.status()
            assert (status["status"], status["error"]["key"]) == ("failed", "UI-UPDATE-FILE-FAILED"), (what, status)
            assert "This file could not be read: stock.xlsx" in page, what
            assert app.publication() == generation and held_sum(app.parts.store, "amount") == left, what

    run_app(tmp_path, {}, body)


def test_a_database_and_a_file_each_update_by_itself(rigs, tmp_path):
    folder = tmp_path / "files"
    folder.mkdir()
    rows = sales_rows()
    rig = rigs(database=True, files=[write_sales(folder, rows)])
    rig.first_publish()
    talk, amount = held_sum(rig.store, "talk_sec"), held_sum(rig.store, "amount")
    assert amount == sum(r[2] for r in rows)
    generation, asked = rig.generation(), rig.model.seen
    assert rig.update().result == "unchanged" and (rig.generation(), rig.model.seen) == (generation, asked)

    schema = "dbo." if SQL_SERVER else ""
    rig.world.run(f"INSERT INTO {schema}calls VALUES (9001,'2025-06-15',1,1000)")
    made = rig.update()
    assert made.result == "published", made
    assert (held_sum(rig.store, "talk_sec"), held_sum(rig.store, "amount")) == (talk + 1000, amount)
    assert rig.reads() == {"shop": "new", "sales.csv": "same"}

    write_sales(folder, [*rows, (121, "2025-07-21", 500)])
    made = rig.update()
    assert made.result == "published", made
    assert (held_sum(rig.store, "talk_sec"), held_sum(rig.store, "amount")) == (talk + 1000, amount + 500)
    assert rig.reads() == {"shop": "same", "sales.csv": "new"}


@pytest.mark.skipif(SQL_SERVER, reason="a database file through the started app")
def test_a_database_a_file_and_a_web_page_are_updated_from_the_page(tmp_path, site):
    PAGES["/rules"] = page_of(OLD)
    folder = tmp_path / "files"
    folder.mkdir()
    rows = sales_rows()
    write_sales(folder, rows)
    database = tmp_path / "shop.sqlite"
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("CREATE TABLE calls (call_id INTEGER PRIMARY KEY, call_date DATE, talk_sec INTEGER)")
        db.executemany("INSERT INTO calls VALUES (?,?,?)",
                       ((i, (dt.date(2025, 1, 1) + dt.timedelta(i)).isoformat(), 90 + i % 30) for i in range(1, 301)))
    entry = {"id": "shop", "name": "Front desk", "dialect": "sqlite", "server": "local", "database": str(database)}

    def body(app: Started) -> None:
        core_options.write(core_options.options_file(app.parts.config_service.user_config_path),
                           {"web_read.enabled": True, "web_read.host_pause_seconds": 0})
        assert app.controller.add_web_address(site) == ""
        app.choose(folder, ["sales.csv"])
        app.first_publish()
        talk, amount = held_sum(app.parts.store, "talk_sec"), held_sum(app.parts.store, "amount")
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("INSERT INTO calls VALUES (9001,'2025-11-15',1000)")
        page = app.press()
        assert app.result() == "published", app.updates.status()
        assert (held_sum(app.parts.store, "talk_sec"), held_sum(app.parts.store, "amount")) == (talk + 1000, amount)
        assert "Front desk" in page and "sales.csv" in page and "new content" in page and "no change" in page
        assert site in page
        PAGES["/rules"] = page_of(NEW)
        app.press()
        assert app.result() == "published" and NEW in passages(app.parts.store), app.updates.status()
        PAGES["down"] = "yes"
        page = app.press()
        assert "Could not be read this time" in page and NEW in passages(app.parts.store)
        del PAGES["down"]
        write_sales(folder, [*rows, (121, "2025-07-21", 500)])
        app.press()
        assert app.result() == "published", app.updates.status()
        assert (held_sum(app.parts.store, "talk_sec"), held_sum(app.parts.store, "amount")) == (talk + 1000, amount + 500)

    run_app(tmp_path, {"sql_connections": [entry]}, body)


def test_an_excel_file_connected_as_a_source_names_the_file_it_can_not_read(tmp_path):
    from autorag.engine import app_sources
    from autorag.engine.excel_source import publish_workbook

    if SQL_SERVER:
        pytest.skip("no database server in it")
    rig = Rig(tmp_path)
    try:
        original = write_sales(tmp_path, sales_rows())
        proposal = app_sources.propose_workbook(original, rig.svc)
        table = proposal["tables"][0]
        choices = {table["name"]: {"header_row": 1, "columns": [
            {**column, "type": kind} for column, kind in zip(table["columns"], ("number", "date", "number"))]}}
        managed = app_sources.managed_excel_root(rig.svc, rig.data)
        managed.mkdir(parents=True)
        database = managed / ("a" * 64 + ".sqlite")  # the names the app gives its own workbook copies
        publish_workbook(original, database, proposal, choices, original_path=original)
        entry = {"id": "book", "dialect": "sqlite", "server": "local", "database": str(database)}
        rig.world = SimpleNamespace(sources=lambda: [app_sources.knowledge_source(
            rig.svc.load(), rig.svc, audit=rig.audit, egress=rig.egress, entry=entry, data_root=rig.data)])
        rig.first_publish()
        total = held_sum(rig.store, "amount")

        write_sales(tmp_path, [*sales_rows(), (121, "2025-07-21", 500)])
        made = rig.update()
        assert made.result == "published" and held_sum(rig.store, "amount") == total + 500, made
        generation, good = rig.generation(), original.read_bytes()
        for broken in (None, b"\xff\xfe\x00 not a table"):
            original.unlink() if broken is None else original.write_bytes(broken)
            made = rig.update()
            assert (made.result, made.key) == ("failed", "UI-UPDATE-FILE-FAILED"), (broken, made)
            assert made.values["file"] == "sales.csv" and rig.generation() == generation
            assert held_sum(rig.store, "amount") == total + 500 and rig.reads() == {"sales.csv": "failed"}
            original.write_bytes(good)
    finally:
        rig.case.doCleanups()


# ---- 2. web pages ------------------------------------------------------------------------------------------------------------

PAGES: dict[str, str] = {}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGES.get(self.path, "").encode("utf-8")
        status = 500 if PAGES.get("down") else 200 if body else 404
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def site():
    PAGES.clear()
    PAGES["/robots.txt"] = "User-agent: *\nAllow: /\n"
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}/rules"
    httpd.shutdown()
    httpd.server_close()


OLD, NEW = "The amber warranty lasts twelve months.", "The amber warranty lasts thirty months."


def page_of(sentence: str) -> str:
    return f"<html><head><title>Rules</title></head><body><h1>Rules</h1><p>{sentence}</p></body></html>"


def passages(store: KnowledgeStore) -> str:
    """The text of the web passages of the published layer."""
    path = store.gen_dir(store.active_generation()) / layer_publish.WEB_PASSAGES
    assert path.is_file(), "the published layer has no web text"
    found = []
    with closing(sqlite3.connect(path)) as db:
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            with contextlib.suppress(sqlite3.DatabaseError):
                found += [str(value) for row in db.execute(f'SELECT * FROM "{table}"') for value in row]
    return " ".join(found)


def test_web_pages_stay_and_are_updated(rigs, site):
    PAGES["/rules"] = page_of(OLD)
    rig = rigs(database=True)
    rig.settings(**{"web_read.enabled": True, "web_read.host_pause_seconds": 0})
    rig.addresses = [site]
    rig.first_publish()
    talk = held_sum(rig.store, "talk_sec")
    assert OLD in passages(rig.store)
    generation, asked = rig.generation(), rig.model.seen

    made = rig.update()
    assert made.result == "unchanged" and (rig.generation(), rig.model.seen) == (generation, asked), made
    assert rig.reads()[site] == "same"

    PAGES["/rules"] = page_of(NEW)
    made = rig.update()
    assert made.result == "published", made
    assert NEW in passages(rig.store) and OLD not in passages(rig.store) and held_sum(rig.store, "talk_sec") == talk
    assert rig.reads() == {"shop": "same", site: "new"}
    read_at = next(r["read_at"] for r in rw.read_state(rig.data)["source_reads"] if r["kind"] == "web")

    PAGES["down"] = "yes"  # not reachable: the last read text stays, with its date, and it is said
    rig.world.run(f"INSERT INTO {'dbo.' if SQL_SERVER else ''}calls VALUES (9001,'2025-06-15',1,1000)")
    made = rig.update()
    assert made.result == "published", made
    assert NEW in passages(rig.store) and held_sum(rig.store, "talk_sec") == talk + 1000
    web = next(r for r in rw.read_state(rig.data)["source_reads"] if r["kind"] == "web")
    assert (web["result"], web["read_at"]) == ("failed", read_at), web
    del PAGES["down"]

    rig.settings(**{"web_read.enabled": False})  # off: no connection at all, the text stays
    PAGES["/rules"] = page_of(OLD)
    tried: list = []
    generation = rig.generation()
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(web_package_adapter.WebReader, "read", lambda *a, **k: tried.append(a))
        made = rig.update()
    assert made.result == "unchanged" and not tried and rig.generation() == generation, made
    assert rig.reads()[site] == "off" and NEW in passages(rig.store)
    rig.world.run(f"INSERT INTO {'dbo.' if SQL_SERVER else ''}calls VALUES (9002,'2025-06-16',1,1000)")
    made = rig.update()
    assert made.result == "published" and NEW in passages(rig.store), made

    rig.settings(**{"web_read.enabled": True})
    rig.addresses = []  # taken off the list: said, never dropped in silence
    generation = rig.generation()
    made = rig.update()
    assert (made.result, made.key) == ("failed", "UI-UPDATE-WEB-REMOVED") and rig.generation() == generation, made


def test_an_address_added_after_the_build_waits_for_the_next_build(rigs, site):
    PAGES["/rules"] = page_of(OLD)
    rig = rigs(database=True)
    rig.settings(**{"web_read.enabled": True, "web_read.host_pause_seconds": 0})
    rig.first_publish()
    who = layer_publish.served_record(rig.store)["source_id"]
    rig.addresses = [site]
    assert rig.update().result == "unchanged"
    assert layer_publish.served_record(rig.store)["source_id"] == who and site not in rig.reads()


def table_of(rows: list[tuple[int, str, int]]) -> str:
    """The page of `page_of` with a table of sales below its sentence."""
    lines = "".join(f"<tr><td>{a}</td><td>{b}</td><td>{c}</td></tr>" for a, b, c in rows)
    return page_of(OLD).replace("</body>", "<table><caption>sales</caption><tr><th>sale_no</th><th>sale_date</th>"
                                           f"<th>amount</th></tr>{lines}</table></body>")


@pytest.mark.skipif(SQL_SERVER, reason="no database in it")
def test_a_layer_of_web_pages_only_is_updated(rigs, site):
    rows = sales_rows(40)
    PAGES["/rules"] = table_of(rows)
    rig = rigs()
    rig.settings(**{"web_read.enabled": True, "web_read.host_pause_seconds": 0})
    rig.addresses = [site]
    rig.first_publish()
    total = sum(r[2] for r in rows)
    assert held_sum(rig.store, "amount") == total
    PAGES["/rules"] = table_of([*rows, (41, "2025-07-21", 700)])
    made = rig.update()
    assert made.result == "published" and held_sum(rig.store, "amount") == total + 700, made
    PAGES["down"] = "yes"
    generation = rig.generation()
    made = rig.update()
    assert made.result == "unchanged" and rig.generation() == generation, made
    assert rig.reads() == {site: "failed"} and held_sum(rig.store, "amount") == total + 700


# ---- 5. the schedule ------------------------------------------------------------------------------------------------------------

@pytest.mark.skipif(SQL_SERVER, reason="no database in it")
def test_the_planned_run_starts_the_same_update_as_the_button(rigs, tmp_path):
    folder = tmp_path / "files"
    folder.mkdir()
    rows = sales_rows()
    rig = rigs(files=[write_sales(folder, rows)])
    rig.first_publish()
    service = create_update_service(store=rig.store, source=None, pack=None, config_service=rig.svc, audit=rig.audit)
    rig.case.addCleanup(service.stop)
    service.layer = rig.updates
    noon = dt.datetime(2027, 3, 2, 12, 0).astimezone()
    now = [noon]
    service.supervisor._clock = lambda: now[0]  # noqa: SLF001 - a fixed clock
    write_sales(folder, [*rows, (121, "2025-07-21", 500)])
    due = noon + dt.timedelta(hours=1)
    assert service.supervisor.run_daily_if_due(now[0], due) is False
    now[0] = due
    assert service.supervisor.run_daily_if_due(now[0], due) is True, rw.read_state(rig.data)
    assert service.scheduler.list_runs()[0].trigger == "daily"
    assert held_sum(rig.store, "amount") == sum(r[2] for r in rows) + 500
