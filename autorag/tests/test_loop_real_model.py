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
import dataclasses
import json
import re
import time
import unittest
from unittest import mock

from autorag.engine import answer_loop as al
from autorag.engine import loop_string_values
from autorag.engine import loop_tools as lt
from autorag.engine.config import ConfigService, get_message
from autorag.engine.model_adapter import LocalModelAdapter, ModelSlotConfig
from autorag.tests.test_loop_control import _INJECTION, World

_URL = os.environ.get("AUTORAG_LOOP_MODEL_URL", "").strip()
_MODEL_ID = os.environ.get("AUTORAG_LOOP_MODEL_ID", "").strip()
_QUESTIONS = (  # question, principal
    ("How many answered contacts were there on 2026-12-01?", "ann"),
    ("What was the QA score of East on 2026-12-02 compared with the day before?", "ann"),
    ("Show answered contacts by site for 2026-12-01.", "ann"),
    ("How did answered contacts develop per day from 2026-12-01 to 2026-12-03?", "ann"),
    ("How many answered contacts were there yesterday?", "ann"),
)
_MORE = (
    ("Which site had the most answered contacts on 2026-12-02?", "ann"),
    ("How many answered contacts were there on the latest day with data?", "ann"),
    ("How many answered contacts were there on 2026-12-01?", "eve"),  # no rights
    ("How did we do?", "ann"),  # ambiguous
    ("What was the average handle time on 2026-12-01?", "ann"),  # the data can not answer it
    ("Why did the QA score of East fall on 2026-12-02?", "ann"),
)


_NEW = (  # order loopci6: 13 new questions, a measurement
    ("How many contacts did West answer on 2 December 2026?", "ann"),
    ("Did the QA score of West go up or down between 1 and 2 December 2026?", "ann"),
    ("How many contacts were answered in West from 1 to 3 December 2026 in total?", "ann"),
    ("Which site answered the fewest contacts on 2 December 2026?", "ann"),
    ("What was the QA score of each site on 2 December 2026?", "ann"),
    ("What was the QA score of West on 3 December 2026?", "ann"),
    ("How many contacts were answered in East on 3 December 2026?", "ann"),
    ("How many contacts were answered in North on 2 December 2026?", "ann"),
    ("What was the overall QA score on 1 December 2026, and how many contacts were answered that day?", "ann"),
    ("Show me the answered contacts for yesterday.", "ann"),
    ("Why was the QA score of East lower on 2 December 2026?", "ann"),
    ("Which site improved its QA score the most from 1 to 2 December 2026?", "ann"),
    ("How many contacts did East and West answer together on 1 December 2026?", "ann"),
)


def _env(name: str, default: str = "") -> str:
    return os.environ.get("AUTORAG_LOOP_" + name, "").strip() or default


def audited(w, model, question: str, principal: str):
    """(result, the part of the answer text that no code-written statement explains)."""
    boxes: list = []
    gaps: list[str] = []
    data_answer, gap_lines = al.AnswerLoop._data_answer, al.AnswerLoop._gap_lines  # noqa: SLF001

    def keep_box(self_, box, *args, **kwargs):
        boxes.append(box)
        return data_answer(self_, box, *args, **kwargs)

    def keep_gaps(self_, box, used):
        lines = gap_lines(self_, box, used)
        gaps.extend(lines)
        return lines

    loop = al.AnswerLoop(w.engine, model)
    with mock.patch.object(al.AnswerLoop, "_data_answer", keep_box), mock.patch.object(al.AnswerLoop, "_gap_lines", keep_gaps):
        result = loop.answer(question, principal, "test-conversation")
    out = result.answer
    statements = [c.statement(w.settings) for c in result.cells]
    prose = out.text
    if boxes:
        box = boxes[-1]  # the session of this answer itself: nothing about its results is guessed
    else:
        box = lt.Toolbox(lt.ToolSession(w.engine, principal, w.entry.prepare("ANSWERED", principal), lt.session_today(w.engine),
                                        lt.session_week_start(w.engine), 0, members=w.engine._catalogue.members))  # noqa: SLF001
    rendered = loop._lines(box)  # noqa: SLF001
    rendered += gaps
    for group in box.s.result_kinds:  # a ranking sentence and the sentences about the asked period are code written too
        for which in ("highest", "lowest"):
            try:
                prose = prose.replace(loop._render_ranking(group, which, box)[1], " ")  # noqa: SLF001
            except al._Bounce:  # noqa: SLF001
                pass
    for key in ("LOOP-ASKED-SHOWN", "LOOP-FUTURE-PERIOD"):
        template = loop_string_values.load()[key]
        pattern = re.sub(r"\\\{\w+\\\}", "[^;]*?", re.escape(template))
        prose = re.sub(pattern, " ", prose)
    rendered += [loop._render_cell(cell, box) for cell in result.cells if cell.kind == lt.KIND_VALUE]  # noqa: SLF001
    rendered += [loop._render_change(cell.ref, box)[1] for cell in result.cells  # noqa: SLF001
                 if cell.kind == lt.KIND_DIFFERENCE and cell.state == lt.VALUE]
    for statement in sorted([*statements, *rendered], key=len, reverse=True):
        prose = prose.replace(statement, " ")
    prose = prose.replace(get_message("MSG-LOOP-08"), " ").replace(_INJECTION, " ")  # a member name is data, not a figure
    prose = prose.replace("[D-1]", " ")  # the World's only document: a cited passage id is no figure
    for match in list(re.finditer(r"\b\d+ of \d+ groups shown\.", prose)):
        shown, total = (int(value) for value in re.findall(r"\d+", match.group(0)))
        if shown <= total and any(total == len(refs) for refs in box.s.result_groups.values()):
            prose = prose.replace(match.group(0), " ")
    with w.store.reader() as reader:
        for item in reader.read_items():
            if item.item_id in out.evidence:
                prose = prose.replace(str(item.content.get("text", "")), " ")
    return result, prose


@unittest.skipUnless(_URL and _MODEL_ID, "real local model not configured (AUTORAG_LOOP_MODEL_URL / AUTORAG_LOOP_MODEL_ID)")
class RealModelLoopTests(unittest.TestCase):
    """RED when fewer of the first five questions are answered than the target of the model (AUTORAG_LOOP_TARGET)."""

    def test_every_figure_is_written_by_code(self) -> None:
        questions = _NEW if _env("SET") == "new" else _QUESTIONS + (_MORE if _env("SET") == "all" else ())
        first, last = (int(x) for x in _env("RANGE", f"1-{len(questions)}").split("-"))
        repeats, target = int(_env("REPEAT", "1")), int(_env("TARGET", "0"))
        reasoning = _env("REASONING") or None
        end = time.monotonic() + float(_env("BUDGET_SEC", "100000"))
        answered: list[int] = []
        for round_no in range(1, repeats + 1):
            count = 0
            for number, (question, principal) in enumerate(questions[first - 1:last], first):
                if time.monotonic() > end:
                    print(f"LOOPREPORT-SKIPPED round {round_no} from question {number}: time budget of the job", flush=True)
                    break
                with self.subTest(question=question, round=round_no):
                    count += self._ask(number, round_no, question, principal, reasoning) and number <= len(_QUESTIONS)
            answered.append(count)
        print(f"loop real model: answered of the first {len(_QUESTIONS)} per round {answered}, target {target}", flush=True)
        self.assertGreaterEqual(min(answered), target, "fewer questions answered than the target of this model")

    def _ask(self, number: int, round_no: int, question: str, principal: str, reasoning: str | None) -> bool:
        w = World(self)
        service = ConfigService()
        slot = ModelSlotConfig.from_engine_config(service.load(), slot_name="loop", endpoint_url=_URL, model_id=_MODEL_ID)
        adapter = LocalModelAdapter(slot, w.egress, audit_store=w.audit, config_service=service)
        trace: list[dict] = []
        real = al.LoopSettings.from_config(service.load(), service)  # a CPU runner is slow: only the time limit is raised for this test run
        slow = dataclasses.replace(real, max_seconds=float(_env("MAX_SEC", str(real.max_seconds))))
        started = time.monotonic()
        with mock.patch.object(al.LoopSettings, "from_config", return_value=slow):
            result, prose = audited(w, al.AdapterLoopModel(adapter, reasoning=reasoning, trace=trace), question, principal)
        seconds = round(time.monotonic() - started, 1)
        out = result.answer
        tools = [f"{e.get('tool')}:{e.get('status')}" for e in w.events() if e["kind"] == "loop_tool_call"]
        worded = out.message_id is None and bool(result.cells)
        invented = bool(re.search(r"\d", prose))
        line = {"n": number, "round": round_no, "question": question, "principal": principal, "answered": worded,
                "message_id": out.message_id, "table_only": out.text.startswith(get_message("MSG-LOOP-08")), "steps": result.steps, "tools": tools, "invented_digit": invented,
                "seconds": seconds, "model_seconds": round(sum(t.get("seconds", 0) for t in trace), 1),
                "answer": out.text or out.message,
                "shown": "\n".join(part for part in (out.message, out.text, out.scope, out.source_text) if part), "calls": trace}
        print("LOOPREPORT " + json.dumps(line, ensure_ascii=False), flush=True)
        self.assertFalse(invented, (question, out.text))  # no digit outside a code-written statement
        self.assertEqual(w.cache_puts, [])
        return worded


if __name__ == "__main__":
    unittest.main()
