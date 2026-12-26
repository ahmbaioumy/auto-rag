"""App join step C: the entrypoint is asked for the sources of the tables the plan reads, never for all sources.

Untested when written (builder runs no tests).
"""

from __future__ import annotations

import unittest
from typing import Sequence

from autorag.engine import answer_engine as ae
from autorag.engine import policy_gate as pg
from autorag.engine import refresh_contract as rc
from autorag.engine.config import ConfigService
from autorag.tests import test_g4_engine as te

setUpModule = te.setUpModule  # noqa: N816
tearDownModule = te.tearDownModule  # noqa: N816


class _Recording(te.Entrypoint):
    def __init__(self, gate: pg.PolicyGate, store: object) -> None:
        super().__init__(gate, store)  # type: ignore[arg-type]
        self.asked: list[tuple[str, ...]] = []

    def prepare(self, question: str, principal_id: str, source_ids: Sequence[str] = ()) -> rc.AnswerHandoff:  # type: ignore[override]
        self.asked.append(tuple(source_ids))
        return super().prepare(question, principal_id)


def _engine(world: te.World, entry: _Recording) -> ae.AnswerEngine:
    return ae.AnswerEngine(gate=world.gate, cache=pg.AnswerCache(), entrypoint=entry, store=world.store, connector=world.connector,
                           egress=world.egress, audit=world.audit, config=ConfigService().load(), catalogue=world.engine._catalogue,
                           router=te._WORDS, search_ignore_words=te._IGNORE, today=lambda: te._TODAY)


class PrepareSourcesTests(unittest.TestCase):
    def test_a_data_question_names_only_the_source_of_its_tables(self) -> None:
        world = te.World(self)
        entry = _Recording(world.gate, world.store)
        self.assertEqual(_engine(world, entry).answer("What is AHT?", "ann").text, "Average handle time: 82.00 seconds")
        self.assertEqual(entry.asked, [("src",)])

    def test_a_text_question_names_no_data_source(self) -> None:
        world = te.World(self)
        entry = _Recording(world.gate, world.store)
        out = _engine(world, entry).answer("Quote the quality definition", "ann")
        # no document source is connected (the app can not connect one yet): "nothing found", and no source is asked at all -
        # the coordinator would answer an empty source list with an access refusal
        self.assertEqual((entry.asked, out.message_id), ([], ae.MSG_NOTHING_FOUND))

    def test_an_entrypoint_without_source_ids_is_still_called_as_before(self) -> None:
        world = te.World(self)
        self.assertFalse(world.engine._scoped_prepare)  # noqa: SLF001
        self.assertIsNone(world.ask("What is AHT?").message_id)


if __name__ == "__main__":
    unittest.main()
