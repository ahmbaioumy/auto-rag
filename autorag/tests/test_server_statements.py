"""join3 e-final2 S2: every statement the app builds for SQL Server goes through the app's OWN guard. No server is needed.

The demo company (scripts/demo/data.py, the demo pack and its 20 questions) is built and asked as app_main wires the app. At the one
place where the connector receives a statement, the connector says it is SQL Server: the statement is built in that spelling, goes
through the real `validate_and_bound_sql` with the real settings, and is then run on the SQLite copy of the same rows. A check of
the statement TEXT alone had not seen that the guard refused the app's own member read (join3 SQL proof).

NOT reached here (they need a SQL Server catalogue or its refresh job): the discovery profiling and join-evidence statements
(built from the catalogue's dialect), the keyset pages of a scheduled refresh (`KnowledgeRefresh._fetch`), the binding proof (this pack
names no binding to measure) and the visible-rows probe of the measure-name list (`AnswerEngine._visible_measure_names`)."""

from __future__ import annotations

import dataclasses
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import sqlglot
from sqlglot import exp

from autorag import app_main
from autorag.engine import answer_factory as af
from autorag.engine import config as cfg_mod
from autorag.engine import discovery
from autorag.engine import join_evidence as je
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_refresh as kref
from autorag.engine import policy_gate as pg
from autorag.engine import source_review as sr
from autorag.engine.audit import AuditStore
from autorag.engine.auth_session import SessionTokenCodec, generate_signing_key
from autorag.engine.auth_store import AuthStore
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.rights import AuthAcl, AuthPolicySource
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.engine.sql_guard import SqlSafetyError, validate_and_bound_sql
from autorag.tests import test_app6_integrated as ti

_DEMO = Path(__file__).resolve().parents[2] / "scripts" / "demo"
_EXTRA_QUESTIONS = (
    "What is total sales by category in March 2025?",
    "What is total units sold by shop on the latest day?",
    "What is the stock on hand?",
    "What is the latest stock on hand?",
    "What is stock on hand by category on 31 March 2025?",
    "What is total sales for Riverside on the latest day?",
    "What is total hours worked for Riverside in March 2025?",
    "What is the return rate and total returned units in March 2025?",
    "What is total sales?",
    "What is total zorble?",
)


def _demo_module(name: str) -> Any:
    spec = importlib.util.spec_from_file_location("demo_" + name, _DEMO / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _caller() -> str:
    """The engine function that handed the statement to the connector."""
    frame = sys._getframe(2)  # noqa: SLF001 - test only
    while frame is not None and frame.f_code.co_filename.endswith(("sql_connector.py", "test_server_statements.py")):
        frame = frame.f_back
    return f"{Path(frame.f_code.co_filename).stem}.{frame.f_code.co_name}" if frame else "?"


class _AsServer:
    """While `on`, every connector says it is SQL Server; what it receives passes the real guard in that spelling."""

    def __init__(self) -> None:
        self.on = True
        self.seen: list[tuple[str, str]] = []  # (caller, statement)
        self.refused: list[tuple[str, str, str]] = []  # (caller, statement, the guard's reason)

    def patches(self) -> list[Any]:
        server = self
        real_execute = ReadOnlySqlConnector.execute_query

        def dialect(connector: ReadOnlySqlConnector) -> str:
            return "tsql" if server.on else connector._dialect  # noqa: SLF001

        def execute_query(connector: ReadOnlySqlConnector, sql: str, params: Any = None, **rest: Any) -> Any:
            if not server.on:
                return real_execute(connector, sql, params, **rest)
            server.seen.append((_caller(), sql))
            try:
                guarded = validate_and_bound_sql(sql, allowed_tables=connector.allowed_tables, config=connector._config,  # noqa: SLF001
                                                 dialect="tsql", config_service=connector._config_service)  # noqa: SLF001
            except SqlSafetyError as error:
                server.refused.append((_caller(), sql, str(error)))
                raise
            tree = sqlglot.parse_one(guarded.sql, read="tsql")
            tree = tree.transform(lambda node: node.this if isinstance(node, exp.Collate) else node)  # SQLite lacks it
            return connector._executor._execute(tree.sql(dialect="sqlite"), params, float(guarded.timeout_sec),  # noqa: SLF001
                                                max_rows=guarded.max_rows)

        def keeping_sqlite(real: Any) -> Any:
            def run(*args: Any, **kwargs: Any) -> Any:  # catalogue reads and their profiling follow the file's own spelling
                before, server.on = server.on, False
                try:
                    return real(*args, **kwargs)
                finally:
                    server.on = before
            return run

        return [mock.patch.object(ReadOnlySqlConnector, "dialect", property(dialect)),
                mock.patch.object(ReadOnlySqlConnector, "execute_query", execute_query),
                mock.patch.object(discovery, "scan", keeping_sqlite(discovery.scan)),
                mock.patch.object(je, "propose_joins", keeping_sqlite(je.propose_joins))]


class DemoCompany:
    """The demo company in a temp folder, wired as app_main wires the app. `build` reads the catalogue and confirms the review."""

    def __init__(self, case: unittest.TestCase) -> None:
        self.case = case
        self.data, self.questions = _demo_module("data"), _demo_module("questions")
        data = self.data
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        case.addCleanup(tmp.cleanup)
        root = self.root = Path(tmp.name)
        database = self.database = root / "shop.sqlite"
        data.make_database(database)
        data.make_pack(root / "packs" / data.PACK_ID)
        svc = self.svc = cfg_mod.ConfigService(user_config_path=root / "settings.yaml")
        svc.save({"sources": {"sql_connections": [{"id": data.SOURCE_ID, "dialect": "sqlite", "server": "local",
                                                   "database": str(database)}]},
                  "knowledge": {"domain_packs_folder": str(root / "packs"), "active_domain_pack": data.PACK_ID}})
        cfg = self.cfg = svc.load()
        self.pack, _folder = app_main.load_pack(cfg)
        audit = self.audit = AuditStore(root / "audit.sqlite")
        self.store = KnowledgeStore(dataclasses.replace(StoreSettings.from_config(svc), store_folder=str(root / "store")))
        codec = SessionTokenCodec(generate_signing_key(svc), cfg, config_service=svc)
        auth = self.auth = AuthStore(root / "auth_acl.sqlite", cfg, config_service=svc, codec=codec, audit_store=audit,
                                     ledger_path=root / "revocation_ledger.jsonl")
        auth.ensure_role(data.ROLE)
        auth.create_user("ann", ti._PASSWORD, roles=(data.ROLE,), must_change=False)  # noqa: SLF001 - ti._sign_in uses it
        auth.grant_resource(data.ROLE, [f"{data.SOURCE_ID}/{table}" for table in data.GRANTED])
        self.egress = EgressGuard.from_config(cfg, config_service=svc, audit_db_path=root / "audit.sqlite",
                                              last_block_path=root / "egress_block.json")

    def connect(self, allowed: Any) -> ReadOnlySqlConnector:
        return ReadOnlySqlConnector.for_sqlite(self.database, allowed_tables=list(allowed), config_service=self.svc,
                                               audit_store=self.audit, egress_guard=self.egress)

    def build(self) -> tuple[Any, ReadOnlySqlConnector]:
        source = self.data.SOURCE_ID
        kb.build_knowledge(kb.KnowledgeSource(source, self.connect), store=self.store, config_service=self.svc,
                           config=self.cfg, audit_store=self.audit, pack=self.pack)
        review = sr.read_reviews(self.store, self.store.active_generation())[source]
        sr.confirm(self.store, source, expected_fingerprint=review["fingerprint"])
        generation = self.store.active_generation()
        hidden = kb.read_hidden_names(self.store, generation)
        snapshot = kb.read_structure(self.store, generation, source)
        connector = self.connect(kb.allowed_tables(snapshot, hidden))
        self.case.addCleanup(connector.close)
        return hidden, connector

    def answers(self, connector: ReadOnlySqlConnector, hidden: Any, *, row_rules: Any = (), today: Any = None) -> app_main.Answers:
        gate = af.make_gate(self.svc, AuthPolicySource(self.auth, row_rules=row_rules))
        entrypoint = kref.AnswerOrchestrator(self.store, AuthAcl(self.auth, gate), config_service=self.svc)
        engine = af.build_engine(config_service=self.svc, pack=self.pack, source_id=self.data.SOURCE_ID, store=self.store,
                                 connector=connector, egress=self.egress, audit=self.audit, gate=gate,
                                 entrypoint=entrypoint, hidden_names=hidden, **({"today": today} if today else {}))  # type: ignore[arg-type]
        return app_main.Answers(engine, None, gate, entrypoint=entrypoint)


class ServerStatements(unittest.TestCase):
    def test_every_statement_for_sql_server_passes_the_apps_own_guard(self) -> None:
        company = DemoCompany(self)
        server = _AsServer()
        patches = server.patches()
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        hidden, connector = company.build()
        asked = [q["text"] for q in company.questions.build(company.database)] + list(_EXTRA_QUESTIONS)
        data = company.data
        shops = f"{data.SOURCE_ID}/shops"
        rules = (pg.RowRule(data.ROLE, shops, pg.Effect.ALLOW, (pg.Condition("shop_name", ("Riverside", "Hillside")),)),)
        answered = {}
        for with_rules, texts in (((), asked), (rules, _EXTRA_QUESTIONS)):  # without and with a row rule
            answers = company.answers(connector, hidden, row_rules=with_rules)
            for question in texts:
                out = answers.ask("ann", "c", question)
                if out.text:
                    answered[(bool(with_rules), question)] = out.text

        reached = sorted({caller for caller, _sql in server.seen})
        print(f"statements={len(server.seen)} answered={len(answered)} reached={reached}")
        self.assertEqual([], server.refused[:5], f"the app's own guard refused {len(server.refused)} statement(s)")
        everything = "\n".join(sql for _caller_name, sql in server.seen)
        for kind, part in (("members", "SELECT DISTINCT"), ("member count", "AS member_count"), ("probe day", "first_day"),
                           ("stock day", "stock_day"), ("group", "GROUP BY"), ("empty share", "empty_rows"), ("row rule", "'Hillside'")):
            self.assertIn(part, everything, f"statement type not reached: {kind}")
        self.assertIn("COLLATE Latin1_General_100_BIN2", everything)
        self.assertGreaterEqual(len(answered), 12, answered)  # the statements ran and gave numbers


if __name__ == "__main__":
    unittest.main()
