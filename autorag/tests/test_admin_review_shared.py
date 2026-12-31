from __future__ import annotations

import unittest
from pathlib import Path

from autorag.engine.admin_review import (
    ReviewRow, ReviewDecision, apply_head, undo_head, decision_counts,
    changed_rows, validate_submitted,
)
from autorag.ui.admin_review_view import render_review


def row(item_id: str, *, needs_own_look: bool = False, proposal: str | None = "new") -> ReviewRow:
    return ReviewRow(item_id=item_id, kind="text", shown_value=proposal or "", old_value="old",
                     evidence="evidence", effect="effect", choices=(), dependency="ready",
                     may_tick_from_head=not needs_own_look and proposal is not None,
                     tick_reason="needs own look" if needs_own_look else "",
                     may_cross_from_head=True, cross_reason="", source_revision="s1",
                     proposal_revision="p1", former_answer_revision="a1", proposal=proposal)


class AdminReviewSharedTests(unittest.TestCase):
    def test_header_does_not_stage_an_unshown_row(self):
        rows = (row("shown"), row("other-page"))
        staged = apply_head(rows, {"shown"}, "accept")
        self.assertEqual(set(staged), {"shown"})

    def test_head_only_shown_rows_skips_own_look_and_hand_choice_wins(self):
        rows = (row("a"), row("b", needs_own_look=True), row("c"))
        staged = apply_head(rows, {"a", "b", "c"}, "accept", {"c": ReviewDecision("kept_old")})
        self.assertEqual(staged["a"].kind, "accepted")
        self.assertNotIn("b", staged)
        self.assertEqual(staged["c"].kind, "kept_old")
        self.assertEqual(decision_counts(rows, staged)["need_own_look"], 1)

    def test_later_head_action_replaces_prior_head_but_not_hand_choice(self):
        rows = (row("a"), row("b"))
        staged = apply_head(rows, {"a", "b"}, "accept")
        staged["b"] = ReviewDecision("kept_old", "old", "s1", "p1", "a1")
        result = apply_head(rows, {"a", "b"}, "cross", staged)
        self.assertEqual(result["a"].kind, "open")
        self.assertEqual(result["b"].kind, "kept_old")

    def test_undo_and_cross_remains_open_without_correction(self):
        target = ReviewRow(**{**row("a").__dict__, "choices": ("one", "two")})
        staged = apply_head((target,), {"a"}, "cross")
        self.assertEqual(staged["a"].kind, "open")
        html = render_review((target,), {"a"}, staged, 1, "Save", "Tick shown", "Cross shown",
                             lambda key: "I do not know yet" if key == "ADMIN-REVIEW-UNKNOWN" else key)
        self.assertIn("I do not know yet", html)
        self.assertIn('name="choice:a"', html)
        self.assertEqual(undo_head(staged, {"a"}), {})

    def test_no_proposal_cannot_tick(self):
        target = row("a", proposal=None)
        self.assertEqual(apply_head((target,), {"a"}, "accept"), {})
        html = render_review((target,), {"a"}, {}, 1, "Save", "Tick shown", "Cross shown",
                             lambda key: "No supported proposal" if key == "ADMIN-REVIEW-NO-PROPOSAL" else key)
        self.assertNotIn('name="row_action:a" value="accept"', html)
        self.assertIn("No supported proposal", html)

    def test_forged_id_and_hidden_page_ids_are_rejected(self):
        target = row("a")
        with self.assertRaises(ValueError):
            validate_submitted((target,), {"a", "forged"}, {"a": ReviewDecision("accepted")})

    def test_server_rejects_head_tick_for_own_look_row(self):
        target = row("a", needs_own_look=True)
        decision = ReviewDecision("accepted", "new", "s1", "p1", "a1", "head")
        with self.assertRaises(ValueError):
            validate_submitted((target,), {"a"}, {"a": decision})

    def test_changed_revision_prevents_any_save(self):
        target = row("a")
        with self.assertRaises(ValueError):
            validate_submitted((target,), {"a"}, {"a": ReviewDecision("accepted", source_revision="s2")})

    def test_revision_comparison_names_changed_rows(self):
        self.assertEqual(changed_rows((row("a"),), {"a": ("s2", "p1", "a1")}), ("a",))

    def test_choices_stay_staged_when_rendering_a_later_page(self):
        staged = {"a": ReviewDecision("corrected", "fixed", "s1", "p1", "a1")}
        html = render_review((row("a"), row("b")), {"b"}, staged, 2, "Save", "Tick shown", "Cross shown")
        self.assertIn('name="staged:a" value="corrected:fixed"', html)
        self.assertNotIn('data-review-id="a"', html)
        self.assertIn('data-review-id="b"', html)

    def test_view_keeps_closed_value_out_and_has_accessible_40px_controls(self):
        target = row("a")
        target.closed_column_value = "PRIVATE-CLOSED"
        html = render_review((target,), {"a"}, {}, 0, "Save", "Tick shown", "Cross shown",
                             lambda key: key)
        css = (Path(__file__).parents[1] / "ui" / "static" / "app.css").read_text(encoding="utf-8")
        self.assertIn("min-height: 40px", css)
        self.assertIn('aria-label="Tick shown"', html)
        self.assertIn('aria-label="Cross shown"', html)
        self.assertNotIn("PRIVATE-CLOSED", html)
        self.assertLess(html.index('aria-label="Tick shown"'), html.index('aria-label="Cross shown"'))
        self.assertLess(html.index('aria-label="Cross shown"'), html.index("Save"))


if __name__ == "__main__":
    unittest.main()
