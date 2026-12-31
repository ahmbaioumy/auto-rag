"""The app's data source from the existing settings (WO-APP3 point F). Glue only: the same connector calls as discovery_cli.

`sources.sql_connections` (admin settings page) holds the source. An entry with `dialect: sqlite` reads the file named in `database`
(read-only, e.g. the CC_POC demo database); any other entry is SQL Server and needs the same locks as the CLI
(`sources.sql_server_enabled`, `sources.python_tds_enabled`, a loopback server until OWNER-SQL-02) and a password in the OS vault.
POC: one source, the first entry (OWN-19 `single_pc`); more sources are a later step.
The tables the answer connector may read come from the published snapshot (`knowledge_build.allowed_tables`), narrowed by
`sources.selected_tables` when the admin has listed any.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
import functools
import hashlib
import threading
import time
from pathlib import Path
from typing import Any

from autorag.engine import auth_store
from autorag.engine import discovery
from autorag.engine import knowledge_build as kb
from autorag.engine.audit import AuditStore
from autorag.engine.config import NO_TABLES_SELECTED, ConfigService, EngineConfig, is_loopback_server, resolve_sql_connection_port
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.path_allow import PathRejectedError, validate_path
from autorag.engine.sensitive import RELEASE_PLAIN, build_policy
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.engine.excel_source import (WorkbookReadError, managed_refresh_lock, materialize_workbook,
                                         propose_workbook as _propose_workbook, publish_workbook,
                                         refresh_managed_workbook as _refresh_managed_workbook,
                                         managed_workbook_status, set_managed_workbook_status)

_SQLITE = "sqlite"
_PARENT_PATH_PART = ".."  # technical constant of every file system, not a setting


# message ids of the catalogue (the texts themselves live in the strings file)
MSG_NEED_SOURCE = "MSG-REP-CLI-need-source"
MSG_FILE_MISSING = "MSG-REP-CLI-file-missing"
MSG_SERVER_LOCKED = "MSG-REP-CLI-locked"
MSG_SERVER_NOT_LOCAL = "MSG-REP-CLI-not-local"
MSG_PATH_REFUSED = "UI-SOURCE-PATH-REFUSED"
MSG_PATH_PROTECTED = "UI-SOURCE-PROTECTED-PATH"


def propose_workbook(path: str | Path, svc: ConfigService | None = None) -> dict[str, Any]:
    service = svc or ConfigService()
    policy = build_policy(service.load(), service)

    def mask(header: str, values: list[Any]) -> str:
        """Personal columns are never shown in the preview: by name, else by the pattern of the values."""
        if policy.release_class(header, values) == RELEASE_PLAIN:
            return ""
        return service.get_message("UI-SOURCE-PREVIEW-HIDDEN")

    return _propose_workbook(path, mask=mask, total_words=list(service.engine_setting("sources_admin", "excel_total_words")),
                             max_rows=int(service.engine_setting("sources_admin", "excel_max_rows")),
                             max_columns=int(service.engine_setting("sources_admin", "excel_max_columns")),
                             max_bytes=int(service.engine_setting("sources_admin", "excel_max_file_bytes")),
                             preview_rows=int(service.engine_setting("sources_admin", "excel_preview_rows")))


def validate_excel_source_path(raw: str | Path, svc: ConfigService, data_root: Path | None) -> Path:
    value = str(raw).strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        value = value[1:-1]
    try:
        candidate = validate_path(value, base=data_root or Path.cwd(), allow_lan=False, svc=svc)
    except (PathRejectedError, OSError, ValueError) as exc:
        raise SourceRefused(MSG_PATH_REFUSED) from exc
    if candidate.suffix.casefold() not in {".xlsx", ".csv"}:
        raise SourceRefused("UI-SOURCE-EXCEL-FORMAT-UNSUPPORTED")
    return candidate


def refresh_managed_workbook(database: Path, svc: ConfigService, data_root: Path | None = None) -> dict[str, Any]:
    metadata = managed_workbook_status(database)
    original = metadata.get("original_path") if metadata.get("source_mode") == "original" else None
    try:
        source_path = validate_excel_source_path(original, svc, data_root) if original else None
    except SourceRefused:
        return set_managed_workbook_status(database, "path_refused")
    return _refresh_managed_workbook(database, svc, source_path=source_path)


class _WorkbookRefreshConnector:
    """Refresh the managed workbook before each read while retaining the normal guarded connector."""

    def __init__(self, connector: ReadOnlySqlConnector, database: Path, svc: ConfigService,
                 data_root: Path | None = None) -> None:
        self._connector = connector
        self._database = database
        self._svc = svc
        self._data_root = data_root
        self._lock = managed_refresh_lock(database)
        self._notice = threading.local()

    def stream_table(self, **wanted: Any) -> dict[str, Any]:
        self._refresh_before_read()
        return self._connector.stream_table(**wanted)

    def consume_refresh_notice(self) -> str:
        """What the last reads have to say about the file: "" (current), "refreshing" or its stored state."""
        pending = str(getattr(self._notice, "pending", "") or "")
        self._notice.pending = ""
        self._notice.deadline = None
        return pending

    def _refresh_before_read(self) -> None:
        wait_seconds = float(self._svc.engine_setting("sources_admin", "excel_question_wait_seconds"))
        deadline = getattr(self._notice, "deadline", None)
        if deadline is None:
            deadline = time.monotonic() + wait_seconds
            self._notice.deadline = deadline
        remaining = max(0.0, deadline - time.monotonic())
        if not self._lock.acquire(timeout=remaining):
            self._notice.pending = "refreshing"
            return
        completed = threading.Event()

        def refresh() -> None:
            try:
                refresh_managed_workbook(self._database, self._svc, self._data_root)
            except Exception:
                try:
                    set_managed_workbook_status(self._database, "unavailable")
                except Exception:
                    pass
            finally:
                self._lock.release()
                completed.set()

        try:
            threading.Thread(target=refresh, daemon=True).start()
        except Exception:
            self._lock.release()
            raise
        if not completed.wait(max(0.0, deadline - time.monotonic())):
            self._notice.pending = "refreshing"
            return
        state = str(managed_workbook_status(self._database).get("status") or "")
        self._notice.pending = "" if state in {"current", "one_time"} else state

    def execute_query(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        self._refresh_before_read()
        return self._connector.execute_query(*args, **kwargs)

    def test_connection(self) -> Any:
        self._refresh_before_read()
        return self._connector.test_connection()

    def close(self) -> None:
        self._connector.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._connector, name)


class SourceRefused(RuntimeError):
    """No usable source in the settings; carries a message id of the existing catalogue."""

    def __init__(self, message_id: str) -> None:
        super().__init__(message_id)
        self.message_id = message_id


def configured_entry(cfg: EngineConfig, svc: ConfigService | None = None) -> Mapping[str, Any] | None:
    entries = [e for e in (cfg.get("sources.sql_connections") or []) if isinstance(e, Mapping)]
    service = svc or ConfigService()
    limit = int(service.engine_setting("sources_admin", "connection_limit"))
    limited = entries[:limit]
    return limited[0] if limited else None


def assigned_pack(cfg: EngineConfig, svc: ConfigService, pack: Mapping[str, Any] | None) -> Mapping[str, Any]:
    """The pack for the database in use: a pack named in `knowledge.active_domain_pack` counts only for the database the admin
    assigned it to (`domain_pack` of its connection), never for another one. No name in the settings = the pack as given."""
    name = str(cfg.get("knowledge.active_domain_pack") or "")
    if name:
        entry = configured_entry(cfg, svc)
        if entry is None or str(entry.get("domain_pack") or "") != name:
            return {}
    return pack or {}


def source_id_of(entry: Mapping[str, Any]) -> str:
    return str(entry.get("id") or entry.get("name") or entry.get("database"))


def managed_excel_root(svc: ConfigService, data_root: Path | None) -> Path:
    base = data_root or Path.cwd()
    folder = str(svc.engine_setting("sources_admin", "excel_managed_folder"))
    try:
        return validate_path(folder, base=base, allow_lan=False, svc=svc)
    except (PathRejectedError, OSError, ValueError) as exc:
        raise SourceRefused(MSG_PATH_REFUSED) from exc


def validate_sqlite_source_path(raw: str | Path, svc: ConfigService, *, data_root: Path | None,
                                protected_roots: Sequence[Path] = ()) -> Path:
    raw_path = Path(raw)
    if _PARENT_PATH_PART in raw_path.parts:
        raise SourceRefused(MSG_PATH_REFUSED)
    try:
        candidate = validate_path(raw, base=data_root or Path.cwd(), allow_lan=False, svc=svc)
    except PathRejectedError as exc:
        raise SourceRefused(MSG_PATH_REFUSED) from exc
    except (OSError, ValueError) as exc:
        raise SourceRefused(MSG_PATH_REFUSED) from exc
    roots = (*protected_roots, *((data_root,) if data_root is not None else ()))
    try:
        managed_root = managed_excel_root(svc, data_root) if data_root is not None else None
    except Exception:
        managed_root = None
    in_managed_excel_folder = (managed_root is not None and candidate.parent == managed_root.resolve() and
                               candidate.suffix == ".sqlite" and
                               len(candidate.stem) == len(hashlib.sha256().hexdigest()) and
                               all(character in "0123456789abcdef" for character in candidate.stem))
    for protected in roots:
        if in_managed_excel_folder:
            break
        try:
            candidate.relative_to(Path(protected).resolve())
        except ValueError:
            continue
        else:
            raise SourceRefused(MSG_PATH_PROTECTED)
    return candidate


def _sqlite_path(raw: str, svc: ConfigService, data_root: Path | None,
                 protected_roots: Sequence[Path] = ()) -> Path:
    candidate = validate_sqlite_source_path(raw, svc, data_root=data_root, protected_roots=protected_roots)
    if not candidate.is_file():
        raise SourceRefused(MSG_FILE_MISSING)
    return candidate


def server_switched_off(cfg: Any) -> bool:
    """The admin's SQL Server switch is off (either of the two keys it sets)."""
    return cfg.get("sources.sql_server_enabled") is False or cfg.get("sources.python_tds_enabled") is False


def sql_switch_updates(svc: ConfigService, on: bool) -> dict[str, Any]:
    """What the one SQL Server switch writes: both keys and the matching driver together; off = the shipped driver again."""
    driver = "python-tds" if on else svc.safety_floor("sources.sql_driver")
    return {"sources": {"sql_server_enabled": on, "python_tds_enabled": on, "sql_driver": driver}}


def knowledge_source(cfg: EngineConfig, svc: ConfigService, *, audit: AuditStore, egress: EgressGuard,
                     entry: Mapping[str, Any] | None = None, data_root: Path | None = None,
                     protected_roots: Sequence[Path] = ()) -> kb.KnowledgeSource:
    """The configured source as a `KnowledgeSource`; refused (never a fallback) when the settings do not allow it."""
    entry = entry or configured_entry(cfg, svc)
    if entry is None:
        raise SourceRefused(MSG_NEED_SOURCE)
    sid = source_id_of(entry)

    def denied() -> tuple[str, ...]:
        if data_root is None:
            return ()
        return auth_store.denied_resources(Path(data_root) / str(svc.engine_setting("app_main", "auth_file")))

    if str(entry.get("dialect") or "") == _SQLITE:
        path = _sqlite_path(str(entry["database"]), svc, data_root, protected_roots)

        try:
            managed_root = managed_excel_root(svc, data_root) if data_root is not None else None
        except Exception:
            managed_root = None

        def connect_file(allowed: Sequence[str]) -> ReadOnlySqlConnector:
            connector = ReadOnlySqlConnector.for_sqlite(path, allowed_tables=list(allowed), config_service=svc,
                                                        audit_store=audit, egress_guard=egress)
            if managed_root is not None and path.parent == managed_root.resolve():
                return _WorkbookRefreshConnector(connector, path, svc, data_root)  # type: ignore[return-value]
            return connector

        workbook = (lambda: managed_workbook_status(path)) if managed_root is not None and path.parent == managed_root.resolve() else dict
        return kb.KnowledgeSource(sid, connect_file, denied=denied, workbook=workbook)
    if not (cfg.get("sources.sql_server_enabled") and cfg.get("sources.python_tds_enabled")):
        raise SourceRefused(MSG_SERVER_LOCKED)
    if not is_loopback_server(str(entry.get("server"))):
        raise SourceRefused(MSG_SERVER_NOT_LOCAL)
    username = str(entry.get("username") or "")
    credential_id = str(entry.get("credential_id") or sid)
    service_name = str(svc.engine_setting("discovery_report", "keyring_service")) + ":" + credential_id
    # From the OS vault only, never from the settings file or a command line, and read again for every connection: nothing
    # holds it in memory, so after the switch is off there is none to forget.
    secret = functools.partial(ReadOnlySqlConnector.fetch_vault_secret, service_name=service_name, username=username,
                               config_service=svc, audit_store=audit)
    secret()  # fail closed now when the vault has none

    def connect_server(allowed: Sequence[str]) -> ReadOnlySqlConnector:
        return ReadOnlySqlConnector.for_sql_server(
            host=str(entry["server"]), database=str(entry["database"]), username=username, password=secret,
            allowed_tables=list(allowed), port=resolve_sql_connection_port(dict(entry), cfg), tls_cafile=entry.get("tls_cafile"),
            expected_hostname=entry.get("expected_hostname"), config_service=svc, audit_store=audit, egress_guard=egress)

    catalog = tuple(str(t) for t in svc.engine_setting("discovery_catalog", "sqlserver_tables"))
    return kb.KnowledgeSource(sid, connect_server, catalog, egress.socket_guard.intercept_sockets, denied)


def answer_tables(cfg: EngineConfig, snapshot: discovery.Snapshot | None, hidden_names: Collection[str] = ()) -> tuple[str, ...]:
    """No snapshot = no table (every number refused). `sources.selected_tables` set = only those of the snapshot's tables."""
    if snapshot is None:
        return ()
    found = kb.allowed_tables(snapshot, tuple(hidden_names))
    chosen = {str(t).casefold() for t in (cfg.get("sources.selected_tables") or [])}
    if NO_TABLES_SELECTED.casefold() in chosen:
        return ()
    return tuple(t for t in found if not chosen or t.casefold() in chosen)
