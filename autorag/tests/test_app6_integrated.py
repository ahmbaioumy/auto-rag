"""WO-APP6 point 5: ONE integrated test of the joined app WITHOUT doubles. Untested when written (builder runs no tests).

Real parts only: a small SQLite file with invented data, the real build (scan -> joins -> import -> G5 structure publish ->
review), the real admin calls (source review confirmation, saved confirmation), the real G5 RefreshCoordinator for a refresh,
the real AuthStore (users, roles, grants, sign-in, sessions), the real gate and AnswerOrchestrator, the real factory
(`answer_factory.build_engine`), `app_main.Answers` and the real web routes (`ui.server.create_app`). Nothing is monkeypatched;
the gate and the entrypoint are the ones the app builds. The settings service is the real one on a temporary settings file; the
source and the mask switch are saved with ConfigService.save, as the settings page saves them.
Every expected number comes from handwritten SQL on the same file.

WO-APP7 (R1-R4, untested when written): stored answers checked before every display (StoredAnswers), the waiting reply only
with rights on the proposed binding (WaitingMessage), rights on every referenced table before planning (PlanningRefusals), the
binding proof measured again or withdrawn by a refresh (BindingProofAfterRefresh; the pack has validation rule V1).

RED FIRST (what failed before these steps):
  * full rights: every valid data answer was refused at release (the release check rebuilt the identity with six fields and
    compared it with the ten-field identity of prepare);
  * table-only rights: prepare raised for a user with a grant on one table, and the web page showed HTTP 500;
  * after saving a confirmation / after a refresh: the privacy classification resp. the binding proof and the source review were
    not carried into the new generation, so the next question was refused or lost its measures;
  * a changed mask setting between prepare and release was not compared at release.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import re
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

import httpx

from fastapi.testclient import TestClient

from autorag import app_main
from autorag.engine import answer_factory as af
from autorag.engine import answer_model as am
from autorag.engine import config as cfg_mod
from autorag.engine import core_options
from autorag.engine.config import SETTINGS_LOCK
from autorag.engine import discovery
from autorag.engine import join_evidence as je
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_import as ki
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
from autorag.ui.server import _text as ui_text
from autorag.ui.server import create_app

SRC = "app6_src"
_PASSWORD = "Integrated test password 1"
_AMOUNT_Q = "What is total amount?"
_REFUND_Q = "What is total refund?"
_TEXT_Q = "What is the colour of the moon?"
_PACK: dict[str, Any] = {  # amount and refund_amount: no rule, the review's proposal confirmed by the admin call;
    "pack": {"id": "app6_integrated", "version": "1"},  # gross, net and tax: bound by the measured proof of rule V1 (R4)
    "standard_fields": {
        "amount": {"type": "amount", "unit": "count", "additivity": "additive"},
        "refund_amount": {"type": "amount", "unit": "count", "additivity": "additive"},
        "gross": {"type": "amount", "unit": "count", "additivity": "additive"},
        "net": {"type": "amount", "unit": "count", "additivity": "additive"},
        "tax": {"type": "amount", "unit": "count", "additivity": "additive"},
    },
    "validation_rules": [{"id": "V1", "rule": "gross = net + tax"}],
    "kpis": [
        {"id": "TOTAL_AMOUNT", "name": "total amount", "unit": "count", "formula": "SUM(amount)"},
        {"id": "TOTAL_GROSS", "name": "total gross", "unit": "count", "formula": "SUM(gross)"},
        {"id": "TOTAL_REFUND", "name": "total refund", "unit": "count", "formula": "SUM(refund_amount)"},
        # R3: a measure of the sale table whose saved filter is a dimension of the refund table (the two are not linked)
        {"id": "CROSS_SALES", "name": "cross sales", "unit": "count", "formula": "SUM(amount)", "where": "refund_zone = 'West'"},
    ],
    "answerable_metrics": ["TOTAL_AMOUNT", "TOTAL_REFUND", "CROSS_SALES", "TOTAL_GROSS"],
}
_GROSS_Q = "What is total gross?"
_CROSS_Q = "What is cross sales?"
_NUMBER = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?(?![\w.])")


def _db(path: Path) -> Path:
    """Invented data: two tables, so table-only rights can be told apart."""
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE sale (id INTEGER PRIMARY KEY, zone TEXT, amount INTEGER)")
        conn.executemany("INSERT INTO sale VALUES (?, ?, ?)",
                         [(i, ("West", "East", "North")[i % 3], (i * 7) % 50 + 1) for i in range(1, 31)])
        conn.execute("CREATE TABLE refund (id INTEGER PRIMARY KEY, zone TEXT, refund_amount INTEGER)")
        conn.executemany("INSERT INTO refund VALUES (?, ?, ?)",
                         [(i, ("West", "East", "North")[i % 3], (i * 11) % 40 + 3) for i in range(1, 31)])
        conn.execute("CREATE TABLE invoice (id INTEGER PRIMARY KEY, net INTEGER, tax INTEGER, gross INTEGER)")  # gross = net + tax
        conn.executemany("INSERT INTO invoice VALUES (?, ?, ?, ?)",
                         [(i, (i * 13) % 70 + 10, (i * 3) % 9 + 1, (i * 13) % 70 + 10 + (i * 3) % 9 + 1) for i in range(1, 31)])
    return path


def _candidate_db(case: unittest.TestCase, name: str) -> Path:
    folder = tempfile.TemporaryDirectory()
    case.addCleanup(folder.cleanup)
    return _db(Path(folder.name) / name)


def _settings(root: Path, db: Path) -> cfg_mod.ConfigService:
    """The REAL settings service on a temporary settings file; the source is saved like the settings page saves it."""
    svc = cfg_mod.ConfigService(user_config_path=root / "settings.yaml")
    connections = [{"id": SRC, "dialect": "sqlite", "server": "local", "database": str(db)}]
    svc.save({"sources": {"sql_connections": connections}, "privacy": {"mask_customer_data": True}})
    return svc


def _mask(svc: cfg_mod.ConfigService, enabled: bool) -> None:
    """An admin saving the mask switch (ConfigService.save takes the settings lock the release step holds)."""
    svc.save({"privacy": {"mask_customer_data": enabled}})


def _old_way(svc: cfg_mod.ConfigService) -> None:
    """The reading that stays as the fallback; the new Build is the delivered default."""
    core_options.write(core_options.options_file(svc.settings_file()), {"build_route.new_build": False})


class _App:
    """The app as app_main.run wires it, on temporary folders (no web server process: the routes run in-process)."""

    def __init__(self, case: unittest.TestCase) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        case.addCleanup(tmp.cleanup)
        self.case = case
        self.pack: dict[str, Any] = _PACK  # a test may give its own pack before build()
        self.root = Path(tmp.name)
        self.db = _db(self.root / "shop.sqlite")
        self.svc = _settings(self.root, self.db)
        self.cfg = self.svc.load()
        self.audit = AuditStore(self.root / "audit.sqlite")
        settings = dataclasses.replace(StoreSettings.from_config(self.svc), store_folder=str(self.root / "store"))
        self.store = KnowledgeStore(settings)
        self.source = kb.KnowledgeSource(SRC, self.connect)
        codec = SessionTokenCodec(generate_signing_key(self.svc), self.cfg, config_service=self.svc)
        self.auth = AuthStore(self.root / "auth_acl.sqlite", self.cfg, config_service=self.svc, codec=codec, audit_store=self.audit,
                              ledger_path=self.root / "revocation_ledger.jsonl")
        for role in ("analyst", "clerk"):
            self.auth.ensure_role(role)
        self.auth.create_user("ann", _PASSWORD, roles=("analyst",), must_change=False)  # rights on the whole source
        self.auth.create_user("cid", _PASSWORD, roles=("clerk",), must_change=False)  # rights on ONE table only
        self.auth.grant_resource("analyst", [SRC])
        self.auth.grant_resource("clerk", [f"{SRC}/sale"])

    def connect(self, allowed: Any) -> ReadOnlySqlConnector:
        return ReadOnlySqlConnector.for_sqlite(self.db, allowed_tables=list(allowed), config_service=self.svc)

    def build(self) -> None:
        kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg, audit_store=self.audit, pack=self.pack)

    def confirm_review(self) -> None:
        review = sr.read_reviews(self.store, self.store.active_generation())[SRC]
        sr.confirm(self.store, SRC, expected_fingerprint=review["fingerprint"])

    def refresh(self, prove: bool = False) -> None:
        """A refresh of the source through the real G5 RefreshCoordinator: read the source again, publish one capture. `prove`:
        the refresh measures the binding proof again before it publishes (knowledge_build.refresh_prover)."""
        catalog = self.connect([])
        try:
            snapshot = discovery.scan(catalog, data_connector_factory=self.connect, config_service=self.svc, config=self.cfg,
                                      audit_store=self.audit, write_output=False)
        finally:
            catalog.close()
        evidence = je.propose_joins(snapshot, data_connector_factory=self.connect, config_service=self.svc, config=self.cfg,
                                    audit_store=self.audit)
        imported = ki.import_knowledge(config=self.cfg, config_service=self.svc, snapshot=snapshot, snapshot_label=SRC,
                                       relationships=evidence)
        prover = kb.refresh_prover(self.source, self.pack, self.store, self.svc) if prove else None
        coordinator = kref.RefreshCoordinator(self.store, config_service=self.svc, binding_prover=prover)
        capture = coordinator.build_structure_capture(SRC, snapshot, imported.items,
                                                      str(snapshot.content_sha256 or discovery.snapshot_content_sha256(snapshot)))
        published = coordinator.publish([capture], f"refresh-{SRC}-{self.store.active_generation()}")
        self.case.assertTrue(published.published, published)

    def parts(self) -> tuple[pg.PolicyGate, kref.AnswerOrchestrator, app_main.Answers]:
        """gate -> entrypoint -> engine exactly as app_main.run makes them."""
        generation = self.store.active_generation()
        hidden = kb.read_hidden_names(self.store, generation)
        snapshot = kb.read_structure(self.store, generation, SRC)
        egress = EgressGuard.from_config(self.cfg, config_service=self.svc, audit_db_path=self.root / "audit.sqlite",
                                         last_block_path=self.root / "egress_block.json")
        connector = ReadOnlySqlConnector.for_sqlite(self.db, allowed_tables=list(kb.allowed_tables(snapshot, hidden)),
                                                    config_service=self.svc, audit_store=self.audit, egress_guard=egress)
        self.case.addCleanup(connector.close)
        gate = af.make_gate(self.svc, AuthPolicySource(self.auth))
        entrypoint = kref.AnswerOrchestrator(self.store, AuthAcl(self.auth, gate), config_service=self.svc)
        engine = af.build_engine(config_service=self.svc, pack=self.pack, source_id=SRC, store=self.store, connector=connector,
                                 egress=egress, audit=self.audit, gate=gate, entrypoint=entrypoint, hidden_names=hidden)  # type: ignore[arg-type]
        return gate, entrypoint, app_main.Answers(engine, None, gate, entrypoint=entrypoint)

    def web(self, answers: app_main.Answers) -> TestClient:
        app = create_app(self.svc, self.auth, self.auth.codec, answers)
        app.state.bound_port = 8000
        return TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False)

    def total(self, table: str, column: str) -> Decimal:
        with closing(sqlite3.connect(self.db)) as conn, conn:
            return Decimal(str(conn.execute(f"SELECT SUM({column}) FROM {table}").fetchone()[0]))  # noqa: S608 - fixed names


_HEADERS = {"Host": "127.0.0.1:8000", "Origin": "http://127.0.0.1:8000", "Content-Type": "application/x-www-form-urlencoded"}


def _sign_in(case: unittest.TestCase, client: TestClient, user: str) -> None:
    client.cookies.clear()
    client.get("/login", headers={"Host": "127.0.0.1:8000"})
    sent = client.post("/login", data={"username": user, "password": _PASSWORD, "csrf_token": client.cookies["csrf"]}, headers=_HEADERS)
    case.assertEqual(sent.status_code, 303, sent.text[:300])
    case.assertEqual(sent.headers.get("location"), "/chat")


def _ask(case: unittest.TestCase, client: TestClient, question: str, conversation: str = "") -> str:
    data = {"question": question, "csrf_token": client.cookies["csrf"], **({"conversation_id": conversation} if conversation else {})}
    page = client.post("/ask", data=data, headers=_HEADERS)
    case.assertEqual(page.status_code, 200, page.text[:500])  # answers and refusals alike: never 500
    case.assertNotIn("error-card", page.text)
    return page.text


def _numbers(html: str) -> set[Decimal]:
    return {Decimal(found.replace(",", "")) for found in _NUMBER.findall(html)}


def _last_answer(html: str) -> str:
    return html[html.rfind("<article>"):]


def _conversation(html: str) -> str:
    found = re.search(r'name="conversation_id" value="([^"]+)"', html)
    assert found is not None, html[:500]
    return found.group(1)


def _reopen(client: TestClient, conversation: str) -> str:
    return client.get(f"/chat?conversation_id={conversation}", headers={"Host": "127.0.0.1:8000"}).text


def _articles(html: str) -> list[str]:
    return re.findall(r"<article>.*?</article>", html, flags=re.S)


class IntegratedApp(unittest.TestCase):
    """VALIDATED proof list: full rights, table-only rights, a text question, after saving a confirmation, after a refresh, a mask
    change between prepare and release, and a request that is not signed in."""

    def setUp(self) -> None:
        self.app = _App(self)
        self.app.build()
        self.app.confirm_review()
        self.gate, self.entry, self.answers = self.app.parts()
        self.client = self.app.web(self.answers)

    def test_a_held_settings_lock_delays_only_the_page_that_needs_it(self) -> None:
        _sign_in(self, self.client, "ann")
        ident = re.search(r'id="conversation-id"[^>]*value="([^"]+)"', _ask(self, self.client, _AMOUNT_Q)).group(1)
        cookies = dict(self.client.cookies)
        held = threading.Event()

        def hold() -> None:  # as a settings save or the daily update does
            with SETTINGS_LOCK:
                held.set()
                time.sleep(3.0)

        async def scenario() -> tuple[float, float, str]:
            transport = httpx.ASGITransport(app=self.client.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000", cookies=cookies) as browser:
                holder = threading.Thread(target=hold)
                holder.start()
                held.wait(5)
                began = time.perf_counter()
                waiting = asyncio.create_task(browser.get("/chat", params={"conversation_id": ident}))
                await asyncio.sleep(0.05)
                other = await browser.get("/logout", headers={"Host": "127.0.0.1:8000"})  # a user's own cheap page (the frame closes /login to a signed-in user)
                quick = time.perf_counter() - began  # from before the waiting page: a frozen server must count
                self.assertEqual(other.status_code, 200)
                page = await waiting
                slow = time.perf_counter() - began
                holder.join()
                return quick, slow, page.text

        quick, slow, page = asyncio.run(scenario())
        print(f"LOCK_HELD_3S other_page={quick:.3f}s page_needing_rights={slow:.3f}s")
        self.assertLess(quick, 1.0)
        self.assertGreater(slow, 2.0)
        self.assertIn(self.app.total("sale", "amount"), _numbers(_last_answer(page)))

    def test_a_network_guard_stop_is_shown_as_a_safety_stop(self) -> None:
        _sign_in(self, self.client, "ann")
        with mock.patch.object(EgressGuard, "is_healthy", return_value=False):  # the real engine refuses through the real guard
            page = self.client.post("/ask", data={"question": _AMOUNT_Q, "csrf_token": self.client.cookies["csrf"]},
                                    headers=_HEADERS)
        self.assertEqual(page.status_code, 503, page.text[:500])
        self.assertIn("safety-stop", page.text)
        self.assertNotIn("Try again", page.text)

    def test_full_rights_get_the_right_number(self) -> None:
        _sign_in(self, self.client, "ann")
        answer = _last_answer(_ask(self, self.client, _AMOUNT_Q))
        self.assertIn(self.app.total("sale", "amount"), _numbers(answer), answer)
        direct = self.answers.ask("ann", "kind", _AMOUNT_Q)  # the real engine says which values may be grouped
        self.assertEqual(direct.amount_labels, ("total amount",))
        refund = _last_answer(_ask(self, self.client, _REFUND_Q))
        self.assertIn(self.app.total("refund", "refund_amount"), _numbers(refund), refund)

    def test_pending_database_keeps_old_answer_across_restart_and_refresh_then_builds_new_data(self) -> None:
        from autorag.ui.sources_pages import SourcesController

        _sign_in(self, self.client, "ann")
        old_total = self.app.total("sale", "amount")
        old_choice = self.app.svc.load().get("sources.selected_tables")
        other = _candidate_db(self, "other.sqlite")
        with closing(sqlite3.connect(other)) as db, db:
            db.execute("UPDATE sale SET amount = amount + 1000")
        changed = mock.Mock()
        controller = SourcesController(self.app.svc, store=self.app.store, pack=self.app.pack, audit=self.app.audit,
                                       on_published=changed,
                                       on_unavailable=mock.Mock(), data_root=self.app.root)
        controller.test_and_save({"id": SRC, "name": "Other", "dialect": "sqlite", "database": str(other)})
        self.assertEqual(str(self.app.svc.load().get("sources.sql_connections")[0]["database"]), str(self.app.db))
        self.assertIn(old_total, _numbers(_last_answer(_ask(self, self.client, _AMOUNT_Q))))
        restarted = SourcesController(self.app.svc, store=self.app.store, data_root=self.app.root)
        self.assertTrue(restarted.pending_source_change)
        from autorag.engine.app_update import create_update_service
        update = create_update_service(store=self.app.store, source=self.app.source, pack=self.app.pack,
                                       config_service=self.app.svc, audit=self.app.audit)
        self.addCleanup(update.stop)
        self.assertTrue(update.supervisor.run_now("by_hand"))
        self.assertEqual(self.app.svc.load().get("sources.selected_tables"), old_choice)
        _gate, _entry, answers = self.app.parts()
        restarted_client = self.app.web(answers)
        _sign_in(self, restarted_client, "ann")
        self.assertIn(old_total, _numbers(_last_answer(_ask(self, restarted_client, _AMOUNT_Q))))
        restarted.on_published = changed  # as the running app wires it
        restarted.confirm_local_storage("admin")
        restarted.save_tables(["sale", "refund", "invoice"], SRC)
        restarted._run_build_locked()
        self.assertTrue(changed.called)
        self.app.db, self.app.cfg = other, self.app.svc.load()
        _gate, _entry, answers = self.app.parts()
        built_client = self.app.web(answers)
        _sign_in(self, built_client, "ann")
        new_total = self.app.total("sale", "amount")
        self.assertNotEqual(old_total, new_total)
        self.assertIn(new_total, _numbers(_last_answer(_ask(self, built_client, _AMOUNT_Q))))

    def test_pending_database_with_missing_previous_file_disconnects_answers_after_restart(self) -> None:
        from autorag.ui.sources_pages import SourcesController

        other = _candidate_db(self, "other-missing-check.sqlite")
        disconnected = mock.Mock()
        controller = SourcesController(self.app.svc, store=self.app.store, pack=self.app.pack,
                                       audit=self.app.audit, on_unavailable=disconnected, data_root=self.app.root)
        controller.test_and_save({"id": SRC, "name": "Other", "dialect": "sqlite", "database": str(other)})
        self.assertTrue(controller.pending_source_change)
        self.app.db.unlink()
        restarted_disconnect = mock.Mock()
        SourcesController(self.app.svc, store=self.app.store, pack=self.app.pack,
                          audit=self.app.audit, on_unavailable=restarted_disconnect, data_root=self.app.root)
        restarted_disconnect.assert_called_once_with()

    def test_pending_replacement_lists_candidate_tables_as_ticked_until_choice_is_saved(self) -> None:
        from autorag.ui.sources_pages import SourcesController

        other = _candidate_db(self, "candidate-tables.sqlite")
        with closing(sqlite3.connect(other)) as db, db:
            db.execute("CREATE TABLE bonus (id INTEGER PRIMARY KEY, amount INTEGER)")
            db.executemany("INSERT INTO bonus VALUES (?, ?)", [(1, 31), (2, 47)])
        controller = SourcesController(self.app.svc, store=self.app.store, pack=self.app.pack,
                                       audit=self.app.audit, on_published=mock.Mock(), data_root=self.app.root)
        controller.test_and_save({"id": SRC, "name": "Candidate", "dialect": "sqlite", "database": str(other)})
        preview = controller.preview_tables(SRC)
        names = {row["name"] for row in preview["tables"]}
        self.assertIn("bonus", names)
        self.assertEqual(preview["selected"], names)
        self.assertFalse(controller.choice_saved(SRC))

    def test_pending_build_crash_gap_recovers_the_last_published_generation(self) -> None:
        from autorag.ui.sources_pages import SourcesController

        other = _candidate_db(self, "candidate-crash-gap.sqlite")
        with closing(sqlite3.connect(other)) as db, db:
            db.execute("UPDATE sale SET amount = amount + 1000")
        controller = SourcesController(self.app.svc, store=self.app.store, pack=self.app.pack,
                                       audit=self.app.audit, on_published=mock.Mock(), data_root=self.app.root)
        controller.test_and_save({"id": SRC, "name": "Candidate", "dialect": "sqlite", "database": str(other)})
        controller.save_tables(["sale", "refund", "invoice"], SRC)
        controller.confirm_local_storage("admin")
        previous = self.app.store.active_generation()
        at_settings_commit, release_commit = threading.Event(), threading.Event()
        real_save = self.app.svc.save

        def interrupt_after_generation(updates: dict[str, Any]) -> None:
            connections = updates.get("sources", {}).get("sql_connections")
            if connections and Path(str(connections[0].get("database"))) == other.resolve():  # saved as the full path
                at_settings_commit.set()
                release_commit.wait(timeout=120)
                raise SystemExit("simulated process loss")
            real_save(updates)
        _old_way(self.app.svc)
        with mock.patch.object(self.app.svc, "save", side_effect=interrupt_after_generation):
            controller.start_build()
            self.assertTrue(at_settings_commit.wait(timeout=120))
            release_commit.set()
            self.assertTrue(controller._run_lock.acquire(timeout=120))
            controller._run_lock.release()
            with self.app.store.coordination_lock():
                restarted = SourcesController(self.app.svc, store=self.app.store, data_root=self.app.root)
                self.assertEqual(self.app.store.active_generation(), previous)
                self.assertTrue(restarted.pending_source_change)

    def test_chat_answers_old_pinned_pair_during_pending_source_settings_commit(self) -> None:
        from autorag.ui.sources_pages import SourcesController

        other = _candidate_db(self, "candidate-chat-lock.sqlite")
        with closing(sqlite3.connect(other)) as db, db:
            db.execute("UPDATE sale SET amount = amount + 1000")
        controller = SourcesController(self.app.svc, store=self.app.store, pack=self.app.pack,
                                       audit=self.app.audit, on_published=mock.Mock(), data_root=self.app.root)
        controller.test_and_save({"id": SRC, "name": "Candidate", "dialect": "sqlite", "database": str(other)})
        controller.save_tables(["sale", "refund", "invoice"], SRC)
        controller.confirm_local_storage("admin")
        _gate, _entry, answers = self.app.parts()
        answer_started, at_settings_commit, release_commit = threading.Event(), threading.Event(), threading.Event()
        real_ask, real_save = answers.ask, self.app.svc.save

        def observed_ask(*args: Any, **kwargs: Any) -> Any:
            answer_started.set()
            return real_ask(*args, **kwargs)

        def delayed_settings_commit(updates: dict[str, Any]) -> None:
            connections = updates.get("sources", {}).get("sql_connections")
            if connections and Path(str(connections[0].get("database"))) == other.resolve():  # saved as the full path
                at_settings_commit.set()
                release_commit.wait(timeout=120)
            real_save(updates)

        answers.ask = observed_ask
        client = create_app(self.app.svc, self.app.auth, self.app.auth.codec, answers, sources=controller)
        client.state.bound_port = 8000
        web = TestClient(client, base_url="http://127.0.0.1:8000", follow_redirects=False)
        _sign_in(self, web, "ann")
        request_done, request_result = threading.Event(), []
        _old_way(self.app.svc)
        with mock.patch.object(self.app.svc, "save", side_effect=delayed_settings_commit):
            controller.start_build()
            self.assertTrue(at_settings_commit.wait(timeout=120))

            def ask_during_commit() -> None:
                request_result.append(_ask(self, web, _AMOUNT_Q))
                request_done.set()

            request = threading.Thread(target=ask_during_commit)
            request.start()
            self.assertTrue(request_done.wait(timeout=120))
            self.assertTrue(answer_started.is_set())
            self.assertIn(self.app.total("sale", "amount"), _numbers(_last_answer(request_result[0])))
            release_commit.set()
            self.assertTrue(controller._run_lock.acquire(timeout=120))
            controller._run_lock.release()
            request.join(timeout=120)
        self.assertFalse(request.is_alive())
        self.assertTrue(request_done.is_set())
        self.assertIn(self.app.total("sale", "amount"), _numbers(_last_answer(request_result[0])))

    def test_table_choice_keeps_last_good_answers_until_build_then_excludes_removed_table(self) -> None:
        from autorag.ui.sources_pages import SourcesController

        _sign_in(self, self.client, "ann")
        old_refund = self.app.total("refund", "refund_amount")
        published = mock.Mock()
        controller = SourcesController(self.app.svc, store=self.app.store, pack=self.app.pack, audit=self.app.audit,
                                       on_published=published,
                                       data_root=self.app.root / "appdata")  # the database is not in the app's own folder
        controller.save_tables(["sale"], SRC)
        self.assertEqual(self.app.svc.load().get("sources.selected_tables"), [])
        self.assertIn(old_refund, _numbers(_last_answer(_ask(self, self.client, _REFUND_Q))))
        controller._run_build_locked()
        self.assertTrue(published.called)
        self.assertEqual(self.app.svc.load().get("sources.selected_tables"), ["sale"])
        _gate, _entry, answers = self.app.parts()
        client = self.app.web(answers)
        _sign_in(self, client, "ann")
        refused = _last_answer(_ask(self, client, _REFUND_Q))
        self.assertNotIn(old_refund, _numbers(refused))

    def test_table_only_rights_answer_that_table_and_refuse_the_other(self) -> None:
        _sign_in(self, self.client, "cid")
        allowed = _last_answer(_ask(self, self.client, _AMOUNT_Q))
        self.assertIn(self.app.total("sale", "amount"), _numbers(allowed), allowed)
        other = _last_answer(_ask(self, self.client, _REFUND_Q))
        self.assertNotIn(self.app.total("refund", "refund_amount"), _numbers(other), other)
        self.assertIn("PLAN-SAY-NOT-FOUND", other)  # T7: forbidden reads like a figure that does not exist; the refusal shows its id
        self.assertIn('class="message-id"', other)

    def test_text_question_gets_a_clear_message_not_an_error(self) -> None:
        _sign_in(self, self.client, "ann")
        answer = _last_answer(_ask(self, self.client, _TEXT_Q))
        self.assertTrue(any(mid in answer for mid in ("MSG-KNW-01", "MSG-SEM-", "PLAN-SAY-NOT-FOUND")), answer)
        shown = re.sub(r'<input type="hidden"[^>]*>', "", answer)  # the random form tokens can hold any digits
        self.assertNotIn(str(self.app.total("sale", "amount")), shown)

    def test_after_saving_a_confirmation_files_survive_and_the_number_is_right(self) -> None:
        before = self.app.store.active_generation()
        names_before = set(self.app.store.active_file_names())
        choice = am.Confirmation(am.Q_BINDING, "amount", table="sale", column="amount", additivity="additive")
        kb.save_confirmations(self.app.store, [choice])
        self.assertGreater(self.app.store.active_generation(), before)
        self.assertLessEqual(names_before, set(self.app.store.active_file_names()))  # classification, hidden names, proof, review
        with self.app.store.reader_for(self.app.store.active_generation()) as reader:
            items = reader.read_items()
        self.assertIn(choice, kb.confirmations_from_items(items))
        self.assertTrue(sr.accepted(items, SRC))  # the review confirmation is still there
        _sign_in(self, self.client, "ann")
        answer = _last_answer(_ask(self, self.client, _AMOUNT_Q))
        self.assertIn(self.app.total("sale", "amount"), _numbers(answer), answer)

    def test_after_a_refresh_files_survive_and_the_new_number_is_right(self) -> None:
        with closing(sqlite3.connect(self.app.db)) as conn, conn:  # the data changes, then the source is refreshed
            conn.executemany("INSERT INTO sale VALUES (?, ?, ?)", [(i, "West", i % 9 + 2) for i in range(31, 41)])
        names_before = set(self.app.store.active_file_names())
        self.app.refresh()
        self.assertLessEqual(names_before, set(self.app.store.active_file_names()))
        self.assertIn(kb.PROOF_FILE, self.app.store.active_file_names())  # the binding proof survives a refresh
        self.assertIn(sr.REVIEW_FILE, self.app.store.active_file_names())
        with self.app.store.reader_for(self.app.store.active_generation()) as reader:
            self.assertTrue(sr.accepted(reader.read_items(), SRC))  # the admin decision survives a refresh
        _sign_in(self, self.client, "ann")
        answer = _last_answer(_ask(self, self.client, _AMOUNT_Q))
        self.assertIn(self.app.total("sale", "amount"), _numbers(answer), answer)

    def test_mask_setting_changed_between_prepare_and_release_is_refused(self) -> None:
        resources = (f"{SRC}/sale/amount",)
        ready = self.entry.prepare("mask check", "ann", source_ids=(SRC,), resource_ids=(f"{SRC}/sale",))
        kept = pg.release(self.gate, pg.AnswerCache(), ready, resources, "released", current=self.entry.release_identity)
        self.assertEqual((kept.response, kept.message_id), ("released", None))  # unchanged settings: released
        handoff = self.entry.prepare("mask check", "ann", source_ids=(SRC,), resource_ids=(f"{SRC}/sale",))
        self.addCleanup(_mask, self.app.svc, True)
        _mask(self.app.svc, False)  # an admin saves the mask switch off while the answer is on its way
        cache = pg.AnswerCache()
        refused = pg.release(self.gate, cache, handoff, resources, "released", current=self.entry.release_identity)
        self.assertEqual((refused.response, refused.message_id), (None, pg.MSG_PRIVACY_CHANGED))
        self.assertEqual(len(cache), 0)  # nothing cached

    def test_not_signed_in_gets_the_sign_in_page_and_no_answer(self) -> None:
        self.client.cookies.clear()
        self.client.get("/login", headers={"Host": "127.0.0.1:8000"})
        page = self.client.post("/ask", data={"question": _AMOUNT_Q, "csrf_token": self.client.cookies.get("csrf", "")}, headers=_HEADERS)
        self.assertEqual(page.status_code, 303)
        self.assertEqual(page.headers.get("location"), "/login")
        self.assertNotIn(str(self.app.total("sale", "amount")), page.text)
        chat = self.client.get("/chat", headers={"Host": "127.0.0.1:8000"})
        self.assertEqual((chat.status_code, chat.headers.get("location")), (303, "/login"))


class StoredAnswers(unittest.TestCase):
    """R1: a stored answer is checked against the identity in force now before every display (the first one included)."""

    def setUp(self) -> None:
        self.app = _App(self)
        self.app.build()
        self.app.confirm_review()
        self.gate, self.entry, self.answers = self.app.parts()
        self.client = self.app.web(self.answers)
        _sign_in(self, self.client, "ann")
        first = _ask(self, self.client, _AMOUNT_Q)
        self.assertIn(self.app.total("sale", "amount"), _numbers(_last_answer(first)), first)
        self.conversation = _conversation(first)
        self.gone = ui_text(self.app.svc, "UI-ANSWER-NO-LONGER-AVAILABLE")

    def _hide(self, name: str) -> None:
        generation = self.app.store.active_generation()
        names = sorted({*kb.read_hidden_names(self.app.store, generation), name})
        kb.republish(self.app.store, generation, add_files={kb.HIDDEN_NAMES_FILE: json.dumps(names).encode("utf-8")})

    def test_unchanged_identity_shows_the_answer_again(self) -> None:
        page = _reopen(self.client, self.conversation)
        self.assertIn(self.app.total("sale", "amount"), _numbers(page))
        self.assertNotIn(self.gone, page)

    def test_a_name_hidden_later_hides_the_answer_and_cleans_the_question(self) -> None:
        self._hide("amount")
        page = _reopen(self.client, self.conversation)
        self.assertNotIn(self.app.total("sale", "amount"), _numbers(page), page)
        self.assertIn(self.gone, page)
        self.assertNotIn(_AMOUNT_Q, page)  # neither in the history list nor in the transcript
        self.assertNotIn("total amount", page.lower())

    def test_a_changed_mask_setting_hides_the_answer(self) -> None:
        self.addCleanup(_mask, self.app.svc, True)
        _mask(self.app.svc, False)
        page = _reopen(self.client, self.conversation)
        self.assertNotIn(self.app.total("sale", "amount"), _numbers(page), page)
        self.assertIn(self.gone, page)

    def test_rights_narrowed_elsewhere_keep_the_answer(self) -> None:
        self.app.auth.revoke_resource("analyst", [SRC])
        self.app.auth.grant_resource("analyst", [f"{SRC}/sale"])  # all the answer used is still readable
        page = _reopen(self.client, self.conversation)
        self.assertIn(self.app.total("sale", "amount"), _numbers(page), page)
        self.assertNotIn(self.gone, page)

    def test_changed_rights_hide_the_answer(self) -> None:
        self.app.auth.revoke_resource("analyst", [SRC])
        self.app.auth.grant_resource("analyst", [f"{SRC}/refund"])  # the right to what the answer used is taken away
        page = _reopen(self.client, self.conversation)
        self.assertNotIn(self.app.total("sale", "amount"), _numbers(page), page)
        self.assertIn(self.gone, page)

    def test_a_refresh_with_the_same_classification_keeps_the_history(self) -> None:
        before = self.app.total("sale", "amount")
        with closing(sqlite3.connect(self.app.db)) as conn, conn:  # the daily refresh: new rows, same columns and tags
            conn.executemany("INSERT INTO sale VALUES (?, ?, ?)", [(i, "East", i % 7 + 1) for i in range(31, 36)])
        self.app.refresh()
        page = _reopen(self.client, self.conversation)
        self.assertIn(before, _numbers(page), page)  # the old answer, shown with the time it was read
        self.assertNotIn(self.gone, page)

    def test_the_same_text_under_another_identity_releases_only_its_own_turn(self) -> None:
        self.addCleanup(_mask, self.app.svc, True)
        _mask(self.app.svc, False)
        second = _ask(self, self.client, _AMOUNT_Q, self.conversation)  # the same answer text, released under mask off
        turns = _articles(second)
        self.assertEqual(len(turns), 2, second)
        self.assertIn(self.gone, turns[0])  # made under mask on: not shown now
        self.assertIn(self.app.total("sale", "amount"), _numbers(turns[1]))  # made under mask off: shown
        _mask(self.app.svc, True)
        turns = _articles(_reopen(self.client, self.conversation))
        self.assertIn(self.gone, turns[1])  # the turn made under mask off can not borrow the first turn's identity
        self.assertIn(self.app.total("sale", "amount"), _numbers(turns[0]))  # its own identity holds again: shown

    def test_a_release_record_never_vouches_for_another_text(self) -> None:
        out = self.answers.ask("ann", "c", _AMOUNT_Q)
        self.assertTrue(self.answers.can_release("ann", {"text": out.text, "release_id": out.release_id}))
        self.assertFalse(self.answers.can_release("ann", {"text": "another text", "release_id": out.release_id}))
        self.assertFalse(self.answers.can_release("ann", {"text": out.text}))  # no release id: unknown
        self.assertFalse(self.answers.can_release("cid", {"text": out.text, "release_id": out.release_id}))


class WaitingMessage(unittest.TestCase):
    """R2: the "waits for the admin" reply only for a user with rights on every table of the proposed binding; everybody else gets
    exactly the reply of an unknown word (same id, same wording pattern, the measure's name never shown)."""

    def setUp(self) -> None:
        self.app = _App(self)
        self.app.build()  # the review is NOT confirmed: both measures wait for the admin
        self.gate, self.entry, self.answers = self.app.parts()

    def test_full_rights_get_the_waiting_reply(self) -> None:
        out = self.answers.ask("ann", "c", _REFUND_Q)
        self.assertEqual(out.message_id, "MSG-KNW-04")

    def test_no_rights_on_the_binding_table_get_the_unknown_word_reply(self) -> None:
        own = self.answers.ask("cid", "c", _AMOUNT_Q)  # cid has the sale table: told that it waits
        self.assertEqual(own.message_id, "MSG-KNW-04")
        other = self.answers.ask("cid", "c", _REFUND_Q)  # the refund table is not cid's
        unknown = self.answers.ask("cid", "c", "What is total quorble?")  # a word nobody knows
        self.assertNotEqual(other.message_id, "MSG-KNW-04")
        self.assertEqual(other.message_id, unknown.message_id)
        self.assertEqual(other.kind, unknown.kind)
        self.assertEqual(other.message.replace("refund", "quorble"), unknown.message)
        self.assertNotIn("TOTAL_REFUND", other.message)
        self.assertNotIn("refund_amount", other.message)


class PlanningRefusals(unittest.TestCase):
    """R3: rights on every table a measure refers to are checked before planning; without them the general denial, never a
    planner refusal that names the other table, its columns or its measures."""

    def setUp(self) -> None:
        self.app = _App(self)
        self.app.build()
        self.app.confirm_review()
        self.gate, self.entry, self.answers = self.app.parts()

    def test_a_measure_reading_a_table_without_rights_gets_the_general_denial(self) -> None:
        out = self.answers.ask("cid", "c", _CROSS_Q)  # cid has the sale table only; the saved filter reads the refund table
        self.assertIn(out.message_id, (pg.MSG_DENIED, "MSG-SEM-31", "PLAN-SAY-NOT-FOUND"), out)  # B2/T7: the coordinator may refuse first (all tables)
        shown = " ".join((out.text, out.message, out.scope, *(str(v) for v in out.refused_words))).lower()
        for name in ("refund", "refund_zone", "refund_amount", "total refund"):
            self.assertNotIn(name, shown)

    def test_with_rights_on_both_tables_the_planner_tells_why(self) -> None:
        out = self.answers.ask("ann", "c", _CROSS_Q)
        self.assertNotEqual(out.message_id, pg.MSG_DENIED, out)  # the planner's own refusal (the tables are not linked)
        self.assertNotIn(str(self.app.total("sale", "amount")), out.text)


class BindingProofAfterRefresh(unittest.TestCase):
    """R4: gross, net and tax are bound by the measured proof of V1 in generation 1. Data that breaks the rule, then a refresh: no
    number for total gross (with or without measuring again). An unchanged table keeps its proof."""

    def setUp(self) -> None:
        self.app = _App(self)
        self.app.build()
        self.app.confirm_review()

    def _gross(self) -> tuple[Any, Decimal]:
        _gate, _entry, answers = self.app.parts()
        return answers.ask("ann", "c", _GROSS_Q), self.app.total("invoice", "gross")

    def _break_the_rule(self) -> None:
        with closing(sqlite3.connect(self.app.db)) as conn, conn:  # half of the rows no longer hold gross = net + tax
            conn.execute("UPDATE invoice SET gross = gross + 5 WHERE id % 2 = 0")

    def test_generation_one_answers_on_the_proof(self) -> None:
        out, total = self._gross()
        self.assertIn(total, _numbers(out.text), out)

    def test_broken_rule_and_a_refresh_without_measuring_give_no_number(self) -> None:
        before = self.app.total("invoice", "gross")
        self._break_the_rule()
        self.app.refresh()
        out, total = self._gross()
        self.assertIsNotNone(out.message_id, out)
        self.assertFalse({total, before} & _numbers(out.text), out)
        proof = kb.read_proof(self.app.store, self.app.store.active_generation())
        self.assertNotIn("gross", {e.subject for e in proof.bound})  # withdrawn, not carried
        self.assertIn((am.Q_BINDING, "gross", am.R_PROOF_OUTDATED), {(d.kind, d.subject, d.reason) for d in proof.doubts})

    def test_broken_rule_and_a_refresh_that_measures_again_give_no_number(self) -> None:
        self._break_the_rule()
        self.app.refresh(prove=True)
        out, total = self._gross()
        self.assertIsNotNone(out.message_id, out)
        self.assertNotIn(total, _numbers(out.text), out)

    def test_new_rows_that_keep_the_rule_are_measured_again_and_answered(self) -> None:
        with closing(sqlite3.connect(self.app.db)) as conn, conn:
            conn.executemany("INSERT INTO invoice VALUES (?, ?, ?, ?)", [(i, i + 20, i % 4 + 2, i + 20 + i % 4 + 2) for i in range(31, 36)])
        self.app.refresh(prove=True)
        out, total = self._gross()
        self.assertIn(total, _numbers(out.text), out)

    def test_an_unchanged_table_keeps_its_proof(self) -> None:
        with closing(sqlite3.connect(self.app.db)) as conn, conn:  # only the sale table changes
            conn.executemany("INSERT INTO sale VALUES (?, ?, ?)", [(i, "North", i % 5 + 1) for i in range(31, 34)])
        self.app.refresh(prove=True)  # B4: kept because it is measured again (the production refresh), never by digest
        out, total = self._gross()
        self.assertIn(total, _numbers(out.text), out)

    def test_an_admin_choice_the_measured_rule_now_contradicts_is_asked_again(self) -> None:
        kb.save_confirmations(self.app.store, [am.Confirmation(am.Q_BINDING, "gross", table="invoice", column="gross",
                                                               additivity="additive")])
        self.assertIn(self.app.total("invoice", "gross"), _numbers(self._gross()[0].text))  # the admin's own choice answers
        self._break_the_rule()
        self.app.refresh(prove=True)
        out, total = self._gross()
        self.assertIsNotNone(out.message_id, out)
        self.assertNotIn(total, _numbers(out.text), out)


if __name__ == "__main__":
    unittest.main()
