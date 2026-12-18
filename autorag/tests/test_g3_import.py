"""WO-G3-KNOW S2 item 3: knowledge import (D8): snapshot, packs, item files; hidden ids (B8/M1); provenance; admin conflict (C5)."""

from __future__ import annotations

import datetime as dt
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

import yaml

from autorag.engine import discovery
from autorag.engine import formula_ast as fa
from autorag.engine import knowledge_import as ki
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_report as kp
from autorag.engine import knowledge_resolve as kr
from autorag.engine.config import ConfigService, get_message
from autorag.engine.join_evidence import JoinEdge, JoinEvidence
from autorag.testsupport import g3_fixture, g3_netguard
from autorag.tests import test_core_purity

_G3_DIR = Path(__file__).resolve().parent / "fixtures" / "g3"
_PACK = _G3_DIR / "neutral_pack"
_DATED = _PACK / "dated_definitions.yaml"
_SNAPSHOT = _G3_DIR / "fixture_snapshot.json"
_WFM = test_core_purity.PACKS_DIR / "contact_center_wfm"
_HIDDEN_NAMES = ("store_costs", "account_users", "cost_amount", "login_name", "valid_to")
_GUARD: object | None = None


def setUpModule() -> None:
    global _GUARD
    _GUARD = g3_netguard.sockets_blocked()
    _GUARD.__enter__()  # type: ignore[attr-defined]


def tearDownModule() -> None:
    _GUARD.__exit__(None, None, None)  # type: ignore[attr-defined]


def _dims() -> frozenset[str]:
    fm = yaml.safe_load((_G3_DIR / "field_map.yaml").read_text(encoding="utf-8"))
    return frozenset(fm["dimensions"])


def _snap() -> discovery.Snapshot:
    return discovery.read_snapshot(_SNAPSHOT.read_text(encoding="utf-8"))


def _run(**over: object) -> ki.ImportResult:
    svc = ConfigService()
    kw: dict[str, object] = dict(
        config=g3_fixture.g3_scan_config(svc), config_service=svc, snapshot=_snap(), snapshot_label="fixture_snapshot.json",
        pack_dirs=[_PACK], item_files=[_DATED], dimensions=_dims(),
    )
    kw.update(over)
    return ki.import_knowledge(**kw)  # type: ignore[arg-type]


def _edge(rel_id: str, a: str, b: str, trust: str, accepted: bool) -> JoinEdge:
    return JoinEdge(
        rel_id=rel_id, from_schema="main", from_table=a, from_cols=(f"{b}_id",), to_schema="main", to_table=b,
        to_cols=(f"{b}_id",), cardinality="many_to_one", trust_level=trust, accepted=accepted, status_text="x", sources=["declared_fk"],
    )


def _all_text(res: ki.ImportResult) -> str:
    return json.dumps([i.model_dump(mode="json") for i in res.items]) + " ".join(r.message for r in res.rejected)


class TestPackFirst(unittest.TestCase):
    def test_validate_pack_runs_before_any_item_is_built(self) -> None:
        with mock.patch.object(ki, "validate_pack", wraps=ki.validate_pack) as spy:
            res = _run(item_files=[], snapshot=None)
        spy.assert_called_once()
        self.assertEqual(Path(spy.call_args.args[0]).resolve(), _PACK.resolve())
        self.assertTrue(res.items)

    def test_invalid_pack_gives_no_items_and_a_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "pack"
            shutil.copytree(_PACK, bad)
            (bad / "definitions.yaml").write_text("pack: [unclosed", encoding="utf-8")
            res = _run(pack_dirs=[bad], item_files=[], snapshot=None)
        self.assertEqual(res.items, [])
        self.assertEqual([r.code for r in res.rejected], [ki.CODE_PACK_INVALID])
        self.assertTrue(res.rejected[0].message)


    def test_pack_check_error_text_never_reaches_the_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "pack"
            shutil.copytree(_PACK, bad)
            defs = yaml.safe_load((bad / "definitions.yaml").read_text(encoding="utf-8"))
            defs["kpis"][1]["formula"] = "SUM(store_costs)"
            defs["kpis"][1].pop("formula_variants", None)
            (bad / "definitions.yaml").write_text(yaml.safe_dump(defs), encoding="utf-8")
            check = ki.validate_pack(bad)
            self.assertFalse(check.valid)
            self.assertTrue(any("store_costs" in str(e) for e in check.errors))
            res = _run(pack_dirs=[bad], item_files=[], snapshot=None)
        self.assertEqual([r.code for r in res.rejected], [ki.CODE_PACK_INVALID])
        self.assertNotIn("store_costs", res.rejected[0].message)
        self.assertEqual(res.rejected[0].message, get_message("MSG-KNW-15", pack=res.rejected[0].item_id))


class TestNeutralPackItems(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.res = _run(item_files=[], snapshot=None)
        cls.by = {i.subject: i for i in cls.res.items if i.kind == "metric"}

    def test_every_kpi_and_standard_field_becomes_an_item(self) -> None:
        defs = yaml.safe_load((_PACK / "definitions.yaml").read_text(encoding="utf-8"))
        subjects = {i.subject for i in self.res.items}
        self.assertTrue(set(defs["standard_fields"]) <= subjects)
        self.assertTrue({k["id"] for k in defs["kpis"]} <= subjects)
        self.assertEqual(self.res.rejected, [])

    def test_imported_meaning_and_canonical_formula_reach_report_without_hidden_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pack = Path(tmp) / "pack"
            shutil.copytree(_PACK, pack)
            defs_path = pack / "definitions.yaml"
            defs = yaml.safe_load(defs_path.read_text(encoding="utf-8"))
            defs["standard_fields"]["sales_amount"]["meaning"] = "Revenue excluding store_costs adjustments"
            defs["kpis"][0]["formula"] = "SUM(sales_amount)"
            defs["kpis"][0].pop("formula_variants", None)
            defs_path.write_text(yaml.safe_dump(defs), encoding="utf-8")
            first = _run(pack_dirs=[pack], item_files=[], snapshot=_snap())
            defs["kpis"][0]["formula"] = "SUM(returns_amount)"
            defs_path.write_text(yaml.safe_dump(defs), encoding="utf-8")
            second = _run(pack_dirs=[pack], item_files=[], snapshot=_snap())
            page1 = kp.render_report(first.items, hidden_names=first.hidden_names, as_of=dt.date(2026, 8, 1))
            page2 = kp.render_report(second.items, hidden_names=second.hidden_names, as_of=dt.date(2026, 8, 1))
        self.assertNotIn("store_costs", page1.lower())
        self.assertNotEqual(page1, page2)
        self.assertIn("SUM(sales_amount)", page1)
        self.assertIn("SUM(returns_amount)", page2)

    def test_pack_items_are_system_installed_pack_with_no_trust_value_and_traceable(self) -> None:
        item = self.by["SALES_SUM"]
        self.assertEqual((item.authority, item.owner, item.trust_level), ("installed_pack", "system", None))
        self.assertTrue(item.traceable and item.eligible)
        self.assertEqual(item.additivity, "additive")
        self.assertEqual(item.source.kind, "pack")
        self.assertEqual(item.source.pack_id, "neutral_g3")

    def test_pack_items_have_no_start_limit_and_no_invented_date(self) -> None:
        self.assertIsNone(self.by["SALES_SUM"].effective_from)
        self.assertIsNone(self.by["SALES_SUM"].effective_to)
        self.assertTrue(all(i.effective_from is None for i in self.res.items))
        self.assertTrue(self.by["SALES_SUM"].covers_date(dt.date(1850, 1, 1)))
        self.assertFalse(hasattr(ki, "default_effective_from"))
        cfg = yaml.safe_load((Path(ki.__file__).resolve().parent.parent / "config" / "g1_config.yaml").read_text(encoding="utf-8"))
        self.assertNotIn("knowledge_import", cfg)

    def test_provenance_has_pack_file_hashes_and_the_formula_hash(self) -> None:
        item = self.by["SALES_SUM"]
        prov = item.provenance
        names = {i.name: i.sha256 for i in prov.inputs}
        self.assertEqual(names["definitions.yaml"], km.sha256_hex((_PACK / "definitions.yaml").read_bytes()))
        self.assertEqual(names["manifest.yaml"], km.sha256_hex((_PACK / "manifest.yaml").read_bytes()))
        check = fa.check_formula("SUM(sales_amount)", measures=frozenset({"sales_amount"}), dimensions=frozenset(), config=g3_fixture.g3_scan_config())
        self.assertEqual(prov.formula_hash, check.formula_hash)
        self.assertEqual((prov.dialect, prov.sqlglot_version), (check.dialect, check.sqlglot_version))

    def test_row_ratio_average_is_its_own_non_additive_flagged_metric(self) -> None:
        item = self.by["AVG_ROW_FULFIL"]
        self.assertEqual(item.additivity, "non_additive")
        self.assertTrue(item.content["row_ratio_average"])
        self.assertFalse(self.by["FULFIL_RATE"].content.get("row_ratio_average", False))

    def test_active_variant_formula_is_the_one_stored(self) -> None:
        item = self.by["FULFIL_RATE"]
        self.assertEqual(item.content["variant"], "SUM_OVER_SUM")

    def test_derived_measure_subject_is_the_name(self) -> None:
        self.assertEqual(self.by["NET_SALES"].subject, "NET_SALES")

    def test_one_changed_byte_in_a_pack_file_changes_the_item_hash_only_in_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "pack"
            shutil.copytree(_PACK, copy)
            with (copy / "definitions.yaml").open("a", encoding="utf-8", newline="") as fh:
                fh.write("#")
            other = _run(pack_dirs=[copy], item_files=[], snapshot=None)
        mine = {i.subject: i for i in other.items if i.kind == "metric"}["SALES_SUM"]
        base = self.by["SALES_SUM"]
        self.assertEqual(mine.content_sha256, base.content_sha256)
        self.assertNotEqual(mine.provenance.item_sha256, base.provenance.item_sha256)

    def test_unknown_identifier_in_a_formula_is_rejected_not_stored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "pack"
            shutil.copytree(_PACK, copy)
            defs = yaml.safe_load((copy / "definitions.yaml").read_text(encoding="utf-8"))
            defs["kpis"][1]["formula"] = "SUM(sales_amount) + SUM(nope_nope)"
            (copy / "definitions.yaml").write_text(yaml.safe_dump(defs), encoding="utf-8")
            res = _run(pack_dirs=[copy], item_files=[], snapshot=None)
        self.assertEqual(len(res.rejected), 1)
        only = res.rejected[0]
        self.assertIn(only.code, {ki.CODE_PACK_INVALID, ki.CODE_FORMULA_REJECTED})
        if only.code == ki.CODE_FORMULA_REJECTED:
            self.assertIn("nope_nope", only.message)
        self.assertEqual(res.items, [])

    def test_unknown_identifier_in_an_item_file_formula_names_the_identifier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "items.yaml"
            base = yaml.safe_load(_DATED.read_text(encoding="utf-8"))["items"][0]
            path.write_text(yaml.safe_dump({"items": [dict(base, item_id="u1", formula="SUM(nope_nope)")]}), encoding="utf-8")
            res = _run(snapshot=None, pack_dirs=[], item_files=[path])
        self.assertEqual([(r.item_id, r.code) for r in res.rejected], [("u1", ki.CODE_FORMULA_REJECTED)])
        self.assertIn("nope_nope", res.rejected[0].message)
        self.assertEqual(res.items, [])


class TestWfmPackSameCodePath(unittest.TestCase):
    def test_wfm_pack_imports_through_the_same_function_and_rejections_have_codes(self) -> None:
        res = _run(pack_dirs=[_WFM], item_files=[], snapshot=None, dimensions=frozenset())
        self.assertTrue(res.items)
        expected = {
            "OCCUPANCY_INTERVAL", "WORKLOAD_HOURS", "ATTRITION", "OCCUPANCY_PLANNED", "UNDERSTAFFING_HOURS", "OVERSTAFFING_HOURS",
            "ATTRITION_VOLUNTARY", "ATTRITION_INVOLUNTARY",
        }
        self.assertEqual({r.item_id for r in res.rejected}, {f"contact_center_wfm:{k}" for k in expected})
        self.assertEqual(len(res.rejected), 8)
        for r in res.rejected:
            self.assertEqual(r.code, ki.CODE_FORMULA_REJECTED)
            self.assertIn(get_message("MSG-KNW-21", kpi_id=r.item_id, ident=r.message.split("'")[1]), r.message)
            self.assertNotIn(fa.REASON_PARAMETER_REFERENCE, r.message)
        for i in res.items:
            self.assertEqual(i.source.pack_id, "contact_center_wfm") if i.source and i.source.kind == "pack" else None


class TestSnapshotItems(unittest.TestCase):
    def test_grain_candidates_come_from_primary_and_unique_keys(self) -> None:
        res = _run(pack_dirs=[], item_files=[])
        snap = _snap()
        grains = {(i.subject, tuple(i.content["keys"])) for i in res.items if i.kind == "grain_candidate"}
        want = set()
        for t in snap.tables:
            if t.primary_key:
                want.add((f"{t.schema_name}.{t.name}", tuple(t.primary_key)))
            for uk in t.unique_keys:
                want.add((f"{t.schema_name}.{t.name}", tuple(uk)))
        self.assertTrue(want)
        self.assertEqual(grains, want)
        one = next(i for i in res.items if i.kind == "grain_candidate")
        self.assertEqual((one.authority, one.owner), ("data_evidence", "system"))
        self.assertEqual(one.trust_level, "inferred")

    def test_snapshot_provenance_carries_the_snapshot_hash_and_its_hash_source(self) -> None:
        res = _run(pack_dirs=[], item_files=[])
        snap = _snap()
        inp = next(i for i in res.items if i.kind == "grain_candidate").provenance.inputs[0]
        self.assertEqual((inp.name, inp.sha256), ("fixture_snapshot.json", snap.content_sha256))
        self.assertEqual(inp.hash_source, snap.hash_source)

    def test_computed_hash_source_is_carried_through(self) -> None:
        doc = json.loads(_SNAPSHOT.read_text(encoding="utf-8"))
        doc.pop("content_sha256")
        doc.pop("hash_source", None)
        snap = discovery.read_snapshot(doc)
        self.assertEqual(snap.hash_source, "computed")
        res = _run(snapshot=snap, pack_dirs=[], item_files=[])
        inp = next(i for i in res.items if i.kind == "grain_candidate").provenance.inputs[0]
        self.assertEqual(inp.hash_source, "computed")

    def test_dates_are_never_read_from_snapshot_columns(self) -> None:
        base = _run(pack_dirs=[], item_files=[])
        doc = json.loads(_SNAPSHOT.read_text(encoding="utf-8"))
        for t in doc["tables"]:
            for c in t["columns"]:
                c["min_value"] = "2031-01-01"
                c["max_value"] = "2032-02-02"
        doc.pop("content_sha256")
        other = _run(snapshot=discovery.read_snapshot(doc), pack_dirs=[], item_files=[])
        self.assertEqual([(i.effective_from, i.effective_to) for i in base.items], [(i.effective_from, i.effective_to) for i in other.items])
        self.assertTrue(all(i.effective_from is None for i in base.items))

    def test_join_edges_become_relationship_items_keeping_trust_and_acceptance(self) -> None:
        ev = JoinEvidence(
            edges=[
                _edge("r1", "orders", "stores", "verified-proof", True),
                _edge("r2", "accounts", "stores", "inferred", False),
                _edge("r3", "order_lines", "products", "rejected", False),
                _edge("r4", "daily_sales", "stores", "ambiguous", False),
                _edge("r5", "orders", "accounts", "corroboration_needed", True),
            ]
        )
        res = _run(pack_dirs=[], item_files=[], relationships=ev)
        rel = {i.content["rel_id"]: i for i in res.items if i.kind == "relationship"}
        self.assertEqual(set(rel), {"r1", "r2", "r3", "r4", "r5"})
        self.assertEqual((rel["r1"].trust_level, rel["r1"].usable, rel["r1"].eligible), ("verified", True, True))
        self.assertEqual((rel["r2"].trust_level, rel["r2"].usable, rel["r2"].unusable_reason), ("inferred", False, get_message("MSG-KNW-17")))
        self.assertEqual(rel["r3"].unusable_reason, get_message("MSG-KNW-18"))
        self.assertTrue(all(i.effective_from is None for i in rel.values()))
        self.assertFalse(rel["r2"].eligible)
        self.assertEqual((rel["r3"].trust_level, rel["r3"].usable, rel["r3"].eligible), ("not_usable", False, False))
        self.assertEqual((rel["r4"].trust_level, rel["r4"].usable), ("conflicting", False))
        self.assertEqual((rel["r5"].trust_level, rel["r5"].usable), ("low", True))
        self.assertEqual(rel["r1"].content["cardinality"], "many_to_one")


class TestRelationshipProvenance(unittest.TestCase):
    def test_relationship_inputs_include_the_snapshot_content_hash(self) -> None:
        ev = JoinEvidence(edges=[_edge("r1", "orders", "stores", "verified-proof", True)])
        snap = _snap()
        res = _run(pack_dirs=[], item_files=[], relationships=ev)
        item = next(i for i in res.items if i.kind == "relationship")
        inputs = {i.name: i for i in item.provenance.inputs}
        self.assertEqual(inputs["fixture_snapshot.json"].sha256, snap.content_sha256)
        self.assertEqual(inputs["fixture_snapshot.json"].hash_source, snap.hash_source)
        doc = json.loads(_SNAPSHOT.read_text(encoding="utf-8"))
        doc["tables"][0]["row_count"] = 123456789
        doc.pop("content_sha256")
        other = _run(snapshot=discovery.read_snapshot(doc), pack_dirs=[], item_files=[], relationships=ev)
        other_item = next(i for i in other.items if i.kind == "relationship")
        self.assertNotEqual(other_item.provenance.item_sha256, item.provenance.item_sha256)
        self.assertEqual(other_item.content_sha256, item.content_sha256)


class TestItemFile(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.res = _run(snapshot=None, item_sections=("items", "rebuild_items"))
        cls.by = {i.item_id: i for i in cls.res.items}
        cls.rej = {r.item_id: r for r in cls.res.rejected}

    def test_bad_ranges_are_rejected_with_a_message_and_not_stored(self) -> None:
        for iid in ("i013a", "i013b"):
            self.assertNotIn(iid, self.by)
            self.assertEqual(self.rej[iid].code, ki.CODE_BAD_RANGE)
            self.assertIn(get_message("MSG-KNW-08", subject="conf_013"), self.rej[iid].message)

    def test_untraceable_items_are_stored_with_traceable_false(self) -> None:
        for iid in ("i009a", "i010a"):
            item = self.by[iid]
            self.assertFalse(item.traceable)
            self.assertIsNone(item.source)
            self.assertIsNone(item.provenance)
            self.assertFalse(item.eligible)

    def test_declared_authority_owner_and_trust_follow_the_d10_map(self) -> None:
        self.assertEqual((self.by["i002a"].authority, self.by["i002a"].owner), ("verified_admin", "system"))
        self.assertEqual((self.by["iadm_a"].authority, self.by["iadm_a"].owner), ("verified_admin", "admin"))
        self.assertIsNone(self.by["i011a"].trust_level)
        self.assertIsNone(self.by["i010b"].trust_level)

    def test_a_trust_value_stated_in_the_file_is_kept_and_a_missing_start_is_no_start_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "items.yaml"
            base = yaml.safe_load(_DATED.read_text(encoding="utf-8"))["items"][0]
            rows = [dict(base, item_id="t1", trust_level="low"), {k: v for k, v in dict(base, item_id="t2").items() if k != "effective_from"}]
            path.write_text(yaml.safe_dump({"items": rows}), encoding="utf-8")
            res = _run(snapshot=None, item_files=[path])
        by = {i.item_id: i for i in res.items}
        self.assertEqual(res.rejected, [])
        self.assertEqual(by["t1"].trust_level, "low")
        self.assertIsNone(by["t2"].effective_from)
        self.assertTrue(by["t2"].covers_date(dt.date(1900, 1, 1)))

    def test_dates_scope_and_source_of_an_item_come_from_the_file(self) -> None:
        item = self.by["i014b"]
        self.assertEqual(item.scope, {"region": "north"})
        self.assertEqual((item.effective_from, item.effective_to), (dt.date(2026, 1, 1), dt.date(2026, 3, 1)))
        self.assertEqual(item.source.locator, "fixture:dated_definitions.yaml#i014b")

    def test_item_file_provenance_has_the_file_hash_and_the_formula_hash(self) -> None:
        prov = self.by["i001a"].provenance
        self.assertEqual({i.name: i.sha256 for i in prov.inputs}["dated_definitions.yaml"], km.sha256_hex(_DATED.read_bytes()))
        self.assertTrue(prov.formula_hash)

    def test_derived_measure_item_uses_its_name_as_subject(self) -> None:
        self.assertEqual(self.by["iprov_a"].subject, "NET_SALES")

    def test_every_other_item_of_the_file_is_imported(self) -> None:
        dated = yaml.safe_load(_DATED.read_text(encoding="utf-8"))
        ids = {i["item_id"] for i in dated["items"] + dated["rebuild_items"]} - {"i013a", "i013b"}
        self.assertEqual(ids, {k for k, v in self.by.items() if not (v.source and v.source.kind == "pack" and v.source.pack_id == "neutral_g3" and k.startswith("neutral_g3:"))})

    def test_a_formula_the_checker_refuses_is_rejected_with_its_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "items.yaml"
            doc = {"items": [dict(yaml.safe_load(_DATED.read_text(encoding="utf-8"))["items"][0], item_id="bad1", formula="SUM(AVG(sales_amount))")]}
            path.write_text(yaml.safe_dump(doc), encoding="utf-8")
            res = _run(snapshot=None, item_files=[path])
        self.assertEqual([(r.item_id, r.code) for r in res.rejected], [("bad1", ki.CODE_FORMULA_REJECTED)])
        self.assertNotIn(fa.REASON_NESTED_AGGREGATE, res.rejected[0].message)
        self.assertEqual(res.rejected[0].message, get_message(fa.REFUSAL_MESSAGES[fa.REASON_NESTED_AGGREGATE], kpi_id="bad1", ident=""))
        self.assertNotIn("bad1", {i.item_id for i in res.items})


class TestHiddenIds(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.res = _run()
        cls.by = {i.item_id: i for i in cls.res.items}

    def test_hidden_ids_follow_file_order_not_alphabetical_order(self) -> None:
        self.assertEqual(self.by["ihid_a"].source.hidden_refs, ["hidden-1"])
        self.assertEqual(self.by["ihid_b"].source.hidden_refs, ["hidden-2"])

    def test_hidden_items_are_stored_unusable_without_a_formula(self) -> None:
        for iid in ("ihid_a", "ihid_b"):
            item = self.by[iid]
            self.assertFalse(item.usable)
            self.assertEqual(item.unusable_reason, get_message("MSG-KNW-16"))
            self.assertNotIn("formula_hash", item.content)
            self.assertFalse(item.eligible)

    def test_no_hidden_name_appears_anywhere_in_items_provenance_or_messages(self) -> None:
        text = _all_text(self.res)
        for name in _HIDDEN_NAMES:
            self.assertNotIn(name, text)
        for r in self.res.rejected:
            for name in _HIDDEN_NAMES:
                self.assertNotIn(name, r.message)

    def test_a_hidden_column_counts_as_its_table_one_id_per_hidden_table(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "items.yaml"
            base = yaml.safe_load(_DATED.read_text(encoding="utf-8"))["items"][0]
            rows = [
                dict(base, item_id="m_a", formula="SUM(x)", hidden_ref="store_costs"),
                dict(base, item_id="m_b", formula="SUM(valid_to)"),
                dict(base, item_id="m_c", formula="SUM(y)", hidden_ref="store_costs"),
                dict(base, item_id="m_d", formula="MAX(valid_to)"),
            ]
            path.write_text(yaml.safe_dump({"items": rows}), encoding="utf-8")
            res = _run(item_files=[path], pack_dirs=[_PACK])
        got = {i.item_id: i.source.hidden_refs for i in res.items if i.item_id.startswith("m_")}
        self.assertEqual(got, {"m_a": ["hidden-1"], "m_b": ["hidden-2"], "m_c": ["hidden-1"], "m_d": ["hidden-2"]})
        text = _all_text(res)
        self.assertNotIn("valid_to", text)
        self.assertNotIn("store_costs", text)

    def test_snapshot_and_relationship_references_are_numbered_before_pack_and_file_references(self) -> None:
        ev = JoinEvidence(edges=[_edge("rh", "store_segments", "stores", "verified-proof", True)])
        ev.edges[0] = ev.edges[0].model_copy(update={"from_cols": ("valid_to",)})
        res = _run(relationships=ev)
        by = {i.item_id: i for i in res.items}
        self.assertEqual(by["relationship:hidden-1:1"].source.hidden_refs, ["hidden-1"])
        self.assertEqual(by["ihid_a"].source.hidden_refs, ["hidden-2"])
        self.assertEqual(by["ihid_b"].source.hidden_refs, ["hidden-3"])
        self.assertEqual(res.hidden_count, 3)
        self.assertEqual(self.res.hidden_count, 2)

    def test_two_tables_sharing_a_sensitive_column_name_are_both_hidden(self) -> None:
        cfg = NS(auto_build=NS(excluded_tables=[]), auth=NS(users_table=None))
        col = lambda n: NS(name=n, sensitive=True)  # noqa: E731
        snap = NS(tables=[NS(name="t_a", columns=[col("k")]), NS(name="t_b", columns=[col("k")])])
        hidden = ki._Hidden(cfg, snap, "hidden-")
        self.assertTrue(hidden.is_hidden_column("t_a", "k"))
        self.assertTrue(hidden.is_hidden_column("t_b", "k"))
        self.assertFalse(hidden.is_hidden_column("t_c", "k"))
        self.assertEqual(hidden.refs_in(["SUM(k)"]), ["hidden-1", "hidden-2"])

    def test_import_hidden_table_classification_uses_unicode_casefold(self) -> None:
        cfg = NS(auto_build=NS(excluded_tables=["\u0130D"]), auth=NS(users_table=None))
        hidden = ki._Hidden(cfg, None, "hidden-")
        self.assertTrue(hidden.is_hidden_table("i\u0307d"))
        self.assertIn("i\u0307d", hidden.names)

    def test_a_relationship_on_a_sensitive_column_is_hidden_and_never_copies_the_name(self) -> None:
        edge = _edge("rs", "store_segments", "stores", "verified-proof", True).model_copy(update={"from_cols": ("valid_to",), "to_cols": ("store_id",)})
        res = _run(pack_dirs=[], item_files=[], relationships=JoinEvidence(edges=[edge]))
        item = next(i for i in res.items if i.kind == "relationship")
        self.assertFalse(item.usable)
        self.assertFalse(item.eligible)
        self.assertEqual(item.unusable_reason, get_message("MSG-KNW-16"))
        self.assertEqual(item.source.hidden_refs, ["hidden-1"])
        self.assertNotIn("valid_to", item.model_dump_json())
        self.assertNotIn("valid_to", _all_text(res))

    def test_a_hidden_relationship_has_no_rel_id_in_id_locator_content_or_provenance(self) -> None:
        edge = _edge("rs", "store_segments", "stores", "verified-proof", True).model_copy(
            update={"rel_id": "rel_abc123", "from_cols": ("valid_to",), "to_cols": ("store_id",)}
        )
        other = _edge("ro", "orders", "stores", "verified-proof", True).model_copy(update={"rel_id": "rel_def456"})
        res = _run(pack_dirs=[], item_files=[], relationships=JoinEvidence(edges=[edge, other]))
        item = next(i for i in res.items if i.kind == "relationship" and not i.usable)
        self.assertEqual(item.item_id, "relationship:hidden-1:1")
        self.assertEqual(item.source.locator, "hidden-1:1")
        self.assertNotIn("rel_abc123", item.model_dump_json())
        self.assertNotIn("rel_abc123", _all_text(res))
        self.assertNotIn("rel_id", item.content)
        visible = next(i for i in res.items if i.kind == "relationship" and i.usable)
        self.assertEqual(visible.content["rel_id"], "rel_def456")

    def test_two_hidden_relationships_on_one_hidden_column_get_distinct_ids(self) -> None:
        mk = lambda rid: _edge(rid, "store_segments", "stores", "verified-proof", True).model_copy(  # noqa: E731
            update={"rel_id": rid, "from_cols": ("valid_to",), "to_cols": ("store_id",)}
        )
        res = _run(pack_dirs=[], item_files=[], relationships=JoinEvidence(edges=[mk("rel_x1"), mk("rel_x2")]))
        ids = [i.item_id for i in res.items if i.kind == "relationship"]
        self.assertEqual(ids, ["relationship:hidden-1:1", "relationship:hidden-1:2"])

    def test_two_builds_are_byte_equal_even_from_copied_input_files(self) -> None:
        a = _run(item_sections=("items", "rebuild_items"))
        b = _run(item_sections=("items", "rebuild_items"))
        dump = lambda res: json.dumps([i.model_dump(mode="json") for i in res.items], sort_keys=True)  # noqa: E731
        self.assertEqual(dump(a), dump(b))
        self.assertEqual(a.hidden_count, b.hidden_count)
        with tempfile.TemporaryDirectory() as tmp:
            pack = Path(tmp) / "neutral_pack"
            shutil.copytree(_PACK, pack)
            c = _run(item_sections=("items", "rebuild_items"), pack_dirs=[pack], item_files=[pack / "dated_definitions.yaml"])
        self.assertEqual(dump(a), dump(c))


class TestAdminConflict(unittest.TestCase):
    @staticmethod
    def _item(item_id: str, authority: str, owner: str, start: str, end: str | None, formula_hash: str) -> km.KnowledgeItem:
        return km.build_item(
            item_id=item_id, kind="metric", subject="s", scope={}, effective_from=dt.date.fromisoformat(start),
            effective_to=dt.date.fromisoformat(end) if end else None, grain=km.Grain(), additivity=None, authority=authority,
            owner=owner, trust_level="verified", source=km.ItemSource(kind="fixture", locator=f"fixture:{item_id}"),
            inputs=[("f", b"1", None)], content={"formula_hash": formula_hash},
        )

    def test_system_item_overlapping_a_different_admin_item_is_marked(self) -> None:
        adm = self._item("a", "verified_admin", "admin", "2026-01-01", None, "h1")
        sysi = self._item("s", "installed_pack", "system", "2026-03-01", "2026-12-31", "h2")
        out = {i.item_id: i for i in ki.mark_admin_conflicts([adm, sysi])}
        self.assertTrue(out["s"].admin_conflict)
        self.assertFalse(out["a"].admin_conflict)
        self.assertFalse(out["s"].eligible)

    def test_same_content_or_disjoint_dates_or_other_scope_are_not_marked(self) -> None:
        adm = self._item("a", "verified_admin", "admin", "2026-01-01", "2026-03-01", "h1")
        same = self._item("s1", "installed_pack", "system", "2026-01-01", None, "h1")
        disjoint = self._item("s2", "installed_pack", "system", "2026-03-01", None, "h2")
        scoped = self._item("s3", "installed_pack", "system", "2026-01-01", None, "h2").model_copy(update={"scope": {"region": "north"}})
        out = {i.item_id: i for i in ki.mark_admin_conflicts([adm, same, disjoint, scoped])}
        self.assertEqual({k: v.admin_conflict for k, v in out.items()}, {"a": False, "s1": False, "s2": False, "s3": False})

    def test_fixture_only_the_adm_001_system_item_is_marked_and_the_admin_item_is_not(self) -> None:
        res = _run(snapshot=None, item_sections=("items", "rebuild_items"))
        by = {i.item_id: i for i in res.items}
        self.assertEqual({k for k, v in by.items() if v.admin_conflict}, {"iadm_sys"})
        self.assertFalse(by["iadm_a"].admin_conflict)

    def test_the_marking_does_not_depend_on_the_section_name(self) -> None:
        with_section = {i.item_id for i in _run(snapshot=None, item_sections=("items", "rebuild_items")).items if i.admin_conflict}
        with tempfile.TemporaryDirectory() as tmp:
            doc = yaml.safe_load(_DATED.read_text(encoding="utf-8"))
            path = Path(tmp) / "all_in_items.yaml"
            path.write_text(yaml.safe_dump({"items": doc["items"] + doc["rebuild_items"]}), encoding="utf-8")
            merged = {i.item_id for i in _run(snapshot=None, item_files=[path]).items if i.admin_conflict}
        self.assertEqual(with_section, {"iadm_sys"})
        self.assertEqual(merged, {"iadm_sys"})

    def test_without_the_rebuild_section_the_clash_item_is_not_imported_and_nothing_is_marked(self) -> None:
        res = _run(snapshot=None)
        self.assertNotIn("iadm_sys", {i.item_id for i in res.items})
        self.assertFalse(any(i.admin_conflict for i in res.items))

    def test_auth_001_pair_goes_through_authority_ranking_not_step_0(self) -> None:
        res = _run(snapshot=None)
        by = {i.item_id: i for i in res.items}
        self.assertEqual((by["i002a"].owner, by["i002a"].authority), ("system", "verified_admin"))
        self.assertEqual((by["i002b"].owner, by["i002b"].authority), ("system", "installed_pack"))
        self.assertFalse(by["i002a"].admin_conflict or by["i002b"].admin_conflict)

    def test_an_untraceable_admin_item_and_a_different_scope_do_not_mark_anything(self) -> None:
        by = {i.item_id: i for i in _run(snapshot=None).items}
        self.assertEqual((by["i009a"].owner, by["i009a"].traceable, by["i009b"].owner), ("system", False, "system"))
        self.assertFalse(by["i009a"].admin_conflict or by["i009b"].admin_conflict)
        self.assertFalse(by["i004b"].admin_conflict)

    def _pack_clash(self, formula: str, **over: object) -> bool:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "adm.yaml"
            base = yaml.safe_load(_DATED.read_text(encoding="utf-8"))["items"][0]
            row = dict(base, item_id="adm_pack", subject="SALES_SUM", owner="admin", authority="verified_admin", effective_from="2026-01-01", effective_to=None, formula=formula)
            row.update(over)
            path.write_text(yaml.safe_dump({"items": [row]}), encoding="utf-8")
            res = _run(snapshot=None, item_files=[path])
        return {i.item_id: i for i in res.items}["neutral_g3:SALES_SUM"].admin_conflict

    def test_same_formula_with_different_definition_fields_is_a_clash(self) -> None:
        self.assertTrue(self._pack_clash("SUM(sales_amount)"))
        self.assertTrue(self._pack_clash("SUM( sales_amount )"))
        self.assertTrue(self._pack_clash("sum(sales_amount)"))

    def test_equal_formula_items_with_equal_definition_fields_are_not_a_clash(self) -> None:
        common = dict(
            kind="metric", subject="s", scope={}, effective_from=dt.date(2026, 1, 1), effective_to=None,
            grain=km.Grain(keys=["store"]), additivity="additive", trust_level="verified",
            source=km.ItemSource(kind="fixture", locator="x"), inputs=[],
            content={"formula_hash": "f", "unit": "currency", "direction": "higher_better", "variant": "v1", "layout": "line"},
        )
        admin = km.build_item(item_id="a", authority="verified_admin", owner="admin", **common)
        system = km.build_item(item_id="s", authority="installed_pack", owner="system", **common)
        self.assertFalse({i.item_id: i.admin_conflict for i in ki.mark_admin_conflicts([admin, system])}["s"])

    def test_each_changed_definition_field_is_a_clash(self) -> None:
        base_content = {"formula_hash": "f", "unit": "currency", "direction": "higher_better", "variant": "v1", "layout": "line"}
        base = dict(
            kind="metric", subject="s", scope={}, effective_from=dt.date(2026, 1, 1), effective_to=None,
            grain=km.Grain(keys=["store"]), additivity="additive", trust_level="verified",
            source=km.ItemSource(kind="fixture", locator="x"), inputs=[], content=base_content,
        )
        for key, value in (("unit", "count"), ("direction", "lower_better"), ("variant", "v2"), ("layout", "bar")):
            with self.subTest(field=key):
                admin = km.build_item(item_id="a", authority="verified_admin", owner="admin", **base)
                system = km.build_item(item_id="s", authority="installed_pack", owner="system", **base)
                changed = dict(base_content, **{key: value})
                admin = admin.model_copy(update={"content": changed})
                self.assertTrue({i.item_id: i.admin_conflict for i in ki.mark_admin_conflicts([admin, system])}["s"])
        admin = km.build_item(item_id="a", authority="verified_admin", owner="admin", **base)
        system = km.build_item(item_id="s", authority="installed_pack", owner="system", **base)
        self.assertTrue({i.item_id: i.admin_conflict for i in ki.mark_admin_conflicts([admin.model_copy(update={"grain": km.Grain(keys=["month"])}), system])}["s"])
        self.assertTrue({i.item_id: i.admin_conflict for i in ki.mark_admin_conflicts([admin.model_copy(update={"additivity": "non_additive"}), system])}["s"])
        self.assertTrue({i.item_id: i.admin_conflict for i in ki.mark_admin_conflicts([admin.model_copy(update={"kind": "measure"}), system])}["s"])

    def test_a_different_formula_is_a_clash(self) -> None:
        self.assertTrue(self._pack_clash("SUM(returns_amount)"))

    def test_direction_mismatch_is_a_clash(self) -> None:
        pack = next(i for i in _run(snapshot=None).items if i.item_id == "neutral_g3:SALES_SUM")
        admin = pack.model_copy(update={
            "item_id": "admin-direction", "owner": "admin", "authority": "verified_admin",
            "content": {**pack.content, "direction": "lower_better"},
        })
        marked = {i.item_id: i for i in ki.mark_admin_conflicts([pack, admin])}
        self.assertTrue(marked[pack.item_id].admin_conflict)
        self.assertFalse(marked[admin.item_id].admin_conflict)

    def test_p1_definition_mismatch_flags_pack_and_blocks_it_after_admin_expiry(self) -> None:
        start = dt.date(2026, 1, 1)
        admin = km.build_item(
            item_id="adm", kind="metric", subject="s", scope={}, effective_from=start,
            effective_to=dt.date(2026, 7, 1), grain=km.Grain(), additivity=None,
            authority="verified_admin", owner="admin", trust_level="verified",
            source=km.ItemSource(kind="fixture", locator="admin"), inputs=[],
            content={"formula_hash": "f", "direction": "lower_better"},
        )
        system = km.build_item(
            item_id="sys", kind="metric", subject="s", scope={}, effective_from=start,
            effective_to=None, grain=km.Grain(), additivity=None, authority="installed_pack",
            owner="system", trust_level="verified", source=km.ItemSource(kind="fixture", locator="pack"),
            inputs=[], content={"formula_hash": "f", "direction": "higher_better"},
        )
        marked = ki.mark_admin_conflicts([admin, system])
        self.assertEqual({i.item_id: i.admin_conflict for i in marked}, {"adm": False, "sys": True})
        out = kr.resolve("s", {}, dt.date(2026, 8, 1), NS(read_items=lambda: marked), kr.ResolveSettings(km.AUTHORITY_NAMES))
        self.assertNotIn("sys", out.winner_ids)
        self.assertNotEqual((out.status, out.winner_ids), (kr.STATUS_RESOLVED, ("sys",)))

    def test_a_pack_item_clashing_with_an_admin_item_is_marked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "adm.yaml"
            base = yaml.safe_load(_DATED.read_text(encoding="utf-8"))["items"][0]
            path.write_text(yaml.safe_dump({"items": [dict(base, item_id="adm_pack", subject="SALES_SUM", owner="admin", authority="verified_admin", effective_from="2026-01-01", effective_to=None, formula="SUM(returns_amount)")]}), encoding="utf-8")
            res = _run(snapshot=None, item_files=[path])
        by = {i.item_id: i for i in res.items}
        self.assertTrue(by["neutral_g3:SALES_SUM"].admin_conflict)
        self.assertFalse(by["adm_pack"].admin_conflict)


class TestMeasureAgainstAdminFormula(unittest.TestCase):
    """S4 carried item: a plain pack measure and an admin formula are compared like with like (C5 step 0)."""

    def _flagged(self, formula: str) -> bool:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "adm.yaml"
            base = yaml.safe_load(_DATED.read_text(encoding="utf-8"))["items"][0]
            row = dict(base, item_id="adm_meas", subject="sales_amount", owner="admin", authority="verified_admin", effective_from="2026-01-01", effective_to=None, formula=formula)
            path.write_text(yaml.safe_dump({"items": [row]}), encoding="utf-8")
            res = _run(snapshot=None, item_files=[path])
        by = {i.item_id: i for i in res.items}
        self.assertFalse(by["adm_meas"].admin_conflict)
        return by["neutral_g3:sales_amount"].admin_conflict

    def test_an_admin_formula_that_is_just_the_measure_still_checks_other_fields(self) -> None:
        self.assertTrue(self._flagged("sales_amount"))
        self.assertTrue(self._flagged("( sales_amount )"))

    def test_a_measure_and_its_formula_representation_match_when_other_fields_match(self) -> None:
        common = dict(subject="s", scope={}, effective_from=dt.date(2026, 1, 1), effective_to=None, grain=km.Grain())
        measure = km.KnowledgeItem(
            item_id="sys", kind="measure", authority="installed_pack", owner="system", additivity="additive",
            content={"unit": "count"}, traceable=False, **common,
        )
        checked = fa.check_formula("s", measures=frozenset({"s"}), dimensions=frozenset())
        self.assertTrue(checked.ok, checked.message)
        generated = ki._formula_content(checked)
        self.assertIn("formula_text", generated)
        formula = km.KnowledgeItem(
            item_id="adm", kind="metric", authority="verified_admin", owner="admin", additivity="additive",
            content={**generated, "unit": "count"}, traceable=False, **common,
        )
        self.assertFalse({i.item_id: i.admin_conflict for i in ki.mark_admin_conflicts([measure, formula])}["sys"])

    def test_null_pack_metadata_and_missing_admin_metadata_match_through_real_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pack = Path(tmp) / "null_meta_pack"
            shutil.copytree(_PACK, pack)
            manifest = yaml.safe_load((pack / "manifest.yaml").read_text(encoding="utf-8"))
            manifest["id"] = "null_meta_pack"
            (pack / "manifest.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
            definitions = yaml.safe_load((pack / "definitions.yaml").read_text(encoding="utf-8"))
            definitions["pack"]["id"] = "null_meta_pack"
            definitions["standard_fields"]["sales_amount"].update(unit=None, grain=None, meaning=None)
            (pack / "definitions.yaml").write_text(yaml.safe_dump(definitions), encoding="utf-8")
            row = dict(yaml.safe_load(_DATED.read_text(encoding="utf-8"))["items"][0],
                       item_id="admin_restated_sales_amount", subject="sales_amount", owner="admin",
                       authority="verified_admin", formula="sales_amount")
            admin_path = Path(tmp) / "admin.yaml"
            admin_path.write_text(yaml.safe_dump({"items": [row]}), encoding="utf-8")
            imported = _run(snapshot=None, pack_dirs=[pack], item_files=[admin_path])
        system = next(i for i in imported.items if i.item_id == "null_meta_pack:sales_amount")
        admin = next(i for i in imported.items if i.item_id == "admin_restated_sales_amount")
        self.assertFalse(system.admin_conflict)
        self.assertFalse(admin.admin_conflict)

    def test_the_display_text_is_not_part_of_what_a_definition_says(self) -> None:
        checked = fa.check_formula("SUM(sales_amount)", measures=frozenset({"sales_amount"}), dimensions=frozenset())
        content = ki._formula_content(checked)
        common = dict(subject="s", kind="metric", authority="verified_admin", owner="admin", additivity="additive", traceable=False)
        one = km.KnowledgeItem(item_id="a", content=content, **common)
        other = km.KnowledgeItem(item_id="b", content={**content, "formula_text": "a different way of showing it"}, **common)
        self.assertEqual(km.definition_sha256(one), km.definition_sha256(other))
        changed = km.KnowledgeItem(item_id="c", content={**content, "formula_hash": "f" * 64}, **common)
        self.assertNotEqual(km.definition_sha256(one), km.definition_sha256(changed))

    def test_an_admin_formula_over_other_columns_conflicts_with_a_plain_measure(self) -> None:
        self.assertTrue(self._flagged("SUM(sales_amount - returns_amount)"))

    def test_an_admin_formula_that_names_a_different_measure_is_a_clash(self) -> None:
        self.assertTrue(self._flagged("returns_amount"))

    def _flags(self, system_additivity: str | None, admin_additivity: str | None) -> dict[str, bool]:
        common = dict(subject="s", source=km.ItemSource(kind="fixture", locator="x"), provenance=km.Provenance(item_sha256="a" * 64))
        system = km.KnowledgeItem(item_id="system", kind="measure", authority="installed_pack", owner="system", additivity=system_additivity, content={"unit": "count"}, **common)  # type: ignore[arg-type]
        admin = km.KnowledgeItem(
            item_id="admin", kind="metric", authority="verified_admin", owner="admin", additivity=admin_additivity,  # type: ignore[arg-type]
            content={"formula_hash": "f", "measure_ref": "s", "unit": "count"}, **common,
        )
        return {i.item_id: i.admin_conflict for i in ki.mark_admin_conflicts([system, admin])}

    def test_a_measure_and_a_formula_that_state_different_additivity_are_a_clash(self) -> None:
        self.assertEqual(self._flags("additive", "non_additive"), {"system": True, "admin": False})

    def test_a_measure_and_a_formula_with_the_same_or_unstated_additivity_are_not_a_clash(self) -> None:
        self.assertEqual(self._flags("additive", "additive"), {"system": False, "admin": False})
        self.assertEqual(self._flags(None, "non_additive"), {"system": True, "admin": False})


def _packs_with_meanings(tmp: str, meanings: dict[str, str]) -> list[Path]:
    packs = []
    for pack_id, meaning in meanings.items():
        pack = Path(tmp) / pack_id
        shutil.copytree(_PACK, pack)
        manifest = yaml.safe_load((pack / "manifest.yaml").read_text(encoding="utf-8"))
        manifest["id"] = pack_id
        (pack / "manifest.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
        defs = yaml.safe_load((pack / "definitions.yaml").read_text(encoding="utf-8"))
        defs["pack"]["id"] = pack_id
        defs["standard_fields"]["sales_amount"]["meaning"] = meaning
        (pack / "definitions.yaml").write_text(yaml.safe_dump(defs), encoding="utf-8")
        packs.append(pack)
    return packs


class TestHiddenNamesAreStoredButNeverShown(unittest.TestCase):
    """Round 4e (OWN-21): the store and the definition hash see the real text; one display-time redaction hides every hidden name."""

    DAY = dt.date(2026, 6, 15)

    def test_two_meanings_that_differ_only_by_a_hidden_name_are_a_conflict_not_the_same_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            packs = _packs_with_meanings(tmp, {"red_a": "Value from store_costs", "red_b": "Value from account_users"})
            res = _run(pack_dirs=packs, item_files=[])
        self.assertEqual(res.rejected, [])
        items = [i for i in res.items if i.subject == "sales_amount"]
        self.assertEqual(len(items), 2)
        self.assertNotEqual(km.definition_sha256(items[0]), km.definition_sha256(items[1]))
        out = kr.resolve("sales_amount", {}, self.DAY, NS(read_items=lambda: items), kr.ResolveSettings(km.AUTHORITY_NAMES))
        self.assertEqual((out.status, out.reason, out.message_id, out.same_content), ("refused", "conflict", "MSG-KNW-05", False))
        self.assertEqual(sorted(i.content["meaning"] for i in items), ["Value from account_users", "Value from store_costs"])

    def test_the_import_result_carries_the_same_hidden_names_as_the_registry_helper(self) -> None:
        res = _run()
        self.assertEqual(res.hidden_names, ki.hidden_names(g3_fixture.g3_scan_config(ConfigService()), _snap()))
        self.assertTrue({"store_costs", "account_users", "valid_to"} <= res.hidden_names)
        self.assertTrue(all(name == name.lower() for name in res.hidden_names))

    def test_the_one_redaction_function_is_whole_identifier_case_insensitive_and_uses_the_strings_placeholder(self) -> None:
        shown = get_message("MSG-KRP-HIDDEN-FIELD")
        names = frozenset({"store_costs", "valid_to"})
        self.assertEqual(km.redact_hidden("Store_Costs and VALID_TO", names), f"{shown} and {shown}")
        self.assertEqual(km.redact_hidden("edits/store_costs/a", names), f"edits/{shown}/a")
        self.assertEqual(km.redact_hidden("store_costs_total valid_to2 xstore_costs", names), "store_costs_total valid_to2 xstore_costs")
        self.assertEqual(km.redact_hidden("nothing here", frozenset()), "nothing here")

    def _admin_file(self, tmp: str) -> Path:
        def row(ident: str, subject: str, formula: str, locator: str, **more: object) -> dict[str, object]:
            doc: dict[str, object] = dict(
                item_id=ident, subject=subject, scope={"valid_to": "account_users"}, effective_from="2025-01-01", effective_to=None,
                authority="verified_admin", owner="admin", traceable=True, formula=formula,
                source={"kind": "admin_edit", "edit_id": "store_costs", "locator": locator, "file": "valid_to"},
            )
            doc.update(more)
            return doc

        rows = [
            row("store_costs", "valid_to", "SUM(sales_amount)", "edits/store_costs/a"),
            row("account_users", "valid_to", "SUM(returns_amount)", "edits/account_users/b"),
            row("gone", "store_costs", "SUM(sales_amount)", "edits/store_costs/c", scope={}, effective_to="2025-06-01"),
            row("hidden_untraced", "account_users", "SUM(sales_amount)", "edits/account_users/d", scope={}, traceable=False),
            row("draft", "STORE_COSTS", "SUM(sales_amount)", "edits/valid_to/e", scope={}, authority="model_draft", owner="system"),
            row("Valid_To", "valid_to", "SUM(nope_nope)", "edits/f"),
            row("STORE_COSTS", "store_costs", "SUM(sales_amount)", "edits/g", effective_from="2026-05-01", effective_to="2026-04-01"),
        ]
        path = Path(tmp) / "admin.yaml"
        path.write_text(yaml.safe_dump({"items": rows}), encoding="utf-8")
        return path

    def test_no_hidden_name_reaches_any_owner_output_from_any_field(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            packs = _packs_with_meanings(tmp, {"red_a": "Value from store_costs, see Account_Users.valid_to"})
            res = _run(pack_dirs=packs, item_files=[self._admin_file(tmp)])
        names = res.hidden_names
        items = res.items
        raw = json.dumps([i.model_dump(mode="json") for i in items]).lower()
        for name in ("store_costs", "account_users", "valid_to"):
            self.assertIn(name, raw, f"the fixture must really put {name} into the stored items")
        shown: list[str] = [kp.render_report(items, as_of=self.DAY, hidden_names=names)]
        shown += [r.message + " " + r.item_id for r in res.rejected]
        self.assertEqual(len(res.rejected), 2)
        store = NS(read_items=lambda: items)
        settings = kr.ResolveSettings(km.AUTHORITY_NAMES)
        asks = {(i.subject, tuple(sorted(i.scope.items()))) for i in items} | {("Store_Costs", ())}
        ids = set()
        for subject, scope in sorted(asks):
            out = kr.resolve(subject, dict(scope), self.DAY, store, settings)
            ids.add(out.message_id)
            shown.append(kr.render_message(out, hidden_names=names))
        self.assertTrue({"MSG-KNW-01", "MSG-KNW-02", "MSG-KNW-03", "MSG-KNW-04", "MSG-KNW-05"} <= ids, ids)
        blob = "\n".join(shown).lower()
        self.assertIn(get_message("MSG-KRP-HIDDEN-FIELD").lower(), blob)
        for name in sorted(names):
            self.assertNotIn(name, blob, name)

    def test_the_owner_functions_have_no_default_for_the_hidden_names(self) -> None:
        out = kr.Resolution(status="unknown", subject="s", as_of=self.DAY, message_id="MSG-KNW-01")
        with self.assertRaises(TypeError):
            kr.render_message(out)  # type: ignore[call-arg]
        with self.assertRaises(TypeError):
            kp.render_report([])  # type: ignore[call-arg]
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(TypeError):
            kp.write_report([], Path(tmp))  # type: ignore[call-arg]


class TestGuardAndPurity(unittest.TestCase):
    def test_socket_guard_is_active(self) -> None:
        import socket

        with self.assertRaises(g3_netguard.NetworkBlockedError):
            socket.getaddrinfo("localhost", 80)


if __name__ == "__main__":
    unittest.main()
