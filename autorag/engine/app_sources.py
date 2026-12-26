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
from pathlib import Path
from typing import Any

from autorag.engine import auth_store
from autorag.engine import discovery
from autorag.engine import knowledge_build as kb
from autorag.engine.audit import AuditStore
from autorag.engine.config import NO_TABLES_SELECTED, ConfigService, EngineConfig, is_loopback_server, resolve_sql_connection_port
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.path_allow import PathRejectedError, validate_path
from autorag.engine.sql_connector import ReadOnlySqlConnector

_SQLITE = "sqlite"
_PARENT_PATH_PART = ".."  # technical constant of every file system, not a setting


# message ids of the catalogue (the texts themselves live in the strings file)
MSG_NEED_SOURCE = "MSG-REP-CLI-need-source"
MSG_FILE_MISSING = "MSG-REP-CLI-file-missing"
MSG_SERVER_LOCKED = "MSG-REP-CLI-locked"
MSG_SERVER_NOT_LOCAL = "MSG-REP-CLI-not-local"
MSG_PATH_REFUSED = "UI-SOURCE-PATH-REFUSED"
MSG_PATH_PROTECTED = "UI-SOURCE-PROTECTED-PATH"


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
    for protected in roots:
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

        def connect_file(allowed: Sequence[str]) -> ReadOnlySqlConnector:
            return ReadOnlySqlConnector.for_sqlite(path, allowed_tables=list(allowed), config_service=svc, audit_store=audit,
                                                   egress_guard=egress)

        return kb.KnowledgeSource(sid, connect_file, denied=denied)
    if not (cfg.get("sources.sql_server_enabled") and cfg.get("sources.python_tds_enabled")):
        raise SourceRefused(MSG_SERVER_LOCKED)
    if not is_loopback_server(str(entry.get("server"))):
        raise SourceRefused(MSG_SERVER_NOT_LOCAL)
    username = str(entry.get("username") or "")
    credential_id = str(entry.get("credential_id") or sid)
    service_name = str(svc.engine_setting("discovery_report", "keyring_service")) + ":" + credential_id
    secret = ReadOnlySqlConnector.fetch_vault_secret(  # from the OS vault only; never from the settings file or a command line
        service_name=service_name, username=username, config_service=svc,
        audit_store=audit)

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
