"""Connect, verify, choose tables and build through the guarded admin page."""

from __future__ import annotations

import unittest
import re
import json
import tempfile
import threading
from unittest.mock import Mock
import contextlib
import sqlite3

from autorag.engine.config import ConfigService
from autorag.ui.sources_view import build_page, build_section, connection_result


ENTERED_WORD = "new secret"  # invented test value
REPLACED_WORD = "replacement secret"  # invented test value
CHANGED_WORD = "replacement"  # invented test value
UNSHOWN_WORD = "never-render-me"  # invented test value
HIDDEN_WORD = "private-secret"  # invented test value
LONG_WORD = "long-invented-" * 200  # invented test value


class TableListDuringBuildTests(unittest.TestCase):
    def test_a_running_build_shows_the_list_read_before_without_asking_the_database(self) -> None:
        from autorag.ui.sources_pages import SourcesController

        controller = SourcesController.__new__(SourcesController)
        controller._listed, controller._state = {}, {}
        entry = {"id": "a", "dialect": "sqlite", "path": "one"}
        controller._connections = lambda: [entry]
        controller._read_tables = Mock(return_value=[{"name": "t", "columns": 1}])
        controller.list_tables("a")
        controller.list_tables("a")
        self.assertEqual(controller._read_tables.call_count, 2)  # no Build: always fresh
        controller._state = {"state": "running"}
        self.assertEqual(controller.list_tables("a"), [{"name": "t", "columns": 1}])
        self.assertEqual(controller._read_tables.call_count, 2)
        entry["path"] = "two"  # a changed connection is read again
        controller.list_tables("a")
        self.assertEqual(controller._read_tables.call_count, 3)


class SourcesViewTests(unittest.TestCase):
    def test_ocr_review_question_shows_a_safe_cropped_image_beside_reading(self) -> None:
        from autorag.ui.sources_view import progress_html

        picture = "data:image/png;base64,Y3JvcA=="
        state = {"state": "ready", "ocr_reviews": [{"page": "Page 2", "file": 'scan"><script>', "count": 3,
                 "numbers": [{"number": "9", "image_data": picture}, {"number": "8", "image_data": picture}]}]}
        html = progress_html(state, lambda key, **values: key.format(**values))
        self.assertEqual(html.count('<img src="data:image/png;base64,Y3JvcA=="'), 2)
        self.assertEqual(html.count("UI-SOURCE-OCR-NUMBER-QUESTION"), 1)
        self.assertIn("UI-SOURCE-OCR-MORE-NUMBERS", html)
        self.assertNotIn('<script>', html)

    def test_step_two_type_page_has_one_password_field_and_unique_ids(self) -> None:
        html = build_page([], [], (), {}, lambda key, **values: key, kind="sql_server")
        self.assertIn("UI-SOURCE-STEP-CONNECT", html)
        self.assertIn("UI-SOURCE-TEST-AND-SAVE", html)
        self.assertNotIn("UI-SOURCE-STEP-CHOOSE", html)
        ids = re.findall(r'\bid="([^"]+)"', html)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(html.count('name="password"'), 1)
        self.assertIn("UI-SOURCE-STATUS-CONNECT", html)

    def test_excel_confirmation_shows_file_name_preview_and_explicit_total_choice(self) -> None:
        html = build_page([], [], (), {"has_source": True, "excel_preview": {"pending_id": "p1", "file_name": "sales.xlsx",
            "tables": [{"name": "Orders", "sheet": "Orders", "header_row": 1, "total_candidate": 3,
                        "columns": [{"name": "Amount", "type": "text", "reason": "UI-SOURCE-EXCEL-MIXED-TYPES"}],
                        "preview_first": [["A", 12]], "preview_last": [["Total", 12]]}]}},
                              lambda key, **values: key)
        self.assertIn("sales.xlsx", html)
        self.assertIn("UI-SOURCE-EXCEL-MIXED-TYPES", html)
        self.assertIn("UI-SOURCE-EXCEL-EXCLUDE-TOTAL", html)
        self.assertIn('class="excel-preview"', html)
        self.assertIn("UI-SOURCE-EXCEL-REPLACE-HELP", html)
        self.assertIn('name="replace_source" value="1" required', html)
        upload = build_page([], [], (), {}, lambda key, **values: key, kind="excel")
        self.assertIn('enctype="application/x-www-form-urlencoded"', upload)
        self.assertIn('name="workbook_data"', upload)
        self.assertIn('name="workbook_path"', upload)
        self.assertIn("UI-SOURCE-EXCEL-ONE-TIME", upload)
        self.assertIn("UI-SOURCE-EXCEL-CHOOSE-WINDOW", upload)
        self.assertIn("UI-SOURCE-EXCEL-PATH-HELP", upload)
        self.assertEqual(upload.count("UI-SOURCE-EXCEL-MORE-OPTIONS"), 1)
        self.assertEqual(upload.count("UI-SOURCE-EXCEL-PATH-OPTIONS"), 1)
        self.assertEqual(upload.count('class="source-primary"'), 1)
        self.assertLess(upload.index("UI-SOURCE-EXCEL-PATH-OPTIONS"), upload.index('name="workbook_path"'))
        self.assertNotIn('name="workbook_path"', upload.split("<details", 1)[0])
        self.assertNotIn("C:\\private\\", html)

    def test_excel_first_source_has_no_replace_acknowledgement(self) -> None:
        html = build_page([], [], (), {"has_source": False, "excel_preview": {"pending_id": "p1",
            "file_name": "sales.xlsx", "tables": []}}, lambda key, **values: key)
        self.assertNotIn('name="replace_source"', html)
        self.assertNotIn("UI-SOURCE-EXCEL-REPLACE-HELP", html)

    def test_one_database_page_has_no_activation_or_legacy_save_routes(self) -> None:
        html = build_page([{"id": "sales", "name": "Sales", "active": True}], [], (), {},
                          lambda key, **values: key, active_id="sales")
        self.assertNotIn("/admin/sources/activate", html)
        self.assertNotIn("UI-SOURCE-ACTIVATE", html)
        self.assertNotIn("/admin/sources/test\"", html)
        self.assertNotIn("/admin/sources/save\"", html)

    def test_build_panel_has_live_progress_and_only_shows_available_actions(self) -> None:
        from autorag.engine.config import ConfigService

        html = build_section({"state": "running", "step": "scan", "step_text": "UI-SOURCE-BUILD-READING",
                              "done": 2, "total": 9, "started_by": "admin", "elapsed_seconds": 4},
                             lambda key, **values: key,
                             progress_poll_sec=ConfigService().engine_setting("sources_admin", "progress_poll"), has_source=True)
        self.assertIn("hx-get=\"/admin/sources/state\"", html)
        self.assertIn("UI-SOURCE-BUILD-STOP", html)
        self.assertNotIn("UI-SOURCE-BUILD-START", html)

    def test_build_result_names_tables_rows_latest_read_and_failure_reason(self) -> None:
        html = build_page([{"id": "sales", "name": "Sales", "dialect": "sqlite"}], [], (),
                          {"state": "failed", "step_text": "UI-SOURCE-BUILD-FAILED",
                           "reason": "UI-SOURCE-BUILD-NO-BASE", "tables": 2, "rows": 12,
                           "last_reading": "today", "local_storage_consent": True},
                          lambda key, **values: key if not values else key + str(values), active_id="sales")
        self.assertNotIn('action="/admin/sources/build"', html)
        build = build_section({"state": "failed", "step_text": "UI-SOURCE-BUILD-FAILED", "reason": "UI-SOURCE-BUILD-NO-BASE",
                               "tables": 2, "rows": 12, "last_reading": "today", "local_storage_consent": True},
                              lambda key, **values: key, has_source=True)
        self.assertIn('action="/admin/sources/build"', build)
        self.assertIn("UI-SOURCE-BUILD-RESULT", build)
        self.assertIn("UI-SOURCE-BUILD-NO-BASE", build)
        self.assertEqual(build.count('class="source-primary"'), 1)

    def test_first_build_has_one_clear_storage_consent_choice(self) -> None:
        html = build_page([{"id": "sales", "name": "Sales", "dialect": "sqlite"}], [], (), {},
                          lambda key, **values: key, active_id="sales")
        build = build_section({}, lambda key, **values: key, has_source=True)
        self.assertEqual(build.count('class="source-primary"'), 1)
        self.assertIn("UI-SOURCE-STORAGE-CONSENT", build)
        self.assertIn("UI-SOURCE-STORAGE-CONSENT-YES", build)
        self.assertNotIn('action="/admin/sources/storage-consent"', html)
        self.assertNotIn('action="/admin/sources/build"', html)

    def test_manual_build_shows_kept_row_count_and_requires_an_explicit_drop_choice(self) -> None:
        html = build_section({"local_storage_consent": True, "retained_rows": 7},
                             lambda key, **values: key if not values else key + str(values), has_source=True,
                             has_generation=True)
        self.assertIn("UI-SOURCE-BUILD-KEPT-ROWS{&#x27;count&#x27;: 7}", html)
        self.assertIn('name="drop_history" value="1"', html)
        self.assertEqual(html.count('<button class='), 1)

    def test_table_preview_is_read_only_and_page_choice_count_is_visible(self) -> None:
        html = build_page([{"id": "sales", "name": "Sales", "dialect": "sqlite"}],
                          [{"name": "orders", "columns": 4}], ("orders",), {},
                          lambda key, **values: key, active_id="sales", chosen_count=1, total_count=1)
        self.assertIn("UI-SOURCE-CHOSEN-COUNT", html)
        self.assertIn('type="checkbox"', html)
        self.assertIn('method="get" action="/admin/sources"', html)
        self.assertIn("/admin/sources/choice", html)

    def test_pdf_folder_picker_lists_checkbox_choices_and_csrf_protected_save(self) -> None:
        html = build_page(
            [], [], (), {}, lambda key, **values: key, csrf_token="token",
            pdf_folder="C:/docs", pdf_files=[{"name": "guide.pdf", "size_bytes": 120}],
            pdf_selected=("guide.pdf",),
        )
        self.assertIn('name="pdf_folder"', html)
        self.assertIn("guide.pdf", html)
        self.assertIn('name="pdf_chosen:guide.pdf"', html)
        self.assertIn('action="/admin/sources/pdfs"', html)
        self.assertIn('name="csrf_token" value="token"', html)

    def test_saved_pdf_selection_can_start_build_and_progress_escapes_warnings(self) -> None:
        html = build_section({"state": "ready", "pdf_files": ["guide.pdf"],
                              "pdf_indexed": ["guide.pdf"], "pdf_warnings": ["<scan.pdf> has no readable text"],
                              "local_storage_consent": True},
                             lambda key, **values: key, has_source=True)
        self.assertIn('action="/admin/sources/build"', html)
        self.assertIn("guide.pdf", html)
        self.assertIn("&lt;scan.pdf&gt; has no readable text", html)
        self.assertNotIn("<scan.pdf>", html)

    def test_successful_save_shows_saved_without_showing_the_secret(self) -> None:
        html = build_page([], [], (), {"saved": True}, lambda key, **values: key)
        self.assertIn("UI-SOURCE-SAVED", html)
        self.assertNotIn("saved-secret", html)

    def test_password_is_never_rendered_and_fields_have_help(self) -> None:
        html = build_page(
            connections=[{"id": "sales", "name": "Sales", "dialect": "sqlite", "database": "C:/sales.db"}],
            tables=[{"name": "orders", "columns": 4}], selected=("orders",), state={"step": "ready"},
            messages=lambda key, **values: key, kind="sql_server",
        )
        self.assertNotIn("saved-secret", html)
        self.assertIn('name="password"', html)
        self.assertIn("UI-SOURCE-PW-HELP", html)
        self.assertNotIn('action="/admin/sources/build"', html)

    def test_the_type_is_chosen_first_and_only_its_form_is_shown(self) -> None:
        t = lambda key, **values: key
        none = build_page([], [], (), {}, t)
        self.assertNotIn("sql-source-form", none)
        self.assertNotIn("sqlite-source-form", none)
        self.assertIn("UI-SOURCE-KIND-DATABASE", none)
        self.assertIn("UI-SOURCE-KIND-EXCEL", none)
        self.assertNotIn("UI-SOURCE-KIND-SQL", none)
        database = build_page([], [], (), {}, t, kind="database")
        self.assertIn("UI-SOURCE-KIND-SQL", database)
        self.assertIn("UI-SOURCE-KIND-SQLITE", database)
        self.assertNotIn("sql-source-form", database)
        file_form = build_page([], [], (), {}, t, kind="sqlite")
        self.assertIn("sqlite-source-form", file_form)
        self.assertNotIn("sql-source-form", file_form)
        self.assertNotIn("UI-SOURCE-SERVER-HELP", file_form)
        refused = build_page([], [], (), {}, t, form_values={"dialect": "sqlite", "database": "C:/refused.db"},
                             form_error="UI-SOURCE-PROTECTED-PATH")
        self.assertEqual(refused.count("UI-SOURCE-PROTECTED-PATH"), 1)
        self.assertEqual(refused.count("C:/refused.db"), 1)

    def test_step_two_has_one_primary_action_for_connection_or_saved_table_choice(self) -> None:
        messages = lambda key, **values: key
        chosen_kind = build_page([], [], (), {}, messages, kind="sqlite")
        self.assertEqual(chosen_kind.count('class="source-primary"'), 1)
        self.assertIn('action="/admin/sources/connect"', chosen_kind)
        connected = build_page([{"id": "sales", "name": "Sales", "dialect": "sqlite"}],
                               [{"name": "orders", "columns": 4}], ("orders",), {}, messages,
                               active_id="sales", chosen_count=1, total_count=1)
        self.assertEqual(connected.count('class="source-primary"'), 1)
        self.assertIn("UI-SOURCE-STEP-CHOOSE", connected)
        self.assertIn("UI-SOURCE-SAVE-TABLES", connected)
        self.assertNotIn("UI-SOURCE-TABLES-DONE", connected)
        self.assertNotIn('action="/admin/sources/build"', connected)
        folded = build_page([{"id": "sales", "name": "Sales", "dialect": "sqlite"}],
                            [{"name": "orders", "columns": 4}], ("orders",), {"tables_saved": True}, messages,
                            active_id="sales", chosen_count=1, total_count=1)
        self.assertIn("UI-SOURCE-TABLES-DONE", folded)
        self.assertIn("UI-SOURCE-GO-BUILD", folded)
        self.assertIn('href="/admin/data"', folded)
        self.assertEqual(folded.count('class="button-link source-primary"'), 1)
        self.assertNotIn("UI-SOURCE-SAVE-TABLES", folded)
        self.assertLess(folded.index("</details>"), folded.index('class="button-link source-primary"'))

    def test_build_page_uses_one_primary_for_yes_build_or_stop(self) -> None:
        messages = lambda key, **values: key
        for state, action in (({}, "storage-consent"), ({"local_storage_consent": True}, "build"),
                              ({"state": "running"}, "stop")):
            page = build_section(state, messages, has_source=True)
            self.assertEqual(page.count('class="source-primary"'), 1)
            self.assertIn('action="/admin/sources/{}"'.format(action), page)
        existing = build_section({"local_storage_consent": True}, messages, has_source=True, has_generation=True)  # Yes first
        self.assertIn('action="/admin/sources/build"', existing)
        self.assertIn('class="secondary"', existing)
        self.assertNotIn('action="/admin/sources/storage-consent"', existing)

    def test_build_without_a_saved_table_choice_returns_to_step_two(self) -> None:
        page = build_section({}, lambda key, **values: key, has_source=True, has_tables=False)
        self.assertIn("UI-SOURCE-BUILD-NEEDS-TABLES", page)
        self.assertIn('href="/admin/sources"', page)
        self.assertNotIn('action="/admin/sources/build"', page)
        self.assertNotIn('class="source-primary"', page)

    def test_a_locked_sql_server_says_so_before_the_form(self) -> None:
        html = build_page([], [], (), {"sql_policy_text": "UI-SOURCE-SQL-LOCKED"}, lambda key, **values: key, kind="sql_server")
        self.assertEqual(html.count("UI-SOURCE-SQL-LOCKED"), 1)
        self.assertNotIn("UI-SOURCE-SQL-LOCAL-ONLY", html)
        self.assertNotIn("sql-source-form", html)
        self.assertIn('href="/admin/sources?kind=sql_server&amp;allow=1#connect"', html)  # one button: the switch
        self.assertIn('href="/admin/sources?kind=sqlite#connect"', html)  # and a plain link to a database file

    def test_a_test_that_worked_is_said_outside_the_folded_connection(self) -> None:
        card = {"id": "a", "name": "A", "dialect": "sqlite", "status_text": "UI-SOURCE-TEST-OK"}
        html = build_page([card], [], (), {"test_result": "UI-SOURCE-TEST-OK"}, lambda key, **values: key)
        self.assertIn('<p role="status">UI-SOURCE-TEST-OK</p>', html)

    def test_an_open_sql_server_states_what_can_be_connected(self) -> None:
        html = build_page([], [], (), {"sql_policy_text": "UI-SOURCE-SQL-LOCAL-ONLY"}, lambda key, **values: key,
                          kind="sql_server")
        self.assertEqual(html.count("UI-SOURCE-SQL-LOCAL-ONLY"), 1)
        self.assertNotIn("UI-SOURCE-SQL-LOCKED", html)
        self.assertIn("sql-source-form", html)

    def test_a_saved_connection_is_a_card_with_folded_forms_and_remove_at_the_end(self) -> None:
        html = build_page([{"id": "sales", "name": "Sales", "dialect": "sqlite"}], [], (), {}, lambda key, **values: key,
                          active_id="sales")
        self.assertNotIn("source-form", html)
        self.assertIn("UI-SOURCE-ADD", html)
        self.assertGreater(html.index('action="/admin/sources/remove"'), html.index("UI-SOURCE-EXCEL-MORE-OPTIONS"))

    def test_no_figure_and_no_time_leave_their_lines_out(self) -> None:
        from autorag.ui.sources_view import progress_html

        messages = lambda key, **values: key
        done = progress_html({"state": "ready", "step_text": "UI-SOURCE-BUILD-READY", "tables_total": 3, "figures": 0,
                              "elapsed_seconds": 0}, messages)
        self.assertNotIn("UI-SOURCE-PROGRESS-FIGURES", done)
        self.assertNotIn("UI-SOURCE-PROGRESS-ELAPSED", done)
        real = progress_html({"state": "ready", "step_text": "UI-SOURCE-BUILD-READY", "figures": 2, "elapsed_seconds": 7},
                             messages)
        self.assertIn("UI-SOURCE-PROGRESS-FIGURES", real)
        self.assertIn("UI-SOURCE-PROGRESS-ELAPSED", real)

    def test_without_a_database_the_chat_says_so_without_command_line_words(self) -> None:
        from autorag.engine.config import ConfigService
        from autorag.ui.server import _answer_html

        for message_id in ("MSG-REP-CLI-need-source", "UI-SOURCE-NOT-CONNECTED"):
            answer = {"message_id": message_id, "text": ConfigService().get_message("MSG-REP-CLI-need-source")}
            admin = _answer_html("q", answer, ConfigService(), is_admin=True)
            user = _answer_html("q", answer, ConfigService())
            for html in (admin, user):
                self.assertIn("No data connected yet.", html)
                self.assertNotIn("--", html.split("turn-answer")[1].split("<details")[0])
            self.assertIn('href="/admin/sources"', admin)
            self.assertNotIn('href="/admin/sources"', user)
            self.assertIn("ask your administrator.", user)

    def test_connection_results_are_plain_and_never_include_raw_message(self) -> None:
        for code, key in (("AUTH", "UI-SOURCE-TEST-CREDENTIALS"), ("CONNECT", "UI-SOURCE-TEST-UNREACHABLE"),
                          ("TLS", "UI-SOURCE-TEST-CERTIFICATE"), ("WRITE", "UI-SOURCE-TEST-WRITE"),
                          ("ConnectorSecurityError", "UI-SOURCE-TEST-POLICY")):
            self.assertEqual(connection_result({"ok": False, "error_code": code, "message": "secret raw text"}), key)

    def test_connector_error_categories_do_not_return_driver_text(self) -> None:
        from autorag.engine.sql_connector import _connection_error_code

        self.assertEqual(_connection_error_code(RuntimeError("Login failed for user private")), "AUTHENTICATION_FAILED")
        self.assertEqual(_connection_error_code(RuntimeError("Cannot open database requested by the login")), "AUTHENTICATION_FAILED")
        self.assertEqual(_connection_error_code(RuntimeError("certificate verify failed")), "CERTIFICATE_VERIFY_FAILED")
        self.assertEqual(_connection_error_code(RuntimeError("server timed out")), "CONNECTION_FAILED")

    def test_build_state_escapes_all_values(self) -> None:
        html = build_page([], [], (), {"step": "<bad>", "reason": "<raw>"}, lambda key, **values: key)
        self.assertNotIn("<raw>", html)
        self.assertNotIn("<bad>", html)


class SourcesControllerTests(unittest.TestCase):
    def test_empty_pending_replacement_fails_instead_of_building_active_database(self) -> None:
        from pathlib import Path
        from unittest.mock import patch
        from autorag.ui.sources_pages import SourcesController

        service, store = Mock(), Mock()
        store.root = Path.cwd()
        store.active_generation.return_value = "last-good"
        store.coordination_lock.return_value = contextlib.nullcontext()
        service.engine_setting.return_value = 1
        service.load.return_value.get.side_effect = lambda key: (
            [{"id": "sales", "dialect": "sqlite", "database": "old.sqlite"}]
            if key == "sources.sql_connections" else ["orders"])
        with patch.object(SourcesController, "_read_state", return_value={}):
            controller = SourcesController(service, store=store)
        controller._state.update({"pending_source": {"connections": [], "selected_tables": ["orders"]},
                                  "source_change_pending": True})
        controller.pending_source_change = True
        with patch.object(controller, "_restore_previous", return_value=True), \
                patch.object(controller, "_write_state"), \
                patch("autorag.ui.sources_pages.kb.build_knowledge") as build:
            controller._run_build_locked()
        build.assert_not_called()
        self.assertEqual(controller._state["state"], "failed")
        self.assertTrue(controller.pending_source_change)

    def test_table_choice_notifies_reopen_only_when_the_active_choice_changes(self) -> None:
        from pathlib import Path
        from unittest.mock import patch
        from autorag.ui.sources_pages import SourcesController

        current = {"sources.sql_connections": [{"id": "sales", "dialect": "sqlite", "database": "sales.sqlite"}],
                   "sources.selected_tables": ["orders"]}
        service = Mock()
        service.engine_setting.return_value = 1
        loaded = Mock()
        loaded.get.side_effect = lambda key: current.get(key, [])
        service.load.return_value = loaded
        service.save.side_effect = lambda updates: current.update(
            {"sources.selected_tables": updates["sources"].get("selected_tables", current["sources.selected_tables"])})
        changed = Mock()
        with tempfile.TemporaryDirectory() as folder, patch("autorag.ui.sources_pages.app_sources.knowledge_source",
                                                             return_value=object()):
            store = Mock()
            store.coordination_lock.return_value = contextlib.nullcontext()
            store.root = Path(folder) / "store"
            store.active_generation.return_value = 1
            controller = SourcesController(service, on_published=changed, store=store, data_root=Path(folder))
            from autorag.engine.publish_state import PublishState
            state = PublishState(Path(folder) / "publish.json")
            self.assertTrue(state.publish({"ai_tested": True, "data_built_read": True, "step_4a": True,
                                           "update_succeeded": True, "user_with_rights": True}))
            controller.publish_state = state
            controller.save_tables(["orders"], "sales")
            changed.assert_not_called()
            self.assertTrue(state.is_open())
            controller.save_tables(["orders", "returns"], "sales")
            self.assertTrue(state.is_open())
            self.assertEqual(state.snapshot()["reopen_step"], "UI-PUBLISH-STEP-3")
            self.assertTrue(controller.pending_source_change)
            self.assertEqual(current["sources.selected_tables"], ["orders"])
            self.assertEqual(controller._state["pending_source"]["selected_tables"], ["orders", "returns"])
        changed.assert_not_called()

    def test_first_table_choice_is_saved_directly_before_a_generation_exists(self) -> None:
        from autorag.ui.sources_pages import SourcesController

        current = {"sources.sql_connections": [{"id": "sales", "dialect": "sqlite", "database": "sales.sqlite"}],
                   "sources.selected_tables": []}
        service = Mock()
        service.engine_setting.return_value = 1
        loaded = Mock()
        loaded.get.side_effect = lambda key: current.get(key, [])
        service.load.return_value = loaded
        service.save.side_effect = lambda updates: current.update(
            {"sources.selected_tables": updates["sources"].get("selected_tables", current["sources.selected_tables"])})
        controller = SourcesController(service)

        controller.save_tables(["orders"], "sales")

        service.save.assert_called_once_with({"sources": {"sql_connections": current["sources.sql_connections"],
                                                           "selected_tables": ["orders"]}})
        self.assertFalse(controller.pending_source_change)
        self.assertNotIn("pending_source", controller._state)

    def test_pdf_folder_preview_lists_only_pdfs_and_saved_choice_is_bound_to_that_folder(self) -> None:
        from pathlib import Path
        from autorag.ui.sources_pages import SourcesController

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "guide.pdf").write_bytes(b"pdf")
            (root / "notes.txt").write_text("skip", encoding="utf-8")
            service = Mock()
            service._path_allow_rules = None
            service.engine_setting.side_effect = lambda _group, key: (
                {"office_extensions": [".docx", ".pdf", ".xlsx"], "pdf_extension": ".pdf",
                 "file_kinds": [".pdf"], "code_kinds": []}.get(key, 10)
            )
            controller = SourcesController(service)
            preview = controller.preview_pdf_folder(str(root))
            # every file is listed with whether it can be read; only a readable one can be chosen
            self.assertEqual([(item["name"], item["supported"]) for item in preview["files"]],
                             [("guide.pdf", True), ("notes.txt", False)])
            self.assertEqual(preview["selected"], [])
            controller.save_pdf_selection(str(root), ["guide.pdf"])
            saved = controller.preview_pdf_folder(str(root))
            self.assertEqual(saved["selected"], ["guide.pdf"])
            with self.assertRaises(ValueError):
                controller.save_pdf_selection(str(root), ["notes.txt"])

    def test_one_time_upload_rejects_formats_outside_xlsx_and_csv(self) -> None:
        from autorag.ui.sources_pages import SourceOperationError, SourcesController

        service = Mock()
        service.engine_setting.return_value = 1024
        controller = SourcesController(service)
        with self.assertRaisesRegex(SourceOperationError, "UI-SOURCE-EXCEL-FORMAT-UNSUPPORTED"):
            controller.preview_excel("admin", "workbook.xlsm", b"content")

    def test_native_picker_timeout_keeps_the_single_window_lock_until_cancelled(self) -> None:
        import threading
        from autorag.ui.sources_pages import SourceOperationError, SourcesController

        release_picker = threading.Event()
        service = Mock()
        service.engine_setting.side_effect = lambda _group, key: {
            "excel_picker_timeout_seconds": 0, "excel_picker_buffer_chars": 32768,
        }[key]

        def blocked_picker() -> None:
            release_picker.wait()
            return None

        controller = SourcesController(service, open_file_dialog=blocked_picker)
        try:
            with self.assertRaisesRegex(SourceOperationError, "UI-SOURCE-EXCEL-PICKER-TIMEOUT"):
                controller.choose_excel_file("admin")
            with self.assertRaisesRegex(SourceOperationError, "UI-SOURCE-EXCEL-PICKER-BUSY"):
                controller.choose_excel_file("other-admin")
        finally:
            release_picker.set()

    def test_native_picker_path_is_previewed_and_cancel_leaves_state_untouched(self) -> None:
        import contextlib
        import sqlite3
        import tempfile
        from pathlib import Path
        from autorag.ui.sources_pages import SourceOperationError, SourcesController

        current = {"sources.sql_connections": [], "sources.selected_tables": []}
        service = Mock()
        service._path_allow_rules = None
        loaded = Mock()
        loaded.get.side_effect = lambda key: current.get(key, [])
        service.load.return_value = loaded
        service.engine_setting.side_effect = lambda group, key: ConfigService().engine_setting(group, key) if group in ("sensitive_floor", "discovery_catalog") else {
            "excel_max_file_bytes": 1024 * 1024, "excel_max_rows": 1000, "excel_max_columns": 20,
            "excel_preview_rows": 3, "excel_total_words": ["total"], "excel_managed_folder": "excel_sources", "connection_limit": 1,
            "excel_picker_timeout_seconds": 2, "excel_picker_buffer_chars": 32768,
        }[key]
        service.save.side_effect = lambda updates: current.update({
            "sources.sql_connections": updates["sources"]["sql_connections"],
            "sources.selected_tables": updates["sources"]["selected_tables"],
        })
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "selected.csv"
            source.write_text("name,amount\nA,12\n", encoding="utf-8")
            controller = SourcesController(service, probe=Mock(return_value={"ok": True, "error_code": ""}),
                data_root=Path(folder), open_file_dialog=Mock(return_value=str(source)))
            quoted = controller.preview_excel_path("admin", '"{}"'.format(source))
            self.assertEqual(quoted["file_name"], "selected.csv")
            preview = controller.choose_excel_file("admin")
            self.assertEqual(preview["file_name"], "selected.csv")
            self.assertEqual(controller._excel_pending[preview["pending_id"]]["original_path"], str(source.resolve()))
            before = controller.state()
            controller.open_file_dialog = Mock(return_value=None)
            self.assertIsNone(controller.choose_excel_file("admin"))
            self.assertEqual(controller.state(), before)
            saved = controller.confirm_excel("admin", {"pending_id": preview["pending_id"], "include_0": "1",
                "header_0": "1", "table_name_0": "selected", "type_0_0": "text", "type_0_1": "number"})  # nothing to replace yet
            from autorag.engine.app_sources import managed_workbook_status
            metadata = managed_workbook_status(Path(saved["database"]))
            self.assertEqual(metadata["original_path"], str(source.resolve()))
            self.assertNotIn(str(source), str(controller.state()))
            source.write_text("name,amount\nA,18\n", encoding="utf-8")
            changed = controller.preview_excel_path("admin", str(source))
            with self.assertRaisesRegex(SourceOperationError, "UI-SOURCE-EXCEL-REPLACE-REQUIRED"):
                controller.confirm_excel("admin", {"pending_id": changed["pending_id"], "include_0": "1",
                    "header_0": "1", "table_name_0": "selected", "type_0_0": "text", "type_0_1": "number"})
            refreshed = controller.confirm_excel("admin", {"pending_id": changed["pending_id"], "include_0": "1",
                "replace_source": "1", "header_0": "1", "table_name_0": "selected", "type_0_0": "text", "type_0_1": "number"})
            self.assertEqual(refreshed["database"], saved["database"])
            with contextlib.closing(sqlite3.connect(refreshed["database"])) as db:
                self.assertEqual(db.execute('SELECT SUM("amount") FROM "selected"').fetchone()[0], 18.0)
            controller._picker_lock.acquire()
            try:
                with self.assertRaisesRegex(SourceOperationError, "UI-SOURCE-EXCEL-PICKER-BUSY"):
                    controller.choose_excel_file("admin")
            finally:
                controller._picker_lock.release()

    def test_excel_upload_confirm_publishes_managed_sqlite_without_showing_its_path(self) -> None:
        import contextlib
        import sqlite3
        import tempfile
        from pathlib import Path
        from autorag.ui.sources_pages import SourcesController

        current = {"sources.sql_connections": [], "sources.selected_tables": []}
        service = Mock()
        service._path_allow_rules = None
        loaded = Mock()
        loaded.get.side_effect = lambda key: current.get(key, [])
        service.load.return_value = loaded
        service.engine_setting.side_effect = lambda group, key: ConfigService().engine_setting(group, key) if group in ("sensitive_floor", "discovery_catalog") else {
            "excel_max_file_bytes": 1024 * 1024, "excel_max_rows": 1000, "excel_max_columns": 20,
            "excel_preview_rows": 3, "excel_total_words": ["total"], "excel_managed_folder": "excel_sources", "connection_limit": 1,
        }[key]
        service.save.side_effect = lambda updates: current.update({
            "sources.sql_connections": updates["sources"]["sql_connections"],
            "sources.selected_tables": updates["sources"]["selected_tables"],
        })
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            controller = SourcesController(service, probe=Mock(return_value={"ok": True, "error_code": ""}),
                                           data_root=root)
            proposal = controller.preview_excel("admin", "sales.csv", b"name,amount\nA,12\n")
            saved = controller.confirm_excel("admin", {"pending_id": proposal["pending_id"], "replace_source": "1", "include_0": "1",
                "header_0": "1", "table_name_0": "sales", "type_0_0": "text", "type_0_1": "number"})
            database = Path(saved["database"])
            self.assertTrue(database.is_file())
            self.assertNotIn(str(root), str(controller.state()))
            with contextlib.closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute('SELECT "amount" FROM "sales"').fetchone()[0], 12.0)

    def test_failed_excel_replacement_keeps_sql_settings_and_saved_password(self) -> None:
        from pathlib import Path
        from autorag.ui.sources_pages import SourceOperationError, SourcesController

        old = {"id": "sales", "name": "Sales", "dialect": "sql_server", "server": "db", "database": "sales",
               "username": "reader", "credential_id": "saved-sales"}
        current = {"sources.sql_connections": [old], "sources.selected_tables": ["sales/orders"]}
        service, vault, probe = Mock(), Mock(), Mock(return_value={"ok": False, "error_code": "CONNECT"})
        loaded = Mock()
        loaded.get.side_effect = lambda key: current.get(key, [])
        service.load.return_value = loaded
        service._path_allow_rules = None
        service.engine_setting.side_effect = lambda group, key: ConfigService().engine_setting(group, key) if group in (
            "sensitive_floor", "discovery_catalog") else {
                "excel_max_file_bytes": 1024 * 1024, "excel_max_rows": 1000, "excel_max_columns": 20,
                "excel_preview_rows": 3, "excel_total_words": ["total"], "excel_managed_folder": "excel_sources",
                "connection_limit": 1,
            }[key]
        with tempfile.TemporaryDirectory() as folder:
            controller = SourcesController(service, vault=vault, probe=probe, data_root=Path(folder))
            proposal = controller.preview_excel("admin", "sales.csv", b"name,amount\nA,12\n")
            with self.assertRaises(SourceOperationError):
                controller.confirm_excel("admin", {"pending_id": proposal["pending_id"], "replace_source": "1",
                    "include_0": "1", "header_0": "1", "table_name_0": "sales",
                    "type_0_0": "text", "type_0_1": "number"})
        self.assertEqual(current["sources.sql_connections"], [old])
        self.assertEqual(current["sources.selected_tables"], ["sales/orders"])
        service.save.assert_not_called()
        vault.delete_password.assert_not_called()

    def test_refusal_codes_are_specific_and_failure_logging_has_no_connection_values(self) -> None:
        from autorag.ui.sources_pages import SourceOperationError, safe_failure_log_record

        error = SourceOperationError("UI-SOURCE-PW-MISSING", RuntimeError("driver included private server and password"))
        record = safe_failure_log_record(error)
        self.assertEqual(record["reason"], "UI-SOURCE-PW-MISSING")
        self.assertEqual(record["error_type"], "RuntimeError")
        self.assertNotIn("private", str(record))

    def test_search_does_not_save_or_change_the_connected_source_choice(self) -> None:
        from autorag.ui.sources_pages import SourcesController

        service = Mock()
        service.engine_setting.return_value = 1
        current = {"sources.sql_connections": [{"id": "first"}], "sources.selected_tables": ["a"]}
        loaded = Mock()
        loaded.get.side_effect = lambda key: current[key]
        service.load.return_value = loaded
        controller = SourcesController(service)
        controller._state["table_choices"] = {"first": ["a"]}
        controller.list_tables = lambda _ident: [{"name": "a", "columns": 2}, {"name": "b", "columns": 3}]
        self.assertEqual(controller.selected_for("first"), ["a"])
        preview = controller.preview_tables("first", "order", page=0)
        self.assertEqual(preview["tables"], [])
        self.assertEqual(preview["selected"], {"a"})
        service.save.assert_not_called()

    def test_sqlite_source_path_inside_application_data_is_rejected(self) -> None:
        from autorag.engine.config import ConfigService
        from autorag.ui.sources_pages import SourcesController

        with tempfile.TemporaryDirectory() as tmp:
            root = __import__("pathlib").Path(tmp)
            controller = SourcesController(ConfigService(), data_root=root, protected_roots=(root / "auth", root / "audit"))
            with self.assertRaises(ValueError):
                controller.validate_sqlite_path(root / "auth" / "auth_acl.sqlite")

    def test_sqlite_protected_paths_are_rejected_for_all_protected_roots_and_aliases(self) -> None:
        from pathlib import Path
        from autorag.engine.config import ConfigService
        from autorag.ui.sources_pages import SourcesController

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            outside = Path(tmp) / "outside"
            root.mkdir()
            outside.mkdir()
            paths = [outside / "users.sqlite", outside / "store.sqlite", outside / "audit.sqlite", outside / "app.log",
                     root / ".." / "outside" / "users.sqlite", outside / "USERS.SQLITE"]
            for path in paths:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch(exist_ok=True)
            alias = root / "linked"
            try:
                alias.symlink_to(outside, target_is_directory=True)
            except OSError:
                self.skipTest("This Windows account cannot create a directory symlink")
            controller = SourcesController(ConfigService(), data_root=root,
                                           protected_roots=(outside / "users.sqlite", outside / "store.sqlite",
                                                            outside / "audit.sqlite", outside / "app.log"))
            for path in (*paths, alias / "users.sqlite"):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    controller.validate_sqlite_path(path)

    def test_sqlserver_catalog_uses_one_grouped_columns_query(self) -> None:
        from autorag.ui.sources_pages import SourcesController
        from autorag.engine.sql_connector import ConnectionStatus

        service = Mock()
        service.engine_setting.side_effect = lambda group, key: (1 if key == "connection_limit" else
                                                                 3 if key == "catalog_page_rows" else "U")
        connector = Mock()
        connector.test_connection.return_value = ConnectionStatus(True, "sql_server", True, True, "ok")
        connector.execute_query.side_effect = [
            [{"oid": 1, "sch": "dbo", "nm": "one", "typ": "U", "columns": 2},
             {"oid": 2, "sch": "dbo", "nm": "two", "typ": "U", "columns": 3}],
            [],
        ]
        controller = SourcesController(service)
        controller._configured_connections = lambda: [{"id": "sales", "dialect": "sql_server"}]
        controller._connections = lambda: [{"id": "sales", "dialect": "sql_server"}]
        controller._connector = lambda _entry: connector
        self.assertEqual([row["columns"] for row in controller.list_tables("sales")], [2, 3])
        self.assertEqual(connector.execute_query.call_count, 1)

    def test_connections_use_a_standin_vault_and_delete_only_own_secret(self) -> None:
        from autorag.ui.sources_pages import SourcesController

        service, vault, probe = Mock(), Mock(), Mock(return_value={"ok": True, "error_code": None})
        current = {"sources.sql_connections": [], "sources.selected_tables": []}
        loaded = Mock()
        loaded.get.side_effect = lambda key: current[key]
        service.load.return_value = loaded
        service.engine_setting.side_effect = lambda group, key: (1 if key == "connection_limit" else
                                                                 "test-source-service")
        service.save.side_effect = lambda updates: current.update({
            "sources.sql_connections": updates["sources"].get("sql_connections", current["sources.sql_connections"]),
            "sources.selected_tables": updates["sources"].get("selected_tables", current["sources.selected_tables"]),
        })
        controller = SourcesController(service, vault=vault, probe=probe)
        values = {"name": "Sales", "dialect": "sql_server", "server": "127.0.0.1",
                  "database": "sales", "username": "reporter", "password": ENTERED_WORD}
        controller.test_connection(values)
        saved = controller.save_connection(values)
        self.assertEqual(saved["id"], "sales")
        self.assertNotIn("password", saved)
        self.assertNotIn("password", current["sources.sql_connections"][0])
        vault.set_password.assert_called_once()
        first_vault_key = saved["credential_id"]
        changed = {"id": "sales", "name": "Sales", "dialect": "sql_server", "server": "127.0.0.1",
                   "database": "sales", "username": "reporter", "password": REPLACED_WORD}
        controller.test_connection(changed)
        updated = controller.save_connection(changed)
        self.assertNotEqual(updated["credential_id"], first_vault_key)
        self.assertEqual(vault.delete_password.call_args_list[0].args[0], controller._vault_service(first_vault_key))
        self.assertEqual(vault.set_password.call_count, 2)
        controller.remove_connection("sales")
        self.assertEqual(vault.delete_password.call_count, 2)

    def test_a_password_too_long_for_windows_is_explained_and_nothing_is_half_saved(self) -> None:
        from win32ctypes.pywin32 import pywintypes
        from autorag.ui.sources_pages import SourceOperationError, SourcesController

        service, vault, probe = Mock(), Mock(), Mock(return_value={"ok": True, "error_code": ""})
        service.engine_setting.return_value = 1
        old = {"id": "sales", "name": "Sales", "dialect": "sql_server", "server": "127.0.0.1", "database": "sales",
               "username": "reporter", "credential_id": "kept"}
        loaded = Mock()
        loaded.get.side_effect = lambda key: {"sources.sql_connections": [old]}.get(key, [])
        service.load.return_value = loaded
        vault.set_password.side_effect = pywintypes.error(1783, "CredWrite", "The stub received bad data.")
        controller = SourcesController(service, vault=vault, probe=probe)
        values = {"id": "sales", "name": "Sales", "dialect": "sql_server", "server": "127.0.0.1",
                  "database": "sales", "username": "reporter", "password": LONG_WORD}
        with self.assertNoLogs("autorag.ui.sources", level="DEBUG"), self.assertRaises(SourceOperationError) as caught:
            controller.test_and_save(values)
        self.assertEqual(caught.exception.message_id, "UI-SOURCE-PW-TOO-LONG")
        self.assertNotIn(LONG_WORD, str(caught.exception))
        service.save.assert_not_called()
        vault.delete_password.assert_not_called()

    def test_a_full_windows_password_store_is_said_in_plain_words(self) -> None:
        from autorag.engine.config import ConfigService
        from autorag.ui.sources_pages import SourceOperationError, SourcesController

        class Full(OSError):
            winerror = 8  # what CredWrite answers when the store takes nothing more

        service, vault, probe = Mock(), Mock(), Mock(return_value={"ok": True, "error_code": ""})
        service.engine_setting.return_value = 1
        loaded = Mock()
        loaded.get.side_effect = lambda key: []
        service.load.return_value = loaded
        vault.set_password.side_effect = Full("CredWrite")
        controller = SourcesController(service, vault=vault, probe=probe)
        values = {"name": "Sales", "dialect": "sql_server", "server": "127.0.0.1", "database": "sales",
                  "username": "reporter", "password": LONG_WORD}
        with self.assertRaises(SourceOperationError) as caught:
            controller.test_and_save(values)
        self.assertEqual(caught.exception.message_id, "UI-SOURCE-PW-STORE-FAILED")
        self.assertIn("Windows Credential Manager", ConfigService().get_message(caught.exception.message_id))
        service.save.assert_not_called()
        vault.delete_password.assert_not_called()

    def test_starting_a_build_keeps_the_connection_checks_and_table_choices(self) -> None:
        from autorag.ui.sources_pages import SourceOperationError, SourcesController

        service = ConfigService()
        controller = SourcesController(service)
        controller._state = {"connection_checks": {"sales": {"ok": True}}, "table_choices": {"sales": ["a"]}}
        with self.assertRaises(SourceOperationError) as caught:
            controller.start_build("admin")
        self.assertEqual(caught.exception.message_id, "UI-SOURCE-STORAGE-CONSENT-REQUIRED")
        controller.confirm_local_storage("admin")
        controller._run_build = controller._run_lock.release
        controller.start_build("admin")
        self.assertEqual(controller.state()["connection_checks"], {"sales": {"ok": True}})
        self.assertEqual(controller.state()["table_choices"], {"sales": ["a"]})
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            existing_store = Mock(root=Path(folder))
            existing_store.active_generation.return_value = 8
            existing_store.coordination_lock.return_value = __import__("contextlib").nullcontext()
            existing = SourcesController(service, store=existing_store, data_root=folder)
            with self.assertRaises(SourceOperationError) as missing_yes:
                existing.start_build("admin")
            self.assertEqual(missing_yes.exception.message_id, "UI-SOURCE-STORAGE-CONSENT-REQUIRED")
            existing.confirm_local_storage("admin")
            existing._run_build = existing._run_lock.release
            existing.start_build("admin")
            self.assertIs(existing.state()["local_storage_consent"], True)

    def test_local_storage_consent_is_saved_once_and_survives_controller_restart(self) -> None:
        from pathlib import Path
        from autorag.ui.sources_pages import SourcesController

        with tempfile.TemporaryDirectory() as folder:
            import contextlib
            store = Mock(root=Path(folder))
            store.coordination_lock.return_value = contextlib.nullcontext()
            controller = SourcesController(Mock(), store=store)
            controller.confirm_local_storage("ada")
            first = controller.state()
            controller.confirm_local_storage("bob")
            restarted = SourcesController(Mock(), store=store).state()
        self.assertIs(first["local_storage_consent"], True)
        self.assertEqual(first["local_storage_consent_by"], "ada")
        self.assertEqual(restarted["local_storage_consent_at"], first["local_storage_consent_at"])
        self.assertEqual(restarted["local_storage_consent_by"], "ada")

    def test_save_requires_a_successful_test_of_the_same_values(self) -> None:
        from autorag.ui.sources_pages import SourcesController

        service, vault, probe = Mock(), Mock(), Mock(return_value={"ok": False, "error_code": "CONNECT"})
        service.engine_setting.return_value = 1
        loaded = Mock()
        loaded.get.return_value = []
        service.load.return_value = loaded
        controller = SourcesController(service, vault=vault, probe=probe)
        result = controller.test_connection({"name": "Sales", "dialect": "sql_server", "server": "127.0.0.1",
                                             "database": "sales", "username": "reporter", "password": ENTERED_WORD})
        self.assertFalse(result["ok"])
        with self.assertRaises(ValueError):
            controller.save_connection({"name": "Sales", "dialect": "sql_server", "server": "127.0.0.1",
                                        "database": "sales", "username": "reporter", "password": ENTERED_WORD})
        vault.set_password.assert_not_called()

    def test_empty_table_choice_is_saved_as_no_tables_not_as_the_default_all_tables(self) -> None:
        from autorag.engine.app_sources import NO_TABLES_SELECTED
        from autorag.ui.sources_pages import SourcesController

        service = Mock()
        service.engine_setting.return_value = 1
        loaded = Mock()
        loaded.get.return_value = []
        service.load.return_value = loaded
        controller = SourcesController(service)
        controller.save_tables(())
        self.assertEqual(controller.state()["table_choices"][""], [])
        service.save.assert_not_called()

    def test_failed_build_can_restore_the_last_complete_generation(self) -> None:
        from autorag.ui.sources_pages import SourcesController

        store = Mock()
        store.active_generation.return_value = 8
        controller = SourcesController(Mock())
        controller.store = store
        self.assertTrue(controller._restore_previous(4))
        store.activate.assert_called_once_with(4)

    def test_build_state_recovers_any_running_step_after_restart(self) -> None:
        import contextlib
        from pathlib import Path
        from autorag.engine import knowledge_build
        from autorag.ui.sources_pages import SourcesController

        for step in knowledge_build.STEPS:
            with self.subTest(step=step), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                store = Mock(root=root)
                store.active_generation.return_value = 8
                store.coordination_lock.return_value = contextlib.nullcontext()
                (root / knowledge_build.BUILD_STATE_FILE).write_text(
                    '{"state":"running","step":"' + step + '","previous_generation":4}', encoding="utf-8")
                controller = SourcesController(Mock(), store=store)
                self.assertEqual(controller.state().get("state"), "stopped")
                self.assertNotEqual(controller.state().get("step"), step)

    def test_stop_requested_after_publication_reports_ready(self) -> None:
        from types import SimpleNamespace
        import contextlib
        from unittest.mock import patch
        from autorag.ui.sources_pages import SourcesController

        service = Mock()
        cfg = __import__("autorag.engine.config", fromlist=["ConfigService"]).ConfigService().load()
        service.load.return_value = cfg
        service.engine_setting.side_effect = lambda group, key: 1 if key == "connection_limit" else "test"
        with tempfile.TemporaryDirectory() as tmp:
            store = Mock(root=__import__("pathlib").Path(tmp))
            store.active_generation.return_value = 5
            store.coordination_lock.return_value = contextlib.nullcontext()
            controller = SourcesController(service, store=store, on_published=lambda _source, _generation: controller.request_stop())
            controller._configured_connections = lambda: [{"id": "sales", "dialect": "sqlite"}]
            controller._state = {"state": "running", "step": "publish", "previous_generation": 5, "started_by": "admin"}
            controller.list_tables = lambda _ident: []
            result = SimpleNamespace(snapshot=SimpleNamespace(tables=[SimpleNamespace(row_count=12)]),
                                     proof=SimpleNamespace(readable=[], bound=[]))
            with patch("autorag.ui.sources_pages.app_sources.knowledge_source", return_value=Mock()), \
                    patch("autorag.ui.sources_pages.kb.build_knowledge", return_value=result):
                controller._run_build_locked()
            self.assertEqual(controller.state()["state"], "ready")
            self.assertEqual(controller.state()["step_text"], "UI-SOURCE-BUILD-READY")
            self.assertEqual(controller.state()["rows"], 12)
            self.assertTrue(controller.state()["last_reading_at"])

    def test_connection_change_only_reconnects_when_database_identity_is_unchanged(self) -> None:
        from autorag.ui.sources_pages import SourcesController

        controller = SourcesController(Mock(), on_published=Mock(), on_unavailable=Mock())
        self.assertTrue(controller.same_database({"dialect": "sql_server", "server": "db", "database": "sales"},
                                                 {"dialect": "sql_server", "server": "db", "database": "sales",
                                                  "name": "Renamed", "password": "new", "tls_cafile": "cert"}))
        self.assertFalse(controller.same_database({"dialect": "sql_server", "server": "db", "database": "sales"},
                                                  {"dialect": "sqlite", "server": "local", "database": "other.db"}))

    def test_same_database_edit_reconnects_without_build_but_endpoint_edit_disconnects(self) -> None:
        from unittest.mock import patch
        from autorag.ui import sources_pages
        from autorag.ui.sources_pages import SourcesController

        current = {"sources.sql_connections": [{"id": "sales", "name": "Sales", "dialect": "sql_server",
                                                  "server": "db", "database": "sales", "username": "reader",
                                                  "credential_id": "old"}], "sources.selected_tables": ["orders"],
                   "sources.sql_server_enabled": True, "sources.python_tds_enabled": True}
        service, vault = Mock(), Mock()
        loaded = Mock()
        loaded.get.side_effect = lambda key: current[key]
        service.load.return_value = loaded
        service.engine_setting.side_effect = lambda group, key: (1 if key == "connection_limit" else
                                                                 "test-service")
        service.save.side_effect = lambda updates: current.update({
            "sources.sql_connections": updates["sources"].get("sql_connections", current["sources.sql_connections"]),
            "sources.selected_tables": updates["sources"].get("selected_tables", current["sources.selected_tables"]),
        })
        published, unavailable, source = Mock(), Mock(), Mock()
        store = Mock()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store.root = folder.name
        store.active_generation.return_value = 1
        store.coordination_lock.return_value = contextlib.nullcontext()
        controller = SourcesController(service, vault=vault, probe=Mock(return_value={"ok": True}), store=store,
                                       on_published=published, on_unavailable=unavailable)
        controller._state["tables_saved"] = True
        values = {"id": "sales", "name": "Sales renamed", "dialect": "sql_server", "server": "db",
                  "database": "sales", "username": "reader", "password": CHANGED_WORD, "tls_cafile": "cert"}
        with patch.object(sources_pages.app_sources, "knowledge_source", return_value=source):
            controller.test_and_save(values)
            published.assert_called_once_with(source, 1)
            unavailable.assert_not_called()
            unchanged = dict(values, name="Sales renamed", password="")
            controller.test_and_save(unchanged)
            published.assert_called_once_with(source, 1)
            unavailable.assert_not_called()
            self.assertFalse(controller.pending_source_change)
            values["database"] = "other"
            controller.test_and_save(values)
        unavailable.assert_not_called()
        self.assertTrue(controller.pending_source_change)
        self.assertFalse(controller._state["tables_saved"])
        self.assertEqual(current["sources.sql_connections"][0]["database"], "sales")
        self.assertEqual(controller._state["pending_source"]["connections"][0]["database"], "other")

    def test_pending_source_is_persisted_for_restart_without_replacing_active_settings(self) -> None:
        from contextlib import nullcontext
        from pathlib import Path
        from unittest.mock import patch
        from autorag.ui.sources_pages import SourcesController

        with tempfile.TemporaryDirectory() as folder, patch("autorag.ui.sources_pages.kb.recover_interrupted_build"):
            root = Path(folder)
            old, new = root / "old.sqlite", root / "new.sqlite"
            for path, amount in ((old, 10), (new, 90)):
                with contextlib.closing(sqlite3.connect(path)) as db, db:
                    db.execute("CREATE TABLE facts (amount INTEGER)")
                    db.execute("INSERT INTO facts VALUES (?)", (amount,))
            current = {"sources.sql_connections": [{"id": "facts", "name": "Facts", "dialect": "sqlite",
                                                     "server": "local", "database": str(old),
                                                     "password": "old-secret"}],
                       "sources.selected_tables": ["facts"]}
            service, store = Mock(), Mock()
            store.root = root / "store"
            store.root.mkdir()
            store.coordination_lock.return_value = nullcontext()
            service.load.return_value.get.side_effect = lambda key: current.get(key, [])
            service.engine_setting.side_effect = lambda group, key: 1 if key == "connection_limit" else "test-service"
            service.save.side_effect = lambda updates: current.update({
                "sources.sql_connections": updates["sources"].get("sql_connections", current["sources.sql_connections"]),
                "sources.selected_tables": updates["sources"].get("selected_tables", current["sources.selected_tables"])})
            controller = SourcesController(service, store=store, probe=Mock(return_value={"ok": True}), data_root=root)
            with patch.object(controller, "validate_sqlite_path", side_effect=lambda value: Path(value)):
                controller.test_and_save({"id": "facts", "name": "Facts", "dialect": "sqlite", "database": str(new)})
                restarted = SourcesController(service, store=store, data_root=root)
            with contextlib.closing(sqlite3.connect(current["sources.sql_connections"][0]["database"])) as db, db:
                self.assertEqual(db.execute("SELECT SUM(amount) FROM facts").fetchone()[0], 10)
            self.assertEqual(current["sources.sql_connections"][0]["password"], "old-secret")
            self.assertTrue(restarted.pending_source_change)
            self.assertEqual(restarted._state["pending_source"]["connections"][0]["database"], str(new))
            self.assertNotIn("old-secret", json.dumps(restarted._state["pending_source"]))


class SourcesAdminRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        from autorag.tests.test_app6_integrated import _PASSWORD
        from autorag.tests.test_app8_admin_users import AdminWorld
        from autorag.ui.server import create_app

        self.world = AdminWorld(self, confirmed=False)
        self.world.app.auth.create_user("bob", _PASSWORD, roles=("admin",), must_change=False)
        self.controller = __import__("autorag.ui.sources_pages", fromlist=["SourcesController"]).SourcesController(
            self.world.app.svc, probe=Mock(return_value={"ok": True}), store=self.world.app.store)
        _gate, _entry, answers = self.world.app.parts()
        app = create_app(self.world.app.svc, self.world.app.auth, self.world.app.auth.codec, answers,
                         admin=self.world.knowledge, sources=self.controller)
        app.state.bound_port = 8000
        self.world.web = app

    def _sql_server_on(self) -> None:
        """The admin's switch: SQL Server connections are off in a fresh installation."""
        from autorag.engine.app_sources import sql_switch_updates

        self.world.app.svc.save(sql_switch_updates(self.world.app.svc, True))

    def _shown(self, key: str) -> str:
        """The text as the page shows it."""
        from html import escape
        from autorag.ui.server import _text

        return escape(_text(self.world.app.svc, key))

    def test_urlencoded_excel_upload_and_confirmation_keep_the_local_path_private(self) -> None:
        import base64
        from autorag.tests.test_app8_admin_users import _POST

        admin = self.world.signed_in("ada")
        payload = base64.b64encode(b"name,amount\nA,12\n").decode("ascii")
        preview = self.world.post(admin, "/admin/sources/excel/preview",
                                  {"workbook_name": "sales.csv", "workbook_data": payload}, _POST)
        self.assertEqual(preview.status_code, 200)
        self.assertIn("sales.csv", preview.text)
        self.assertNotIn(str(self.controller.data_root), preview.text)
        pending_id = self.controller.state()["excel_preview"]["pending_id"]
        before = self.world.app.svc.load().get("sources.sql_connections")
        refused = self.world.post(admin, "/admin/sources/excel/confirm", {"pending_id": pending_id,
            "include_0": "1", "header_0": "1", "table_name_0": "sales",
            "type_0_0": "text", "type_0_1": "number"}, _POST)
        self.assertEqual(refused.status_code, 200)
        self.assertIn(self._shown("UI-SOURCE-EXCEL-REPLACE-REQUIRED"), refused.text)
        self.assertEqual(self.world.app.svc.load().get("sources.sql_connections"), before)
        saved = self.world.post(admin, "/admin/sources/excel/confirm", {"pending_id": pending_id,
            "include_0": "1", "header_0": "1", "table_name_0": "sales",
            "type_0_0": "text", "type_0_1": "number", "replace_source": "1"}, _POST)
        self.assertEqual(saved.status_code, 303)
        self.assertEqual(saved.headers.get("location"), "/admin/sources")
        page = admin.get(saved.headers["location"], headers=_POST)
        self.assertIn(self._shown("UI-SOURCE-SAVE-TABLES"), page.text)
        chosen = self.world.post(admin, "/admin/sources/choice", {"id": self.controller.active_id(),
            "visible:sales": "1", "chosen:sales": "1"}, _POST)
        self.assertEqual(chosen.status_code, 303)
        page = admin.get(chosen.headers["location"], headers=_POST)
        self.assertIn(self._shown("UI-SOURCE-GO-BUILD"), page.text)
        self.assertIn('href="/admin/data"', page.text)
        self.assertNotIn(str(self.controller.data_root), page.text)

    def test_a_failed_file_window_stays_on_the_excel_page(self) -> None:
        from autorag.tests.test_app8_admin_users import _POST

        def broken() -> str:
            raise TypeError("window")

        self.controller.open_file_dialog = broken
        admin = self.world.signed_in("ada")
        page = self.world.post(admin, "/admin/sources/excel/pick", {}, _POST)
        self.assertEqual(page.status_code, 200)
        self.assertIn(self._shown("UI-SOURCE-EXCEL-UNAVAILABLE"), page.text)
        self.assertIn('id="excel-upload-form"', page.text)
        self.assertLess(admin.get("/admin/users", headers=_POST).text.index('action="/admin/roles/create"'),
                        admin.get("/admin/users", headers=_POST).text.index('action="/admin/users/create"'))

    def test_every_sources_route_uses_the_admin_and_origin_guard(self) -> None:
        from autorag.tests.test_app8_admin_users import _EVIL, _HOST, _POST

        anonymous = self.world.client()
        self.assertEqual(anonymous.get("/admin/sources", headers=_HOST).headers.get("location"), "/login")
        user = self.world.signed_in("ann")
        self.assertEqual(user.get("/admin/sources", headers=_HOST).status_code, 403)
        self.assertEqual(self.world.post(user, "/admin/sources/storage-consent", {}, _POST).status_code, 403)
        other = self.world.signed_in("ada", computer="10.0.0.9")
        self.assertEqual(other.get("/admin/sources", headers=_HOST).status_code, 403)
        admin = self.world.signed_in("ada")
        page = admin.get("/admin/sources", headers=_HOST)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(self.world.post(admin, "/admin/sources/connect", {"name": "Sales", "dialect": "sql_server",
                                                                       "server": "127.0.0.1", "database": "sales",
                                                                       "username": "reader", "password": UNSHOWN_WORD},
                                         _EVIL).status_code, 403)
        self.assertNotIn("never-render-me", page.text)

    def test_step_two_and_three_pages_open_directly_only_for_an_administrator(self) -> None:
        from autorag.tests.test_app8_admin_users import _HOST

        admin = self.world.signed_in("ada")
        user = self.world.signed_in("ann")
        for path in ("/admin/sources", "/admin/data", "/admin/understood"):
            with self.subTest(path=path):
                page = admin.get(path, headers=_HOST)
                self.assertEqual(page.status_code, 200, page.text)
                self.assertNotIn("This page does not exist", page.text)
                self.assertEqual(user.get(path, headers=_HOST).status_code, 403)

    def test_first_build_requires_and_records_one_explicit_storage_yes(self) -> None:
        import sqlite3
        from pathlib import Path
        from unittest.mock import patch
        from autorag.tests.test_app8_admin_users import _POST

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = Path(folder.name) / "sales.sqlite"
        with contextlib.closing(sqlite3.connect(database)) as conn, conn:
            conn.execute("CREATE TABLE sales (sale_id INTEGER PRIMARY KEY, amount INTEGER)")
        conn.close()
        current = self.controller._configured_connections()
        entry_id = str(current[0].get("id") or "") if current else ""
        entry = self.controller.test_and_save({"id": entry_id, "name": "Sales", "dialect": "sqlite", "database": str(database)})
        self.controller.save_visible_choice(entry["id"], ["sales"], ["sales"])
        admin = self.world.signed_in("ada")
        page = admin.get("/admin/data", headers=_POST)
        consent = self._shown("UI-SOURCE-STORAGE-CONSENT")
        self.assertIn(consent, page.text)
        self.assertIn('action="/admin/sources/storage-consent"', page.text)
        self.assertNotIn('action="/admin/sources/build"', page.text)
        self.assertNotIn('action="/admin/sources/storage-consent"', admin.get("/admin/sources", headers=_POST).text)
        refused = self.world.post(admin, "/admin/sources/build", {}, _POST)
        self.assertIn(self._shown("UI-SOURCE-STORAGE-CONSENT-REQUIRED"), refused.text)
        self.assertNotEqual(self.controller.state().get("state"), "running")
        with patch.object(self.controller, "start_build") as start:
            accepted = self.world.post(admin, "/admin/sources/storage-consent", {}, _POST)
        self.assertEqual(accepted.status_code, 303)
        start.assert_called_once_with("ada")
        saved = self.controller.state()
        self.assertIs(saved["local_storage_consent"], True)
        self.assertEqual(saved["local_storage_consent_by"], "ada")
        reopened = admin.get("/admin/data", headers=_POST)
        self.assertNotIn(consent, reopened.text)
        self.assertIn('action="/admin/sources/build"', reopened.text)

    def test_saving_table_choices_opens_build_step_with_a_saved_result(self) -> None:
        import sqlite3
        from pathlib import Path
        from autorag.tests.test_app8_admin_users import _POST

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = Path(folder.name) / "orders.sqlite"
        with contextlib.closing(sqlite3.connect(database)) as conn, conn:
            conn.execute("CREATE TABLE orders (order_id INTEGER PRIMARY KEY)")
        conn.close()
        current = self.controller._configured_connections()
        entry_id = str(current[0].get("id") or "") if current else ""
        entry = self.controller.test_and_save({"id": entry_id, "name": "Orders", "dialect": "sqlite", "database": str(database)})
        admin = self.world.signed_in("ada")
        before_choice = admin.get("/admin/sources", headers=_POST)
        self.assertNotIn(self._shown("UI-SOURCE-TABLES-DONE"), before_choice.text)
        self.assertIn(self._shown("UI-SOURCE-SAVE-TABLES"), before_choice.text)
        result = self.world.post(admin, "/admin/sources/choice",
                                 {"id": entry["id"], "visible:orders": "1", "chosen:orders": "1"}, _POST)
        self.assertEqual(result.status_code, 303)
        self.assertEqual(result.headers.get("location"), "/admin/sources")
        step_three = admin.get(result.headers["location"], headers=_POST)
        self.assertIn(self._shown("UI-SOURCE-TABLES-DONE"), step_three.text)
        self.assertIn(self._shown("UI-SOURCE-GO-BUILD"), step_three.text)
        self.assertEqual(step_three.text.count('class="button-link source-primary"'), 1)
        self.assertNotIn(self._shown("UI-SOURCE-SAVE-TABLES"), step_three.text)

    def test_every_table_is_ticked_until_a_choice_is_saved_and_a_saved_none_stays_none(self) -> None:
        import sqlite3
        from pathlib import Path
        from autorag.tests.test_app8_admin_users import _POST

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = Path(folder.name) / "orders.sqlite"
        with contextlib.closing(sqlite3.connect(database)) as conn, conn:
            conn.execute("CREATE TABLE orders (order_id INTEGER PRIMARY KEY)")
            conn.execute("CREATE TABLE returns (return_id INTEGER PRIMARY KEY)")
        conn.close()
        current = self.controller._configured_connections()
        entry_id = str(current[0].get("id") or "") if current else ""
        entry = self.controller.test_and_save({"id": entry_id, "name": "Orders", "dialect": "sqlite", "database": str(database)})
        admin = self.world.signed_in("ada")
        ticked = 'value="1" checked><span>'
        self.assertEqual(admin.get("/admin/sources", headers=_POST).text.count(ticked), 2)
        self.assertNotIn(ticked, admin.get("/admin/sources?select=none", headers=_POST).text)
        # a table that was not on the shown page keeps its tick
        self.assertEqual(self.controller.save_visible_choice(entry["id"], ["orders"], ["orders"]), 2)
        self.controller.save_visible_choice(entry["id"], ["orders", "returns"], [])
        self.assertEqual(self.controller.preview_tables(entry["id"])["chosen_count"], 0)

    def test_the_change_link_of_saved_tables_opens_the_choice_with_its_button(self) -> None:
        import re
        import sqlite3
        from html import unescape
        from pathlib import Path
        from autorag.tests.test_app8_admin_users import _POST

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = Path(folder.name) / "orders.sqlite"
        with contextlib.closing(sqlite3.connect(database)) as conn, conn:
            conn.execute("CREATE TABLE orders (order_id INTEGER PRIMARY KEY)")
        current = self.controller._configured_connections()
        entry_id = str(current[0].get("id") or "") if current else ""
        entry = self.controller.test_and_save({"id": entry_id, "name": "Orders", "dialect": "sqlite", "database": str(database)})
        self.controller.save_tables(["orders"], entry["id"])
        admin = self.world.signed_in("ada")
        done = admin.get("/admin/sources", headers=_POST).text
        link = re.search(r'href="([^"]*edit_tables=1[^"]*)"', done)
        self.assertIsNotNone(link)
        opened = admin.get(unescape(link.group(1)).split("#")[0], headers=_POST).text
        self.assertIn('action="/admin/sources/choice"', opened)
        self.assertIn(self._shown("UI-SOURCE-SAVE-TABLES"), opened)

    def test_publish_route_checks_prerequisites_and_persists_only_success(self) -> None:
        from autorag.engine.publish_state import PublishState
        from autorag.tests.test_app8_admin_users import _POST
        from autorag.ui.server import create_app

        state = PublishState(self.world.app.root / "publish.json")
        facts = {"ai_tested": True, "data_built_read": True, "step_4a": False,
                 "update_succeeded": True, "user_with_rights": True}
        _gate, _entry, answers = self.world.app.parts()
        self.world.web = create_app(self.world.app.svc, self.world.app.auth, self.world.app.auth.codec, answers,
                                    admin=self.world.knowledge, publish_state=state,
                                    publish_readiness=lambda: facts)
        self.world.web.state.bound_port = 8000
        admin = self.world.signed_in("ada")
        status = admin.get("/admin/publish/state", headers=_POST)
        self.assertEqual(status.status_code, 200)
        self.assertFalse(status.json()["published"])
        refused = self.world.post(admin, "/admin/publish", {}, _POST)
        self.assertEqual(refused.status_code, 409)
        self.assertFalse(state.is_open())
        facts["step_4a"] = True
        accepted = self.world.post(admin, "/admin/publish", {}, _POST)
        self.assertEqual(accepted.status_code, 303)
        self.assertTrue(state.is_open())

    def test_password_is_neither_rendered_nor_audited(self) -> None:
        from autorag.tests.test_app8_admin_users import _HOST, _POST

        admin = self.world.signed_in("ada")
        self.world.app.svc.save({"sources": {"sql_connections": []}})  # one database per installation: none yet
        self._sql_server_on()
        self.controller.vault = Mock()
        result = self.world.post(admin, "/admin/sources/connect", {"name": "Sales", "dialect": "sql_server",
                                                                 "server": "127.0.0.1", "database": "sales",
                                                                 "username": "reader", "password": UNSHOWN_WORD},
                                 _POST)
        self.assertEqual(result.status_code, 303)
        self.assertNotIn("never-render-me", result.text)
        self.assertNotIn("never-render-me", str(self.world.audit()))
        self.assertEqual(self.controller.state()["test_result"], "UI-SOURCE-TEST-OK")

    def test_failed_test_and_save_has_a_plain_reason_and_audit_row(self) -> None:
        from autorag.tests.test_app8_admin_users import _POST

        self.controller.probe = Mock(return_value={"ok": False, "error_code": "CONNECT"})
        self._sql_server_on()
        admin = self.world.signed_in("ada")
        result = self.world.post(admin, "/admin/sources/connect", {"name": "Sales", "dialect": "sql_server",
                                                                     "server": "127.0.0.1", "database": "sales",
                                                                     "username": "private-user", "password": HIDDEN_WORD}, _POST)
        self.assertEqual(result.status_code, 200)
        self.assertIn(self._shown("UI-SOURCE-TEST-UNREACHABLE"), result.text)
        self.assertNotIn("private-user", str(self.world.audit()))
        self.assertNotIn("private-secret", str(self.world.audit()))
        self.assertIn("source_connect_failed", str(self.world.audit()))

    def test_connect_route_refuses_protected_sqlite_paths(self) -> None:
        from autorag.tests.test_app8_admin_users import _POST

        admin = self.world.signed_in("ada")
        root = self.world.app.store.root.parent
        blocked = (root / "users.sqlite", self.world.app.store.root / "store.sqlite",
                   root / "audit.sqlite", root / "logs" / "app.log")
        paths = [*blocked, root / ".." / root.name / "USERS.SQLITE"]
        alias = root / "source-link"
        try:
            alias.symlink_to(root, target_is_directory=True)
            paths.append(alias / "users.sqlite")
        except OSError:
            pass
        for path in paths:
            result = self.world.post(admin, "/admin/sources/connect", {"name": "Blocked", "dialect": "sqlite",
                                                                         "database": str(path)}, _POST)
            self.assertTrue(any(self._shown(key) in result.text for key in
                                ("UI-SOURCE-PATH-REFUSED", "UI-SOURCE-PROTECTED-PATH")), str(path))

    def test_two_admins_can_open_the_page_concurrently(self) -> None:
        from autorag.tests.test_app8_admin_users import _HOST

        admin_a, admin_b = self.world.signed_in("ada"), self.world.signed_in("bob")
        self.assertEqual(admin_a.get("/admin/sources", headers=_HOST).status_code, 200)
        self.assertEqual(admin_b.get("/admin/sources", headers=_HOST).status_code, 200)

    def test_one_database_routes_remove_unused_activation_and_legacy_forms(self) -> None:
        route_paths = {route.path for route in self.world.web.routes}
        self.assertNotIn("/admin/sources/activate", route_paths)
        self.assertNotIn("/admin/sources/test", route_paths)
        self.assertNotIn("/admin/sources/save", route_paths)
        self.assertIn("/admin/sources/state", route_paths)
        self.assertIn("/admin/sources/excel/preview", route_paths)
        self.assertIn("/admin/sources/excel/confirm", route_paths)
        self.assertIn("/admin/sources/excel/path-preview", route_paths)
        self.assertIn("/admin/sources/excel/pick", route_paths)


if __name__ == "__main__":
    unittest.main()
