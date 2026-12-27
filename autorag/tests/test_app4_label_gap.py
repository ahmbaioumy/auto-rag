"""WO-APP4 point 4 (audit 52, confirmed by the PM): with ONE claim that carries a filter, a text that words the number as the
whole ("the overall SLA was 58.5%") is refused, and the filter value must stand in the sentence or in the scope line shown with
it. Red tests first: this case, a figure of another site, a figure of another day. Untested when written."""

from __future__ import annotations

import unittest
from decimal import Decimal

from autorag.engine import answer_verifier as av
from autorag.engine import language
from autorag.engine.config import ConfigService
from autorag.engine.sensitive import build_policy

_SITES = ("Cairo-East", "Cairo-West")


def _claim() -> av.ClaimRecord:
    return av.ClaimRecord("c", "sla", Decimal("0.585"), "percent", label="SLA", period=("2026-12-02", "2026-12-03"),
                          filters=(("site", "Cairo-East"),))


def _ok(draft: str, **more: object) -> bool:
    service = ConfigService()
    config = service.load()
    return av.verify(draft, [_claim()], settings=av.VerifierSettings.from_config(config), sensitive=build_policy(config, service),
                     known_values=_SITES, **more).ok


class LabelGapTests(unittest.TestCase):
    def test_the_audit_case_overall_beside_a_filtered_number_is_refused(self) -> None:
        self.assertFalse(_ok("The overall SLA was 58.5%."))
        self.assertFalse(_ok("The overall SLA was 58.5%.", scope_shown=True))  # the scope line never excuses "overall"
        for word in ("company-wide", "across all sites", "in total"):
            self.assertFalse(_ok(f"SLA was 58.5% {word}.", scope_shown=True), word)

    def test_a_figure_of_another_site_is_refused(self) -> None:
        self.assertFalse(_ok("SLA for Cairo-West was 58.5%.", scope_shown=True))

    def test_a_figure_of_another_day_is_refused(self) -> None:
        self.assertFalse(_ok("SLA for Cairo-East on 2026-12-01 was 58.5%.", scope_shown=True))

    def test_the_filter_value_must_be_stated_unless_the_scope_line_is_shown(self) -> None:
        self.assertFalse(_ok("SLA was 58.5%."))
        self.assertTrue(_ok("SLA for Cairo-East was 58.5%."))
        self.assertTrue(_ok("SLA was 58.5%.", scope_shown=True))

    def test_a_claim_without_filter_may_say_overall(self) -> None:
        service = ConfigService()
        config = service.load()
        claim = av.ClaimRecord("c", "sla", Decimal("0.585"), "percent", label="SLA")
        self.assertTrue(av.verify("The overall SLA was 58.5%.", [claim], settings=av.VerifierSettings.from_config(config),
                                  sensitive=build_policy(config, service)).ok)

    def test_the_word_list_comes_from_the_language_file(self) -> None:
        self.assertIn("overall", language.load().all_scope_words)


if __name__ == "__main__":
    unittest.main()
