"""WO-G4 M1: knowledge -> answer model. One test class per rule 1-8 of the approved design (run-model-link-design-top/final.txt,
CARD 1). Built in memory: discovery.Snapshot + JoinEvidence -> the production import_knowledge -> build_answer_model. No database."""

from __future__ import annotations

import dataclasses
import unittest
from typing import Any, Sequence
from unittest import mock

from autorag.engine import answer_model as am
from autorag.engine import discovery
from autorag.engine import knowledge_import as ki
from autorag.engine import metric_guards as mg
from autorag.engine.config import ConfigService
from autorag.engine.join_evidence import JoinEdge, JoinEvidence

_SVC = ConfigService()
_TEXT, _INT, _NUM, _DATE = "NVARCHAR(40)", "INTEGER", "NUMERIC(12,2)", "DATE"


def _col(name: str, kind: str = _TEXT, **more: Any) -> discovery.ColumnInfo:
    base: dict[str, Any] = {"name": name, "type_name": kind, "nullable": True, "ordinal": 0, "checked": True}
    base.update(more)
    return discovery.ColumnInfo(**base)


def _table(name: str, columns: Sequence[discovery.ColumnInfo], pk: Sequence[str] = ()) -> discovery.TableInfo:
    return discovery.TableInfo(schema_name="main", name=name, columns=list(columns), primary_key=tuple(pk))


def _edge(rel: str, child: str, child_cols: Sequence[str], parent: str, parent_cols: Sequence[str], *, trust: str = "verified-proof",
          accepted: bool = True, cardinality: str = "many_to_one", **more: Any) -> JoinEdge:
    return JoinEdge(rel_id=rel, from_schema="main", from_table=child, from_cols=tuple(child_cols), to_schema="main", to_table=parent,
                    to_cols=tuple(parent_cols), cardinality=cardinality, trust_level=trust, accepted=accepted, status_text="s",
                    sources=more.pop("sources", ["declared_fk"]), **more)


def _build(tables: Sequence[discovery.TableInfo], edges: Sequence[JoinEdge] = (), *, pack: dict | None = None,
           confirmations: Sequence[am.Confirmation] = (), classes: dict | None = None, shares: dict | None = None) -> am.ModelBuild:
    snap = discovery.Snapshot(dialect="sqlite", tables=list(tables))
    evidence = JoinEvidence(edges=list(edges))
    res = ki.import_knowledge(config=_SVC.load(), config_service=_SVC, snapshot=snap, relationships=evidence)
    return am.build_answer_model(res.items, snap, am.classes_from_column_info(snap) if classes is None else classes, pack or {},
                                 confirmations, config_service=_SVC, hidden_names=res.hidden_names, evidence=evidence,
                                 rule_shares=shares)


_PARENT = _table("p", [_col("p_id", _INT), _col("region")], pk=["p_id"])
_CHILD = _table("c", [_col("c_id", _INT), _col("p_id", _INT), _col("amount", _NUM)], pk=["c_id"])
_LINK = _edge("rel_cp", "c", ["p_id"], "p", ["p_id"])
_PACK = {"standard_fields": {"amount": {"unit": "currency", "additivity": "additive"}}, "validation_rules": [{"id": "R01", "rule": "amount >= 0"}]}
_SUM = mg.Request(metric="AMOUNT", formula="SUM(amount)", filters=(mg.Filter("region", "West"),), require_column_types=True)


def _queue(build: am.ModelBuild, kind: str) -> dict[str, am.QueueEntry]:
    return {e.subject: e for e in build.admin_queue if e.kind == kind}


class Rule1ColumnsTests(unittest.TestCase):
    def test_only_checked_public_or_restricted_columns_enter(self) -> None:
        table = _table("d", [_col("d_id", _INT), _col("label"), _col("note", checked=False), _col("mail", sensitive=True),
                             _col("mail box"), _col("blob", unreadable=True), _col("secret_code"), _col("kept")], pk=["d_id"])
        classes = am.classes_from_column_info(discovery.Snapshot(dialect="sqlite", tables=[table]))
        classes[("main", "d", "secret_code")] = "secret"
        classes[("main", "d", "kept")] = "restricted"
        del classes[("main", "d", "label")]  # missing from the map = unchecked
        build = _build([table], classes=classes)
        self.assertEqual({d.id for d in build.model.dimensions}, {"kept"})
        # the sensitive column and every name holding it never appear: not in the model, the fingerprint input or the queue
        self.assertNotIn("mail", repr(dataclasses.asdict(build.model)) + repr(build.admin_queue))

    def test_a_name_two_tables_share_gets_its_table_name(self) -> None:
        build = _build([_table("p", [_col("p_id", _INT), _col("name")], ["p_id"]), _table("q", [_col("q_id", _INT), _col("name")], ["q_id"])])
        self.assertEqual({d.id for d in build.model.dimensions}, {"p_name", "q_name"})


class Rule2AutomaticLinkTests(unittest.TestCase):
    def test_measured_unique_parent_edge_enters_the_answer_model_with_runtime_origin(self) -> None:
        parent = _table("customers", [_col("customer_id", _INT), _col("region")])
        child = _table("orders", [_col("order_id", _INT), _col("customer_id", _INT), _col("amount", _NUM)], pk=["order_id"])
        edge = _edge("rel_measured", "orders", ["customer_id"], "customers", ["customer_id"], sources=["inference"],
                     unique_parent_key=True, parent_key_origin="measured", orphan_rows=0, checked_rows=60)
        build = _build([parent, child], [edge], pack=_PACK, shares={"R01": 1.0})
        self.assertEqual(build.model.links, (mg.Link(
            "orders", "customer_id", "customers", "customer_id", accepted=True,
            parent_key_origin="measured", rel_id="rel_measured",
        ),))

    def test_hidden_declared_key_link_is_used_without_exposing_the_columns(self) -> None:
        parent = _table("parent", [_col("id", _INT, sensitive=True, sensitive_reason="name")], pk=["id"])
        child = _table("child", [_col("parent_id", _INT, sensitive=True, sensitive_reason="name"), _col("amount", _NUM)])
        edge = _edge("rel_private", "child", ["parent_id"], "parent", ["id"],
                     unique_parent_key=True, parent_key_origin="declared", orphan_rows=0, checked_rows=5)
        build = _build([parent, child], [edge], pack=_PACK, shares={"R01": 1.0})
        self.assertEqual(len(build.model.links), 1, build.admin_queue)
        self.assertTrue(build.model.links[0].accepted)
        self.assertNotIn("parent_id", build.fingerprint)
        self.assertNotIn("parent.id", {d.id for d in build.model.dimensions})

    def test_a_verified_single_column_link_to_a_proven_key_is_used(self) -> None:
        build = _build([_PARENT, _CHILD], [_LINK])
        self.assertEqual(build.model.links, (mg.Link("c", "p_id", "p", "p_id", accepted=True),))
        self.assertEqual(_queue(build, am.Q_LINK), {})

    def test_wrong_shape_or_a_parent_column_that_is_no_key_is_left_out(self) -> None:
        parent = _table("p", [_col("p_id", _INT), _col("p_code", _INT), _col("region")], pk=["p_id"])
        edges = [_edge("rel_two", "c", ["p_id", "c_id"], "p", ["p_id", "p_code"]), _edge("rel_nokey", "c", ["c_id"], "p", ["p_code"]),
                 _edge("rel_many", "c", ["p_id"], "p", ["p_id"], cardinality="one_to_many")]
        build = _build([parent, _CHILD], edges)
        # never joined over; the open ones reach the planner as not accepted (they can block a silent choice)
        self.assertEqual([k for k in build.model.links if k.accepted], [])
        reasons = {e.subject: e.reason for e in build.admin_queue if e.kind == am.Q_LINK}
        self.assertEqual(reasons, {"relationship:rel_two": am.R_SHAPE, "relationship:rel_nokey": am.R_PARENT_KEY,
                                   "relationship:rel_many": am.R_SHAPE})


class Rule3UnprovenLinkTests(unittest.TestCase):
    _INFERRED = _edge("rel_cp", "c", ["p_id"], "p", ["p_id"], trust="inferred", accepted=False, orphan_rows=1, checked_rows=33,
                      inclusion=0.97)

    def test_an_unproven_link_goes_to_the_admin_with_its_evidence_and_is_refused(self) -> None:
        build = _build([_PARENT, _CHILD], [self._INFERRED], pack=_PACK, shares={"R01": 1.0})
        self.assertEqual(build.model.links, (mg.Link("c", "p_id", "p", "p_id", accepted=False),))
        entry = _queue(build, am.Q_LINK)["relationship:rel_cp"]
        self.assertEqual(entry.reason, am.R_NOT_PROVEN)
        self.assertIn(("orphan_rows", "1"), entry.evidence)
        self.assertIn(("checked_rows", "33"), entry.evidence)
        refused = mg.plan_metric(build.model, _SUM)
        self.assertEqual((refused.allowed, refused.message_id), (False, mg.MSG_LINK_UNCONFIRMED))

    def test_admin_accept_uses_it_reject_drops_it_and_no_admin_lifts_a_missing_key(self) -> None:
        accept = am.Confirmation(am.Q_LINK, "relationship:rel_cp", am.ACCEPT)
        build = _build([_PARENT, _CHILD], [self._INFERRED], pack=_PACK, shares={"R01": 1.0}, confirmations=[accept])
        self.assertEqual(build.model.links, (mg.Link("c", "p_id", "p", "p_id", accepted=True),))
        self.assertTrue(mg.plan_metric(build.model, _SUM).allowed)
        rejected = _build([_PARENT, _CHILD], [self._INFERRED], confirmations=[am.Confirmation(am.Q_LINK, "relationship:rel_cp", am.REJECT)])
        self.assertEqual((rejected.model.links, _queue(rejected, am.Q_LINK)), ((), {}))
        keyless = _table("p", [_col("p_id", _INT), _col("region")])
        refused = _build([keyless, _CHILD], [self._INFERRED], confirmations=[accept])
        self.assertEqual([k for k in refused.model.links if k.accepted], [])
        self.assertEqual(_queue(refused, am.Q_LINK)["relationship:rel_cp"].reason, am.R_PARENT_KEY)


class Rule4KeylessTableTests(unittest.TestCase):
    def test_a_keyless_table_has_no_grain_is_never_a_parent_but_may_join_up(self) -> None:
        keyless = _table("c", [_col("p_id", _INT), _col("amount", _NUM)])
        build = _build([_PARENT, keyless], [_LINK], pack=_PACK, shares={"R01": 1.0})
        self.assertEqual(next(t for t in build.model.tables if t.name == "c").grain, ())
        self.assertTrue(mg.plan_metric(build.model, _SUM).allowed)
        upward = _build([_table("p", [_col("p_id", _INT), _col("region")]), _CHILD], [_LINK])
        self.assertEqual([k for k in upward.model.links if k.accepted], [])


class Rule5TypesTests(unittest.TestCase):
    def test_column_types_come_from_the_snapshot_and_an_unknown_type_is_refused(self) -> None:
        child = _table("c", [_col("c_id", _INT), _col("p_id", _INT), _col("amount", "MONEYISH")], pk=["c_id"])
        pack = {"standard_fields": {"amount": {"unit": "currency", "additivity": "additive"}}}
        build = _build([_PARENT, child], [_LINK], pack=pack,
                       confirmations=[am.Confirmation(am.Q_BINDING, "amount", table="c", column="amount")])
        self.assertEqual(_queue(build, am.Q_BINDING)["amount"].reason, am.R_ADMIN_UNUSABLE)  # a type that does not fit: never bound
        self.assertEqual(next(d for d in build.model.dimensions if d.id == "region").column_type, _TEXT)

    def test_exactly_one_date_column_is_the_time_column_several_wait_for_the_admin(self) -> None:
        one = _build([_table("e", [_col("e_id", _INT), _col("day", _DATE)], ["e_id"])])
        self.assertEqual((one.model.tables[0].time_column, one.model.tables[0].time_unit), ("day", one.model.time_units[0]))
        two_cols = [_col("e_id", _INT), _col("opened", _DATE), _col("closed", "DATETIME")]
        two = _build([_table("e", two_cols, ["e_id"])])
        self.assertIsNone(two.model.tables[0].time_column)
        self.assertEqual(_queue(two, am.Q_TIME)["e"].choices, ("opened", "closed"))
        picked = _build([_table("e", two_cols, ["e_id"])], confirmations=[am.Confirmation(am.Q_TIME, "e", column="closed")])
        self.assertEqual(picked.model.tables[0].time_column, "closed")


class Rule6AdditivityTests(unittest.TestCase):
    def test_no_default_is_left_and_unknown_additivity_is_never_summed(self) -> None:
        self.assertIs(next(f for f in dataclasses.fields(mg.Measure) if f.name == "additivity").default, dataclasses.MISSING)
        self.assertIs(next(f for f in dataclasses.fields(mg.Link) if f.name == "accepted").default, dataclasses.MISSING)
        pack = {"standard_fields": {"amount": {"unit": "currency"}}, "validation_rules": [{"id": "R01", "rule": "amount >= 0"}]}
        build = _build([_PARENT, _CHILD], [_LINK], pack=pack, shares={"R01": 1.0})
        self.assertEqual(build.model.measures[0].additivity, "non_additive")
        refused = mg.plan_metric(build.model, _SUM)
        self.assertEqual((refused.allowed, refused.message_id), (False, mg.MSG_NON_ADDITIVE))
        admin = am.Confirmation(am.Q_BINDING, "amount", table="c", column="amount", additivity="additive")
        self.assertTrue(mg.plan_metric(_build([_PARENT, _CHILD], [_LINK], pack=pack, confirmations=[admin]).model, _SUM).allowed)


class Rule7BindingTests(unittest.TestCase):
    def test_automatic_only_with_name_type_and_a_holding_rule(self) -> None:
        bound = _build([_PARENT, _CHILD], [_LINK], pack=_PACK, shares={"R01": 1.0})
        self.assertEqual([(m.id, m.table, m.column, m.column_type) for m in bound.model.measures], [("amount", "c", "amount", _NUM)])
        low = _SVC.load().get("auto_build.rule_match_share") / 2
        for shares in (None, {"R01": low}):
            build = _build([_PARENT, _CHILD], [_LINK], pack=_PACK, shares=shares)
            self.assertEqual(build.model.measures, ())
            self.assertEqual(_queue(build, am.Q_BINDING)["amount"].choices, ("c.amount",))

    def test_two_candidate_columns_or_a_count_on_a_decimal_column_are_not_bound(self) -> None:
        other = _table("o", [_col("o_id", _INT), _col("amount", _NUM)], ["o_id"])
        self.assertEqual(_build([_PARENT, _CHILD, other], [_LINK], pack=_PACK, shares={"R01": 1.0}).model.measures, ())
        counted = {"standard_fields": {"amount": {"type": "count", "additivity": "additive"}}, "validation_rules": _PACK["validation_rules"]}
        self.assertEqual(_build([_PARENT, _CHILD], [_LINK], pack=counted, shares={"R01": 1.0}).model.measures, ())

    def test_a_hint_names_the_column_and_an_admin_choice_binds(self) -> None:
        child = _table("c", [_col("c_id", _INT), _col("p_id", _INT), _col("Total Value", _NUM)], pk=["c_id"])
        pack = {**_PACK, "field_name_hints": {"amount": ["total value"]}}
        self.assertEqual(_build([_PARENT, child], [_LINK], pack=pack, shares={"R01": 1.0}).model.measures[0].column, "Total Value")
        admin = am.Confirmation(am.Q_BINDING, "amount", table="c", column="amount")
        self.assertEqual(_build([_PARENT, _CHILD], [_LINK], pack=_PACK, confirmations=[admin]).model.measures[0].column, "amount")


class Rule8SeveralPathsTests(unittest.TestCase):
    def _model(self, links: Sequence[mg.Link]) -> mg.Model:
        tables = (mg.Table("f", ("f_id",)), mg.Table("m", ("m_id",)), mg.Table("d", ("d_id",)))
        return mg.Model(tables=tables, measures=(mg.Measure("x", "f", "x", additivity="additive", column_type="int"),),
                        dimensions=(mg.Dimension("d_name", "d", "name", column_type="nvarchar"),), links=tuple(links))

    _REQUEST = mg.Request(metric="X", formula="SUM(x)", filters=(mg.Filter("d_name", "A"),))
    _DIRECT = mg.Link("f", "d_id", "d", "d_id", accepted=True)
    _VIA = (mg.Link("f", "m_id", "m", "m_id", accepted=True), mg.Link("m", "d_id", "d", "d_id", accepted=True))

    def test_two_accepted_ways_are_refused_with_the_links_for_the_admin(self) -> None:
        # old: the shortest accepted path (the direct link) was used silently; new: refused, the admin chooses
        for links in ((self._DIRECT, *self._VIA), (self._DIRECT, mg.Link("f", "d2_id", "d", "d_id", accepted=True))):
            out = mg.plan_metric(self._model(links), self._REQUEST)
            self.assertEqual((out.allowed, out.reason, out.message_id), (False, mg.REASON_AMBIGUOUS, mg.MSG_PATH_AMBIGUOUS))
            self.assertIn("f.d_id -> d.d_id", dict(out.details)["first_links"])

    def test_two_live_roles_are_never_chosen_silently_until_the_admin_keeps_one(self) -> None:
        tables = [_table("g", [_col("g_id", _INT), _col("home_id", _INT), _col("away_id", _INT), _col("amount", _NUM)], ["g_id"]),
                  _table("t", [_col("t_id", _INT), _col("region")], ["t_id"])]
        edges = [_edge("rel_home", "g", ["home_id"], "t", ["t_id"]), _edge("rel_away", "g", ["away_id"], "t", ["t_id"])]
        refused = mg.plan_metric(_build(tables, edges, pack=_PACK, shares={"R01": 1.0}).model, _SUM)
        self.assertEqual(refused.reason, mg.REASON_AMBIGUOUS)
        ways = dict(refused.details)["first_links"]
        self.assertIn("g.home_id -> t.t_id", ways)
        self.assertIn("g.away_id -> t.t_id", ways)
        default = am.Confirmation(am.Q_LINK, "relationship:rel_away", am.REJECT)
        after = _build(tables, edges, pack=_PACK, shares={"R01": 1.0}, confirmations=[default])
        self.assertTrue(mg.plan_metric(after.model, _SUM).allowed)

    def test_an_unconfirmed_second_role_blocks_the_live_one_until_the_admin_decides(self) -> None:
        tables = [_table("g", [_col("g_id", _INT), _col("home_id", _INT), _col("away_id", _INT), _col("amount", _NUM)], ["g_id"]),
                  _table("t", [_col("t_id", _INT), _col("region")], ["t_id"])]
        edges = [_edge("rel_home", "g", ["home_id"], "t", ["t_id"]),
                 _edge("rel_away", "g", ["away_id"], "t", ["t_id"], trust="inferred", accepted=False, sources=["inference"],
                       unique_parent_key=True, orphan_rows=0)]
        open_question = mg.plan_metric(_build(tables, edges, pack=_PACK, shares={"R01": 1.0}).model, _SUM)
        self.assertEqual((open_question.allowed, open_question.reason), (False, mg.REASON_LINK))  # old: silently the home column
        no = am.Confirmation(am.Q_LINK, "relationship:rel_away", am.REJECT)
        self.assertTrue(mg.plan_metric(_build(tables, edges, pack=_PACK, shares={"R01": 1.0}, confirmations=[no]).model, _SUM).allowed)
        yes = am.Confirmation(am.Q_LINK, "relationship:rel_away", am.ACCEPT)
        both = mg.plan_metric(_build(tables, edges, pack=_PACK, shares={"R01": 1.0}, confirmations=[yes]).model, _SUM)
        self.assertEqual(both.reason, mg.REASON_AMBIGUOUS)

    def test_one_way_answers_and_a_listed_twice_link_is_one_way(self) -> None:
        self.assertTrue(mg.plan_metric(self._model(self._VIA), self._REQUEST).allowed)
        self.assertTrue(mg.plan_metric(self._model((self._DIRECT, self._DIRECT)), self._REQUEST).allowed)

    def test_a_search_cut_short_by_the_step_limit_never_answers(self) -> None:
        with mock.patch.object(mg, "get_engine_setting", return_value=1):
            self.assertFalse(mg.plan_metric(self._model(self._VIA), self._REQUEST).allowed)

    def test_the_admin_reject_of_one_link_lets_the_builder_model_answer(self) -> None:
        tables = [_table("f", [_col("f_id", _INT), _col("d_id", _INT), _col("m_id", _INT), _col("amount", _NUM)], ["f_id"]),
                  _table("m", [_col("m_id", _INT), _col("d_id", _INT)], ["m_id"]), _table("d", [_col("d_id", _INT), _col("region")], ["d_id"])]
        edges = [_edge("rel_fd", "f", ["d_id"], "d", ["d_id"]), _edge("rel_fm", "f", ["m_id"], "m", ["m_id"]),
                 _edge("rel_md", "m", ["d_id"], "d", ["d_id"])]
        request = dataclasses.replace(_SUM, filters=(mg.Filter("region", "West"),))
        build = _build(tables, edges, pack=_PACK, shares={"R01": 1.0})
        self.assertEqual(mg.plan_metric(build.model, request).reason, mg.REASON_AMBIGUOUS)
        choice = am.Confirmation(am.Q_LINK, "relationship:rel_fm", am.REJECT)
        after = _build(tables, edges, pack=_PACK, shares={"R01": 1.0}, confirmations=[choice])
        self.assertTrue(mg.plan_metric(after.model, request).allowed)
        self.assertNotEqual(build.fingerprint, after.fingerprint)
        self.assertEqual(after.fingerprint, _build(tables, edges, pack=_PACK, shares={"R01": 1.0}, confirmations=[choice]).fingerprint)


if __name__ == "__main__":
    unittest.main()
