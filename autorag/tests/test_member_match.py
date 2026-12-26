"""Card M4 core (member_match.py): normaliser, unique-on-both-sides matching, admin proposals, admin matches as HMAC
with undo, refusal when a name becomes ambiguous, no value in the stored item or the audit counts. Pure: no SQL."""

from __future__ import annotations

import json
import unittest

from autorag.engine import member_match as mm

_KEY = b"install-key-for-tests"
_COLS = ("surveys.site_label", "sites.site_name")
_MAX_PROPOSALS = 20


def _resolve(*args, max_proposals: int = _MAX_PROPOSALS, max_question_examples: int = 5, **kwargs):
    return mm.resolve(*args, max_proposals=max_proposals, max_question_examples=max_question_examples, **kwargs)


class TestNormalise(unittest.TestCase):
    def test_table(self) -> None:
        same = {
            "dubaisite": ("Dubai Site", "dubai  site", " dubai site "),
            "\u062f\u0628\u064a": ("\u062f\u0628\u064a",),
            "strasse": ("STRASSE",),
            "\u00e9cole": ("\u00c9cole",),
        }
        for key, spellings in same.items():
            for text in spellings:
                self.assertEqual(mm.normalise(text), key, ascii(text))
        self.assertNotEqual(mm.normalise("DXB"), mm.normalise("Dubai Site"))
        self.assertNotEqual(mm.normalise("Straße"), mm.normalise("STRASSE"))
        for different in ("Dubai-Site", "Dubai.Site", "Dubai\u200bSite", "Dubai\u00a0Site", "DXB"):
            self.assertNotEqual(mm.normalise(different), mm.normalise("Dubai Site"))


class TestAutoMatch(unittest.TestCase):
    def test_unique_on_both_sides_matches(self) -> None:
        res = _resolve(_KEY, _COLS, ["Dubai Site", "Cairo Site", None], ["Dubai Site", "Cairo site", "Oslo"], link_confirmed=True)
        self.assertEqual(res.auto, 2)
        found = mm.lookup(res, "dubai site")
        self.assertEqual((found.status, dict(found.values)), (mm.FOUND, {_COLS[0]: ("Dubai Site",), _COLS[1]: ("Dubai Site",)}))
        self.assertEqual(mm.lookup(res, "Oslo").values, {_COLS[0]: (), _COLS[1]: ("Oslo",)})
        self.assertEqual(mm.lookup(res, "Lima").status, mm.NOT_FOUND)
        self.assertEqual(mm.lookup(res, "--").status, mm.NOT_FOUND)

    def test_not_unique_on_one_side_gives_no_match_and_one_proposal(self) -> None:
        res = _resolve(_KEY, _COLS, ["Dubai-Site", "Dubai Site", "dubai site"], ["Dubai Site"], link_confirmed=True)
        self.assertEqual(res.auto, 0)
        collision = next(p for p in res.proposals if p.kind == mm.PROPOSAL_NOT_UNIQUE)
        prop = collision
        punctuation = next(p for p in res.proposals if p.kind == mm.PROPOSAL_DIFFERENT_NAME)
        self.assertEqual((collision.left, collision.right), (("Dubai Site", "dubai site"), ("Dubai Site",)))
        self.assertEqual((punctuation.left, punctuation.right), (("Dubai-Site",), ("Dubai Site",)))
        refused = mm.lookup(res, "Dubai Site")
        self.assertEqual((refused.status, refused.proposal), (mm.AMBIGUOUS, prop))
        self.assertEqual(set(refused.columns), set(_COLS))
        self.assertEqual(mm.fresh(res.proposals, [prop.pid]), [punctuation])

    def test_new_colliding_member_refuses_at_once(self) -> None:
        before = _resolve(_KEY, _COLS, ["Dubai Site"], ["Dubai Site"], link_confirmed=True)
        self.assertEqual(mm.lookup(before, "Dubai Site").status, mm.FOUND)
        after = _resolve(_KEY, _COLS, ["Dubai Site", "DUBAI SITE"], ["Dubai Site"], link_confirmed=True)
        self.assertEqual(mm.lookup(after, "Dubai Site").status, mm.AMBIGUOUS)
        self.assertTrue(mm.shown_names(after, 0)[1])
        self.assertFalse(mm.shown_names(before, 0)[1])

    def test_code_never_matches_without_admin(self) -> None:
        res = _resolve(_KEY, _COLS, ["DXB"], ["Dubai Site"], link_confirmed=True)
        self.assertEqual(mm.lookup(res, "DXB").values, {_COLS[0]: ("DXB",), _COLS[1]: ()})
        props = mm.pair_proposals(_KEY, ("sites.site_code", "sites.site_name"), [("DXB", "Dubai Site"), ("Oslo", "oslo")],
                                  mm.PROPOSAL_CODE_NAME)
        self.assertEqual([(p.kind, p.left, p.right) for p in props], [(mm.PROPOSAL_CODE_NAME, ("DXB",), ("Dubai Site",))])

    def test_punctuation_proposal_then_admin_confirms_once(self) -> None:
        proposed = _resolve(_KEY, _COLS, ["Dubai-Site"], ["Dubai Site"], link_confirmed=True)
        self.assertEqual((proposed.auto, proposed.unmatched_left, proposed.unmatched_right), (0, ("Dubai-Site",), ("Dubai Site",)))
        prop = next(p for p in proposed.proposals if p.kind == mm.PROPOSAL_DIFFERENT_NAME)
        self.assertEqual((prop.left, prop.right), (("Dubai-Site",), ("Dubai Site",)))
        item = mm.admin_match_item(_KEY, _COLS, "Dubai-Site", "Dubai Site", "edit-1", "2026-12-23T10:00:00")
        confirmed = _resolve(_KEY, _COLS, ["Dubai-Site"], ["Dubai Site"], [item], link_confirmed=True)
        self.assertEqual((confirmed.admin, mm.lookup(confirmed, "Dubai-Site").status), (1, mm.FOUND))

    def test_unconfirmed_column_link_only_proposes(self) -> None:
        left = [f"Site {i}" for i in range(7)] + ["Left-only", "SITE 0"]
        right = [f"Site {i}" for i in range(7)] + ["Right-only"]
        res = _resolve(_KEY, _COLS, left, right)
        self.assertEqual(res.auto, 0)
        self.assertEqual(len(res.proposals), 1)
        self.assertEqual(res.proposals[0].kind, mm.PROPOSAL_LINK_UNCONFIRMED)
        self.assertEqual((res.proposals[0].question_id, res.proposals[0].equal_count), (mm.LINK_CONFIRMATION_QUESTION, 7))
        self.assertEqual(len(res.proposals[0].examples), 5)

    def test_shown_names_api_name(self) -> None:
        self.assertTrue(callable(mm.shown_names))

    def test_one_admin_member_does_not_confirm_column_link_or_auto_match_others(self) -> None:
        item = mm.admin_match_item(_KEY, _COLS, "DXB", "Dubai Site", "edit-2", "2026-12-23T10:00:00")
        res = _resolve(_KEY, _COLS, ["DXB", "Cairo"], ["Dubai Site", "Cairo"], [item])
        self.assertEqual(res.auto, 0)
        self.assertIn("Cairo", res.unmatched_left)
        self.assertIn("Cairo", res.unmatched_right)

    def test_punctuation_proposals_are_pairwise_bounded_and_unmatched_counted(self) -> None:
        res = _resolve(_KEY, _COLS, ["Dubai-Site", "Cairo-Site", "Lima"],
                         ["Dubai Site", "Cairo Site", "Oslo"], link_confirmed=True, max_proposals=1)
        self.assertEqual(len(res.proposals), 1)
        self.assertEqual((res.proposals[0].left, res.proposals[0].right), (("Cairo-Site",), ("Cairo Site",)))
        summary = mm.audit_summary(res)
        self.assertEqual((summary["unmatched_left"], summary["unmatched_right"]), (3, 3))

    def test_unmatched_5000_members_per_side_is_linear_enough(self) -> None:
        import time
        left = [f"left-{i}" for i in range(5000)]
        right = [f"right-{i}" for i in range(5000)]
        start = time.perf_counter()
        result = _resolve(_KEY, _COLS, left, right, link_confirmed=True, max_proposals=1)
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, 2.0, f"resolve took {elapsed:.3f}s")
        self.assertEqual((len(result.unmatched_left), len(result.unmatched_right)), (5000, 5000))


class TestAdminMatch(unittest.TestCase):
    def test_admin_match_undo_and_reconfirm(self) -> None:
        item = mm.admin_match_item(_KEY, _COLS, "DXB", "Dubai Site", "e1", "2026-12-23T10:00:00")
        res = _resolve(_KEY, _COLS, ["DXB", "Dubai-Site"], ["Dubai Site"], [item])
        self.assertEqual((res.admin, res.auto), (1, 0))
        found = mm.lookup(res, "dxb")
        self.assertEqual(dict(found.values), {_COLS[0]: ("DXB",), _COLS[1]: ("Dubai Site",)})
        self.assertEqual(mm.shown_names(res, 0), ({"DXB": "Dubai Site"}, False))
        undo = mm.undo_item(_KEY, item, "e2", "2026-12-23T11:00:00")
        res2 = _resolve(_KEY, _COLS, ["DXB", "Dubai-Site"], ["Dubai Site"], [item, undo])
        self.assertEqual(res2.admin, 0)
        self.assertEqual(mm.lookup(res2, "dxb").values[_COLS[1]], ())
        again = mm.admin_match_item(_KEY, _COLS, "DXB", "Dubai Site", "e3", "2026-12-23T12:00:00")
        self.assertEqual(_resolve(_KEY, _COLS, ["DXB"], ["Dubai Site"], [item, undo, again]).admin, 1)
        swapped = _resolve(_KEY, _COLS[::-1], ["Dubai Site"], ["DXB"], [item])
        self.assertEqual(swapped.admin, 1)
        self.assertEqual(_resolve(_KEY, ("a.x", "b.y"), ["DXB"], ["Dubai Site"], [item]).admin, 0)
        unconfirmed_other_columns = _resolve(_KEY, _COLS, ["DXB"], ["Dubai Site"],
                                               [mm.admin_match_item(_KEY, ("x.a", "y.b"), "DXB", "Dubai Site", "e4", "2026-12-23T12:00:00")])
        self.assertEqual(unconfirmed_other_columns.auto, 0)

    def test_admin_match_settles_a_collision(self) -> None:
        items = [mm.admin_match_item(_KEY, _COLS, raw, "Dubai Site", "e1", "2026-12-23T10:00:00") for raw in ("Dubai-Site", "dubai site")]
        res = _resolve(_KEY, _COLS, ["Dubai-Site", "dubai site"], ["Dubai Site"], items)
        self.assertEqual(res.proposals, ())
        self.assertEqual(mm.lookup(res, "Dubai Site").values[_COLS[0]], ("Dubai-Site", "dubai site"))

    def test_raw_value_gone_is_unusable(self) -> None:
        item = mm.admin_match_item(_KEY, _COLS, "DXB", "Dubai Site", "e1", "2026-12-23T10:00:00")
        res = _resolve(_KEY, _COLS, ["DXB"], ["Dubai Site (old)"], [item])
        self.assertEqual(res.unusable, (item["id"],))
        self.assertEqual(mm.lookup(res, "DXB").status, mm.UNUSABLE)
        self.assertTrue(mm.shown_names(res, 0)[1])

    def test_no_value_in_item_or_audit_and_key_required(self) -> None:
        item = mm.admin_match_item(_KEY, _COLS, "DXB", "Dubai Site", "e1", "2026-12-23T10:00:00")
        undo = mm.undo_item(_KEY, item, "e2", "2026-12-23T11:00:00")
        text = json.dumps([item, undo]).lower()
        for value in ("dxb", "dubai", _KEY.decode().lower()):
            self.assertNotIn(value, text)
        self.assertNotEqual(item["left_hmac"], mm.value_hmac(_KEY, _COLS[1], "DXB"))
        self.assertNotEqual(item["left_hmac"], mm.value_hmac(b"other-key", _COLS[0], "DXB"))
        res = _resolve(_KEY, _COLS, ["DXB", "Dubai-Site", "dubai site"], ["Dubai Site"], [item])
        summary = mm.audit_summary(res)
        self.assertTrue(all(isinstance(v, int) for v in summary.values()))
        self.assertNotIn("dubai", json.dumps(summary).lower())
        for bad in (b"", "text-key"):
            with self.assertRaises(ValueError):
                mm.value_hmac(bad, _COLS[0], "DXB")  # type: ignore[arg-type]

    def test_in_filter_equals_independent_filter(self) -> None:
        rows = [("Dubai-Site", 3), ("DXB", 4), ("Cairo", 5), ("dubai  site", 7)]
        items = [mm.admin_match_item(_KEY, _COLS, "DXB", "Dubai Site", "e1", "2026-12-23T10:00:00")]
        res = _resolve(_KEY, _COLS, [r[0] for r in rows], ["Dubai Site", "Cairo"], items)
        found = mm.lookup(res, "Dubai Site")
        self.assertEqual(found.status, mm.AMBIGUOUS)
        items.append(mm.admin_match_item(_KEY, _COLS, "dubai  site", "Dubai Site", "e2", "2026-12-23T10:05:00"))
        items.append(mm.admin_match_item(_KEY, _COLS, "Dubai-Site", "Dubai Site", "e3", "2026-12-23T10:06:00"))
        found = mm.lookup(_resolve(_KEY, _COLS, [r[0] for r in rows], ["Dubai Site", "Cairo"], items), "Dubai Site")
        allowed = set(found.values[_COLS[0]])
        self.assertEqual(sum(v for name, v in rows if name in allowed), 3 + 4 + 7)


if __name__ == "__main__":
    unittest.main()
