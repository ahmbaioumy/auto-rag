"""WO app2 points 4-5: result rows go through THE release (G9 classify_result + release_rows, origins from the built query) before
claims, model draft, text, cache and audit; the M1 wiring builds the model per generation and fails closed without a snapshot.

Untested when written (builder runs no tests).
"""

from __future__ import annotations

import dataclasses
import sqlite3
import unittest

from sqlglot import expressions as exp

from autorag.engine import answer_engine as ae
from autorag.engine import answer_factory as af
from autorag.engine import audit as audit_mod
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine import policy_gate as pg
from autorag.engine.config import ConfigService
from autorag.engine.sensitive import build_policy
from autorag.tests import test_g4_engine as te
from autorag.tests import test_g4_fix2 as tf2

setUpModule = te.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = te.tearDownModule  # noqa: N816

_PHONES = (49170123456, 49170654321)  # two phone numbers stored as numbers; their SUM is phone-shaped too


def _token() -> str:
    return audit_mod._pii_patterns()[1]  # noqa: SLF001 - the release's own mask token


def _policy():
    service = ConfigService()
    return build_policy(service.load(), service)


def _decision(projection: exp.Expression) -> mg.Decision:
    return mg.Decision(True, plan=exp.select(exp.alias_(projection, mg.VALUE_COLUMN)).from_("obs"), columns=(mg.VALUE_COLUMN,))


def _phone_world(case: unittest.TestCase) -> te.World:
    world = te.World(case)
    conn = sqlite3.connect(world.db)
    conn.execute("ALTER TABLE obs ADD COLUMN caller_phone INTEGER")
    conn.executemany("UPDATE obs SET caller_phone = ? WHERE row_id = ?", [(_PHONES[0], "R1"), (_PHONES[1], "R2")])
    conn.commit()
    conn.close()
    cat = world.engine._catalogue
    model = dataclasses.replace(cat.model, measures=(*cat.model.measures,
                                                     mg.Measure("caller_phone", "obs", "caller_phone", column_type="int", additivity="additive")))
    phone = mb.MetricSpec("PHONE", "v", "SUM(caller_phone)", None, ("caller phone",), "", "Caller phone")
    world.engine._catalogue = dataclasses.replace(cat, model=model, metrics=(*cat.metrics, phone))
    return world


class ReleaseFunctionTests(unittest.TestCase):
    def test_count_is_exact_even_over_a_contact_column(self) -> None:
        origins = ae.plan_origins(_decision(exp.Count(this=exp.column("caller_phone"))), _policy())
        self.assertEqual(origins[mg.VALUE_COLUMN]["function"], "COUNT")
        out = ae.release_result([{mg.VALUE_COLUMN: 12345678901}], origins, policy=_policy(), audit=None)
        self.assertEqual(out, [{mg.VALUE_COLUMN: 12345678901}])

    def test_a_sum_over_a_contact_column_is_masked(self) -> None:
        origins = ae.plan_origins(_decision(exp.Sum(this=exp.column("caller_phone"))), _policy())
        out = ae.release_result([{mg.VALUE_COLUMN: 12345678901}], origins, policy=_policy(), audit=None)
        self.assertEqual(out, [{mg.VALUE_COLUMN: _token()}])

    def test_a_sum_over_plain_columns_stays_exact(self) -> None:
        origins = ae.plan_origins(_decision(exp.Sum(this=exp.column("answered"))), _policy())
        self.assertEqual(ae.release_result([{mg.VALUE_COLUMN: 15}], origins, policy=_policy(), audit=None), [{mg.VALUE_COLUMN: 15}])

    def test_unknown_origin_is_hidden(self) -> None:
        self.assertEqual(ae.release_result([{mg.VALUE_COLUMN: 15}], {mg.VALUE_COLUMN: {}}, policy=_policy(), audit=None),
                         [{mg.VALUE_COLUMN: _token()}])
        no_aggregate = ae.plan_origins(_decision(exp.column("caller_note")), _policy())
        self.assertEqual(no_aggregate, {mg.VALUE_COLUMN: {}})
        self.assertEqual(ae.plan_origins(mg.Decision(False), _policy()), {mg.VALUE_COLUMN: {}})


class EngineReleaseTests(unittest.TestCase):
    def test_a_contact_column_is_masked_in_the_answer(self) -> None:
        world = _phone_world(self)
        out = world.ask("What is caller phone?")
        self.assertIsNone(out.message_id, out)
        self.assertIn("Caller phone: " + _token(), out.text)
        self.assertNotIn(str(sum(_PHONES)), out.text)
        drafted: list[str] = []
        world.ask("What is caller phone?", draft=lambda rendered, claims, passages: drafted.append(rendered) or rendered)
        self.assertTrue(drafted and all(str(sum(_PHONES)) not in text for text in drafted))  # the model never sees the value
        self.assertTrue(all(str(sum(_PHONES)) not in str(event) for event in world.events()))

    def test_count_and_plain_sums_stay_exact_in_the_answer(self) -> None:
        world = te.World(self)
        self.assertIn("15", world.ask("What is answered contacts?").text)  # 10 + 5, a SUM over a plain column
        self.assertEqual(world.ask("What is AHT?").text, "Average handle time: 82.00 seconds")

    def test_a_second_user_with_other_rights_never_gets_the_first_users_cached_answer(self) -> None:
        world = te.World(self)
        state = world.policy.state
        world.policy.change(principals={**state.principals, "bob": pg.Principal("bob", roles=("viewer",))},
                            rules=(*state.rules, pg.Rule("viewer", "src/obs", pg.Effect.ALLOW)))
        first = world.ask("Quote the quality definition")
        self.assertEqual(first.evidence, ("D-18",))
        self.assertIn("put", world.cache_calls)
        for other in ("bob", "eve"):
            out = world.engine.answer("Quote the quality definition", other)
            self.assertEqual(out.evidence, (), other)
            self.assertNotIn("[D-18]", out.text, other)
            self.assertNotIn("Quality score is points", out.text, other)


class GenerationModelTests(unittest.TestCase):
    """M1 wiring: without a fixed model the engine builds it per generation; a generation without a snapshot answers no number."""

    def setUp(self) -> None:
        tf2.FactoryPackTests.setUp(self)  # type: ignore[arg-type]

    def test_no_snapshot_gives_an_empty_model_and_no_number(self) -> None:
        engine = af.build_engine(config_service=self.service, pack=tf2._tickets(), source_id="src", store=self.store,
                                 connector=self.connector, egress=self.egress, audit=self.audit, gate=self.gate,
                                 entrypoint=tf2.tk._Entrypoint(self.gate, self.store), today=lambda: te._TODAY)
        out = engine.answer("What was the ticket close rate in December 2026?", "ann")
        self.assertEqual(out.text, "")
        self.assertIsNotNone(out.message_id)

    def test_the_fingerprint_changes_with_the_model(self) -> None:
        other = dataclasses.replace(self.model, measures=self.model.measures[:1])
        self.assertNotEqual(af.model_fingerprint(self.model), af.model_fingerprint(other))


if __name__ == "__main__":
    unittest.main()
