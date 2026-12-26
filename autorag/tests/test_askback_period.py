"""OWN-28 ask back, step C4: a period, a filter and a wording of the typed question are kept or named; the true reason of a
refusal. Real engine of test_g4_engine, no web server (today 2026-12-22; rows: 5 Sep Tier2, 10 Nov Tier1, 2 Dec Tier1,
3 Dec Tier2)."""

from __future__ import annotations

import re
import unittest

from autorag.engine import metric_builder as mb
from autorag.engine import policy_gate as pg
from autorag.tests import test_g4_engine as te

_SHOP = (mb.MetricSpec("SALES", "v", "SUM(points)", None, ("total sales",), "count", "Total sales"),
         mb.MetricSpec("UNITS", "v", "SUM(possible)", None, ("units sold",), "count", "Units sold"))
_NO, _NONE = "No, something else", "None of these"


class _Chat:
    """One conversation of one user; `ask` returns the message the user reads."""

    def __init__(self, world: te.World) -> None:
        self.world, self.out = world, None

    def ask(self, question: str) -> str:
        self.out = self.world.engine.answer(question, "ann", conversation_id="c1")
        return self.out.message or ""


_NOVEMBER = (("R3", "2026-11-10", "Tier1", 7, 100, 11, 12), ("R4", "2026-09-05", "Tier2", 3, 60, 7, 9))


class OwnPeriodAndReason(unittest.TestCase):
    """Step C4 (today 2026-12-22; rows: 5 Sep Tier2, 10 Nov Tier1, 2 Dec Tier1, 3 Dec Tier2)."""

    def _ask(self, question: str, extra: tuple = _SHOP, world: te.World | None = None) -> tuple[_Chat, str]:
        chat = _Chat(world or te.World(self, extra_metrics=extra, rows=_NOVEMBER))
        return chat, chat.ask(question)

    def _offered(self, chat: _Chat) -> list[str]:
        return [c.value for c in chat.out.choices if c.value not in (_NO, _NONE)]

    def test_a_vague_question_with_a_period_offers_that_period_only(self) -> None:
        for question, period, month in (("How are we doing in November 2026?", "November 2026", "2026-11"),
                                         ("Overview for September 2026", "September 2026", "2026-09"),
                                         ("How did we do in December 2026?", "December 2026", "2026-12"),
                                         ("How are things in November?", "November 2026", "2026-11")):
            chat, card = self._ask(question)
            self.assertIsNotNone(chat.out.message_id, question)
            offered = self._offered(chat)
            self.assertTrue(offered and all(period in value for value in offered), (question, offered, card))
            self.assertNotIn("newest month", card, question)
            chat.ask(offered[0])
            self.assertIsNone(chat.out.message_id, (question, chat.out.message))
            self.assertTrue(chat.out.period[0].startswith(month), (question, chat.out.period))

    def test_a_vague_question_without_a_period_says_that_the_newest_month_is_offered(self) -> None:
        for question in ("How are we doing?", "How is business?"):
            chat, card = self._ask(question)
            self.assertTrue(all("December 2026" in value for value in self._offered(chat)), question)
            self.assertIn("newest month with data", card, question)

    def test_a_period_without_data_or_not_readable_gets_no_other_month(self) -> None:
        for question, said in (("How are we doing in October 2026?", "October 2026"),
                               ("Overview for 2025", "2025"),
                               ("How did we do last month?", "last month"),
                               ("How did we do on 15 March?", "year"),
                               ("How did we do in the last week of November 2026?", "last week of November")):
            chat, card = self._ask(question)
            self.assertIsNotNone(chat.out.message_id, question)
            self.assertEqual(list(chat.out.choices), [], (question, card))
            self.assertIn(said, card, question)

    def test_a_filter_or_other_word_is_in_the_button_or_named_as_left_out(self) -> None:
        chat, card = self._ask("How did we do for Tier1 in November 2026?")
        offered = self._offered(chat)
        self.assertTrue(offered and all("Tier1" in v and "November 2026" in v for v in offered), (offered, card))
        for question, word in (("How did we do on refunds in November 2026?", "refunds"),
                               ("How are we doing per team in December 2026?", "team")):
            chat, card = self._ask(question)
            self.assertEqual(self._offered(chat), [], (question, card))  # PM 26 Dec: named back, then no number
            if chat.out.message_id is None:  # a quoted document, never a figure from the data
                self.assertIsNone(chat.out.filters, (question, chat.out.kind, chat.out.text))
            else:
                self.assertIn(word, card, question)
        for question in ("How did we do without Tier1 in December 2026?", "How are we doing except Tier2?"):
            chat, card = self._ask(question)
            self.assertEqual(list(chat.out.choices), [], (question, card))

    def test_every_offer_keeps_the_period_and_filter_or_says_what_changed(self) -> None:
        for question, period, member in (
                ("Why was total sales lower for Tier1 in November 2026?", "November 2026", "Tier1"),
                ("What is total sales for Tier1 in November 2026 excluding refunds?", "November 2026", "Tier1"),
                ("What is totl salse for Tier1 in November 2026?", "November 2026", "Tier1"),
                ("What is totl sales for Tier1 in November 2026 excluding refunds?", "November 2026", "Tier1"),
                ("How did we do for Tier2 in September 2026?", "September 2026", "Tier2"),
                ("Compare total sales for Tier1 in November 2026 and December 2026", "November 2026", "Tier1"),
                ("Why was total sales lower in may 2026?", "may 2026", ""),
                ("What is total sales for tier1 in December 2026?", "December 2026", "tier1")):
            chat, card = self._ask(question)
            offered = self._offered(chat)
            joined = " ".join(offered).casefold()
            for part in (period, member):
                if offered and part and part.casefold() not in joined:
                    said = card.replace(offered[0], "")
                    self.assertRegex(said.casefold(), rf"'[^']*{part.casefold()}[^']*'", (question, offered, card))

    def test_without_and_part_of_a_month_get_the_true_reason(self) -> None:
        for question, words in (("What is total sales without Tier1 in December 2026?", "without"),
                                ("What is units sold excluding Tier2 in November 2026?", "excluding"),
                                ("What is total sales in the last week of March 2026?", "last week of March"),
                                ("What is units sold in the first week of November 2026?", "first week of November"),
                                ("What is total sales at the end of September?", "end of September")):
            chat, card = self._ask(question)
            self.assertIsNotNone(chat.out.message_id, question)
            self.assertIn(f"I don't understand '{words}' yet", card, question)
            self.assertNotIn("could not confirm", card.casefold(), question)

    def test_a_day_without_a_year_says_that_the_year_is_missing(self) -> None:
        for question, day, offer in (("total sales on 15 March", "15 March", "15 March 2026"),
                                     ("What is units sold on December 3?", "December 3", "3 December 2026"),
                                     ("What is total sales on 2 December?", "2 December", "2 December 2026")):
            chat, card = self._ask(question)
            self.assertIsNotNone(chat.out.message_id, question)
            self.assertIn(f"'{day}' has no year", card, question)
            self.assertNotIn("could not confirm", card.casefold(), question)
            self.assertIn(offer, " ".join(self._offered(chat)), question)

    def test_the_list_of_figures_is_not_changed_by_figures_the_user_may_not_see(self) -> None:
        names = ("Total sales", "Units sold", "Average price per unit", "Total hours worked", "Stock on hand", "Returned parcels")
        more = tuple(mb.MetricSpec(f"M{n}", "v", "SUM(points)", None, (name.lower(),), "count", name)
                     for n, name in enumerate(names))
        secret = tuple(mb.MetricSpec(f"H{n}", "v", "SUM(talk)", None, (name,), "count", name.title())
                       for n, name in enumerate(("parcels sent", "staff pay", "parcels returned")))
        for question in ("What is parcels in December 2026?", "What is pay in December 2026?"):
            lists = []
            for extra in ((*secret, *more), more):
                world = te.World(self, extra_metrics=extra)
                world.policy.change(rules=(*world.policy.state.rules, pg.Rule("analyst", "src/obs/talk", pg.Effect.DENY)))
                card = _Chat(world).ask(question)
                found = re.search(r"I can answer questions about: ([^.]*)\.", card)
                self.assertTrue(found, card)
                lists.append(found[1].split(", "))
            self.assertEqual(lists[0], lists[1], question)
        card = _Chat(te.World(self, extra_metrics=more)).ask("What is parcels in December 2026?")
        self.assertIn("I can answer questions about: Returned parcels,", card)


if __name__ == "__main__":
    unittest.main()
