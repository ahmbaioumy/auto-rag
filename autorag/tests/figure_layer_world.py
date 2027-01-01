"""TEST helper: the app's own Build and Publish of one database (scripted model), the figures confirmed on the published layer
as the admin confirms them, and the engine the chat uses. With `server` the source is an SQL Server database holding the same
rows, and the admin's switch "read every figure live" can be turned on and off. Nothing here reads a question."""
from __future__ import annotations

import dataclasses
import datetime as dt
import os
import sys
import unittest
import uuid
from pathlib import Path
from typing import Any

from autorag import app_main
from autorag.engine import answer_factory as af
from autorag.engine import business_figures as bf
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import layer_publish
from autorag.engine.audit import AuditStore
from autorag.engine.build_review_service import BuildReviewService
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.rights import AuthPolicySource
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_build_publish as published

USER = "ann"
ROOT = Path(__file__).resolve().parents[2]
SQL = os.environ.get("FIGEXEC_SQL", "") == "1"  # a GitHub runner with its own SQL Server (scripts/sqlserver/setup.ps1)


class Server:
    """A database of the runner's SQL Server holding the rows of a SQLite file, read by the app's read-only account."""

    overrides = ROOT / "autorag" / "proofs" / "live_sql_proof_overrides.yaml"  # switches the runner's SQL Server on

    def __init__(self, database: Path) -> None:
        sys.path.append(str(ROOT / "scripts" / "sqlserver"))
        import sqlsrv

        self.sqlsrv, self.database = sqlsrv, f"figexec_{uuid.uuid4().hex[:10]}"
        sqlsrv.load(database, self.database)
        sqlsrv._admin(f"ALTER DATABASE [{self.database}] SET ALLOW_SNAPSHOT_ISOLATION ON;")  # noqa: SLF001

    def entry(self) -> dict[str, Any]:
        s = self.sqlsrv
        return {"id": self.database, "dialect": "sql_server", "server": s.HOST, "port": s.PORT, "database": self.database,
                "username": s.READER, "tls_cafile": s.CA, "expected_hostname": "localhost"}

    def source(self, svc: Any, egress: Any, audit: Any) -> Any:
        from autorag.engine.knowledge_build import KnowledgeSource
        from autorag.engine.sql_connector import ReadOnlySqlConnector

        s = self.sqlsrv

        def connect(allowed: Any) -> Any:
            return ReadOnlySqlConnector.for_sql_server(
                host=s.HOST, database=self.database, username=s.READER, password=s.PASSWORDS[s.READER],
                allowed_tables=list(allowed), port=s.PORT, tls_cafile=s.CA, expected_hostname="localhost",
                config_service=svc, audit_store=audit, egress_guard=egress)

        tables = tuple(str(t) for t in svc.engine_setting("discovery_catalog", "sqlserver_tables"))
        return KnowledgeSource(self.database, connect, tables, egress.socket_guard.intercept_sockets)


class LayerWorld:
    """`database`: a SQLite file; with `server` the app reads the SQL Server database that holds the same rows.
    `not_persons`: words the admin takes off the list of words that mark a column about a person."""

    def __init__(self, folder: Path, database: Path, specs: dict[str, bf.Spec], *, name: str = "shop",
                 server: Any = None, not_persons: tuple[str, ...] = ()) -> None:
        data = folder / "data"
        self.case = unittest.TestCase()
        self.live_on, self.not_persons = False, set(not_persons)
        self.svc = self._settings(folder, database, name, server)
        config = self.svc.load()
        self.egress = EgressGuard.from_config(config, config_service=self.svc, audit_db_path=folder / "egress.sqlite",
                                              last_block_path=folder / "block.json")
        self.audit = AuditStore(folder / "audit.sqlite")
        source = (server.source(self.svc, self.egress, self.audit) if server is not None
                  else layer_publish.reading(name, lambda: database, self.svc, None, self.egress))
        self.sources = [source]
        made = published.build(self.sources, svc=self.svc, data=data)
        self.data = data
        self.store = KnowledgeStore(dataclasses.replace(StoreSettings.from_config(self.svc),
                                                        store_folder=str(folder / "store")))
        service = BuildReviewService(data, svc=self.svc)
        served: dict[str, Any] = {}
        service.publisher = lambda actor: served.update(layer=layer_publish.publish_run(
            data, svc=self.svc, store=self.store, egress=self.egress, actor=actor))
        service.served = lambda: str((layer_publish.served_record(self.store) or {}).get("map", ""))
        published.answer_on_the_pages(service, made)
        saved = service.finish("admin"), service.publish("admin")
        assert saved == ("saved", "saved"), (saved, service.overview())
        self.layer, self.shown = served["layer"]
        self.decisions = published.confirm_figures(self.store, self.layer.source_id, self.shown)
        records = bf.merge([], tuple(specs.values()))
        chosen = [r for record in records for r in bf.decide(records, record.ident, bf.APPROVED)]
        kb.save_confirmations(self.store, bf.confirmations_of(chosen, self.model(), by="admin"))
        found = {f.id: f for f in bf.compile_figures(self.model(), bf.stored_records(self.store), lambda key, **v: key)}
        self.figures = {key: found.get(spec.ident) for key, spec in specs.items()}
        self.auth = tr._auth(self.case)  # noqa: SLF001
        self.auth.grant_resource("analyst", [self.layer.source_id])
        self.engine, _entry, _admin = app_main.build_source_components(
            self.layer, store=self.store, config=self.shown.load(), config_service=self.shown, pack={}, egress=self.egress,
            audit=self.audit, gate=af.make_gate(self.shown, AuthPolicySource(self.auth)), auth=self.auth)
        if server is not None:
            from autorag.engine import live_switch

            self.engine.live = live_switch.LiveSwitch(data, svc=self.svc, store=self.store, sources=lambda: self.sources)

    def _settings(self, folder: Path, database: Path, name: str, server: Any) -> Any:
        entry = server.entry() if server is not None else {"id": name, "dialect": "sqlite", "server": "local",
                                                           "database": str(database)}
        keywords = {"user_config_path": folder / "settings.yaml"}
        if server is not None:
            keywords["proof_override_path"] = server.overrides
        base = ConfigService(**keywords)
        data = base.load().to_dict()
        data["sources"]["sql_connections"] = [entry]
        built = base._validate_and_build(data)  # noqa: SLF001 - the settings an admin would save
        world = self

        class _Svc(ConfigService):
            def load(self, overrides: Any = None):  # type: ignore[override]
                return built

            def engine_setting(self, section: str, key: str) -> Any:
                if (section, key) == ("answer", "live_source"):
                    return "on" if world.live_on else "off"
                found = super().engine_setting(section, key)
                return [w for w in found if w not in world.not_persons] if key == "personal_words" else found

        return _Svc(**keywords)

    def model(self) -> Any:
        hidden = kb.read_hidden_names(self.store, self.store.active_generation())
        return gm.current_build(self.store, self.layer.source_id, config_service=self.shown, pack={}, hidden_names=hidden)

    def dimensions(self) -> dict[tuple[str, str], str]:
        return {(d.table, d.column): d.id for d in self.engine.catalogue_now().model.dimensions}

    def binding(self, today: str) -> Any:
        from autorag.engine import figure_execution as fx

        return fx.binding_of(self.engine, dt.date.fromisoformat(today))

    def close(self) -> None:
        self.case.doCleanups()
