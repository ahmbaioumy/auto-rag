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


_MARCH = "What is total sales in March 2025?"


def _figures(seen: list[tuple[str, str]]) -> list[str]:
    """The statements that read the number(s) of a question."""
    return [sql for caller, sql in seen if caller == "answer_engine._claims"]


_MEMBER_READERS = ("answer_factory.list_members", "answer_factory.prepare_values")
# With all rows a question searches the values prepared when the generation was made (value_store): these paths are then
# reached by the preparation's statements, not by the question's. Under a row rule the question still reads them live.
_PREPARED_PATHS = ("member read", "member count")


def _members(part: str) -> Any:
    return lambda seen: any(caller in _MEMBER_READERS and part in sql for caller, sql in seen)


# path -> (a demo question that takes it, what its OWN statements must contain). Each is checked alone, in both rights modes:
# a question refused before it builds its SQL can not hide behind another question's statements.
_PATHS: dict[str, tuple[str, Any]] = {
    "latest day": ("What is total sales on the latest day?",
                   lambda seen: any(c == "answer_engine._probe_rows" for c, _ in seen) and any("2026-06-30" in q for q in _figures(seen))),
    "period": (_MARCH, lambda seen: any("2025-03-01" in q for q in _figures(seen))),
    "filter": ("What is total sales for Riverside in March 2025?", lambda seen: any("'Riverside'" in q for q in _figures(seen))),
    "breakdown": ("What is total sales by shop in March 2025?", lambda seen: any("GROUP BY" in q for q in _figures(seen))),
    "ratio": ("What is the share of units returned in March 2025?", lambda seen: any("NULLIF" in q for q in _figures(seen))),
    "two measures": ("What is total sales and total units sold in March 2025?", lambda seen: len(_figures(seen)) >= 2),
    "stock": ("What was the stock on hand on 31 March 2025?",
              lambda seen: any("stock_units" in q for q in _figures(seen)) and any("stock_day" in q for _, q in seen)),
    "member read": (_MARCH, _members("SELECT DISTINCT")),
    "member count": (_MARCH, _members("AS member_count")),
}
# NOT REACHED, by name: under a row rule on `shops` the app refuses (MSG-GRD-07) these two questions that the demo answers with all
# rows, so no figure statement of them is built. A product finding for the PM, not repaired here; the refusal is asserted, so a
# repair turns this test red until the pair is taken off the list.
_NOT_REACHED = {("row rule", "filter"): "MSG-GRD-07", ("row rule", "breakdown"): "MSG-GRD-07"}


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
                                                   "database": str(database), "domain_pack": data.PACK_ID}]},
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
        built = list(server.seen)
        asked = [q["text"] for q in company.questions.build(company.database)] + list(_EXTRA_QUESTIONS)
        data = company.data
        shops = f"{data.SOURCE_ID}/shops"
        rules = (pg.RowRule(data.ROLE, shops, pg.Effect.ALLOW, (pg.Condition("shop_name", ("Riverside", "Hillside")),)),)
        answered, of_question = {}, {}
        for mode, row_rules, texts in (("all rows", (), asked), ("row rule", rules, list(_EXTRA_QUESTIONS))):
            answers = company.answers(connector, hidden, row_rules=row_rules)
            for question in dict.fromkeys([*(text for text, _check in _PATHS.values()), *texts]):
                before = len(server.seen)
                out = answers.ask("ann", "c", question)
                of_question[(mode, question)] = (out, server.seen[before:])
                if out.text:
                    answered[(mode, question)] = out.text

        not_reached = set()
        for mode in ("all rows", "row rule"):
            for path, (question, reaches) in _PATHS.items():
                out, seen = of_question[(mode, question)]
                with self.subTest(rights=mode, path=path):
                    if (mode, path) in _NOT_REACHED:
                        self.assertEqual((out.message_id, _figures(seen)), (_NOT_REACHED[(mode, path)], []), question)
                        not_reached.add((mode, path))
                    else:
                        self.assertTrue(out.text, f"{question!r} got no number: {out.message_id}")
                        if mode == "all rows" and path in _PREPARED_PATHS:
                            seen = built + seen
                        self.assertTrue(reaches(seen), f"{path} not reached by {question!r}: {seen}")
        print(f"not reached: {sorted(not_reached) or 'none'}")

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
