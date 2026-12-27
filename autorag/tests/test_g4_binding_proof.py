"""WO-G4 M1b: the measured binding proof (rule 7c). SQLite built in the test, read through the production read-only connector.

First case: the kit pack's V12 (ivr_entered = ivr_self_served + ivr_to_agent + ivr_dropped (+ other terminal outcomes), within 1%).
The CC_POC reference database case runs only when the kit file is there; only its table structure and V12 are used (no answer key).
"""

from __future__ import annotations

import sqlite3
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any, Sequence
from unittest import mock

import yaml

from autorag.engine import answer_model as am
from autorag.engine import binding_proof as bp
from autorag.engine import discovery
from autorag.engine import knowledge_import as ki
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.testsupport import g3_netguard
from autorag.tests.test_g2_discovery import _SVC, _sqlite_scan

_KIT = Path(__file__).resolve().parents[2] / "AutoRAG_Opus_Handoff" / "auto_rag_v6_4_agent_kit" / "CX_Knowledge_Assistant_Build_Kit"
_WFM = _KIT / "domain" / "packs" / "contact_center_wfm" / "definitions.yaml"
_CC_POC = _KIT / "poc" / "database" / "cc_poc_reference.sqlite"
_V12 = "ivr_entered = ivr_self_served + ivr_to_agent + ivr_dropped (+ other terminal outcomes), within 1%"
_FIELDS = ("ivr_entered", "ivr_self_served", "ivr_to_agent", "ivr_dropped")
_CC_NAMES = {"ivr_entered": "calls_entered", "ivr_self_served": "self_served", "ivr_to_agent": "transferred_to_agent",
             "ivr_dropped": "dropped_in_ivr"}
_GUARD = None


def setUpModule() -> None:
    global _GUARD
    _GUARD = g3_netguard.sockets_blocked()
    _GUARD.__enter__()


def tearDownModule() -> None:
    _GUARD.__exit__(None, None, None)


def _pack(rule: str = _V12, *more: dict) -> dict:
    return {"standard_fields": {f: {"type": "count", "additivity": "additive"} for f in _FIELDS},
            "validation_rules": [{"id": "V12", "rule": rule}, *more]}


def _rows(n: int = 200) -> list[dict[str, Any]]:
    """Varying parts (zero allowed in drops) and their exact total; a side column that follows no rule."""
    out = []
    for i in range(1, n + 1):
        part = {"s": (i * 3) % 11 + 1, "t": (i * 5) % 13 + 1, "d": (i * 7) % 5}
        out.append({**part, "e": part["s"] + part["t"] + part["d"], "x": i % 4})
    return out


class _World:
    def __init__(self, case: unittest.TestCase, columns: Sequence[tuple[str, str]], rows: Sequence[dict[str, Any]]) -> None:
        """`columns`: (column name, key of the row value); every column is INTEGER."""
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        case.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "w.sqlite"
        conn = sqlite3.connect(path)
        conn.execute(f"CREATE TABLE facts ({', '.join(f'{name} INTEGER' for name, _ in columns)})")
        conn.executemany(f"INSERT INTO facts VALUES ({', '.join('?' * len(columns))})", [[r[k] for _, k in columns] for r in rows])
        conn.commit()
        conn.close()
        cols = [discovery.ColumnInfo(name=name, type_name="INTEGER", nullable=True, ordinal=i, checked=True)
                for i, (name, _) in enumerate(columns)]
        self.snapshot = discovery.Snapshot(dialect="sqlite", tables=[discovery.TableInfo(schema_name="main", name="facts", columns=cols)])
        self.connector = ReadOnlySqlConnector.for_sqlite(path, allowed_tables=("facts",), config_service=_SVC)
        case.addCleanup(self.connector.close)
        case.assertTrue(self.connector.test_connection().ok)

    def prove(self, pack: dict) -> bp.ProofResult:
        return bp.prove_bindings(self.connector, self.snapshot, am.classes_from_column_info(self.snapshot), pack, config_service=_SVC)


def _bound(result: bp.ProofResult) -> dict[str, str]:
    return {e.subject: dict(e.evidence)["column"] for e in result.bound}


_CC = [(_CC_NAMES[f], k) for f, k in zip(_FIELDS, "estd")] + [("ivr_errors", "x")]


class ParserTests(unittest.TestCase):
    def test_v12_reads_as_a_sum_without_its_bracket_and_with_its_tolerance(self) -> None:
        eq = bp.parse_rule("V12", _V12, _FIELDS, 8)
        self.assertEqual((eq.form, eq.total, eq.plus, eq.minus, eq.tolerance),
                         (bp.SUM, "ivr_entered", ("ivr_self_served", "ivr_to_agent", "ivr_dropped"), (), 0.01))

    def test_unreadable_text_and_inequalities_are_never_used(self) -> None:
        for text in ("ivr_entered = ivr_self_served + ivr_to_agent; see note", "ivr_entered = ivr_self_served + unknown_field",
                     "ivr_entered = ivr_to_agent", "ivr_entered = (ivr_self_served + ivr_to_agent", "sum of parts = total"):
            self.assertEqual(bp.parse_rule("R", text, _FIELDS, 8), "unreadable", text)
        self.assertEqual(bp.parse_rule("R", "ivr_to_agent <= ivr_entered", _FIELDS, 8), "inequality")
        self.assertEqual(bp.parse_rule("R", _V12, _FIELDS, 2), "unreadable")  # more parts than auto_build.max_rule_terms

    @unittest.skipUnless(_WFM.exists(), "kit pack contact_center_wfm/definitions.yaml not in this worktree")
    def test_which_rules_of_the_kit_pack_are_readable(self) -> None:
        pack = yaml.safe_load(_WFM.read_text(encoding="utf-8"))
        fields = set(pack["standard_fields"])
        out = {str(r["id"]): bp.parse_rule(str(r["id"]), str(r["rule"]), fields, 8) for r in pack["validation_rules"]}
        self.assertEqual(sorted(k for k, v in out.items() if isinstance(v, bp.Equation)), ["V01", "V04", "V08", "V09", "V11", "V12"])


class ProofTests(unittest.TestCase):
    def test_exact_names_are_bound_with_their_evidence(self) -> None:
        world = _World(self, [(f, k) for f, k in zip(_FIELDS, "estd")] + [("ivr_errors", "x")], _rows())
        result = world.prove(_pack())
        self.assertEqual(_bound(result), {f: f for f in _FIELDS})
        evidence = dict(result.bound[0].evidence)
        self.assertEqual((evidence["rule_id"], evidence["rows_checked"], evidence["share"]), ("V12", "200", "1.0000"))
        self.assertEqual(result.doubts, ())

    def test_other_names_are_bound_when_the_data_and_the_names_agree(self) -> None:
        self.assertEqual(_bound(_World(self, _CC, _rows()).prove(_pack())), _CC_NAMES)

    def test_swapped_total_and_part_names_bind_nothing(self) -> None:
        swapped = [("self_served", "e"), ("calls_entered", "s"), ("transferred_to_agent", "t"), ("dropped_in_ivr", "d")]
        result = _World(self, swapped, _rows()).prove(_pack())
        self.assertEqual((_bound(result), [d.reason for d in result.doubts]), ({}, [bp.R_NONE]))

    def test_summands_without_a_clear_name_each_are_one_question(self) -> None:
        unclear = [("calls_entered", "e"), ("ivr_out_a", "s"), ("ivr_out_b", "t"), ("dropped_in_ivr", "d")]
        result = _World(self, unclear, _rows()).prove(_pack())
        self.assertEqual((_bound(result), [d.reason for d in result.doubts]), ({}, [bp.R_NAMES]))
        self.assertEqual(result.doubts[0].subject, ",".join(_FIELDS))  # the interchangeable fields as ONE question

    def test_two_rival_assignments_are_a_doubt_with_both_shares(self) -> None:
        result = _World(self, [*_CC, ("calls_entered_copy", "e")], _rows()).prove(_pack())
        self.assertEqual((_bound(result), [d.reason for d in result.doubts]), ({}, [bp.R_RIVALS]))
        shares = [v for k, v in result.doubts[0].evidence if k != "rule_id"]
        self.assertEqual(shares.count("1.0000"), 2)

    def test_a_constant_zero_column_proves_nothing(self) -> None:
        rows = [{**r, "d": 0, "e": r["s"] + r["t"]} for r in _rows()]
        result = _World(self, _CC, rows).prove(_pack())
        self.assertEqual((_bound(result), [d.reason for d in result.doubts]), ({}, [bp.R_NONE]))

    def test_rows_with_null_are_checked_but_never_hold(self) -> None:
        few = [{**r, "s": None} if i == 0 else r for i, r in enumerate(_rows(400))]  # 1 of 400: share 0.9975 still holds
        self.assertEqual(_bound(_World(self, _CC, few).prove(_pack())), _CC_NAMES)
        many = [{**r, "s": None} if i % 33 == 0 else r for i, r in enumerate(_rows())]  # 7 of 200
        result = _World(self, _CC, many).prove(_pack())
        self.assertEqual((_bound(result), [d.reason for d in result.doubts]), ({}, [bp.R_NONE]))

    def test_a_rule_broken_in_two_percent_of_rows_is_a_doubt_with_its_share(self) -> None:
        rows = [{**r, "e": r["e"] + 5} if i % 50 == 0 else r for i, r in enumerate(_rows())]  # 4 of 200
        result = _World(self, _CC, rows).prove(_pack())
        self.assertEqual(_bound(result), {})
        self.assertIn("0.9800", [v for _, v in result.doubts[0].evidence])

    def test_unreadable_rule_text_is_reported_and_binds_nothing(self) -> None:
        result = _World(self, _CC, _rows()).prove(_pack("ivr_entered = ivr_self_served + ivr_to_agent; see note",
                                                        {"id": "V99", "rule": "ivr_to_agent <= ivr_entered"}))
        self.assertEqual((_bound(result), result.unreadable, result.inequalities, result.readable), ({}, ("V12",), ("V99",), ()))

    def test_a_readable_field_without_any_candidate_is_a_visible_doubt(self) -> None:
        columns = [("calls_entered", "e"), ("self_served", "s"), ("transferred_to_agent", "t")]
        result = _World(self, columns, _rows()).prove(_pack())
        self.assertEqual(_bound(result), {})
        self.assertEqual([(d.subject, d.reason) for d in result.doubts], [("ivr_dropped", bp.R_NO_CANDIDATE)])

    def test_all_zero_rows_do_not_dilute_the_share_of_nonzero_rows(self) -> None:
        rows = [{"e": 0, "s": 0, "t": 0, "d": 0, "x": 0} for _ in range(9000)]
        active = _rows(1000)
        rows += active[:500] + [{**row, "e": row["e"] + 5} for row in active[500:]]
        result = _World(self, _CC, rows).prove(_pack())
        self.assertEqual(_bound(result), {})
        shares = [value for _, value in result.doubts[0].evidence if value == "0.5000"]
        self.assertEqual(len(shares), 1)

    def test_minimum_rows_counts_active_rows_including_nonholding_rows(self) -> None:
        rows = [{"e": 0, "s": 0, "t": 0, "d": 0, "x": 0} for _ in range(9000)]
        active = _rows(1000)
        rows += active[:500] + [{**row, "e": row["e"] + 5} for row in active[500:]]
        world = _World(self, _CC, rows)
        settings = bp._Settings(candidates=6, max_assignments=1000, min_rows=750, share=0.5, max_terms=8, batch_size=16)  # noqa: SLF001
        with mock.patch.object(bp._Settings, "read", return_value=settings):  # noqa: SLF001
            result = world.prove(_pack())
        self.assertEqual(_bound(result), _CC_NAMES)

    def test_small_summand_within_tolerance_is_doubted_alone(self) -> None:
        rows = [{"s": 10 + i % 7, "t": 10 + i % 11, "d": 0.1 + i % 3 * 0.01, "e": 20 + i % 7 + i % 11 + 0.1 + i % 3 * 0.01 + 0.05, "x": i % 4} for i in range(200)]
        result = _World(self, _CC, rows).prove(_pack())
        self.assertEqual(_bound(result), {k: v for k, v in _CC_NAMES.items() if k != "ivr_dropped"})
        self.assertEqual([(d.subject, d.reason) for d in result.doubts], [("ivr_dropped", bp.R_NOT_NEEDED)])

    def test_exact_sum_proves_a_small_summand(self) -> None:
        rows = [{"s": 10 + i % 7, "t": 10 + i % 11, "d": 0.1 + i % 3 * 0.01, "e": 20 + i % 7 + i % 11 + 0.1 + i % 3 * 0.01, "x": i % 4} for i in range(200)]
        rule = "ivr_entered = ivr_self_served + ivr_to_agent + ivr_dropped"
        result = _World(self, _CC, rows).prove(_pack(rule))
        self.assertEqual(_bound(result), _CC_NAMES)

    def test_ratio_binding_keeps_numerator_and_denominator(self) -> None:
        fields = ("rate", "a", "b")
        rows = [{"r": r, "a": a, "b": b} for r, a, b in ((2, 4, 2), (3, 12, 4), (2, 12, 6)) for _ in range(80)]
        world = _World(self, [("rate", "r"), ("a", "a"), ("b", "b")], rows)
        pack = {"standard_fields": {field: {"type": "count"} for field in fields},
                "validation_rules": [{"id": "R1", "rule": "rate = a / b"}]}
        self.assertEqual(_bound(world.prove(pack)), {"rate": "rate", "a": "a", "b": "b"})

    def test_one_plus_sum_total_equals_a_minus_b(self) -> None:
        fields = ("total", "a", "b")
        rows = [{"t": i * 4, "a": i * 5, "b": i} for i in range(1, 201)]
        world = _World(self, [("total", "t"), ("a", "a"), ("b", "b")], rows)
        pack = {"standard_fields": {field: {"type": "count"} for field in fields},
                "validation_rules": [{"id": "S1", "rule": "total = a - b"}]}
        self.assertEqual(_bound(world.prove(pack)), {"total": "total", "a": "a", "b": "b"})

    def test_multiple_assignments_share_one_aggregate_query(self) -> None:
        world = _World(self, _CC, _rows())
        mappings = [dict(_CC_NAMES) | {"": "facts"} for _ in range(5)]
        settings = bp._Settings(candidates=6, max_assignments=1000, min_rows=20, share=0.995, max_terms=8, batch_size=8)
        with mock.patch.object(world.connector, "execute_query", wraps=world.connector.execute_query) as execute:
            results = bp._measure_batch(world.connector, bp.parse_rule("V12", _V12, _FIELDS, 8), "facts", mappings, settings)
        self.assertEqual(execute.call_count, 1)
        self.assertEqual(len(results), 5)
        self.assertTrue(all(result[2] for result in results))

    def test_different_rules_assigning_one_field_to_different_columns_create_a_doubt(self) -> None:
        world = _World(self, _CC, _rows())
        pack = _pack(_V12, {"id": "V13", "rule": "ivr_entered = ivr_self_served + ivr_to_agent + ivr_dropped"})
        proven_one = [am.AdminRecord(am.Q_BINDING, field, "proven", (("table", "facts"), ("column", column), ("rule_id", "V12")))
                      for field, column in _CC_NAMES.items()]
        proven_two = [am.AdminRecord(am.Q_BINDING, field, "proven", (("table", "facts"), ("column", "alternate_total" if field == "ivr_entered" else column), ("rule_id", "V13")))
                      for field, column in _CC_NAMES.items()]
        with mock.patch.object(bp, "_prove", side_effect=[(proven_one, []), (proven_two, [])]):
            result = world.prove(pack)
        self.assertNotIn("ivr_entered", _bound(result))
        self.assertIn(("ivr_entered", bp.R_RIVALS), [(d.subject, d.reason) for d in result.doubts])

    def test_the_cap_on_assignments_gives_one_doubt_never_a_partial_result(self) -> None:
        world = _World(self, _CC, _rows())
        tight = bp._Settings(candidates=6, max_assignments=1, min_rows=20, share=0.995, max_terms=8, batch_size=16)  # noqa: SLF001
        with mock.patch.object(bp._Settings, "read", return_value=tight):  # noqa: SLF001
            result = world.prove(_pack())
        self.assertEqual((_bound(result), [d.reason for d in result.doubts]), ({}, [bp.R_CAP]))

    def test_too_few_informative_rows_prove_nothing(self) -> None:
        result = _World(self, _CC, _rows(10)).prove(_pack())
        self.assertEqual(_bound(result), {})

    def test_the_builder_binds_proven_fields_and_queues_doubts_once(self) -> None:
        world = _World(self, _CC, _rows())
        proof = world.prove(_pack())
        build = am.build_answer_model([], world.snapshot, am.classes_from_column_info(world.snapshot), _pack(),
                                      config_service=_SVC, proof=proof)
        self.assertEqual({m.id: m.column for m in build.model.measures if not m.generated}, _CC_NAMES)
        self.assertEqual({e.subject for e in build.bound}, set(_FIELDS))
        doubtful = _World(self, [*_CC, ("calls_entered_copy", "e")], _rows())
        build = am.build_answer_model([], doubtful.snapshot, am.classes_from_column_info(doubtful.snapshot), _pack(),
                                      config_service=_SVC, proof=doubtful.prove(_pack()))
        self.assertEqual([m for m in build.model.measures if not m.generated], [])
        self.assertEqual([e.reason for e in build.admin_records if e.kind == am.Q_BINDING], [bp.R_RIVALS])
        self.assertEqual(bp.measured_result(proof, _pack()),
                         {"fields_provable": 4, "fields_bound": 4, "share_bound": 1.0, "doubts": 0})


@unittest.skipUnless(_CC_POC.exists() and _WFM.exists(), "kit file poc/database/cc_poc_reference.sqlite or the wfm pack is missing")
class CcPocTests(unittest.TestCase):
    def test_v12_on_fact_ivr_interval_binds_only_right_or_asks(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        ext = Path(tmp.name) / "ext.sqlite"
        sqlite3.connect(ext).close()
        world = types.SimpleNamespace(main_path=_CC_POC, ext_path=ext, ext_alias="ext")
        cfg = _SVC.load()
        snapshot = _sqlite_scan(world, cfg)  # production structure scan, read-only
        pack = yaml.safe_load(_WFM.read_text(encoding="utf-8"))
        hidden = ki.hidden_names(cfg, snapshot)
        connector = ReadOnlySqlConnector.for_sqlite(_CC_POC, allowed_tables=tuple(t.name for t in snapshot.tables), config_service=_SVC)
        self.addCleanup(connector.close)
        self.assertTrue(connector.test_connection().ok)
        result = bp.prove_bindings(connector, snapshot, am.classes_from_column_info(snapshot), pack, config_service=_SVC,
                                   hidden_names=hidden)
        for entry in result.bound:
            if entry.subject in _CC_NAMES:  # never a wrong column: right, or not bound at all
                self.assertEqual((dict(entry.evidence)["table"], dict(entry.evidence)["column"]),
                                 ("fact_ivr_interval", _CC_NAMES[entry.subject]))
        ivr_bound = {e.subject for e in result.bound} & set(_CC_NAMES)
        if ivr_bound != set(_CC_NAMES):  # not proven: then V12 must be asked, with its measured shares
            self.assertTrue(any("ivr_entered" in d.subject.split(",") for d in result.doubts))
        print("CC_POC measured:", bp.measured_result(result, pack), "IVR bound:", sorted(ivr_bound))


if __name__ == "__main__":
    unittest.main()
