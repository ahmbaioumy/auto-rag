"""Card M4 core (member_match.py): normaliser, unique-on-both-sides matching, admin proposals, admin matches as HMAC
with undo, refusal when a name becomes ambiguous, no value in the stored item or the audit counts. Pure: no SQL."""

from __future__ import annotations

import json
import unittest

from autorag.engine import member_match as mm

_KEY = b"install-key-for-tests"
_COLS = ("surveys.site_label", "sites.site_name")


class TestNormalise(unittest.TestCase):
    def test_table(self) -> None:
        same = {
            "dubaisite": ("Dubai Site", "Dubai-Site", "dubai  site", "DUBAI_SITE", "Dubai.Site", "\uff24\uff55\uff42\uff41\uff49\uff0d\uff33\uff49\uff54\uff45",
                          "Dubai\u00a0Site", "Dubai\u200bSite", " dubai site "),
            "\u062f\u0628\u064a": ("\u062f\u0628\u064a", "\ufea9\ufe91\ufef2", "\u062f\u0628\u064a\u060c", "\u062f \u0628\u064a"),
            "strasse": ("Stra\u00dfe", "STRASSE"),
            "\u00e9cole": ("\u00c9cole", "E\u0301cole"),
        }
        for key, spellings in same.items():
            for text in spellings:
                self.assertEqual(mm.normalise(text), key, ascii(text))
        self.assertNotEqual(mm.normalise("DXB"), mm.normalise("Dubai Site"))
        self.assertEqual(mm.normalise("- / ."), "")


class TestAutoMatch(unittest.TestCase):
    def test_unique_on_both_sides_matches(self) -> None:
        res = mm.resolve(_KEY, _COLS, ["Dubai-Site", "Cairo Site", None], ["Dubai Site", "Cairo site", "Oslo"])
        self.assertEqual(res.auto, 2)
        found = mm.lookup(res, "dubai site")
        self.assertEqual((found.status, dict(found.values)), (mm.FOUND, {_COLS[0]: ("Dubai-Site",), _COLS[1]: ("Dubai Site",)}))
        self.assertEqual(mm.lookup(res, "Oslo").values, {_COLS[0]: (), _COLS[1]: ("Oslo",)})
        self.assertEqual(mm.lookup(res, "Lima").status, mm.NOT_FOUND)
        self.assertEqual(mm.lookup(res, "--").status, mm.NOT_FOUND)

    def test_not_unique_on_one_side_gives_no_match_and_one_proposal(self) -> None:
        res = mm.resolve(_KEY, _COLS, ["Dubai-Site", "dubai site"], ["Dubai Site"])
        self.assertEqual(res.auto, 0)
        self.assertEqual(len(res.proposals), 1)
        prop = res.proposals[0]
        self.assertEqual((prop.kind, prop.left, prop.right), (mm.PROPOSAL_NOT_UNIQUE, ("Dubai-Site", "dubai site"), ("Dubai Site",)))
        refused = mm.lookup(res, "Dubai Site")
        self.assertEqual((refused.status, refused.proposal), (mm.AMBIGUOUS, prop))
        self.assertEqual(set(refused.columns), set(_COLS))
        self.assertEqual(mm.fresh(res.proposals, [prop.pid]), [])

    def test_new_colliding_member_refuses_at_once(self) -> None:
        before = mm.resolve(_KEY, _COLS, ["Dubai-Site"], ["Dubai Site"])
        self.assertEqual(mm.lookup(before, "Dubai Site").status, mm.FOUND)
        after = mm.resolve(_KEY, _COLS, ["Dubai-Site", "DUBAI SITE"], ["Dubai Site"])
        self.assertEqual(mm.lookup(after, "Dubai Site").status, mm.AMBIGUOUS)
        self.assertTrue(mm.case_map(after, 0)[1])
        self.assertFalse(mm.case_map(before, 0)[1])

    def test_code_never_matches_without_admin(self) -> None:
        res = mm.resolve(_KEY, _COLS, ["DXB"], ["Dubai Site"])
        self.assertEqual(mm.lookup(res, "DXB").values, {_COLS[0]: ("DXB",), _COLS[1]: ()})
        props = mm.pair_proposals(_KEY, ("sites.site_code", "sites.site_name"), [("DXB", "Dubai Site"), ("Oslo", "oslo")],
                                  mm.PROPOSAL_CODE_NAME)
        self.assertEqual([(p.kind, p.left, p.right) for p in props], [(mm.PROPOSAL_CODE_NAME, ("DXB",), ("Dubai Site",))])


class TestAdminMatch(unittest.TestCase):
    def test_admin_match_undo_and_reconfirm(self) -> None:
        item = mm.admin_match_item(_KEY, _COLS, "DXB", "Dubai Site", "e1", "2026-12-23T10:00:00")
        res = mm.resolve(_KEY, _COLS, ["DXB", "Dubai-Site"], ["Dubai Site"], [item])
        self.assertEqual((res.admin, res.auto), (1, 1))
        found = mm.lookup(res, "dxb")
        self.assertEqual(dict(found.values), {_COLS[0]: ("DXB", "Dubai-Site"), _COLS[1]: ("Dubai Site",)})
        self.assertEqual(mm.case_map(res, 0), ({"DXB": "Dubai Site", "Dubai-Site": "Dubai Site"}, False))
        undo = mm.undo_item(_KEY, item, "e2", "2026-12-23T11:00:00")
        res2 = mm.resolve(_KEY, _COLS, ["DXB", "Dubai-Site"], ["Dubai Site"], [item, undo])
        self.assertEqual(res2.admin, 0)
        self.assertEqual(mm.lookup(res2, "dxb").values[_COLS[1]], ())
        again = mm.admin_match_item(_KEY, _COLS, "DXB", "Dubai Site", "e3", "2026-12-23T12:00:00")
        self.assertEqual(mm.resolve(_KEY, _COLS, ["DXB"], ["Dubai Site"], [item, undo, again]).admin, 1)
        swapped = mm.resolve(_KEY, _COLS[::-1], ["Dubai Site"], ["DXB"], [item])
        self.assertEqual(swapped.admin, 1)
        self.assertEqual(mm.resolve(_KEY, ("a.x", "b.y"), ["DXB"], ["Dubai Site"], [item]).admin, 0)

    def test_admin_match_settles_a_collision(self) -> None:
        items = [mm.admin_match_item(_KEY, _COLS, raw, "Dubai Site", "e1", "2026-12-23T10:00:00") for raw in ("Dubai-Site", "dubai site")]
        res = mm.resolve(_KEY, _COLS, ["Dubai-Site", "dubai site"], ["Dubai Site"], items)
        self.assertEqual(res.proposals, ())
        self.assertEqual(mm.lookup(res, "Dubai Site").values[_COLS[0]], ("Dubai-Site", "dubai site"))

    def test_raw_value_gone_is_unusable(self) -> None:
        item = mm.admin_match_item(_KEY, _COLS, "DXB", "Dubai Site", "e1", "2026-12-23T10:00:00")
        res = mm.resolve(_KEY, _COLS, ["DXB"], ["Dubai Site (old)"], [item])
        self.assertEqual(res.unusable, (item["id"],))
        self.assertEqual(mm.lookup(res, "DXB").status, mm.UNUSABLE)
        self.assertTrue(mm.case_map(res, 0)[1])

    def test_no_value_in_item_or_audit_and_key_required(self) -> None:
        item = mm.admin_match_item(_KEY, _COLS, "DXB", "Dubai Site", "e1", "2026-12-23T10:00:00")
        undo = mm.undo_item(_KEY, item, "e2", "2026-12-23T11:00:00")
        text = json.dumps([item, undo]).lower()
        for value in ("dxb", "dubai", _KEY.decode().lower()):
            self.assertNotIn(value, text)
        self.assertNotEqual(item["left_hmac"], mm.value_hmac(_KEY, _COLS[1], "DXB"))
        self.assertNotEqual(item["left_hmac"], mm.value_hmac(b"other-key", _COLS[0], "DXB"))
        res = mm.resolve(_KEY, _COLS, ["DXB", "Dubai-Site", "dubai site"], ["Dubai Site"], [item])
        summary = mm.audit_summary(res)
        self.assertTrue(all(isinstance(v, int) for v in summary.values()))
        self.assertNotIn("dubai", json.dumps(summary).lower())
        for bad in (b"", "text-key"):
            with self.assertRaises(ValueError):
                mm.value_hmac(bad, _COLS[0], "DXB")  # type: ignore[arg-type]

    def test_in_filter_equals_independent_filter(self) -> None:
        rows = [("Dubai-Site", 3), ("DXB", 4), ("Cairo", 5), ("dubai  site", 7)]
        items = [mm.admin_match_item(_KEY, _COLS, "DXB", "Dubai Site", "e1", "2026-12-23T10:00:00")]
        res = mm.resolve(_KEY, _COLS, [r[0] for r in rows], ["Dubai Site", "Cairo"], items)
        found = mm.lookup(res, "Dubai Site")
        self.assertEqual(found.status, mm.AMBIGUOUS)
        items.append(mm.admin_match_item(_KEY, _COLS, "dubai  site", "Dubai Site", "e2", "2026-12-23T10:05:00"))
        items.append(mm.admin_match_item(_KEY, _COLS, "Dubai-Site", "Dubai Site", "e3", "2026-12-23T10:06:00"))
        found = mm.lookup(mm.resolve(_KEY, _COLS, [r[0] for r in rows], ["Dubai Site", "Cairo"], items), "Dubai Site")
        allowed = set(found.values[_COLS[0]])
        self.assertEqual(sum(v for name, v in rows if name in allowed), 3 + 4 + 7)


if __name__ == "__main__":
    unittest.main()
