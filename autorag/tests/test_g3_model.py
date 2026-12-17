"""WO-G3-KNOW S2 item 1: typed knowledge item model (SC 10.1, 10.2, 10.5), canonical JSON and provenance hashes."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import socket
import unittest
from pathlib import Path

from pydantic import ValidationError

from autorag.engine import knowledge_model as km
from autorag.engine.config import ConfigService, get_message
from autorag.testsupport import g3_netguard
from autorag.tests import test_core_purity, test_literal_scan

_ENGINE = Path(__file__).resolve().parent.parent / "engine"
_NEW_MODULES = ("knowledge_model.py", "formula_ast.py", "knowledge_import.py")
_GUARD: object | None = None


def setUpModule() -> None:
    global _GUARD
    _GUARD = g3_netguard.sockets_blocked()
    _GUARD.__enter__()  # type: ignore[attr-defined]


def tearDownModule() -> None:
    _GUARD.__exit__(None, None, None)  # type: ignore[attr-defined]


def _src(kind: str = "fixture") -> km.ItemSource:
    return km.ItemSource(kind=kind, locator=f"{kind}:x#1", file="x.yaml")


def _prov() -> km.Provenance:
    return km.Provenance(item_sha256="a" * 64, inputs=[km.InputHash(name="x.yaml", sha256="b" * 64)])


def _item(**over: object) -> km.KnowledgeItem:
    base: dict[str, object] = dict(
        item_id="i1",
        kind="metric",
        subject="s1",
        scope={"region": "north", "channel": "web"},
        effective_from=dt.date(2026, 1, 1),
        effective_to=dt.date(2026, 12, 31),
        grain=km.Grain(keys=["store"], time_grain="day"),
        additivity="additive",
        authority="installed_pack",
        owner="system",
        trust_level="verified",
        source=_src(),
        provenance=_prov(),
        version=1,
        traceable=True,
        content={"formula_hash": "c" * 64},
        content_sha256="d" * 64,
    )
    base.update(over)
    return km.KnowledgeItem(**base)  # type: ignore[arg-type]


class TestItemFields(unittest.TestCase):
    def test_item_has_every_field_of_sc_10_1(self) -> None:
        wanted = {
            "item_id", "kind", "subject", "scope", "effective_from", "effective_to", "grain", "additivity",
            "authority", "owner", "trust_level", "source", "provenance", "version", "traceable", "admin_conflict",
        }
        self.assertTrue(wanted <= set(km.KnowledgeItem.model_fields))

    def test_valid_item_is_eligible_and_keeps_scope_canonical(self) -> None:
        item = _item()
        self.assertTrue(item.eligible)
        self.assertEqual(km.canonical_json(item.scope), '{"channel":"web","region":"north"}')

    def test_traceable_false_is_stored_and_never_eligible(self) -> None:
        item = _item(traceable=False, source=None, provenance=None)
        self.assertFalse(item.traceable)
        self.assertFalse(item.eligible)

    def test_traceable_true_needs_source_and_provenance(self) -> None:
        with self.assertRaises(ValidationError):
            _item(traceable=True, source=None)
        with self.assertRaises(ValidationError):
            _item(traceable=True, provenance=None)

    def test_admin_conflict_item_is_never_eligible_and_defaults_false(self) -> None:
        self.assertFalse(_item().admin_conflict)
        self.assertFalse(_item(admin_conflict=True).eligible)

    def test_unusable_item_is_not_eligible(self) -> None:
        self.assertFalse(_item(usable=False, unusable_reason="not_accepted").eligible)
        self.assertFalse(_item(trust_level="not_usable").eligible)

    def test_owner_is_system_or_admin_only(self) -> None:
        self.assertEqual(_item(owner="admin", authority="verified_admin").owner, "admin")
        with self.assertRaises(ValidationError):
            _item(owner="robot")

    def test_additivity_forms(self) -> None:
        for good in ("additive", "non_additive", "semi_additive:avg", "semi_additive:first", "semi_additive:last"):
            self.assertEqual(_item(additivity=good).additivity, good)
        self.assertIsNone(_item(additivity=None).additivity)
        for bad in ("semi_additive", "semi_additive:max", "sum", ""):
            with self.assertRaises(ValidationError):
                _item(additivity=bad)

    def test_extra_fields_are_refused(self) -> None:
        with self.assertRaises(ValidationError):
            _item(surprise=1)


class TestInterval(unittest.TestCase):
    def test_open_end_and_later_end_are_accepted(self) -> None:
        self.assertIsNone(_item(effective_to=None).effective_to)
        self.assertEqual(_item(effective_to=dt.date(2026, 1, 2)).effective_to, dt.date(2026, 1, 2))

    def test_empty_interval_is_rejected_with_a_message(self) -> None:
        with self.assertRaises(ValidationError) as ctx:
            _item(effective_from=dt.date(2026, 1, 1), effective_to=dt.date(2026, 1, 1))
        self.assertIn(get_message("MSG-KNW-08", subject="s1"), str(ctx.exception))

    def test_end_before_start_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            _item(effective_from=dt.date(2026, 1, 1), effective_to=dt.date(2025, 12, 1))

    def test_interval_is_half_open(self) -> None:
        item = _item(effective_from=dt.date(2026, 1, 1), effective_to=dt.date(2026, 3, 1))
        self.assertTrue(item.covers_date(dt.date(2026, 1, 1)))
        self.assertTrue(item.covers_date(dt.date(2026, 2, 28)))
        self.assertFalse(item.covers_date(dt.date(2026, 3, 1)))
        self.assertFalse(item.covers_date(dt.date(2025, 12, 31)))

    def test_open_ended_interval_covers_every_later_date(self) -> None:
        item = _item(effective_from=dt.date(2026, 3, 1), effective_to=None)
        self.assertTrue(item.covers_date(dt.date(2999, 1, 1)))
        self.assertFalse(item.covers_date(dt.date(2026, 2, 28)))


class TestNoStartLimitAndPlainMessages(unittest.TestCase):
    def test_a_missing_start_means_no_start_limit(self) -> None:
        item = _item(effective_from=None, effective_to=dt.date(2026, 3, 1))
        self.assertIsNone(item.effective_from)
        self.assertTrue(item.covers_date(dt.date(1900, 1, 1)))
        self.assertTrue(item.covers_date(dt.date(2026, 2, 28)))
        self.assertFalse(item.covers_date(dt.date(2026, 3, 1)))
        self.assertTrue(_item(effective_from=None, effective_to=None).covers_date(dt.date(1600, 1, 1)))

    def test_a_missing_start_is_kept_by_build_item(self) -> None:
        item = km.build_item(
            item_id="n1", kind="metric", subject="s", scope={}, effective_from=None, effective_to=None, grain=km.Grain(),
            additivity=None, authority="installed_pack", owner="system", trust_level=None, source=_src(), inputs=[("x", b"1", None)],
            content={},
        )
        self.assertIsNone(item.effective_from)
        self.assertIsNone(item.trust_level)
        self.assertTrue(item.eligible)

    def test_range_message_comes_from_the_strings_file_and_has_no_raw_code(self) -> None:
        with self.assertRaises(ValidationError) as ctx:
            _item(effective_from=dt.date(2026, 1, 1), effective_to=dt.date(2026, 1, 1))
        text = str(ctx.exception)
        self.assertIn(get_message("MSG-KNW-08", subject="s1"), text)
        self.assertNotIn("not_later_than_effective_from", text)

    def test_other_model_messages_are_plain_language(self) -> None:
        with self.assertRaises(ValidationError) as ctx:
            _item(additivity="sideways")
        self.assertIn(get_message("MSG-KNW-13", subject="s1"), str(ctx.exception))
        self.assertNotIn("bad_additivity", str(ctx.exception))
        with self.assertRaises(ValidationError) as ctx:
            _item(provenance=None)
        self.assertIn(get_message("MSG-KNW-12", subject="s1"), str(ctx.exception))
        with self.assertRaises(ValueError) as vctx:
            km.normalize_direction("sideways", "kpi_x")
        self.assertIn(get_message("MSG-KNW-14", subject="kpi_x"), str(vctx.exception))
        self.assertNotIn("bad_direction", str(vctx.exception))


class TestAuthorityAndTrust(unittest.TestCase):
    def test_authority_names_are_the_five_of_sc_10_2_in_default_order(self) -> None:
        self.assertEqual(
            km.AUTHORITY_NAMES,
            ("verified_admin", "installed_pack", "authoritative_document", "data_evidence", "model_draft"),
        )
        default = ConfigService().load().get("knowledge.authority_order")
        self.assertEqual(tuple(default), km.AUTHORITY_NAMES)

    def test_unknown_authority_is_refused(self) -> None:
        with self.assertRaises(ValidationError):
            _item(authority="wizard")

    def test_trust_mapping_is_the_d10_one_way_map(self) -> None:
        self.assertEqual(km.map_trust("verified-proof"), "verified")
        self.assertEqual(km.map_trust("inferred"), "inferred")
        self.assertEqual(km.map_trust("corroboration_needed"), "low")
        self.assertEqual(km.map_trust("ambiguous"), "conflicting")
        self.assertEqual(km.map_trust("rejected"), "not_usable")

    def test_unknown_trust_label_is_not_usable(self) -> None:
        self.assertEqual(km.map_trust("whatever"), "not_usable")


class TestDirection(unittest.TestCase):
    def test_four_stored_values_and_neutral_means_none(self) -> None:
        for value in ("higher_better", "lower_better", "target_band", "none"):
            self.assertEqual(km.normalize_direction(value), value)
        self.assertEqual(km.normalize_direction("neutral"), "none")

    def test_other_values_are_refused(self) -> None:
        with self.assertRaises(ValueError):
            km.normalize_direction("sideways")


class TestCanonicalJsonAndHashes(unittest.TestCase):
    def test_canonical_json_is_sorted_compact_utf8(self) -> None:
        self.assertEqual(km.canonical_json({"b": 1, "a": "é", "c": [1, {"z": None, "y": True}]}),
                         '{"a":"é","b":1,"c":[1,{"y":true,"z":null}]}')

    def test_sha256_matches_the_standard_library_on_utf8_bytes(self) -> None:
        text = '{"a":"é"}'
        self.assertEqual(km.sha256_hex(text), hashlib.sha256(text.encode("utf-8")).hexdigest())
        self.assertEqual(km.sha256_hex(text.encode("utf-8")), km.sha256_hex(text))

    def test_item_hash_ignores_key_order_and_changes_with_any_field(self) -> None:
        one = km.item_sha256({"a": 1, "b": 2})
        self.assertEqual(one, km.item_sha256({"b": 2, "a": 1}))
        self.assertNotEqual(one, km.item_sha256({"a": 1, "b": 3}))

    def test_provenance_changes_when_one_input_byte_changes(self) -> None:
        content = {"subject": "s1"}
        a = km.build_provenance(content, [("pack.yaml", b"abc", None)])
        b = km.build_provenance(content, [("pack.yaml", b"abd", None)])
        self.assertNotEqual(a.item_sha256, b.item_sha256)
        self.assertEqual(a.inputs[0].sha256, hashlib.sha256(b"abc").hexdigest())

    def test_provenance_records_hash_source_and_formula_hash(self) -> None:
        prov = km.build_provenance(
            {"subject": "s1"},
            [("snap.json", "f" * 64, "computed")],
            formula_hash="e" * 64,
            dialect="tsql",
            sqlglot_version="1.2.3",
        )
        self.assertEqual(prov.inputs[0].hash_source, "computed")
        self.assertEqual(prov.inputs[0].sha256, "f" * 64)
        self.assertEqual((prov.formula_hash, prov.dialect, prov.sqlglot_version), ("e" * 64, "tsql", "1.2.3"))

    def test_build_item_computes_content_and_provenance_hashes(self) -> None:
        item = km.build_item(
            item_id="i1", kind="metric", subject="s1", scope={}, effective_from=dt.date(2026, 1, 1), effective_to=None,
            grain=km.Grain(), additivity="additive", authority="installed_pack", owner="system", trust_level="verified",
            source=_src(), inputs=[("x.yaml", b"abc", None)], content={"k": 1}, version=3,
        )
        self.assertTrue(item.traceable)
        self.assertEqual(item.version, 3)
        self.assertEqual(len(item.content_sha256), 64)
        self.assertEqual(len(item.provenance.item_sha256), 64)  # type: ignore[union-attr]

    def test_build_item_without_source_is_stored_untraceable(self) -> None:
        item = km.build_item(
            item_id="i1", kind="metric", subject="s1", scope={}, effective_from=dt.date(2026, 1, 1), effective_to=None,
            grain=km.Grain(), additivity=None, authority="data_evidence", owner="system", trust_level="inferred",
            source=None, inputs=[], content={"k": 1},
        )
        self.assertFalse(item.traceable)
        self.assertIsNone(item.provenance)

    def test_content_hash_ignores_source_dates_and_id(self) -> None:
        def make(item_id: str, locator: str, start: dt.date) -> km.KnowledgeItem:
            return km.build_item(
                item_id=item_id, kind="metric", subject="s1", scope={}, effective_from=start, effective_to=None,
                grain=km.Grain(), additivity="additive", authority="installed_pack", owner="system",
                trust_level="verified", source=km.ItemSource(kind="fixture", locator=locator),
                inputs=[("x", b"1", None)], content={"formula_hash": "h"},
            )
        a = make("a", "fixture:a", dt.date(2026, 1, 1))
        b = make("b", "fixture:b", dt.date(2026, 2, 1))
        self.assertEqual(a.content_sha256, b.content_sha256)
        self.assertNotEqual(a.provenance.item_sha256, b.provenance.item_sha256)  # type: ignore[union-attr]


class TestGuardsAndScans(unittest.TestCase):
    def test_socket_guard_blocks_connections_in_these_tests(self) -> None:
        with self.assertRaises(g3_netguard.NetworkBlockedError):
            socket.create_connection(("127.0.0.1", 9))

    def test_new_modules_pass_the_literal_scan_and_the_core_purity_scan(self) -> None:
        svc = ConfigService()
        self.assertTrue(svc)
        terms = set(test_core_purity.FIXED_WFM_TERMS)
        from autorag.engine.pack_validator import validate_pack

        wfm = validate_pack(test_core_purity.PACKS_DIR / "contact_center_wfm")
        forbidden = {t.lower() for t in terms | set(wfm.declared_terms)} - set(test_core_purity.LAYER_1_CORE_VOCAB)
        for name in _NEW_MODULES:
            path = _ENGINE / name
            self.assertTrue(path.is_file(), name)
            self.assertEqual(test_literal_scan.scan_python_file(path), [], name)
            self.assertEqual(test_core_purity.scan_python_file_for_purity(path, forbidden), [], name)

    def test_json_dump_of_an_item_round_trips(self) -> None:
        item = _item()
        again = km.KnowledgeItem.model_validate(json.loads(item.model_dump_json()))
        self.assertEqual(again, item)


if __name__ == "__main__":
    unittest.main()
