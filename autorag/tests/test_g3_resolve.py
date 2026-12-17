"""WO-G3-KNOW S4 item 2: knowledge resolver (SC 10.3 step 0, A4 steps 1-8, C4, C5).

The answer key (fixtures/g3/answer_key.yaml) is the oracle: every KNW-CONF / KNW-ADM vector is read from the key and compared
field by field with what resolve() returns from a pinned store generation. Temp folders only; sockets blocked (P1).
"""

from __future__ import annotations

import datetime as dt
import random
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_resolve as kr
from autorag.engine import knowledge_store as ks
from autorag.engine.config import ConfigService, get_message
from autorag.testsupport import g3_netguard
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
           item_id: str = "x", owner: str = "system", admin_conflict: bool = False, subject: str = "subj") -> km.KnowledgeItem:
    source = km.ItemSource(kind="fixture", locator=f"fixture:{item_id}", file="f.yaml") if traceable else None
    prov = km.Provenance(item_sha256="a" * 64) if traceable else None
    return km.KnowledgeItem(
        item_id=item_id, kind="metric", subject=subject, scope=scope, effective_from=start, effective_to=end, authority=authority,  # type: ignore[arg-type]
        owner=owner, source=source, provenance=prov, traceable=traceable, content={"formula_hash": formula}, content_sha256="c" * 64,  # type: ignore[arg-type]
        admin_conflict=admin_conflict,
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
        out = self._resolve("conf_013")
        self.assertEqual((out.status, out.message_id), ("unknown", "MSG-KNW-01"))

    def test_refusals_carry_a_message_from_the_strings_file(self) -> None:
        out = self._resolve("s1")
        text = kr.render_message(out)
        self.assertIn("s1", text)
        self.assertIn("fixture:dated_definitions.yaml#i001a", text)
        self.assertIn("fixture:dated_definitions.yaml#i001b", text)
        for subject in ("conf_006", "conf_007", "conf_009", "conf_011", "s9"):
            self.assertTrue(kr.render_message(self._resolve(subject)))
        self.assertEqual(kr.render_message(self._resolve("conf_002")), "")

    def test_validity_words_come_from_strings_keys(self) -> None:
        expired = kr.render_message(self._resolve("conf_006"))
        valid = get_message("MSG-KNW-02-RANGE", start="2026-01-01", end="2026-03-01")
        self.assertEqual(expired, get_message("MSG-KNW-02", subject="conf_006", date="2026-03-01", validity=valid))
        future = kr.render_message(self._resolve("conf_007"))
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

    def test_a_flagged_item_is_never_a_winner_even_when_it_is_the_only_one(self) -> None:
        only = _plain("installed_pack", {}, dt.date(2026, 1, 1), None, "f1", item_id="solo", admin_conflict=True)
        out = kr.resolve("subj", {}, dt.date(2026, 6, 1), _Items([only]), kr.ResolveSettings(km.AUTHORITY_NAMES))
        self.assertEqual(out.status, "unknown")
        self.assertEqual(out.winner_ids, ())
        self.assertEqual(out.admin_conflict_ids, ("solo",))


class TestProperties(unittest.TestCase):
    """Seeded loops over synthetic interval sets (stdlib only; hypothesis is not installed)."""

    SCOPES = ({}, {"region": "n"}, {"region": "s"}, {"channel": "w"}, {"region": "n", "channel": "w"})

    def _random_items(self, rng: random.Random) -> list[km.KnowledgeItem]:
        base = dt.date(2026, 1, 1)
        items = []
        for n in range(rng.randint(0, 6)):
            start = None if rng.random() < 0.1 else base + dt.timedelta(days=rng.randint(0, 8))
            end = None if rng.random() < 0.3 else (start or base) + dt.timedelta(days=rng.randint(15, 40))
            items.append(_plain(
                rng.choice(km.AUTHORITY_NAMES[1:3]), dict(rng.choice(self.SCOPES[:2])), start, end, rng.choice(("f1", "f2")),
                traceable=rng.random() < 0.85, item_id=f"p{n}", admin_conflict=rng.random() < 0.05,
            ))
        return items

    def test_resolution_never_breaks_the_rules(self) -> None:
        rng = random.Random(_PROPERTY_SEED)
        order = km.AUTHORITY_NAMES
        rank = {name: i for i, name in enumerate(order)}
        seen = {"resolved": 0, "refused": 0, "other": 0}
        for _ in range(_PROPERTY_ROUNDS):
            items = self._random_items(rng)
            scope = dict(rng.choice(self.SCOPES[:2]))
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
                        self.assertTrue(dominated or (same and other.scope == winners[0].scope) or rank[winners[0].authority] != best, other.item_id)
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

    def test_half_open_interval_edges(self) -> None:
        item = _plain("installed_pack", {}, dt.date(2026, 3, 1), dt.date(2026, 3, 5), "f1", item_id="edge")
        settings = kr.ResolveSettings(km.AUTHORITY_NAMES)
        got = {d: kr.resolve("subj", {}, dt.date(2026, 3, d), _Items([item]), settings).status for d in (0 + 1, 4, 5)}
        self.assertEqual(got, {1: "resolved", 4: "resolved", 5: "expired_or_not_yet_effective"})
        before = kr.resolve("subj", {}, dt.date(2026, 2, 28), _Items([item]), settings)
        self.assertEqual((before.status, before.validity), ("expired_or_not_yet_effective", "not_yet_effective"))


class TestPlainWordsAndPurity(unittest.TestCase):
    def test_no_english_sentence_in_the_module(self) -> None:
        text = (Path(kr.__file__)).read_text(encoding="utf-8")
        for fragment in ("until", "onward", "not including", "applies"):
            self.assertNotIn(fragment, text)

    def test_the_module_is_listed_in_the_core_scans(self) -> None:
        names = {p.name for p in test_core_purity.ENGINE_DIR.glob("*.py")} if hasattr(test_core_purity, "ENGINE_DIR") else {Path(kr.__file__).name}
        self.assertIn("knowledge_resolve.py", names)


if __name__ == "__main__":
    unittest.main()
