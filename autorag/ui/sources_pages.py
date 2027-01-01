"""Admin routes and controller for source setup and manual knowledge builds."""

from __future__ import annotations

import base64
import ctypes
import contextlib
import hashlib
import json
import math
import os
import re
import secrets
import logging
import tempfile
import threading
from datetime import datetime, timezone
import html as html_text
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import quote_plus

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, Response
from starlette.concurrency import run_in_threadpool

from autorag.engine import app_sources, answer_model, discovery, knowledge_build as kb
from autorag.engine.sql_connector import ReadStopped, cancel_running_reads
from autorag.engine.sql_connector import ReadOnlySqlConnector, SqliteCatalogReader
from autorag.ui import preview_pages, sources_view
from autorag.ui.admin_pages import AdminContext, done, guard, refused, rights_notice
from autorag.ui.server import _form, _local_time, _post_is_same_origin, _text


_SERVICE_SEPARATOR = ":"
_WINDOWS_STUB_DATA_ERROR = 1783  # what CredWrite answers when the password is longer than Windows stores; a fixed Windows error code, not a setting
_LOG = logging.getLogger("autorag.ui.sources")
_WINDOWS_OPEN_FLAGS = 0x1000 | 0x800 | 0x8  # GetOpenFileNameW protocol flags: existing file, existing path, no cwd change


def _windows_open_excel_file(filter_text: str, buffer_chars: int) -> str | None:
    if os.name != "nt":
        raise OSError("Windows file picker is unavailable")
    from ctypes import wintypes

    class OpenFileNameW(ctypes.Structure):
        _fields_ = [("lStructSize", wintypes.DWORD), ("hwndOwner", wintypes.HWND),
                    ("hInstance", wintypes.HINSTANCE), ("lpstrFilter", wintypes.LPCWSTR),
                    ("lpstrCustomFilter", wintypes.LPWSTR), ("nMaxCustFilter", wintypes.DWORD),
                    ("nFilterIndex", wintypes.DWORD), ("lpstrFile", wintypes.LPWSTR),
                    ("nMaxFile", wintypes.DWORD), ("lpstrFileTitle", wintypes.LPWSTR),
                    ("nMaxFileTitle", wintypes.DWORD), ("lpstrInitialDir", wintypes.LPCWSTR),
                    ("lpstrTitle", wintypes.LPCWSTR), ("Flags", wintypes.DWORD),
                    ("nFileOffset", wintypes.WORD), ("nFileExtension", wintypes.WORD),
                    ("lpstrDefExt", wintypes.LPCWSTR), ("lCustData", wintypes.LPARAM),
                    ("lpfnHook", wintypes.LPVOID), ("lpTemplateName", wintypes.LPCWSTR),
                    ("pvReserved", wintypes.LPVOID), ("dwReserved", wintypes.DWORD),
                    ("FlagsEx", wintypes.DWORD)]

    buffer = ctypes.create_unicode_buffer(buffer_chars)
    options = OpenFileNameW()
    options.lStructSize = ctypes.sizeof(OpenFileNameW)
    options.lpstrFilter = filter_text
    options.lpstrFile = ctypes.cast(buffer, wintypes.LPWSTR)  # a character array is not taken as it is
    options.nMaxFile = buffer_chars
    options.Flags = _WINDOWS_OPEN_FLAGS
    ctypes.set_last_error(0)
    get_open_file_name = ctypes.WinDLL("comdlg32", use_last_error=True).GetOpenFileNameW
    get_open_file_name.argtypes = [ctypes.POINTER(OpenFileNameW)]
    get_open_file_name.restype = wintypes.BOOL
    if get_open_file_name(ctypes.byref(options)):
        return buffer.value
    error = ctypes.get_last_error()
    if not error:
        return None
    raise OSError(error, "Windows file picker failed")


class SourceOperationError(ValueError):
    def __init__(self, message_id: str, cause: Exception | None = None) -> None:
        super().__init__(message_id)
        self.message_id = message_id
        self.cause = cause


def safe_failure_log_record(error: Exception, reason: str | None = None) -> dict[str, str]:
    return {"reason": reason or getattr(error, "message_id", "UI-SOURCE-CHANGE-REFUSED"),
            "error_type": type(getattr(error, "cause", None) or error).__name__}


class SourceTestRequired(ValueError):
    """The exact values have not passed the connection test."""


class SourcesController:
    """Uses the app settings, credential vault, SQL connector and knowledge builder already in use."""

    def __init__(self, config_service: Any, *, vault: Any = None, probe: Any = None, egress: Any = None,
                 audit: Any = None, store: Any = None, pack: Mapping[str, Any] | None = None,
                 on_published: Any = None, on_unavailable: Any = None, auth_store: Any = None,
                 data_root: Path | None = None, protected_roots: Sequence[Path] = (),
                 open_file_dialog: Any = None) -> None:
        self.svc, self.vault, self.probe = config_service, vault, probe
        self.egress, self.audit, self.store, self.pack = egress, audit, store, pack
        self.on_published, self.on_unavailable, self.auth_store = on_published, on_unavailable, auth_store
        self.publish_state = None
        self.model_service: Any = None  # the new Build asks the app's tested model
        self._build_token: Any = None
        self._accept_unaligned = False  # the admin's own choice for one Build: a table that keeps changing is taken
        self.data_root = Path(data_root) if data_root is not None else (Path(store.root).parent if store is not None else Path.cwd())
        self.protected_roots = tuple(Path(path) for path in protected_roots)
        self._verified: dict[str, bool] = {}
        self._lock = threading.RLock()
        self._run_lock = threading.Lock()
        self._stop = threading.Event()
        self._tables: list[dict[str, Any]] = []
        self._excel_pending: dict[str, dict[str, Any]] = {}
        self._listed: dict[str, list[dict[str, Any]]] = {}  # last table list per connection, for use during a Build
        self._picker_lock = threading.Lock()
        self.open_file_dialog = open_file_dialog
        saved_state = self._read_state()
        pending_build = bool(saved_state.get("source_change_pending") and saved_state.get("pending_source")
                             and saved_state.get("state") == "running")
        if self.store is not None and pending_build:
            self._state = saved_state
            from autorag.engine.knowledge_refresh import source_operation_lock

            with source_operation_lock(self.store):
                cfg = self.svc.load()
                pending = dict(saved_state.get("pending_source") or {})
                active = self.store.active_generation()
                expected = saved_state.get("settings_generation", saved_state.get("previous_generation"))
                settings_match = (active is not None and active != expected
                                  and self._configured_connections() == pending.get("connections")
                                  and list(cfg.get("sources.selected_tables") or []) ==
                                  list(pending.get("selected_tables") or []))
                if settings_match:
                    self._state.update({"state": "ready", "step": "ready", "step_text": "UI-SOURCE-BUILD-READY"})
                    self._state.pop("pending_source", None)
                    self._state.pop("source_change_pending", None)
                else:
                    restored = (active is None if expected is None else self._restore_previous(expected))
                    self._state.update({"state": "stopped" if restored else "failed",
                                        "step": "stopped" if restored else "failed",
                                        "step_text": "UI-SOURCE-BUILD-STOPPED" if restored else "UI-SOURCE-BUILD-FAILED",
                                        "reason": "UI-SOURCE-BUILD-STOPPED-KEPT" if restored else
                                                  "UI-SOURCE-BUILD-RESTORE-FAILED"})
                    if not restored and self.on_unavailable:
                        self.on_unavailable()
                self._write_state()
        elif self.store is not None:
            kb.recover_interrupted_build(self.store)
            self._state = self._read_state()
        else:
            self._state = saved_state
        self.pending_source_change = bool(self._state.get("source_change_pending"))
        if self.pending_source_change and self.on_unavailable:
            connector = None
            try:
                active = self._configured_connections()
                connector = self._connector(active[0]) if active else None
                available = bool(connector and connector.test_connection().ok)
            except Exception:
                available = False
            finally:
                if connector is not None:
                    with contextlib.suppress(Exception):
                        connector.close()
            if not available:
                self.on_unavailable()

    def preview_excel(self, admin_id: str, filename: str, content: bytes) -> dict[str, Any]:
        with self._lock:
            self._excel_pending.clear()
            self._state.pop("excel_preview", None)
        allowed = int(self.svc.engine_setting("sources_admin", "excel_max_file_bytes"))
        if len(content) > allowed:
            raise SourceOperationError("UI-SOURCE-EXCEL-TOO-LARGE")
        suffix = Path(filename).suffix.casefold()
        if suffix not in {".xlsx", ".csv"}:
            raise SourceOperationError("UI-SOURCE-EXCEL-FORMAT-UNSUPPORTED")
        safe_name = Path(filename).name
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / safe_name
            source.write_bytes(content)
            try:
                proposal = app_sources.propose_workbook(source, self.svc)
            except app_sources.WorkbookReadError as exc:
                raise SourceOperationError(str(exc), exc) from exc
        pending_id = secrets.token_urlsafe()
        proposal["pending_id"] = pending_id
        with self._lock:
            self._excel_pending.clear()
            self._excel_pending[pending_id] = {"admin": admin_id, "filename": safe_name,
                                               "content": bytes(content), "original_path": None, "proposal": proposal}
            self._state["excel_preview"] = proposal
        return proposal

    def preview_excel_path(self, admin_id: str, raw_path: str) -> dict[str, Any]:
        try:
            source = app_sources.validate_excel_source_path(raw_path, self.svc, self.data_root)
            proposal = app_sources.propose_workbook(source, self.svc)
        except app_sources.WorkbookReadError as exc:
            raise SourceOperationError(str(exc), exc) from exc
        except app_sources.SourceRefused as exc:
            raise SourceOperationError(exc.message_id, exc) from exc
        proposal["pending_id"] = secrets.token_urlsafe()
        with self._lock:
            self._excel_pending.clear()
            self._excel_pending[proposal["pending_id"]] = {
                "admin": admin_id, "filename": source.name, "content": None,
                "original_path": str(source), "proposal": proposal,
            }
            self._state["excel_preview"] = proposal
        return proposal

    def choose_excel_file(self, admin_id: str) -> dict[str, Any] | None:
        if not self._picker_lock.acquire(blocking=False):
            raise SourceOperationError("UI-SOURCE-EXCEL-PICKER-BUSY")
        try:
            filter_text = "{}\0*.xlsx;*.csv\0{}\0*.*\0\0".format(
                _text(self.svc, "UI-SOURCE-EXCEL-PICKER-FILTER"), _text(self.svc, "UI-SOURCE-EXCEL-PICKER-ALL"))
            buffer_chars = int(self.svc.engine_setting("sources_admin", "excel_picker_buffer_chars"))
            dialog = self.open_file_dialog or (lambda: _windows_open_excel_file(filter_text, buffer_chars))
            timeout = float(self.svc.engine_setting("sources_admin", "excel_picker_timeout_seconds"))
        except Exception:
            self._picker_lock.release()
            raise
        completed = threading.Event()
        result: dict[str, Any] = {}

        def show_dialog() -> None:
            try:
                result["path"] = dialog()
            except Exception as exc:
                result["error"] = exc
            finally:
                self._picker_lock.release()
                completed.set()

        try:
            threading.Thread(target=show_dialog, daemon=True).start()
        except Exception:
            self._picker_lock.release()
            raise
        if not completed.wait(timeout):
            raise SourceOperationError("UI-SOURCE-EXCEL-PICKER-TIMEOUT")
        if "error" in result:
            raise SourceOperationError("UI-SOURCE-EXCEL-UNAVAILABLE", result["error"])
        if not result.get("path"):
            return None
        return self.preview_excel_path(admin_id, str(result["path"]))

    def _publish_excel_source(self, pending: Mapping[str, Any], proposal: Mapping[str, Any],
                              choices: Mapping[str, Mapping[str, Any]], source: Path,
                              original_path: str | None) -> dict[str, Any]:
        managed = app_sources.managed_excel_root(self.svc, self.data_root)
        managed.mkdir(parents=True, exist_ok=True)
        identity = {"source": str(Path(original_path).resolve()) if original_path else str(pending["filename"]),
                    "choices": choices}
        fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        destination = managed / (fingerprint + ".sqlite")
        app_sources.publish_workbook(source, destination, proposal, choices, original_path=original_path)
        previous = self._configured_connections()
        values = {"id": str(previous[0].get("id") or "") if previous else "",
                  "name": Path(str(pending["filename"])).stem, "dialect": "sqlite", "database": str(destination)}
        return self.test_and_save(values)

    def confirm_excel(self, admin_id: str, data: Mapping[str, str]) -> dict[str, Any]:
        pending_id = str(data.get("pending_id") or "")
        with self._lock:
            pending = self._excel_pending.get(pending_id)
        if pending is None or pending["admin"] != admin_id:
            raise SourceOperationError("UI-SOURCE-EXCEL-REVIEW-EXPIRED")
        if self._configured_connections() and data.get("replace_source") != "1":
            raise SourceOperationError("UI-SOURCE-EXCEL-REPLACE-REQUIRED")
        proposal = pending["proposal"]
        choices: dict[str, dict[str, Any]] = {}
        for table_index, table in enumerate(proposal["tables"]):
            if data.get("include_" + str(table_index)) != "1":
                continue
            try:
                header = int(data.get("header_" + str(table_index)) or table["header_row"])
            except ValueError as exc:
                raise SourceOperationError("UI-SOURCE-EXCEL-HEADER-INVALID", exc) from exc
            columns = []
            for column_index, column in enumerate(table["columns"]):
                kind = str(data.get("type_{}_{}".format(table_index, column_index)) or column["type"])
                if kind not in {"text", "number", "date"}:
                    raise SourceOperationError("UI-SOURCE-EXCEL-TYPE-INVALID")
                number_format = str(data.get("format_{}_{}".format(table_index, column_index)) or "")
                if column.get("format_review") and kind == "number" and number_format not in {
                        "period_decimal", "comma_decimal"}:
                    raise SourceOperationError("UI-SOURCE-EXCEL-NUMBER-FORMAT-REQUIRED")
                if kind != "text" and column.get("reason") in {"UI-SOURCE-EXCEL-MIXED-TYPES",
                                                               "UI-SOURCE-EXCEL-FORMULA-NO-RESULT"}:
                    raise SourceOperationError(str(column["reason"]))
                columns.append({**column, "type": kind, "number_format": number_format})
            exclude_total = data.get("total_" + str(table_index)) == "1"
            total_rows: list[int] = []
            if exclude_total:
                try:
                    total_rows = [int(part) for part in str(data.get("total_row_" + str(table_index)) or "").split(",")]
                except ValueError as exc:
                    raise SourceOperationError("UI-SOURCE-EXCEL-TOTAL-ROW-INVALID", exc) from exc
            kept_rows: list[int] = []
            for item in table.get("total_doubt") or ():
                answer = str(data.get("doubt_{}_{}".format(table_index, item["row"])) or "")
                if answer == "total":
                    total_rows = sorted({*total_rows, item["row"]})
                elif answer == "record":
                    kept_rows.append(item["row"])
                else:
                    raise SourceOperationError("UI-SOURCE-EXCEL-TOTAL-ASK")
            table_name = str(data.get("table_name_" + str(table_index)) or table["name"]).strip()
            choices[str(table["name"])] = {"name": table_name, "header_row": header, "columns": columns,
                "exclude_total": bool(total_rows), "total_rows": total_rows, "kept_rows": kept_rows}
        if not choices:
            raise SourceOperationError("UI-SOURCE-EXCEL-SELECT-SHEET")
        try:
            original_path = pending.get("original_path")
            if original_path:
                source = app_sources.validate_excel_source_path(str(original_path), self.svc, self.data_root)
                entry = self._publish_excel_source(pending, proposal, choices, source, str(source))
            else:
                with tempfile.TemporaryDirectory() as folder:
                    source = Path(folder) / str(pending["filename"])
                    source.write_bytes(pending["content"])
                    entry = self._publish_excel_source(pending, proposal, choices, source, None)
        except app_sources.WorkbookReadError as exc:
            raise SourceOperationError(str(exc), exc) from exc
        except app_sources.SourceRefused as exc:
            raise SourceOperationError(exc.message_id, exc) from exc
        except Exception as exc:
            raise SourceOperationError("UI-SOURCE-EXCEL-PUBLISH-FAILED", exc) from exc
        with self._lock:
            self._excel_pending.pop(pending_id, None)
            self._state.pop("excel_preview", None)
        return entry

    def _restore_previous(self, previous: Any) -> bool:
        if self.store is None or previous is None:
            return True
        try:
            old_generation = int(previous)
            if self.store.active_generation() != old_generation:
                self.store.activate(old_generation)
            return True
        except Exception:
            return False

    def _configured_connections(self) -> list[dict[str, Any]]:
        cfg = self.svc.load()
        limit = int(self.svc.engine_setting("sources_admin", "connection_limit"))
        return [{key: value for key, value in dict(item).items() if key != "password"}
                for item in (cfg.get("sources.sql_connections") or [])[:limit] if isinstance(item, Mapping)]

    def _connections(self) -> list[dict[str, Any]]:
        checks = self._state.get("connection_checks") or {}
        output = []
        pending = self._state.get("pending_source") or {}
        # copies: what the page adds to a row (tested, status) must never reach the waiting settings
        configured = [dict(row) for row in (pending.get("connections") if pending else self._configured_connections())]
        primary_id = str(configured[0].get("id") or "") if configured else ""
        for row in configured:
            check = checks.get(str(row.get("id") or ""), {})
            row["tested"] = bool(check.get("ok"))
            row["last_reading"] = str(check.get("last_reading_at") or "")
            row["last_tested"] = str(check.get("at") or "")
            row["status_text"] = ("UI-SOURCE-TEST-OK" if check.get("ok") else
                                  "UI-SOURCE-TEST-FAILED" if check else "UI-SOURCE-NOT-TESTED")
            row["active"] = str(row.get("id") or "") == primary_id
            row["needs_password_again"] = bool(getattr(self.svc, "legacy_connection_password_seen", False))
            if row.get("dialect") == "sqlite":
                try:
                    managed_root = app_sources.managed_excel_root(self.svc, self.data_root).resolve()
                    database = Path(str(row.get("database") or "")).resolve()
                    if database.parent == managed_root:
                        excel = app_sources.managed_workbook_status(database)
                        if excel:
                            row["excel_file_name"] = str(excel.get("file_name") or "")
                            row["excel_read_at"] = str(excel.get("read_at") or "")
                            row["excel_left_out"] = dict(excel.get("left_out") or {})
                            row["excel_status_text"] = {"current": "UI-SOURCE-EXCEL-CURRENT",
                                "refreshing": "UI-SOURCE-EXCEL-REFRESHING",
                                "structure_changed": "UI-SOURCE-EXCEL-STRUCTURE-CHANGED",
                                "missing": "UI-SOURCE-EXCEL-MISSING", "locked": "UI-SOURCE-EXCEL-LOCKED",
                                "path_refused": "UI-SOURCE-EXCEL-PATH-REFUSED",
                                "changed_during_read": "UI-SOURCE-EXCEL-CHANGED-DURING-READ",
                                "one_time": "UI-SOURCE-EXCEL-ONE-TIME-STATUS",
                                "unavailable": "UI-SOURCE-EXCEL-UNAVAILABLE"}.get(
                                    str(excel.get("status") or ""), "UI-SOURCE-EXCEL-UNAVAILABLE")
                except Exception:
                    row["excel_status_text"] = "UI-SOURCE-EXCEL-UNAVAILABLE"
            output.append(row)
        return output

    @staticmethod
    def _fingerprint(values: Mapping[str, Any]) -> str:
        cleaned = {str(k): str(v or "").strip() for k, v in values.items() if k in {
            "id", "name", "dialect", "server", "port", "database", "username", "password", "tls_cafile", "expected_hostname"}}
        return hashlib.sha256(json.dumps(cleaned, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()

    @staticmethod
    def same_database(previous: Mapping[str, Any], current: Mapping[str, Any]) -> bool:
        if str(previous.get("dialect") or "").casefold() != str(current.get("dialect") or "").casefold():
            return False
        if str(current.get("dialect") or "").casefold() == "sqlite":
            return os.path.normcase(str(Path(str(previous.get("database") or "")).resolve(strict=False))) == \
                os.path.normcase(str(Path(str(current.get("database") or "")).resolve(strict=False)))
        return (str(previous.get("server") or "").strip().casefold() == str(current.get("server") or "").strip().casefold()
                and str(previous.get("port") or "") == str(current.get("port") or "")
                and str(previous.get("database") or "").strip().casefold() ==
                str(current.get("database") or "").strip().casefold())

    def _vault_service(self, credential_id: str) -> str:
        base = str(self.svc.engine_setting("discovery_report", "keyring_service"))
        return base + _SERVICE_SEPARATOR + credential_id

    def _vault_set(self, service: str, username: str, secret: str) -> None:
        if self.vault is not None:
            self.vault.set_password(service, username, secret)
            return
        import keyring
        keyring.set_password(service, username, secret)

    def _vault_delete(self, service: str, username: str) -> None:
        if self.vault is not None:
            if self.vault.get_password(service, username) is None:
                return
        else:
            import keyring
            if keyring.get_password(service, username) is None:
                return
        if self.vault is not None:
            self.vault.delete_password(service, username)
            return
        keyring.delete_password(service, username)

    def _connector(self, entry: Mapping[str, Any], password: str | None = None,
                   allowed_tables: Sequence[str] | None = None) -> ReadOnlySqlConnector:
        if entry.get("dialect") == "sqlite":
            path = self.validate_sqlite_path(str(entry.get("database") or ""))
            return ReadOnlySqlConnector.for_sqlite(path, allowed_tables=list(allowed_tables or ()),
                                                    config_service=self.svc, audit_store=self.audit, egress_guard=self.egress)
        secret = password
        username = str(entry.get("username") or "")
        credential_id = str(entry.get("credential_id") or entry.get("id") or "")
        if secret is None:  # read when a connection is opened: the connector holds none
            def secret(service: str = self._vault_service(credential_id), user: str = username) -> str | None:
                if self.vault is not None:
                    return self.vault.get_password(service, user)
                import keyring
                return keyring.get_password(service, user)
        return ReadOnlySqlConnector.for_sql_server(
            host=str(entry.get("server") or ""), database=str(entry.get("database") or ""), username=username,
            password=secret, allowed_tables=(list(allowed_tables) if allowed_tables is not None else
                                         list(self.svc.engine_setting("discovery_catalog", "sqlserver_tables"))),
            port=int(entry["port"]) if entry.get("port") else None, tls_cafile=entry.get("tls_cafile"),
            expected_hostname=entry.get("expected_hostname"), config_service=self.svc, audit_store=self.audit,
            egress_guard=self.egress)

    def validate_sqlite_path(self, value: str | Path) -> Path:
        try:
            return app_sources.validate_sqlite_source_path(value, self.svc, data_root=self.data_root,
                                                           protected_roots=self.protected_roots)
        except app_sources.SourceRefused as exc:
            raise SourceOperationError(exc.message_id, exc) from exc

    def test_connection(self, values: Mapping[str, Any]) -> dict[str, Any]:
        try:
            if self.probe is not None:
                raw = self.probe(dict(values))
            else:
                password = str(values.get("password") or "")
                if not password and values.get("id"):
                    existing = next((row for row in self._configured_connections()
                                     if str(row.get("id") or "") == str(values.get("id"))), None)
                    if existing and existing.get("dialect") == "sql_server":
                        password = self._saved_password(existing)
                if values.get("dialect") == "sql_server" and not password:
                    return {"ok": False, "error_code": "AUTHENTICATION_FAILED"}
                connector = self._connector(values, password if values.get("dialect") == "sql_server" else None)
                try:
                    status = connector.test_connection()
                    raw = {"ok": status.ok, "error_code": status.error_code}
                finally:
                    connector.close()
        except Exception as exc:
            raw = {"ok": False, "error_code": getattr(exc, "error_code", None) or type(exc).__name__}
        safe = {"ok": bool(raw.get("ok")), "error_code": str(raw.get("error_code") or "")}
        fingerprint = self._fingerprint(values)
        with self._lock:
            self._verified[fingerprint] = safe["ok"]
            self._state["test_result"] = sources_view.connection_result(safe)
            ident = str(values.get("id") or re.sub(r"[^a-z0-9_-]+", "-", str(values.get("name") or "").casefold()).strip("-"))
            checks = dict(self._state.get("connection_checks") or {})
            checks[ident] = {"ok": safe["ok"], "at": datetime.now(timezone.utc).isoformat()}
            self._state["connection_checks"] = checks
            self._write_state()
        return safe

    def _saved_password(self, entry: Mapping[str, Any]) -> str:
        username = str(entry.get("username") or "")
        credential_id = str(entry.get("credential_id") or entry.get("id") or "")
        if self.vault is not None:
            return str(self.vault.get_password(self._vault_service(credential_id), username) or "")
        import keyring
        return str(keyring.get_password(self._vault_service(credential_id), username) or "")

    def _server_off(self) -> bool:
        return app_sources.server_switched_off(self.svc.load())

    def server_switch_changed(self, on: bool) -> None:
        """After the SQL Server switch was saved: off stops a running build; on brings back the already read data."""
        entry = next((row for row in self._configured_connections() if row.get("dialect") == "sql_server"), None)
        if entry is None:
            return
        if not on:
            if self.state().get("state") == "running":
                self.request_stop()
            return
        if self.store is None or self.on_published is None or self.store.active_generation() is None:
            return
        from autorag.engine import layer_publish

        if layer_publish.served_record(self.store) is not None:
            return  # the chat reads the published layer, which stays in place
        if not self._run_lock.acquire(blocking=False):
            return  # a running build publishes its own source
        try:
            self.on_published(app_sources.knowledge_source(
                self.svc.load(), self.svc, audit=self.audit, egress=self.egress, entry=entry,
                data_root=self.data_root, protected_roots=self.protected_roots))
        except Exception as exc:  # the next build connects again
            _LOG.warning("source_reconnect_failed error_type=%s", type(exc).__name__)
        finally:
            self._run_lock.release()

    def test_and_save(self, values: Mapping[str, Any]) -> dict[str, Any]:
        submitted = dict(values)
        if submitted.get("dialect") == "sql_server" and self._server_off():
            raise SourceOperationError(app_sources.MSG_SERVER_LOCKED)
        if submitted.get("dialect") == "sqlite":
            submitted["database"] = str(self.validate_sqlite_path(str(submitted.get("database") or "")))
        existing = next((row for row in self._configured_connections()
                         if str(row.get("id") or "") == str(submitted.get("id") or "")), None)
        keep_saved_password = submitted.get("dialect") == "sql_server" and not submitted.get("password") and existing is not None
        if keep_saved_password:
            submitted["password"] = self._saved_password(existing)
        if submitted.get("dialect") == "sql_server" and not submitted.get("password"):
            raise SourceOperationError("UI-SOURCE-PW-MISSING")
        result = self.test_connection(submitted)
        if not result["ok"]:
            raise SourceOperationError(sources_view.connection_result(result))
        guard = self.store.coordination_lock() if self.store is not None else contextlib.nullcontext()
        with guard, self._lock:
            return self._save_connection(submitted, keep_saved_password=keep_saved_password)

    def test_saved_connection(self, ident: str) -> dict[str, Any]:
        entry = next((row for row in self._configured_connections() if str(row.get("id") or "") == ident), None)
        if entry is None:
            raise SourceOperationError("UI-SOURCE-NAME-TAKEN")
        if entry.get("dialect") == "sql_server" and self._server_off():
            raise SourceOperationError(app_sources.MSG_SERVER_LOCKED)
        connector = self._connector(entry)
        try:
            status = connector.test_connection()
            result = {"ok": bool(status.ok), "error_code": str(status.error_code or "")}
        finally:
            connector.close()
        with self._lock:
            checks = dict(self._state.get("connection_checks") or {})
            checks[ident] = {"ok": result["ok"], "at": datetime.now(timezone.utc).isoformat()}
            self._state["connection_checks"] = checks
            self._state["test_result"] = sources_view.connection_result(result)
            self._write_state()
        return result

    def save_connection(self, values: Mapping[str, Any]) -> dict[str, Any]:
        guard = self.store.coordination_lock() if self.store is not None else contextlib.nullcontext()
        with guard, self._lock:
            return self._save_connection(values)

    def _save_connection(self, values: Mapping[str, Any], *, keep_saved_password: bool = False) -> dict[str, Any]:
        fingerprint = self._fingerprint(values)
        with self._lock:
            if not self._verified.get(fingerprint):
                raise SourceTestRequired()
        name = str(values.get("name") or "").strip()
        ident = str(values.get("id") or re.sub(r"[^a-z0-9_-]+", "-", name.casefold()).strip("-"))
        if not ident or not name:
            raise ValueError("connection_name_required")
        entry: dict[str, Any] = {"id": ident, "name": name, "dialect": str(values.get("dialect") or ""),
                                 "server": str(values.get("server") or "").strip(),
                                 "database": str(values.get("database") or "").strip()}
        for field in ("port", "username", "tls_cafile", "expected_hostname"):
            value = str(values.get(field) or "").strip()
            if value:
                entry[field] = int(value) if field == "port" else value
        connections = self._configured_connections()
        had_connections = bool(connections)
        active_before = str(connections[0].get("id") or "") if connections else ""
        previous = next((item for item in connections if str(item.get("id") or "") == ident), None)
        if previous is not None and not values.get("id") and str(previous.get("name") or "").casefold() != name.casefold():
            raise SourceOperationError("UI-SOURCE-NAME-TAKEN")
        if previous is not None and previous.get("domain_pack") and self.same_database(previous, entry):
            entry["domain_pack"] = previous["domain_pack"]  # the pack stays with its database, never with another one
        connection_limit = int(self.svc.engine_setting("sources_admin", "connection_limit"))
        if previous is None and len(connections) >= connection_limit:
            raise SourceOperationError("UI-SOURCE-ONE-DATABASE")
        if previous is not None:
            connections.remove(previous)
        secret = str(values.get("password") or "")
        if entry["dialect"] == "sql_server" and (not entry.get("username") or not secret):
            raise SourceOperationError("UI-SOURCE-PW-MISSING")
        credential_id = (str(previous.get("credential_id") or previous.get("id") or "") if keep_saved_password and previous
                         else secrets.token_urlsafe() if entry["dialect"] == "sql_server" else "")
        if credential_id:
            entry["credential_id"] = credential_id
        if entry["dialect"] == "sqlite":
            entry["server"] = "local"
        if entry["dialect"] == "sql_server" and not keep_saved_password:
            try:
                self._vault_set(self._vault_service(credential_id), str(entry["username"]), secret)
            except Exception as exc:  # nothing is saved yet: the old connection stays as it was
                too_long = getattr(exc, "winerror", None) == _WINDOWS_STUB_DATA_ERROR
                raise SourceOperationError("UI-SOURCE-PW-TOO-LONG" if too_long else "UI-SOURCE-PW-STORE-FAILED", exc) from exc
        connections.append(entry)
        was_active = bool(previous is not None and str(previous.get("id") or "") == active_before)
        same_database = bool(previous is not None and self.same_database(previous, entry))
        pending_replacement = bool(was_active and not same_database and self.store is not None
                                  and self.store.active_generation() is not None)
        try:
            selected = list(self.svc.load().get("sources.selected_tables") or [])
            if (not had_connections and not selected) or pending_replacement:
                selected = [app_sources.NO_TABLES_SELECTED]
            if pending_replacement:
                self._state["pending_source"] = {"connections": connections, "selected_tables": selected}
                self._state["tables_saved"] = False
            else:
                self.svc.save({"sources": {"sql_connections": connections, "selected_tables": selected}})
            if previous is not None and not same_database:  # another database under this connection: the old ticks are not its
                with self._lock:
                    choices = dict(self._state.get("table_choices") or {})
                    if choices.pop(str(entry.get("id") or ""), None) is not None:
                        self._state["table_choices"] = choices
                        self._write_state()
        except Exception as exc:
            if entry["dialect"] == "sql_server" and not keep_saved_password:
                self._vault_delete(self._vault_service(credential_id), str(entry["username"]))
            raise SourceOperationError("UI-SOURCE-SETTINGS-FAILED", exc) from exc
        with self._lock:
            if "table_choices" not in self._state:
                choices: dict[str, list[str]] = {}
                if previous is not None and same_database and self.store is not None and self.store.active_generation() is not None:
                    choices[ident] = [str(name) for name in selected]
                self._state["table_choices"] = choices
                self._write_state()
        if was_active and same_database and entry != previous and self.on_published:
            try:
                cfg = self.svc.load()
                source = app_sources.knowledge_source(cfg, self.svc, audit=self.audit, egress=self.egress,
                                                      entry=entry, data_root=self.data_root,
                                                      protected_roots=self.protected_roots)
                self.on_published(source, self.store.active_generation() if self.store is not None else None)
            except Exception as exc:
                _LOG.warning("source_reconnect_failed error_type=%s", type(exc).__name__)
                if self.on_unavailable:
                    self.on_unavailable()
                raise SourceOperationError("UI-SOURCE-RECONNECT-FAILED", exc) from exc
        elif pending_replacement:
            self.pending_source_change = True
            self._state["source_change_pending"] = True
            self._write_state()
            if self.publish_state is not None:
                self.publish_state.reopen("UI-PUBLISH-STEP-2")
        if previous and previous.get("dialect") == "sql_server" and previous.get("username") and not keep_saved_password and not pending_replacement:
            old_key = str(previous.get("credential_id") or previous.get("id") or "")
            self._vault_delete(self._vault_service(old_key), str(previous["username"]))
        with self._lock:
            self._verified.pop(fingerprint, None)
        return entry

    def assign_pack(self, ident: str, name: str) -> None:
        """The admin assigns the industry pack named in the settings to one database, or takes it away ("")."""
        cfg = self.svc.load()
        if name and name != str(cfg.get("knowledge.active_domain_pack") or ""):
            raise SourceOperationError("UI-SOURCE-CHANGE-REFUSED")
        pending = dict(self._state.get("pending_source") or {})
        connections = [dict(row) for row in pending.get("connections") or
                       self.svc.load().get("sources.sql_connections") or []]
        entry = next((item for item in connections if str(item.get("id") or "") == ident), None)
        if entry is None:
            raise SourceOperationError("UI-SOURCE-CHANGE-REFUSED")
        if str(entry.get("domain_pack") or "") == name:
            return
        entry.pop("domain_pack", None)
        if name:
            entry["domain_pack"] = name
        has_generation = self.store is not None and self.store.active_generation() is not None
        if ident == self.active_id() and has_generation:
            pending.update({"connections": connections, "selected_tables": pending.get(
                "selected_tables", self.svc.load().get("sources.selected_tables") or [])})
            self._state["pending_source"] = pending
            self.pending_source_change = True
            self._state["source_change_pending"] = True
            self._write_state()
            if self.publish_state is not None:
                self.publish_state.reopen("UI-PUBLISH-STEP-3")
        else:
            self.svc.save({"sources": {"sql_connections": connections}})

    def remove_connection(self, ident: str) -> None:
        guard = self.store.coordination_lock() if self.store is not None else contextlib.nullcontext()
        with guard, self._lock:
            self._remove_connection(ident)

    def _remove_connection(self, ident: str) -> None:
        connections = self._configured_connections()
        was_active = bool(connections and str(connections[0].get("id") or "") == ident)
        removed = next((item for item in connections if str(item.get("id") or "") == ident), None)
        if removed is None:
            raise ValueError("connection_not_found")
        connections = [item for item in connections if str(item.get("id") or "") != ident]
        try:
            self.svc.save({"sources": {"sql_connections": connections,
                                       "selected_tables": [app_sources.NO_TABLES_SELECTED]}})
        except Exception as exc:
            raise SourceOperationError("UI-SOURCE-SETTINGS-FAILED", exc) from exc
        if was_active and self.on_unavailable:
            self.on_unavailable()
        if removed.get("dialect") == "sql_server" and removed.get("username"):
            old_key = str(removed.get("credential_id") or ident)
            self._vault_delete(self._vault_service(old_key), str(removed["username"]))
        self._state.get("table_choices", {}).pop(ident, None)
        self._write_state()

    def list_tables(self, ident: str) -> list[dict[str, Any]]:
        entry = next((item for item in self._connections() if str(item.get("id") or "") == ident), None)
        if entry is None:
            raise ValueError("connection_not_found")
        if entry.get("dialect") == "sql_server" and self._server_off():
            raise SourceOperationError(app_sources.MSG_SERVER_LOCKED)
        # Every read of the list is one audited query per table and waits for the audit log while a Build writes
        # it: the page then took seconds. A running Build does not change the list, so the last one is shown.
        key = json.dumps(entry, sort_keys=True, default=str)
        if self._state.get("state") == "running" and key in self._listed:
            return self._listed[key]
        self._listed[key] = self._read_tables(entry)
        return self._listed[key]

    def _read_tables(self, entry: Mapping[str, Any]) -> list[dict[str, Any]]:
        connector = self._connector(entry)
        try:
            status = connector.test_connection()
            if not status.ok:
                raise ValueError("connection_test_failed")
            if entry.get("dialect") == "sqlite":
                catalog = SqliteCatalogReader(connector)
                rows = []
                for schema in catalog.list_schemas():
                    for obj in catalog.list_objects(schema):
                        if obj.kind == "table":
                            rows.append({"name": answer_model.physical_name("sqlite", schema, obj.name),
                                         "columns": len(catalog.list_columns(obj.name, schema))})
                return rows
            objects: dict[int, dict[str, Any]] = {}
            cursor = 0
            page_rows = int(self.svc.engine_setting("discovery_catalog", "catalog_page_rows"))
            while True:
                statements = discovery.sqlserver_catalog_statements(page_rows, cursor, self.svc)
                current = connector.execute_query(statements["objects"])
                for row in current:
                    oid = int(row["oid"])
                    table_type = str(self.svc.engine_setting("discovery_catalog", "object_type_table"))
                    if str(row["typ"]).strip() == table_type:
                        objects[oid] = {"name": str(row["sch"]) + "." + str(row["nm"]),
                                        "columns": int(row["columns"])}
                    cursor = max(cursor, oid)
                if len(current) < page_rows:
                    break
            return [objects[key] for key in sorted(objects)]
        finally:
            connector.close()

    def preview_tables(self, ident: str, search: str = "", page: int = 0, selection: str = "") -> dict[str, Any]:
        rows = self.list_tables(ident)
        query = search.casefold().strip()
        filtered = [row for row in rows if query in str(row["name"]).casefold()]
        page_size = int(self.svc.engine_setting("discovery_catalog", "catalog_page_rows"))
        page_count = max(1, math.ceil(len(filtered) / page_size))
        current_page = min(max(page, 0), page_count - 1)
        start = current_page * page_size
        selected = self._ticked_tables(ident, rows)
        visible_names = {str(row["name"]) for row in filtered[start:start + page_size]}
        if selection == "all":
            selected.update(visible_names)
        elif selection == "none":
            selected.difference_update(visible_names)
        return {"tables": filtered[start:start + page_size], "selected": selected, "total": len(rows),
                "page": current_page, "page_count": page_count, "chosen_count": len(selected)}

    def save_tables(self, names: Sequence[str], source_id: str = "") -> None:
        with self._lock:
            chosen = [str(name) for name in names]
            active = self.active_id()
            changed = source_id == active and self.selected_for(source_id) != chosen
            has_generation = self.store is not None and self.store.active_generation() is not None
            if source_id and source_id == active and self._state.get("pending_source"):
                pending = dict(self._state.get("pending_source") or {})
                pending["selected_tables"] = chosen or [app_sources.NO_TABLES_SELECTED]
                self._state["pending_source"] = pending
            elif source_id and source_id == active and changed and has_generation:
                pending = {"connections": self._configured_connections(),
                           "selected_tables": chosen or [app_sources.NO_TABLES_SELECTED]}
                self._state["pending_source"] = pending
                self.pending_source_change = True
                self._state["source_change_pending"] = True
                if self.publish_state is not None:
                    self.publish_state.reopen("UI-PUBLISH-STEP-3")
            elif source_id and source_id == active and changed:
                cfg = self.svc.load()
                self.svc.save({"sources": {"sql_connections": cfg.get("sources.sql_connections") or [],
                                            "selected_tables": chosen or [app_sources.NO_TABLES_SELECTED]}})
            choices = dict(self._state.get("table_choices") or {})
            choices[source_id] = chosen
            self._state["table_choices"] = choices
            self._write_state()
            if changed and has_generation:
                self.pending_source_change = True
                self._state["source_change_pending"] = True
                self._write_state()
                if self.publish_state is not None:
                    self.publish_state.reopen("UI-PUBLISH-STEP-3")

    def save_visible_choice(self, ident: str, visible: Sequence[str], selected: Sequence[str]) -> int:
        previous = self._ticked_tables(ident, self.list_tables(ident))
        chosen = (previous - {str(name) for name in visible}) | {str(name) for name in selected}
        self.save_tables(sorted(chosen), ident)
        return len(chosen)

    def choice_saved(self, ident: str) -> bool:
        """Has the administrator saved a table choice for this connection? (Before choices were kept: the built data tells.)"""
        choices = self._state.get("table_choices")
        if isinstance(choices, dict):
            return ident in choices
        pending = self._state.get("pending_source") or {}
        if any(str(row.get("id") or "") == ident for row in pending.get("connections") or []):
            return False
        return self.store is not None and self.store.active_generation() is not None

    def _ticked_tables(self, ident: str, rows: Sequence[Mapping[str, Any]]) -> set[str]:
        """The ticked tables, on every page. Nothing named and no choice saved yet: all of them. A saved "none" stays none."""
        selected = set(self.selected_for(ident)) - {app_sources.NO_TABLES_SELECTED}
        if not selected and not self.choice_saved(ident):
            return {str(row["name"]) for row in rows}
        return selected

    def active_id(self) -> str:
        connections = self._connections()
        return str(connections[0].get("id") or "") if connections else ""

    def selected_for(self, source_id: str) -> list[str]:
        choices = self._state.get("table_choices") or {}
        if source_id in choices:
            return [str(name) for name in choices[source_id]]
        if any(str(row.get("id") or "") == source_id
               for row in (self._state.get("pending_source") or {}).get("connections") or []):
            return []
        if source_id == self.active_id():
            return [str(name) for name in (self.svc.load().get("sources.selected_tables") or [])]
        return []

    def preview_pdf_folder(self, folder: str) -> dict[str, Any]:
        """List only direct PDF children of the administrator-selected local folder."""
        from autorag.engine.doc_ingest import _setting as doc_setting

        from autorag.engine.pdf_library import is_linked

        typed = Path(folder.strip().strip('"')).expanduser()
        if not typed.is_absolute():
            raise SourceOperationError("UI-SOURCE-PDF-FOLDER-INVALID")
        if is_linked(typed, self.svc):
            raise SourceOperationError("UI-SOURCE-PDF-FOLDER-LINKED")
        candidate = typed.resolve(strict=True)
        if not candidate.is_dir():
            raise SourceOperationError("UI-SOURCE-PDF-FOLDER-INVALID")
        extensions = {str(ext).casefold() for ext in doc_setting(self.svc, "office_extensions")}
        pdf_ext = str(doc_setting(self.svc, "pdf_extension")).casefold()
        max_files = int(self.svc.engine_setting("sources_admin", "pdf_file_limit"))
        entries = []
        for path in sorted(candidate.iterdir(), key=lambda item: item.name.casefold()):
            if path.suffix.casefold() != pdf_ext or path.suffix.casefold() not in extensions:
                continue
            if path.is_file() and path.resolve(strict=True).parent == candidate:
                entries.append({"name": path.name, "size_bytes": path.stat().st_size})
        if len(entries) > max_files:
            raise SourceOperationError("UI-SOURCE-PDF-TOO-MANY")
        selected = self._state.get("pdf_files", []) if self._state.get("pdf_folder") == str(candidate) else []
        allowed = {str(item["name"]) for item in entries}
        return {"folder": str(candidate), "files": entries,
                "selected": [str(name) for name in selected if str(name) in allowed]}

    def save_pdf_selection(self, folder: str, selected: Sequence[str]) -> None:
        preview = self.preview_pdf_folder(folder)
        names = {str(item["name"]) for item in preview["files"]}
        chosen = list(dict.fromkeys(str(name) for name in selected))
        if any(Path(name).name != name or name not in names for name in chosen):
            raise SourceOperationError("UI-SOURCE-PDF-CHOICE")
        max_files = int(self.svc.engine_setting("sources_admin", "pdf_file_limit"))
        if len(chosen) > max_files:
            raise SourceOperationError("UI-SOURCE-PDF-TOO-MANY")
        state_guard = self.store.coordination_lock() if self.store is not None else contextlib.nullcontext()
        with state_guard:
            with self._lock:
                self._merge_saved_pdf_state()
                self._state["pdf_folder"] = preview["folder"]
                self._state["pdf_files"] = chosen
                self._write_state()
            self._publish_documents(preview["folder"], chosen)

    # ---- web pages: the admin's addresses; reading happens at Test and at Build only
    def web_addresses(self) -> list[str]:
        with self._lock:
            return [str(a) for a in self._state.get("web_addresses") or ()]

    def web_enabled(self) -> bool:
        return bool(self.svc.engine_setting("web_read", "enabled"))

    def add_web_address(self, address: str) -> str:
        """"" or why it was refused."""
        from autorag.engine import web_package_adapter as web
        from autorag.engine.sensitive import build_floor_policy

        refused = web.address_refusal(address, build_floor_policy(self.svc))
        if refused:
            return refused
        plain = address.strip()
        with self._lock:
            if plain not in self.web_addresses():
                self._state["web_addresses"] = [*self.web_addresses(), plain]
                self._write_state()
        return ""

    def remove_web_address(self, key: str) -> None:
        from autorag.engine.web_package_adapter import address_key

        with self._lock:
            self._state["web_addresses"] = [a for a in self.web_addresses() if address_key(a) != key]
            self._state["web_tests"] = {k: v for k, v in (self._state.get("web_tests") or {}).items() if k != key}
            self._write_state()

    def test_web_address(self, key: str) -> None:
        from autorag.engine import web_package_adapter as web

        address = next((a for a in self.web_addresses() if web.address_key(a) == key), "")
        if not address:
            return
        if not self.web_enabled():
            reason, tables, pieces = "web_reading_is_off", 0, 0
        else:
            reader = web.reader_for(self.svc, self.web_addresses(), self.egress)
            reason, tables, pieces = web.check_address(reader, address)
        with self._lock:
            self._state["web_tests"] = {**(self._state.get("web_tests") or {}),
                                        key: {"reason": reason, "tables": tables, "pieces": pieces}}
            self._write_state()

    def web_view(self, local_time: Any) -> dict[str, Any]:
        from autorag.engine import web_package_adapter as web

        kept = web.load_state(Path(self.data_root) / str(self.svc.engine_setting("web_read", "state_file")))
        with self._lock:
            tests = dict(self._state.get("web_tests") or {})
        rows = []
        for address in self.web_addresses():
            key = web.address_key(address)
            pages = [p for p in (kept.pages if kept else ()) if p.address == key]
            bad = next((p for p in pages if p.state != "read"), None)
            read = min((p.read_at for p in pages if p.read_at), default="")
            rows.append({"key": key, "address": address, "test": tests.get(key),
                         "state": bad.state if bad else "read" if pages else "", "reason": bad.reason if bad else "",
                         "read": local_time(read) if read else "",
                         "tables": sum(len(p.tables) for p in pages), "pieces": sum(len(p.passages) for p in pages),
                         "notes": [note for p in pages for note in p.notes]})
        return {"enabled": self.web_enabled(), "rows": rows}

    def _publish_documents(self, folder: str, names: Sequence[str], read: Sequence[Any] = ()) -> None:
        """The PDF files into the knowledge layer. The caller holds the store's coordination lock."""
        from autorag.engine.pdf_library import publish_documents

        try:
            publish_documents(self.store, self.svc, folder, names, read)
        except Exception as exc:  # noqa: BLE001 - the database and the PDF text stay; the next reading writes the list again
            _LOG.warning("pdf_layer_not_written error_type=%s", type(exc).__name__)

    def pdf_resources(self) -> list[tuple[str, str]]:
        """The PDF source as one line of the rights page, like a table."""
        from autorag.engine.pdf_library import pdf_selection

        found = pdf_selection(Path(self.store.root), self.svc) if self.store is not None else None
        return [(found.resource, found.label)] if found is not None else []

    def _merge_saved_pdf_state(self) -> None:
        """The daily update writes what it found about the PDF files into the saved state; it wins over the memory."""
        from autorag.engine.pdf_library import STATE_KEYS

        saved = self._read_state()
        if not saved:
            return
        for key in STATE_KEYS:
            if key in saved:
                self._state[key] = saved[key]
            else:
                self._state.pop(key, None)

    def _changed_pdfs(self) -> list[str]:
        """Names of chosen files that are no longer what was read."""
        from autorag.engine.pdf_library import changed_files, pdf_index_path, pdf_selection

        if self.store is None or not self._state.get("pdf_built_at"):
            return []
        try:
            chosen = pdf_selection(Path(self.store.root), self.svc)
            index_path = pdf_index_path(self.data_root, self.svc)
            if chosen is None or not index_path.is_file():
                return []
            indexed = set(str(name) for name in self._state.get("pdf_indexed", ()))
            return sorted(path.name for path in changed_files(index_path, sorted(chosen.paths)) if path.name in indexed)
        except OSError:
            return []

    def state(self) -> dict[str, Any]:
        with self._lock:
            if self._state.get("state") != "running":
                self._merge_saved_pdf_state()
            result = dict(self._state)
        changed = self._changed_pdfs()
        if changed:
            result["pdf_changed"] = changed
        if result.get("state") == "running" and result.get("started_at"):
            result["elapsed_seconds"] = self._elapsed(result)
        if self.data_root is not None:
            from autorag.engine.refresh_wire import kept_count

            result["retained_rows"] = kept_count(self.data_root)
        return result

    @staticmethod
    def _elapsed(state: Mapping[str, Any]) -> int:
        """Whole seconds since the build started, a started second counted; 0 when the start time can not be read."""
        try:
            started = datetime.fromisoformat(str(state.get("started_at")))
            return max(0, math.ceil((datetime.now(timezone.utc) - started).total_seconds()))
        except (ValueError, TypeError):
            return 0

    def tables(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._tables)

    def _read_state(self) -> dict[str, Any]:
        if self.store is None:
            return {}
        path = self._state_path()
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_state(self, *, pdf: bool = False) -> None:
        """`pdf`: this write carries what a Build just read of the PDF files (under the coordination lock). Every other write
        keeps what is saved about them, so memory that is older never wins."""
        if self.store is None:
            return
        if not pdf:
            self._merge_saved_pdf_state()
        path = self._state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(json.dumps({key: value for key, value in self._state.items() if key != "excel_preview"},
                                        ensure_ascii=False))  # rows of a file are never written to disk here
            os.replace(temp_name, path)
        except Exception:
            with contextlib.suppress(OSError):
                os.unlink(temp_name)
            raise

    def _state_path(self) -> Path:
        root = self.store.root if self.store is not None else Path.cwd()
        return Path(root) / kb.BUILD_STATE_FILE

    def confirm_local_storage(self, admin_id: str) -> None:
        with self._lock:
            if self._state.get("local_storage_consent") is True:
                return
            previous = dict(self._state)
            self._state.update({"local_storage_consent": True,
                                "local_storage_consent_at": datetime.now(timezone.utc).isoformat(),
                                "local_storage_consent_by": admin_id})
            try:
                self._write_state()
            except Exception as exc:
                self._state = previous
                raise SourceOperationError("UI-SOURCE-STORAGE-CONSENT-SAVE-FAILED", exc) from exc

    def start_build(self, admin_id: str = "", accept_unaligned: bool = False, drop_history: bool = False) -> None:
        with self._lock:
            entries = self._connections()
            active_id = str(entries[0].get("id") or "") if entries else ""
            choices = self._state.get("table_choices")
            legacy_generation = (not isinstance(choices, dict) and self.store is not None
                                 and self.store.active_generation() is not None)
            if active_id and active_id not in (choices if isinstance(choices, dict) else {}) and not legacy_generation:
                raise SourceOperationError("UI-SOURCE-TABLES-REQUIRED")
            consented = (kb.local_storage_consent_recorded(self.store)
                         if self.store is not None else self._state.get("local_storage_consent") is True)
            if not consented:
                raise SourceOperationError("UI-SOURCE-STORAGE-CONSENT-REQUIRED")
        if not self._run_lock.acquire(blocking=False):
            raise RuntimeError("build_already_running")
        try:
            self._stop.clear()
            self._accept_unaligned = accept_unaligned
            with self._lock:
                self._merge_saved_pdf_state()
                kept = {key: self._state[key] for key in ("connection_checks", "table_choices", "pdf_folder", "pdf_files",
                                                          "pdf_indexed", "pdf_warnings", "pdf_built_at", "pdf_update_failed",
                                                          "pending_source", "source_change_pending",
                                                          "web_addresses", "web_tests",
                                                          "local_storage_consent", "local_storage_consent_at", "local_storage_consent_by")
                        if key in self._state}
                self._state = {**kept, "state": "running", "step": "scan", "step_text": "UI-SOURCE-BUILD-READING", "reason": "",
                                "done": 0, "total": len(kb.STEPS), "tables_done": 0, "tables_total": 0,
                                "rows": 0, "figures": 0,
                               "started_at": datetime.now(timezone.utc).isoformat(),
                               "previous_generation": self.store.active_generation() if self.store is not None else None,
                               "settings_generation": self.store.active_generation() if self.store is not None else None,
                               "started_by": admin_id, "drop_history": bool(drop_history)}
                self._write_state()
            threading.Thread(target=self._run_build, daemon=True).start()
        except Exception:
            self._run_lock.release()
            raise

    def request_stop(self) -> None:
        self._stop.set()
        if self._build_token is not None:
            self._build_token.cancel()  # the call that is running stops too
        cancel_running_reads()  # and so does a table that is being copied
        with self._lock:
            if self._state.get("state") == "running":
                self._state["step_text"] = "UI-SOURCE-BUILD-STOPPING"
                self._write_state()

    def stop_and_wait(self, timeout_seconds: float) -> bool:
        self.request_stop()
        completed = self._run_lock.acquire(timeout=float(timeout_seconds))
        if completed:
            self._run_lock.release()
        return completed

    def _run_build(self) -> None:
        from autorag.engine.knowledge_refresh import source_operation_lock

        try:
            if self.store is None:
                raise SourceOperationError("UI-SOURCE-BUILD-FAILED")
            with source_operation_lock(self.store):
                if self.svc.engine_setting("build_route", "new_build"):
                    self._run_layer_build()
                else:
                    self._run_build_locked()
        except Exception as exc:
            self._finish_build_failure(exc)
        finally:
            self._run_lock.release()

    def _run_layer_build(self) -> None:
        """The new Build: it only reads and asks. The layer in use and a pending source change stay as they are."""
        from autorag.engine import build_layer as layer
        from autorag.engine import refresh_wire
        from autorag.engine.build_model_lease import LEASE
        from autorag.engine.build_runner import ModelFailure, StepTooSlow
        from autorag.engine.copy_writer import CopyWriteError
        from autorag.engine.model_adapter import CancelToken

        def tell(**values: Any) -> None:
            with self._lock:
                self._state.update(values)
                self._write_state()

        def failed(reason: str, **details: Any) -> None:
            tell(state="failed", step="failed", step_text="UI-SOURCE-BUILD-FAILED", reason=reason,
                 elapsed_seconds=self._elapsed(self._state), **details)
            self._record_build_failure(SourceOperationError(reason), reason=reason)

        reader = getattr(self.model_service, "answering_adapter", None)
        adapter = reader() if callable(reader) else None
        if adapter is None:
            return failed("UI-SOURCE-BUILD-NO-MODEL")
        cfg = self.svc.load()
        pending = dict(self._state.get("pending_source") or {})
        entries = pending.get("connections") if pending else self._configured_connections()
        if pending:
            merged = cfg.model_dump()
            merged["sources"] = {**merged.get("sources", {}), "sql_connections": entries,
                                 "selected_tables": list(pending.get("selected_tables", []))}
            cfg = self.svc._validate_and_build(merged)
        folder = str(self._state.get("pdf_folder") or "")
        files = [Path(folder) / str(name) for name in self._state.get("pdf_files", [])] if folder else []
        addresses = self.web_addresses() if self.web_enabled() else []
        if not entries and not files and not addresses:
            return failed("UI-SOURCE-BUILD-NO-CONNECTIONS")
        tell(step="layer", step_text="UI-SOURCE-BUILD-LAYER", done=0, total=0, calls=0, ocr_reviews=[])
        self._build_token = CancelToken()
        if self._stop.is_set():
            self._build_token.cancel()
        try:
            with LEASE.build():
                sources = [app_sources.knowledge_source(cfg, self.svc, audit=self.audit, egress=self.egress, entry=entry,
                                                        data_root=self.data_root, protected_roots=self.protected_roots)
                           for entry in entries]
                def after_copy(path: Path, packages: Sequence[Any]) -> None:
                    try:  # the rule of the daily update for rows that are gone at the source
                        refresh_wire.keep_published_rows(self.data_root, path, packages, self.svc,
                                                         drop_kept=bool(self._state.get("drop_history")))
                    except refresh_wire.UpdateStopped as stopped:
                        refresh_wire.record_build_question(self.data_root, stopped, datetime.now(timezone.utc).isoformat())
                        tell(reason_values=dict(stopped.values))
                        raise SourceOperationError(stopped.key) from stopped

                web = None
                if addresses:
                    from autorag.engine.web_package_adapter import reader_for

                    web = reader_for(self.svc, addresses, self.egress)
                built = layer.build_layer(sources, svc=self.svc, config=cfg, data_root=self.data_root, adapter=adapter,
                                          web=web, addresses=addresses,
                                          token=self._build_token, stopped=self._stop.is_set, audit=self.audit,
                                          files=files, on_call=lambda calls: tell(calls=calls),
                                          accept_unaligned=self._accept_unaligned, after_copy=after_copy)
        except CopyWriteError as failure:
            return failed("UI-SOURCE-BUILD-CHANGED" if failure.reason == "source_changed_during_copy"
                          else "UI-SOURCE-BUILD-COPY-FAILED")
        except (ModelFailure, ReadStopped) as failure:
            if isinstance(failure, StepTooSlow):
                tell(reason_values={"step": failure.step})
                return failed("UI-SOURCE-BUILD-SLOW")
            if isinstance(failure, ModelFailure) and failure.reason != "cancelled":
                return failed("UI-SOURCE-BUILD-FAILED")
            return tell(state="stopped", step="stopped", step_text="UI-SOURCE-BUILD-STOPPED", resumable=True,
                        reason="UI-SOURCE-BUILD-STOPPED-KEPT", elapsed_seconds=self._elapsed(self._state))
        finally:
            self._build_token = None
        if built.failed_units and not built.calls:
            return failed("UI-SOURCE-BUILD-FAILED", pdf_warnings=list(built.unread_files),
                          ocr_reviews=list(getattr(built, "ocr_reviews", ())), failed_units=built.failed_units)
        read_at = datetime.now(timezone.utc).isoformat()  # the sources were read just now
        checks = dict(self._state.get("connection_checks") or {})
        for entry in entries:
            ident = str(entry.get("id") or "")
            checks[ident] = {**checks.get(ident, {}), "last_reading_at": read_at}
        tell(state="ready", step="ready", step_text="UI-SOURCE-BUILD-QUESTIONS", reason="",
             last_reading_at=read_at, connection_checks=checks,
             questions=len(built.outcome.questions), failed_units=built.failed_units,
             pdf_warnings=list(built.unread_files), ocr_reviews=list(getattr(built, "ocr_reviews", ())),
             elapsed_seconds=self._elapsed(self._state))

    def _run_build_locked(self) -> None:
        previous_generation = None
        settings_published = False
        pending_source: dict[str, Any] = {}
        try:
            previous_generation = self.store.active_generation() if self.store is not None else None
            cfg = self.svc.load()
            previous_connections = cfg.get("sources.sql_connections") or []
            previous_tables = cfg.get("sources.selected_tables") or []
            pending_source = dict(self._state.get("pending_source") or {})
            entries = pending_source.get("connections") if pending_source else self._configured_connections()
            if pending_source and not entries:
                raise SourceOperationError("UI-SOURCE-BUILD-NO-CONNECTIONS")
            table_count = row_count = figure_count = 0
            completed_connections = 0
            last_source = None
            chosen = list(pending_source.get("selected_tables", cfg.get("sources.selected_tables") or []))
            if pending_source:
                merged = cfg.model_dump()
                merged["sources"] = {**merged.get("sources", {}), "sql_connections": entries,
                                     "selected_tables": chosen}
                cfg = self.svc._validate_and_build(merged)
            table_total = 0 if chosen == [app_sources.NO_TABLES_SELECTED] else len(chosen)
            if not chosen and entries:
                table_total = len(self.list_tables(str(entries[0].get("id") or "")))
            with self._lock:
                self._state.update({"tables_done": 0, "tables_total": table_total})
                self._write_state()
            for entry in entries:
                if self._stop.is_set():
                    break
                source = app_sources.knowledge_source(cfg, self.svc, audit=self.audit, egress=self.egress, entry=entry,
                                                     data_root=self.data_root, protected_roots=self.protected_roots)

                def require_server_on(entry: Mapping[str, Any] = entry) -> None:
                    if entry.get("dialect") == "sql_server" and self._server_off():
                        raise app_sources.SourceRefused(app_sources.MSG_SERVER_LOCKED)

                def progress(step: str, _done: int, _total: int) -> None:
                    require_server_on()
                    if self._stop.is_set():
                        raise RuntimeError("build_cancelled")
                    label = {"scan": "UI-SOURCE-BUILD-READING", "joins": "UI-SOURCE-BUILD-CHECKING",
                             "import": "UI-SOURCE-BUILD-PROVING", "publish": "UI-SOURCE-BUILD-PROVING",
                             "bindings": "UI-SOURCE-BUILD-PROVING", "done": "UI-SOURCE-BUILD-PROVING"}.get(  # "ready" only when published
                        step, "UI-SOURCE-BUILD-CHECKING")
                    with self._lock:
                        self._state.update({"state": "running", "step": step, "step_text": label,
                                            "done": _done, "total": _total, "reason": ""})
                        if step == "joins":
                            self._state["tables_done"] = table_total
                        self._write_state()

                result = kb.build_knowledge(source, store=self.store, config_service=self.svc, config=cfg,
                                            audit_store=self.audit, progress=progress,
                                            pack=app_sources.assigned_pack(cfg, self.svc, self.pack) or None)
                require_server_on()  # a read the switch refused inside the scan is never kept
                last_source = source
                completed_connections += 1
                table_count += len(result.snapshot.tables)
                row_count += sum(int(getattr(table, "row_count", 0) or 0) for table in result.snapshot.tables)
                figure_count += len({record.subject for record in result.proof.bound}) if result.proof is not None else 0
                with self._lock:
                    self._state.update({"tables_done": table_count, "tables_total": table_total or table_count,
                                        "tables": table_count, "rows": row_count, "figures": figure_count})
                    checks = dict(self._state.get("connection_checks") or {})
                    ident = str(entry.get("id") or "")
                    check = dict(checks.get(ident, {}))
                    read_at = datetime.now(timezone.utc).isoformat()
                    check["last_reading_at"] = read_at
                    checks[ident] = check
                    self._state["connection_checks"] = checks
                    self._state["last_reading_at"] = read_at
                    self._write_state()
            pdf_result: dict[str, list[str]] = {"indexed": [], "warnings": []}
            pdf_folder = str(self._state.get("pdf_folder") or "")
            pdf_names = [str(name) for name in self._state.get("pdf_files", [])]
            if pdf_folder and pdf_names and not self._stop.is_set():
                with self._lock:
                    self._state.update({"step": "pdf", "step_text": "UI-SOURCE-PDF-BUILD", "reason": ""})
                    self._write_state()
                from autorag.engine.pdf_library import now_text, pdf_index_path, run_pdf_worker

                try:
                    pdf_result = run_pdf_worker(
                        [Path(pdf_folder) / name for name in pdf_names],
                        index_path=pdf_index_path(self.data_root, self.svc),
                        svc=self.svc,
                        folder=Path(pdf_folder).name,
                    )
                    with self._lock:
                        self._state["pdf_built_at"] = now_text()
                        self._state.pop("pdf_update_failed", None)
                except Exception as exc:  # noqa: BLE001 - named on the page; the database stays built
                    with self._lock:
                        self._state["pdf_update_failed"] = now_text()
                        self._write_state(pdf=True)
                    if last_source is None:
                        raise
                    _LOG.error("pdf_build_failed error_type=%s", type(exc).__name__)
                    pdf_result = {"indexed": [], "warnings": [str(exc)]}
                with self._lock:
                    self._state["pdf_indexed"] = pdf_result["indexed"]
                    self._state["pdf_warnings"] = pdf_result["warnings"]
                    self._write_state(pdf=True)
            if not self._stop.is_set():
                self._publish_documents(pdf_folder, pdf_names, pdf_result.get("documents", ()))
            if pending_source and (last_source is None or self.on_published is None):
                raise SourceOperationError("UI-SOURCE-BUILD-FAILED")
            if last_source is not None and pending_source:
                self.svc.save({"sources": {"sql_connections": entries, "selected_tables": chosen}})
                settings_published = True
            if last_source is not None and self.on_published is not None:
                self.on_published(last_source, self.store.active_generation() if self.store is not None else None)
                self.pending_source_change = False
            with self._lock:
                if last_source is not None:
                    self._state.pop("pending_source", None)
                    self._state.pop("source_change_pending", None)
                has_pdf_source = bool(pdf_folder and pdf_names and not self._stop.is_set())
                terminal = ("ready" if last_source is not None or has_pdf_source else
                            "failed" if not entries and not pdf_names else "stopped")
                self._state.update({"state": terminal, "step": terminal,
                                    "step_text": ("UI-SOURCE-BUILD-FAILED" if terminal == "failed" else
                                                  "UI-SOURCE-BUILD-READY" if terminal == "ready" else "UI-SOURCE-BUILD-STOPPED"),
                                    "connections": completed_connections, "tables": table_count, "figures": figure_count,
                                     "rows": row_count,
                                    "pdf_indexed": pdf_result["indexed"], "pdf_warnings": pdf_result["warnings"],
                                    "elapsed_seconds": self._elapsed(self._state),
                                    "reason": "UI-SOURCE-BUILD-NO-CONNECTIONS" if terminal == "failed" else ""})
                self._write_state()
            if terminal == "failed":
                self._record_build_failure(SourceOperationError("UI-SOURCE-BUILD-NO-CONNECTIONS"),
                                           reason="UI-SOURCE-BUILD-NO-CONNECTIONS")
        except Exception as exc:
            if settings_published:
                with contextlib.suppress(Exception):
                    self.svc.save({"sources": {"sql_connections": previous_connections,
                                                "selected_tables": previous_tables}})
            restore_ok = self._restore_previous(previous_generation)
            stopped = self._stop.is_set() and restore_ok and previous_generation is not None
            with self._lock:
                self._state.update({"state": "stopped" if stopped else "failed", "step": "stopped" if stopped else "failed",
                                    "step_text": "UI-SOURCE-BUILD-STOPPED" if stopped else "UI-SOURCE-BUILD-FAILED",
                                    "reason": ("UI-SOURCE-BUILD-STOPPED-KEPT" if stopped else
                                               "UI-SOURCE-BUILD-NO-BASE" if previous_generation is None else
                                               "UI-SOURCE-BUILD-STOPPED-KEPT" if restore_ok else "UI-SOURCE-BUILD-RESTORE-FAILED"),
                                    "elapsed_seconds": self._elapsed(self._state),
                                    "error_type": type(exc).__name__})
                if any(row.get("dialect") == "sql_server" for row in self._configured_connections()) and self._server_off():
                    self._state["reason"] = app_sources.MSG_SERVER_LOCKED
                reason = str(self._state["reason"])
                self._write_state()
            self._record_build_failure(exc, reason=reason)

    def _finish_build_failure(self, exc: Exception) -> None:
        reason = str(getattr(exc, "message_id", "UI-SOURCE-BUILD-FAILED"))
        with self._lock:
            self._state.update({"state": "failed", "step": "failed", "step_text": "UI-SOURCE-BUILD-FAILED",
                                "reason": reason})
            self._state["error_type"] = type(exc).__name__
            self._write_state()
        self._record_build_failure(exc, reason=reason)

    def _error_text(self, exc: Exception) -> str:
        """The error's own words for the log, without names or values: quoted parts, paths, sources and tables are blanked."""
        cause = getattr(exc, "cause", None) or exc
        text = str(cause).splitlines()[0] if str(cause) else ""
        text = re.sub(r"'(?![a-z_]+\.[a-z0-9_.\[\]]+')[^']*'|\"[^\"]*\"|[A-Za-z]:\\\S+|\\\\\S+", "...", text)
        pending = (self._state.get("pending_source") or {}).get("connections") or []
        names = {str(row.get(key) or "") for row in [*pending, *self._configured_connections()]
                 for key in ("id", "name", "server", "database", "username")}
        names.update(str(name) for chosen in (self._state.get("table_choices") or {}).values() for name in chosen)
        for name in sorted(filter(None, names), key=len, reverse=True):
            text = re.sub(r"(?<!\w){}(?!\w)".format(re.escape(name)), "...", text, flags=re.IGNORECASE)
        return text[:300]

    def _record_build_failure(self, exc: Exception, *, reason: str) -> None:
        _LOG.error("source_build_failed reason=%s error_type=%s error=%s", reason, type(exc).__name__, self._error_text(exc))
        admin_id = str(self._state.get("started_by") or "")
        if self.auth_store is not None and admin_id:
            with contextlib.suppress(Exception):
                self.auth_store.audit_admin_action(admin_id, "source_build_failed", reason)


def register(app: FastAPI, ctx: AdminContext, controller: SourcesController | None) -> None:
    if controller is None:
        return
    preview_pages.register(app, ctx, controller)

    async def excel_form_data(request: Request) -> tuple[str, str, dict[str, str], Any] | Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        admin, token, _unused = checked
        try:
            length = int(request.headers.get("content-length") or "0")
        except ValueError:
            return refused(ctx, request, token, "UI-REQUEST-REFUSED", 400)
        limit = int(ctx.config.engine_setting("sources_admin", "excel_upload_body_bytes"))
        if length <= 0 or length > limit:
            return refused(ctx, request, token, "UI-REQUEST-TOO-LARGE", 413)
        if request.headers.get("content-type", "").split(";", 1)[0].lower() != "application/x-www-form-urlencoded":
            return refused(ctx, request, token, "UI-REQUEST-REFUSED", 400)
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > limit:
                return refused(ctx, request, token, "UI-REQUEST-TOO-LARGE", 413)
            body.extend(chunk)
        values = _form(bytes(body))
        if not _post_is_same_origin(request, values, ctx.sessions):
            return refused(ctx, request, token, "UI-REQUEST-REFUSED", 403)
        return admin, token, values, values

    def failure(request: Request, token: str, admin: str, action: str, exc: Exception,
                fallback: str = "UI-SOURCE-CHANGE-REFUSED", *, values: Mapping[str, Any] | None = None) -> Response:
        record = safe_failure_log_record(exc, getattr(exc, "message_id", fallback))
        _LOG.warning("source_refused reason=%s error_type=%s", record["reason"], record["error_type"])
        with contextlib.suppress(Exception):
            ctx.auth.audit_admin_action(admin, action, record["reason"])
        return render(request, token, form_values=values, form_error=record["reason"])

    def render(request: Request, token: str, *, form_values: Mapping[str, Any] | None = None,
               form_error: str = "", test_result: str | None = None, admin_id: str = "") -> Response:
        state = controller.state()
        if state.get("last_reading_at"):
            state["last_reading"] = _local_time(ctx.config, state["last_reading_at"])
        cfg = ctx.config.load()
        active_id = controller.active_id()
        state["sql_policy_text"] = ("UI-SOURCE-SQL-LOCAL-ONLY" if
                                    cfg.get("sources.sql_server_enabled") and cfg.get("sources.python_tds_enabled") else
                                    "UI-SOURCE-SQL-LOCKED")
        if test_result:
            state["test_result"] = test_result
        query = request.query_params
        pdf_folder = str(query.get("pdf_folder") or state.get("pdf_folder") or "")
        pdf_preview: dict[str, Any] = {"folder": pdf_folder, "files": [], "selected": []}
        pdf_error = ""
        if pdf_folder:
            try:
                pdf_preview = controller.preview_pdf_folder(pdf_folder)
            except Exception as exc:
                pdf_error = str(getattr(exc, "message_id", "UI-SOURCE-PDF-FOLDER-INVALID"))
        ident = str(query.get("connection") or active_id)
        state["tables_saved"] = controller.choice_saved(ident)
        search = str(query.get("search") or "")
        try:
            page_number = int(query.get("page") or 0)
        except ValueError:
            page_number = 0
        preview: dict[str, Any] = {"tables": [], "selected": controller.selected_for(ident), "total": 0,
                                   "page": 0, "page_count": 1, "chosen_count": 0}
        table_error = ""
        if ident:
            try:
                preview = controller.preview_tables(ident, search, page_number, str(query.get("select") or ""))
            except Exception as exc:
                record = safe_failure_log_record(exc, getattr(exc, "message_id", "UI-SOURCE-TABLES-FAILED"))
                _LOG.warning("source_refused reason=%s error_type=%s", record["reason"], record["error_type"])
                table_error = record["reason"]
                if admin_id:
                    with contextlib.suppress(Exception):
                        ctx.auth.audit_admin_action(admin_id, "source_tables_failed", record["reason"])
        state["table_error"] = table_error
        poll_seconds = int(ctx.config.engine_setting("sources_admin", "progress_poll"))
        connections = controller._connections()
        for row in connections:  # this computer's local date and time, as everywhere in the pages
            for key in ("last_reading", "last_tested", "excel_read_at"):
                if key in row:
                    row[key] = _local_time(ctx.config, row[key])
        state["pack_name"] = str(cfg.get("knowledge.active_domain_pack") or "")
        state["has_source"] = bool(connections)
        state["notice"] = rights_notice(ctx)
        html = sources_view.build_page(
            connections, preview["tables"], preview["selected"], state,
            lambda key, **values: _text(ctx.config, key, **values), request.cookies.get("csrf", ""),
            active_id=active_id, chosen_count=preview["chosen_count"], total_count=preview["total"],
            form_values=form_values, form_error=form_error, page=preview["page"], page_count=preview["page_count"],
            search=search, edit_id=str(query.get("edit") or ""), view_id=ident, progress_poll_sec=poll_seconds,
            # an Excel action that was refused stays on the Excel page
            kind=str(query.get("kind") or ("excel" if request.url.path.startswith("/admin/sources/excel/") else "")),
            add=bool(query.get("add")), allow=bool(query.get("allow")),
            edit_tables=bool(query.get("edit_tables") or query.get("select") or search),
            pdf_folder=str(pdf_preview.get("folder") or pdf_folder), pdf_files=pdf_preview.get("files", ()),
            pdf_selected=pdf_preview.get("selected", ()), pdf_error=pdf_error,
            web={**controller.web_view(lambda value: _local_time(ctx.config, value)),
                 "refused": str(query.get("web_refused") or "")})
        if ctx.config.engine_setting("report_rules", "enabled") is True and state["has_source"]:
            html += '<section class="card"><h2>{}</h2><p>{}</p><a class="button-link secondary" href="{}">{}</a></section>'.format(
                *(html_text.escape(_text(ctx.config, key)) for key in ("RULE-PAGES-TITLE", "RULE-PAGES-READ-DETAIL")),
                "/admin/report-rules", html_text.escape(_text(ctx.config, "RULE-PAGES-ADD")))
        result = ctx.page(html, 200)
        ctx.keep_session(result, token)
        return result

    @app.get("/admin/sources")
    async def sources_get(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        admin, token, _data = checked
        return await run_in_threadpool(render, request, token, admin_id=admin)

    @app.get("/admin/sources/state")
    async def sources_state(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _admin, token, _data = checked
        state = controller.state()
        if state.get("last_reading_at"):
            state["last_reading"] = _local_time(ctx.config, state["last_reading_at"])
        poll_seconds = int(ctx.config.engine_setting("sources_admin", "progress_poll"))
        html = sources_view.progress_html(state, lambda key, **values: _text(ctx.config, key, **values),
                                          poll_seconds=poll_seconds)
        # only the progress fragment: the whole page is loaded again once, when the build has ended (buttons and reason)
        result = HTMLResponse(html, headers={"Cache-Control": "no-store",
                                             **({} if state.get("state") == "running" else {"HX-Refresh": "true"})})
        ctx.keep_session(result, token)
        return result

    @app.post("/admin/sources/excel/preview")
    async def sources_excel_preview(request: Request) -> Response:
        checked = await excel_form_data(request)
        if isinstance(checked, Response):
            return checked
        admin, token, _data, form = checked
        filename = str(form.get("workbook_name") or "")
        encoded = str(form.get("workbook_data") or "")
        if not filename or not encoded:
            return failure(request, token, admin, "source_excel_preview_failed",
                           SourceOperationError("UI-SOURCE-EXCEL-FILE-REQUIRED"))
        try:
            content = base64.b64decode(encoded, validate=True)
            await run_in_threadpool(controller.preview_excel, admin, filename, content)
        except Exception as exc:
            return failure(request, token, admin, "source_excel_preview_failed", exc)
        ctx.auth.audit_admin_action(admin, "source_excel_preview", Path(filename).name)
        return await run_in_threadpool(render, request, token, admin_id=admin)

    @app.post("/admin/sources/excel/path-preview")
    async def sources_excel_path_preview(request: Request) -> Response:
        checked = await excel_form_data(request)
        if isinstance(checked, Response):
            return checked
        admin, token, _data, form = checked
        try:
            raw_path = form.get("workbook_path", "").strip()
            if not raw_path:
                raise SourceOperationError("UI-SOURCE-EXCEL-PATH-REQUIRED")
            await run_in_threadpool(controller.preview_excel_path, admin, raw_path)
        except Exception as exc:
            return failure(request, token, admin, "source_excel_preview_failed", exc)
        ctx.auth.audit_admin_action(admin, "source_excel_preview", "original_file")
        return await run_in_threadpool(render, request, token, admin_id=admin)

    @app.post("/admin/sources/excel/pick")
    async def sources_excel_pick(request: Request) -> Response:
        checked = await excel_form_data(request)
        if isinstance(checked, Response):
            return checked
        admin, token, _data, _form = checked
        try:
            proposal = await run_in_threadpool(controller.choose_excel_file, admin)
        except Exception as exc:
            return failure(request, token, admin, "source_excel_picker_failed", exc)
        if proposal is None:
            return done(ctx, token, "/admin/sources?kind=excel#connect")
        ctx.auth.audit_admin_action(admin, "source_excel_preview", "original_file")
        return await run_in_threadpool(render, request, token, admin_id=admin)

    @app.post("/admin/sources/excel/confirm")
    async def sources_excel_confirm(request: Request) -> Response:
        checked = await excel_form_data(request)
        if isinstance(checked, Response):
            return checked
        admin, token, data, _form = checked
        try:
            entry = await run_in_threadpool(controller.confirm_excel, admin, data)
        except Exception as exc:
            return failure(request, token, admin, "source_excel_confirm_failed", exc)
        ctx.auth.audit_admin_action(admin, "source_excel_publish", str(entry.get("id") or ""))
        return done(ctx, token, "/admin/sources")

    @app.post("/admin/sources/connect")
    async def sources_connect(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        try:
            entry = await run_in_threadpool(controller.test_and_save, data)
        except Exception as exc:
            return failure(request, token, admin, "source_connect_failed", exc, values=data)
        ctx.auth.audit_admin_action(admin, "source_connect", str(entry.get("id") or ""))
        return done(ctx, token, "/admin/sources")

    @app.post("/admin/sources/test-saved")
    async def sources_test_saved(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        try:
            result = await run_in_threadpool(controller.test_saved_connection, data.get("id", ""))
            ctx.auth.audit_admin_action(admin, "source_test", str(data.get("id") or ""))
            return await run_in_threadpool(render, request, token, test_result=sources_view.connection_result(result))
        except Exception as exc:
            return failure(request, token, admin, "source_test_failed", exc)

    @app.post("/admin/sources/remove")
    async def sources_remove(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        try:
            if data.get("confirmed") != "yes":
                raise SourceOperationError("UI-SOURCE-REMOVE-NEEDS-CONFIRMATION")
            await run_in_threadpool(controller.remove_connection, data.get("id", ""))
        except Exception as exc:
            return failure(request, token, admin, "source_remove_failed", exc)
        ctx.auth.audit_admin_action(admin, "source_remove", data.get("id", ""))
        return done(ctx, token, "/admin/sources")

    @app.post("/admin/sources/choice")
    async def sources_choice(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        try:
            visible = [key.removeprefix("visible:") for key in data if key.startswith("visible:")]
            chosen = [key.removeprefix("chosen:") for key, value in data.items()
                      if key.startswith("chosen:") and value == "1"]
            folder = str(data.get("pdf_folder") or "").strip()
            # the documents asked for on the same page: looked at first, so a wrong folder saves nothing
            documents = await run_in_threadpool(controller.preview_pdf_folder, folder) if folder else None
            await run_in_threadpool(controller.save_visible_choice, data.get("id", ""), visible, chosen)
            if documents is not None:
                names = [str(item["name"]) for item in documents["files"]]
                await run_in_threadpool(controller.save_pdf_selection, documents["folder"], names)
        except Exception as exc:
            return failure(request, token, admin, "source_choice_failed", exc)
        ctx.auth.audit_admin_action(admin, "source_tables", str(data.get("id") or ""))
        if documents is not None:
            ctx.auth.audit_admin_action(admin, "source_pdfs", str(len(documents["files"])))
        # in the first setup the next step comes by itself
        first = ctx.config.engine_setting("build_route", "new_build") and controller.store is not None \
            and controller.store.active_generation() is None
        return done(ctx, token, "/admin/data" if first else "/admin/sources")

    @app.post("/admin/sources/pdfs")
    async def sources_pdfs(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        selected = [key.removeprefix("pdf_chosen:") for key, value in data.items()
                    if key.startswith("pdf_chosen:") and value == "1"]
        try:
            await run_in_threadpool(controller.save_pdf_selection, data.get("folder", ""), selected)
        except Exception as exc:
            return failure(request, token, admin, "source_pdf_selection_failed", exc)
        ctx.auth.audit_admin_action(admin, "source_pdfs", str(len(selected)))
        return done(ctx, token, "/admin/sources")

    @app.post("/admin/sources/web/{action}")
    async def sources_web(request: Request, action: str) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        refused = ""
        if action == "add":
            refused = await run_in_threadpool(controller.add_web_address, str(data.get("address") or ""))
        elif action == "test":
            await run_in_threadpool(controller.test_web_address, str(data.get("key") or ""))
        elif action == "remove":
            await run_in_threadpool(controller.remove_web_address, str(data.get("key") or ""))
        ctx.auth.audit_admin_action(admin, "source_web_" + action if action in ("add", "test", "remove") else "source_web",
                                    refused or "done")  # never the address
        return done(ctx, token, "/admin/sources" + ("?web_refused=" + quote_plus(refused) if refused else "") + "#web")

    @app.post("/admin/sources/pack")
    async def sources_pack(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        try:
            await run_in_threadpool(controller.assign_pack, data.get("id", ""), data.get("pack", ""))
        except Exception as exc:
            return failure(request, token, admin, "source_pack_failed", exc)
        ctx.auth.audit_admin_action(admin, "source_pack", str(data.get("id") or ""))
        return done(ctx, token, "/admin/sources")

    @app.post("/admin/sources/build")
    async def sources_build(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        try:
            controller.start_build(admin, drop_history=data.get("drop_history") == "1")
        except SourceOperationError as exc:
            return failure(request, token, admin, "source_build_failed", exc)
        except RuntimeError:
            exc = SourceOperationError("UI-SOURCE-BUILD-RUNNING")
            return failure(request, token, admin, "source_build_failed", exc)
        ctx.auth.audit_admin_action(admin, "source_build", "knowledge")
        return done(ctx, token, "/admin/data")

    @app.post("/admin/sources/storage-consent")
    async def storage_consent(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, _data = checked
        try:
            controller.confirm_local_storage(admin)
            controller.start_build(admin)
        except SourceOperationError as exc:
            return failure(request, token, admin, "source_build_failed", exc)
        except RuntimeError:
            exc = SourceOperationError("UI-SOURCE-BUILD-RUNNING")
            return failure(request, token, admin, "source_build_failed", exc)
        ctx.auth.audit_admin_action(admin, "source_storage_consent", "company_data_on_this_pc")
        ctx.auth.audit_admin_action(admin, "source_build", "knowledge")
        return done(ctx, token, "/admin/data")

    @app.post("/admin/sources/stop")
    async def sources_stop(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, _data = checked
        controller.request_stop()
        ctx.auth.audit_admin_action(admin, "source_build_stop", "knowledge")
        return done(ctx, token, "/admin/data")
