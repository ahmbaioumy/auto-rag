"""Transcript writer: sample marking, shown parts add up to the shown total, no cause words, static HTML."""

from __future__ import annotations

import re
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from autorag.tools import slice_transcript as st

_FORBIDDEN = re.compile(r"\b(cause[sd]?|because|due to|root|proven)\b", re.IGNORECASE)


class TranscriptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.result = st.sample_result()
        self.md = st.build_markdown(self.result)
        self.page = st.build_html(self.result)

    def test_sample_is_marked_in_both_files(self) -> None:
        self.assertIn("SAMPLE", self.md.splitlines()[0])
        self.assertIn('class="sample"', self.page)
        self.assertIn("<title>SAMPLE", self.page)

    def test_every_section_for_a_plain_reader_is_there(self) -> None:
        for heading in ("Your question", "I understood", "The figures", "Largest parts", "A note that mentions this", "How I got this", "Check"):
            self.assertIn(f"## {heading}", self.md)
            self.assertIn(heading, self.page)
        self.assertIn("Dubai-Site Billing: system slow 14:00-16:00", self.md)
        self.assertIn("Checked against a separate calculation: equal.", self.page)
        self.assertIn("fell at the same time", self.md)
        self.assertIn("Both changes were largest in Billing", self.md)

    def test_no_cause_words_and_no_script_or_external_link(self) -> None:
        self.assertIsNone(_FORBIDDEN.search(self.md))
        self.assertIsNone(_FORBIDDEN.search(re.sub(r"<style>.*?</style>", "", self.page, flags=re.S)))
        self.assertNotIn("<script", self.page.lower())
        self.assertNotRegex(self.page, r"(?i)(src|href)\s*=")
        self.assertNotIn("http", self.page.lower())

    def test_shown_parts_add_up_to_the_shown_change(self) -> None:
        for fig in self.result["figures"]:
            parts, change, _other = st._top_parts(fig, 3)
            self.assertEqual(sum(p["shown_total"] for p in parts), Fraction(round(change * 10), 10))
            for p in parts:
                self.assertEqual(p["shown_rate"] + p["shown_mix"], p["shown_total"])

    def test_largest_remainder_rounding_is_exact(self) -> None:
        values = [Fraction(1, 3)] * 3
        shown = st.round_to_sum(values, Fraction(1), 1)
        self.assertEqual(sum(shown), Fraction(1))
        self.assertEqual(sorted(shown), [Fraction(3, 10), Fraction(3, 10), Fraction(4, 10)])

    def test_html_is_escaped(self) -> None:
        bad = st.sample_result()
        bad["question"] = "<b>why</b> & more"
        page = st.build_html(bad)
        self.assertIn("&lt;b&gt;why&lt;/b&gt; &amp; more", page)

    def test_not_equal_check_is_shown_as_such(self) -> None:
        res = st.sample_result()
        res["check"] = {"equal": False}
        self.assertIn("Not checked against a separate calculation", st.build_markdown(res))

    def test_write_transcript_writes_both_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            md, page = st.write_transcript(self.result, tmp, "t")
            self.assertEqual(md.read_text(encoding="utf-8"), self.md)
            self.assertEqual(Path(page).read_text(encoding="utf-8"), self.page)


if __name__ == "__main__":
    unittest.main()
