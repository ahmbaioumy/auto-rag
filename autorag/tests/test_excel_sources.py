"""Excel and CSV source reader coverage."""

from __future__ import annotations

import contextlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from autorag.engine.app_sources import materialize_workbook, propose_workbook, publish_workbook, refresh_managed_workbook


class WorkbookSourceTests(unittest.TestCase):
    def test_answer_source_line_resolves_managed_workbook_file_sheet_and_read_time(self) -> None:
        import json
        from autorag.engine.answer_engine import _excel_source_details

        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / "managed.sqlite"
            database.write_bytes(b"db")
            database.with_suffix(".source.json").write_text(json.dumps({
                "file_name": "orders.xlsx", "read_at": "2026-12-26T07:00:00+04:00",
                "choices": {"Orders": {"name": "ConfirmedOrders"}},
                "structure": {"tables": [{"name": "Orders", "sheet": "January Orders"}]},
            }), encoding="utf-8")

            class Loaded:
                def get(self, key):
                    if key == "sources.sql_connections":
                        return [{"id": "excel-source", "dialect": "sqlite", "database": str(database)}]
                    return []

            class Service:
                def load(self):
                    return Loaded()

            details = _excel_source_details(Service(), "excel-source", ("ConfirmedOrders",))
            self.assertEqual(details, ("orders.xlsx", ("January Orders",), "2026-12-26T07:00:00+04:00"))

    def test_original_file_refreshes_managed_database_but_one_time_copy_does_not_follow(self) -> None:
        import sqlite3
        from autorag.engine.config import ConfigService

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            original = root / "original.csv"
            original.write_text("name,amount\nA,12\n", encoding="utf-8")
            proposal = propose_workbook(original)
            table = proposal["tables"][0]
            choices = {table["name"]: {"header_row": 1, "columns": [
                {**table["columns"][0], "type": "text"}, {**table["columns"][1], "type": "number"}]}}
            database = root / "original.sqlite"
            publish_workbook(original, database, proposal, choices, original_path=original)
            original.write_text("name,amount\nA,18\n", encoding="utf-8")
            current = refresh_managed_workbook(database, ConfigService())
            self.assertEqual(current["status"], "current")
            with contextlib.closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute('SELECT SUM("amount") FROM "original"').fetchone()[0], 18.0)

            upload = root / "upload.csv"
            upload.write_text("name,amount\nA,12\n", encoding="utf-8")
            upload_proposal = propose_workbook(upload)
            upload_database = root / "upload.sqlite"
            upload_table = upload_proposal["tables"][0]
            upload_choices = {upload_table["name"]: {"header_row": 1, "columns": [
                {**upload_table["columns"][0], "type": "text"}, {**upload_table["columns"][1], "type": "number"}]}}
            publish_workbook(upload, upload_database, upload_proposal, upload_choices)
            upload_database.with_suffix(".csv").write_text("name,amount\nA,18\n", encoding="utf-8")
            status = refresh_managed_workbook(upload_database, ConfigService())
            self.assertEqual(status["status"], "one_time")
            with contextlib.closing(sqlite3.connect(upload_database)) as db:
                self.assertEqual(db.execute('SELECT SUM("amount") FROM "upload"').fetchone()[0], 12.0)

    def test_original_file_missing_or_structure_changed_keeps_last_managed_database(self) -> None:
        import sqlite3
        from autorag.engine.config import ConfigService

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            original = root / "source.csv"
            original.write_text("name,amount\nA,12\n", encoding="utf-8")
            proposal = propose_workbook(original)
            table = proposal["tables"][0]
            choices = {table["name"]: {"header_row": 1, "columns": [
                {**table["columns"][0], "type": "text"}, {**table["columns"][1], "type": "number"}]}}
            database = root / "source.sqlite"
            publish_workbook(original, database, proposal, choices, original_path=original)
            original.write_text("name,amount,region\nA,18,East\n", encoding="utf-8")
            changed = refresh_managed_workbook(database, ConfigService())
            self.assertEqual(changed["status"], "structure_changed")
            original.unlink()
            missing = refresh_managed_workbook(database, ConfigService())
            self.assertEqual(missing["status"], "missing")
            with contextlib.closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute('SELECT SUM("amount") FROM "source"').fetchone()[0], 12.0)

    def test_changed_timestamp_with_same_hash_does_not_rewrite_managed_sqlite(self) -> None:
        import os
        from unittest.mock import patch
        from autorag.engine import excel_source
        from autorag.engine.config import ConfigService

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source.csv"
            source.write_text("name,amount\nA,12\n", encoding="utf-8")
            proposal = propose_workbook(source)
            table = proposal["tables"][0]
            choices = {table["name"]: {"header_row": 1, "columns": [
                {**table["columns"][0], "type": "text"}, {**table["columns"][1], "type": "number"}]}}
            database = root / "source.sqlite"
            publish_workbook(source, database, proposal, choices, original_path=source)
            stat = source.stat()
            os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
            with patch("autorag.engine.excel_source.materialize_workbook") as materialize:
                status = refresh_managed_workbook(database, ConfigService())
            self.assertEqual(status["status"], "current")
            materialize.assert_not_called()

    def test_locked_original_file_keeps_previous_state_and_records_locked_reason(self) -> None:
        import sqlite3
        from unittest.mock import patch
        from autorag.engine import excel_source
        from autorag.engine.config import ConfigService

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source.csv"
            source.write_text("name,amount\nA,12\n", encoding="utf-8")
            proposal = propose_workbook(source)
            table = proposal["tables"][0]
            choices = {table["name"]: {"header_row": 1, "columns": [
                {**table["columns"][0], "type": "text"}, {**table["columns"][1], "type": "number"}]}}
            database = root / "source.sqlite"
            publish_workbook(source, database, proposal, choices, original_path=source)
            source.write_text("name,amount\nA,18\n", encoding="utf-8")
            with patch("autorag.engine.excel_source._snapshot",
                       side_effect=excel_source.WorkbookReadError("UI-SOURCE-EXCEL-LOCKED")):
                status = refresh_managed_workbook(database, ConfigService())
            self.assertEqual(status["status"], "locked")
            with contextlib.closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute('SELECT SUM("amount") FROM "source"').fetchone()[0], 12.0)

    def test_excel_save_lock_keeps_previous_state_until_the_workbook_is_closed(self) -> None:
        import sqlite3
        from autorag.engine.config import ConfigService

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source.xlsx"
            book = Workbook()
            sheet = book.active
            sheet.append(("name", "amount"))
            sheet.append(("A", 12))
            book.save(source)
            proposal = propose_workbook(source)
            table = proposal["tables"][0]
            choices = {table["name"]: {"header_row": 1, "columns": [
                {**table["columns"][0], "type": "text"}, {**table["columns"][1], "type": "number"}]}}
            database = root / "source.sqlite"
            publish_workbook(source, database, proposal, choices, original_path=source)
            sheet.append(("B", 18))
            book.save(source)
            lock_file = source.with_name("~$" + source.name)
            lock_file.write_text("", encoding="utf-8")
            status = refresh_managed_workbook(database, ConfigService())
            self.assertEqual(status["status"], "locked")
            with contextlib.closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM "Sheet"').fetchone()[0], 1)
            lock_file.unlink()
            current = refresh_managed_workbook(database, ConfigService())
            self.assertEqual(current["status"], "current")
            with contextlib.closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM "Sheet"').fetchone()[0], 2)

    def test_simultaneous_answer_connectors_share_one_refresh_lock_and_report_wait(self) -> None:
        import threading
        from unittest.mock import Mock, patch
        from autorag.engine import app_sources

        service = Mock()
        service.engine_setting.return_value = 0.01
        waiting = threading.Event()
        release = threading.Event()
        calls = []

        def refresh(_database, _service, _data_root=None):
            calls.append(True)
            waiting.set()
            release.wait(1)
            return {"status": "current"}

        first_connector = Mock()
        second_connector = Mock()
        first = app_sources._WorkbookRefreshConnector(first_connector, Path("shared.sqlite"), service)
        second = app_sources._WorkbookRefreshConnector(second_connector, Path("shared.sqlite"), service)
        with patch("autorag.engine.app_sources.refresh_managed_workbook", side_effect=refresh):
            worker = threading.Thread(target=first.execute_query, args=("SELECT 1",))
            worker.start()
            self.assertTrue(waiting.wait(1))
            second.execute_query("SELECT 2")
            self.assertTrue(second.consume_refresh_notice())
            release.set()
            worker.join(1)
        self.assertEqual(len(calls), 1)

    def test_answer_notice_names_an_in_progress_workbook_refresh(self) -> None:
        from autorag.engine.answer_engine import _source_refresh_notes, note_sentences

        class Connector:
            def consume_refresh_notice(self):
                return "refreshing"

        notes = _source_refresh_notes(Connector())
        self.assertTrue(notes)
        self.assertIn("newer version of the file is being read", note_sentences(notes)[0])

    def test_workbook_connector_checks_for_updates_before_each_query(self) -> None:
        from unittest.mock import Mock, patch
        from autorag.engine import app_sources

        connector = Mock()
        service = Mock()
        service.engine_setting.return_value = 3
        wrapper = app_sources._WorkbookRefreshConnector(connector, Path("managed.sqlite"), service)
        with patch("autorag.engine.app_sources.refresh_managed_workbook") as refresh:
            wrapper.execute_query("SELECT 1")
            wrapper.execute_query("SELECT 2")
        self.assertEqual(refresh.call_count, 2)
        self.assertEqual(connector.execute_query.call_count, 2)

    def test_only_generated_sqlite_files_are_exempt_from_the_data_root_guard(self) -> None:
        import hashlib
        from autorag.engine.config import ConfigService
        from autorag.engine.app_sources import SourceRefused, managed_excel_root, validate_sqlite_source_path

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            service = ConfigService()
            managed = managed_excel_root(service, root)
            managed.mkdir(parents=True)
            generated = managed / (hashlib.sha256(b"workbook").hexdigest() + ".sqlite")
            self.assertEqual(validate_sqlite_source_path(generated, service, data_root=root), generated.resolve())
            with self.assertRaises(SourceRefused):
                validate_sqlite_source_path(managed / "users.sqlite", service, data_root=root)

    def test_hidden_rows_and_columns_are_listed_and_excluded(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "hidden.xlsx"
            book = Workbook()
            sheet = book.active
            sheet.title = "Visible"
            sheet.append(("Name", "Amount", "Hidden"))
            sheet.append(("A", 10, "x"))
            sheet.append(("B", 20, "y"))
            sheet.row_dimensions[3].hidden = True
            sheet.column_dimensions["C"].hidden = True
            book.save(path)
            proposal = propose_workbook(path)
            self.assertIn("Visible:3", proposal["excluded_rows"])
            self.assertIn("Visible:3", proposal["excluded_columns"])
            columns = proposal["tables"][0]["columns"]
            self.assertEqual([column["name"] for column in columns], ["Name", "Amount"])
            database = Path(folder) / "hidden.sqlite"
            choices = {"Visible": {"header_row": 1, "columns": [
                {**columns[0], "type": "text"}, {**columns[1], "type": "number"}]}}
            materialize_workbook(path, database, proposal, choices)
            import sqlite3
            with contextlib.closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM "Visible"').fetchone()[0], 1)

    def test_proposal_lists_visible_tables_and_flags_ambiguous_or_formula_columns(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sales.xlsx"
            book = Workbook()
            sheet = book.active
            sheet.title = "Orders"
            sheet.append(("Order", "Amount", "Mixed", "Uncached"))
            sheet.append(("A", 12, 3, "=1+2"))
            sheet.append(("B", 14, "unknown", "=2+3"))
            hidden = book.create_sheet("Private")
            hidden.sheet_state = "hidden"
            hidden.append(("Secret",))
            book.save(path)
            proposal = propose_workbook(path)
            self.assertEqual([item["name"] for item in proposal["tables"]], ["Orders"])
            orders = proposal["tables"][0]
            self.assertEqual(orders["header_row"], 1)
            self.assertIn("MIXED", orders["columns"][2]["reason"])
            self.assertIn("FORMULA", orders["columns"][3]["reason"])
            self.assertIn("Private", proposal["excluded_sheets"])

    def test_csv_proposal_keeps_ambiguous_separators_and_number_formats_unresolved(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "amounts.csv"
            path.write_text("name;amount\nA;1.234\nB;1,234\n", encoding="utf-8")
            proposal = propose_workbook(path)
            self.assertEqual(proposal["tables"][0]["delimiter"], ";")
            self.assertTrue(proposal["tables"][0]["columns"][1]["reason"])

    def test_a_mixed_column_gives_no_figure_and_keeps_every_value(self) -> None:
        import sqlite3

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "mixed.csv"
            source.write_text("name;amount\nA;12\nB;unknown\nC;14\n", encoding="utf-8")
            proposal = propose_workbook(source)
            table = proposal["tables"][0]
            self.assertEqual(table["columns"][1]["reason"], "UI-SOURCE-EXCEL-MIXED-TYPES")
            choices = {table["name"]: {"header_row": 1, "columns": [
                {**table["columns"][0], "type": "text"}, {**table["columns"][1], "type": "number"}]}}
            database = root / "managed.sqlite"
            publish_workbook(source, database, proposal, choices)
            with contextlib.closing(sqlite3.connect(database)) as db:
                self.assertEqual([row[0] for row in db.execute('SELECT "amount" FROM "mixed"')], ["12", "unknown", "14"])

    def test_csv_number_format_requires_and_uses_the_admins_choice(self) -> None:
        import sqlite3

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "sales.csv"
            source.write_text("name;amount\nA;1.234\n", encoding="utf-8")
            proposal = propose_workbook(source)
            table = proposal["tables"][0]
            choices = {table["name"]: {"name": "ConfirmedSales", "header_row": 1,
                "columns": [{**table["columns"][0], "type": "text"},
                            {**table["columns"][1], "type": "number", "number_format": "comma_decimal"}]}}
            database = root / "managed.sqlite"
            publish_workbook(source, database, proposal, choices)
            with contextlib.closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute('SELECT "amount" FROM "ConfirmedSales"').fetchone()[0], 1234.0)

    def test_unresolved_formatted_number_keeps_previous_database(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "sales.csv"
            source.write_text("name;amount\nA;1.234\n", encoding="utf-8")
            proposal = propose_workbook(source)
            table = proposal["tables"][0]
            database = root / "managed.sqlite"
            database.write_bytes(b"previous complete database")
            choices = {table["name"]: {"header_row": 1, "columns": [
                {**table["columns"][0], "type": "text"}, {**table["columns"][1], "type": "number"}]}}
            with self.assertRaises(ValueError):
                materialize_workbook(source, database, proposal, choices)
            self.assertEqual(database.read_bytes(), b"previous complete database")

    def test_changed_workbook_with_same_structure_refreshes_managed_sqlite(self) -> None:
        import sqlite3
        from autorag.engine.config import ConfigService

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "sales.csv"
            source.write_text("name,amount\nA,12\n", encoding="utf-8")
            proposal = propose_workbook(source)
            columns = [{**column, "type": "text" if index == 0 else "number"}
                       for index, column in enumerate(proposal["tables"][0]["columns"])]
            choices = {proposal["tables"][0]["name"]: {"header_row": 1, "columns": columns}}
            database = root / "managed.sqlite"
            publish_workbook(source, database, proposal, choices, original_path=source)
            source.write_text("name,amount\nA,18\nB,20\n", encoding="utf-8")
            status = refresh_managed_workbook(database, ConfigService())
            self.assertEqual(status["status"], "current")
            with contextlib.closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute('SELECT SUM("amount") FROM "sales"').fetchone()[0], 38.0)

    def test_changed_workbook_structure_keeps_the_previous_sqlite_state(self) -> None:
        import sqlite3
        from autorag.engine.config import ConfigService

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "sales.csv"
            source.write_text("name,amount\nA,12\n", encoding="utf-8")
            proposal = propose_workbook(source)
            choices = {"sales": {"header_row": 1, "columns": [
                {"name": "name", "type": "text"}, {"name": "amount", "type": "number"}]}}
            database = root / "managed.sqlite"
            publish_workbook(source, database, proposal, choices, original_path=source)
            source.write_text("name,amount,region\nA,18,East\n", encoding="utf-8")
            status = refresh_managed_workbook(database, ConfigService())
            self.assertEqual(status["status"], "structure_changed")
            with contextlib.closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute('SELECT SUM("amount") FROM "sales"').fetchone()[0], 12.0)

    def test_missing_workbook_keeps_the_previous_sqlite_state(self) -> None:
        from autorag.engine.config import ConfigService

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "sales.csv"
            source.write_text("name,amount\nA,12\n", encoding="utf-8")
            proposal = propose_workbook(source)
            choices = {"sales": {"header_row": 1, "columns": [
                {"name": "name", "type": "text"}, {"name": "amount", "type": "number"}]}}
            database = root / "managed.sqlite"
            publish_workbook(source, database, proposal, choices, original_path=source)
            source.unlink()
            status = refresh_managed_workbook(database, ConfigService())
            self.assertEqual(status["status"], "missing")

    def test_date_like_text_waits_for_admin_review(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "dates.csv"
            path.write_text("name,date\nA,01/02/2025\nB,2025-03-04\n", encoding="utf-8")
            proposal = propose_workbook(path)
            self.assertIn("DATE", proposal["tables"][0]["columns"][1]["reason"])

    def test_changed_input_is_rejected_before_publication(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "sales.csv"
            path.write_text("name,amount\nA,12\n", encoding="utf-8")
            proposal = propose_workbook(path)
            path.write_text("name,amount\nA,13\n", encoding="utf-8")
            dest = root / "managed.sqlite"
            dest.write_bytes(b"previous complete database")
            with self.assertRaises(ValueError):
                materialize_workbook(path, dest, proposal, {})
            self.assertEqual(dest.read_bytes(), b"previous complete database")

    def test_failed_publication_keeps_the_previous_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "sales.csv"
            path.write_text("name,amount\nA,12\n", encoding="utf-8")
            dest = root / "managed.sqlite"
            dest.write_bytes(b"previous complete database")
            proposal = propose_workbook(path)
            with self.assertRaises((KeyError, ValueError)):
                materialize_workbook(path, dest, proposal, {})
            self.assertEqual(dest.read_bytes(), b"previous complete database")

    def test_total_row_is_kept_until_the_admin_confirms_exclusion(self) -> None:
        import sqlite3

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "sales.csv"
            source.write_text("name,amount\nA,12\nTotal,12\n", encoding="utf-8")
            proposal = propose_workbook(source)
            table = proposal["tables"][0]
            choices = {table["name"]: {"header_row": 1, "columns": [
                {**table["columns"][0], "type": "text"}, {**table["columns"][1], "type": "number"}],
                "exclude_total": False, "total_row": 3}}
            database = root / "managed.sqlite"
            materialize_workbook(source, database, proposal, choices)
            with contextlib.closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM "sales"').fetchone()[0], 2)

    def test_publish_is_atomic_and_excludes_only_confirmed_total_row(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "sales.xlsx"
            book = Workbook()
            sheet = book.active
            sheet.title = "Orders"
            sheet.append(("Order", "Amount"))
            sheet.append(("A", 12))
            sheet.append(("Total", 12))
            book.save(path)
            dest = root / "managed.sqlite"
            dest.write_bytes(b"previous complete database")
            proposal = propose_workbook(path)
            choice = {"Orders": {"header_row": 1, "total_row": 3, "exclude_total": True,
                                  "columns": [{"name": "Order", "type": "text"},
                                              {"name": "Amount", "type": "number"}]}}
            materialize_workbook(path, dest, proposal, choice)
            import sqlite3
            with contextlib.closing(sqlite3.connect(dest)) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM "Orders"').fetchone()[0], 1)
                self.assertEqual(db.execute('SELECT "Order", "Amount" FROM "Orders"').fetchone(), ("A", 12.0))

    def test_publish_restores_database_workbook_and_metadata_if_final_replace_fails(self) -> None:
        import os
        from unittest.mock import patch
        from autorag.engine import excel_source

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "sales.csv"
            source.write_text("name,amount\nA,12\n", encoding="utf-8")
            proposal = propose_workbook(source)
            table = proposal["tables"][0]
            choices = {table["name"]: {"header_row": 1, "columns": [
                {**table["columns"][0], "type": "text"}, {**table["columns"][1], "type": "number"}]}}
            database = root / "managed.sqlite"
            workbook_copy = database.with_suffix(".csv")
            metadata_file = database.with_suffix(".source.json")
            prior = {database: b"old database", workbook_copy: b"old workbook", metadata_file: b"old metadata"}
            for path, value in prior.items():
                path.write_bytes(value)
            real_replace = os.replace

            def fail_database_publish(src, dest):
                if Path(dest) == database and Path(src).suffix == ".tmp":
                    raise OSError("injected final database replacement failure")
                return real_replace(src, dest)

            with patch("autorag.engine.excel_source.os.replace", side_effect=fail_database_publish):
                with self.assertRaises(OSError):
                    publish_workbook(source, database, proposal, choices)
            self.assertEqual({path: path.read_bytes() for path in prior}, prior)

    def test_failed_refresh_replacement_keeps_the_previous_database(self) -> None:
        import os
        import sqlite3
        from unittest.mock import patch
        from autorag.engine import excel_source
        from autorag.engine.config import ConfigService

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "sales.csv"
            source.write_text("name,amount\nA,12\n", encoding="utf-8")
            proposal = propose_workbook(source)
            columns = [{**column, "type": "text" if index == 0 else "number"}
                       for index, column in enumerate(proposal["tables"][0]["columns"])]
            choices = {proposal["tables"][0]["name"]: {"header_row": 1, "columns": columns}}
            database = root / "managed.sqlite"
            publish_workbook(source, database, proposal, choices, original_path=source)
            source.write_text("name,amount\nA,18\n", encoding="utf-8")
            real_replace = os.replace

            def fail_database_publish(src, dest):
                if Path(dest) == database and Path(src).suffix == ".tmp":
                    raise OSError("injected refresh database replacement failure")
                return real_replace(src, dest)

            with patch("autorag.engine.excel_source.os.replace", side_effect=fail_database_publish):
                status = refresh_managed_workbook(database, ConfigService())
            self.assertEqual(status["status"], "unavailable")
            with contextlib.closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute('SELECT SUM("amount") FROM "sales"').fetchone()[0], 12.0)

    def test_title_rows_and_the_total_row_stay_out_also_after_rows_are_added(self) -> None:
        from autorag.engine.config import ConfigService

        def write(path: Path, amounts) -> None:
            book = Workbook()
            sheet = book.active
            sheet.title = "Sales"
            for row in (("Overview of a shop",), (), ("name", "amount")):
                sheet.append(row)
            for index, amount in enumerate(amounts):
                sheet.append(("A" + str(index), amount))
            sheet.append(("Total", sum(amounts)))
            book.save(path)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "sales.xlsx"
            write(source, [1, 2])
            proposal = propose_workbook(source)
            table = proposal["tables"][0]
            self.assertEqual((table["header_row"], table["total_rows"]), (3, [6]))
            database = root / "managed.sqlite"
            publish_workbook(source, database, proposal, {"Sales": {"header_row": 3, "columns": table["columns"],
                             "exclude_total": True, "total_rows": [6]}}, original_path=source)
            write(source, [1, 2, 40])
            self.assertEqual(refresh_managed_workbook(database, ConfigService())["status"], "current")
            with contextlib.closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute('SELECT COUNT(*), SUM("amount") FROM "Sales"').fetchone(), (3, 43))

    def test_doubtful_numbers_and_dates_are_never_chosen(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "doubt.csv"
            source.write_text("thousands;day;code;clear;first\n1.234;01/02/2025;007;1.234,50;13/01/2025\n", encoding="utf-8")
            columns = propose_workbook(source)["tables"][0]["columns"]
            self.assertEqual([(c["type"], c["number_format"]) for c in columns],
                             [("text", ""), ("text", ""), ("text", ""), ("number", "comma_decimal"), ("date", "day_first")])


if __name__ == "__main__":
    unittest.main()
