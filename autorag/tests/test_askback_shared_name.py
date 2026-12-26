"""askback3 (Sol 1-6): a name that two figures carry never gives a number for one of them; buttons need their rights.
Invented pair: gross sales (SUM(possible) = 150) and net sales (SUM(talk) = 1230), both named "Total sales", loaded the way the
app loads a pack (the shared name is taken from both). `sales` is a third figure whose shorter name stands inside it."""

from __future__ import annotations

import dataclasses
import html
import unittest

from autorag import app_main
from autorag.engine import metric_builder as mb
from autorag.engine import policy_gate as pg
from autorag.tests import test_askback_pages as tp

_PACK = {"kpis": [{"id": "SALES_GROSS", "name": "Total sales (gross)", "formula": "SUM(possible)", "unit": "count"},
                  {"id": "SALES_NET", "name": "Total sales (net)", "formula": "SUM(talk)", "unit": "count"}],
         "glossary": [{"kpi": "SALES_GROSS", "term": "Gross sales"}, {"kpi": "SALES_NET", "term": "Net sales"}]}
_PAIR = mb.load_metrics(_PACK, ("SALES_GROSS", "SALES_NET"))
_OTHER = (mb.MetricSpec("ANY", "v", "SUM(points)", None, ("sales",), "count", "Sales"),
          mb.MetricSpec("UNITS", "v", "SUM(points)", None, ("units sold",), "count", "Units sold"))
_ASK = "What is total sales in December 2026?"
_BOTH = ["What is Gross sales in December 2026?", "What is Net sales in December 2026?"]


_PAY = mb.MetricSpec("PAY", "v", "SUM(talk)", None, ("staff pay",), "count", "Staff pay")


def _chat(case: unittest.TestCase, extra: tuple = (*_PAIR, *_OTHER)) -> tp._Chat:
    return tp._Chat(case, tp._world(case, extra))


class _App:
    """The app's own answer service (its release records and checks) between the page and the engine."""

    def __init__(self, world: object, user: str) -> None:
        self.world, self.user = world, user
        self.app = app_main.Answers(world.engine, None, world.gate)

    def __getattr__(self, name: str) -> object:
        return getattr(self.app, name)

    def ask(self, principal_id: str, conversation_id: str, question: str) -> object:
        return self.app.ask(self.user, conversation_id, question)

    def can_release(self, principal_id: str, answer: object) -> bool:
        return self.app.can_release(self.user, answer)


def _released(case: unittest.TestCase, extra: tuple) -> tp._Chat:
    chat = _chat(case, extra)
    service = _App(chat.answers.world, "ann")
    chat.answers.ask, chat.answers.can_release = service.ask, service.can_release
    return chat


def _deny(chat: tp._Chat) -> None:
    policy = chat.answers.world.policy
    policy.change(rules=(*policy.state.rules, pg.Rule("analyst", "src/obs/talk", pg.Effect.DENY)))


def _reload(chat: tp._Chat) -> str:
    return html.unescape(chat.client.get("/chat", params={"conversation_id": chat.conversation}).text)


class SharedName(unittest.TestCase):
    def _asked(self, chat: tp._Chat, card: str) -> None:
        self.assertFalse(tp._number(chat), card)
        self.assertIn("more than one figure", card)

    def test_the_third_question_in_a_row_gets_no_number(self) -> None:
        chat = _chat(self)
        for _ in range(3):
            self._asked(chat, chat.ask(_ASK))
        self.assertEqual(chat.buttons(), [])

    def test_both_are_offered_and_only_the_click_gives_a_number(self) -> None:
        chat = _chat(self)
        self._asked(chat, chat.ask(_ASK))
        self.assertEqual([value for value, _ in chat.buttons()][:-1], _BOTH)
        chat.ask(_BOTH[1])
        self.assertIn("1230", chat.answers.out.text.replace(",", ""))

    def test_without_ask_back_the_engine_itself_refuses(self) -> None:
        world = tp._world(self, (*_PAIR, *_OTHER))
        out = world.engine._once(_ASK, "ann", None, (), None, False)[0]  # noqa: SLF001 - one answer without the dialog
        self.assertEqual(out.message_id, "MSG-SEM-94")
        same = tuple(mb.MetricSpec(i, "v", f, None, ("total sales",), "count", "Total sales")
                     for i, f in (("G", "SUM(possible)"), ("N", "SUM(talk)")))
        out = tp._world(self, same).engine._once(_ASK, "ann", None, (), None, False)[0]  # noqa: SLF001
        self.assertEqual(out.message_id, "MSG-SEM-94")

    def test_more_figures_than_choices_offers_the_nearest_and_says_there_are_more(self) -> None:
        same = tuple(mb.MetricSpec(f"N{n}", "v", "SUM(points)", None, ("total sales", f"kind {word}"), "count", "Total sales")
                     for n, word in enumerate(("red", "blue", "green", "black")))
        chat = _chat(self, same)
        card = chat.ask(_ASK)
        self._asked(chat, card)
        self.assertEqual(len(chat.buttons()), 4)  # three readings and "None of these"
        self.assertIn("more readings", card.casefold())

    def test_a_corrected_typing_mistake_is_asked(self) -> None:
        chat = _chat(self)
        card = chat.ask("What is totl sales in December 2026?")
        self._asked(chat, card)
        self.assertIn("i read 'totl sales' as total sales.", card.casefold())
        self.assertEqual([value for value, _ in chat.buttons()][:-1], _BOTH)

    def test_two_figures_in_one_question(self) -> None:
        chat = _chat(self)
        self._asked(chat, chat.ask("What is total sales and units sold in December 2026?"))
        self.assertEqual(len(chat.buttons()), 3)
        self.assertTrue(all("units sold" in value for value, _ in chat.buttons()[:-1]), chat.buttons())

    def test_three_figures_with_one_protected_offer_only_the_two_visible_readings(self) -> None:
        visible = tuple(mb.MetricSpec(key, "v", "SUM(points)", None, ("sales", label.casefold()), "count", label)
                        for key, label in (("A", "Sales alpha"), ("B", "Sales beta")))
        hidden = mb.MetricSpec("HIDDEN", "v", "SUM(talk)", None, ("sales", "secret sales"), "count", "Secret sales")
        chat = _chat(self, (*visible, hidden))
        _deny(chat)
        card = chat.ask("What are sales for Tier1 in December 2026?")
        self._asked(chat, card)
        self.assertEqual(len(chat.buttons()), 3)  # only the two visible readings
        self.assertNotIn("Secret sales", card)

    def test_four_readings_offer_three_and_keep_the_filter_when_clicked(self) -> None:
        readings = tuple(mb.MetricSpec(f"READING_{index}", "points", "SUM(points)", None,
                                       ("sales", f"sales reading {index}"), "count", f"Sales reading {index}")
                         for index in range(4))
        chat = _chat(self, readings)
        card = chat.ask("What are sales for Tier1 in December 2026?")
        self.assertFalse(tp._number(chat), card)
        buttons = [value for value, _ in chat.buttons()][:-1]  # the last one is "None of these"
        self.assertEqual(len(buttons), 3, buttons)
        self.assertTrue(all("Tier1" in value and "December 2026" in value for value in buttons), buttons)
        self.assertIn("more", card.casefold())
        chat.ask(buttons[0])
        self.assertEqual(chat.answers.out.filters, (("team", "Tier1"),))

    def test_a_vague_shared_word_with_a_filter_is_carried_by_each_button(self) -> None:
        readings = tuple(mb.MetricSpec(key, "points", "SUM(points)", None, ("sales", label.casefold()), "count", label)
                         for key, label in (("A", "Sales alpha"), ("B", "Sales beta"), ("C", "Sales gamma")))
        chat = _chat(self, readings)
        card = chat.ask("What are sales for Tier1 in December 2026?")
        self.assertFalse(tp._number(chat), card)
        buttons = [value for value, _ in chat.buttons()][:-1]  # the last one is "None of these"
        self.assertEqual(len(buttons), 3, buttons)
        self.assertTrue(all("Tier1" in value and "December 2026" in value for value in buttons), buttons)
        chat.ask(buttons[-1])
        self.assertEqual(chat.answers.out.filters, (("team", "Tier1"),))


class ButtonRights(unittest.TestCase):
    def test_after_a_right_is_taken_away_the_reload_shows_no_such_button(self) -> None:
        chat = _released(self, (tp._SHOP[0], _PAY))  # the list that "Change" shows says nothing but "Which one did you mean?"
        chat.ask("What is totl sales in December 2026?")
        self.assertIn("staff pay", chat.ask("Change"))
        self.assertIn("staff pay", _reload(chat))
        _deny(chat)
        self.assertNotIn("staff pay", _reload(chat))

    def test_change_checks_the_rights_again(self) -> None:
        chat = _chat(self, (tp._SHOP[0], _PAY))
        chat.ask("What is totl sales in December 2026?")
        self.assertEqual([label for _, label in chat.buttons()], ["Change"])
        _deny(chat)
        card = chat.ask("Change")
        self.assertNotIn("staff pay", card.casefold())


    def test_change_still_lists_when_the_engine_holds_another_catalogue_between_answers(self) -> None:
        chat = _chat(self, tp._SHOP)  # in the started app the catalogue of the active data is set only while an answer is made
        chat.ask("What is totl sales in December 2026?")
        engine = chat.answers.world.engine
        engine._base_catalogue = dataclasses.replace(engine._base_catalogue, metrics=())  # noqa: SLF001
        chat.ask("Change")
        self.assertIn("units sold", " ".join(value for value, _ in chat.buttons()))


def _rows(chat: tp._Chat, *values: str) -> None:
    """The user's rows are limited (or freed: no value) the way a stored rights change does it: the rights version moves."""
    policy = chat.answers.world.policy
    rules = (pg.RowRule("analyst", "src/obs", pg.Effect.ALLOW, (pg.Condition("team", values),)),) if values else ()
    policy.change(row_rules=rules, acl_epoch=policy.state.acl_epoch + 1)


class RowAccess(unittest.TestCase):
    """askback4 (Sol recheck 3): a list offered before the rows of the user changed is dropped."""

    _ASKED = "What is totl sales for Tier1 in December 2026?"

    def _listed(self) -> tp._Chat:
        chat = _released(self, (tp._SHOP[0], _PAY))
        chat.ask(self._ASKED)
        self.assertIn("for Tier1", chat.ask("Change"))
        return chat

    def _gone(self, card: str) -> None:
        self.assertNotIn("staff pay", card.split('class="turn-answer', 1)[-1])
        self.assertNotIn('name="question"', card)

    def test_reload_and_history_show_no_button_also_after_the_rows_are_given_back(self) -> None:
        chat = self._listed()
        self.assertIn("staff pay", _reload(chat))
        _rows(chat, "Tier2")
        self.assertNotIn("staff pay", _reload(chat))
        _rows(chat)  # given back: the rights version moved twice, the old list stays away like an old answer
        self.assertNotIn("staff pay", _reload(chat))

    def test_change_after_a_row_change_lists_nothing(self) -> None:
        chat = _chat(self, (tp._SHOP[0], _PAY))
        chat.ask(self._ASKED)
        _rows(chat, "Tier2")
        card = chat.ask("Change")
        self.assertEqual(chat.buttons(), [], card)
        self.assertEqual(chat.answers.out.message_id, "MSG-ACC-02")

    def test_an_old_button_is_an_ordinary_new_question(self) -> None:
        chat = _chat(self)
        chat.ask(_ASK)
        _rows(chat, "Tier2")
        card = chat.ask(_BOTH[0])
        self.assertNotIn("You confirmed", card)
        self.assertEqual(chat.answers.out.text, "Total sales: 50")

    def test_an_unchanged_access_keeps_the_buttons(self) -> None:
        chat = self._listed()
        self.assertIn("staff pay", _reload(chat))
        self.assertIn("staff pay", _reload(chat))
        other = _chat(self)
        other.ask(_ASK)
        self.assertIn("You confirmed", other.ask(_BOTH[0]))


class Reads(unittest.TestCase):
    def test_a_forbidden_namesake_causes_no_extra_read(self) -> None:
        gross = mb.MetricSpec("A_GROSS", "v", "SUM(possible)", None, ("total sales",), "count", "Total sales")
        net = mb.MetricSpec("B_NET", "v", "SUM(talk)", None, ("total sales",), "count", "Total sales")
        seen = []
        for extra in ((gross,), (gross, net)):
            chat = _chat(self, extra)
            _deny(chat)
            world, reads = chat.answers.world, []
            real = world.engine._ask_back._members  # noqa: SLF001
            world.engine._ask_back._members = lambda who, _r=real, _n=reads: (_n.append(who), _r(who))[1]  # noqa: SLF001
            chat.ask(_ASK)
            seen.append((len(reads), len(world.sql), chat.answers.out.text))
        self.assertEqual(seen[0], seen[1])


class Explanation(unittest.TestCase):
    def test_the_note_stands_in_how_i_got_this_too(self) -> None:
        chat = _chat(self, tp._SHOP)
        card = chat.ask("What is totl sales in December 2026?")
        self.assertIn("I read 'totl sales' as total sales.", card.split("How I got this", 1)[1])

    def test_with_no_other_figure_there_is_no_change_and_no_promise_of_it(self) -> None:
        chat = _chat(self, tp._SHOP[:1])
        policy = chat.answers.world.policy
        policy.change(rules=(*policy.state.rules, *(pg.Rule("analyst", f"src/obs/{c}", pg.Effect.DENY)
                                                    for c in ("talk", "answered", "possible"))))
        world_card = chat.ask("What is totl sales in December 2026?")
        self.assertEqual(chat.buttons(), [])
        self.assertNotIn("Change", world_card)


if __name__ == "__main__":
    unittest.main()
