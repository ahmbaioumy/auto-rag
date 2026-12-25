"""OWN-28 ask back, through the real chat page: real engine (test world of test_g4_engine), real web routes (sign-in of
test_web_ui). Three subject areas on the same small data: contact centre, shop sales and staff records (today 2026-12-22; data
2026-12-02 Tier1 and 2026-12-03 Tier2)."""

from __future__ import annotations

import html
import re
import unittest

from fastapi.testclient import TestClient

from autorag.engine import metric_builder as mb
from autorag.engine import policy_gate as pg
from autorag.tests import test_g4_engine as te
from autorag.tests import test_web_ui as wt
from autorag.ui.server import create_app

_SHOP = (mb.MetricSpec("SALES", "v", "SUM(points)", None, ("total sales",), "count", "Total sales"),
         mb.MetricSpec("UNITS", "v", "SUM(possible)", None, ("units sold",), "count", "Units sold"))
_STAFF = (mb.MetricSpec("ABSENCE", "v", "SUM(talk)", None, ("absence days",), "count", "Absence days"),
          mb.MetricSpec("OVERTIME", "v", "SUM(possible)", None, ("overtime hours",), "count", "Overtime hours"))
_NO, _NONE = "No, something else", "None of these"
NO_DATA = "MSG-SEM-15"


class _Answers(wt.Answers):
    def __init__(self, world: te.World, user: str) -> None:
        super().__init__()
        self.world, self.user, self.out = world, user, None

    def ask(self, principal_id: str, conversation_id: str, question: str) -> object:
        self.out = self.world.engine.answer(question, self.user, conversation_id=conversation_id)
        return self.out


class _Chat:
    """One signed-in browser; `ask` returns the card of the newest turn."""

    def __init__(self, case: unittest.TestCase, world: te.World, user: str = "ann") -> None:
        self.answers = _Answers(world, user)
        app = create_app(wt.Config(), wt.Auth(), wt.Sessions(), self.answers)
        app.state.bound_port = 8000
        self.client = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False)
        signed_in = wt.WebUiTests()
        signed_in.client = self.client
        signed_in.login()
        self.conversation = ""
        self.case = case

    def ask(self, question: str) -> str:
        headers = {"Host": "127.0.0.1:8000", "Origin": "http://127.0.0.1:8000",
                   "Content-Type": "application/x-www-form-urlencoded", "HX-Request": "true"}
        data = {"question": question, "csrf_token": self.client.cookies["csrf"]}
        if self.conversation:
            data["conversation_id"] = self.conversation
        page = self.client.post("/ask", data=data, headers=headers).text
        found = re.search(r'name="conversation_id" value="([^"]+)"', page)
        self.conversation = found[1] if found else self.conversation
        self.page = page
        return html.unescape(page.split("<article>")[-1].split("</article>")[0])

    def buttons(self) -> list[tuple[str, str]]:
        card = self.page.split("<article>")[-1].split("</article>")[0]
        return [(html.unescape(v), html.unescape(label))
                for v, label in re.findall(r'name="question" value="([^"]*)">([^<]*)</button>', card)]


def _number(chat: "_Chat") -> bool:
    out = chat.answers.out
    return out.message_id is None and out.filters is not None and bool(re.search(r"\d", out.text))


def _world(case: unittest.TestCase, extra: tuple = _SHOP, **more: object) -> te.World:
    return te.World(case, extra_metrics=extra, **more)


class OwnerCases(unittest.TestCase):
    def test_an_obvious_typo_is_answered_at_once_with_the_note_and_change(self) -> None:
        chat = _Chat(self, _world(self))
        card = chat.ask("What is totl sales in December 2026?")
        self.assertIn("number-value", card)
        self.assertIn("I read 'totl sales' as total sales.", card)
        self.assertEqual([label for _, label in chat.buttons()], ["Change"])
        number = chat.answers.out.text
        reload = chat.client.get("/chat", params={"conversation_id": chat.conversation}).text
        self.assertIn("I read 'totl sales' as total sales.", html.unescape(reload))
        self.assertEqual(number, "Total sales: 126")
        card = chat.ask("Change")
        self.assertIn("Which one did you mean?", card)
        self.assertIn("units sold", card)
        self.assertNotIn("number-value", card)
        self.assertIn("150", chat.ask(next(v for v, _ in chat.buttons() if "units sold" in v)))

    def test_an_unknown_word_is_named_and_the_question_without_it_is_offered(self) -> None:
        world = _world(self)
        chat = _Chat(self, world)
        card = chat.ask("What is total sales in December 2026 excluding refunds?")
        self.assertIn("'excluding, refunds'", card)
        self.assertNotIn("number-value", card)
        self.assertEqual([label for _, label in chat.buttons()], ["Yes", _NO])
        question = chat.buttons()[0][0]
        self.assertIn("total sales in December 2026", question)
        card = chat.ask(question)
        self.assertIn("number-value", card)
        self.assertIn(f"You confirmed: {question}", card)
        self.assertTrue(world.events()[-1]["confirmed_after_ask"])

    def test_a_general_question_gets_choices_with_a_month_that_has_data(self) -> None:
        chat = _Chat(self, _world(self))
        card = chat.ask("How is business going?")
        self.assertNotIn("number-value", card)
        labels = [label for _, label in chat.buttons()]
        self.assertEqual(labels[-1], _NONE)
        self.assertEqual(len(labels), 4)
        self.assertTrue(all("December 2026" in label for label in labels[:-1]), labels)
        self.assertIn("number-value", chat.ask(chat.buttons()[0][0]))

    def test_a_number_clicked_after_a_today_question_says_it_is_not_todays_figure(self) -> None:
        chat = _Chat(self, _world(self))  # today 2026-12-22, the newest day in the data is 2026-12-03
        card = chat.ask("How is business going today?")
        self.assertNotIn("number-value", card)
        card = chat.ask(chat.buttons()[0][0])
        self.assertIn("number-value", card)
        self.assertIn("day-notice", card)
        self.assertIn("This is not today's figure.", card)
        self.assertIn("3 December 2026", card)
        reload = chat.client.get("/chat", params={"conversation_id": chat.conversation}).text
        self.assertIn("This is not today's figure.", html.unescape(reload))
        other = _Chat(self, _world(self))  # a question that did not ask for today: no such warning
        other.ask("How is business going?")
        self.assertNotIn("day-notice", other.ask(other.buttons()[0][0]))

    def test_after_no_the_same_suggestion_is_not_offered_again(self) -> None:
        chat = _Chat(self, _world(self))
        chat.ask("What is total sales in December 2026 excluding refunds?")
        card = chat.ask(_NO)
        self.assertIn("I can answer questions about", card)
        card = chat.ask("What is total sales in December 2026 excluding refunds?")
        self.assertEqual(chat.buttons(), [])
        self.assertIn("I can answer questions about", card)

    def test_why_and_two_periods_say_what_is_not_possible_and_offer_the_nearest_question(self) -> None:
        chat = _Chat(self, _world(self))
        card = chat.ask("Why was total sales lower in December 2026?")
        self.assertIn("I can't explain reasons yet.", card)
        self.assertIn("'lower'", card)
        self.assertEqual(chat.buttons()[0][0], "What is total sales in December 2026?")
        card = chat.ask("Compare total sales in November 2026 and December 2026")
        self.assertIn("I can't compare two periods yet.", card)
        self.assertNotIn("'Compare'", card)
        self.assertEqual([v for v, _ in chat.buttons()][:2],
                         ["What is total sales in November 2026?", "What is total sales in December 2026?"])

    def test_the_full_page_without_javascript_shows_the_question_back_and_its_buttons(self) -> None:
        chat = _Chat(self, _world(self))
        chat.ask("How is business going?")
        page = chat.client.get("/chat", params={"conversation_id": chat.conversation}).text
        self.assertIn('method="post" action="/ask"', page)
        self.assertIn("Which one did you mean?", html.unescape(page))
        plain = chat.client.post("/ask", data={"question": chat.buttons()[0][0], "conversation_id": chat.conversation,
                                              "csrf_token": chat.client.cookies["csrf"]},
                                 headers={"Host": "127.0.0.1:8000", "Origin": "http://127.0.0.1:8000",
                                          "Content-Type": "application/x-www-form-urlencoded"}).text
        self.assertIn("<html", plain)
        self.assertIn("You confirmed:", html.unescape(plain))


class MistakeLine(unittest.TestCase):
    """The PM line of 24 Dec 17:00 and 17:20: answered at once only when every condition holds, otherwise asked."""

    AT_ONCE = (
        "What is totl sales in December 2026?", "What is total salse in December 2026?", "What is tota sales in December 2026?",
        "What is units slod in December 2026?", "What is unts sold in December 2026?", "What is answered contcts in December 2026?",
        "What is answred contacts in December 2026?", "What is total sales in Decmber 2026?",
        "What is total sales in Decembr 2026?", "What is absnce days in December 2026?",
        "What is overtime hurs in December 2026?",
    )
    # (question, what stands on its buttons: (complete question, the right answer after the click); () = no button at all).
    # Own sums from the rows: R1 2 Dec Tier1 answered 10, talk 900, points 80, possible 100; R2 3 Dec Tier2 5, 330, 46, 50;
    # Anna/Hanna worlds add R3 4 Dec Anna 1,1,1,1. NO_DATA = the click gets the true "no data", which is the right answer.
    ASKED = (
        ("What is total salex in Decmbr 2026?", (("What is total sales in December 2026?", "126"),)),
        ("What is totl salse in December 2026?", ()),  # NO BUTTON: two mistakes in one name
        ("What is unitz solt in December 2026?", ()),  # NO BUTTON: two mistakes in one name
        ("What is answered contacts for Teir1 in December 2026?", (("What is answered contacts in December 2026?", "15"),)),
        ("What is AHTX in December 2026?", (("What is AHT in December 2026?", "82.00"),)),
        ("What is ttl sales in December 2026?", (("What is total sales in December 2026?", "126"),)),
        ("What is total sales in Juny 2026?", (("What is total sales in July 2026?", NO_DATA),
                                             ("What is total sales in June 2026?", NO_DATA))),
        ("What is total sales in Dcmbr 2026?", (("What is total sales in December 2026?", "126"),)),
        ("What is total sails in December 2026?", (("What is total sales in December 2026?", "126"),)),
        ("What is absense dayz in December 2026?", ()),  # NO BUTTON: two mistakes in one name
        ("What is total sales for Anna in Dec 2026?", (("What is total sales for Anna in December 2026?", "1"),)),
        ("What is total sales for Hana in December 2026?", (("What is total sales for Hanna in December 2026?", NO_DATA),)),
        ("What is overtme hrs in December 2026?", ()),  # NO BUTTON: two mistakes in one name
        ("What is total sales on 2 December?", (("What is total sales on 2 December 2026?", "80"),)),
        ("What is units sold excluding refunds in December 2026?", (("What is units sold in December 2026?", "150"),)),
    )

    def _run(self, question: str) -> tuple[_Chat, str]:
        extra = _STAFF if ("abs" in question or "overt" in question) else _SHOP
        more = {"values": ("Anna", "Hanna"), "rows": (("R3", "2026-12-04", "Anna", 1, 1, 1, 1),)} \
            if ("Anna" in question or "Hana" in question) else {}
        chat = _Chat(self, _world(self, extra, **more))
        return chat, chat.ask(question)

    def test_obvious_mistakes_are_answered_at_once(self) -> None:
        for question in self.AT_ONCE:
            chat, card = self._run(question)
            self.assertTrue(_number(chat), (question, card[:700]))
            self.assertIn("I read '", card, question)

    def test_every_other_mistake_is_asked_or_refused_never_answered(self) -> None:
        for question, expected in self.ASKED:
            chat, card = self._run(question)
            self.assertFalse(_number(chat), (question, card))
            buttons = chat.buttons()
            if not expected:
                self.assertEqual(buttons, [], question)
                continue
            several = len(expected) > 1
            self.assertEqual([value for value, _ in buttons], [q for q, _ in expected] + [_NONE if several else _NO], question)
            if several:
                self.assertEqual([label for _, label in buttons][:-1], [q for q, _ in expected], question)
            else:  # "Yes": the complete question stands in the text above it
                self.assertEqual(buttons[0][1], "Yes", question)
                self.assertIn(f"Do you mean: {expected[0][0]}", card, question)
            for asked, figure in expected:
                chat, _ = self._run(question)
                clicked = chat.ask(asked)
                out = chat.answers.out
                if figure == NO_DATA:
                    self.assertEqual((out.text, out.message_id), ("", NO_DATA), (question, asked))
                else:
                    self.assertTrue(_number(chat), (question, clicked))
                    self.assertEqual(re.findall(r":\s*([\d.]+)", out.text), [figure], (question, asked))


class NoSuggestion(unittest.TestCase):
    """A suggestion would change the meaning (or there is nothing near): the plain reason stays, without a button."""

    QUESTIONS = (
        "What is the top 5 total sales in December 2026?", "What is total sales or units sold in December 2026?",
        "What is the average total sales growth in December 2026?", "What is total sales not from Tier1 in December 2026?",
        "What is total sales in the last 30 days?", "What is total sales so far?",
        "What is total sales yesterday excluding refunds?", "What is the total sales forecast for December 2026?",
        "What is the weather in Berlin?",
    )

    def test_no_button_and_no_number(self) -> None:
        for question in self.QUESTIONS:
            chat = _Chat(self, _world(self))
            card = chat.ask(question)
            self.assertFalse(_number(chat), question)
            self.assertEqual(chat.buttons(), [], (question, card))


class Rights(unittest.TestCase):
    def test_a_user_without_rights_reads_a_forbidden_name_like_an_invented_one(self) -> None:
        for forbidden, invented in (("total sales", "zorgle quux"), ("totl sales", "zorgl quux"),
                                    ("overtime hours", "blimfo narts")):
            seen = []
            for name in (forbidden, invented):
                chat = _Chat(self, _world(self, _STAFF if "over" in forbidden else _SHOP), user="eve")
                card = chat.ask(f"What is {name} in December 2026?")
                seen.append((re.sub(r"<p>[^<]*</p>", "", card, count=1), chat.buttons()))
            self.assertEqual(seen[0], seen[1], forbidden)

    def test_an_exactly_typed_hidden_name_reads_like_an_invented_word(self) -> None:
        hidden = mb.MetricSpec("SECRET", "v", "SUM(talk)", None, ("total salez",), "count", "Total salez")
        cards = []
        for typed in ("salez", "salex"):
            world = _world(self, (*_SHOP, hidden))
            world.policy.change(rules=(*world.policy.state.rules, pg.Rule("analyst", "src/obs/talk", pg.Effect.DENY)))
            chat = _Chat(self, world)
            card = chat.ask(f"What is total {typed} in December 2026?")
            self.assertIn(f"I read 'total {typed}' as total sales.", card)
            cards.append((card.replace(typed, "XXXXX").split('<form')[0], chat.answers.out.text))
        self.assertEqual(cards[0], cards[1])

    def test_the_reply_is_the_same_whether_the_forbidden_name_exists_or_not(self) -> None:
        hidden = mb.MetricSpec("PAY", "v", "SUM(talk)", None, ("staff pay",), "count", "Staff pay")
        more = tuple(mb.MetricSpec(f"M{n}", "v", "SUM(points)", None, (name,), "count", name)
                     for n, name in enumerate(("average price per unit", "total hours worked", "stock on hand")))
        cards = []
        for extra in ((*_SHOP, *more, hidden), (*_SHOP, *more)):
            world = _world(self, extra)
            world.policy.change(rules=(*world.policy.state.rules, pg.Rule("analyst", "src/obs/talk", pg.Effect.DENY)))
            for question in ("What is staff pay in December 2026?", "What is staf pay in December 2026?"):
                chat = _Chat(self, world)
                cards.append((chat.ask(question), chat.buttons()))
        self.assertEqual(cards[:2], cards[2:])

    def test_a_changed_button_text_is_an_ordinary_question(self) -> None:
        world = _world(self)
        chat = _Chat(self, world)
        chat.ask("What is total sales in December 2026 excluding refunds?")
        card = chat.ask("What is units sold in December 2026?")
        self.assertNotIn("You confirmed", card)
        self.assertNotIn("confirmed_after_ask", world.events()[-1])


if __name__ == "__main__":
    unittest.main()
