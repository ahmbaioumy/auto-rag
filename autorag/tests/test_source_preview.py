from __future__ import annotations

import sqlite3
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from autorag.engine.config import ConfigService
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.engine.source_preview import configured_web_reader, preview_file, preview_sql_tables, read_sql_table
from autorag.ui.sources_view import build_page


PREVIEW_LIMITS = {"preview_max_bytes": 25000000, "preview_max_unpacked_bytes": 100000000, "preview_max_rows": 1000000,
                  "preview_max_columns": 2000, "preview_max_pages": 10000, "preview_rows": 10,
                  "preview_text_lines": 8, "preview_pdf_margin_share": 0.05}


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
            self.assertEqual(result["tables"][0]["rows"][0][1], "covered")
            self.assertNotIn("ada@example.invalid", str(result))
            from autorag.ui.preview_pages import render_preview
            html = render_preview(result, "Preview", "Read only", "Back", 16)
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

    def test_configured_web_reader_uses_only_the_approved_url_setting(self):
        class Settings:
            values = {"web_approved_urls": ["https://docs.example.invalid/handbook/"],
                      "web_enabled": True, "web_max_bytes": 8192, "web_timeout_sec": 7,
                      "web_max_pages": 4, "web_max_redirects": 2}

            def engine_setting(self, section, name):
                self.assert_sources(section)
                return self.values[name]

            @staticmethod
            def assert_sources(section):
                if section != "sources_admin":
                    raise AssertionError(section)

        reader = configured_web_reader(Settings(), guard=None)
        self.assertEqual(reader.rules.approved, ("https://docs.example.invalid/handbook/",))
        self.assertTrue(reader.rules.enabled)
        self.assertEqual(reader.rules.private_hosts, ("docs.example.invalid",))
        self.assertEqual(reader.rules.max_pages, 4)

    def test_web_preview_calls_only_the_supplied_approved_reader(self):
        page = SimpleNamespace(url="https://approved.invalid/", title="Guide", read_at=__import__("datetime").datetime.now(),
                               texts=(SimpleNamespace(text="First line"),), state="read")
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
            with sqlite3.connect(source) as writable:
                writable.execute("CREATE TABLE orders (order_id INTEGER PRIMARY KEY, email TEXT, amount INTEGER)")
                writable.execute("INSERT INTO orders VALUES (?, ?, ?)", (1, "private@example.invalid", 42))
                writable.execute("CREATE TABLE empty_orders (order_id INTEGER PRIMARY KEY, amount INTEGER)")
            service = ConfigService()

            class Controller:
                svc = service
                audit = None

                def _connections(self):
                    return [{"id": "invented", "dialect": "sqlite", "database": str(source)}]

                def _connector(self, entry, password=None, allowed_tables=None):
                    return ReadOnlySqlConnector.for_sqlite(
                        source, allowed_tables=allowed_tables or (), config_service=service)

            before = source.read_bytes()
            result = read_sql_table(Controller(), "invented", "main.orders", 10)
            self.assertEqual(source.read_bytes(), before)
            self.assertFalse(result["unreadable"])
            self.assertEqual(result["columns"][1]["name"], "email")
            self.assertEqual(result["columns"][0]["type"].casefold(), "integer")
            self.assertTrue(result["columns"][1]["covered"])
            self.assertEqual(result["row_count"], {"value": 1})
            self.assertEqual(result["rows"][0], [1, "covered", 42])
            self.assertNotIn("private@example.invalid", str(result))
            from autorag.ui.preview_pages import render_table_preview
            labels = {"readonly": "Read only", "rows": "Rows", "count_about": "About",
                      "unreadable": "Could not read", "return": "Return"}
            self.assertNotIn("private@example.invalid", render_table_preview(result, "Preview", labels, 16))
            empty = read_sql_table(Controller(), "invented", "main.empty_orders", 10)
            self.assertEqual(empty["row_count"], {"value": 0})
            self.assertEqual(empty["rows"], [])

    def test_sql_table_pages_cover_two_hundred_names(self):
        rows = [{"name": "table_{:03d}".format(index), "columns": [{"name": "id", "type": "int"}],
                 "rows": [], "row_count": 0} for index in range(200)]
        result = preview_sql_tables(rows, page_size=25)
        self.assertEqual(result["total"], 200)
        self.assertEqual(len(result["tables"]), 25)
        self.assertEqual(result["page_count"], 8)

    def test_preview_html_escapes_file_text_and_hides_no_extra_markup(self):
        from autorag.ui.preview_pages import render_preview
        html = render_preview({"first_lines": ["<script>bad</script>"]}, "Title", "Read only", "Back", 16)
        self.assertNotIn("<script>bad</script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("font-size:16px", html)

    def test_catalog_preview_escapes_names_and_shows_choice_and_paging(self):
        from autorag.ui.preview_pages import render_catalog
        result = {"tables": [{"name": "<orders>", "columns": 3, "use_this": False}],
                  "total": 201, "page": 1, "page_count": 9}
        labels = {key: key for key in ("readonly", "use", "leave", "inspect", "previous", "next",
                 "search", "search_button", "total", "table", "columns", "choice", "action", "pdfs", "web", "text_files")}
        html = render_catalog(result, connection="db", search="order", title="Preview", labels=labels, min_font_px=16, text_files=("notes.txt",),
                              web_urls=("https://docs.example.invalid/",), web_enabled=True)
        self.assertIn("&lt;orders&gt;", html)
        self.assertIn("docs.example.invalid", html)
        self.assertIn("use", html)
        self.assertIn("notes.txt", html)
        self.assertIn("leave", html)
        self.assertIn("page=2", html)
        self.assertIn("page=0", html)

    def test_table_preview_escapes_values_and_marks_count_state(self):
        from autorag.ui.preview_pages import render_table_preview
        labels = {"readonly": "Read only", "rows": "Rows", "count_about": "About count",
                  "unreadable": "Could not read", "return": "Return"}
        result = {"name": "Orders", "columns": [{"name": "Memo", "type": "text"}],
                  "rows": [["<script>"]], "row_count": {"about": True}}
        html = render_table_preview(result, "Preview", labels, 16)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("About count", html)
        self.assertIn("font-size:16px", html)

    def test_display_choices_are_not_persisted_in_preview_result(self):
        result = preview_sql_tables([], page_size=10)
        self.assertNotIn("selected", result)
        self.assertNotIn("choices", result)


if __name__ == "__main__":
    unittest.main()
