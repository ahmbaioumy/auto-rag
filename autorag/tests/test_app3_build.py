"""WO-APP3 point D / WO-APP5 point 2: build_knowledge = scan -> propose_joins -> import_knowledge -> G5 structure publish
(per-source classification, read times, structure snapshot) -> binding proof + hidden names + source review.
A failed build keeps the old generation; progress is reported per step. The source is a configured SQL source (G5 owner rule)."""

from __future__ import annotations

import dataclasses
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from typing import Any

from autorag.engine import answer_model as am
from autorag.engine import config as cfg_mod
from autorag.engine import item_gate
from autorag.engine import knowledge_build as kb
from autorag.engine import app_sources
from autorag.engine import knowledge_refresh as kref
from autorag.engine.knowledge_store import KnowledgeStore, StoreRefusedError, StoreSettings
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.testsupport import g3_netguard

_SQL = [
    "CREATE TABLE zone (zone_id INTEGER PRIMARY KEY, zone_label NVARCHAR(20))",
    "CREATE TABLE sale (sale_id INTEGER PRIMARY KEY, zone_id INTEGER REFERENCES zone(zone_id), amount INTEGER)",
    "CREATE TABLE bill (bill_id INTEGER PRIMARY KEY, gross INTEGER, net INTEGER, tax INTEGER)",
]
_PACK = {"standard_fields": {f: {"type": "count", "additivity": "additive"} for f in ("gross", "net", "tax")},
         "validation_rules": [{"id": "V1", "rule": "gross = net + tax, within 1%"}]}


def _service(db: Path) -> cfg_mod.ConfigService:
    base = cfg_mod.ConfigService()
    data = base.load().to_dict()
    data["sources"]["sql_connections"] = [{"id": "src", "dialect": "sqlite", "server": "local", "database": str(db)}]
    built = base._validate_and_build(data)  # noqa: SLF001 - the settings an admin would save

    class _Svc(cfg_mod.ConfigService):
        def load(self, overrides: Any = None):  # type: ignore[override]
            return built

    return _Svc(user_config_path=db.parent / "settings.yaml")  # a saved table choice needs a settings file


class BuildKnowledge(unittest.TestCase):
    def setUp(self) -> None:
        self._net = g3_netguard.sockets_blocked()
        self._net.__enter__()
        self.addCleanup(self._net.__exit__, None, None, None)
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        db = self.db = self.root / "shop.sqlite"
        conn = sqlite3.connect(db)
        for statement in _SQL:
            conn.execute(statement)
        conn.executemany("INSERT INTO zone VALUES (?, ?)", [(1, "West"), (2, "East")])
        conn.executemany("INSERT INTO sale VALUES (?, ?, ?)", [(i, i % 2 + 1, i * 10) for i in range(1, 9)])
        conn.executemany("INSERT INTO bill VALUES (?, ?, ?, ?)",
                         [(i, (i * 7) % 23 + 1 + (i * 3) % 5, (i * 7) % 23 + 1, (i * 3) % 5) for i in range(1, 61)])
        conn.commit()
        conn.close()
        self.svc = _service(db)
        self.cfg = self.svc.load()
        settings = dataclasses.replace(StoreSettings.from_config(self.svc), store_folder=str(self.root / "store"))
        self.store = KnowledgeStore(settings)
        self.source = kb.KnowledgeSource(
            "src", lambda allowed: ReadOnlySqlConnector.for_sqlite(db, allowed_tables=list(allowed), config_service=self.svc))

    def test_build_publishes_items_structure_classification_and_hidden_names(self) -> None:
        steps: list[tuple[str, int, int]] = []
        result = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg,
                                    progress=lambda *a: steps.append(a))
        self.assertEqual(result.generation, self.store.active_generation())
        self.assertEqual([s for s, _, _ in steps], [*kb.STEPS, "done"])
        self.assertTrue(all(total == len(kb.STEPS) for _, _, total in steps))
        with self.store.reader_for(result.generation) as reader:
            self.assertEqual(len(reader.read_items()), result.items)
            self.assertEqual(set(json.loads(reader.read_file(kb.STRUCTURE_FILE))), {"src"})
            self.assertEqual(set(json.loads(reader.read_file(kb.kref._SOURCE_CLASSIFICATIONS_NAME))), {"src"})  # noqa: SLF001
        stored = kb.read_structure(self.store, result.generation, "src")
        self.assertEqual({t.name for t in stored.tables}, {t.name for t in result.snapshot.tables})
        self.assertEqual(set(kb.read_hidden_names(self.store, result.generation)), set(result.hidden_names))
        with self.store.reader_for(result.generation) as reader:
            self.assertEqual(set(json.loads(reader.read_file(kb.READ_TIMES_FILE))), {"src"})  # the G5 freshness check reads this

    def test_failed_build_keeps_old_generation(self) -> None:
        first = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)

        def broken(_allowed: object) -> None:
            raise OSError("down")

        with self.assertRaises(kb.BuildFailed) as caught:
            kb.build_knowledge(kb.KnowledgeSource("src", broken), store=self.store, config_service=self.svc, config=self.cfg)
        self.assertEqual((caught.exception.step, caught.exception.error_type), ("scan", "OSError"))
        self.assertEqual(self.store.active_generation(), first.generation)

    def test_failing_progress_before_publish_keeps_old_generation(self) -> None:
        first = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)

        def stop(step: str, _done: int, _total: int) -> None:
            if step == "publish":
                raise RuntimeError("cancelled")

        with self.assertRaises(kb.BuildFailed):
            kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg, progress=stop)
        self.assertEqual(self.store.active_generation(), first.generation)

    def test_binding_proof_is_stored_with_the_generation(self) -> None:
        result = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg, pack=_PACK)
        self.assertIsNotNone(result.proof)
        self.assertEqual(result.proof.readable, ("V1",))
        self.assertEqual(kb.read_proof(self.store, result.generation), result.proof)
        without = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)
        carried = kb.read_proof(self.store, without.generation)  # no pack: nothing measured, so no automatic binding;
        self.assertEqual(carried.bound, ())  # the earlier bindings are withdrawn and wait for the admin (B4)
        self.assertEqual({(d.subject, d.reason) for d in carried.doubts}, {(f, "proof_outdated") for f in ("gross", "net", "tax")})

    def test_a_rebuild_keeps_the_column_lists_of_relationships(self) -> None:
        kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)
        rebuilt = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)
        with self.store.reader_for(rebuilt.generation) as reader:
            links = [i for i in reader.read_items() if i.kind == "relationship" and i.content.get("from") == "main.sale"]
        # zone.zone_id is hidden (too few values); sale.zone_id only shares its name and stays a field name
        self.assertIn(["zone_id"], [i.content.get("from_cols") for i in links])

    def test_a_really_hidden_column_in_a_relationship_is_refused(self) -> None:
        result = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)
        with self.store.reader_for(result.generation) as reader:
            link = next(i for i in reader.read_items() if i.kind == "relationship" and i.content.get("from") == "main.sale"
                        and i.content.get("from_cols") == ["zone_id"] and "edge" in i.content)

        def judged(table: str, column: str, hidden: set[str]) -> object:
            edge = {**link.content["edge"], "from_cols": [column]}
            item = link.model_copy(update={"content": {**link.content, "from": table, "from_cols": [column], "edge": edge}})
            return kref._relation_column_lists([item], result.snapshot, hidden)

        self.assertTrue(judged("main.sale", "zone_id", {"zone_id"}))  # the name of another table's hidden column
        for table, column, hidden in (("main.zone", "zone_id", {"zone_id"}),  # hidden in its own table
                                      ("main.sale", "amount", {"amount"})):  # hidden by name, not by any column
            with self.assertRaises(item_gate.GateRefused, msg=f"{table}.{column}"):
                judged(table, column, hidden)

    def test_existing_generation_build_carries_its_proof_before_structure_publication(self) -> None:
        from unittest.mock import patch

        kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)
        factory = kb.production_coordinator
        observed: list[bool] = []

        class Coordinator:
            def __init__(self, real: Any) -> None:
                self.real = real

            def build_structure_capture(self, *args: Any, **kwargs: Any):
                return self.real.build_structure_capture(*args, **kwargs)

            def publish(self, captures: Any, run_id: str, **kwargs: Any):
                observed.extend(capture.proof is not None for capture in captures)
                return self.real.publish(captures, run_id, **kwargs)

        with patch.object(kb, "production_coordinator",
                          side_effect=lambda *args, **kwargs: Coordinator(factory(*args, **kwargs))):
            kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg, pack=_PACK)
        self.assertTrue(observed)
        self.assertTrue(all(observed))

    def test_question_during_binding_proof_uses_previous_published_generation(self) -> None:
        import threading
        from unittest.mock import patch
        from autorag import app_main

        first = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)
        old_generation = first.generation
        proof_started, allow_proof = threading.Event(), threading.Event()
        real_prove = kb.bp.prove_bindings

        def pause_proof(*args: Any, **kwargs: Any):
            proof_started.set()
            self.assertTrue(allow_proof.wait(5))
            return real_prove(*args, **kwargs)

        failure: list[BaseException] = []

        def build() -> None:
            try:
                kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg, pack=_PACK)
            except BaseException as exc:
                failure.append(exc)

        observed: list[int | None] = []

        class GenerationEngine:
            def answer(self, question: str, principal_id: str):
                observed.append(self_store.active_generation())
                return app_main.ae.Answer("refused", message_id="MSG-SEM-15")

        self_store = self.store
        answers = app_main.Answers(GenerationEngine(), None)
        with patch.object(kb.bp, "prove_bindings", side_effect=pause_proof):
            worker = threading.Thread(target=build)
            worker.start()
            self.assertTrue(proof_started.wait(5))
            question = threading.Thread(target=answers.ask, args=("admin", "conversation", "hello"))
            question.start()
            question.join(5)
            allow_proof.set()
            worker.join(10)
        self.assertFalse(question.is_alive())
        self.assertFalse(worker.is_alive())
        self.assertFalse(failure)
        self.assertEqual(observed, [old_generation])
        self.assertNotEqual(self.store.active_generation(), old_generation)

    def test_start_build_real_proof_failure_keeps_no_base_reason_for_restart(self) -> None:
        from unittest.mock import patch
        from autorag import app_main
        from autorag.ui.sources_pages import SourceOperationError, SourcesController

        controller = SourcesController(self.svc, store=self.store, pack=_PACK, data_root=self.root / "appdata")
        controller.list_tables = lambda _ident: []
        with patch("autorag.ui.sources_pages.app_sources.knowledge_source", return_value=self.source), \
                patch.object(kb.bp, "prove_bindings", side_effect=RuntimeError("proof failed")):
            controller.confirm_local_storage("admin")
            with self.assertRaises(SourceOperationError) as missing_choice:
                controller.start_build("admin")
            self.assertEqual(missing_choice.exception.message_id, "UI-SOURCE-TABLES-REQUIRED")
            controller.save_tables([], self.source.source_id)
            controller.start_build("admin")
            acquired = controller._run_lock.acquire(timeout=10)
            self.assertTrue(acquired)
            controller._run_lock.release()
        self.assertEqual(controller.state()["state"], "failed")
        self.assertEqual(controller.state()["reason"], "UI-SOURCE-BUILD-NO-BASE")
        restarted = SourcesController(self.svc, store=self.store, pack=_PACK)
        self.assertEqual(restarted.state()["reason"], "UI-SOURCE-BUILD-NO-BASE")
        answers = app_main.Answers(None, "UI-SOURCE-NOT-CONNECTED")
        self.assertEqual(answers.ask("admin", "conversation", "What is AHT?").message_id,
                         "UI-SOURCE-NOT-CONNECTED")

    def test_admin_controller_records_a_real_build_and_snapshot_counts(self) -> None:
        from autorag.ui.sources_pages import SourcesController

        controller = SourcesController(self.svc, store=self.store, pack=_PACK, data_root=self.root / "appdata")
        controller.confirm_local_storage("admin")
        controller.save_tables([str(item["name"]) for item in controller.list_tables(self.source.source_id)],
                               self.source.source_id)
        controller.start_build("admin")
        acquired = controller._run_lock.acquire(timeout=300)
        self.assertTrue(acquired)
        controller._run_lock.release()
        state = controller.state()
        self.assertEqual(state["state"], "ready")
        self.assertGreater(state["tables"], 0)
        self.assertGreater(state["rows"], 0)
        self.assertTrue(state["last_reading_at"])

    def test_between_publish_and_republish_the_new_hidden_column_is_already_listed(self) -> None:
        """V6: generation N is active before the build is complete; it must already carry the hidden names of THIS build, and the
        running real engine must answer as before the build."""
        from unittest.mock import MagicMock, patch
        from autorag import app_main
        from autorag.engine import answer_factory as af
        from autorag.engine import policy_gate as pg
        from autorag.engine.audit import AuditStore  # real: the engine releases every result row through it

        source_id = self.source.source_id

        class Rights:  # the real gate over fixed rights: the user "admin" may read the whole source
            def snapshot(self) -> pg.PolicyState:
                return pg.PolicyState(1, {"admin": pg.Principal("admin", roles=("reader",))},
                                      (pg.Rule("reader", source_id, pg.Effect.ALLOW),), (), {})

        pack = dict(_PACK, kpis=[{"id": "TOTAL_GROSS", "name": "total gross", "unit": "count", "formula": "SUM(gross)"}],
                    answerable_metrics=["TOTAL_GROSS"], pack={"id": "p", "name": "p", "version": "1"})
        kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg, pack=pack)
        gate = af.make_gate(self.svc, Rights())
        auth = MagicMock()
        auth.acl_epoch.return_value = 1
        engine, _entrypoint, _admin = app_main.build_source_components(
            self.source, store=self.store, config=self.cfg, config_service=self.svc, pack=pack, egress=MagicMock(),
            audit=AuditStore(self.root / "audit.sqlite"),
            gate=gate, auth=auth)
        questions = ("What is total gross?", "What is total password?")

        def replies() -> list:
            out = [engine.answer(q, "admin") for q in questions]
            return [(a.kind, a.message_id, a.text) for a in out]

        before = replies()
        self.assertIsNone(before[0][1], before)  # the comparison below is about a real figure
        with sqlite3.connect(self.db) as conn:
            conn.execute("CREATE TABLE staff (staff_id INTEGER PRIMARY KEY, password NVARCHAR(40))")
            conn.executemany("INSERT INTO staff VALUES (?, ?)", [(i, f"word-{i}") for i in range(1, 41)])
        conn.close()
        seen: dict = {}
        real = kb.republish

        def paused(store: Any, generation: int, **kwargs: Any):
            seen["hidden"] = kb.read_hidden_names(store, generation)
            seen["replies"] = replies()
            return real(store, generation, **kwargs)

        with patch.object(kb, "republish", side_effect=paused):
            result = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg, pack=pack)
        self.assertIn("password", result.hidden_names)
        self.assertIn("password", seen["hidden"])
        self.assertEqual(seen["replies"], before)

    def test_a_column_found_sensitive_by_a_daily_update_is_never_named_or_offered(self) -> None:
        """V6, daily update: two new columns (one secret by its name, one holding e-mail addresses by its values) are left out of
        the items, no reply offers or names them, and asking for one reads like asking for any unknown word."""
        from unittest.mock import MagicMock
        from autorag import app_main
        from autorag.engine import answer_factory as af
        from autorag.engine import discovery, join_evidence as je, knowledge_import as ki
        from autorag.engine import policy_gate as pg
        from autorag.engine.audit import AuditStore

        source_id = self.source.source_id

        class Rights:
            def snapshot(self) -> pg.PolicyState:
                return pg.PolicyState(1, {"admin": pg.Principal("admin", roles=("reader",))},
                                      (pg.Rule("reader", source_id, pg.Effect.ALLOW),), (), {})

        pack = dict(_PACK, kpis=[{"id": "TOTAL_GROSS", "name": "total gross", "unit": "count", "formula": "SUM(gross)"}],
                    answerable_metrics=["TOTAL_GROSS"], pack={"id": "p", "name": "p", "version": "1"})
        kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg, pack=pack)
        conn = sqlite3.connect(self.db)
        conn.execute("ALTER TABLE bill ADD COLUMN password NVARCHAR(40)")
        conn.execute("ALTER TABLE bill ADD COLUMN reachline NVARCHAR(60)")
        conn.execute("UPDATE bill SET password = 'word-' || bill_id, reachline = 'person' || bill_id || '@example.com'")
        conn.commit()
        conn.close()

        catalog = self.source.connect([])
        try:
            snapshot = discovery.scan(catalog, data_connector_factory=self.source.connect, config_service=self.svc,
                                      config=self.cfg, write_output=False)
        finally:
            catalog.close()
        evidence = je.propose_joins(snapshot, data_connector_factory=self.source.connect, config_service=self.svc, config=self.cfg)
        imported = ki.import_knowledge(config=self.cfg, config_service=self.svc, snapshot=snapshot, snapshot_label=source_id,
                                       relationships=evidence)
        coordinator = kb.production_coordinator(self.store, self.svc, source=self.source, pack=pack)
        capture = coordinator.build_structure_capture(source_id, snapshot, imported.items,
                                                      str(snapshot.content_sha256 or discovery.snapshot_content_sha256(snapshot)))
        self.assertTrue(coordinator.publish([capture], "daily-1").published)
        with self.store.reader_for(self.store.active_generation()) as reader:
            stored = json.dumps([[i.subject, i.content] for i in reader.read_items()], default=str).casefold()
        for name in ("password", "reachline"):
            self.assertNotIn(name, stored)
        self.assertIn('"protected:bill"', stored)  # both are counted in one entry without a name

        auth = MagicMock()
        auth.acl_epoch.return_value = 1
        engine, _entrypoint, admin = app_main.build_source_components(
            self.source, store=self.store, config=self.cfg, config_service=self.svc, pack=pack, egress=MagicMock(),
            audit=AuditStore(self.root / "audit.sqlite"), gate=af.make_gate(self.svc, Rights()), auth=auth)

        def shown(question: str) -> str:
            a = engine.answer(question, "admin")
            return " | ".join([a.kind, str(a.message_id), a.text, a.message, a.scope, a.source_text, *a.note_texts]).casefold()

        self.assertIn("846", shown("What is total gross?").replace(",", ""))
        offered = ("What is total gross?", "What is total grosz?", "What is total gross by zebrafish?", "What is the total?",
                   "What is the colour of the moon?", "Show everything about bill", "What is gross by zone label?")
        for question in offered:
            text = shown(question)
            for name in ("password", "reachline", "example.com", "word-"):
                self.assertNotIn(name, text, question)
        for form in ("What is total {}?", "What is total gross by {}?", "How many {} are there?"):
            asked, unknown = shown(form.format("password")), shown(form.format("zebrafish"))
            self.assertEqual(asked.replace("password", "zebrafish"), unknown, form.format("password"))  # a secret stays unknown
            # L2c: a column of contact data is named for what it is, never by its name or a value
            # Contact columns are intentionally identified as protected, unlike secret columns.
            self.assertIn("cat-refuse-protected", shown(form.format("reachline")), form)

    def test_allowed_tables_come_from_the_snapshot(self) -> None:
        result = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)
        self.assertEqual(set(kb.allowed_tables(result.snapshot)), {"zone", "sale", "bill"})

    def test_explicit_none_selection_does_not_read_any_user_table(self) -> None:
        data = self.cfg.to_dict()
        data["sources"]["selected_tables"] = [app_sources.NO_TABLES_SELECTED]
        selected_cfg = self.svc._validate_and_build(data)  # noqa: SLF001 - validate the same saved choice the page writes
        result = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=selected_cfg)
        self.assertEqual(result.snapshot.tables, [])
        self.assertEqual(kb.allowed_tables(result.snapshot), ())

    def test_admin_confirmations_are_admin_items_kept_by_a_rebuild(self) -> None:
        kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)
        choice = am.Confirmation(am.Q_BINDING, "gross", table="bill", column="gross", additivity="additive")
        saved = kb.save_confirmations(self.store, [choice])
        self.assertIn(kb.STRUCTURE_FILE, saved.files)
        with self.store.reader_for(saved.gen_id) as reader:
            self.assertEqual(kb.confirmations_from_items(reader.read_items()), (choice,))
        rebuilt = kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg)
        with self.store.reader_for(rebuilt.generation) as reader:
            items = reader.read_items()
        self.assertEqual(kb.confirmations_from_items(items), (choice,))
        self.assertTrue(all(i.owner == "admin" for i in items if i.kind == "admin_confirmation"))

    def test_extra_file_cannot_replace_items(self) -> None:
        with self.assertRaises(StoreRefusedError):
            self.store.publish_items([], files={"items.json": b"[]"})
        self.assertIsNone(self.store.active_generation())


if __name__ == "__main__":
    unittest.main()
