"""G4 PolicyGate (ACCESS_CONTRACT sections 2-3): default deny, parent DENY, fail-safe rows, D26, epoch-bound cache, G5 types."""

from __future__ import annotations

import dataclasses
import sqlite3
import unittest
from unittest import mock

from autorag.engine import policy_gate as pg
from autorag.engine import answer_factory as af
from autorag.engine import refresh_contract as rc
from autorag.engine.sensitive import build_policy
from autorag.engine.config import ConfigError, ConfigService
from autorag.testsupport import g3_netguard

_GUARD = None
_TABLE = "src/dbo/tickets"
_ALLOW, _DENY = pg.Effect.ALLOW, pg.Effect.DENY


def setUpModule() -> None:
    global _GUARD
    _GUARD = g3_netguard.sockets_blocked()
    _GUARD.__enter__()


def tearDownModule() -> None:
    _GUARD.__exit__(None, None, None)


class Source:
    def __init__(self, **more: object) -> None:
        self.state = pg.PolicyState(
            acl_epoch=7,
            principals={"ann": pg.Principal("ann", roles=("analyst",)), "bob": pg.Principal("bob", roles=("guest",))},
            rules=(pg.Rule("analyst", _TABLE, _ALLOW),),
            row_rules=(), sensitivity={},
        )
        self.change(**more)

    def change(self, **more: object) -> None:
        self.state = dataclasses.replace(self.state, **more)

    def snapshot(self) -> pg.PolicyState:
        return self.state


def _gate(source: Source, masked: bool | None = None, masked_tags: tuple[str, ...] | None = None) -> pg.PolicyGate:
    service = ConfigService()
    config = service.load()
    use = config.get("privacy.mask_customer_data") if masked is None else masked
    return pg.PolicyGate(source, sensitive=build_policy(config, service), mask_enabled=use, masked_tags=masked_tags)


def _handoff(gate: pg.PolicyGate, principal: str, resources: tuple[str, ...], question: str = "q", decision=rc.FreshnessDecision.HISTORICAL,
             generation: int = 3, watermark: str = "w1") -> rc.AnswerHandoff:
    auth = gate.check(principal, resources)
    marks = (("src", watermark),)
    identity = rc.CacheIdentity(question, principal, auth.effective_role_scope, generation, auth.acl_version, marks)
    fresh = (("src", rc.FreshnessResult(decision, None, None, None)),)
    return rc.AnswerHandoff(question, principal, auth, rc.GenerationPin(generation, "t"), marks, identity, fresh)


class DecisionTests(unittest.TestCase):
    def test_missing_mask_setting_defaults_to_masked(self) -> None:
        class MissingConfig:
            def engine_setting(self, section: str, key: str) -> str:
                return "privacy.mask_customer_data"

            def load(self):
                class Values:
                    @staticmethod
                    def get(key: str):
                        return None
                return Values()

        self.assertTrue(af.mask_setting_enabled(MissingConfig()))

    def test_default_deny(self) -> None:
        gate = _gate(Source())
        self.assertTrue(gate.check("ann", (_TABLE,)).allowed)
        self.assertFalse(gate.check("bob", (_TABLE,)).allowed)
        self.assertFalse(gate.check("nobody", (_TABLE,)).allowed)
        self.assertFalse(gate.check("ann", (_TABLE, "src/dbo/other")).allowed)
        self.assertFalse(gate.check("ann", ()).allowed)

    def test_parent_deny_beats_child_allow(self) -> None:
        for parent in ("src", "src/dbo", _TABLE):
            gate = _gate(Source(rules=(pg.Rule("analyst", _TABLE + "/team", _ALLOW), pg.Rule("analyst", _TABLE, _ALLOW),
                                       pg.Rule("analyst", parent, _DENY))))
            self.assertFalse(gate.check("ann", (_TABLE + "/team",)).allowed, parent)

    def test_name_prefix_is_not_a_parent(self) -> None:
        self.assertFalse(_gate(Source()).check("ann", (_TABLE + "_private",)).allowed)

    def test_disabled_principal_is_denied(self) -> None:
        source = Source(principals={"ann": pg.Principal("ann", roles=("analyst",), status="disabled")})
        self.assertFalse(_gate(source).check("ann", (_TABLE,)).allowed)

    def test_d26_columns(self) -> None:
        source = Source(sensitivity={_TABLE + "/pwd": "secret", _TABLE + "/email": "contact_data", _TABLE + "/odd": "new_tag"})
        gate = _gate(source)
        for surface in pg.Surface:
            self.assertFalse(gate.check("ann", (_TABLE + "/pwd",), surface=surface).allowed)
            self.assertFalse(gate.check("ann", (_TABLE + "/odd",), surface=surface).allowed)
        self.assertTrue(gate.check("ann", (_TABLE + "/email",), surface=pg.Surface.RESULT_TABLE).allowed)
        for surface in (pg.Surface.CONTEXT, pg.Surface.CARD, pg.Surface.INDEX):
            self.assertFalse(gate.check("ann", (_TABLE + "/email",), surface=surface).allowed)

    def test_result_table_is_masked_by_default(self) -> None:
        source = Source(sensitivity={_TABLE + "/email": "contact_data", _TABLE + "/pwd": "secret", _TABLE + "/who": "contact_data"})
        rows = [{"who": "Cora Nilsen", "email": "cora@example.test", "pwd": "x", "cases": 1}]
        shown = _gate(source).result_table("ann", _TABLE, rows)
        self.assertEqual(set(shown[0]), {"who", "email", "cases"})
        self.assertEqual(shown[0]["cases"], 1)
        for value in ("Cora Nilsen", "cora@example.test"):
            self.assertNotIn(value, str(shown))
        self.assertIn("cora@example.test", str(_gate(source, masked=False).result_table("ann", _TABLE, rows)))
        self.assertEqual(_gate(source).result_table("bob", _TABLE, rows), [])

    def test_missing_or_empty_mask_tag_list_denies_the_column(self) -> None:
        source = Source(sensitivity={_TABLE + "/email": "contact_data"})
        service = ConfigService()
        original = ConfigService.engine_setting

        def missing_mask_tags(instance, section: str, key: str):
            if section == "policy_gate" and key == "masked_tags":
                raise ConfigError("masked_tags")
            return original(instance, section, key)

        with mock.patch.object(ConfigService, "engine_setting", missing_mask_tags):
            missing = pg.PolicyGate(source, sensitive=build_policy(service.load(), service), mask_enabled=True)
            self.assertFalse(missing.check("ann", (_TABLE + "/email",), surface=pg.Surface.RESULT_TABLE).allowed)
        for tags in ((), ("contact_data",)):
            gate = _gate(source, masked_tags=tags)
            expected = bool(tags)
            self.assertEqual(gate.check("ann", (_TABLE + "/email",), surface=pg.Surface.RESULT_TABLE).allowed, expected)
            if not tags:
                self.assertFalse(gate.check("ann", (_TABLE + "/email",), surface=pg.Surface.CONTEXT).allowed)

    def test_unknown_tag_stays_denied_when_mask_tag_list_is_configured(self) -> None:
        gate = _gate(Source(sensitivity={_TABLE + "/email": "new_tag"}), masked_tags=("contact_data",))
        for surface in pg.Surface:
            self.assertFalse(gate.check("ann", (_TABLE + "/email",), surface=surface).allowed)

    def test_d26_tag_on_a_table_or_schema_covers_its_columns(self) -> None:
        """Finding 16: the most restrictive tag on the resource or any ancestor applies."""
        for tagged in (_TABLE, "src/dbo"):
            gate = _gate(Source(sensitivity={tagged: "secret"}))
            for surface in pg.Surface:
                self.assertFalse(gate.check("ann", (_TABLE + "/amount",), surface=surface).allowed, (tagged, surface))
        contact = _gate(Source(sensitivity={_TABLE: "contact_data"}))
        self.assertTrue(contact.check("ann", (_TABLE + "/who",), surface=pg.Surface.RESULT_TABLE).allowed)
        for surface in (pg.Surface.CONTEXT, pg.Surface.CARD, pg.Surface.INDEX):
            self.assertFalse(contact.check("ann", (_TABLE + "/who",), surface=surface).allowed)
        unknown = _gate(Source(sensitivity={"src": "new_tag"}))
        self.assertFalse(unknown.check("ann", (_TABLE + "/x",), surface=pg.Surface.RESULT_TABLE).allowed)
        rows = [{"who": "Cora Nilsen", "cases": 1}]
        self.assertNotIn("Cora Nilsen", str(contact.result_table("ann", _TABLE, rows)))

    def test_generated_inherited_secret_never_readable(self) -> None:
        import random

        for seed in range(20):
            rng = random.Random(seed)
            depth = rng.randint(1, 4)
            parts = ["src"] + [f"p{rng.randint(0, 9)}" for _ in range(depth)]
            column = "/".join(parts + ["col"])
            ancestor = "/".join(parts[: rng.randint(1, len(parts))])
            gate = _gate(Source(rules=(pg.Rule("analyst", "src", _ALLOW),), sensitivity={ancestor: "secret"}))
            for surface in pg.Surface:
                self.assertFalse(gate.check("ann", (column,), surface=surface).allowed, (seed, ancestor, column))

    def test_mask_flag_may_be_read_per_call(self) -> None:
        source = Source(sensitivity={_TABLE + "/email": "contact_data"})
        state = {"mask": False}
        service = ConfigService()
        gate = pg.PolicyGate(source, sensitive=build_policy(service.load(), service), mask_enabled=lambda: state["mask"])
        rows = [{"email": "cora@example.test"}]
        for surface in (pg.Surface.CONTEXT, pg.Surface.CARD, pg.Surface.INDEX):
            self.assertFalse(gate.check("ann", (_TABLE + "/email",), surface=surface).allowed)
        self.assertIn("cora@example.test", str(gate.result_table("ann", _TABLE, rows)))
        state["mask"] = True
        self.assertNotIn("cora@example.test", str(gate.result_table("ann", _TABLE, rows)))
        for surface in (pg.Surface.CONTEXT, pg.Surface.CARD, pg.Surface.INDEX):
            self.assertFalse(gate.check("ann", (_TABLE + "/email",), surface=surface).allowed)
        self.assertTrue(gate.masking())


class RowRuleTests(unittest.TestCase):
    def _ids(self, *row_rules: pg.RowRule, principal: str = "ann") -> list[int]:
        gate = _gate(Source(row_rules=row_rules))
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute("CREATE TABLE tickets (id INTEGER, store INTEGER)")
        conn.executemany("INSERT INTO tickets VALUES (?, ?)", [(1, 1), (2, 2), (3, None), (4, 3)])
        where = gate.row_filter(principal, _TABLE).sql(dialect="sqlite")
        return [r[0] for r in conn.execute("SELECT id FROM tickets WHERE " + where + " ORDER BY id")]

    def _rule(self, effect: pg.Effect, *values: object) -> pg.RowRule:
        return pg.RowRule("analyst", _TABLE, effect, (pg.Condition("store", values),) if values else ())

    def test_allow_except_deny(self) -> None:
        self.assertEqual(self._ids(self._rule(_ALLOW, 1, 2), self._rule(_DENY, 2)), [1])

    def test_unknown_allow_and_unknown_deny_both_exclude_null(self) -> None:
        self.assertEqual(self._ids(self._rule(_ALLOW, 1, 2, 3)), [1, 2, 4])
        self.assertEqual(self._ids(self._rule(_ALLOW), self._rule(_DENY, 2)), [1, 4])

    def test_no_deny_rule_never_denies_all(self) -> None:
        self.assertEqual(self._ids(self._rule(_ALLOW)), [1, 2, 3, 4])

    def test_no_allow_row_rule_means_no_rows_when_rows_are_restricted(self) -> None:
        self.assertEqual(self._ids(self._rule(_DENY, 2)), [])
        self.assertEqual(self._ids(self._rule(_ALLOW), principal="bob"), [])

    def test_table_without_row_rules_has_no_filter(self) -> None:
        self.assertIsNone(_gate(Source()).row_filter("ann", _TABLE))

    def test_values_are_data_not_sql(self) -> None:
        self.assertEqual(self._ids(self._rule(_ALLOW, "1); DROP TABLE tickets; --")), [])


class CacheAndReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.source = Source(rules=(pg.Rule("analyst", _TABLE, _ALLOW), pg.Rule("guest", _TABLE, _ALLOW)))
        self.gate, self.cache = _gate(self.source), pg.AnswerCache()

    def test_key_partitions_on_every_component(self) -> None:
        base = _handoff(self.gate, "ann", (_TABLE,)).cache_identity
        changes = dict(question="q2", principal_id="bob", effective_role_scope=("x",), knowledge_generation=4, acl_version="8",
                       source_watermarks=(("src", "w2"),))
        keys = {pg.cache_key(base)} | {pg.cache_key(dataclasses.replace(base, **{k: v})) for k, v in changes.items()}
        self.assertEqual(len(keys), len(changes) + 1)

    def test_answer_is_cached_per_principal_only(self) -> None:
        ann = _handoff(self.gate, "ann", (_TABLE,))
        self.assertEqual(pg.release(self.gate, self.cache, ann, (_TABLE,), "A").response, "A")
        self.assertEqual(pg.cached(self.gate, self.cache, ann, (_TABLE,)), "A")
        self.assertIsNone(pg.cached(self.gate, self.cache, _handoff(self.gate, "bob", (_TABLE,)), (_TABLE,)))

    def test_denied_principal_never_reads_the_cache(self) -> None:
        handoff = _handoff(self.gate, "ann", (_TABLE,))
        pg.release(self.gate, self.cache, handoff, (_TABLE,), "A")
        self.source.change(rules=())
        self.assertIsNone(pg.cached(self.gate, self.cache, handoff, (_TABLE,)))

    def test_epoch_change_in_flight_refuses_and_writes_nothing(self) -> None:
        handoff = _handoff(self.gate, "ann", (_TABLE,))
        self.source.change(acl_epoch=8)
        out = pg.release(self.gate, self.cache, handoff, (_TABLE,), "A")
        self.assertEqual((out.response, out.message_id), (None, "MSG-ACC-02"))
        self.assertEqual(len(self.cache), 0)

    def test_old_epoch_entries_are_evicted(self) -> None:
        handoff = _handoff(self.gate, "ann", (_TABLE,))
        pg.release(self.gate, self.cache, handoff, (_TABLE,), "A")
        self.source.change(acl_epoch=8)
        self.assertIsNone(pg.cached(self.gate, self.cache, handoff, (_TABLE,)))
        self.assertEqual(len(self.cache), 0)

    def _logged(self, principal: str, resources: tuple[str, ...]) -> list[str]:
        handoff = _handoff(self.gate, principal, (_TABLE,))
        log: list[str] = []
        real_check, real_get = self.gate.check, self.cache.get

        def check(*args: object, **kwargs: object) -> object:
            log.append("authorize")
            return real_check(*args, **kwargs)

        def get(*args: object) -> object:
            log.append("cache_read")
            return real_get(*args)

        self.gate.check, self.cache.get = check, get  # type: ignore[method-assign]
        pg.cached(self.gate, self.cache, handoff, resources)
        return log

    def test_authorization_comes_before_the_cache_read(self) -> None:
        self.assertEqual(self._logged("ann", (_TABLE,)), ["authorize", "cache_read"])

    def test_a_denied_request_never_touches_the_cache_read(self) -> None:
        self.assertEqual(self._logged("ann", ("src/dbo/other",)), ["authorize"])

    def test_principal_disabled_in_flight_without_epoch_change(self) -> None:
        handoff = _handoff(self.gate, "ann", (_TABLE,))
        self.source.change(principals={"ann": pg.Principal("ann", roles=("analyst",), status="disabled")})
        self.assertEqual(pg.release(self.gate, self.cache, handoff, (_TABLE,), "A").message_id, "MSG-ACC-02")

    def test_never_permitted_is_the_plain_denial(self) -> None:
        handoff = _handoff(self.gate, "ann", ("src/dbo/other",))
        self.assertEqual(pg.release(self.gate, self.cache, handoff, ("src/dbo/other",), "A").message_id, "MSG-ACC-01")

    def test_forged_identity_is_refused(self) -> None:
        handoff = _handoff(self.gate, "ann", (_TABLE,))
        forged = dataclasses.replace(handoff, cache_identity=dataclasses.replace(handoff.cache_identity, principal_id="bob"))
        refused = pg.release(self.gate, self.cache, forged, (_TABLE,), "A")
        self.assertEqual((refused.response, refused.message_id, len(self.cache)), (None, "MSG-ACC-01", 0))

    def test_freshness_refusal_and_live_answers(self) -> None:
        stale = _handoff(self.gate, "ann", (_TABLE,), decision=rc.FreshnessDecision.REFUSE)
        self.assertIsNone(pg.release(self.gate, self.cache, stale, (_TABLE,), "A").response)
        live = _handoff(self.gate, "ann", (_TABLE,), decision=rc.FreshnessDecision.LIVE)
        self.assertEqual(pg.release(self.gate, self.cache, live, (_TABLE,), "A").response, "A")
        self.assertEqual(len(self.cache), 0)

    def test_latest_bypass_follows_the_setting(self) -> None:
        handoff = _handoff(self.gate, "ann", (_TABLE,))
        pg.release(self.gate, self.cache, handoff, (_TABLE,), "A", latest=True)
        self.assertEqual(len(self.cache), 0)
        pg.release(self.gate, self.cache, handoff, (_TABLE,), "A", latest=True, latest_bypasses=False)
        self.assertEqual(pg.cached(self.gate, self.cache, handoff, (_TABLE,), latest=True, latest_bypasses=False), "A")
        self.assertIsNone(pg.cached(self.gate, self.cache, handoff, (_TABLE,), latest=True))

    def test_missing_freshness_fails_closed(self) -> None:
        handoff = dataclasses.replace(_handoff(self.gate, "ann", (_TABLE,)), freshness=())
        self.assertIsNone(pg.release(self.gate, self.cache, handoff, (_TABLE,), "A").response)

    def test_gate_is_the_g5_access_checker(self) -> None:
        self.assertIsInstance(self.gate.check("ann", (_TABLE,)), rc.AuthorizationSnapshot)


if __name__ == "__main__":
    unittest.main()
