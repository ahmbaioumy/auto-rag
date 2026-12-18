"""WO-G3-KNOW S4 item 2: knowledge resolver (SC 10.3 step 0, A4 steps 1-8, C4, C5).

The answer key (fixtures/g3/answer_key.yaml) is the oracle: every KNW-CONF / KNW-ADM vector is read from the key and compared
field by field with what resolve() returns from a pinned store generation. Temp folders only; sockets blocked (P1).
"""

from __future__ import annotations

import datetime as dt
import itertools
import random
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock
from typing import Any

import yaml

from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_report as kp
from autorag.engine import knowledge_resolve as kr
from autorag.engine import knowledge_store as ks
from autorag.engine.config import ConfigService, get_message
from autorag.testsupport import g3_netguard, g3_oracle
from autorag.tests import test_core_purity, test_g3_import as imp, test_g3_store as st

_G3_DIR = Path(__file__).resolve().parent / "fixtures" / "g3"
_KEY = _G3_DIR / "answer_key.yaml"
_DATED = _G3_DIR / "neutral_pack" / "dated_definitions.yaml"
_PROPERTY_SEED = 20261217
_PROPERTY_ROUNDS = 400
_GUARD: object | None = None

_VECTOR_SUBJECT = {
    "KNW-CONF-001": "s1", "KNW-CONF-002": "conf_002", "KNW-CONF-003": "conf_003", "KNW-CONF-004": "conf_004",
    "KNW-CONF-005": "conf_005", "KNW-CONF-006": "conf_006", "KNW-CONF-007": "conf_007", "KNW-CONF-008": "s9",
    "KNW-CONF-009": "conf_009", "KNW-CONF-010": "conf_010", "KNW-CONF-011": "conf_011", "KNW-CONF-012": "conf_012",
    "KNW-CONF-014": "conf_014", "KNW-CONF-015": "conf_015", "KNW-ADM-001": "adm_001", "CORE-METRIC-02-G3-08": "cm02_08",
}


def setUpModule() -> None:
    global _GUARD
    _GUARD = g3_netguard.sockets_blocked()
    _GUARD.__enter__()  # type: ignore[attr-defined]


def tearDownModule() -> None:
    _GUARD.__exit__(None, None, None)  # type: ignore[attr-defined]


def _iso(value: Any) -> str | None:
    return None if value is None else (value if isinstance(value, str) else value.isoformat())


def _date(value: str) -> dt.date:
    return dt.date.fromisoformat(value)


def _key() -> dict[str, Any]:
    return yaml.safe_load(_KEY.read_text(encoding="utf-8"))["vectors"]


def _asks() -> dict[str, Any]:
    return yaml.safe_load(_DATED.read_text(encoding="utf-8"))["asks"]


def _fixture_items() -> imp.ki.ImportResult:
    return imp._run(snapshot=None, item_sections=("items", "rebuild_items"))


def _store(root: Path, items: list[km.KnowledgeItem]) -> ks.KnowledgeStore:
    store = ks.KnowledgeStore(st._settings(root))
    store.publish_items(items)
    return store


class _Items:
    """A reader stand-in for the synthetic property loops: the same read_items() surface as a pinned generation."""

    def __init__(self, items: list[km.KnowledgeItem]) -> None:
        self._items = items

    def read_items(self) -> list[km.KnowledgeItem]:
        return list(self._items)


def _plain(authority: str, scope: dict[str, str], start: dt.date | None, end: dt.date | None, formula: str, *, traceable: bool = True,
           item_id: str = "x", owner: str = "system", admin_conflict: bool = False, subject: str = "subj", **more: Any) -> km.KnowledgeItem:
    kind = more.pop("kind", "metric")
    source = km.ItemSource(kind="fixture", locator=f"fixture:{item_id}", file="f.yaml") if traceable else None
    prov = km.Provenance(item_sha256="a" * 64) if traceable else None
    return km.KnowledgeItem(
        item_id=item_id, kind=kind, subject=subject, scope=scope, effective_from=start, effective_to=end, authority=authority,  # type: ignore[arg-type]
        owner=owner, source=source, provenance=prov, traceable=traceable, content={"formula_hash": formula}, content_sha256="c" * 64,  # type: ignore[arg-type]
        admin_conflict=admin_conflict, **more,
    )


class TestAnswerKeyVectors(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.imported = _fixture_items()
        cls.store = _store(Path(cls.tmp.name), cls.imported.items)
        cls.settings = kr.ResolveSettings.from_config(ConfigService())
        cls.key = _key()
        cls.asks = _asks()

    def _resolve(self, subject: str, as_of: str | None = None) -> kr.Resolution:
        ask = self.asks[subject]
        when = as_of or (ask["as_of"] if isinstance(ask["as_of"], str) else ask["as_of"][-1])
        with self.store.reader() as reader:
            return kr.resolve(subject, ask["scope"], _date(when), reader, self.settings)

    def _check(self, out: kr.Resolution, expect: dict[str, Any]) -> None:
        self.assertEqual(out.status, expect["status"])
        if "message_id" in expect:
            self.assertEqual(out.message_id, expect["message_id"])
        if "winner_item_id" in expect:
            self.assertEqual(list(out.winner_ids), [expect["winner_item_id"]])
        if "winner_item_ids" in expect:
            self.assertEqual(set(out.winner_ids), set(expect["winner_item_ids"]))
            self.assertEqual(len(out.winner_ids), len(expect["winner_item_ids"]))
        if "also_item_ids" in expect:
            self.assertEqual(list(out.also_ids), expect["also_item_ids"])
        if "same_content" in expect:
            self.assertEqual(out.same_content, expect["same_content"])
        if "ignored_item_ids" in expect:
            self.assertEqual(sorted(out.ignored_ids), sorted(expect["ignored_item_ids"]))
        if "admin_conflict_item_ids" in expect:
            self.assertEqual(sorted(out.admin_conflict_ids), sorted(expect["admin_conflict_item_ids"]))
        if "validity" in expect:
            self.assertEqual(out.validity, expect["validity"])
        if "deciding_date" in expect:
            self.assertEqual(_iso(out.deciding_date), expect["deciding_date"])
        if "sides" in expect:
            self.assertEqual(len(out.sides), len(expect["sides"]))
            for got, want in zip(sorted(out.sides, key=lambda s: s.item_id), sorted(expect["sides"], key=lambda s: s["item_id"])):
                self.assertEqual(got.item_id, want["item_id"])
                self.assertEqual({k: getattr(got.source, k) for k in want["source"]}, want["source"])
                self.assertEqual(_iso(got.effective_from), want["effective_from"])
                self.assertEqual(_iso(got.effective_to), want["effective_to"])
                self.assertEqual(got.authority, want["authority"])
        else:
            self.assertEqual(out.sides, ())

    def test_every_conf_and_adm_vector_matches_the_key(self) -> None:
        for vector, subject in _VECTOR_SUBJECT.items():
            with self.subTest(vector=vector):
                self._check(self._resolve(subject), self.key[vector]["result"])

    def test_the_date_switch_vector_picks_old_then_new(self) -> None:
        want = self.key["CORE-METRIC-02-G3-04"]["result"]["resolution"]
        for day, expect in zip(("2026-02-28", "2026-03-01"), want):
            with self.subTest(as_of=day):
                self._check(self._resolve("cm02_04", day), expect)

    def test_bad_ranges_never_reach_the_store_and_the_subject_is_unknown(self) -> None:
        expect = self.key["KNW-CONF-013"]["result"]
        self.assertEqual(expect["status"], "rejected_at_build")
        rejected = {r.item_id: r for r in self.imported.rejected if r.code == imp.ki.CODE_BAD_RANGE}
        self.assertEqual(set(rejected), {r["item_id"] for r in expect["rejected_items"]})
        for item_id, row in rejected.items():
            self.assertEqual(row.code, imp.ki.CODE_BAD_RANGE, item_id)
            self.assertEqual(row.message, get_message("MSG-KNW-08", subject="conf_013"), item_id)
        out = self._resolve("conf_013")
        self.assertEqual((out.status, out.message_id), ("unknown", "MSG-KNW-01"))

    def test_refusals_carry_a_message_from_the_strings_file(self) -> None:
        out = self._resolve("s1")
        text = kr.render_message(out, hidden_names=())
        self.assertIn("s1", text)
        self.assertIn("fixture:dated_definitions.yaml#i001a", text)
        self.assertIn("fixture:dated_definitions.yaml#i001b", text)
        for subject in ("conf_006", "conf_007", "conf_009", "conf_011", "s9"):
            self.assertTrue(kr.render_message(self._resolve(subject), hidden_names=()))
        self.assertEqual(kr.render_message(self._resolve("conf_002"), hidden_names=()), "")

    def test_validity_words_come_from_strings_keys(self) -> None:
        expired = kr.render_message(self._resolve("conf_006"), hidden_names=())
        valid = get_message("MSG-KNW-02-RANGE", start="2026-01-01", end="2026-03-01")
        self.assertEqual(expired, get_message("MSG-KNW-02", subject="conf_006", date="2026-03-01", validity=valid))
        future = kr.render_message(self._resolve("conf_007"), hidden_names=())
        self.assertEqual(
            future,
            get_message("MSG-KNW-02", subject="conf_007", date="2026-02-28", validity=get_message("MSG-KNW-02-OPEN", start="2026-03-01")),
        )


class TestAuthorityOrder(unittest.TestCase):
    def test_default_order_is_the_config_value(self) -> None:
        self.assertEqual(kr.ResolveSettings.from_config(ConfigService()).authority_order, km.AUTHORITY_NAMES)

    def test_changing_the_order_flips_conf_002(self) -> None:
        """KNW-AUTH-001: the same two items, a different knowledge.authority_order, the other item wins."""
        with tempfile.TemporaryDirectory() as tmp:
            store = _store(Path(tmp), _fixture_items().items)
            ask = _asks()["conf_002"]
            swapped = ("installed_pack", "verified_admin", "authoritative_document", "data_evidence", "model_draft")
            with store.reader() as reader:
                first = kr.resolve("conf_002", ask["scope"], _date(ask["as_of"]), reader, kr.ResolveSettings(km.AUTHORITY_NAMES))
                second = kr.resolve("conf_002", ask["scope"], _date(ask["as_of"]), reader, kr.ResolveSettings(swapped))
        self.assertEqual(first.winner_ids, ("i002a",))
        self.assertEqual(second.winner_ids, ("i002b",))


class TestAdminItemSurvivesRebuild(unittest.TestCase):
    def test_a_contradicting_rebuild_never_displaces_the_admin_item(self) -> None:
        res = _fixture_items()
        before = [i for i in res.items if i.item_id != "iadm_sys"]
        with tempfile.TemporaryDirectory() as tmp:
            store = ks.KnowledgeStore(st._settings(Path(tmp)))
            first = store.publish_items(before)
            second = store.publish_items(res.items)
            ask = _asks()["adm_001"]
            settings = kr.ResolveSettings.from_config(ConfigService())
            with store.reader_for(first.gen_id) as reader:
                old = kr.resolve("adm_001", ask["scope"], _date(ask["as_of"]), reader, settings)
            with store.reader_for(second.gen_id) as reader:
                new = kr.resolve("adm_001", ask["scope"], _date(ask["as_of"]), reader, settings)
        self.assertEqual((old.winner_ids, old.admin_conflict_ids), (("iadm_a",), ()))
        self.assertEqual((new.winner_ids, new.admin_conflict_ids), (("iadm_a",), ("iadm_sys",)))

    def test_a_rebuild_that_omits_the_admin_item_still_keeps_it(self) -> None:
        res = _fixture_items()
        admin_item = next(i for i in res.items if i.item_id == "iadm_a")
        first_build = [i for i in res.items if i.item_id != "iadm_sys"]
        rebuild_without_admin = [i for i in res.items if i.item_id != "iadm_a"]
        self.assertNotIn("iadm_a", {i.item_id for i in rebuild_without_admin})
        with tempfile.TemporaryDirectory() as tmp:
            store = ks.KnowledgeStore(st._settings(Path(tmp)))
            store.publish_items(first_build)
            second = store.publish_items(rebuild_without_admin)
            ask = _asks()["adm_001"]
            with store.reader_for(second.gen_id) as reader:
                kept = {i.item_id: i for i in reader.read_items()}
                out = kr.resolve("adm_001", ask["scope"], _date(ask["as_of"]), reader, kr.ResolveSettings.from_config(ConfigService()))
        self.assertIn("iadm_a", kept)
        self.assertEqual(kept["iadm_a"].content_sha256, admin_item.content_sha256)
        self.assertEqual((out.winner_ids, out.admin_conflict_ids), (("iadm_a",), ("iadm_sys",)))

    def test_a_system_item_that_reuses_an_admin_id_is_refused_and_the_admin_item_is_kept(self) -> None:
        # MAJOR 1 (r2): carry-forward is by id AND owner; a system item can never replace an admin item that has the same id.
        admin = _plain("verified_admin", {}, dt.date(2026, 1, 1), None, "admin-formula", item_id="a", owner="admin")
        system = _plain("installed_pack", {}, dt.date(2026, 1, 1), None, "changed", item_id="a")
        with self.assertRaises(imp.ki.AdminIdClash) as clash:
            imp.ki.carry_admin_items([admin], [system])
        self.assertEqual(clash.exception.item_id, "a")
        with tempfile.TemporaryDirectory() as tmp:
            store = ks.KnowledgeStore(st._settings(Path(tmp)))
            first = store.publish_items([admin])
            with self.assertRaises(ks.StoreRefusedError) as refused:
                store.publish_items([system])
            self.assertEqual(refused.exception.message_id, "MSG-KNW-49")
            self.assertEqual(store.active_generation(), first.gen_id)
            with store.reader() as reader:
                kept = reader.read_items()
        self.assertEqual([(i.item_id, i.owner, i.content) for i in kept], [("a", "admin", {"formula_hash": "admin-formula"})])

    def test_an_admin_item_may_replace_an_admin_item_with_the_same_id(self) -> None:
        old = _plain("verified_admin", {}, dt.date(2026, 1, 1), None, "old", item_id="a", owner="admin")
        new = _plain("verified_admin", {}, dt.date(2026, 1, 1), None, "new", item_id="a", owner="admin")
        out = imp.ki.carry_admin_items([old], [new])
        self.assertEqual([(i.item_id, i.content) for i in out], [("a", {"formula_hash": "new"})])

    def test_an_admin_item_published_between_the_read_and_the_publish_is_not_lost(self) -> None:
        # MAJOR 2 (r2): writer B publishes while writer A is waiting for the commit lock; A must carry B's admin item.
        base = _plain("installed_pack", {}, dt.date(2026, 1, 1), None, "f1", item_id="base", subject="s1")
        newer = _plain("verified_admin", {}, dt.date(2026, 1, 1), None, "admin-new", item_id="new-admin", owner="admin", subject="s2")
        rebuilt = _plain("installed_pack", {}, dt.date(2026, 1, 1), None, "f2", item_id="rebuilt", subject="s3")
        with tempfile.TemporaryDirectory() as tmp:
            settings = st._settings(Path(tmp))
            writer_a, writer_b = ks.KnowledgeStore(settings), ks.KnowledgeStore(settings)
            writer_a.publish_items([base])
            real_lock = writer_a.commit_lock
            fired: list[int] = []

            @contextmanager
            def lock_after_b_published():
                if not fired:
                    fired.append(1)
                    writer_b.publish_items([base, newer])
                with real_lock() as held:
                    yield held

            with mock.patch.object(writer_a, "commit_lock", lock_after_b_published):
                result = writer_a.publish_items([rebuilt])
            with writer_a.reader_for(result.gen_id) as reader:
                ids = sorted(i.item_id for i in reader.read_items())
        self.assertEqual(fired, [1])
        self.assertEqual(ids, ["new-admin", "rebuilt"])

    def test_a_flagged_item_is_never_a_winner_even_when_it_is_the_only_one(self) -> None:
        only = _plain("installed_pack", {}, dt.date(2026, 1, 1), None, "f1", item_id="solo", admin_conflict=True)
        out = kr.resolve("subj", {}, dt.date(2026, 6, 1), _Items([only]), kr.ResolveSettings(km.AUTHORITY_NAMES))
        self.assertEqual(out.status, "unknown")
        self.assertEqual(out.winner_ids, ())
        self.assertEqual(out.admin_conflict_ids, ("solo",))


class TestDefinitionConflict(unittest.TestCase):
    """M1: the conflict check compares the whole stored definition (kind, grain, additivity, content), not a subset."""

    def _out(self, a: km.KnowledgeItem, b: km.KnowledgeItem) -> kr.Resolution:
        return kr.resolve("subj", {}, dt.date(2026, 2, 1), _Items([a, b]), kr.ResolveSettings(km.AUTHORITY_NAMES))

    def _pair(self, **second: Any) -> tuple[km.KnowledgeItem, km.KnowledgeItem]:
        first = _plain("installed_pack", {}, dt.date(2026, 1, 1), None, "f1", item_id="a", grain=km.Grain(keys=["store"]), additivity="additive")
        other = dict(grain=km.Grain(keys=["store"]), additivity="additive")
        other.update(second)
        return first, _plain("installed_pack", {}, dt.date(2026, 1, 1), None, "f1", item_id="b", **other)

    def test_identical_definitions_are_the_same_content(self) -> None:
        out = self._out(*self._pair())
        self.assertEqual((out.status, out.winner_ids, out.same_content), ("resolved", ("a", "b"), True))

    def test_two_items_that_differ_only_in_grain_are_a_refused_conflict(self) -> None:
        out = self._out(*self._pair(grain=km.Grain(keys=["month"])))
        self.assertEqual((out.status, out.reason, out.message_id, out.winner_ids), ("refused", "conflict", "MSG-KNW-05", ()))
        self.assertEqual({s.item_id for s in out.sides}, {"a", "b"})

    def test_two_items_that_differ_only_in_time_grain_are_a_refused_conflict(self) -> None:
        out = self._out(*self._pair(grain=km.Grain(keys=["store"], time_grain="month")))
        self.assertEqual((out.status, out.reason), ("refused", "conflict"))

    def test_two_items_that_differ_only_in_additivity_are_a_refused_conflict(self) -> None:
        out = self._out(*self._pair(additivity="non_additive"))
        self.assertEqual((out.status, out.reason), ("refused", "conflict"))

    def test_two_items_that_differ_only_in_kind_are_a_refused_conflict(self) -> None:
        out = self._out(*self._pair(kind="measure"))
        self.assertEqual((out.status, out.reason), ("refused", "conflict"))


class TestIncomparableScopes(unittest.TestCase):
    """Merged-scope warnings do not relabel an item that wins for its own scope."""

    SETTINGS = kr.ResolveSettings(km.AUTHORITY_NAMES)
    DAY = dt.date(2026, 6, 1)

    def _statuses(self, *items: km.KnowledgeItem) -> list[str]:
        return kr.item_statuses(list(items), self.DAY, self.SETTINGS)

    def test_the_conf_005_items_are_conflicts_even_when_each_wins_its_own_scope(self) -> None:
        items = {i.item_id: i for i in _fixture_items().items}
        pair = [items["i005a"], items["i005b"]]
        self.assertEqual(kr.item_statuses(pair, self.DAY, self.SETTINGS), [kr.ITEM_CONFLICT, kr.ITEM_CONFLICT])

    def test_compatible_scopes_with_different_content_are_both_a_conflict(self) -> None:
        a = _plain("installed_pack", {"region": "n"}, dt.date(2026, 1, 1), None, "f1", item_id="a")
        b = _plain("installed_pack", {"channel": "w"}, dt.date(2026, 1, 1), None, "f2", item_id="b")
        self.assertEqual(self._statuses(a, b), [kr.ITEM_CONFLICT, kr.ITEM_CONFLICT])

    def test_a_past_overlap_does_not_change_report_date_status(self) -> None:
        a = _plain("installed_pack", {"region": "n"}, dt.date(2026, 1, 1), dt.date(2026, 4, 1), "f1", item_id="a")
        b = _plain("installed_pack", {"channel": "w"}, dt.date(2026, 3, 1), dt.date(2026, 9, 1), "f2", item_id="b")
        self.assertEqual(kr.item_statuses([a, b], dt.date(2026, 8, 1), self.SETTINGS), [kr.ITEM_EXPIRED, kr.ITEM_CURRENT])

    def test_a_future_overlap_does_not_change_report_date_status(self) -> None:
        a = _plain("installed_pack", {"region": "n"}, dt.date(2026, 1, 1), None, "f1", item_id="a")
        b = _plain("installed_pack", {"channel": "w"}, dt.date(2026, 9, 1), None, "f2", item_id="b")
        self.assertEqual(kr.item_statuses([a, b], dt.date(2026, 6, 1), self.SETTINGS), [kr.ITEM_CURRENT, kr.ITEM_NOT_YET])

    def test_intervals_that_never_overlap_are_not_a_conflict(self) -> None:
        a = _plain("installed_pack", {"region": "n"}, dt.date(2026, 1, 1), dt.date(2026, 6, 1), "f1", item_id="a")
        b = _plain("installed_pack", {"channel": "w"}, dt.date(2026, 6, 1), None, "f2", item_id="b")
        self.assertEqual(self._statuses(a, b), [kr.ITEM_EXPIRED, kr.ITEM_CURRENT])

    def test_scopes_that_can_never_apply_together_are_not_a_conflict(self) -> None:
        a = _plain("installed_pack", {"region": "n"}, dt.date(2026, 1, 1), None, "f1", item_id="a")
        b = _plain("installed_pack", {"region": "s"}, dt.date(2026, 1, 1), None, "f2", item_id="b")
        self.assertEqual(self._statuses(a, b), [kr.ITEM_CURRENT, kr.ITEM_CURRENT])

    def test_compatible_scopes_with_the_same_formula_still_conflict_at_merged_scope(self) -> None:
        a = _plain("installed_pack", {"region": "n"}, dt.date(2026, 1, 1), None, "f1", item_id="a")
        b = _plain("installed_pack", {"channel": "w"}, dt.date(2026, 1, 1), None, "f1", item_id="b")
        self.assertEqual(self._statuses(a, b), [kr.ITEM_CONFLICT, kr.ITEM_CONFLICT])

    def test_a_nested_scope_with_a_different_rank_is_not_a_conflict(self) -> None:
        a = _plain("verified_admin", {}, dt.date(2026, 1, 1), None, "f1", item_id="a")
        b = _plain("installed_pack", {"region": "n"}, dt.date(2026, 1, 1), None, "f2", item_id="b")
        self.assertEqual(self._statuses(a, b), [kr.ITEM_CURRENT, kr.ITEM_OUTRANKED])

    def test_an_untraceable_merged_scope_blocks_a_traceable_own_scope_winner(self) -> None:
        a = _plain("installed_pack", {"region": "n"}, dt.date(2026, 1, 1), None, "f1", item_id="a")
        u = _plain("installed_pack", {"channel": "w"}, dt.date(2026, 1, 1), None, "f2", item_id="u", traceable=False)
        self.assertEqual(self._statuses(a, u), [kr.ITEM_BLOCKED, kr.ITEM_UNTRACEABLE])

    def test_a_merged_scope_needs_confirmation_and_blocks_its_draft_items(self) -> None:
        a = _plain("model_draft", {"region": "n"}, dt.date(2026, 1, 1), None, "f1", item_id="a")
        b = _plain("model_draft", {"channel": "w"}, dt.date(2026, 1, 1), None, "f2", item_id="b")
        self.assertEqual(self._statuses(a, b), [kr.ITEM_DRAFT, kr.ITEM_DRAFT])

    def test_a_lower_rank_item_is_blocked_when_the_higher_rank_items_conflict(self) -> None:
        h1 = _plain("verified_admin", {}, dt.date(2026, 1, 1), None, "f1", item_id="h1")
        h2 = _plain("verified_admin", {}, dt.date(2026, 1, 1), None, "f2", item_id="h2")
        low = _plain("installed_pack", {}, dt.date(2026, 1, 1), None, "f1", item_id="low")
        self.assertEqual(self._statuses(h1, h2, low), [kr.ITEM_CONFLICT, kr.ITEM_CONFLICT, kr.ITEM_BLOCKED])

    def test_conflict_and_blocked_labels_are_permutation_independent(self) -> None:
        draft = _plain("model_draft", {"region": "north"}, self.DAY, None, "f1", item_id="draft")
        other_draft = _plain("model_draft", {"channel": "web"}, self.DAY, None, "f2", item_id="other_draft")
        untraceable = _plain("installed_pack", {"product": "x"}, self.DAY, None, "f3", item_id="untraceable", traceable=False)
        items = (draft, other_draft, untraceable)
        results = [
            {item.item_id: status for item, status in zip(order, kr.item_statuses(order, self.DAY, self.SETTINGS))}
            for order in itertools.permutations(items)
        ]
        self.assertTrue(all(result == results[0] for result in results))
        self.assertEqual(results[0], {"draft": kr.ITEM_BLOCKED, "other_draft": kr.ITEM_BLOCKED, "untraceable": kr.ITEM_UNTRACEABLE})

    def test_draft_in_a_merged_scope_keeps_needs_confirmation_label(self) -> None:
        draft = _plain("model_draft", {"region": "north"}, self.DAY, None, "f1", item_id="draft")
        other = _plain("model_draft", {"channel": "web"}, self.DAY, None, "f2", item_id="other")
        self.assertEqual(self._statuses(draft, other)[0], kr.ITEM_DRAFT)

    def test_an_unusable_item_has_the_not_usable_status(self) -> None:
        item = _plain("installed_pack", {}, dt.date(2026, 1, 1), None, "f1", item_id="bad", usable=False)
        self.assertEqual(self._statuses(item), [kr.ITEM_NOT_USABLE])


class TestDefinitionHash(unittest.TestCase):
    """MAJOR 4 (r2, PM ruling R-S4-2 amended): same-rank 'same content' means an equal definition hash (what the item says)."""

    DAY = dt.date(2026, 2, 1)

    def _out(self, a: km.KnowledgeItem, b: km.KnowledgeItem) -> kr.Resolution:
        return kr.resolve("subj", {}, self.DAY, _Items([a, b]), kr.ResolveSettings(km.AUTHORITY_NAMES))

    def _same_content(self, **second: Any) -> kr.Resolution:
        a = _plain("installed_pack", {}, dt.date(2026, 1, 1), None, "f1", item_id="a")
        return self._out(a, _plain("installed_pack", {}, dt.date(2026, 1, 1), None, second.pop("formula", "f1"), item_id="b", **second))

    def test_the_hash_is_over_exactly_the_listed_definition_fields(self) -> None:
        self.assertEqual(km.DEFINITION_FIELDS, ("kind", "subject", "grain", "additivity", "content"))
        base = _plain("installed_pack", {}, dt.date(2026, 1, 1), None, "f1", item_id="a", grain=km.Grain(keys=["k"], time_grain="day"), additivity="additive")
        changed = {
            "kind": base.model_copy(update={"kind": "measure"}),
            "subject": base.model_copy(update={"subject": "other"}),
            "grain": base.model_copy(update={"grain": km.Grain(keys=["k"], time_grain="month")}),
            "additivity": base.model_copy(update={"additivity": "non_additive"}),
            "content": base.model_copy(update={"content": {"formula_hash": "f2"}}),
        }
        self.assertEqual(set(changed), set(km.DEFINITION_FIELDS))
        for name, item in changed.items():
            self.assertNotEqual(km.definition_sha256(item), km.definition_sha256(base), name)
        ignored = {
            "item_id": "z", "scope": {"region": "n"}, "effective_from": dt.date(2025, 1, 1), "effective_to": dt.date(2027, 1, 1),
            "authority": "verified_admin", "owner": "admin", "trust_level": "inferred", "source": km.ItemSource(kind="fixture", locator="x"),
            "provenance": km.Provenance(item_sha256="b" * 64, inputs=[km.InputHash(name="n", sha256="d" * 64)]), "version": 9,
            "content_sha256": "e" * 64,
        }
        for name, value in ignored.items():
            self.assertEqual(km.definition_sha256(base.model_copy(update={name: value})), km.definition_sha256(base), name)

    def test_two_items_that_differ_only_in_trust_level_are_the_same_content(self) -> None:
        out = self._same_content(trust_level="inferred")
        self.assertEqual((out.status, out.winner_ids, out.same_content), ("resolved", ("a", "b"), True))

    def test_two_items_that_differ_only_in_owner_are_the_same_content(self) -> None:
        out = self._same_content(owner="admin")
        self.assertEqual((out.status, out.winner_ids, out.same_content), ("resolved", ("a", "b"), True))

    def test_two_items_that_differ_only_in_id_dates_and_source_are_the_same_content(self) -> None:
        a = _plain("installed_pack", {}, dt.date(2026, 1, 1), None, "f1", item_id="a")
        b = _plain("installed_pack", {}, dt.date(2026, 1, 15), dt.date(2026, 9, 1), "f1", item_id="b", traceable=True)
        b = b.model_copy(update={"source": km.ItemSource(kind="pack", locator="elsewhere")})
        out = self._out(a, b)
        self.assertEqual((out.status, out.winner_ids, out.same_content), ("resolved", ("a", "b"), True))

    def test_two_items_that_differ_only_in_the_formula_are_a_refused_conflict(self) -> None:
        out = self._same_content(formula="f2")
        self.assertEqual((out.status, out.reason, out.message_id, out.winner_ids), ("refused", "conflict", "MSG-KNW-05", ()))

    def test_the_report_agrees_with_the_resolver_on_the_same_content_pairs(self) -> None:
        a = _plain("installed_pack", {}, dt.date(2026, 1, 1), None, "f1", item_id="a")
        same = _plain("installed_pack", {}, dt.date(2026, 1, 1), None, "f1", item_id="b", trust_level="inferred")
        other = _plain("installed_pack", {}, dt.date(2026, 1, 1), None, "f2", item_id="c")
        settings = kr.ResolveSettings(km.AUTHORITY_NAMES)
        self.assertEqual(kr.item_statuses([a, same], self.DAY, settings), [kr.ITEM_CURRENT, kr.ITEM_CURRENT])
        self.assertEqual(kr.item_statuses([a, other], self.DAY, settings), [kr.ITEM_CONFLICT, kr.ITEM_CONFLICT])


_ORACLE_SCOPES = ({}, {"region": "n"}, {"region": "s"}, {"channel": "w"}, {"region": "n", "channel": "w"})

_HIDDEN = frozenset(imp._HIDDEN_NAMES)
_RENAME_KEY = {"region": "valid_to", "channel": "store_costs"}
_RENAME_VALUE = {"n": "account_users", "s": "cost_amount", "w": "login_name"}
_RENAMED_SUBJECT = "store_costs"


def _renamed(item: km.KnowledgeItem) -> km.KnowledgeItem:
    scope = {_RENAME_KEY[k]: _RENAME_VALUE[v] for k, v in item.scope.items()}
    source = item.source.model_copy(update={"locator": f"edits/store_costs/{item.item_id}", "file": "valid_to.yaml"}) if item.source else None
    return item.model_copy(update={"subject": _RENAMED_SUBJECT, "scope": scope, "source": source})


def _renamed_scope(scope: dict[str, str]) -> dict[str, str]:
    return {_RENAME_KEY[k]: _RENAME_VALUE[v] for k, v in scope.items()}


def _strings_read_once() -> mock._patch:  # type: ignore[type-arg]
    """Test-speed only: the strings file is parsed once instead of once per message (400 pages are swept)."""
    real = ConfigService._read_yaml_dict
    cache: dict[Path, dict[str, Any]] = {}

    def memo(path: Path, label: str) -> dict[str, Any]:
        if label != "strings":
            return real(path, label)
        if path not in cache:
            cache[path] = real(path, label)
        return cache[path]

    return mock.patch.object(ConfigService, "_read_yaml_dict", staticmethod(memo))


def _outcome(out: kr.Resolution) -> tuple[Any, ...]:
    return (out.status, out.reason, out.message_id, out.winner_ids, out.ignored_ids, out.admin_conflict_ids, out.same_content)


class TestProperties(unittest.TestCase):
    """Seeded loops over synthetic interval sets (stdlib only; hypothesis is not installed). Seed: `_PROPERTY_SEED`."""

    SCOPES = _ORACLE_SCOPES

    def _random_items(self, rng: random.Random) -> list[km.KnowledgeItem]:
        base = dt.date(2026, 1, 1)
        items = []
        for n in range(rng.randint(0, 8)):
            start = None if rng.random() < 0.1 else base + dt.timedelta(days=rng.randint(0, 8))
            end = None if rng.random() < 0.3 else (start or base) + dt.timedelta(days=rng.randint(15, 40))
            items.append(_plain(
                rng.choice(km.AUTHORITY_NAMES[1:4]), dict(rng.choice(self.SCOPES[:3])), start, end, rng.choice(("f1", "f2")),
                traceable=rng.random() < 0.85, item_id=f"p{n}", admin_conflict=rng.random() < 0.05,
            ))
        return items

    def _random_specs(self, rng: random.Random) -> list[dict[str, Any]]:
        base = dt.date(2026, 1, 1)
        specs = []
        for n in range(rng.randint(0, 7)):
            start = base + dt.timedelta(days=rng.randint(0, 8))
            end = None if rng.random() < 0.3 else start + dt.timedelta(days=rng.randint(15, 40))
            specs.append({
                "item_id": f"p{n}", "subject": "subj", "scope": dict(rng.choice(self.SCOPES)), "effective_from": start.isoformat(),
                "effective_to": end.isoformat() if end else None, "authority": rng.choice(km.AUTHORITY_NAMES), "formula": rng.choice(("f1", "f2")),
                "owner": "admin" if rng.random() < 0.15 else "system", "traceable": rng.random() < 0.85,
                "source": {"kind": "fixture", "locator": f"fixture:p{n}"},
            })
        return specs

    def test_the_product_resolver_agrees_with_the_independent_oracle_on_every_seeded_case(self) -> None:
        patcher = _strings_read_once()
        patcher.start()
        self.addCleanup(patcher.stop)
        rng = random.Random(_PROPERTY_SEED)
        seen: dict[str, int] = {}
        masked = 0
        service = ConfigService()
        for round_no in range(_PROPERTY_ROUNDS):
            specs = self._random_specs(rng)
            scope = dict(rng.choice(self.SCOPES))
            day = dt.date(2026, 1, 1) + dt.timedelta(days=rng.randint(0, 45))
            label = f"seed={_PROPERTY_SEED} round={round_no} scope={scope} day={day} specs={specs}"
            items = imp.ki.mark_admin_conflicts([
                _plain(s["authority"], s["scope"], _date(s["effective_from"]), _date(s["effective_to"]) if s["effective_to"] else None,
                       s["formula"], traceable=s["traceable"], item_id=s["item_id"], owner=s["owner"])
                for s in specs
            ])
            out = kr.resolve("subj", scope, day, _Items(items), kr.ResolveSettings(km.AUTHORITY_NAMES))
            want = g3_oracle.resolve_items(specs, [], scope, day.isoformat())
            self.assertEqual(out.status, want["status"], label)
            self.assertEqual(out.message_id, want.get("message_id"), label)
            if out.status == "resolved":
                oracle_winners = want.get("winner_item_ids") or [want["winner_item_id"]]
                self.assertEqual(sorted(out.winner_ids), sorted(oracle_winners), label)
                self.assertEqual(sorted(out.ignored_ids), want["ignored_item_ids"], label)
                self.assertEqual(sorted(out.admin_conflict_ids), want.get("admin_conflict_item_ids", []), label)
            seen[out.status] = seen.get(out.status, 0) + 1
            hidden_items = [_renamed(i) for i in items]
            hidden_out = kr.resolve(_RENAMED_SUBJECT, _renamed_scope(scope), day, _Items(hidden_items), kr.ResolveSettings(km.AUTHORITY_NAMES))
            self.assertEqual(_outcome(hidden_out), _outcome(out), label)
            shown = [
                kr.render_message(hidden_out, hidden_names=_HIDDEN),
                kp.render_report(hidden_items, as_of=day, hidden_names=_HIDDEN, config_service=service),
            ]
            blob = "\n".join(shown).lower()
            for name in sorted(_HIDDEN):
                self.assertNotIn(name, blob, f"{name} {label}")
            masked += get_message("MSG-KRP-HIDDEN-FIELD") in blob
        for status in ("resolved", "refused", "unknown", "expired_or_not_yet_effective"):
            self.assertGreater(seen.get(status, 0), 10, (status, seen))
        self.assertGreater(masked, _PROPERTY_ROUNDS // 2, "the sweep must really meet hidden names, not pass on empty pages")

    def test_resolution_never_breaks_the_rules(self) -> None:
        rng = random.Random(_PROPERTY_SEED)
        order = km.AUTHORITY_NAMES
        rank = {name: i for i, name in enumerate(order)}
        seen = {"resolved": 0, "refused": 0, "other": 0}
        for _ in range(_PROPERTY_ROUNDS):
            items = self._random_items(rng)
            scope = dict(rng.choice(self.SCOPES))
            day = dt.date(2026, 1, 1) + dt.timedelta(days=rng.randint(0, 45))
            out = kr.resolve("subj", scope, day, _Items(items), kr.ResolveSettings(order))
            by = {i.item_id: i for i in items}
            live = [i for i in items if not i.admin_conflict and all(scope.get(k) == v for k, v in i.scope.items()) and i.covers_date(day)]
            for wid in out.winner_ids:
                w = by[wid]
                self.assertTrue(w.covers_date(day), (wid, day))
                self.assertTrue(w.traceable and w.source is not None, wid)
                self.assertFalse(w.admin_conflict, wid)
            if out.status == "resolved":
                seen["resolved"] += 1
                winners = [by[w] for w in out.winner_ids]
                best = rank[winners[0].authority]
                self.assertEqual({rank[w.authority] for w in winners}, {best})
                self.assertEqual(len({km.canonical_json(w.content) for w in winners}), 1)
                for other in live:
                    if other.item_id in out.winner_ids:
                        continue
                    if not other.traceable:
                        self.assertGreater(rank[other.authority], best, "an untraceable item of equal or better rank was skipped")
                        continue
                    if rank[other.authority] == best:
                        dominated = set(other.scope.items()) < set(winners[0].scope.items())
                        same = km.canonical_json(other.content) == km.canonical_json(winners[0].content)
                        self.assertTrue(dominated or (same and other.scope == winners[0].scope), other.item_id)
                    self.assertGreaterEqual(rank[other.authority], best)
            elif out.reason == "conflict":
                seen["refused"] += 1
                self.assertGreaterEqual(len(out.sides), 2)
                self.assertEqual(out.winner_ids, ())
            else:
                seen["other"] += 1
                self.assertEqual(out.winner_ids, ())
                if out.status == "unknown":
                    self.assertFalse([i for i in items if not i.admin_conflict and all(scope.get(k) == v for k, v in i.scope.items())])
        self.assertGreater(seen["resolved"], 20)
        self.assertGreater(seen["refused"], 10)
        self.assertGreater(seen["other"], 20)

    def test_seeded_item_statuses_current_label_agrees_with_resolver(self) -> None:
        rng = random.Random(_PROPERTY_SEED + 1)
        settings = kr.ResolveSettings(km.AUTHORITY_NAMES)
        checked = 0
        for round_no in range(_PROPERTY_ROUNDS):
            items = self._random_items(rng)
            day = dt.date(2026, 1, 1) + dt.timedelta(days=rng.randint(0, 45))
            statuses = kr.item_statuses(items, day, settings)
            for item, status in zip(items, statuses):
                out = kr.resolve(item.subject, item.scope, day, _Items(items), settings)
                if status == kr.ITEM_CURRENT:
                    self.assertIn(item.item_id, out.winner_ids, f"seed={_PROPERTY_SEED + 1} round={round_no}")
                # Independent of the code under test: a merged-scope warning needs another live item of the same subject whose
                # scope is different, compatible (every key of this item agrees with it) and in effect on the same day.
                partners = [
                    other for other in items
                    if other is not item and other.subject == item.subject and not other.admin_conflict and other.usable
                    and other.trust_level != "not_usable" and other.scope != item.scope
                    and other.covers_date(day) and item.covers_date(day)
                    and all(other.scope.get(k, v) == v for k, v in item.scope.items())
                ]
                if item.item_id in out.winner_ids and not partners:
                    self.assertEqual(status, kr.ITEM_CURRENT, f"winner {item.item_id} has status {status}; seed={_PROPERTY_SEED + 1} round={round_no}")
                checked += 1
        self.assertGreater(checked, 100)

    def test_half_open_interval_edges(self) -> None:
        item = _plain("installed_pack", {}, dt.date(2026, 3, 1), dt.date(2026, 3, 5), "f1", item_id="edge")
        settings = kr.ResolveSettings(km.AUTHORITY_NAMES)
        got = {d: kr.resolve("subj", {}, dt.date(2026, 3, d), _Items([item]), settings).status for d in (1, 4, 5)}
        self.assertEqual(got, {1: "resolved", 4: "resolved", 5: "expired_or_not_yet_effective"})
        before = kr.resolve("subj", {}, dt.date(2026, 2, 28), _Items([item]), settings)
        self.assertEqual((before.status, before.validity), ("expired_or_not_yet_effective", "not_yet_effective"))


class TestPlainWordsAndPurity(unittest.TestCase):
    def test_no_english_sentence_in_the_module(self) -> None:
        text = (Path(kr.__file__)).read_text(encoding="utf-8")
        for fragment in ("until", "onward", "not including", "applies"):
            self.assertNotIn(fragment, text)

    def test_the_module_is_listed_in_the_core_scans(self) -> None:
        self.assertEqual(Path(kr.__file__).parent, test_core_purity.ENGINE_DIR)
        self.assertIn("knowledge_resolve.py", {p.name for p in test_core_purity.ENGINE_DIR.glob("*.py")})


if __name__ == "__main__":
    unittest.main()
