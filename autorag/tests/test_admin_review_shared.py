"""POINT-24: the shared review list - the contract and its page."""
from __future__ import annotations

import unittest
from pathlib import Path

from autorag.engine.admin_review import (OUT, OWN, ReviewDecision, ReviewRow, apply_head, carried_text, decision_counts,
                                         read_form, undo_head)
from autorag.engine.loop_string_values import load
from autorag.ui.admin_review_view import render_review


def t(key, **values):
    return load()[key].format(**values)


def row(item_id: str, **change) -> ReviewRow:
    return ReviewRow(**{"item_id": item_id, "name": "name " + item_id, "value": "new " + item_id, "proposal": "take",
                        "proposal_revision": "p1", "choices": (("b", "Other"),), "unused": True, "later": True,
                        **change})


def form(*rows, **marks):
    made = {}
    for one in rows:
        made.update({"r:" + one.item_id: one.revision, "w:" + one.item_id: one.value, "h:" + one.item_id: ""})
    made.update({key.replace("_", ":", 1): value for key, value in marks.items()})
    return made


def page(rows, shown, staged, **more):
    return render_review(rows, shown, staged, action="/x", csrf="tok", t=t, **more)


class SharedList(unittest.TestCase):
    def test_the_head_marks_only_shown_rows_skips_own_look_and_a_hand_choice_wins(self):
        rows = (row("a"), row("b", tick_reason="rows differ"), row("c"), row("d"))
        hand = {"c": ReviewDecision("corrected", "b", "hand", rows[2].revision)}
        staged = apply_head(rows, ["a", "b", "c"], "accept", hand)
        self.assertEqual({k: v.kind for k, v in staged.items()}, {"a": "accepted", "c": "corrected"})
        self.assertEqual(decision_counts(rows, staged), {"accepted": 1, "corrected": 1, "refused": 0, "left_out": 0,
                                                         "later": 0, "open": 1, "need_own_look": 1})
        self.assertEqual(list(undo_head(staged, ["a", "c"])), ["c"])

    def test_a_cross_is_its_own_state_and_not_open(self):
        rows = (row("a"), row("b"))
        staged = read_form(form(*rows, d_a="cross"), rows).staged
        self.assertEqual(staged["a"].kind, "refused")
        counts = decision_counts(rows, staged)
        self.assertEqual((counts["refused"], counts["open"]), (1, 1))
        self.assertIn("not correct 1, open 1", page(rows, ["a", "b"], staged))

    def test_behind_the_cross_a_choice_do_not_use_later_or_own_text(self):
        rows = (row("a"), row("b"), row("c", text_label="Own"), row("d"))
        staged = read_form(form(*rows, d_a="cross", v_a="b", d_b="cross", v_b=OUT, d_c="cross", t_c=" mine ",
                                d_d="cross", v_d="__later"), rows).staged
        self.assertEqual([(staged[k].kind, staged[k].value) for k in "abcd"],
                         [("corrected", "b"), ("left_out", ""), ("corrected", OWN + "mine"), ("later", "")])
        self.assertEqual(read_form(form(rows[2], t_c="  "), rows).staged, {})  # an empty correction stays open

    def test_no_proposal_no_tick(self):
        rows = (row("a", proposal=None),)
        self.assertEqual(apply_head(rows, ["a"], "accept"), {})
        html = page(rows, ["a"], {})
        self.assertNotIn('name="d:a"', html)
        self.assertNotIn('name="head"', html)
        self.assertIn('name="v:a"', html)
        with self.assertRaises(ValueError):
            read_form(form(*rows, d_a="accept"), rows)

    def test_forged_requests(self):
        rows = (row("a", tick_reason="look"), row("b"))
        for forged in ({"d_a": "accept", "h_a": "accept"}, {"v_b": "nonsense"}, {"d_b": "cross", "t_b": "text"}):
            with self.assertRaises(ValueError, msg=forged):
                read_form(form(*rows, **forged), rows)
        state = read_form(form(row("never-shown"), d_never="x"), rows)
        self.assertEqual((state.staged, len(state.changed)), ({}, 1))

    def test_a_row_changed_meanwhile_is_dropped_and_named_the_others_stay(self):
        before = (row("a"), row("b"))
        sent = form(*before, d_a="accept", d_b="accept")
        state = read_form(sent, (row("a", proposal_revision="p2", value="other"), before[1]))
        self.assertEqual(list(state.staged), ["b"])
        self.assertEqual(state.changed, (("name a", "new a", "other"),))

    def test_choices_of_other_pages_travel_with_origin_and_revision(self):
        rows = (row("a"), row("b"))
        first = apply_head(rows, ["a"], "accept")
        second = read_form({**form(rows[1], d_b="cross"), "staged": carried_text(first, ["b"])}, rows)
        self.assertEqual((second.staged["a"].kind, second.staged["a"].origin, second.staged["a"].revision),
                         ("accepted", "head", rows[0].revision))
        html = page(rows, ["b"], second.staged, page=2, pages=2)
        self.assertNotIn('name="r:a"', html)
        self.assertIn("accepted", html)
        self.assertIn("correct 1, not correct 1, open 0", html)

    def test_page_escaped_nothing_ticked_one_red_button_icons_named(self):
        rows = (row("a", name="<script>x", evidence="<b>"),)
        html = page(rows, ["a"], {})
        self.assertNotIn("<script>x", html)
        self.assertNotIn(" checked", html)
        self.assertEqual(html.count("<button") - html.count('class="secondary'), 1)
        for word in ("Correct: &lt;script&gt;x", "Not correct: all rows shown"):
            self.assertIn(word, html)
        css = (Path(__file__).parents[1] / "ui" / "static" / "app.css").read_text(encoding="utf-8")
        self.assertIn("min-height: 40px", css)


if __name__ == "__main__":
    unittest.main()
