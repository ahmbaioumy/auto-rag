"""WO-G3-KNOW S4 re-plan R1/R2: one canonical definition renderer, shown in the report and in conflict messages, with a short
definition ID. Property: the unredacted text is equal exactly when `definition_sha256` is equal. Temp folders only; sockets blocked (P1)."""

from __future__ import annotations

import datetime as dt
import os
import random
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

import yaml

from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_report as kp
from autorag.engine import knowledge_resolve as kr
from autorag.engine.config import get_message
from autorag.testsupport import g3_netguard
from autorag.tests import test_g3_import as imp

SEED = 20261217
RANDOM_ITEMS = 600
_DAY = dt.date(2026, 6, 15)
_GUARD: object | None = None


def setUpModule() -> None:
    global _GUARD
    _GUARD = g3_netguard.sockets_blocked()
    _GUARD.__enter__()  # type: ignore[attr-defined]


def tearDownModule() -> None:
    _GUARD.__exit__(None, None, None)  # type: ignore[attr-defined]


def _item(item_id: str, subject: str = "s", **over: object) -> km.KnowledgeItem:
    base: dict[str, object] = dict(
        item_id=item_id, kind="measure", subject=subject, authority="installed_pack", owner="system", trust_level="verified",
        source=km.ItemSource(kind="pack", locator="packs/p.yaml"), provenance=km.Provenance(item_sha256="0" * 64),
    )
    base.update(over)
    return km.KnowledgeItem(**base)  # type: ignore[arg-type]


_KINDS = ("measure", "metric", "dimension")
_SUBJECTS = ("revenue", "sales_amount", "calls", "x; y", "(none)")
_GRAIN_KEYS = ("store", "day", "a, b", "")
_TIME_GRAINS = (None, "day", "month")
_ADDITIVITY = (None, "additive", "non_additive", "non_additive:ratio", "semi_additive:avg", "semi_additive:last")
_KEYS = ("where", "unit", "meaning", "direction", "variant", "layout", "formula", "other", "a: b", "line\nbreak", "(none)", "x")
_VALUES = (
    None, True, False, 0, 3, 2.5, "", "GBP", "a; b", "(none)", "true", "null", "5", '"q"', "x\ny", "a\\b", "Unit: AED", "(hello)",
    ["a"], ["a", "b"], {"a": 1}, {"a": [1, 2]}, "sales_amount > 0", "sales_amount > 100",
)
_HASHES = tuple(f"{n:02x}" * 32 for n in range(6))
_DISPLAY_TEXTS = ("SUM(x)", "SUM(y)", "a different way of showing it", "")


def _random_item(rng: random.Random, n: int) -> km.KnowledgeItem:
    content: dict[str, object] = {}
    for key in rng.sample(_KEYS, rng.randint(0, 4)):
        content[key] = rng.choice(_VALUES)
    if rng.random() < 0.5:
        content["formula_hash"] = rng.choice(_HASHES)
    if rng.random() < 0.5:
        content["formula_text"] = rng.choice(_DISPLAY_TEXTS)
    return _item(
        f"r{n}", subject=rng.choice(_SUBJECTS), kind=rng.choice(_KINDS), additivity=rng.choice(_ADDITIVITY),
        grain=km.Grain(keys=[rng.choice(_GRAIN_KEYS) for _ in range(rng.randint(0, 2))], time_grain=rng.choice(_TIME_GRAINS)),
        content=content, scope={"region": rng.choice(("north", "south"))} if rng.random() < 0.3 else {},
        owner=rng.choice(km.OWNERS), authority=rng.choice(km.AUTHORITY_NAMES),
    )


def _assert_text_equal_iff_hash_equal(test: unittest.TestCase, items: list[km.KnowledgeItem]) -> int:
    by_hash: dict[str, set[str]] = {}
    by_text: dict[str, set[str]] = {}
    for item in items:
        digest, text = km.definition_sha256(item), km.render_definition(item)
        by_hash.setdefault(digest, set()).add(text)
        by_text.setdefault(text, set()).add(digest)
    bad_hash = {h: t for h, t in by_hash.items() if len(t) > 1}
    bad_text = {t: h for t, h in by_text.items() if len(h) > 1}
    test.assertEqual(bad_hash, {}, "one definition hash must give one text")
    test.assertEqual(bad_text, {}, "two different definition hashes must never give the same text")
    test.assertEqual(len(by_hash), len(by_text))
    return len(by_hash)


def _import_with_filter(predicate: str) -> km.KnowledgeItem:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "admin.yaml"
        row = dict(
            item_id="filtered_sales", subject="filtered_sales", scope={}, effective_from="2026-01-01", effective_to=None,
            authority="verified_admin", owner="admin", traceable=True,
            source={"kind": "admin_edit", "edit_id": "sales", "locator": "edits/sales"},
            formula="SUM(sales_amount)", where=predicate,
        )
        path.write_text(yaml.safe_dump({"items": [row]}), encoding="utf-8")
        imported = imp._run(item_files=[path])
    assert not imported.rejected, imported.rejected
    return next(i for i in imported.items if i.item_id == "filtered_sales")


def _in_message(item: km.KnowledgeItem) -> str:
    return km.render_definition(item).replace("\n", kr._DEFINITION_JOIN)


def _render(items: list[km.KnowledgeItem], **kw: object) -> str:
    kw.setdefault("hidden_names", ())
    return kp.render_report(items, as_of=_DAY, **kw)  # type: ignore[arg-type]


class TestRenderDefinition(unittest.TestCase):
    def test_every_hashed_field_is_shown_and_the_text_does_not_depend_on_unhashed_fields(self) -> None:
        item = _item(
            "a", subject="revenue", kind="metric", additivity="non_additive:ratio",
            grain=km.Grain(keys=["store"], time_grain="month"), content={"unit": "AED", "where": "x > 1", "meaning": "Money in"},
        )
        text = km.render_definition(item)
        for shown in ("metric", "revenue", "store", "month", "non_additive:ratio", "AED", "x > 1", "Money in"):
            self.assertIn(shown, text)
        other = item.model_copy(update={"item_id": "b", "owner": "admin", "authority": "verified_admin", "scope": {"r": "n"}})
        self.assertEqual(km.render_definition(other), text)
        self.assertEqual(km.definition_sha256(other), km.definition_sha256(item))

    def test_a_new_content_key_appears_in_the_text_because_the_renderer_follows_the_field_list(self) -> None:
        base = _item("a", content={"unit": "AED"})
        for key in ("brand_new_setting", "where", "variant", "formula_hash"):
            with self.subTest(key=key):
                grown = _item("a", content={"unit": "AED", key: "marker-value-123"})
                self.assertIn("marker-value-123", km.render_definition(grown))
                self.assertNotEqual(km.render_definition(grown), km.render_definition(base))
                self.assertNotEqual(km.definition_sha256(grown), km.definition_sha256(base))

    def test_a_new_top_level_hashed_field_would_be_shown_because_the_renderer_loops_over_definition_fields(self) -> None:
        self.assertEqual(km.DEFINITION_FIELDS, ("kind", "subject", "grain", "additivity", "content"))
        item = _item("a", additivity="additive", grain=km.Grain(keys=["k9"], time_grain="t9"), owner="admin", authority="verified_admin")
        text = km.render_definition(item)
        for token in ("measure", "additive", "k9", "t9"):
            self.assertIn(token, text)
        self.assertNotIn("verified_admin", text)
        with mock.patch.object(km, "DEFINITION_FIELDS", km.DEFINITION_FIELDS + ("authority",)):
            self.assertIn("verified_admin", km.render_definition(item))
            self.assertNotEqual(km.definition_sha256(item), km.definition_sha256(item.model_copy(update={"authority": "installed_pack"})))
            self.assertNotEqual(
                km.render_definition(item), km.render_definition(item.model_copy(update={"authority": "installed_pack"}))
            )

    def test_every_label_has_its_words_and_no_two_labels_share_words(self) -> None:
        labels = [get_message(message_id) for message_id in km.DEFINITION_LABEL_IDS]
        self.assertEqual(len(labels), len(set(labels)))
        self.assertTrue(all(label.strip() for label in labels))

    def test_the_short_definition_id_is_the_first_eight_hex_of_the_hash(self) -> None:
        item = _item("a", content={"unit": "AED"})
        self.assertEqual(km.definition_id(item), km.definition_sha256(item)[:8])
        self.assertRegex(km.definition_id(item), r"^[0-9a-f]{8}$")


class TestTextEqualExactlyWhenHashEqual(unittest.TestCase):
    def test_seeded_random_items(self) -> None:
        rng = random.Random(SEED)
        items = [_random_item(rng, n) for n in range(RANDOM_ITEMS)]
        distinct = _assert_text_equal_iff_hash_equal(self, items)
        self.assertGreater(distinct, 200, f"seed {SEED} must give many distinct definitions")
        self.assertLess(distinct, RANDOM_ITEMS, f"seed {SEED} must also give equal definitions to prove equal => equal")

    def test_all_fixture_pack_items_and_all_real_import_items(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            packs = imp._packs_with_meanings(tmp, {"red_a": "Value from store_costs", "red_b": "Value from account_users"})
            variants = imp._run(pack_dirs=packs, item_files=[]).items
        fixture = imp._run().items
        wfm = imp._run(pack_dirs=[imp._WFM], item_files=[], snapshot=None, dimensions=frozenset()).items
        everything = list(fixture) + list(variants) + list(wfm)
        self.assertGreater(len(fixture), 5)
        self.assertGreater(len(wfm), 5)
        _assert_text_equal_iff_hash_equal(self, everything)

    def test_the_where_filter_pair_from_the_challenge(self) -> None:
        first, second = _import_with_filter("sales_amount > 0"), _import_with_filter("sales_amount > 100")
        self.assertNotEqual(km.definition_sha256(first), km.definition_sha256(second))
        self.assertNotEqual(km.render_definition(first), km.render_definition(second))
        self.assertIn("sales_amount > 0", km.render_definition(first))
        self.assertIn("sales_amount > 100", km.render_definition(second))
        _assert_text_equal_iff_hash_equal(self, [first, second, _import_with_filter("sales_amount > 0")])

    def test_a_missing_filter_and_an_empty_filter_are_different_texts_like_they_are_different_hashes(self) -> None:
        none_set, missing, empty = _item("a", content={"where": None}), _item("a"), _item("a", content={"where": ""})
        _assert_text_equal_iff_hash_equal(self, [none_set, missing, empty])


class TestReportShowsTheWholeDefinition(unittest.TestCase):
    def test_the_two_filters_give_two_different_reports_each_with_its_filter_and_id(self) -> None:
        first, second = _import_with_filter("sales_amount > 0"), _import_with_filter("sales_amount > 100")
        page1, page2 = _render([first]), _render([second])
        self.assertNotEqual(page1, page2)
        self.assertIn("sales_amount &gt; 0", page1)
        self.assertIn("sales_amount &gt; 100", page2)
        id_words = get_message("MSG-KRP-DEF-ID", definition_id=km.definition_id(first))
        self.assertIn(id_words, page1)
        self.assertIn(get_message("MSG-KRP-DEF-ID", definition_id=km.definition_id(second)), page2)
        self.assertNotEqual(km.definition_id(first), km.definition_id(second))

    def test_the_report_cell_is_the_canonical_text_redacted_then_escaped(self) -> None:
        evil = "<b>store_costs</b> & more"
        item = _item("e", subject="revenue", content={"meaning": evil, "unit": "AED"})
        page = _render([item], hidden_names={"store_costs"})
        hidden = get_message("MSG-KRP-HIDDEN-FIELD")
        self.assertNotIn("store_costs", page)
        self.assertNotIn("<b>", page)
        self.assertIn(f"&lt;b&gt;{hidden}&lt;/b&gt; &amp; more", page)
        for line in km.render_definition(item).split("\n"):
            expected = kp.html_text(km.redact_hidden(line, {"store_costs"}, hidden))
            self.assertIn(expected, page, line)

    def test_unit_and_definition_words_still_show(self) -> None:
        page = _render([_item("rev", subject="revenue", content={"unit": "AED", "formula": "revenue & <refunds>"})])
        self.assertIn("Unit: AED", page)
        self.assertIn("Definition: revenue &amp; &lt;refunds&gt;", page)


class TestHiddenNameDifferencesCollapseOnlyInTheWords(unittest.TestCase):
    def _two_items(self) -> tuple[list[km.KnowledgeItem], frozenset[str]]:
        with tempfile.TemporaryDirectory() as tmp:
            packs = imp._packs_with_meanings(tmp, {"red_a": "Value from store_costs", "red_b": "Value from account_users"})
            res = imp._run(pack_dirs=packs, item_files=[])
        items = sorted((i for i in res.items if i.subject == "sales_amount"), key=lambda i: i.content["meaning"])
        self.assertEqual(len(items), 2)
        return items, res.hidden_names

    def test_report_rows_show_the_same_words_but_two_different_ids(self) -> None:
        (a, b), hidden = self._two_items()
        id_a, id_b = km.definition_id(a), km.definition_id(b)
        self.assertNotEqual(id_a, id_b)
        page = _render([a, b], hidden_names=hidden)
        for name in ("store_costs", "account_users"):
            self.assertNotIn(name, page)
        self.assertIn(get_message("MSG-KRP-DEF-ID", definition_id=id_a), page)
        self.assertIn(get_message("MSG-KRP-DEF-ID", definition_id=id_b), page)
        words = {km.redact_hidden(km.render_definition(i), hidden) for i in (a, b)}
        self.assertEqual(len(words), 1, "the redacted words are the same; only the id tells them apart")

    def test_the_conflict_message_shows_both_ids_and_both_definitions_without_hidden_names(self) -> None:
        (a, b), hidden = self._two_items()
        out = kr.resolve("sales_amount", {}, _DAY, NS(read_items=lambda: [a, b]), kr.ResolveSettings(km.AUTHORITY_NAMES))
        self.assertEqual((out.status, out.message_id), ("refused", "MSG-KNW-05"))
        text = kr.render_message(out, hidden_names=hidden)
        for name in ("store_costs", "account_users"):
            self.assertNotIn(name.lower(), text.lower())
        self.assertIn(km.definition_id(a), text)
        self.assertIn(km.definition_id(b), text)
        self.assertIn(get_message("MSG-KRP-HIDDEN-FIELD"), text)
        self.assertEqual(len(set(re.findall(r"\b[0-9a-f]{8}\b", text))), 2)

    def test_the_conflict_message_tells_two_filters_apart(self) -> None:
        first, second = _import_with_filter("sales_amount > 0"), _import_with_filter("sales_amount > 100")
        second = second.model_copy(update={"item_id": "filtered_sales_2", "source": km.ItemSource(kind="admin_edit", locator="edits/other")})
        out = kr.resolve("filtered_sales", {}, _DAY, NS(read_items=lambda: [first, second]), kr.ResolveSettings(km.AUTHORITY_NAMES))
        self.assertEqual((out.status, out.message_id), ("refused", "MSG-KNW-05"))
        text = kr.render_message(out, hidden_names=())
        self.assertIn("sales_amount > 0", text)
        self.assertIn("sales_amount > 100", text)
        self.assertIn(km.definition_id(first), text)
        self.assertIn(km.definition_id(second), text)


class TestStringsForTheDefinitionWords(unittest.TestCase):
    def test_the_conflict_message_has_room_for_every_definition_with_its_sources_and_id(self) -> None:
        head = get_message("MSG-KNW-05", subject="s", definitions="LIST-OF-DEFINITIONS")
        self.assertIn("LIST-OF-DEFINITIONS", head)
        one = get_message("MSG-KNW-05-DEF", sources="SRC-A, SRC-B", definition="THE-DEFINITION", definition_id="11111111")
        for token in ("SRC-A, SRC-B", "THE-DEFINITION", "11111111"):
            self.assertIn(token, one)


class TestCanonicalTextIsAFunctionOfTheHashedFieldsOnly(unittest.TestCase):
    def test_same_formula_hash_with_different_or_missing_display_text_gives_the_same_canonical_text(self) -> None:
        shown = _item("a", content={"formula_hash": "a" * 64, "formula_text": "SUM(x)"})
        other = shown.model_copy(update={"item_id": "b", "content": {"formula_hash": "a" * 64, "formula_text": "SUM( x )"}})
        missing = shown.model_copy(update={"item_id": "c", "content": {"formula_hash": "a" * 64}})
        self.assertEqual(len({km.definition_sha256(i) for i in (shown, other, missing)}), 1)
        self.assertEqual(len({km.render_definition(i) for i in (shown, other, missing)}), 1)
        self.assertEqual(len({km.definition_id(i) for i in (shown, other, missing)}), 1)

    def test_no_derived_display_key_is_inside_the_canonical_text(self) -> None:
        for key in km.DERIVED_DISPLAY_CONTENT_KEYS:
            with self.subTest(key=key):
                item = _item("a", content={"unit": "AED", key: "marker-derived-987"})
                self.assertNotIn("marker-derived-987", km.render_definition(item))
                self.assertEqual(km.render_definition(item), km.render_definition(_item("a", content={"unit": "AED"})))

    def test_the_readable_formula_is_a_separate_labelled_line_and_absent_when_missing(self) -> None:
        with_text = _item("a", content={"formula_hash": "a" * 64, "formula_text": "SUM(x)"})
        without = _item("a", content={"formula_hash": "a" * 64})
        label = get_message("MSG-KRP-DEF-c-formula_text")
        self.assertEqual(km.render_reading_line(with_text), f"{label}: SUM(x)")
        self.assertEqual(km.render_reading_line(without), "")
        self.assertNotIn(label, km.render_definition(with_text))
        self.assertIn("for reading only", label)

    def test_the_report_shows_the_reading_line_after_the_canonical_block_and_before_the_id(self) -> None:
        item = _item("a", content={"unit": "AED", "formula_hash": "a" * 64, "formula_text": "SUM(<x>) & y"})
        page = _render([item])
        label = get_message("MSG-KRP-DEF-c-formula_text")
        reading = kp.html_text(f"{label}: SUM(<x>) & y")
        id_line = kp.html_text(get_message("MSG-KRP-DEF-ID", definition_id=km.definition_id(item)))
        last_canonical = kp.html_text(km.render_definition(item).split("\n")[-2])
        short_code = item.content["formula_hash"][:8]
        self.assertLess(page.index(last_canonical), page.index(reading))
        self.assertLess(page.index(reading), page.index(id_line))
        self.assertIn(get_message("MSG-KRP-FORMULA-CODE", code=short_code), page)
        self.assertNotIn("a" * 64, page)
        self.assertNotIn(label, _render([_item("a", content={"unit": "AED", "formula_hash": "a" * 64})]))

    def test_the_reading_line_is_redacted_before_it_is_escaped(self) -> None:
        item = _item("a", content={"formula_hash": "a" * 64, "formula_text": "SUM(store_costs)"})
        page = _render([item], hidden_names={"store_costs"})
        self.assertNotIn("store_costs", page)
        self.assertIn(get_message("MSG-KRP-HIDDEN-FIELD"), page)


class TestClashMessageKeepsDistinctDefinitionsDistinct(unittest.TestCase):
    @staticmethod
    def _clash(a: km.KnowledgeItem, b: km.KnowledgeItem) -> kr.Resolution:
        return kr.resolve("s", {}, _DAY, NS(read_items=lambda: [a, b]), kr.ResolveSettings(km.AUTHORITY_NAMES))

    def test_the_aed_gbp_pair_stays_distinguishable_in_the_message_text(self) -> None:
        unit_label = get_message("MSG-KRP-DEF-c-unit")
        a = _item("a", content={"meaning": f"Amount; {unit_label}: AED", "unit": "GBP"})
        b = _item("b", content={"meaning": "Amount", "unit": f"AED; {unit_label}: GBP"})
        self.assertNotEqual(km.render_definition(a), km.render_definition(b))
        self.assertNotEqual(_in_message(a), _in_message(b), "the transformed descriptions in the message must differ too")
        out = self._clash(a, b)
        self.assertEqual(out.message_id, "MSG-KNW-05")
        text = kr.render_message(out, hidden_names=())
        self.assertIn(_in_message(a), text)
        self.assertIn(_in_message(b), text)
        self.assertIn(km.definition_id(a), text)
        self.assertIn(km.definition_id(b), text)

    def test_final_redaction_never_removes_generated_definition_ids(self) -> None:
        a = _item("a", content={"meaning": "Value from store_costs"})
        b = _item("b", content={"meaning": "Value from account_users"})
        ids = {km.definition_id(a), km.definition_id(b)}
        hidden = _HIDDEN | ids | {"0", "1", "deadbeef"}
        out = self._clash(a, b)
        message = kr.render_message(out, hidden_names=hidden)
        for identifier in ids:
            self.assertIn(f"definition id {identifier}", message.lower())
        self.assertNotIn("\ue000", message)

    def test_generated_ids_follow_redaction_when_numeric_names_are_hidden(self) -> None:
        a = _item("a", content={"unit": "AED"})
        b = _item("b", content={"unit": "GBP"})
        message = kr.render_message(self._clash(a, b), hidden_names={"0", "1", "deadbeef"})
        self.assertIn(km.definition_id(a), message)
        self.assertIn(km.definition_id(b), message)
        self.assertNotIn("\ue000", message)

    def test_distinct_canonical_texts_always_give_distinct_clash_descriptions(self) -> None:
        rng = random.Random(SEED)
        fixed = {"subject": "s", "scope": {}, "authority": "installed_pack", "owner": "system", "effective_from": None, "effective_to": None}
        items = [_random_item(rng, n).model_copy(update=fixed) for n in range(400)]
        checked = 0
        for first, second in zip(items[0::2], items[1::2]):
            if km.definition_sha256(first) == km.definition_sha256(second):
                continue
            out = self._clash(first, second)
            self.assertEqual(out.message_id, "MSG-KNW-05")
            text = kr.render_message(out, hidden_names=())
            self.assertIn(_in_message(first), text)
            self.assertIn(_in_message(second), text)
            self.assertNotEqual(km.render_definition(first), km.render_definition(second))
            self.assertNotEqual(_in_message(first), _in_message(second), "the transformed descriptions in the message must differ too")
            checked += 1
        self.assertGreater(checked, 100, f"seed {SEED} must give many distinct clashing pairs")


class TestWordCacheFollowsTheFileContent(unittest.TestCase):
    def test_a_changed_strings_file_with_the_same_timestamp_takes_effect(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "strings.yaml"
            path.write_text("messages:\n  MSG-KRP-DEF-kind: old\n", encoding="utf-8")
            stamp = path.stat()
            service = NS(strings_path=path)
            with mock.patch.object(km, "_WORDS", {}), mock.patch.object(km._config, "_default_service", return_value=service):
                first = km._word("MSG-KRP-DEF-kind")
                path.write_text("messages:\n  MSG-KRP-DEF-kind: new\n", encoding="utf-8")
                os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                self.assertEqual(path.stat().st_mtime_ns, stamp.st_mtime_ns)
                second = km._word("MSG-KRP-DEF-kind")
        self.assertEqual((first, second), ("old", "new"))

    def test_each_lookup_uses_one_read_for_both_hash_and_template(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "strings.yaml"
            path.write_text("messages:\n  MSG-KRP-DEF-kind: same\n", encoding="utf-8")
            original_read_bytes = Path.read_bytes
            with mock.patch.object(km, "_WORDS", {}), mock.patch.object(km._config, "_default_service", return_value=NS(strings_path=path)), \
                    mock.patch.object(Path, "read_bytes", autospec=True, side_effect=lambda self: original_read_bytes(self)) as read_bytes:
                self.assertEqual(km._word("MSG-KRP-DEF-kind"), "same")
                self.assertEqual(km._word("MSG-KRP-DEF-kind"), "same")
        self.assertEqual(read_bytes.call_count, 2, "each lookup hashes and parses the same one-read content")

    def test_a_strings_file_that_cannot_be_read_is_never_cached(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "missing.yaml"
            service = NS(strings_path=path)
            with mock.patch.object(km, "_WORDS", {}), mock.patch.object(km._config, "_default_service", return_value=service):
                with self.assertRaises(km._config.ConfigError):
                    km._word("MSG-KRP-DEF-kind")
                path.write_text("messages:\n  MSG-KRP-DEF-kind: New label\n", encoding="utf-8")
                self.assertEqual(km._word("MSG-KRP-DEF-kind"), "New label")

    def test_strings_read_oserror_becomes_fixed_config_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "strings.yaml"
            path.write_text("messages:\n  MSG-KRP-DEF-kind: label\n", encoding="utf-8")
            with mock.patch.object(km, "_WORDS", {}), mock.patch.object(km._config, "_default_service", return_value=NS(strings_path=path)), \
                    mock.patch.object(Path, "read_bytes", autospec=True, side_effect=PermissionError("private OS detail")):
                with self.assertRaisesRegex(km._config.ConfigError, "unreadable:strings") as caught:
                    km._word("MSG-KRP-DEF-kind")
                self.assertNotIn("private OS detail", str(caught.exception))

    def test_word_cache_uses_config_service_errors_for_invalid_root_and_missing_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "strings.yaml"
            service = NS(strings_path=path)
            with mock.patch.object(km, "_WORDS", {}), mock.patch.object(km._config, "_default_service", return_value=service):
                path.write_text("a plain string, not a mapping", encoding="utf-8")
                with self.assertRaisesRegex(km._config.ConfigError, "invalid_yaml_root:strings"):
                    km._word("MSG-KRP-DEF-kind")
                path.write_text("messages:\n  known: label\n", encoding="utf-8")
                with self.assertRaisesRegex(km._config.ConfigError, "unknown_message_key:MSG-KRP-DEF-kind"):
                    km._word("MSG-KRP-DEF-kind")


_HIDDEN = frozenset({"store_costs", "account_users"})
_AROUND = ("\n", "\r", "\t", '"', "\\", "'", "é", "\x01", "\x7f", "\u2028", "\u200b", "!", ".", ",", "(", ")", "/", ":", ";", " ", "<", "&")


def _hidden_item(item_id: str, prefix: str, name: str, suffix: str) -> km.KnowledgeItem:
    nested = {"note": [f"{prefix}{name}{suffix}", {f"{prefix}{name}{suffix}": 1}]}
    return _item(
        item_id, subject="sales", source=km.ItemSource(kind="pack", locator=f"packs/{item_id}"),
        content={
            "meaning": f"Value from{prefix}{name}{suffix}tail", "nested": nested, f"k{prefix}{name}": f"{suffix}{name}",
            "formula_hash": "a" * 64, "formula_text": f"SUM({prefix}{name}{suffix})",
        },
    )


class TestOwnerTextIsRedactedBeforeItIsEncoded(unittest.TestCase):
    def test_redaction_keeps_mapping_structure_when_hidden_keys_collide(self) -> None:
        mapping = _item("mapping", content={"nested": {"account_users": 2, "store_costs": 1}})
        listed = _item("listed", content={"nested": [["(hidden field 1)", 2], ["(hidden field 2)", 1]]})
        shown = km.render_definition(mapping, _HIDDEN)
        self.assertNotEqual(shown, km.render_definition(listed, _HIDDEN))
        self.assertIn('"(hidden field 1)"', shown)
        self.assertIn('"(hidden field 2)"', shown)

    def test_rr3_numbered_hidden_mapping_does_not_collide_with_a_literal_mapping(self) -> None:
        mapping = _item("mapping", content={"nested": {"store_costs": 1, "account_users": 2}})
        literal = _item("literal", content={"nested": {"(mapping)": [["(hidden field)", 2], ["(hidden field)", 1]]}})
        rendered_mapping = km.render_definition(mapping, _HIDDEN)
        rendered_literal = km.render_definition(literal, _HIDDEN)
        self.assertNotEqual(rendered_mapping, rendered_literal)

    def test_containing_hidden_names_that_redact_to_one_key_keep_both_values(self) -> None:
        collided = {"cost of store_costs": 1, "cost of account_users": 2}
        raw = km._redact_raw(collided, frozenset(_HIDDEN), "(hidden field)")
        self.assertEqual(len(raw), 2)
        self.assertEqual(sorted(raw.values()), [1, 2])
        a = _item("a", content={"nested": collided})
        b = _item("b", content={"nested": {"cost of store_costs": 2}})
        self.assertNotEqual(km.render_definition(a, _HIDDEN), km.render_definition(b, _HIDDEN))

    def test_multiple_colliding_key_groups_keep_all_values(self) -> None:
        collided = {"x store_costs": 1, "x account_users": 2, "y store_costs": 3, "y account_users": 4}
        raw = km._redact_raw(collided, frozenset(_HIDDEN), "(hidden field)")
        self.assertEqual(len(raw), 4)
        self.assertEqual(sorted(raw.values()), [1, 2, 3, 4])

    def test_redaction_matches_nfkc_casefold_names_and_text(self) -> None:
        cases = (
            ("\\u0130D", "i\\u0307d"), ("stra\\u00dfe", "STRASSE"), ("o\\ufb03ce", "OFFICE"),
            ("\\uff21\\uff22\\uff23", "abc"), ("\\u00e9", "e\\u0301"),
        )
        for name, text in cases:
            with self.subTest(name=name):
                hidden = bytes(name, "ascii").decode("unicode_escape")
                visible = bytes(text, "ascii").decode("unicode_escape")
                self.assertEqual(km.redact_hidden(visible, {hidden}), get_message("MSG-KRP-HIDDEN-FIELD"))

    def test_redaction_matches_class_zero_hangul_and_bengali_compositions(self) -> None:
        cases = (("\uac01", "\u1100\u1161\u11a8"), ("\u09cb", "\u09c7\u09be"))
        placeholder = get_message("MSG-KRP-HIDDEN-FIELD")
        for hidden, decomposed in cases:
            with self.subTest(hidden=hidden):
                self.assertEqual(km.redact_hidden(f"({decomposed}) total", {hidden}), f"({placeholder}) total")

    def test_redaction_matches_halfwidth_katakana_marks_and_hangul_syllable_plus_jamo(self) -> None:
        placeholder = get_message("MSG-KRP-HIDDEN-FIELD")
        cases = (("\u30ac\u30b9", "\uff76\uff9e\uff7d"), ("\u30d1", "\uff8a\uff9f"), ("\uac01", "\uac00\u11a8"))
        for hidden, text in cases:
            with self.subTest(hidden=hidden):
                shown = km.redact_hidden(f"x {text} y", {hidden})
                self.assertEqual(shown, f"x {placeholder} y")

    def test_a_hidden_name_followed_by_a_combining_mark_is_still_redacted(self) -> None:
        placeholder = get_message("MSG-KRP-HIDDEN-FIELD")
        for mark in ("\u0301", "\u0323\u0301", "\u0308"):
            with self.subTest(mark=mark):
                self.assertEqual(km.redact_hidden(f"total store_costs{mark} here", {"store_costs"}), f"total {placeholder} here")
        self.assertEqual(km.redact_hidden("store_costs\u0301", {"store_costs"}), placeholder)

    def test_redaction_edge_inputs_never_crash(self) -> None:
        for text in ("", "\u0301", "a\u0301", "\U0001F469\u200d\U0001F4BB", "\u1100", "(\u09c7", "\u2764\ufe0f store_costs", "\uff9e"):
            with self.subTest(text=text):
                self.assertIsInstance(km.redact_hidden(text, {"store_costs", "\u0130D"}), str)

    def test_redaction_of_a_long_text_stays_fast_with_marks_and_jamo(self) -> None:
        import time
        text = ("store_costs\u0301 \uff76\uff9e\uff7d \uac00\u11a8 ") * 1500
        started = time.perf_counter()
        shown = km.redact_hidden(text, {"store_costs", "\u30ac\u30b9", "\uac01"})
        self.assertLess(time.perf_counter() - started, 5.0)
        self.assertNotIn("store_costs", shown)

    def test_collided_keys_keep_their_visible_text_with_only_the_placeholder_numbered(self) -> None:
        raw = km._redact_raw({"cost of store_costs": 1, "cost of account_users": 2}, frozenset(_HIDDEN), "(hidden field)")
        first, second = (f"cost of {get_message('MSG-KRP-HIDDEN-FIELD-NUMBERED', number=n)}" for n in (1, 2))
        self.assertEqual(set(raw), {first, second})
        self.assertEqual(sorted(raw.values()), [1, 2])
        a = _item("a", content={"n": {"cost of store_costs": 1, "cost of account_users": 2}})
        b = _item("b", content={"n": {"price of store_costs": 1, "price of account_users": 2}})
        self.assertNotEqual(km.render_definition(a, _HIDDEN).split("\n")[-1], km.render_definition(b, _HIDDEN).split("\n")[-1])
        self.assertIn("cost of ", km.render_definition(a, _HIDDEN))
        self.assertIn("price of ", km.render_definition(b, _HIDDEN))

    def test_collided_keys_with_no_hidden_name_still_get_distinct_keys(self) -> None:
        raw = km._redact_raw({1: "a", "1": "b"}, frozenset(_HIDDEN), "(hidden field)")
        self.assertEqual(sorted(raw.values()), ["a", "b"])

    def test_compatibility_and_half_width_jamo_are_redacted(self) -> None:
        placeholder = get_message("MSG-KRP-HIDDEN-FIELD")
        for hidden, raw in (("\uac00", "\u3131\u314f"), ("\uac01", "\u1100\u1161\u11a8"), ("\uac00", "\uffa1\uffc2")):
            with self.subTest(raw=ascii(raw)):
                import unicodedata as _u
                self.assertEqual(_u.normalize("NFKC", raw), _u.normalize("NFKC", hidden))
                self.assertEqual(km.redact_hidden(f"x {raw} y", {hidden}), f"x {placeholder} y")

    def test_hidden_names_starting_with_marks_and_extra_trailing_marks_are_redacted(self) -> None:
        placeholder = get_message("MSG-KRP-HIDDEN-FIELD")
        for leading in ("\u0301", "\u0323\u0301", "\u0308\u0327\u0301"):
            for trailing in ("\u0323", "\u0301\u0323", "\u0323\u0301\u0308"):
                hidden = leading + "caf\u00e9"
                text = hidden + trailing
                with self.subTest(leading=ascii(leading), trailing=ascii(trailing)):
                    self.assertEqual(km.redact_hidden(text, {hidden}), placeholder)

    def test_seeded_composable_hidden_names_and_all_nfkc_spellings_with_leading_marks(self) -> None:
        import random
        import unicodedata as u

        rng = random.Random(20261221)
        ccc_marks = [chr(code) for code in range(0x300, 0x370) if u.combining(chr(code)) > 0]
        variants = (
            ("caf\u00e9",), ("e\u0302\u0301",), ("\u1ebf",), ("\u03ac",),
            ("\uac01",), ("\uac00",), ("\u304c",), ("\u30ac",),
        )
        compatibility = {"\uac00": "\u3131\u314f", "\u30ac": "\uff76\uff9e"}
        placeholder = get_message("MSG-KRP-HIDDEN-FIELD")
        tested = 0
        for round_no in range(250):
            name = "".join(rng.choice(rng.choice(variants)) for _ in range(rng.randint(1, 3)))
            leading = "".join(rng.choice(ccc_marks) for _ in range(rng.randint(1, 2))) if round_no % 2 == 0 else ""
            hidden = leading + name
            expected_nfkc = u.normalize("NFKC", hidden)
            extra = "".join(rng.choice(ccc_marks) for _ in range(rng.randint(1, 3)))
            spellings = {u.normalize(form, hidden) for form in ("NFC", "NFD", "NFKC", "NFKD")}
            if name in compatibility:
                spellings.add(leading + compatibility[name])
            for raw in spellings:
                if u.normalize("NFKC", raw) != expected_nfkc:
                    continue
                tested += 1
                self.assertEqual(
                    km.redact_hidden(raw + extra, {hidden}, placeholder), placeholder,
                    f"round={round_no} raw={ascii(raw + extra)} hidden={ascii(hidden)}",
                )
        self.assertGreater(tested, 500)

    def test_unicode_letter_neighbor_is_not_a_word_boundary(self) -> None:
        text = "store_costs\u00e9"
        self.assertEqual(km.redact_hidden(text, {"store_costs"}), text)

    def test_every_spelling_with_the_same_nfkc_form_as_a_random_hidden_name_is_redacted(self) -> None:
        import random
        import unicodedata as u

        rng = random.Random(20261218)
        compat: dict[str, list[str]] = {}
        for code in [*range(0x3130, 0x3190), *range(0xFF61, 0xFFDD)]:
            char = chr(code)
            for form in {u.normalize("NFKC", char), u.normalize("NFKD", char)}:
                if form != char:
                    compat.setdefault(form, []).append(char)
        syllables = [chr(rng.randint(0xAC00, 0xD7A3)) for _ in range(40)]
        kana = [c + m for c in "\u304b\u304d\u30cf\u30d2\u30b9" for m in ("\u3099", "\u309a", "")]
        latin = [c + m for c in "aeionsrt" for m in ("\u0301", "\u0323", "\u0308", "")]
        placeholder = get_message("MSG-KRP-HIDDEN-FIELD")
        tested = 0
        for round_no in range(300):
            pieces = [rng.choice(rng.choice((syllables, kana, latin))) for _ in range(rng.randint(1, 3))]
            hidden = "".join(pieces)
            base = u.normalize("NFKC", hidden)
            for form in ("NFC", "NFD", "NFKC", "NFKD"):
                spellings = [u.normalize(form, hidden)]
                parts = [rng.choice([c, *compat.get(c, [])]) for c in u.normalize("NFKD", hidden)]
                spellings.append("".join(parts))
                for raw in spellings:
                    if u.normalize("NFKC", raw) != base:
                        continue
                    tested += 1
                    self.assertEqual(km.redact_hidden(f"x {raw} y", {hidden}, placeholder), f"x {placeholder} y", f"round={round_no} raw={ascii(raw)} hidden={ascii(hidden)}")
        self.assertGreater(tested, 800)

    def test_an_accented_hidden_name_followed_by_more_marks_is_redacted_in_any_order(self) -> None:
        import random
        import unicodedata as u

        rng = random.Random(20261219)
        pieces = ["caf\u00e9", "r\u00e9sum\u00e9", "\u00f1", "\u00fc", "\u1ebf", "\u1ec7", "\u1eaf", "\u1ed3", "\u03ac", "\u03ad", "\u03ae", "\u03cc",
                  "\uac01", "\uac00", "\ud55c", "\u304b", "\u30d1", "\u30ac", "store", "a", "e\u0301", "o\u0302\u0301", "n\u0303"]
        extras = [chr(c) for c in (0x300, 0x301, 0x302, 0x303, 0x304, 0x306, 0x307, 0x308, 0x30a, 0x30b, 0x30c, 0x323, 0x324, 0x327, 0x328, 0x331)]
        placeholder = get_message("MSG-KRP-HIDDEN-FIELD")
        tested = 0
        for round_no in range(400):
            hidden = "".join(rng.choice(pieces) for _ in range(rng.randint(1, 3)))
            tail = "".join(rng.choice(extras) for _ in range(rng.randint(1, 3)))
            for form in ("NFC", "NFD", "NFKD"):
                raw = u.normalize(form, hidden) + tail
                tested += 1
                self.assertEqual(km.redact_hidden(f"x {raw} y", {hidden}, placeholder), f"x {placeholder} y", f"round={round_no} form={form} raw={ascii(raw)} hidden={ascii(hidden)}")
        self.assertGreater(tested, 1000)

    def test_the_20400_character_budget_holds_with_accented_names_and_trailing_marks(self) -> None:
        import time

        text = ("caf\u00e9\u0323 store_costs\u0301 \uff76\uff9e\uff7d \uac00\u11a8 ") * 1000
        text = text[:20400]
        started = time.perf_counter()
        shown = km.redact_hidden(text, {"caf\u00e9", "store_costs", "\u30ac\u30b9", "\uac01"})
        self.assertLess(time.perf_counter() - started, 2.0)
        self.assertNotIn("store_costs", shown)

    def test_a_line_break_before_a_hidden_name_does_not_hide_it_from_the_redaction(self) -> None:
        item = _item("a", content={"meaning": "Value from\nstore_costs"})
        shown = km.render_definition(item, _HIDDEN)
        self.assertNotIn("store_costs", shown.lower())
        self.assertIn(get_message("MSG-KRP-HIDDEN-FIELD"), shown)
        self.assertIn("store_costs", km.render_definition(item), "the identity text stays unredacted")

    def test_the_identity_text_ignores_the_redaction_arguments_default(self) -> None:
        item = _item("a", content={"meaning": "Value from\nstore_costs"})
        self.assertEqual(km.render_definition(item), km.render_definition(item, None))
        self.assertEqual(km.render_definition(item), km.render_definition(item, ()))

    def test_no_hidden_name_survives_any_neighbour_in_report_clash_message_and_reading_line(self) -> None:
        import unicodedata

        boundaries = tuple(
            neighbour for neighbour in _AROUND
            if not (neighbour and (neighbour[0].isalnum() or unicodedata.category(neighbour[0]) in ("Mn", "Mc", "Me", "Cf")))
        )
        items = []
        for n, around in enumerate(boundaries):
            for m, name in enumerate(sorted(_HIDDEN)):
                items.append(_hidden_item(f"h{n}_{m}", around, name, boundaries[(n + 3) % len(boundaries)]))
        page = _render(items, hidden_names=_HIDDEN).lower()
        for name in _HIDDEN:
            self.assertNotIn(name, page)
        self.assertIn(get_message("MSG-KRP-HIDDEN-FIELD").lower(), page)
        for item in items:
            reading = km.render_reading_line(item, _HIDDEN)
            for name in _HIDDEN:
                self.assertNotIn(name, reading.lower(), repr(item.content["formula_text"]))
        for first, second in zip(items[0::2], items[1::2]):
            out = kr.resolve("sales", {}, _DAY, NS(read_items=lambda: [first, second]), kr.ResolveSettings(km.AUTHORITY_NAMES))
            self.assertEqual(out.message_id, "MSG-KNW-05")
            text = kr.render_message(out, hidden_names=_HIDDEN).lower()
            for name in _HIDDEN:
                self.assertNotIn(name, text, repr(first.content["meaning"]))
            self.assertIn(km.definition_id(first), text)
            self.assertIn(km.definition_id(second), text)

    def test_hidden_names_inside_nested_values_and_keys_are_redacted_and_no_value_is_lost(self) -> None:
        item = _item("a", content={"nested": {"store_costs": 1, "account_users": 2, "plain": 3}})
        shown = km.render_definition(item, _HIDDEN)
        for name in _HIDDEN:
            self.assertNotIn(name, shown)
        for value in ("1", "2", "3"):
            self.assertIn(value, shown)

    def test_two_meanings_that_differ_only_in_a_hidden_name_give_the_same_owner_text_and_two_ids(self) -> None:
        a = _item("a", content={"meaning": "Value from\nstore_costs"})
        b = _item("b", content={"meaning": "Value from\naccount_users"})
        self.assertNotEqual(km.render_definition(a), km.render_definition(b))
        self.assertEqual(km.render_definition(a, _HIDDEN), km.render_definition(b, _HIDDEN))
        self.assertNotEqual(km.definition_id(a), km.definition_id(b))
        visible = _item("c", content={"meaning": "Value from\nsomething else"})
        self.assertNotEqual(km.render_definition(a, _HIDDEN), km.render_definition(visible, _HIDDEN))


_PLACEHOLDER_KEY = "MSG-KRP-HIDDEN-FIELD"
_INVISIBLE = ("\u200b", "\u200c", "\u200d", "\u00ad", "\u2060", "\ufe0f", "\ufe0e", "\u180b", "\u3164", "\uffa0", "\u115f", "\u1160", "\ufeff", "\u034f", "\u0640", "\u2800", "\u202e")
_EXTRA_MARKS = ("\u0300", "\u0301", "\u0302", "\u0308", "\u0323", "\u0327", "\u030a", "\u20dd", "\u0653")
# name, True when a letter of the same script may touch the name (its skeleton edge is not an ASCII word character)
_NAME_FAMILIES = (
    ("caf\u00e9", False), ("r\u00e9sum\u00e9", False), ("\u00d1and\u00fa", False), ("na\u00efve", False), ("store_costs", False),
    ("Stra\u00dfe", False), ("ti\u1ebfng vi\u1ec7t", False), ("\u0110\u00e0 N\u1eb5ng", False), ("account_users", False),
    ("\u03ac\u03bb\u03c6\u03b1", True), ("\u0395\u03bb\u03bb\u03ac\u03b4\u03b1", True), ("\u03c0\u03cc\u03bb\u03b7", True),
    ("\ud55c\uae00", True), ("\uac12", True), ("\uac01", True), ("\uac00\ub098\ub2e4", True), ("\ub9e4\ucd9c", True), ("\uc78a\ub2e4", True),
    ("\u30ac\u30b9", True), ("\u3071\u3093", True), ("\u30ab\u30bf\u30ab\u30ca", True), ("\u3072\u3089\u304c\u306a", True),
    ("\u58f2\u4e0a", True), ("\u9500\u552e\u989d", True),
    ("\u0645\u0628\u064a\u0639\u0627\u062a", True), ("\u0643\u062a\u0627\u0628", True), ("\u06a9\u062a\u0627\u0628", True), ("\u06cc\u06a9", True),
    ("\u05e9\u05dc\u05d5\u05dd", True), ("\u05de\u05db\u05d9\u05e8\u05d5\u05ea", True), ("\u05e1\u05d9\u05db\u05d5\u05dd", True),
)
# letters a reader takes for the same letter (written here, not read from the code under test)
_LOOKALIKES = {
    "\u0643": "\u06a9", "\u06a9": "\u0643", "\u064a": "\u06cc", "\u06cc": "\u064a", "\u0649": "\u06cc",
    "\u05dd": "\u05de", "\u05df": "\u05e0", "\u05da": "\u05db", "\u05e3": "\u05e4", "\u05e5": "\u05e6", "\u05de": "\u05dd",
    "i": "\u0131", "\u0131": "i",
}
_LIGATURES = {"ffi": "\ufb03", "ffl": "\ufb04", "ff": "\ufb00", "fi": "\ufb01", "fl": "\ufb02"}
_NEIGHBOUR_TEXT = (("", ""), ("Total of ", " amount"), ("(", ")"), ("x: ", ", y"), ("\n", "\n"), ("a. ", ".\tz"))
_NEIGHBOUR_LETTERS = (("", ""), ("\u03c3", "\u03c3"), ("\u05d5", "\u05d5"), ("\u0627", "\u0627"), ("\u306e", "\u306f"), ("\uc0c8", "\uc774"), ("\u58f2", "\u4e0a"))


def _compat_reverse() -> dict[str, list[str]]:
    import unicodedata as u

    forms: dict[str, list[str]] = {}
    for code in [*range(0x3130, 0x3190), *range(0xFF01, 0xFFEF), *range(0xFE70, 0xFEFD), *range(0xFB1D, 0xFB50), *range(0x2460, 0x24EB)]:
        char = chr(code)
        flat = u.normalize("NFKD", char)
        if flat != char and len(flat) == 1:
            forms.setdefault(flat, []).append(char)
    return forms


def _typed_jamo(name: str) -> str:
    """The name as separate compatibility jamo (what is typed without composing): built from the Unicode NAMES of the jamo."""
    import unicodedata as u

    reverse = {u.normalize("NFKD", chr(code)): chr(code) for code in range(0x3131, 0x318F)}
    out = []
    for jamo in u.normalize("NFD", name):
        label = u.name(jamo, "")
        if label.startswith("HANGUL JONGSEONG "):
            try:
                jamo = u.lookup("HANGUL CHOSEONG " + label[len("HANGUL JONGSEONG "):])
            except KeyError:
                pass
        out.append(reverse.get(jamo, jamo))
    return "".join(out)


class TestHiddenNamesAreNeverShownInAnySpelling(unittest.TestCase):
    """WO-G3-KNOW S5b re-plan R1: fail closed. A hidden name that can be read in the text is hidden; showing a different name that
    looks alike is accepted, a missed name is not. The expected text is built from the pieces, never computed by the code under test."""

    placeholder = get_message(_PLACEHOLDER_KEY)

    def hide(self, text: str, *names: str) -> str:
        return km.redact_hidden(text, set(names), self.placeholder)

    def test_scout_corpus(self) -> None:
        w = self.placeholder
        cases = (
            ("a\u0345b", ("ab",), w), ("a\u3164b", ("ab",), w), ("a\u0640b", ("ab",), w), ("a\u2800b", ("ab",), w),
            ("\u314e\u314f\u3134\u3131\u3161\u3139", ("\ud55c\uae00",), w), ("\u3131\u314f\u3144", ("\uac12",), w),
            ("\u30ac", ("\u30ab\u309b",), w), ("\u30ab\u309b", ("\u30ac",), w), ("\u05e9\u05dc\u05d5\u05de\u05d5", ("\u05e9\u05dc\u05d5\u05dd",), w + "\u05d5"),
            ("\u0131", ("i",), w), ("i", ("\u0131",), w), ("\uff76\uff9e", ("\u30ac",), w), ("\ufb01le", ("file",), w), ("\u0130", ("i",), w),
            ("\u00df", ("ss",), w), ("\u0130", ("\u0130",), w), ("\u00df", ("\u00df",), w),
            ("x\u0301store_costs", ("store_costs",), "x\u0301store_costs"), ("xstore_costs", ("store_costs",), "xstore_costs"),
            ("store_costsx", ("store_costs",), "store_costsx"), ("store_costs_", ("store_costs",), "store_costs_"),
            ("store_costs\u0301x", ("store_costs",), "store_costs\u0301x"),
            ("\u1fb3\u0323", (km.normalize_hidden_name("\u1fb3"),), w), ("\u03b1\u0345\u0323", (km.normalize_hidden_name("\u1fb3"),), w),
            ("\u1fb3", ("\u03b1",), w), ("\u03b1\u03b9", ("\u1fb3",), w),
        )
        for text, names, expected in cases:
            with self.subTest(text=ascii(text), names=ascii(names)):
                self.assertEqual(self.hide(text, *names), expected)

    def test_a_normalized_name_hides_what_the_raw_name_hides(self) -> None:
        """The registry holds NFKC + case-fold names; they must hide exactly what the raw spelling hides."""
        for raw, text in (("\u30ab\u309b", "\u30ac"), ("\u30ab\u309b\u30b9", "\u30ac\u30b9"), ("\u1fb3", "\u03b1\u0345"), ("\u00b4\u00e9", "\u00e9"), ("\u0130D", "i\u0307d")):
            with self.subTest(raw=ascii(raw)):
                self.assertEqual(self.hide(text, km.normalize_hidden_name(raw)), self.hide(text, raw))
                self.assertNotEqual(self.hide(text, km.normalize_hidden_name(raw)), text)

    def test_prior_audit_probes_leading_marks_invisible_marks_and_attached_particles(self) -> None:
        w = self.placeholder
        name = "\u0301caf\u00e9"
        for before in ("x ", "(", "\n", "Total: ", ""):
            for after in ("\u0323", "\u0301\u0323", ""):
                with self.subTest(before=ascii(before), after=ascii(after)):
                    shown = self.hide(before + name + after, km.normalize_hidden_name(name))
                    self.assertNotIn("caf", shown)
                    self.assertEqual(shown, before + w)
        for text, expected in (
            ("store_costs\ufe0f", w), ("store_costs\u034f", w), ("store_costs\u20dd", w), ("\ufe0fstore_costs", w), ("a store_costs\ufe0e b", "a " + w + " b"),
            ("(\u0301store_costs\u0301)", "(\u0301" + w + ")"),
        ):
            with self.subTest(text=ascii(text)):
                self.assertEqual(self.hide(text, "store_costs"), expected)
        self.assertEqual(self.hide("\u58f2\u4e0a\u306f", "\u58f2\u4e0a"), w + "\u306f")
        self.assertEqual(self.hide("\ub9e4\ucd9c\uc774", "\ub9e4\ucd9c"), w + "\uc774")
        self.assertEqual(self.hide("\u0648\u0627\u0644\u0645\u0628\u064a\u0639\u0627\u062a", "\u0645\u0628\u064a\u0639\u0627\u062a"), "\u0648\u0627\u0644" + w)
        self.assertEqual(self.hide("r\u00e9sum\u00e9", "resume"), w, "fail closed: an accented spelling of a hidden name is hidden too")
        self.assertEqual(self.hide("re\u0301sume", "resume"), w)
        self.assertEqual(self.hide("resum\u00e9x", "resume"), "resum\u00e9x", "a different word stays")

    def test_a_name_made_only_of_marks_is_still_hidden(self) -> None:
        w = self.placeholder
        self.assertEqual(self.hide("(\u09c7\u09be) total", "\u09cb"), f"({w}) total")

    def test_ascii_names_keep_ascii_word_boundaries_in_every_neighbourhood(self) -> None:
        import unicodedata

        rng = random.Random(20261301)
        word = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_"
        visible = checked = 0
        for _ in range(600):
            name = "".join(rng.choice(word) for _ in range(rng.randint(3, 12)))
            changed = list(name)
            slot = rng.randrange(len(name))
            changed[slot] = rng.choice([c for c in word if c.lower() != name[slot].lower()])
            others = (
                "".join(changed), rng.choice(word) + name, name + rng.choice(word), name[:slot] + name[slot + 1:],
                "x\u0301" + name, name + "\u0301x", "\u00e9" + name, name + "\u00e9",
            )
            for text in others:
                unmarked = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.category(c).startswith("M"))
                if re.search(r"(?<![A-Za-z0-9_])" + re.escape(name) + r"(?![A-Za-z0-9_])", unmarked, re.IGNORECASE):
                    continue
                checked += 1
                shown = self.hide(f"a {text} b", name)
                self.assertEqual(shown, f"a {text} b", f"name={name!r} text={text!r}")
                visible += 1
        self.assertGreater(checked, 2500)
        self.assertEqual(visible, checked)

    def test_different_hangul_syllables_stay_visible(self) -> None:
        for hidden, other in (("\uac00", "\uac01"), ("\uac00", "\uac04"), ("\uac00", "\uac11"), ("\uc544", "\uc548"), ("\uac12", "\uac00")):
            with self.subTest(hidden=hidden, other=other):
                self.assertEqual(self.hide(other, hidden), other)
                self.assertEqual(self.hide("x " + other + " y", hidden), "x " + other + " y")
        rng = random.Random(20261302)
        pairs = 0
        for _ in range(400):
            lead, vowel, tail = rng.randrange(19), rng.randrange(21), rng.randrange(1, 28)
            plain = chr(0xAC00 + (lead * 21 + vowel) * 28)
            full = chr(ord(plain) + tail)
            pairs += 1
            self.assertEqual(self.hide(full, plain), full, f"{plain!r} must not hide {full!r}")
            self.assertEqual(self.hide(f"({full})", plain), f"({full})")
            self.assertEqual(self.hide(plain, full), plain)
            other_vowel = chr(0xAC00 + (lead * 21 + (vowel + 1 + rng.randrange(20)) % 21) * 28)
            self.assertEqual(self.hide(other_vowel, plain), other_vowel)
        self.assertGreaterEqual(pairs, 200)

    def test_seeded_every_spelling_of_a_hidden_name_is_hidden_at_start_middle_and_end(self) -> None:
        import unicodedata as u

        rng = random.Random(20261303)
        reverse = _compat_reverse()
        w = self.placeholder
        tested = 0
        for round_no in range(500):
            name, attach = rng.choice(_NAME_FAMILIES)
            variants = [u.normalize(form, name) for form in ("NFC", "NFD", "NFKC", "NFKD")] + [name.upper(), name.lower()]
            # per-character compatibility and look-alike spellings
            flat = u.normalize("NFKD", name)
            variants.append("".join(rng.choice([c, *reverse.get(c, []), *([_LOOKALIKES[c]] if c in _LOOKALIKES else [])]) for c in flat))
            if "\uac00" <= name[0] <= "\ud7a3":
                variants.append(_typed_jamo(name))
            for plain, ligature in _LIGATURES.items():
                if plain in name:
                    variants.append(name.replace(plain, ligature))
            spelled = rng.choice(variants)
            letters = [c for c in spelled]
            cut = rng.randrange(1, len(letters) + 1)
            before_marks = "".join(rng.choice(_EXTRA_MARKS) for _ in range(rng.choice((0, 0, 1, 2))))
            if rng.random() < 0.5:  # invisible characters and extra marks inside, never before the first letter's mark
                letters.insert(cut, "".join(rng.choice(_INVISIBLE + _EXTRA_MARKS) for _ in range(rng.randint(1, 3))))
            tail = "".join(rng.choice(_INVISIBLE + _EXTRA_MARKS) for _ in range(rng.choice((0, 0, 1, 3))))
            lead = rng.choice(_INVISIBLE) if rng.random() < 0.3 else ""
            shown_name = lead + "".join(letters) + tail
            head, foot = rng.choice(_NEIGHBOUR_LETTERS if attach and rng.random() < 0.5 else _NEIGHBOUR_TEXT)
            for hidden in ({name}, {km.normalize_hidden_name(name)}):
                tested += 1
                got = km.redact_hidden(head + before_marks + shown_name + foot, hidden, w)
                self.assertEqual(got, head + before_marks + w + foot, f"round={round_no} name={ascii(name)} text={ascii(head + before_marks + shown_name + foot)}")
        self.assertGreaterEqual(tested, 1000)

    def test_seeded_hidden_name_is_hidden_among_other_hidden_names_and_repeats(self) -> None:
        rng = random.Random(20261304)
        w = self.placeholder
        names = [name for name, _ in _NAME_FAMILIES]
        for _ in range(60):
            chosen = rng.sample(names, 4)
            text = " | ".join(chosen + chosen[:2])
            shown = km.redact_hidden(text, set(chosen), w)
            self.assertEqual(shown, " | ".join([w] * 6))

    def test_every_assigned_character_has_a_stable_skeleton_and_marks_and_invisibles_have_none(self) -> None:
        import unicodedata as u

        compute = km._skeleton_char.__wrapped__  # skip the cache: this scan touches every character
        trailing = km._TRAILING
        checked = 0
        for code in range(0x110000):
            char = chr(code)
            kind = u.category(char)
            if kind in ("Co", "Cs"):
                continue
            out = compute(char, False, False)
            checked += 1
            if kind in ("Mn", "Mc", "Me", "Cf", "Cn") or char in km._IGNORABLE:
                self.assertEqual(out, (), f"U+{code:04X} is invisible")
            for item, flag in out:
                self.assertTrue(not flag or item in trailing or item in km._LEADING, f"U+{code:04X} flagged non-jamo")
                again = compute(item, False, False)
                self.assertEqual(tuple(piece for piece, _ in again), (item,), f"U+{code:04X} skeleton is not a fixed point")
                self.assertEqual(item, item.casefold())
        self.assertGreater(checked, 100000)
        self.assertEqual(compute("\u0345", True, False), (("\u03b9", False),))
        self.assertEqual(compute("\u0345", False, False), ())

    def test_canonical_and_compatibility_spellings_of_any_text_give_one_skeleton(self) -> None:
        import unicodedata as u

        rng = random.Random(20261305)
        pool = [chr(c) for c in range(0x110000) if u.category(chr(c)) not in ("Cn", "Co", "Cs", "Cc")]
        for _ in range(3000):
            text = "".join(rng.choice(pool) for _ in range(rng.randint(1, 3)))
            for keep in (False, True):
                base = km._skeleton(text, keep)[0]
                for form in ("NFC", "NFD"):
                    self.assertEqual(km._skeleton(u.normalize(form, text), keep)[0], base, f"{ascii(text)} {form} keep={keep}")

    def test_every_decomposable_character_has_the_skeleton_of_its_decompositions(self) -> None:
        """Successor of the old normalization-view parity sweep (that view is gone): the skeleton of a character in a sentence equals
        the skeleton of its canonical and compatibility decompositions, in both matching modes."""
        import unicodedata as u

        checked = 0
        for code in range(0x110000):
            char = chr(code)
            if not u.decomposition(char):
                continue
            for keep in (False, True):
                base = km._skeleton("x " + char + " y", keep)[0]
                for form in ("NFD", "NFKD"):
                    raw = u.normalize(form, char)
                    self.assertEqual(km._skeleton("x " + raw + " y", keep)[0], base, f"U+{code:04X} {form} keep={keep} {ascii(raw)}")
                checked += 1
        self.assertGreater(checked, 5000)

    def test_a_text_is_always_hidden_by_itself_and_by_its_normalized_form(self) -> None:
        import unicodedata as u

        rng = random.Random(20261306)
        pool = [chr(c) for c in range(0x110000) if u.category(chr(c)) not in ("Cn", "Co", "Cs", "Cc", "Zs", "Zl", "Zp")]
        hidden_count = 0
        for _ in range(4000):
            text = "".join(rng.choice(pool) for _ in range(rng.randint(1, 3)))
            if not km._skeleton(text, False)[0] and not km._skeleton(text, False, True)[0]:
                continue
            for name in (text, km.normalize_hidden_name(text)):
                if not (km._skeleton(name, False)[0] or km._skeleton(name, False, True)[0]):
                    continue
                hidden_count += 1
                self.assertNotEqual(km.redact_hidden(text, {name}, self.placeholder), text, f"{ascii(text)} vs {ascii(name)}")
        self.assertGreater(hidden_count, 3000)

    def test_every_compatibility_letter_is_hidden_by_its_ascii_form(self) -> None:
        import unicodedata as u

        checked = 0
        for code in range(0x110000):
            char = chr(code)
            flat = u.normalize("NFKD", char)
            if flat == char or not flat.isascii() or not flat.isalnum() or len(flat) > 3:
                continue
            checked += 1
            self.assertEqual(self.hide(f" {char} ", flat), f" {self.placeholder} ", f"U+{code:04X} {flat!r}")
            self.assertEqual(self.hide(f" {flat} ", char), f" {self.placeholder} ", f"U+{code:04X} {flat!r}")
        self.assertGreater(checked, 800)

    def test_long_texts_and_worst_cases_stay_fast(self) -> None:
        import time

        text = ("caf\u00e9\u0323 store_costs\u0301 \uff76\uff9e\uff7d \uac00\u11a8 \u05e9\u05dc\u05d5\u05de\u05d5 ") * 800
        names = {"caf\u00e9", "store_costs", "\u30ac\u30b9", "\uac01", "\u05e9\u05dc\u05d5\u05dd"}
        started = time.perf_counter()
        shown = km.redact_hidden(text[:20000], names, self.placeholder)
        self.assertLess(time.perf_counter() - started, 2.0)
        self.assertNotIn("store_costs", shown)
        for attack in ("a" * 20000, "\u0301" * 20000, "a\u0301" * 10000, "\u200b" * 20000, "a b " * 5000, "\uac00" * 10000):
            started = time.perf_counter()
            km.redact_hidden(attack, {"aa", "a b", "\uac00\uac00", "store_costs"}, self.placeholder)
            self.assertLess(time.perf_counter() - started, 2.0, repr(attack[:8]))

    def test_the_generated_table_names_its_files_version_and_licence(self) -> None:
        from autorag.engine import unicode_fold_table as table

        header = table.__doc__ or ""
        for name in ("UnicodeData.txt", "DerivedCoreProperties.txt", "HangulSyllableType.txt", "confusables.txt"):
            self.assertIn(name, header)
        self.assertEqual(len(re.findall(r"sha256 [0-9a-f]{64}", header)), 5)
        self.assertEqual(header.count("https://www.unicode.org/Public/"), 4)
        self.assertIn("Unicode License v3", header)
        for part in ("UNICODE LICENSE V3", "COPYRIGHT AND PERMISSION NOTICE", "NOTICE TO USER", "Permission is hereby granted", "WITHOUT WARRANTY",
                     "IN NO EVENT SHALL THE COPYRIGHT HOLDER", "authorization of the copyright holder"):
            self.assertIn(part, header, "the complete licence text is in the header")
        self.assertIn(table.UNICODE_VERSION, header)
        self.assertTrue(set(km._TRAILING_TO_LEADING) <= km._TRAILING)
        self.assertTrue(set(km._TRAILING_TO_LEADING.values()) <= km._LEADING)
        for char in ("\u200b", "\u3164", "\uffa0", "\u115f", "\u1160", "\u0640", "\u2800", "\U000e0001", "\ufe0f", "\u00ad"):
            self.assertIn(char, km._IGNORABLE)

    def test_characters_unknown_to_this_unicode_version_are_invisible_like_marks(self) -> None:
        import unicodedata as u

        w = self.placeholder
        for char in ("\U0001e5ee", "\U000113b8"):  # marks added after Unicode 15
            self.assertEqual(u.category(char), "Cn")
            self.assertEqual(self.hide("sto" + char + "re_costs", "store_costs"), w)
        rng = random.Random(20261401)
        unassigned = [chr(c) for c in range(0x110000) if u.category(chr(c)) == "Cn"]
        tested = 0
        for round_no in range(300):
            name, attach = rng.choice(_NAME_FAMILIES)
            junk = lambda: "".join(rng.choice(unassigned) for _ in range(rng.randint(1, 3)))
            cut = rng.randrange(1, len(name) + 1)
            shown_name = junk() + name[:cut] + junk() + name[cut:] + junk()
            head, foot = rng.choice(_NEIGHBOUR_TEXT)
            tested += 1
            got = km.redact_hidden(head + shown_name + foot, {name}, w)
            self.assertEqual(got, head + w + foot, f"round={round_no} name={ascii(name)} text={ascii(shown_name)}")
        self.assertEqual(tested, 300)

    def test_a_name_made_only_of_invisible_characters_is_hidden_wherever_it_is_written(self) -> None:
        w = self.placeholder
        for name in ("\ufe0f", "\u034f", "\u200b", "\u200b\u200d", "\u0378", "\u2060\ufe0f"):
            with self.subTest(name=ascii(name)):
                self.assertEqual(self.hide(name, name), w)
                self.assertEqual(self.hide("a" + name + "b " + name, name), "a" + w + "b " + w)
        self.assertEqual(self.hide("a\u200bb", "\u200b"), "a" + w + "b")

    def test_the_iota_mode_keeps_the_ascii_word_boundaries(self) -> None:
        for raw in ("x\u0345store_costs", "store_costs\u0345x", "_\u0345store_costs", "store_costs\u0345_", "7\u0345store_costs"):
            with self.subTest(raw=ascii(raw)):
                self.assertEqual(self.hide(raw, "store_costs"), raw)
        self.assertEqual(self.hide("a \u0345store_costs\u0345 b", "store_costs"), "a \u0345" + self.placeholder + " b")

    def test_a_bare_iota_at_the_edge_of_the_hidden_name_keeps_the_ascii_boundaries(self) -> None:
        """S6 amendment 10: a bare U+0345 at an edge of the hidden name is part of the match, not its edge (RR-J1 and wider)."""
        mark, name = "\u0345", "store_costs"
        for neighbour in ("x", "X", "7", "_"):
            for hidden, shown in (
                (mark + name, neighbour + mark + name),  # leading iota, neighbour on the left
                (name + mark, name + mark + neighbour),  # trailing iota, neighbour on the right
                (mark + name + mark, neighbour + mark + name + mark),  # both edges, neighbour on the left
                (mark + name + mark, mark + name + mark + neighbour),  # both edges, neighbour on the right
                (mark + mark + name + mark + mark, neighbour + mark + mark + name + mark + mark),  # repeated bare marks
                (mark + name + mark + mark, mark + name + mark + mark + neighbour),
            ):
                with self.subTest(neighbour=neighbour, hidden=ascii(hidden), shown=ascii(shown)):
                    self.assertEqual(self.hide(shown, hidden), shown)

    def test_a_bare_iota_at_the_edge_of_the_hidden_name_still_hides_the_whole_span(self) -> None:
        mark, name, w = "\u0345", "store_costs", self.placeholder
        for hidden, shown, want in (
            (mark + name, " " + mark + name + " ", " " + w + " "),  # the mark goes with the name
            (mark + name, mark + name, w),  # start and end of the text
            (name + mark, name + mark, w),
            (name + mark, " " + name + mark, " " + w),
            (mark + name + mark, mark + name + mark, w),
            (mark + name + mark, "(" + mark + name + mark + ")", "(" + w + ")"),
            (mark + mark + name + mark + mark, " " + mark + mark + name + mark + mark + " ", " " + w + " "),
            (mark + name, "a " + mark + name + " b", "a " + w + " b"),
        ):
            with self.subTest(hidden=ascii(hidden), shown=ascii(shown)):
                self.assertEqual(self.hide(shown, hidden), want)

    def test_a_name_made_only_of_bare_iotas_is_still_found(self) -> None:
        mark, w = "\u0345", self.placeholder
        for hidden in (mark, mark + mark):
            with self.subTest(hidden=ascii(hidden)):
                self.assertEqual(self.hide("a" + hidden + "b", hidden), "a" + w + "b")
                self.assertEqual(self.hide(" " + hidden + " ", hidden), " " + w + " ")

    def test_the_iota_edge_rule_leaves_the_greek_decomposition_and_the_other_names_alone(self) -> None:
        mark, w = "\u0345", self.placeholder
        self.assertEqual(self.hide("\u1fb3", "\u03b1\u03b9"), w)  # name alpha+iota hides the precomposed form
        self.assertEqual(self.hide("\u03b1" + mark, "\u03b1\u03b9"), w)  # ... and the decomposed form
        self.assertEqual(self.hide("\u03b1" + mark, "\u1fb3"), w)
        self.assertEqual(self.hide("x\u1fb3y", "\u1fb3"), "x" + w + "y")  # a non-ASCII edge has no ASCII boundary
        self.assertEqual(self.hide("a store_costs b " + mark + "account_users c", "store_costs", mark + "account_users"), "a " + w + " b " + w + " c")
        self.assertEqual(self.hide("x" + mark + "store_costs " + mark + "store_costs", mark + "store_costs"), "x" + mark + "store_costs " + w)
        self.assertEqual(self.hide("a " + mark + "store_costs" + mark + " b", "store_costs"), "a " + mark + w + " b")  # left-mark ruling kept

    def test_a_mark_only_name_over_twenty_thousand_marks_stays_linear(self) -> None:
        import time

        for size in (1000, 20000):
            text = "\u0301" * size
            started = time.perf_counter()
            shown = self.hide(text, "\u0301")
            elapsed = time.perf_counter() - started
            self.assertEqual(shown, self.placeholder)
            self.assertLess(elapsed, 2.0, f"size={size}")
        for text in ("\u200b" * 20000, "a\u0301" * 10000, "\U0001e5ee" * 20000):
            started = time.perf_counter()
            self.hide(text, "\u0301")
            self.hide(text, "\u200b")
            self.assertLess(time.perf_counter() - started, 2.0)

    def test_the_iota_edge_rule_stays_inside_the_time_budget(self) -> None:
        """S6 amendment 10: the edge rule is linear; runs of bare iotas next to and inside hidden names stay under the RR-J2 cap."""
        import time

        mark = "\u0345"
        for text, name in (
            (mark * 5000, mark),
            (mark * 20000 + "store_costs" + mark * 20000, mark + "store_costs"),
            ("store_costs" + mark * 20000, "store_costs" + mark),
            (("x" + mark) * 10000, mark + "x"),
            (mark * 20000, mark * 5),
        ):
            started = time.perf_counter()
            self.hide(text, name)
            self.assertLess(time.perf_counter() - started, 2.0, len(text))

    def test_the_old_cluster_code_is_gone(self) -> None:
        for dead in ("_clusters", "_segments", "_view", "_joins_previous", "_compat", "_contains_marks", "_mark_view", "_normalized_text_view", "_ORPHAN", "_HANGUL_L"):
            self.assertFalse(hasattr(km, dead), dead)



class TestClashDescribesEveryDistinctDefinition(unittest.TestCase):
    @staticmethod
    def _unit_item(ident: str, unit: str) -> km.KnowledgeItem:
        return _item(ident, content={"unit": unit}, source=km.ItemSource(kind="pack", locator="packs/" + ident))

    @staticmethod
    def _clash(items: list[km.KnowledgeItem]) -> kr.Resolution:
        return kr.resolve("s", {}, _DAY, NS(read_items=lambda: list(items)), kr.ResolveSettings(km.AUTHORITY_NAMES))

    def _message(self, items: list[km.KnowledgeItem]) -> str:
        out = self._clash(items)
        self.assertEqual((out.reason, out.message_id), (kr.REASON_CONFLICT, "MSG-KNW-05"))
        return kr.render_message(out, hidden_names=())

    def test_two_agreeing_sides_and_one_disagreeing_side_show_the_disagreeing_definition_and_its_id(self) -> None:
        a, b = self._unit_item("a", "AED"), self._unit_item("b", "AED")
        gbp, eur = self._unit_item("c", "GBP"), self._unit_item("c", "EUR")
        gbp_message, eur_message = self._message([a, b, gbp]), self._message([a, b, eur])
        self.assertNotEqual(gbp_message, eur_message)
        self.assertIn("GBP", gbp_message)
        self.assertIn("EUR", eur_message)
        self.assertIn(km.definition_id(gbp), gbp_message)
        self.assertIn(km.definition_id(eur), eur_message)
        self.assertIn(km.definition_id(a), gbp_message)

    def test_identical_definitions_are_described_once_with_all_their_sources(self) -> None:
        a, b, c = self._unit_item("a", "AED"), self._unit_item("b", "AED"), self._unit_item("c", "GBP")
        text = self._message([a, b, c])
        self.assertEqual(text.count(f"definition ID {km.definition_id(a)}"), 1)
        self.assertEqual(text.count(f"definition ID {km.definition_id(c)}"), 1)
        for locator in ("packs/a", "packs/b", "packs/c"):
            self.assertIn(locator, text)

    def test_n_sided_clashes_list_every_distinct_definition_and_follow_every_change(self) -> None:
        rng = random.Random(SEED)
        fixed = {"subject": "s", "scope": {}, "authority": "installed_pack", "owner": "system", "effective_from": None, "effective_to": None}
        defs = [_random_item(rng, n).model_copy(update=fixed) for n in range(60)]
        checked = 0
        for trial in range(90):
            pool = rng.sample(defs, rng.randint(2, 3))
            sides = [
                pool[rng.randrange(len(pool))].model_copy(
                    update={"item_id": f"n{trial}_{i}", "source": km.ItemSource(kind="pack", locator=f"packs/n{trial}_{i}")}
                )
                for i in range(rng.randint(2, 5))
            ]
            distinct = {km.definition_sha256(s) for s in sides}
            if len(distinct) < 2:
                continue
            text = self._message(sides)
            for side in sides:
                self.assertIn(f"definition ID {km.definition_id(side)}", text)
            self.assertEqual(text.count("definition ID "), len(distinct))
            changed = range(len(sides)) if trial < 30 else [rng.randrange(len(sides))]
            for i in changed:
                bump = sides[i].model_copy(update={"content": {**sides[i].content, "unit": f"CHANGED-{trial}-{i}"}})
                other = sides[:i] + [bump] + sides[i + 1:]
                self.assertNotEqual(self._message(other), text, f"trial {trial}, side {i}")
            checked += 1
        self.assertGreater(checked, 40, f"seed {SEED} must give many multi-sided clashes")


if __name__ == "__main__":
    unittest.main()
