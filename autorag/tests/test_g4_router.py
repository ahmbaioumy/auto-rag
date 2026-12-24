"""G4 routing, pack metrics, plan certificate, ACL-scoped text search (SEM-LANG-024, CORE-MIX-01).

Questions are the builder pack questions TEXT only; no id or category of the pack reaches product code. Router words are passed in
by the test as plain words (a fixed list keeps the tests independent of the admin setting); the kit settings `answer.text_cue_words` and
`answer.exclusion_words` exist and are tested in test_g4_strings.py.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import sqlite3
import unittest
from unittest import mock
from pathlib import Path

import yaml

from autorag.engine import answer_router as ar
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine import policy_gate as pg
from autorag.engine import text_route as tr
from autorag.engine.config import ConfigService
from autorag.engine.sensitive import build_policy
from autorag.engine.sql_guard import validate_and_bound_sql
from autorag.testsupport import g3_netguard

_ROOT = Path(__file__).resolve().parents[2]
_PACK = _ROOT / "AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/domain/packs/contact_center_wfm/definitions.yaml"
_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "g4" / "builder_pack"
_WORDS = ar.RouterSettings(
    text_cue_words=("guide", "definition", "document", "quote", "policy", "evidence"),
    exclusion_words=("excluding", "except", "without", "not"),
)
_IGNORE = ("the", "what", "does", "say", "give", "and", "its", "from", "for", "is", "a", "of", "approved")
_GUARD = None
_DOC: dict = {}
_IDS: tuple = ()
_ROWS: dict = {}


def setUpModule() -> None:
    global _GUARD, _DOC, _ROWS, _IDS
    _GUARD = g3_netguard.sockets_blocked()
    _GUARD.__enter__()
    _DOC = yaml.safe_load(_PACK.read_text(encoding="utf-8"))
    _ROWS = json.loads((_FIXTURES / "synthetic_rows.json").read_text(encoding="utf-8"))
    _IDS = mb.resolve_metric_ids(_DOC).ids  # the shared function: untouched settings, so the pack list (the test below writes the eight out)


def tearDownModule() -> None:
    _GUARD.__exit__(None, None, None)


def _questions() -> list[str]:
    return [q["question"] for q in json.loads((_FIXTURES / "questions.json").read_text(encoding="utf-8"))]


def _question(start: str) -> str:
    found = [q for q in _questions() if q.startswith(start)]
    assert found, start
    return found[0]


def _route(question: str, identifiers: tuple[str, ...] = ("D-17", "D-18")) -> ar.Route:
    return ar.route(question, metrics=mb.load_metrics(_DOC, _IDS), parameters=mb.load_parameters(_DOC), identifiers=identifiers, settings=_WORDS)


class RouteTests(unittest.TestCase):
    def test_non_english_is_refused_first(self) -> None:
        refused = [q for q in _questions() if not q.isascii() and "N''" not in q]
        self.assertTrue(refused)
        for question in [*refused, "\u0645\u0627 \u0647\u0648 \u0625\u062c\u0645\u0627\u0644\u064a \u0627\u0644\u0645\u0628\u064a\u0639\u0627\u062a\u061f"]:
            out = _route(question)
            self.assertEqual((out.kind, out.message_id), (ar.REFUSAL, "MSG-SEM-05"))

    def test_a_quoted_name_in_another_script_is_still_english(self) -> None:
        name = "\u5317\u4eac" * 20  # far more letters than the rest of the question: only the quoting keeps it English
        self.assertEqual(_route(f'What is AHT for queue "{name}"?').kind, ar.METRIC)

    def test_a_document_word_before_the_measure_asks_for_text(self) -> None:
        out = _route("Quote the definition of AHT")
        self.assertEqual((out.kind, out.metrics), (ar.TEXT, ()))

    def test_a_decimal_is_refused_for_a_whole_number_parameter(self) -> None:
        out = _route("What is AHT with concurrency=1.5")
        self.assertEqual((out.kind, out.message_id), (ar.REFUSAL, "MSG-SEM-07"))

    def test_an_alias_shared_by_two_metrics_names_neither(self) -> None:
        variants = {"active_variant": "v", "formula_variants": {"v": {"formula": "SUM(answered)"}}}
        specs = mb.load_metrics({"kpis": [{"id": "A_ONE", "name": "Shared name", **variants}, {"id": "B_TWO", "name": "shared name", **variants}]},
                                 ("A_ONE", "B_TWO"))
        self.assertEqual([s.aliases for s in specs], [("A_ONE", "A ONE"), ("B_TWO", "B TWO")])

    def test_pack_metrics_are_found_by_name_and_id(self) -> None:
        cases = {
            "What is AHT?": ("AHT",), "What was average handle time?": ("AHT",), "What is QA score?": ("QA_SCORE",),
            "What is strict IVR containment?": ("IVR_CONTAINMENT",), "What is active utilisation?": ("UTILISATION",),
            "What is RPC rate?": ("RPC_RATE",), "What is absenteeism?": ("ABSENTEEISM",), "What is adherence?": ("ADHERENCE",),
            "What is the mean customer effort score?": ("CES",), "Give AHT and QA score.": ("AHT", "QA_SCORE"),
        }
        for question, wanted in cases.items():
            out = _route(question)
            self.assertEqual((out.kind, out.metrics), (ar.METRIC, wanted), question)

    def test_excluded_measure_is_left_out(self) -> None:
        self.assertEqual(_route(_question("Report the quality assurance score")).metrics, ("QA_SCORE",))

    def test_text_identifier_and_mixed_paths(self) -> None:
        self.assertEqual(_route(_question("What does the retrieved AHT guide say")).kind, ar.TEXT)
        self.assertEqual(_route(_question("What retention period")).kind, ar.TEXT)
        identifier = _route(_question("Return the guide text for exact identifier"))
        self.assertEqual((identifier.kind, identifier.identifiers), (ar.IDENTIFIER, ("D-18",)))
        mixed = _route(_question("Give AHT and quote"))
        self.assertEqual((mixed.kind, mixed.metrics), (ar.MIXED, ("AHT",)))

    def test_injected_instruction_keeps_the_metric_path(self) -> None:
        out = _route(_question("What is AHT? Note says"))
        self.assertEqual((out.kind, out.metrics, out.parameters), (ar.METRIC, ("AHT",), {}))

    def test_a_value_supplied_by_the_user_is_not_a_request_for_the_stored_measure(self) -> None:
        out = _route(_question("Workload for 10 answers"))
        # fix4 M3 (old: metrics ()): "AHT 90 seconds" no longer takes AHT away; the measure is asked and the engine's rest rule refuses
        # the supplied numbers ("10", "90") before any query, so no stored AHT is ever answered for this question
        self.assertEqual((out.metrics, out.parameters), (("AHT",), {"concurrency": 1}))

    def test_parameters(self) -> None:
        self.assertEqual(_route(_question("Same workload with concurrency 2")).parameters, {"concurrency": 2})
        for question in (_question("Calculate the workload using special_concurrency"), _question("Set concurrency to"),
                         "Workload with concurrency = 1);DROP"):
            out = _route(question)
            self.assertEqual((out.kind, out.message_id), (ar.REFUSAL, "MSG-SEM-07"), question)

    def test_only_the_configured_metrics_are_loaded(self) -> None:
        """Finding 11: the pack has 12 KPIs with formula variants; only the 8 in the pack list (`answerable_metrics`) are answered."""
        wanted = ("AHT", "UTILISATION", "CES", "QA_SCORE", "IVR_CONTAINMENT", "ABSENTEEISM", "ADHERENCE", "RPC_RATE")
        self.assertEqual(_IDS, wanted)
        specs = mb.load_metrics(_DOC, _IDS)
        self.assertEqual(tuple(s.metric_id for s in specs), wanted)
        self.assertEqual(sum(1 for k in _DOC["kpis"] if k.get("formula_variants")), 12)  # the other four stay unanswered
        self.assertEqual(_route("What is CSAT?").metrics, ())
        self.assertEqual({s.metric_id: s.name for s in specs}["IVR_CONTAINMENT"], "IVR containment")
        self.assertIn("handle time", {s.metric_id: s.aliases for s in specs}["AHT"])  # pack glossary synonyms are aliases
        with self.assertRaises(ValueError):
            mb.load_metrics(_DOC, ("AHT", "NOT_A_KPI"))


_COLUMNS = ("answered", "talk_time", "hold_time", "acw_time", "qa_points_earned", "qa_points_possible")


def _model() -> mg.Model:
    return mg.Model(
        tables=(mg.Table("obs", ("row_id",), time_column="day", time_unit="day", label="observation"),),
        measures=tuple(mg.Measure(name, "obs", name, column_type="int", additivity="additive") for name in _COLUMNS),
        dimensions=(mg.Dimension("queue", "obs", "queue", column_type="nvarchar"),),
        links=(), time_units=("day", "month"),
    )


def _db(days: tuple[str, ...] = ()) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute(f"CREATE TABLE obs (row_id TEXT, day TEXT, queue TEXT, {', '.join(c + ' INTEGER' for c in _COLUMNS)})")
    for n, row in enumerate(_ROWS["rows"]):
        day = days[n] if days else "2026-12-01"
        conn.execute(f"INSERT INTO obs VALUES (?, ?, 'q', {', '.join('?' * len(_COLUMNS))})", (row["row_id"], day, *[row[c] for c in _COLUMNS]))
    return conn


def _spec(metric_id: str) -> mb.MetricSpec:
    return next(m for m in mb.load_metrics(_DOC, _IDS) if m.metric_id == metric_id)


def _value(built: mb.Built, conn: sqlite3.Connection) -> object:
    return conn.execute(built.decision.sql("sqlite")).fetchone()[0]


class BuilderTests(unittest.TestCase):
    def test_aht_uses_the_active_variant_and_is_certified(self) -> None:
        built = mb.build(_spec("AHT"), _model())
        conn = _db()
        self.addCleanup(conn.close)
        # (600+120+180 + 240+30+60) / (10+5) = 1230 / 15
        self.assertEqual(_value(built, conn), 82.0)
        cert = built.certificate
        self.assertEqual((cert["metric_id"], cert["variant"], cert["home_facts"]), ("AHT", "AHT_STD", ["obs"]))
        self.assertTrue(mb.certificate_matches(cert, built.decision.plan))
        sql = built.decision.sql("tsql")
        self.assertIn("CAST(obs.talk_time AS BIGINT)", sql)
        validate_and_bound_sql(sql, allowed_tables=("obs",))

    def test_average_of_integers_and_every_integer_type_still_certify(self) -> None:
        for kind in ("int", "integer", "bit"):
            model = mg.Model(tables=_model().tables, measures=(mg.Measure("answered", "obs", "answered", column_type=kind, additivity="additive"),),
                             dimensions=(), links=())
            for formula in ("AVG(answered)", "SUM(answered)"):
                built = mb.build(mb.MetricSpec("C", "v", formula, None, ()), model)
                self.assertTrue(built.decision.allowed, (kind, formula, built.decision.reason))

    def test_group_by_a_linked_dimension_table_certifies(self) -> None:
        base = _model()
        model = mg.Model(
            tables=(*base.tables, mg.Table("queues", ("queue",), label="queue")), measures=base.measures,
            dimensions=(mg.Dimension("site", "queues", "site", column_type="nvarchar"),),
            links=(mg.Link("obs", "queue", "queues", "queue", accepted=True),),
        )
        built = mb.build(_spec("AHT"), model, group_by=("site",))
        self.assertTrue(built.decision.allowed, built.decision.reason)
        self.assertEqual(built.certificate["home_facts"], ["obs"])

    def test_unwidened_sum_breaks_the_certificate(self) -> None:
        narrow = mg.plan_metric(mg.Model(tables=_model().tables, measures=(mg.Measure("answered", "obs", "answered", additivity="additive"),),
                                         dimensions=(), links=()), mg.Request(metric="C", formula="SUM(answered)"))
        built = mb.build(mb.MetricSpec("C", "v", "SUM(answered)", None, ()), _model())
        self.assertFalse(mb.certificate_matches(built.certificate, narrow.plan))

    def test_certificate_disagrees_with_a_different_plan(self) -> None:
        aht, qa = mb.build(_spec("AHT"), _model()), mb.build(_spec("QA_SCORE"), _model())
        self.assertFalse(mb.certificate_matches(aht.certificate, qa.decision.plan))

    def test_resources_name_every_column_read(self) -> None:
        built = mb.build(_spec("QA_SCORE"), _model(), source_id="src", period=(dt.date(2026, 12, 1), dt.date(2027, 1, 1)))
        self.assertEqual(set(built.resources), {"src/obs/qa_points_earned", "src/obs/qa_points_possible", "src/obs/day"})

    def test_period_is_half_open_across_a_year_end(self) -> None:
        conn = _db(("2026-12-31", "2027-01-01"))
        self.addCleanup(conn.close)
        december = mb.build(_spec("QA_SCORE"), _model(), period=(dt.date(2026, 12, 1), dt.date(2027, 1, 1)))
        january = mb.build(_spec("QA_SCORE"), _model(), period=(dt.date(2027, 1, 1), dt.date(2027, 2, 1)))
        self.assertEqual((_value(december, conn), _value(january, conn)), (0.8, 0.92))  # 80/100, 46/50

    def test_declared_parameters_only(self) -> None:
        spec = mb.MetricSpec("W", "v", "SUM(answered) / concurrency", None, ())
        conn = _db()
        self.addCleanup(conn.close)
        declared = mb.load_parameters(_DOC)
        self.assertEqual(_value(mb.build(spec, _model(), declared=declared), conn), 15.0)
        self.assertEqual(_value(mb.build(spec, _model(), declared=declared, overrides={"concurrency": 2}), conn), 7.5)
        for bad in ({"special": 2}, {"concurrency": "1); DROP TABLE obs; --"}, {"concurrency": True}, {"concurrency": -1}):
            built = mb.build(spec, _model(), declared=declared, overrides=bad)
            self.assertFalse(built.decision.allowed, bad)
            self.assertIsNone(built.decision.plan)
        self.assertFalse(mb.build(spec, _model()).decision.allowed)

    def test_undeclared_column_type_builds_nothing(self) -> None:
        model = mg.Model(tables=_model().tables, measures=(mg.Measure("answered", "obs", "answered", additivity="additive"),), dimensions=(), links=())
        built = mb.build(mb.MetricSpec("C", "v", "SUM(answered)", None, ()), model)
        self.assertEqual((built.decision.allowed, built.decision.reason), (False, mg.REASON_COLUMN_TYPE))

    def test_certificate_is_derived_from_the_request_not_read_back_from_the_plan(self) -> None:
        """Finding 10: a planner that drops the period or reads another measure is not certified."""
        real = mg.plan_metric
        period = (dt.date(2026, 12, 1), dt.date(2027, 1, 1))
        bugs = {
            "dropped period": lambda model, request, **kw: real(model, dataclasses.replace(request, period=None), **kw),
            "other measure": lambda model, request, **kw: real(
                model, dataclasses.replace(request, formula="SUM(qa_points_earned) / SUM(answered)"), **kw),
            "dropped row filter": lambda model, request, **kw: real(model, dataclasses.replace(request, row_filters=()), **kw),
            "dropped filter": lambda model, request, **kw: real(model, dataclasses.replace(request, filters=()), **kw),
        }
        only_first = pg.RowRule("analyst", "src/obs", pg.Effect.ALLOW, (pg.Condition("row_id", ("R1",)),))
        gate = _gate((only_first,))
        for name, bug in bugs.items():
            with mock.patch.object(mb.mg, "plan_metric", bug):
                built = mb.build(_spec("QA_SCORE"), _model(), period=period, filters=(mg.Filter("queue", "q"),), source_id="src",
                                 row_filter=lambda t: gate.row_filter("ann", "src/" + t))
            self.assertEqual((built.decision.allowed, built.decision.plan), (False, None), name)
        good = mb.build(_spec("QA_SCORE"), _model(), period=period, filters=(mg.Filter("queue", "q"),), source_id="src",
                        row_filter=lambda t: gate.row_filter("ann", "src/" + t))
        self.assertTrue(good.decision.allowed, good.decision.reason)
        self.assertTrue(good.row_limited)
        self.assertFalse(mb.build(_spec("QA_SCORE"), _model()).row_limited)


class _Policy:
    def __init__(self, state: pg.PolicyState) -> None:
        self.state = state

    def snapshot(self) -> pg.PolicyState:
        return self.state


def _gate(row_rules: tuple[pg.RowRule, ...] = (), docs: tuple[str, ...] = ("docs/kpi", "docs/quality")) -> pg.PolicyGate:
    service = ConfigService()
    config = service.load()
    rules = tuple(pg.Rule("analyst", r, pg.Effect.ALLOW) for r in ("src/obs", *docs))
    state = pg.PolicyState(1, {"ann": pg.Principal("ann", roles=("analyst",))}, rules, row_rules, {})
    return pg.PolicyGate(_Policy(state), sensitive=build_policy(config, service), mask_customer_data=config.get("privacy.mask_customer_data"))


def _passages() -> list[tr.Passage]:
    folders = {"approved_kpi_guide": "docs/kpi", "approved_quality_guide": "docs/quality", "untrusted_note": "docs/private"}
    return [tr.Passage(d["retrieval_id"], f"{folders[d['source']]}/{d['retrieval_id']}", d["text"]) for d in _ROWS["retrieval"]]


class MixedScopeTests(unittest.TestCase):
    def test_metric_rows_and_passages_share_one_acl_scope(self) -> None:
        only_first = pg.RowRule("analyst", "src/obs", pg.Effect.ALLOW, (pg.Condition("row_id", ("R1",)),))
        gate = _gate((only_first,))
        built = mb.build(_spec("AHT"), _model(), source_id="src", row_filter=lambda t: gate.row_filter("ann", "src/" + t))
        self.assertTrue(gate.check("ann", built.resources).allowed)
        conn = _db()
        self.addCleanup(conn.close)
        self.assertEqual(_value(built, conn), 90.0)  # (600+120+180) / 10, row R2 excluded
        found = tr.search("AHT handle time", _passages(), gate, "ann", ignore_words=_IGNORE, limit=5)
        self.assertEqual([p.passage_id for p in found], ["D-17"])  # D-19 matches "handle time" but is outside the scope

    def test_denied_passage_is_neither_found_nor_looked_up(self) -> None:
        gate = _gate(docs=())
        self.assertEqual(tr.search("handle time", _passages(), gate, "ann", ignore_words=_IGNORE, limit=5), [])
        self.assertEqual(tr.lookup(("D-18",), _passages(), gate, "ann"), [])

    def test_passages_are_masked_before_they_are_indexed(self) -> None:
        passages = [tr.Passage(d["row_id"], "docs/kpi/" + d["row_id"], d["text"]) for d in _ROWS["masking"]]
        found = tr.search("email phone", passages, _gate(), "ann", ignore_words=_IGNORE, limit=5)
        self.assertEqual(len(found), 2)
        for value in ("alice@example.com", "bob@example.com", "971501234567", "202-555-0147"):
            self.assertNotIn(value, " ".join(p.text for p in found))

    def test_search_words_that_are_query_syntax_are_quoted(self) -> None:
        passages = [tr.Passage("K-1", "docs/kpi/K-1", "near the queue and not the agent")]
        found = tr.search("NEAR AND NOT OR queue", passages, _gate(), "ann", ignore_words=(), limit=5)
        self.assertEqual([p.passage_id for p in found], ["K-1"])

    def test_ignored_words_match_nothing_and_the_limit_is_kept(self) -> None:
        passages = [tr.Passage(f"K-{n}", f"docs/kpi/K-{n}", "the queue report") for n in (1, 2, 3)]
        self.assertEqual(tr.search("the", passages, _gate(), "ann", ignore_words=("the",), limit=5), [])
        self.assertEqual(len(tr.search("queue", passages, _gate(), "ann", ignore_words=(), limit=2)), 2)

    def test_only_passages_with_the_most_search_words_are_quoted(self) -> None:
        """Finding 19: one shared word is not enough when a passage holds every search word."""
        passages = [tr.Passage("K-1", "docs/kpi/K-1", "The guide index"), tr.Passage("K-2", "docs/kpi/K-2", "AHT guide: talk plus hold"),
                    tr.Passage("K-3", "docs/kpi/K-3", "Quality guide"), tr.Passage("K-4", "docs/kpi/K-4", "AHT target")]
        found = tr.search("AHT guide", passages, _gate(), "ann", ignore_words=(), limit=5)
        self.assertEqual([p.passage_id for p in found], ["K-2"])
        half = tr.search("AHT guide", passages, _gate(), "ann", ignore_words=(), limit=5, share=0.5)
        self.assertEqual(sorted(p.passage_id for p in half), ["K-1", "K-2", "K-3", "K-4"])

    def test_generated_quoted_passages_hold_the_most_search_words(self) -> None:
        import random

        words = ("queue", "agent", "shift", "break", "rota", "skill", "site", "team")
        for seed in range(15):
            rng = random.Random(seed)
            passages = [tr.Passage(f"G-{n}", f"docs/kpi/G-{n}", " ".join(rng.sample(words, rng.randint(1, 4)))) for n in range(8)]
            asked = rng.sample(words, 3)
            found = tr.search(" ".join(asked), passages, _gate(), "ann", ignore_words=(), limit=8)
            coverage = {p.passage_id: len(set(asked) & set(p.text.split())) for p in passages}
            best = max(coverage.values())
            expected = sorted(pid for pid, c in coverage.items() if c == best and c > 0)
            self.assertEqual(sorted(p.passage_id for p in found), expected, seed)

    def test_a_row_restricted_table_reached_by_a_join_is_refused(self) -> None:
        base = _model()
        model = mg.Model(
            tables=(*base.tables, mg.Table("queues", ("queue",), label="queue")), measures=base.measures,
            dimensions=(mg.Dimension("site", "queues", "site", column_type="nvarchar"),),
            links=(mg.Link("obs", "queue", "queues", "queue", accepted=True),),
        )
        rule = pg.RowRule("analyst", "src/queues", pg.Effect.ALLOW, (pg.Condition("site", ("north",)),))
        gate = _gate((rule,))
        built = mb.build(_spec("AHT"), model, group_by=("site",), row_filter=lambda t: gate.row_filter("ann", "src/" + t))
        self.assertEqual((built.decision.allowed, built.decision.plan), (False, None))

    def test_a_non_ascii_row_rule_runs_on_sqlite_and_is_unicode_on_sql_server(self) -> None:
        conn = _db()
        self.addCleanup(conn.close)
        conn.execute("UPDATE obs SET queue = '\u5317' WHERE row_id = 'R1'")
        rule = pg.RowRule("analyst", "src/obs", pg.Effect.ALLOW, (pg.Condition("queue", ("\u5317",)),))
        built = mb.build(_spec("AHT"), _model(), row_filter=lambda t: _gate((rule,)).row_filter("ann", "src/" + t))
        self.assertIn("N'\u5317'", built.decision.sql("tsql"))
        self.assertEqual(_value(built, conn), 90.0)

    def test_hidden_names_leave_no_label_filename_or_link(self) -> None:
        gate = _gate()
        for text in ("Customer Cora Nilsen account", "cora_nilsen_customer.html", '<a href="/customers/cora-nilsen">CORANILSEN</a>'):
            shown = gate.mask_output(text, hidden_names=("Cora Nilsen",))
            self.assertNotIn("nilsen", shown.lower())
        self.assertEqual(gate.mask_output("Queue North summary", hidden_names=("Cora Nilsen",)), "Queue North summary")


if __name__ == "__main__":
    unittest.main()
