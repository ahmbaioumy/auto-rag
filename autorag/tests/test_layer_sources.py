"""run-layer L7: Excel sheets and PDF files in the knowledge layer.

RED FIRST (on the merge of app-layer-join and app-pdf-join): an entry says nothing about the file and sheet it was read from, a
title above the header is lost, and a PDF file has no entry at all, on the page or anywhere in the layer.

Made-up files; a real workbook import, real build, real rights, real PDF reading (in this process, not in its container).
"""

from __future__ import annotations

import datetime as dt
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

from openpyxl import Workbook

from autorag import app_main
from autorag.engine import catalogue as cg
from autorag.engine import excel_source as xs
from autorag.engine import generated_measures as gm
from autorag.engine import answer_model as am
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_layer as kl
from autorag.engine import pdf_library as pl
from autorag.engine.app_sources import propose_workbook
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm
from autorag.tests.fixtures.g6 import builders
from autorag.ui import understood_pages as up
from autorag.ui import understood_view
from autorag.ui.sources_pages import SourcesController

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

_TITLE = "Orchard harvest log"


def _workbook(path: Path) -> Path:
    book = Workbook()
    sheet = book.active
    sheet.title = "Harvests"
    sheet.append([_TITLE])
    sheet.append([])
    sheet.append(["harvest_no", "plot_no", "picked_on", "kilos"])
    for n in range(1, 61):
        sheet.append([n, n % 6 + 1, dt.date(2026, n % 3 + 1, n % 27 + 1), n * 7 % 90 + 0.5])
    plots = book.create_sheet("Plots")
    plots.append(["plot_no", "soil"])
    for n in range(1, 7):
        plots.append([n, ("clay", "sand", "loam")[n % 3]])
    book.save(path)
    return path


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        self.world = trm._World(self)  # noqa: SLF001
        self.svc, root = self.world.svc, self.world.root
        source = _workbook(root / "orchard.xlsx")
        proposal = propose_workbook(source, self.svc)
        choices = {t["name"]: {"name": t["name"], "header_row": t["header_row"], "columns": t["columns"]}
                   for t in proposal["tables"]}
        self.world.db = root / "orchard.sqlite"
        xs.publish_workbook(source, self.world.db, proposal, choices, original_path=source)
        self.world.source = kb.KnowledgeSource(trm.SRC, self.world.connect,
                                               workbook=lambda: xs.managed_workbook_status(self.world.db))
        self.world.hidden = ()
        self.auth = tr._auth(self)  # noqa: SLF001
        self.world.build()
        self.admin = app_main.AdminKnowledge(self.world.store, trm.SRC, self.svc)

    def catalogue(self) -> Any:
        return self.world.engine(self.auth)._catalogue_for(self.world.store.active_generation())  # noqa: SLF001

    def say(self, key: str, **values: Any) -> str:
        return str(self.svc.get_message(key, **values))

    def page(self) -> str:
        return understood_view.page(up.collect(self.admin, "admin"), self.say, "token")

    def allowed(self, user: str) -> Any:
        gate = tr._gate(self.auth)  # noqa: SLF001
        return lambda table, column: gate.check(user, ("/".join((trm.SRC, *table.split("."), column)).rstrip("/"),)).allowed


class ExcelSheetsTest(_Case):
    def test_table_sizes_for_open_table_questions_come_from_discovered_structure(self) -> None:
        columns = self.admin.columns("admin")
        structure = kb.read_structure(self.world.store, self.world.store.active_generation(), trm.SRC)
        self.assertIsNotNone(structure)
        expected = {am.physical_name(structure.dialect, table.schema_name, table.name): table.row_count
                    for table in structure.tables}
        self.assertEqual(dict(columns["table_sizes"]), expected)

    def test_a_sheet_is_a_table_with_its_file_sheet_title_and_reading_time(self) -> None:
        build = self.world.model()
        tables = {e.table.split(".")[-1]: e for e in build.entries if e.kind == gm.TABLE}
        harvests = tables["Harvests"]
        read_at = xs.managed_workbook_status(self.world.db)["read_at"]
        self.assertEqual(harvests.source, ("orchard.xlsx", "Harvests", read_at))
        self.assertEqual((harvests.meaning, harvests.meaning_from), (_TITLE, kl.FROM_FILE))
        self.assertNotEqual(tables["Plots"].meaning_from, kl.FROM_FILE)  # no title written: none made up
        kilos = next(e for e in build.entries if e.column == "kilos" and e.kind == gm.COLUMN)
        self.assertIn(kilos.role, (gm.R_AMOUNT, gm.R_QUANTITY))
        self.assertEqual(kilos.source[1], "Harvests")
        self.assertTrue([e for e in build.entries if e.role == gm.R_DATE and e.column == "picked_on"])
        link = next(e for e in build.layer if e.kind == gm.LINK)  # inside the file, measured, never declared
        self.assertEqual((link.column, link.origin), ("plot_no", kl.CODE))

    def test_a_sheet_the_user_may_not_see_is_nowhere(self) -> None:
        paths = [path for path, _ in self.admin.resources()]
        self.auth.grant_resource("analyst", [p for p in paths if p.endswith("/Plots")])
        seen = cg.layer(self.catalogue(), self.allowed("ann"))
        self.assertTrue([e for e in seen if e["table"].endswith("Plots")])
        self.assertNotIn("Harvests", str(seen))
        self.assertNotIn(_TITLE, str(seen))
        self.assertEqual(cg.layer(self.catalogue(), self.allowed("bob")), [])

    def test_the_page_shows_the_sheet_with_its_source(self) -> None:
        page = self.page()
        self.assertIn("From the file orchard.xlsx, sheet Harvests, read on ", page)
        self.assertIn(_TITLE, page)


class ReplacedDatabaseTest(unittest.TestCase):
    def test_a_workbook_in_place_of_a_database_is_understood(self) -> None:
        """Through the sources controller, as the admin clicks: the database's table ticks do not stay with the workbook."""
        world = trm._World(self)  # noqa: SLF001
        (world.root / "settings.yaml").write_text("{}\n", encoding="utf-8")
        world.svc = ConfigService(user_config_path=world.root / "settings.yaml")
        egress = EgressGuard.from_config(world.svc.load(), config_service=world.svc, audit_db_path=world.root / "e.sqlite",
                                         last_block_path=world.root / "block.json")
        sources = SourcesController(world.svc, store=world.store, audit=world.audit, egress=egress,
                                    on_published=lambda *_: None,  # a replacement is taken over only by a running app
                                    data_root=world.root / "appdata")

        def tick_all_and_build() -> list[str]:
            ident = sources.active_id()
            names = [str(row["name"]) for row in sources.list_tables(ident)]
            sources.save_visible_choice(ident, names, names)  # the "tables" form of the sources page
            sources.confirm_local_storage("admin")
            sources.start_build("admin")
            deadline = time.monotonic() + 300
            while sources.state().get("state") == "running" and time.monotonic() < deadline:
                time.sleep(0.2)
            found = up.collect(app_main.AdminKnowledge(world.store, ident, world.svc), "admin")
            return sorted(e.table.split(".")[-1] for e in found["tables"])

        sources.test_and_save({"id": "", "name": "shop", "dialect": "sqlite", "database": str(world.db)})
        self.assertEqual(tick_all_and_build(), ["customers", "orders", "payments", "stock"])
        proposal = sources.preview_excel_path("admin", str(_workbook(world.root / "orchard.xlsx")))
        data = {"pending_id": proposal["pending_id"], "replace_source": "1"}
        for number, table in enumerate(proposal["tables"]):
            data.update({f"include_{number}": "1", f"table_name_{number}": table["name"]})
        sources.confirm_excel("admin", data)
        self.assertEqual(tick_all_and_build(), ["Harvests", "Plots"])


class ChatDocumentRightsTest(_Case):
    """The chat: a document question reaches the PDF text with the right, and nothing of a file without it."""

    def test_with_the_right_the_passage_without_it_nothing(self) -> None:
        root = self.world.root / "papers"
        pdf = builders.make_text_pdf(root / "ladders.pdf", pages=["Every wooden ladder is inspected each spring."])
        index = root / "index" / "documents.sqlite3"
        pl.build_pdf_index([pdf], index_path=index, config=self.svc.load(), svc=self.svc, folder="pub")
        resource = pl.pdf_resource(str(root))
        self.auth.grant_resource("analyst", [resource])
        answers = app_main.Answers(self.world.engine(self.auth), None, tr._gate(self.auth), config_service=self.svc,  # noqa: SLF001
                                   documents_index_path=index,
                                   pdf_selection=lambda: pl.PdfSelection(resource, "PDF files", frozenset({pdf.resolve()})))
        question = "When is every wooden ladder inspected?"
        with_right = answers.ask("ann", "one", question)
        self.assertIn("inspected each spring", with_right.text or "", with_right.message_id)
        without = answers.ask("bob", "two", question)
        shown = f"{without.text} {without.message} {getattr(without, 'note_texts', ())} {getattr(without, 'choices', ())}"
        self.assertNotIn("spring", shown)
        self.assertNotIn("ladders.pdf", shown)


class PdfDocumentsTest(_Case):
    def read(self) -> list[dict[str, Any]]:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = self.folder = Path(folder.name)
        files = [
            builders.make_text_pdf(root / "ladders.pdf", pages=["Every ladder costs 99 euro.", "Second page."],
                                   title="Ladder safety rules", headings=("Before climbing", "Storage")),
            builders.make_text_pdf(root / "frost.pdf", pages=["Cover the young trees.", "Water them."]),
            builders.make_pdf_streams(root / "scan.pdf", streams=["BT /F1 12 Tf 72 720 Td (Readable) Tj ET",
                                                                  "0 0 10 10 re f"]),
            builders.make_pdf_streams(root / "photo.pdf", streams=["0 0 10 10 re f"]),
        ]
        result = pl.build_pdf_index([*files, root / "gone.pdf"], index_path=root / "index" / "documents.sqlite3",
                                    config=self.svc.load(), svc=self.svc, folder="pub")
        with self.world.store.coordination_lock():
            self.assertTrue(pl.publish_documents(self.world.store, self.svc, str(root),
                                                 [*(f.name for f in files), "gone.pdf", "new.pdf"], result["documents"]))
        return result["documents"]

    def documents(self) -> dict[str, Any]:
        return {e.name: e for e in self.world.model().layer if e.kind == gm.DOCUMENT}

    def test_each_file_is_a_document_entry_with_what_is_really_in_it(self) -> None:
        self.read()
        found = self.documents()
        ladders = found["ladders.pdf"]
        self.assertEqual((ladders.meaning, ladders.meaning_from),
                         ("Ladder safety rules | Before climbing | Storage", kl.FROM_FILE))
        self.assertEqual((ladders.pages, ladders.doc_state, ladders.table), (2, kl.USED, pl.pdf_resource(str(self.folder))))
        self.assertEqual(len(ladders.fingerprint), 64)
        self.assertTrue(ladders.source[2])
        self.assertEqual(found["frost.pdf"].meaning, "PDF file with 2 pages")
        self.assertEqual((found["scan.pdf"].doc_state, found["scan.pdf"].unread), (kl.USED, (2,)))
        self.assertEqual((found["photo.pdf"].doc_state, found["photo.pdf"].unread), (kl.UNREADABLE, (1,)))
        self.assertEqual(found["gone.pdf"].doc_state, kl.NOT_READ)
        self.assertEqual(found["new.pdf"].doc_state, kl.NOT_READ)
        layer = self.world.model()
        said = " ".join(f"{e.name} {e.meaning} {e.names}" for e in (*layer.entries, *layer.layer))
        self.assertNotIn("euro", said)  # nothing from the running text: no sum, no name
        self.assertNotIn("young trees", said)
        self.assertEqual({e.kind for e in layer.layer if e.table.startswith("pdf-files/")}, {gm.DOCUMENT})

    def test_the_list_survives_a_later_publish_and_is_not_written_twice(self) -> None:
        documents = self.read()
        before = self.world.store.active_generation()
        names = list(self.documents())
        with self.world.store.coordination_lock():
            self.assertFalse(pl.publish_documents(self.world.store, self.svc, str(self.folder), names, documents))
        self.assertEqual(self.world.store.active_generation(), before)
        self.world.build()
        self.assertEqual(set(self.documents()), set(names))

    def test_a_file_the_user_may_not_see_is_not_handed_out(self) -> None:
        self.read()
        self.auth.grant_resource("analyst", [pl.pdf_resource(str(self.folder))])
        gate = tr._gate(self.auth)  # noqa: SLF001
        may = lambda user: lambda resource: gate.check(user, (resource,)).allowed  # noqa: E731
        catalogue, nothing = self.catalogue(), lambda table, column: False
        self.assertEqual(len(cg.layer(catalogue, nothing, may("ann"))), 6)
        self.assertEqual(cg.layer(catalogue, nothing, may("bob")), [])
        self.assertEqual(cg.layer(catalogue, nothing), [])
        self.assertNotIn(".pdf", str(cg.listing(catalogue, self.allowed("bob"))))

    def test_the_page_lists_the_pdf_files_apart_from_the_tables(self) -> None:
        self.read()
        data = up.collect(self.admin, "admin")
        self.assertEqual(len(data["tables"]), 2)
        page = understood_view.page(data, self.say, "token")
        self.assertIn("<h2>PDF files</h2>", page)
        for text in ("Ladder safety rules", "PDF file with 2 pages", "Pages that could not be read: 2.", "Not yet read.",
                     "No readable text: not used.", "Right needed: PDF files: "):
            self.assertIn(text, page)


if __name__ == "__main__":
    unittest.main()
