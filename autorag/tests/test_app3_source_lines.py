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

    def test_the_line_says_the_rows_used_and_the_filters_in_plain_words(self) -> None:
        out = _engine(te.World(self)).answer("What is AHT for Tier1?", "ann")
        (line,) = out.source_lines
        self.assertEqual(line.said, "team is Tier1")
        self.assertGreater(line.rows, 0)

    def test_the_page_shows_the_source_under_the_figure_and_the_switch_hides_only_the_display(self) -> None:
        from autorag.ui.server import _evidence_html

        class Config:
            shown = True

            def __init__(self) -> None:
                self.real = ConfigService()

            def get_message(self, key, **values):
                return self.real.get_message(key, **values)

            def engine_setting(self, section, key):
                return self.shown if key == "show_number_source" else self.real.engine_setting(section, key)

        line = {"measure": "things", "source": "sales.xlsx", "tables": ["March"], "period": "", "filters": "team = a",
                "read_at": "2026-12-23T10:05:09+00:00", "rows": 1234, "said": "team is <a>"}
        config = Config()
        page = _evidence_html({"source_lines": [line]}, [line], config)
        for part in ("sales.xlsx, sheet March", "team is &lt;a&gt;", "1,234"):
            self.assertIn(part, page)
        self.assertEqual(page.count("sales.xlsx"), 1)  # one display, not two
        config.shown = False
        off = _evidence_html({"source_lines": [line]}, [line], config)
        self.assertNotIn("sales.xlsx", off)
        self.assertNotIn("1,234", off)
        self.assertEqual(line["rows"], 1234)

    def test_a_saved_answer_and_its_source_are_gone_after_the_filter_column_is_closed(self) -> None:
        from autorag import app_main
        from autorag.engine import policy_gate as pg

        world = te.World(self)
        class Entry(te.Entrypoint):  # adds what the app's release record reads and the G5 double lacks
            def current_hidden_names(self) -> tuple[str, ...]:
                return ()

            def hidden_names_key(self, names) -> str:
                return "|".join(sorted(names))

            def release_identity(self, handoff):
                return self.prepare(handoff.question, handoff.principal_id).cache_identity

        answers = app_main.Answers(_engine(world), None, world.gate, entrypoint=Entry(world.gate, world.store))
        out = answers.ask("ann", "c1", "What is AHT for Tier1?")
        shown = {"text": out.text, "release_id": out.release_id, "note_texts": list(out.note_texts)}
        self.assertTrue(out.source_lines, out)
        self.assertTrue(answers.can_release("ann", shown))
        world.policy.change(rules=(*world.policy.state.rules, pg.Rule("analyst", "src/obs/team", pg.Effect.DENY)))
        self.assertFalse(answers.can_release("ann", shown))  # the old answer and its source card are not shown
        self.assertEqual(_engine(world).answer("What is AHT for Tier1?", "ann").source_lines, ())  # nor a new one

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
