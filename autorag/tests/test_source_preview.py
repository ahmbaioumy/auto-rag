from __future__ import annotations

import sqlite3
import io
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from autorag.engine.config import ConfigService
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.engine.source_preview import preview_file, preview_sql_tables, read_sql_table
from autorag.ui.sources_view import build_page


PREVIEW_LIMITS = {"preview_max_bytes": 25000000, "preview_max_unpacked_bytes": 100000000, "preview_max_rows": 1000000,
                  "preview_max_columns": 2000, "preview_max_pages": 10000, "preview_rows": 10,
                  "preview_text_lines": 8, "preview_pdf_margin_share": 0.05}


def say(key, **values):
    return key


def controller_for(source):
    service = ConfigService()

    class Controller:
        svc = service
        audit = None

        def _connections(self):
            return [{"id": "invented", "dialect": "sqlite", "database": str(source)}]

        def _connector(self, entry, password=None, allowed_tables=None):
            return ReadOnlySqlConnector.for_sqlite(source, allowed_tables=allowed_tables or (), config_service=service)

    return Controller()


class TestPrivacyPolicy:
    def name_match(self, name):
        return name.casefold() == "email"

    def value_class(self, value):
        return False

    def mask_text(self, value):
        return value


class SourcePreviewTests(unittest.TestCase):
    def test_sources_page_has_one_preview_link_when_a_source_exists(self):
        html = build_page([{"id": "db", "name": "Database"}], [], (), {}, lambda key, **values: key)
        self.assertEqual(html.count("/admin/sources/preview"), 1)

    def test_text_preview_accepts_in_memory_source_bytes(self):
        result = preview_file(b"First line\nSecond line\n", kind="text", source_name="notes.txt",
                              privacy_policy=TestPrivacyPolicy(), limits=PREVIEW_LIMITS)
        self.assertEqual(result["first_lines"], ["First line", "Second line"])
        self.assertFalse(result["unreadable"])

    def test_text_preview_reports_encoding_delimiter_and_first_lines_without_writing(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "notes.txt"
            source.write_text("Heading\nA private-looking line\n", encoding="utf-8")
            before = set(Path(folder).iterdir())
            result = preview_file(source, kind="text", privacy_policy=TestPrivacyPolicy(), limits=PREVIEW_LIMITS)
            self.assertEqual(result["encoding"], "utf-8")
            self.assertIn("Heading", result["first_lines"])
            self.assertEqual(set(Path(folder).iterdir()), before)

    def test_csv_private_columns_are_covered_and_values_do_not_escape(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "people.csv"
            source.write_text("name,email,amount\nAda,ada@example.invalid,12\n", encoding="utf-8")
            result = preview_file(source, kind="csv", privacy_policy=TestPrivacyPolicy(), limits=PREVIEW_LIMITS)
            self.assertIsNone(result["tables"][0]["rows"][0][1])
            self.assertTrue(result["tables"][0]["columns"][1]["covered"])
            self.assertNotIn("ada@example.invalid", str(result))
            from autorag.ui.preview_pages import render_file
            html = render_file(result, say, 16)
            self.assertNotIn("ada@example.invalid", html)
            self.assertEqual(result["delimiter"], ",")

    def test_workbook_includes_hidden_sheet_inventory_without_writing_upload_bytes(self):
        try:
            from openpyxl import Workbook
        except ImportError:
            self.skipTest("openpyxl is a GitHub dependency")
        with tempfile.TemporaryDirectory() as folder:
            before = set(Path(folder).iterdir())
            book = Workbook()
            book.active.title = "Visible"
            hidden = book.create_sheet("Hidden")
            hidden.sheet_state = "hidden"
            hidden.append(["Account", "Count"])
            hidden.append(["x", 2])
            buffer = io.BytesIO()
            book.save(buffer)
            result = preview_file(buffer.getvalue(), kind="excel", source_name="book.xlsx",
                                  privacy_policy=TestPrivacyPolicy(), limits=PREVIEW_LIMITS)
            self.assertTrue(any(row["name"] == "Hidden" and row["hidden"] for row in result["sheets"]))
            self.assertEqual(set(Path(folder).iterdir()), before)

    def test_pdf_preview_reports_pages_tables_and_scanned_page_state(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "invented.pdf"
            source.write_bytes(b"fixture bytes")
            page = SimpleNamespace(number=1, state="no_text", texts=(), table_names=())
            read = SimpleNamespace(pages=(page,), unread_pages=(1,), tables=(), notes=())
            with patch("autorag.engine.pdf_source.read_pdf", return_value=read):
                result = preview_file(source, kind="pdf", privacy_policy=TestPrivacyPolicy(), limits=PREVIEW_LIMITS)
            self.assertEqual(result["page_count"], 1)
            self.assertEqual(result["unread_pages"], [1])

    def test_web_preview_calls_only_the_supplied_approved_reader(self):
        page = SimpleNamespace(url="https://approved.invalid/", title="Guide", read_at=__import__("datetime").datetime.now(),
                               texts=(SimpleNamespace(text="First line"),), tables=(), state="read", reason="")
        reader = SimpleNamespace(read=lambda address: SimpleNamespace(pages=(page,), complete=True))
        result = preview_file("https://approved.invalid/", kind="web", privacy_policy=TestPrivacyPolicy(),
                              limits=PREVIEW_LIMITS, web_reader=reader)
        self.assertEqual(result["pages"][0]["title"], "Guide")
        self.assertEqual(result["pages"][0]["first_lines"], ["First line"])

    def test_damaged_file_is_reported_without_leaving_preview_artifact(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "broken.pdf"
            source.write_bytes(b"not a pdf")
            result = preview_file(source, kind="pdf", privacy_policy=TestPrivacyPolicy(), limits=PREVIEW_LIMITS)
            self.assertTrue(result["unreadable"])
            self.assertEqual(list(Path(folder).iterdir()), [source])

    def test_sql_preview_uses_real_read_only_discovery_and_masks_private_column(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "invented.sqlite"
            with closing(sqlite3.connect(source)) as writable, writable:
                writable.execute("CREATE TABLE orders (order_id INTEGER PRIMARY KEY, email TEXT, amount INTEGER)")
                writable.executemany("INSERT INTO orders VALUES (?, ?, ?)",
                                     [(i, "private{}@example.invalid".format(i), 41 + i) for i in range(1, 41)])
                writable.execute("CREATE TABLE empty_orders (order_id INTEGER PRIMARY KEY, amount INTEGER)")
            controller = controller_for(source)

            before = source.read_bytes()
            result = read_sql_table(controller, "invented", "main.orders", 10)
            self.assertEqual(source.read_bytes(), before)
            self.assertFalse(result["unreadable"])
            self.assertEqual(result["columns"][1]["name"], "email")
            self.assertEqual(result["columns"][0]["type"].casefold(), "integer")
            self.assertTrue(result["columns"][1]["covered"])
            self.assertEqual(result["row_count"], {"value": 40})
            self.assertEqual(result["rows"][0], [1, None, 42])
            self.assertNotIn("@example.invalid", str(result))
            from autorag.ui.preview_pages import render_table
            self.assertNotIn("@example.invalid", render_table(result, say, 16))
            empty = read_sql_table(controller, "invented", "main.empty_orders", 10)
            self.assertEqual(empty["row_count"], {"value": 0})
            self.assertEqual(empty["rows"], [])

    def test_a_number_that_points_at_a_place_is_open_in_a_table_of_persons(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "contacts.sqlite"
            with closing(sqlite3.connect(source)) as db, db:
                db.execute("CREATE TABLE contact (contact_id INTEGER PRIMARY KEY, email TEXT, note TEXT, street TEXT, "
                           "depot_id INTEGER, agent_id INTEGER)")
                db.executemany("INSERT INTO contact VALUES (?, ?, ?, ?, ?, ?)",
                               [(i, "a{}@example.invalid".format(i), "called about a parcel", "1 Low Road",
                                 i % 12 + 1, i % 12 + 1) for i in range(1, 25)])
            result = read_sql_table(controller_for(source), "invented", "main.contact", 10)
            covered = {column["name"]: column["covered"] for column in result["columns"]}
            self.assertEqual(covered, {"contact_id": False, "email": True, "note": True, "street": True,
                                       "depot_id": False, "agent_id": True}, result)

    def test_sql_table_pages_cover_two_hundred_names(self):
        rows = [{"name": "table_{:03d}".format(index), "columns": [{"name": "id", "type": "int"}],
                 "rows": [], "row_count": 0} for index in range(200)]
        result = preview_sql_tables(rows, page_size=25)
        self.assertEqual(result["total"], 200)
        self.assertEqual(len(result["tables"]), 25)
        self.assertEqual(result["page_count"], 8)

    def test_preview_html_escapes_file_text(self):
        from autorag.ui.preview_pages import render_file
        page = render_file({"kind": "text", "source": "a<b>.txt", "first_lines": ["<script>bad</script>"]}, say, 16)
        self.assertNotIn("<script>bad</script>", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("a<b>", page)
        self.assertIn("16px", page)

    def test_catalog_escapes_names_and_shows_choice_and_paging(self):
        from autorag.ui.preview_pages import render_catalog
        tables = {"tables": [{"name": "<orders>", "columns": 3}], "total": 201, "page": 1, "page_count": 9}
        page = render_catalog(say, "", 16, tables=tables, chosen=set(), connection="db", search="order",
                              folder_files=("notes.pdf",), chosen_files=("notes.pdf",))
        self.assertIn("&lt;orders&gt;", page)
        self.assertIn("UI-SOURCE-PREVIEW-NOT-OPENED", page)  # a chosen PDF nobody opened is not said to be used
        for part in ("UI-SOURCE-PREVIEW-USE", "UI-SOURCE-PREVIEW-LEAVE", "notes.pdf", "page=2", "page=0"):
            self.assertIn(part, page)

    def test_table_preview_escapes_values_and_says_an_unknown_count(self):
        from autorag.ui.preview_pages import render_table
        result = {"name": "Orders", "columns": [{"name": "Memo", "type": "text"}, {"name": "email", "type": "text",
                                                                                  "covered": True}],
                  "rows": [["<script>", None]], "row_count": {"about": True}}
        page = render_table(result, say, 16)
        self.assertIn("&lt;script&gt;", page)
        for part in ("UI-SOURCE-PREVIEW-ROWS-UNKNOWN", "UI-SOURCE-PREVIEW-HIDDEN", "UI-SOURCE-PREVIEW-COVERED"):
            self.assertIn(part, page)

    def test_password_and_damaged_files_are_told_apart(self):
        locked = preview_file(b"%PDF-1.7 /Encrypt nothing", kind="pdf", privacy_policy=TestPrivacyPolicy(),
                              limits=PREVIEW_LIMITS)
        self.assertEqual(locked["reason"], "file_password")
        broken = preview_file(b"not a workbook", kind="excel", privacy_policy=TestPrivacyPolicy(), limits=PREVIEW_LIMITS)
        self.assertTrue(broken["unreadable"])
        self.assertNotEqual(broken["reason"], "file_password")

    def test_table_without_a_key_still_shows_rows_and_covers_the_private_column(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "nokey.sqlite"
            with closing(sqlite3.connect(source)) as writable, writable:
                writable.execute("CREATE TABLE visits (place TEXT, email TEXT)")
                writable.executemany("INSERT INTO visits VALUES (?, ?)",
                                     [("north", "a{}@example.invalid".format(i)) for i in range(30)])
            result = read_sql_table(controller_for(source), "invented", "visits", 5)
            self.assertEqual(len(result["rows"]), 5, result)
            self.assertNotIn("@example.invalid", str(result))

    def test_a_private_value_late_in_a_column_covers_the_whole_column(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "notes.csv"
            source.write_text("note,qty\nsecret-word,1\nb@example.invalid,2\n", encoding="utf-8")

            class Policy(TestPrivacyPolicy):
                def value_class(self, value):
                    return "email" if "@" in str(value) else None

            result = preview_file(source, kind="csv", privacy_policy=Policy(), limits=PREVIEW_LIMITS)
            self.assertNotIn("secret-word", str(result))

    def test_a_column_discovery_keeps_no_value_of_is_said_as_covered_never_shown_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "calls.sqlite"
            with closing(sqlite3.connect(source)) as writable, writable:
                writable.execute("CREATE TABLE contact (contact_id INTEGER PRIMARY KEY, email TEXT, note TEXT)")
                writable.executemany("INSERT INTO contact VALUES (?, ?, ?)",
                                     [(i, "a{}@example.invalid".format(i), "called about a parcel") for i in range(1, 41)])
            result = read_sql_table(controller_for(source), "invented", "main.contact", 5)
            for index, column in enumerate(result["columns"]):
                if not column["covered"]:
                    self.assertTrue(all(row[index] is not None for row in result["rows"]), (column, result))

    def test_hidden_sheet_table_and_formula_without_value_are_said(self):
        from autorag.ui.preview_pages import render_file
        table = {"place": {"sheet": "Old", "region": "A1:B2"}, "columns": [], "rows": [], "row_count": 1}
        result = {"kind": "excel", "source": "a.xlsx", "sheets": [{"name": "Old", "hidden": True}], "tables": [table],
                  "notes": ["uncached_formula_has_no_value"]}
        page = render_file(result, lambda key, **values: "said " + key, 16)
        self.assertIn("UI-SOURCE-PREVIEW-NOTE-uncached_formula_has_no_value", page)
        self.assertEqual(page.count("UI-SOURCE-PREVIEW-SHEET-HIDDEN"), 2)

    def test_an_unreadable_file_is_not_said_to_be_used(self):
        from autorag.ui.preview_pages import render_file
        page = render_file({"source": "a.pdf", "unreadable": True, "reason": "damaged"},
                           lambda key, **values: "said " + key, 16, choice="<strong>said UI-SOURCE-PREVIEW-USED</strong>")
        self.assertIn("said UI-SOURCE-PREVIEW-USED-BROKEN", page)
        self.assertNotIn("said UI-SOURCE-PREVIEW-USED<", page)

    def test_a_pdf_page_with_a_private_column_shows_no_loose_words(self):
        from autorag.engine.source_preview import _cover_page_lines
        result = {"tables": [{"place": {"page": 1}, "columns": [{"covered": True}]},
                             {"place": {"page": 2}, "columns": [{"covered": False}]}],
                  "pages": [{"number": 1, "first_lines": ["spilled tail"]}, {"number": 2, "first_lines": ["plain"]}]}
        _cover_page_lines(result)
        self.assertEqual(result["pages"][0]["first_lines"], [])
        self.assertTrue(result["pages"][0]["lines_covered"])
        self.assertEqual(result["pages"][1]["first_lines"], ["plain"])

    def test_display_choices_are_not_persisted_in_preview_result(self):
        result = preview_sql_tables([], page_size=10)
        self.assertNotIn("selected", result)
        self.assertNotIn("choices", result)


if __name__ == "__main__":
    unittest.main()
