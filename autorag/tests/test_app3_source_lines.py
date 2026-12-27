"""WO-APP3 point G: a released data answer carries one readable source line per measure (measure, source, tables, period,
filters, reading time), with only names the user may see. Untested when written (builder runs no tests)."""

from __future__ import annotations

import datetime as dt
import unittest

from autorag.engine import answer_engine as ae
from autorag.engine import metric_guards as mg
from autorag.engine import policy_gate as pg
from autorag.engine.config import ConfigService
from autorag.tests import test_g4_engine as te

setUpModule = te.setUpModule  # noqa: N816
tearDownModule = te.tearDownModule  # noqa: N816
_READ_AT = dt.datetime(2026, 12, 23, 9, 30, 5, 123, tzinfo=dt.timezone.utc)


def _engine(world: te.World) -> ae.AnswerEngine:
    return ae.AnswerEngine(gate=world.gate, cache=pg.AnswerCache(), entrypoint=te.Entrypoint(world.gate, world.store), store=world.store,
                           connector=world.connector, egress=world.egress, audit=world.audit, config=ConfigService().load(),
                           catalogue=world.engine._catalogue, router=te._WORDS, search_ignore_words=te._IGNORE,  # noqa: SLF001
                           today=lambda: te._TODAY, wall_clock=lambda: _READ_AT)


class SourceLineTests(unittest.TestCase):
    def test_a_data_answer_names_measure_source_tables_period_filters_and_time(self) -> None:
        world = te.World(self)
        out = _engine(world).answer("What is AHT?", "ann", filters=(mg.Filter("team", "Tier1"),))
        self.assertIsNone(out.message_id)
        (line,) = out.source_lines
        self.assertEqual((line.source, line.tables, line.read_at), ("src", ("obs",), "2026-12-23T09:30:05+00:00"))
        self.assertTrue(line.measure)
        self.assertEqual(line.filters, "team = Tier1")
        self.assertEqual(line.period, ae._period_text(out))  # noqa: SLF001 - the same words as the scope sentence

    def test_a_refused_or_text_answer_has_no_source_line(self) -> None:
        world = te.World(self)
        self.assertEqual(_engine(world).answer("What is AHT?", "eve").source_lines, ())
        self.assertEqual(_engine(world).answer("Quote the quality definition", "ann").source_lines, ())

    def test_no_catalogue_text_yet_means_no_invented_text(self) -> None:
        line = ae.SourceLine("m", "src", ("t",), "p", "f", "r")
        try:
            ConfigService().get_message(ae.MSG_SOURCE_LINE, measure="", source="", tables="", period="", filters="", read_at="")
        except Exception:
            self.assertEqual(ae._source_text([line]), "")  # noqa: SLF001
        else:
            self.assertIn("src", ae._source_text([line]))  # noqa: SLF001


if __name__ == "__main__":
    unittest.main()
