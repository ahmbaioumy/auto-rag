"""Model-led loop with the REAL small local model (S8, OWN-12: no stub). UNTESTED when written.

Runs only where a loopback llama-server is up (GitHub runner): set AUTORAG_LOOP_MODEL_URL (for example the 127.0.0.1 endpoint the
workflow started) and AUTORAG_LOOP_MODEL_ID (the pinned GGUF's model id). Otherwise the whole file is skipped, never faked.

What is asserted is the guarantee, not the model's skill: whatever the model does, every figure in the answer is a cell written by
code (or the answer is an honest limit / table / refusal message), no digit comes from the model, and nothing is cached. How often a
small model reaches a worded answer is printed for the report (condition d is measured elsewhere, on questions the builders have not
seen).
"""

from __future__ import annotations

import os
import json
import re
import time
import unittest
from unittest import mock

from autorag.engine import answer_loop as al
from autorag.engine.config import ConfigService, get_message
from autorag.engine.model_adapter import LocalModelAdapter, ModelSlotConfig
from autorag.tests.test_loop_control import _INJECTION, World

_URL = os.environ.get("AUTORAG_LOOP_MODEL_URL", "").strip()
_MODEL_ID = os.environ.get("AUTORAG_LOOP_MODEL_ID", "").strip()
_QUESTIONS = (
    "How many answered contacts were there on 2026-12-01?",
    "What was the QA score of East on 2026-12-02 compared with the day before?",
    "Show answered contacts by site for 2026-12-01.",
    "How did answered contacts develop per day from 2026-12-01 to 2026-12-03?",
    "How many answered contacts were there yesterday?",
)


@unittest.skipUnless(_URL and _MODEL_ID, "real local model not configured (AUTORAG_LOOP_MODEL_URL / AUTORAG_LOOP_MODEL_ID)")
class RealModelLoopTests(unittest.TestCase):
    def test_every_figure_is_written_by_code(self) -> None:
        worded = 0
        for question in _QUESTIONS:
            with self.subTest(question=question):
                w = World(self)
                service = ConfigService()
                slot = ModelSlotConfig.from_engine_config(service.load(), slot_name="loop", endpoint_url=_URL, model_id=_MODEL_ID)
                adapter = LocalModelAdapter(slot, w.egress, audit_store=w.audit, config_service=service)
                started = time.monotonic()
                real = al.LoopSettings.from_config(service.load())  # a CPU runner is slow: only the time limit is raised for this test run
                slow = al.LoopSettings(real.max_steps, float(os.environ.get("AUTORAG_LOOP_MAX_SEC", real.max_seconds)), real.max_queries)
                with mock.patch.object(al.LoopSettings, "from_config", return_value=slow):
                    result = al.AnswerLoop(w.engine, al.AdapterLoopModel(adapter)).answer(question, "ann")
                seconds = round(time.monotonic() - started, 1)
                out = result.answer
                statements = [c.statement(w.settings) for c in result.cells]
                prose = out.text
                for statement in sorted(statements, key=len, reverse=True):
                    prose = prose.replace(statement, " ")
                prose = prose.replace(get_message("MSG-LOOP-08"), " ").replace(_INJECTION, " ")  # a member name is data, not a figure
                self.assertIsNone(re.search(r"\d", prose), (question, out.text))  # no digit outside a code-written statement
                self.assertEqual(w.cache_puts, [])
                worded += int(out.message_id is None and bool(result.cells))
                line = {"question": question, "kind": out.kind, "message_id": out.message_id, "steps": result.steps,
                        "cell_refs": [c.ref for c in result.cells], "seconds": seconds, "answer": out.text or out.message,
                        "thoughts_chars": len(result.thoughts or "")}
                print("LOOPREPORT " + json.dumps(line, ensure_ascii=False))
        print(f"loop real model: worded answers {worded}/{len(_QUESTIONS)}")


if __name__ == "__main__":
    unittest.main()
