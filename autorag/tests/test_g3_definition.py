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
    def test_the_conflict_message_has_room_for_both_definitions(self) -> None:
        template = get_message("MSG-KNW-05", subject="s", source_a="A", source_b="B", definition_a="DA", definition_b="DB", id_a="11111111", id_b="22222222")
        for token in ("DA", "DB", "11111111", "22222222"):
            self.assertIn(token, template)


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
        last_canonical = kp.html_text(km.render_definition(item).split("\n")[-1])
        self.assertLess(page.index(last_canonical), page.index(reading))
        self.assertLess(page.index(reading), page.index(id_line))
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
        out = self._clash(a, b)
        self.assertEqual(out.message_id, "MSG-KNW-05")
        text = kr.render_message(out, hidden_names=())
        self.assertIn(_in_message(a), text)
        self.assertIn(_in_message(b), text)
        self.assertIn(km.definition_id(a), text)
        self.assertIn(km.definition_id(b), text)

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
            checked += 1
        self.assertGreater(checked, 100, f"seed {SEED} must give many distinct clashing pairs")


class TestWordCacheFollowsTheFileContent(unittest.TestCase):
    def test_a_changed_strings_file_with_the_same_timestamp_takes_effect(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "strings.yaml"
            path.write_text("old", encoding="utf-8")
            stamp = path.stat()
            service = NS(strings_path=path)
            with mock.patch.object(km, "_WORDS", {}), mock.patch.object(km._config, "_default_service", return_value=service), \
                    mock.patch.object(km, "get_message", side_effect=lambda *a, **k: path.read_text(encoding="utf-8")):
                first = km._word("MSG-KRP-DEF-kind")
                path.write_text("new", encoding="utf-8")
                os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                self.assertEqual(path.stat().st_mtime_ns, stamp.st_mtime_ns)
                second = km._word("MSG-KRP-DEF-kind")
        self.assertEqual((first, second), ("old", "new"))

    def test_an_unchanged_strings_file_is_read_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "strings.yaml"
            path.write_text("same", encoding="utf-8")
            with mock.patch.object(km, "_WORDS", {}), mock.patch.object(km._config, "_default_service", return_value=NS(strings_path=path)), \
                    mock.patch.object(km, "get_message", return_value="same") as getter:
                km._word("MSG-KRP-DEF-kind")
                km._word("MSG-KRP-DEF-kind")
        self.assertEqual(getter.call_count, 1)

    def test_a_strings_file_that_cannot_be_read_is_never_cached(self) -> None:
        state = {"word": "Old label"}
        with tempfile.TemporaryDirectory() as tmp:
            service = NS(strings_path=Path(tmp) / "missing.yaml")
            with mock.patch.object(km, "_WORDS", {}), mock.patch.object(km._config, "_default_service", return_value=service), \
                    mock.patch.object(km, "get_message", side_effect=lambda *a, **k: state["word"]):
                first = km._word("MSG-KRP-DEF-kind")
                state["word"] = "New label"
                second = km._word("MSG-KRP-DEF-kind")
        self.assertEqual((first, second), ("Old label", "New label"))


if __name__ == "__main__":
    unittest.main()
