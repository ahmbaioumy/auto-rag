"""Command line entry for the structure scan and its report (WO-G2-DISC S4, A13).

    python -m autorag.engine.discovery_cli --sqlite <database file>
    python -m autorag.engine.discovery_cli --connection <name>

It reads a local SQLite file, or a SQL Server database on this same computer, and only when the caller hands in the test
overlay settings (the live proof script does: main(argv, config_service=..., config=...)). This module never loads the
overlay itself. The product lock on SQL Server stays as it is: started by hand without the overlay, --connection refuses.
It prints one line: the path of the report and the counts. It never prints a value from the database.

Results folder rule: --output-dir, else the setting `discovery.output_dir`, else
<environment variable named in g1_config.yaml discovery_report.default_base_env, or the home folder>/AutoRAG/discovery.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, TextIO

from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigError, ConfigService, EngineConfig, is_loopback_server, resolve_sql_connection_port
from autorag.engine.discovery_report import ReportFiles, discover_and_report
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.sql_connector import CredentialVaultError, ReadOnlySqlConnector


class _UsageError(Exception):
    """Raised instead of the library's own English usage text."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        raise _UsageError(message)


def _app_root(svc: ConfigService) -> Path:
    base = os.environ.get(str(svc.engine_setting("discovery_report", "default_base_env")))
    return Path(base) if base else Path.home()


def resolve_output_dir(arg: str | None, cfg: EngineConfig, svc: ConfigService) -> Path:
    """Folder for the results: the argument, else the setting, else the documented default under the application data."""
    if arg:
        return Path(arg)
    configured = cfg.get("discovery.output_dir")
    if configured:
        return Path(str(configured))
    return _app_root(svc).joinpath(*[str(p) for p in svc.engine_setting("discovery_report", "default_subfolder")])


def _audit_path(arg: str | None, svc: ConfigService) -> Path:
    if arg:
        return Path(arg)
    return _app_root(svc).joinpath(*[str(p) for p in svc.engine_setting("discovery_report", "default_audit_file")])


def _parser(svc: ConfigService) -> _Parser:
    parser = _Parser(prog="discovery_cli", add_help=False)
    parser.add_argument("--sqlite", default=None, help=svc.get_message("MSG-REP-CLI-help-sqlite"))
    parser.add_argument("--connection", default=None, help=svc.get_message("MSG-REP-CLI-help-connection"))
    parser.add_argument("--output-dir", default=None, help=svc.get_message("MSG-REP-CLI-help-output"))
    parser.add_argument("--audit-db", default=None, help=svc.get_message("MSG-REP-CLI-help-audit"))
    return parser


def _say(out: TextIO, text: str) -> None:
    print(text, file=out)


def _done(out: TextIO, svc: ConfigService, files: ReportFiles) -> int:
    if files.outside_protected_folder:  # the app's own text file: the kit has no such text
        texts = ConfigService(strings_path=str(svc.engine_setting("discovery_report", "app_strings_file")))
        _say(sys.stderr, texts.get_message("MSG-SEM-106", folder=files.json_path.parent))  # a warning: never in the result
    _say(
        out,
        svc.get_message(
            "MSG-REP-CLI-done",
            path=files.html_path,
            tables=files.counts["tables"],
            views=files.counts["views"],
            relationships=files.counts["relationships"],
            blind_spots=files.counts["blind_spots"],
        ),
    )
    return 0


def _run_sqlite(ns: argparse.Namespace, svc: ConfigService, cfg: EngineConfig, out: TextIO) -> int:
    path = Path(ns.sqlite)
    if not path.is_file():
        _say(out, svc.get_message("MSG-REP-CLI-file-missing"))
        return 2
    audit = AuditStore(_audit_path(ns.audit_db, svc))

    def connect(allowed: Sequence[str]) -> ReadOnlySqlConnector:
        return ReadOnlySqlConnector.for_sqlite(path, allowed_tables=list(allowed), config_service=svc, audit_store=audit)

    files = discover_and_report(
        connect([]),
        data_connector_factory=connect,
        output_dir=resolve_output_dir(ns.output_dir, cfg, svc),
        config_service=svc,
        config=cfg,
        audit_store=audit,
    )
    return _done(out, svc, files)


def _run_connection(ns: argparse.Namespace, svc: ConfigService, cfg: EngineConfig, out: TextIO) -> int:
    item = next((c for c in (cfg.get("sources.sql_connections") or []) if ns.connection in (c.get("name"), c.get("id"))), None)
    if item is None:
        _say(out, svc.get_message("MSG-REP-CLI-unknown-connection"))
        return 2
    if not (cfg.get("sources.sql_server_enabled") and cfg.get("sources.python_tds_enabled")):
        _say(out, svc.get_message("MSG-REP-CLI-locked"))
        return 2
    if not is_loopback_server(str(item.get("server"))):
        _say(out, svc.get_message("MSG-REP-CLI-not-local"))
        return 2
    audit = AuditStore(_audit_path(ns.audit_db, svc))
    username = str(item.get("username") or "")
    try:
        def secret() -> str:  # read again for every connection, never held
            return ReadOnlySqlConnector.fetch_vault_secret(
                service_name=str(svc.engine_setting("discovery_report", "keyring_service")),
                username=username,
                config_service=svc,
                audit_store=audit,
            )

        secret()
    except CredentialVaultError as exc:
        _say(out, str(exc))
        return 2
    guard = EgressGuard.from_config(cfg, config_service=svc)

    def connect(allowed: Sequence[str]) -> ReadOnlySqlConnector:
        return ReadOnlySqlConnector.for_sql_server(
            host=str(item["server"]),
            database=str(item["database"]),
            username=username,
            password=secret,
            allowed_tables=list(allowed),
            port=resolve_sql_connection_port(item, cfg),
            tls_cafile=item.get("tls_cafile"),
            expected_hostname=item.get("expected_hostname"),
            config_service=svc,
            audit_store=audit,
            egress_guard=guard,
        )

    catalog_tables = [str(t) for t in svc.engine_setting("discovery_catalog", "sqlserver_tables")]
    with guard.socket_guard.intercept_sockets():
        files = discover_and_report(
            connect(catalog_tables),
            data_connector_factory=connect,
            output_dir=resolve_output_dir(ns.output_dir, cfg, svc),
            config_service=svc,
            config=cfg,
            audit_store=audit,
        )
    return _done(out, svc, files)


def main(
    argv: Sequence[str] | None = None,
    *,
    config_service: ConfigService | None = None,
    config: EngineConfig | None = None,
    out: TextIO | None = None,
) -> int:
    """Run one scan and write the next report version. Returns 0 on success, 2 when it refuses, 1 when it fails."""
    sink = out if out is not None else sys.stdout
    svc = config_service or ConfigService()
    try:
        ns = _parser(svc).parse_args(list(argv) if argv is not None else None)
    except _UsageError:
        _say(sink, svc.get_message("MSG-REP-CLI-need-source"))
        return 2
    if bool(ns.sqlite) == bool(ns.connection):
        _say(sink, svc.get_message("MSG-REP-CLI-need-source"))
        return 2
    try:
        cfg = config or svc.load()
        return _run_sqlite(ns, svc, cfg, sink) if ns.sqlite else _run_connection(ns, svc, cfg, sink)
    except ConfigError as exc:
        _say(sink, str(exc))
        return 1
    except Exception as exc:
        _say(sink, svc.get_message("MSG-REP-CLI-failed", error_type=type(exc).__name__))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
