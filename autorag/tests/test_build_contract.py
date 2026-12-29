from __future__ import annotations

import datetime as dt
import tempfile
import unittest
from pathlib import Path

from autorag.engine.build_contract import BuildRun, WorkUnit, Reply, validate_reply, Question, Choice
from autorag.engine.source_package import Version
from autorag.engine.build_journal import BuildJournal

H = "a" * 64
UTC = dt.timezone.utc

class BuildContractTests(unittest.TestCase):
    def test_models_are_strict_frozen_and_reply_is_exhaustive(self):
        now = dt.datetime.now(UTC)
        run = BuildRun(id="r", version=Version(major=1, minor=0), base_generation=None, scope_ids=("s",), inventory_hash=H,
                       authorization_hash=H, settings_hash=H, model_hash=H, prompt_hashes=(H,), state="running", created_at=now, updated_at=now, published_generation=None)
        with self.assertRaises(Exception):
            run.id = "x"
        with self.assertRaises(Exception):
            BuildRun.model_validate({**run.model_dump(), "unknown": "x"})
        reply = Reply(version="1.0", slice="sl", items=("a",), remaining=("b",))
        self.assertEqual(validate_reply(reply, "sl", ("a", "b")), ("a",))
        for bad in (("a", "a"), ("a",), ("a", "foreign")):
            candidate = Reply(version="1.0", slice="sl", items=bad, remaining=())
            with self.assertRaises(ValueError):
                validate_reply(candidate, "sl", ("a", "b"))

    def test_closed_choice_effect_and_execution_map_policies(self):
        with self.assertRaises(Exception):
            Choice(id="c", label="x", effect={"sql": "select 1"}, consequence="x")

    def test_journal_transaction_resume_idempotence_and_targeted_invalidation(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = BuildJournal(Path(folder) / "run.sqlite")
            journal.create_run("r", H)
            journal.checkpoint_unit("u1", "r", "READ_TABLE", H, "out", H)
            journal.checkpoint_unit("u2", "r", "READ_TEXT", H, "out2", H, dependencies=("u1",))
            journal.checkpoint_unit("u3", "r", "READ_TEXT", H, "out3", H)
            journal.store_question("q", H, "proposal")
            answer_id = journal.submit_answer("q", H, "actor", "approve")
            self.assertEqual(journal.submit_answer("q", H, "actor", "approve"), answer_id)
            journal.bind_answer_dependency(answer_id, "u1", H)
            self.assertEqual(journal.answer_count("q"), 1)
            self.assertEqual(set(journal.invalidate_evidence("u1", "b" * 64)), {"u1", "u2"})
            self.assertTrue(journal.answer_suspended(answer_id))
            journal.mark_running("u3")
            journal.recover_running()
            self.assertEqual(journal.unit_state("u3"), "pending")
